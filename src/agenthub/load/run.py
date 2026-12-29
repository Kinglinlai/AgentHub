"""CLI for independent baseline, boundary and registry runs."""

import argparse
from datetime import datetime
import re
from .driver import ROOT, CONFIG, digest, save, settings, trial


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["baseline", "indexed", "paired"])
    parser.add_argument("--rates", type=int, nargs="+")
    parser.add_argument("--workers", type=int, nargs="+")
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--name", default=datetime.now().strftime("%Y%m%d-%H%M%S"))
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    cfg = settings()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.name):
        parser.error("use a run name containing only letters, digits, underscores or hyphens")
    if args.rounds < 1 or any(rate < 1 for rate in args.rates or []):
        parser.error("rates and repetitions must be positive")
    if any(n < 1 or cfg["slots"] % n for n in args.workers or []):
        parser.error("each worker count must divide the total slot count")
    if args.smoke:
        cfg.update(warm_s=1, window_s=3)
    destination = ROOT/"data/local/v2/load"/args.name
    destination.mkdir(parents=True, exist_ok=False)
    service = ROOT/"src/agenthub/service"
    sources = [service/"broker.py", service/"http.py", CONFIG]
    if args.mode != "baseline":
        sources.append(service/"indexed.py")
    for f in sources[:2]:
        if digest(f) != cfg["control_"+f.stem+"_sha256"]:
            raise ValueError("Control changed")
    sources.extend(sorted((ROOT/"src/agenthub/load").glob("*.py")))
    hashes = {f.name:digest(f) for f in sources}
    save(destination/"run.json", dict(args=vars(args), sources=hashes))
    from .metrics import summarize
    for n in args.workers or [cfg["workers"]]:
        for rate in args.rates or cfg["rates"]:
            for i in range(args.rounds):
                modes = (["baseline", "indexed"][::1 if i%2 == 0 else -1]
                         if args.mode == "paired" else [args.mode])
                for mode in modes:
                    label = f"{mode}-{n}-{rate}-{i+1}"
                    print("Starting", args.name, label, datetime.now().isoformat(), flush=True)
                    folder = destination/label
                    data = trial(folder, cfg, mode, rate, n)
                    result = summarize(folder, data)
                    save(folder/"summary.json", result)
                    print(label, {k:result[k] for k in ("ok","correct_pct","p95_ms","lag_ms",
                          "backlog_delta","errors","accounting")}, flush=True)
                    if not result["accounting"]:
                        raise RuntimeError("Ledger discrepancy")
                    if args.rates is None and not result["ok"]:
                        return


if __name__ == "__main__":
    main()
