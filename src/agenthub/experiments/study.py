"""Frozen official evaluation. No fitting, selection or test-based calibration."""

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from random import Random
from statistics import quantiles
import tomllib

import duckdb

from ..core import Budget, Request, Worker
from ..policies import with_cutoffs
from ..scorer import Scorer, gain
from .adaptation import aggregate, disrupt, paired, periods, simulate, summarize_part
from .charts import adaptation_chart, reliability
from .develop import paired_summary, write_json, write_table
from .pilot import run_orders, worker_metrics
from .prepare import family, read_pairs
from .replay import Example, Outcome, disagreement, oracle, replay
from .source import REVISION, SHA256, checksum
from .synthetic import simulation
from .train import calibration


def verify(root: Path, config: Path, protocol: dict):
    if checksum(config) != protocol["frozen_sha256"]:
        raise ValueError("Frozen configuration changed")
    cfg = tomllib.loads(config.read_text(encoding="utf-8"))
    if cfg["revision"] != REVISION or cfg["test_sha256"] != SHA256["test"]:
        raise ValueError("Unexpected dataset revision")
    files = {"raw/train.parquet": cfg["train_sha256"], "raw/test.parquet": cfg["test_sha256"],
             "local/router.json": cfg["model_sha256"], "local/manifest.csv": cfg["manifest_sha256"],
             "local/cutoffs.json": protocol["cutoffs_sha256"]}
    for name, expected in files.items():
        if checksum(root / "data" / name) != expected:
            raise ValueError(f"Study input changed: {name}")
    return cfg


def official(root, cfg):
    """Use only complete test pairs, ordered by prompt digest before shuffling."""
    with (root / "data/local/manifest.csv").open(encoding="utf-8") as f:
        development = {row["prompt_digest"] for row in csv.DictReader(f)}
    models = cfg["standard"], cfg["premium"]
    with duckdb.connect(config={"threads": 1, "memory_limit": "128MB"}) as db:
        pairs, audit = read_pairs(db, root / "data/raw/test.parquet", models, set())
    overlap = development.intersection(pairs)
    if overlap:
        raise ValueError(f"Found {len(overlap)} overlapping development prompts")
    audit.update(development_overlap=len(overlap), revision=cfg["revision"], models=models)
    examples = []
    for key in sorted(pairs):
        pair = pairs[key]
        request = Request(pair.prompt, family(pair.prompt))
        examples.append(Example(request, *(Outcome(*pair.results[m]) for m in models)))
    return examples, audit


def shuffle(examples, seed):
    stream = examples.copy()
    Random(seed).shuffle(stream)
    return stream


def audit_trace(trace, pct):
    initial = Budget.start(len(trace), pct)
    cost = sum(d.worker.value for d in trace)
    if cost > initial.credits or initial.credits - cost != trace[-1].credits_left:
        raise RuntimeError("Invalid spend or remaining balance")
    wins = sum(d.reward for d in trace)
    times = quantiles([d.elapsed for d in trace], n=100, method="inclusive")
    return {**summarize_part(trace), "successes": wins, "cap": initial.credits,
            "premium_calls": sum(d.worker is Worker.PREMIUM for d in trace),
            "credits_per_success": cost / wins if wins else None,
            "p50_elapsed_s": times[49], "p95_elapsed_s": times[94]}


def static_results(examples, policies, cfg, protocol):
    pct, deadline = cfg["primary_percent"], cfg["deadline_s"]
    seed = cfg["primary_order_seed"]
    primary = shuffle(examples, seed)
    traces = {name: replay(primary, policy, deadline, pct, seed + 1_000_000)
              for name, policy in policies.items()}
    cells = disagreement(primary, deadline)
    results = {k: audit_trace(t, pct) for k, t in traces.items()}
    ceiling, upgrades = oracle(cells, pct)
    if max(r["successes"] for r in results.values()) > ceiling:
        raise ValueError("Exceeded the oracle")
    diff = results["frozen"]["success_pct"] - results["length"]["success_pct"]
    by_family = defaultdict(Counter)
    for x, length, frozen in zip(primary, traces["length"], traces["frozen"], strict=True):
        row = by_family[x.request.family]
        row.update(n=1, length=int(length.reward), frozen=int(frozen.reward),
                   length_only=int(length.reward and not frozen.reward),
                   frozen_only=int(frozen.reward and not length.reward))
    summary = {"primary": results, "effect_pp": diff, "target_met": diff >= cfg["target_pp"],
               "by_family": by_family, "cells": cells, "oracle_successes": ceiling,
               "oracle_calls": upgrades, "sensitivity": {}}
    rows = []
    comparisons = [("original", deadline, p) for p in cfg["sweep"]]
    comparisons += [(f"deadline_{t}", t, pct) for t in protocol["sensitivity_deadlines"]]
    comparisons.append(("accuracy_only", float("inf"), pct))
    for label, limit, cap in comparisons:
        runs = run_orders(examples, policies, limit, cfg, cap, label)
        rows.extend(runs)
        summary["sensitivity"][f"{label}_{cap}"] = paired_summary(runs)
    return summary, rows


def online_trace(stream, seed, name, sparse, logits, refs, cfg):
    return simulate(stream, seed, name, cfg["eta"] if name == "adaptive" else 0,
                    logits, refs["gain"], refs["thompson"], cfg["deadline_s"],
                    cfg["primary_percent"], cfg, sparse)


def online_results(examples, logits, refs, cfg):
    rows = []
    sections = periods(len(examples))
    for seed in range(cfg["order_seed"], cfg["order_seed"] + cfg["orders"]):
        stable = shuffle(examples, seed)
        slow = disrupt(stable, cfg["slowdown"])
        for scenario, stream in (("stable", stable), ("slow", slow),
                                 ("stable_sparse", stable), ("slow_sparse", slow)):
            for name in ("adaptive", "exploring", "frozen", "thompson"):
                trace = online_trace(stream, seed, name, scenario.endswith("_sparse"),
                                     logits, refs, cfg)
                for period, (start, end) in sections.items():
                    stats = (audit_trace(trace, cfg["primary_percent"]) if period == "overall"
                             else summarize_part(trace[start:end]))
                    rows.append(dict(scenario=scenario, seed=seed, policy=name, period=period, **stats))
    return {"scenarios": aggregate(rows), "chosen": "adaptive",
            "paired_vs_exploring": paired(rows, "adaptive")}, rows


def paired_intervals(examples, policies, logits, refs, cfg, scenarios):
    """Stratify by family at fixed stream positions. Rerun all state for each draw."""
    seed = cfg["primary_order_seed"]
    stream = shuffle(examples, seed)
    groups = defaultdict(list)
    for x in stream:
        groups[x.request.family].append(x)
    rng = Random(cfg["bootstrap_seed"])
    draws = []
    for i in range(cfg["bootstrap_reps"]):
        sample = [rng.choice(groups[x.request.family]) for x in stream]
        deltas = {}
        for scenario in scenarios:
            if scenario == "clean":
                a, b = (replay(sample, policies[name], cfg["deadline_s"],
                               cfg["primary_percent"], seed + 1_000_000)
                        for name in ("frozen", "length"))
            else:
                work = disrupt(sample, cfg["slowdown"]) if scenario == "slow" else sample
                a, b = (online_trace(work, seed, name, False, logits, refs, cfg)
                        for name in ("adaptive", "exploring"))
            deltas[scenario] = 100 * (sum(d.reward for d in a) - sum(d.reward for d in b)) / len(sample)
        draws.append(dict(draw=i, **deltas))
        if (i + 1) % 250 == 0:
            print(f"Paired prompt bootstrap: {i + 1} draws", flush=True)
    intervals = {}
    for scenario in scenarios:
        q = quantiles([d[scenario] for d in draws], n=200, method="inclusive")
        intervals[scenario] = {"low_pp": q[4], "high_pp": q[194]}
    return intervals, draws


def study(root, config):
    protocol = tomllib.loads((root / "configs/study.toml").read_text(encoding="utf-8"))
    cfg = verify(root, config, protocol)
    output = root / "reports/study"
    output.mkdir(exist_ok=True, parents=True)
    scorer = Scorer.load(root / "data/local/router.json")
    refs = json.loads((root / "data/local/cutoffs.json").read_text(encoding="utf-8"))
    examples, audit = official(root, cfg)
    print("Test inventory:", audit["disposition"], flush=True)
    write_json(output / "audit.json", audit)
    z = {x.request: scorer.logits(scorer.encode(x.request)) for x in examples}
    policies = {"length": with_cutoffs(lambda r: len(r.prompt), refs["length"]),
                "frozen": with_cutoffs(lambda r: gain(z[r]), refs["gain"])}
    static, rows = static_results(examples, policies, cfg, protocol)
    print("Primary result:", static["primary"], flush=True)
    write_table(output / "static.csv", rows)
    online, rows = online_results(examples, z.__getitem__, refs, cfg)
    print("Adaptation:", online["paired_vs_exploring"], flush=True)
    write_table(output / "online.csv", rows)
    calibration_data = calibration(examples, [z[x.request] for x in examples], cfg["deadline_s"])
    reliability(output / "calibration.svg", calibration_data, "test")
    adaptation_chart(output / "slowdown.svg", online)
    intervals, draws = paired_intervals(examples, policies, z.__getitem__, refs, cfg,
                                        protocol["interval_scenarios"])
    print("Fixed-order intervals:", intervals, flush=True)
    write_table(output / "bootstrap.csv", draws)
    summary = {"n": len(examples), "static": static, "online": online, "intervals": intervals,
               "supported": intervals["clean"]["low_pp"] > 0, "calibration": calibration_data,
               "workers": {w: worker_metrics([getattr(x, w) for x in examples], cfg["deadline_s"])
                           for w in ("standard", "premium")}}
    write_json(output / "summary.json", summary)
    simulation(output, protocol["simulation"])
