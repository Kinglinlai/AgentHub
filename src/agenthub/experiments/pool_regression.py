"""Regression only. Published multiple-choice test results cannot enter pool selection."""

import csv
import json
from pathlib import Path

from ..policies import with_cutoffs
from ..scorer import Scorer, gain
from .pool_data import Row
from .pool_replay import cutoffs, order, panel
from .replay import replay
from .study import official


def ledger(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def compare_orders(root, split, scenario, prepared, cfg, original_scores, refs):
    rows = ledger(root / "reports" / split / "static.csv")
    policies = {
        "frozen": with_cutoffs(original_scores.__getitem__, refs["gain"]),
        "length": with_cutoffs(lambda r: len(r.prompt), refs["length"]),
    }
    rows = [r for r in rows if r["scenario"] == scenario and r["policy"] in policies
            and int(r["quota_pct"]) == cfg["primary_percent"]]
    expected = {(p, cfg["order_seed"] + i) for p in policies for i in range(cfg["orders"])}
    if len(rows) != len(expected) or {(r["policy"], int(r["order_seed"])) for r in rows} != expected:
        raise ValueError(f"Incomplete {split} regression ledger")

    checks = []
    for row in rows:
        name, seed = row["policy"], int(row["order_seed"])
        indices = order(len(prepared.examples), seed)
        stream = [prepared.examples[i] for i in indices]
        original = replay(stream, policies[name], cfg["deadline_s"], cfg["primary_percent"],
                          seed + 1_000_000)
        actual = prepared.trace(indices, "gain" if name == "frozen" else "length", cfg, seed)
        if actual != original:
            raise ValueError(f"V1 and v2 decisions differ on {split}, {name}, {seed}")
        metrics = dict(n=len(actual), successes=sum(d.reward for d in actual),
                       credits=sum(d.worker.value for d in actual),
                       premium=sum(d.worker.value == 3 for d in actual),
                       timeouts=sum(d.timed_out for d in actual))
        if any(v != int(row[k]) for k, v in metrics.items()):
            raise ValueError(f"Ledger mismatch on {split}, {name}, {seed}")
        checks.append(dict(split=split, policy=name, order_seed=seed, **metrics))
    return checks


def check_http(folder: Path, prepared, cfg):
    seed = cfg["primary_order_seed"]
    indices = order(len(prepared.examples), seed)[:40]
    trace = prepared.trace(indices, "gain", cfg, seed)
    counts = {}
    for source in ("broker/demo/run1", "broker/demo/run2", "broker/demo/run3", "reproduction/run1"):
        rows = ledger(folder / source / "benchmark.csv")
        for i, (row, d) in enumerate(zip(rows, trace, strict=True)):
            status = "timeout" if d.timed_out else "success" if d.reward else "incorrect"
            if (row["task"] != f"q{i}" or row["worker"] != d.worker.name.lower()
                    or int(row["credits"]) != d.worker.value or row["status"] != status
                    or row["state"] != status):
                raise ValueError(f"HTTP decision mismatch in {source} at {i}")
        counts[source] = len(rows)
    return counts


def regression(root, cfg, pair, router, validation, fit_scores, validation_scores):
    local = root / "data/local"
    model = Scorer.load(local / "router.json")
    v1_refs = json.loads((local / "cutoffs.json").read_text(encoding="utf-8"))
    def original(r):
        return gain(model.logits(model.encode(r)))

    fit_refs = dict(length=[len(r.prompt) for r in fit_scores], gain=list(map(original, fit_scores)))
    validation_refs = cutoffs(pair, validation_scores)
    dev = panel(validation, pair, validation_scores, cutoffs(pair, fit_scores), cfg)
    checks = compare_orders(root, "development", "primary", dev, cfg,
                            {r: original(r) for r in validation_scores}, fit_refs)
    counts = check_http(root / "reports", panel(validation, pair, validation_scores, validation_refs, cfg), cfg)
    # official() limits score/time queries to em_mc and the two original candidates.
    examples, _ = official(root, cfg)
    test = [Row(e.request, {cfg["standard"]: e.standard, cfg["premium"]: e.premium}) for e in examples]
    estimates = {row.request: router.predict(row.request) for row in test}
    test_panel = panel(test, pair, estimates, validation_refs, cfg)
    checks.extend(compare_orders(root, "study", "original", test_panel, cfg,
                                 {r: original(r) for r in estimates}, v1_refs))
    return checks, counts
