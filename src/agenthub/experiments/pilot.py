"""Weeks 1–2 development replay. This module never accesses the raw data."""

import csv
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from random import Random
from statistics import mean, quantiles

from ..core import Budget, Request, Worker
from ..policies import paced, random_quota, standard
from .replay import Example, Outcome, disagreement, oracle, replay
from .source import REVISION, SHA256


def load(folder: Path, cfg: dict) -> tuple[list[Example], list[Example]]:
    path = folder / "development.sqlite"
    groups = {"fit": [], "validation": []}
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        audit = json.loads(db.execute("SELECT audit FROM metadata").fetchone()[0])
        models = [cfg["standard"], cfg["premium"]]
        if (audit["revision"] != REVISION or audit["sha256"] != SHA256
                or audit["models"] != models or audit["split_seed"] != cfg["split_seed"]):
            raise ValueError("Data settings changed. Run prepare again.")
        rows = db.execute("""
            SELECT r.split, r.prompt, r.family, s.correct, s.seconds, p.correct, p.seconds
            FROM requests r JOIN outcomes s ON r.id=s.id AND s.worker=?
                            JOIN outcomes p ON r.id=p.id AND p.worker=?
            ORDER BY r.id
        """, models)
        for split, text, family, sy, st, py, pt in rows:
            groups[split].append(Example(Request(text, family), Outcome(sy, st), Outcome(py, pt)))
    if {k: len(v) for k, v in groups.items()} != audit["sizes"]:
        raise ValueError("Incomplete development cache")
    return groups["fit"], groups["validation"]


def family_advantages(fit: list[Example], deadline: float, prior: int):
    totals, counts = Counter(), Counter()
    for x in fit:
        group = x.request.family
        totals[group] += x.premium.success(deadline) - x.standard.success(deadline)
        counts[group] += 1
    global_mean = sum(totals.values()) / len(fit)
    estimates = {f: (totals[f] + prior * global_mean) / (n + prior) for f, n in counts.items()}
    return estimates, global_mean


def make_policies(fit, deadline, prior):
    estimates, fallback = family_advantages(fit, deadline, prior)
    reference = [x.request for x in fit]
    return {
        "standard": standard,
        "random": random_quota,
        "length": paced(lambda r: len(r.prompt), reference),
        "family": paced(lambda r: estimates.get(r.family, fallback), reference),
    }


def worker_metrics(outcomes, deadline):
    times = quantiles([x.seconds for x in outcomes], n=100, method="inclusive")
    return {
        "correct": sum(x.correct for x in outcomes),
        "on_time_correct": sum(x.success(deadline) for x in outcomes),
        "late": sum(x.seconds > deadline for x in outcomes),
        "p50_seconds": times[49], "p95_seconds": times[94],
    }


def run_orders(validation, policies, deadline, cfg, pct, scenario):
    rows = []
    limit = Budget.start(len(validation), pct).credits
    for offset in range(cfg["orders"]):
        seed = cfg["order_seed"] + offset
        stream = validation.copy()
        Random(seed).shuffle(stream)
        for name, choose in policies.items():
            trace = replay(stream, choose, deadline, pct, seed + 1_000_000)
            times = quantiles([x.elapsed for x in trace], n=100, method="inclusive")
            spent = sum(x.worker.value for x in trace)
            successes = sum(x.reward for x in trace)
            if spent > limit or limit - spent != trace[-1].credits_left:
                raise RuntimeError("Quota or ledger check failed")
            rows.append(dict(scenario=scenario, quota_pct=pct, policy=name, order_seed=seed,
                             n=len(stream), successes=successes, credits=spent, cap=limit,
                             premium=sum(x.worker is Worker.PREMIUM for x in trace),
                             timeouts=sum(x.timed_out for x in trace),
                             p50_elapsed_s=times[49], p95_elapsed_s=times[94],
                             credits_per_success=spent / successes if successes else None))
    return rows


def compare(rows, cells, pct):
    n = sum(cells.values())
    upper, upgrades = oracle(cells, pct)
    summary = {}
    for name in sorted({r["policy"] for r in rows}):
        subset = [r for r in rows if r["policy"] == name]
        if any(r["successes"] > upper for r in subset):
            raise RuntimeError("A policy exceeded the oracle")
        rates = [100 * r["successes"] / n for r in subset]
        summary[name] = {
            "mean_success_pct": mean(rates), "min_pct": min(rates), "max_pct": max(rates),
            "mean_credits": mean(r["credits"] for r in subset),
            "mean_premium": mean(r["premium"] for r in subset),
            "mean_timeouts": mean(r["timeouts"] for r in subset),
        }
    winner = min(summary, key=lambda k: (-summary[k]["mean_success_pct"], summary[k]["mean_credits"]))
    return {
        "policies": summary, "winner": winner,
        "oracle": {"successes": upper, "premium": upgrades, "success_pct": 100 * upper / n},
        "headroom_pp": 100 * upper / n - summary[winner]["mean_success_pct"],
    }


def length_diagnostic(fit, validation, deadline, pct):
    """Check whether a fit-derived length threshold separates upgrade value."""
    lengths = [len(x.request.prompt) for x in fit]
    cut = quantiles(lengths, n=100, method="inclusive")[99 - pct]
    result = {"cutoff_chars": cut}
    for name, examples in (("fit", fit), ("validation", validation)):
        result[name] = {}
        for group, long in (("above", True), ("at_or_below", False)):
            subset = [x for x in examples if (len(x.request.prompt) > cut) == long]
            cells = disagreement(subset, deadline)
            result[name][group] = {
                "n": len(subset),
                "net_on_time_wins": cells["premium_only"] - cells["standard_only"],
                "net_accuracy_wins": sum(x.premium.correct - x.standard.correct for x in subset),
            }
    return result


def diagnose(fit, validation, deadline, cfg):
    estimates, _ = family_advantages(fit, deadline, cfg["family_prior_count"])
    groups = defaultdict(list)
    for x in validation:
        groups[x.request.family].append(x)
    return {
        "length": length_diagnostic(fit, validation, deadline, cfg["primary_percent"]),
        "workers": {name: worker_metrics([getattr(x, name) for x in validation], deadline)
                    for name in ("standard", "premium")},
        "families": {f: {"fit_estimate": estimates.get(f), "n": len(group),
                         **disagreement(group, deadline)} for f, group in sorted(groups.items())},
        "premium_only_standard_correct_but_late": sum(
            x.premium.success(deadline) and x.standard.correct and x.standard.seconds > deadline
            for x in validation),
        "standard_only_premium_correct_but_late": sum(
            x.standard.success(deadline) and x.premium.correct and x.premium.seconds > deadline
            for x in validation),
    }


def evaluate(fit, validation, cfg):
    times = [t for x in fit for t in (x.standard.seconds, x.premium.seconds)]
    thresholds = quantiles(times, n=100, method="inclusive")
    primary = cfg["primary_percent"]
    if (not 0 < primary < 100 or primary not in cfg["sweep"] or cfg["orders"] < 1
            or not 0 < cfg["deadline_percentile"] < 100):
        raise ValueError("Choose an interior primary cap and percentile, and at least one replay")
    deadline = thresholds[cfg["deadline_percentile"] - 1]
    result = {"config": cfg, "revision": REVISION, "fit": len(fit), "validation": len(validation),
              "deadline_s": deadline, "diagnostics": diagnose(fit, validation, deadline, cfg)}
    all_rows = []
    # The two neighbouring deadlines and accuracy-only run are diagnostics.
    # They cannot change the primary threshold or select a different winner.
    scenarios = {"primary": deadline, "p70": thresholds[69], "p90": thresholds[89],
                 "accuracy_only": None}
    for scenario, value in scenarios.items():
        limit = value if value is not None else float("inf")
        policies = make_policies(fit, limit, cfg["family_prior_count"])
        cells = disagreement(validation, limit)
        by_cap = {}
        for pct in (cfg["sweep"] if scenario == "primary" else [primary]):
            rows = run_orders(validation, policies, limit, cfg, pct, scenario)
            all_rows.extend(rows)
            by_cap[str(pct)] = compare(rows, cells, pct)
        result[scenario] = {"deadline_s": value, "cells": cells, "caps": by_cap}
    main = result["primary"]["caps"][str(primary)]
    result["gate"] = {
        "fit": len(fit) >= cfg["min_fit"],
        "validation": len(validation) >= cfg["min_validation"],
        "headroom": main["headroom_pp"] >= cfg["min_headroom_pp"],
    }
    return result, all_rows


def pilot(root: Path, cfg: dict):
    fit, validation = load(root / "data/local", cfg)
    result, rows = evaluate(fit, validation, cfg)
    output = root / "reports"
    output.mkdir(exist_ok=True)
    (output / "pilot.json").write_text(json.dumps(result, indent=2, sort_keys=True,
                                                  allow_nan=False) + "\n", encoding="utf-8")
    with (output / "runs.csv").open("w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    main = result["primary"]["caps"][str(cfg["primary_percent"])]
    print(f"Fit {len(fit)}, validation {len(validation)}, deadline {result['deadline_s']:.3f}s")
    print("Validation cells:", result["primary"]["cells"])
    for name, summary in main["policies"].items():
        print(f"{name:10s} {summary['mean_success_pct']:6.2f}%   {summary['mean_credits']:.1f} credits")
    print(f"Best baseline: {main['winner']}. Oracle: {main['oracle']['success_pct']:.2f}%. "
          f"Headroom: {main['headroom_pp']:.2f} pp.")
    print("Feasibility checks:", result["gate"])
