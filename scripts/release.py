"""Audit the clean rebuild, publish aggregate observations and package public files."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"src"))

from agenthub.showcase import build, read


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def require(ok, what):
    if not ok:
        raise ValueError(what)


def save(p, x):
    p.write_text(json.dumps(x, ensure_ascii=False, sort_keys=True, indent=2)+"\n",
                 encoding="utf-8", newline="\n")


def stable_inputs(root, fresh):
    items = {}
    for line in (root/"reports/reproduction/checksums.sha256").read_text().splitlines():
        checksum, name = line.split("  ",1)
        require(checksum==digest(root/name), "Modified v1 file "+name)
        items[name] = checksum
    expected = {
        "reports/v2": "all_pairs.csv audit.json bootstrap.csv orders.csv regression.csv summary.json switches.csv",
        "data/local/v2": "development.json gsm8k.json numeric.json selection.json deadline_grid.npz",
        "reports/v2/week5": "coverage.json",
    }
    for base, names in expected.items():
        for name in names.split():
            path = base+"/"+name
            items[path] = digest(root/path)
    changed = [name for name,h in items.items() if h!=digest(fresh/name)]
    require(not changed, "Unexpected changes in deterministic files "+str(changed))
    return items


def comparison(root):
    folder = root/"reports/v2"
    semantic = read(folder/"semantics.json")
    queue = read(folder/"week5/queue.json")
    transfer = read(folder/"week5/transfer.json")
    parity = read(folder/"week7/parity.json")
    require(queue["streams"]==810 and queue["budget_violations"]==0, "queue ledger")
    require(set(parity)=={"burst","primary"} and all(not row["mismatches"] and
            row["counts"]["tasks"]==2150 for row in parity.values()), "HTTP parity")
    return dict(semantic_gain_pp=semantic["gain_pp"], device=semantic["device"], gpu=semantic["gpu"],
                encoder_cache_hit=semantic["encoder_cache_hit"], selected_scorer=semantic["selected"],
                encoding_s=semantic["encoding_seconds"], versions=semantic["versions"],
                numeric_pct=semantic["results"]["numeric"]["pool_4_gain"]["success_pct"],
                semantic_pct=semantic["results"]["semantic"]["pool_4_gain"]["success_pct"],
                primary=queue["scenarios"]["primary"]["paired_vs_control"],
                pilot=read(folder/"queue_pilot.json")["scenarios"]["primary"]["paired_vs_control"],
                transfer=transfer["primary"], selected_scheduler=queue["selected"],
                overhead=read(folder/"week5/receipt.json")["timing"], parity=parity)


def measured(fresh, out):
    from agenthub.load.report import audit, flatten, summarize
    folder = fresh/"data/local/v2/load/release"
    rows = []
    for rate in (5,10,20,40,80):
        for mode in ("baseline","indexed"):
            label = f"{mode}-10-{rate}-1"
            src = folder/label
            raw = read(src/"raw.json")
            audit(src,raw)
            s = summarize(src,raw)
            require(s==read(src/"summary.json") and s["accounting"] and s["checks"]["generator"],
                    "Invalid clean trial "+label)
            require(s["scheduled"]==60*rate and s["workers"]==10 and s["mode"]==mode,
                    "Unexpected workload "+label)
            rows.append(flatten("release",1,s))
    with (out/"sweep.csv").open("w",newline="",encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    boundary = [r for r in rows if r["rate"]==80]
    for i in range(2,6):
        for mode in (("indexed","baseline") if i%2==0 else ("baseline","indexed")):
            src = folder.parent/"confirm"/f"{mode}-10-80-{i}"
            raw = read(src/"raw.json")
            audit(src,raw)
            s = summarize(src,raw)
            require(s==read(src/"summary.json") and s["accounting"] and s["checks"]["generator"]
                    and s["rate"]==80 and s["workers"]==10 and s["mode"]==mode,
                    "Invalid 80/s repeat "+src.name)
            boundary.append(flatten("confirm",i,s))
    with (out/"boundary.csv").open("w",newline="",encoding="utf-8") as stream:
        writer = csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(boundary)
    repeated = {}
    for mode in ("baseline","indexed"):
        series = [r for r in boundary if r["mode"]==mode]
        passes = sum(r["ok"] for r in series)
        repeated[mode] = dict(passed=passes, qualified=passes>=4,
                              on_time=sum(r["on_time"] for r in series),
                              median_p95_ms=median(r["p95_ms"] for r in series),
                              peak_rss_mib=max(r["rss_mib"] for r in series))
    demo = fresh/"data/local/measurements/demo"
    resources = read(demo/"resources.json")
    require(resources["passed"] and len(resources["runs"])==3,"demo resource budget")
    for i,run in enumerate(resources["runs"],1):
        result = read(demo/f"run{i}"/"metrics.json")
        live, cache = result["live"],result["benchmark"]
        require(live["integrity"]=="ok" and live["unresolved"]==0 and live["tasks"]==100
                and live["debits"]==live["feedback"]==live["attempts"]==102
                and cache["tasks"]==40 and not cache["mismatches"], "demo reconciliation")
        run["live"] = {k:live[k] for k in ("tasks","attempts","debits","feedback","outcomes","unresolved")}
        run["cached_decisions"] = cache["tasks"]
    recovery = read(fresh/"reports/v2/week7/recovery_indexed.json")
    require(len(recovery["trials"])==3 and all(r["integrity"]=="ok" and r["unresolved"]==0
            and r["attempts"]==r["debits"]==r["feedback"] and r["race"]==["rejected","success"]
            for r in recovery["trials"]), "clean fault trials")
    return dict(demo=resources, faults=recovery, sweep_setup=read(folder/"run.json"),
                repeated_80=repeated)


def publish(fresh):
    out = ROOT/"reports/v2/week8"
    out.mkdir(exist_ok=True,parents=True)
    require(fresh.resolve()!=ROOT, "Provide a separate clean checkout")
    fixed = stable_inputs(ROOT, fresh)
    expected, actual = comparison(ROOT), comparison(fresh)
    for k in ("selected_scheduler","selected_scorer","versions"):
        require(expected[k]==actual[k], "Selection or dependency drift in "+k)
    optional = ["data/local/v2/embeddings.npz","data/local/v2/heads.npz","reports/v2/semantic_calibration.csv",
                "reports/v2/week5/transfer_runs.csv","reports/v2/week5/transfer_bootstrap.csv",
                "reports/v2/week5/transfer.json","reports/v2/week5/queue_runs.csv","reports/v2/week7/parity.json"]
    observed = {f:dict(reference=digest(ROOT/f),fresh=digest(fresh/f)) for f in optional}
    result = dict(deterministic=fixed, observed=observed, reference=expected, fresh=actual,
                  resources=read(fresh/"resources.json"), **measured(fresh,out))
    save(out/"rebuild.json", result)
    print(len(fixed), "deterministic files matched. Clean observations written to",out)
    build(ROOT)


def public_files(root):
    for f in (".gitignore",".gitattributes","requirements.lock","pyproject.toml","README.md","SERVICE.md",
              "IMPLEMENTATION_PLAN.md","IMPROVEMENT_PLAN.md","WALKTHROUGH.md","data/README.md"):
        yield root/f
    for d in ("src/agenthub","reports","configs","tests","scripts","career"):
        for f in sorted((root/d).rglob("*")):
            if f.is_file() and f.suffix in {".py",".html",".csv",".json",".svg",".md",".toml",".sha256",".txt"}:
                yield f


def archive():
    dist = ROOT/"dist"
    dist.mkdir(exist_ok=True)
    destination = dist/"AgentHub-v2.zip"
    with zipfile.ZipFile(destination,"w") as bundle:
        for path in public_files(ROOT):
            entry = zipfile.ZipInfo("AgentHub/"+path.relative_to(ROOT).as_posix())
            bundle.writestr(entry,path.read_bytes(),compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
    with zipfile.ZipFile(destination) as bundle:
        require(bundle.testzip() is None,"archive checksum failure")
        print(destination, len(bundle.namelist()), "files", digest(destination))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", type=Path, help="clean directory produced by scripts/rebuild.py --measure")
    parser.add_argument("--archive", action="store_true")
    opts = parser.parse_args()
    if opts.verify:
        publish(opts.verify.resolve())
    if opts.archive:
        archive()
    if not (opts.verify or opts.archive):
        parser.error("specify --verify or --archive")
