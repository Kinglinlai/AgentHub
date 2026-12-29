"""Reproducible week 3–4 validation study. Never loads the official test data."""

import csv
from collections import defaultdict
from dataclasses import asdict
import json
from pathlib import Path
from random import Random
from statistics import mean, quantiles

from ..policies import paced, with_cutoffs
from ..scorer import Scorer, gain, sigmoid
from .adaptation import run_adaptation
from .charts import adaptation_chart, reliability
from .pilot import load, run_orders
from .replay import replay
from .source import REVISION, SHA256, checksum
from .train import calibration, check_export, train_pair


def write_json(path, data):
    path.write_text(json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def write_table(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def metrics(rows):
    return {"success_pct": mean(100 * r["successes"] / r["n"] for r in rows),
            "mean_credits": mean(r["credits"] for r in rows),
            "mean_premium": mean(r["premium"] for r in rows),
            "mean_timeouts": mean(r["timeouts"] for r in rows)}


def route(validation, logits, reference):
    cache = {x.request: z for x, z in zip(validation, logits, strict=True)}
    return with_cutoffs(lambda r: gain(cache[r]), reference), cache.__getitem__


def select(fit, validation, deadline, cfg, settings):
    grid, runs = [], []
    best = None
    for text in (False, True):
        for c in sorted(settings["c_grid"]):
            scorer, train_z, valid_z = train_pair(fit, validation, deadline, c, text, True,
                                                 settings["max_terms"])
            reference = [gain(z) for z in train_z]
            policy, _ = route(validation, valid_z, reference)
            name = f"{'tfidf' if text else 'numeric'}_C{c}"
            rows = run_orders(validation, {name: policy}, deadline, cfg,
                              cfg["primary_percent"], "selection")
            runs.extend(rows)
            entry = dict(name=name, text=text, c=c, **metrics(rows))
            grid.append(entry)
            # Iteration order prefers fewer features, then smaller C on a tie.
            if best is None or entry["success_pct"] > best[0]["success_pct"]:
                best = entry, scorer, reference, valid_z
    return best, grid, runs


def paired_summary(rows):
    by_seed = defaultdict(dict)
    for row in rows:
        by_seed[row["order_seed"]][row["policy"]] = row["successes"]
    differences = [100 * (s["frozen"] - s["length"]) / rows[0]["n"] for s in by_seed.values()]
    return {"mean_pp": mean(differences), "min_pp": min(differences),
            "max_pp": max(differences), "wins": sum(d > 0 for d in differences),
            "ties": differences.count(0)}


def bootstrap(validation, policies, deadline, cfg, settings):
    """Conditional development diagnostic, not a post-selection significance test."""
    stream = validation.copy()
    Random(cfg["order_seed"]).shuffle(stream)
    groups = defaultdict(list)
    for x in stream:
        groups[x.request.family].append(x)
    rng = Random(settings["bootstrap_seed"])
    diffs = []
    for _ in range(settings["bootstrap_reps"]):
        sample = [rng.choice(groups[x.request.family]) for x in stream]
        wins = {}
        for name in ("length", "frozen"):
            trace = replay(sample, policies[name], deadline, cfg["primary_percent"],
                           cfg["order_seed"] + 1_000_000)
            wins[name] = sum(d.reward for d in trace)
        diffs.append(100 * (wins["frozen"] - wins["length"]) / len(stream))
    limits = quantiles(diffs, n=200, method="inclusive")
    return {"low_pp": limits[4], "high_pp": limits[194], "repetitions": len(diffs)}


def example(logits):
    # Find an inversion of difficulty (low standard probability) and expected gain.
    ranked = sorted((sigmoid(a), sigmoid(b)) for a, b in logits)
    hard = ranked[0]
    alternative = max(ranked[1:], key=lambda pair: pair[1] - pair[0])
    if alternative[1] - alternative[0] <= hard[1] - hard[0]:
        return None
    return {name: dict(standard=p, premium=q, gain=q - p)
            for name, (p, q) in (("hardest", hard), ("larger_upgrade", alternative))}


def compare_static(validation, policies, cfg, deadline, times):
    result, runs = {}, []
    # Keep the 502 ms training target and routing decisions fixed for sensitivity.
    for label, limit in (("primary", deadline), ("p70", times[69]), ("p90", times[89]),
                         ("accuracy_only", float("inf"))):
        for pct in (cfg["sweep"] if label == "primary" else [cfg["primary_percent"]]):
            rows = run_orders(validation, policies, limit, cfg, pct, label)
            key = f"{label}_{pct}"
            result[key] = {"deadline_s": None if label == "accuracy_only" else limit,
                           "paired": paired_summary(rows)}
            for name in policies:
                result[key][name] = metrics([r for r in rows if r["policy"] == name])
            runs.extend(rows)
    return result, runs


def freeze(root, cfg, settings, selected, deadline, eta, model_path):
    """Lock decisions for future evaluation. No test-time outcomes are consulted."""
    fields = {
        "revision": REVISION, "train_sha256": SHA256["train"], "test_sha256": SHA256["test"],
        "manifest_sha256": checksum(root / "data/local/manifest.csv"),
        "model_sha256": checksum(model_path), "metric": "on_time_correct_per_submission",
        "filter": "em_mc, unique complete pairs, binary scores, positive finite times",
        "comparator": "length", "deadline_s": deadline, "regularization_c": selected["c"],
        "tfidf": selected["text"], "include_family": True, "eta": eta,
        "standard_credits": 1, "premium_credits": 3, "test_cutoffs": "validation",
        "fit_reference_for_development": True, "primary_order_seed": cfg["order_seed"],
        **cfg, **settings,
    }
    content = "# Week 4 selection. Official test outcomes remain sealed.\n"
    content += "".join(f"{key} = {json.dumps(value)}\n" for key, value in fields.items())
    path = root / "configs/frozen.toml"
    if path.exists() and path.read_text(encoding="utf-8") != content:
        raise ValueError("Study settings changed. Archive configs/frozen.toml before reselecting.")
    path.write_text(content, encoding="utf-8", newline="\n")


def develop(root: Path, cfg: dict, settings: dict):
    fit, validation = load(root / "data/local", cfg)
    times = quantiles([t for x in fit for t in (x.standard.seconds, x.premium.seconds)],
                      n=100, method="inclusive")
    deadline = times[cfg["deadline_percentile"] - 1]
    output = root / "reports/development"
    output.mkdir(exist_ok=True, parents=True)
    best, grid, runs = select(fit, validation, deadline, cfg, settings)
    chosen, scorer, reference, valid_z = best
    print(f"Selected {chosen['name']} at {chosen['success_pct']:.3f}%", flush=True)
    staging = root / "data/local/router.partial"
    write_json(staging, asdict(scorer))
    error, timing = check_export(Scorer.load(staging), validation, valid_z)
    frozen, logits = route(validation, valid_z, reference)
    length = paced(lambda r: len(r.prompt), (x.request for x in fit))
    _, nf_fit, nf_valid = train_pair(fit, validation, deadline, chosen["c"], chosen["text"],
                                    False, settings["max_terms"])
    no_family, _ = route(validation, nf_valid, [gain(z) for z in nf_fit])
    policies = {"length": length, "frozen": frozen, "no_family": no_family}
    static, comparisons = compare_static(validation, policies, cfg, deadline, times)
    main = static[f"primary_{cfg['primary_percent']}"]
    print("Paired result:", main["paired"], flush=True)
    adaptation, online_rows, thompson = run_adaptation(
        fit, validation, logits, reference, deadline, cfg, settings)
    print("Online correction:", adaptation["eta"], adaptation["paired_vs_exploring"], flush=True)
    stable = adaptation["scenarios"]["stable"]["frozen"]["overall"]
    if abs(stable["success_pct"] - main["frozen"]["success_pct"]) > 1e-9:
        raise RuntimeError("Online control did not reproduce frozen decisions")
    interval = bootstrap(validation, policies, deadline, cfg, settings)
    print("Conditional validation interval:", interval, flush=True)
    summary = {"fit": len(fit), "validation": len(validation), "deadline_s": deadline,
               "grid": grid, "chosen": chosen, "max_probability_error": error,
               "calibration": calibration(validation, valid_z, deadline),
               "example": example(valid_z), "static": static, "bootstrap": interval,
               "meets_target": main["paired"]["mean_pp"] >= settings["target_pp"],
               "online": adaptation}
    freeze(root, cfg, settings, chosen, deadline, adaptation["eta"], staging)
    staging.replace(root / "data/local/router.json")
    # Calibration for future use. Development streams used only fit-set cutoffs.
    write_json(root / "data/local/cutoffs.json", {
        "length": sorted(len(x.request.prompt) for x in validation),
        "gain": sorted(map(gain, valid_z)), "thompson": sorted(thompson),
    })
    write_json(output / "summary.json", summary)
    write_table(output / "static.csv", runs + comparisons)
    write_table(output / "online.csv", online_rows)
    reliability(output / "calibration.svg", summary["calibration"])
    adaptation_chart(output / "slowdown.svg", adaptation)
    print("Uncached mean per request:", timing)
