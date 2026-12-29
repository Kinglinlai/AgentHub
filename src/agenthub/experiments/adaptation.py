"""Paired development streams with a known disruption and controlled feedback."""

from collections import defaultdict
from dataclasses import replace
from random import Random
from statistics import mean

from ..core import Budget, Worker
from ..online import Correction, Thompson, exploring
from ..policies import random_quota, with_cutoffs
from .replay import replay


def calibrate_thompson(fit, deadline, pct, settings):
    """Estimate a cutoff from a fit-only, random-quota logging policy."""
    seed = settings["calibration_seed"]
    stream = fit.copy()
    Random(seed).shuffle(stream)
    trace = replay(stream, random_quota, deadline, pct, seed + 1)
    bandit = Thompson(settings["thompson_window"], seed + 2)
    scores = []
    for x, d in zip(stream, trace, strict=True):
        scores.append(bandit.score(x.request))
        bandit.snapshot(x.request, d.worker)(d.reward)
    return scores


def disrupt(stream, multiplier):
    n = len(stream)
    result = stream.copy()
    for i in range(n // 3, 2 * n // 3):
        x = stream[i]
        result[i] = replace(x, premium=replace(x.premium, seconds=x.premium.seconds * multiplier))
    return result


def summarize_part(trace):
    n = len(trace)
    return {"n": n, "success_pct": 100 * sum(d.reward for d in trace) / n,
            "premium_pct": 100 * sum(d.worker is Worker.PREMIUM for d in trace) / n,
            "credits": sum(d.worker.value for d in trace),
            "timeouts": sum(d.timed_out for d in trace)}


def periods(n):
    return {"overall": (0, n), "before": (0, n // 3), "middle": (n // 3, 2 * n // 3),
            "after": (2 * n // 3, n), "first_50": (0, min(n, 50)),
            "restart_50": (2 * n // 3, min(n, 2 * n // 3 + 50)),
            **{f"block_{i + 1}": (i, min(i + 100, n)) for i in range(0, n, 100)}}


def simulate(stream, seed, name, eta, logits, reference, thompson_scores, deadline,
             pct, settings, sparse):
    if name == "thompson":
        learner = Thompson(settings["thompson_window"], seed + 4_000_000)
        policy = with_cutoffs(learner.score, thompson_scores)
    else:
        learner = Correction(logits, eta)
        fraction = 0 if name == "frozen" else settings["explore"]
        policy = exploring(learner.score, reference, fraction, seed)
    audits, delay = None, 0
    if sparse:
        count = round(settings["audit_fraction"] * len(stream))
        audits = set(Random(seed + 5_000_000).sample(range(len(stream)), count))
        delay = settings["delay"]
    snapshot = learner.snapshot if eta or name == "thompson" else None
    return replay(stream, policy, deadline, pct, seed + 1_000_000, snapshot=snapshot,
                  audits=audits, delay=delay)


def aggregate(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["scenario"], row["policy"], row["period"]].append(row)
    summary = {}
    for (scenario, name, period), subset in groups.items():
        metrics = {k: mean(r[k] for r in subset) for k in
                   ("n", "success_pct", "premium_pct", "credits", "timeouts")}
        summary.setdefault(scenario, {}).setdefault(name, {})[period] = metrics
    return summary


def paired(rows, chosen):
    by_scenario = defaultdict(dict)
    for row in rows:
        if row["period"] == "overall":
            key = row["scenario"], row["seed"]
            by_scenario[key][row["policy"]] = row["success_pct"]
    deltas = defaultdict(list)
    for (scenario, _), rates in by_scenario.items():
        deltas[scenario].append(rates[chosen] - rates["exploring"])
    return {scenario: {"mean_pp": mean(d), "min_pp": min(d), "max_pp": max(d),
                       "wins": sum(v > 0 for v in d), "ties": d.count(0)}
            for scenario, d in deltas.items()}


def run_adaptation(fit, validation, logits, reference, deadline, cfg, settings):
    pct = cfg["primary_percent"]
    thompson_scores = calibrate_thompson(fit, deadline, pct, settings)
    candidates = {f"eta_{eta}": eta for eta in settings["eta_grid"]}
    policies = {"frozen": 0, "exploring": 0, "thompson": 0, **candidates}
    rows = []
    bounds = periods(len(validation))
    for seed in range(cfg["order_seed"], cfg["order_seed"] + cfg["orders"]):
        stable = validation.copy()
        Random(seed).shuffle(stable)
        slow = disrupt(stable, settings["slowdown"])
        for scenario, stream in (("stable", stable), ("slow", slow),
                                 ("stable_sparse", stable), ("slow_sparse", slow)):
            for name, eta in policies.items():
                trace = simulate(stream, seed, name, eta, logits, reference, thompson_scores,
                                 deadline, pct, settings, scenario.endswith("_sparse"))
                for period, (start, end) in bounds.items():
                    rows.append(dict(scenario=scenario, policy=name, seed=seed, period=period,
                                     **summarize_part(trace[start:end])))
                if sum(d.worker.value for d in trace) > Budget.start(len(trace), pct).credits:
                    raise RuntimeError("Adaptation exceeded the budget")
    summary = aggregate(rows)
    # Tune once with equal weight on the stable and disrupted full-feedback streams.
    # Sparse feedback is a separate sensitivity check.
    def objective(name):
        return mean(summary[s][name]["overall"]["success_pct"] for s in ("stable", "slow"))
    chosen = max(candidates, key=lambda name: (objective(name), -candidates[name]))
    return {"eta": candidates[chosen], "chosen": chosen, "scenarios": summary,
            "paired_vs_exploring": paired(rows, chosen)}, rows, thompson_scores
