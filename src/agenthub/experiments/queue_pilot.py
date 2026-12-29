"""Week 4 pilot. No official outcomes or reserved traffic streams are loaded here."""

from collections import defaultdict
from dataclasses import asdict
from random import Random
from statistics import mean
import warnings

import numpy as np
from scipy.special import expit
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression

from ..scorer import features
from .develop import write_json, write_table
from .pool_replay import order
from .queueing import Scheduler, ServiceHistory, Traffic, simulate
from .source import checksum
from .validation import Sample, read, settings, verify_file

POLICIES = ("fixed", "least_loaded", "aware")


def cases(cfg):
    base = dict(rate=cfg["requests_per_second"], slots=cfg["slots_per_model"],
                cancel=cfg["cancellation_ms"], burst=1, slowdown=1)
    return {name: base | change for name, change in {
        "primary": {}, "light": dict(rate=5), "heavy": dict(rate=20),
        "burst": dict(burst=cfg["burst_size"]), "one_slot": dict(slots=1),
        "four_slots": dict(slots=4), "slowdown": dict(slowdown=cfg["slowdown"]),
        "no_cancel": dict(cancel=None), "instant_cancel": dict(cancel=0)}.items()}


def pilot_seeds(cfg):
    seeds = range(cfg["pilot_start"], cfg["pilot_start"] + cfg["pilot_runs"])
    reserved = range(cfg["reserved_start"], cfg["reserved_start"] + cfg["reserved_runs"])
    if set(seeds).intersection(reserved) or len(seeds) < 2:
        raise ValueError("Invalid pilot or overlapping final traffic seeds")
    return seeds


def fit_grid(x, correct, durations, base, grid, c):
    """Fit on development training rows only, with the selected 502 ms heads anchored."""
    weights = np.empty((len(grid), len(base), x.shape[1] + 1))
    weights[-1] = base
    for i, limit in enumerate(grid[:-1]):
        for j, labels in enumerate((correct & (durations <= limit / 1e6)).T):
            if labels.min() == labels.max():
                weights[i, j] = 0
                weights[i, j, -1] = 40 if labels[0] else -40
                continue
            with warnings.catch_warnings():
                warnings.simplefilter("error", ConvergenceWarning)
                model = LogisticRegression(C=c, max_iter=1500, tol=1e-7).fit(x, labels)
            weights[i, j] = np.r_[model.coef_[0], model.intercept_]
    return weights


def forecasts(x, weights):
    raw = expit(np.einsum("nf,gmf->nmg", x, weights[:, :, :-1]) + weights[:, :, -1].T)
    # A shorter deadline may never have a higher predicted success probability.
    return np.minimum.accumulate(raw[:, :, ::-1], axis=2)[:, :, ::-1]


def prepare(data, cfg, method):
    n = data.nfit
    grid = tuple(t * 1000 for t in cfg["grid_ms"])
    if not (0 < grid[0] and list(grid) == sorted(set(grid))
            and grid[-1] == round(data.cfg["deadline_s"] * 1e6)):
        raise ValueError("Invalid deadline grid")
    with np.load(data.local / "heads.npz") as heads:
        x = (np.array([features(r, True) for r in data.requests]) - heads["center"]) / heads["scale"]
        head = heads[method]
    if method == "semantic":
        with np.load(data.local / "embeddings.npz") as cache:
            if cache["prompts"].tolist() != data.digests:
                raise ValueError("Embedding identity mismatch")
            x = np.column_stack((x, cache["values"]))
    weights = fit_grid(x[:n], data.correct[:n], data.times[:n], head, grid, data.cfg["regularization_c"])
    np.savez(data.local / "deadline_grid.npz", weights=weights, grid=grid)
    predicted = forecasts(x, weights)
    refs = [data.pool.offer(dict(zip(data.names, p[:, -1]))).gain for p in predicted[:n]]
    histories = {m: ServiceHistory(np.rint(data.times[:n, j] * 1e6).astype(int).tolist())
                 for j, m in enumerate(data.names)}
    with np.load(data.local / "timings.npz") as timings:
        overhead = np.median(timings[method], axis=0) + cfg["dispatch_ms"]
    tasks = []
    for i, ms in enumerate(overhead, n):
        scores = {m: predicted[i, j].tolist() for j, m in enumerate(data.names)}
        outcomes = {m: (bool(data.correct[i, j]), round(data.times[i, j] * 1e6))
                    for j, m in enumerate(data.names)}
        tasks.append(Traffic(0, round(ms * 1000), scores, outcomes))
    if len(tasks) != len(x) - n:
        raise ValueError("Missing timing measurements")
    return tasks, dict(pool=data.pool, grid=grid, histories=histories, cutoffs=refs)


def arrivals(tasks, seed, case, premium):
    rng = Random(seed + 2_000_000)
    times = [0]
    for _ in range(len(tasks) - 1):
        times.append(times[-1] + round(1e6 * rng.expovariate(case["rate"])))
    stream = []
    for i, idx in enumerate(order(len(tasks), seed)):
        task = tasks[idx]
        outcomes = task.outcomes
        if case["slowdown"] != 1 and len(tasks)//3 <= i < 2*len(tasks)//3:
            outcomes = {m: (y, round(t * case["slowdown"]) if m in premium else t)
                        for m, (y, t) in outcomes.items()}
        # Collapse groups at their first arrival, preserving submission count.
        arrival = times[i - i % case["burst"]]
        stream.append(Traffic(arrival, task.overhead, task.scores, outcomes))
    return stream


def paired_interval(rows, baseline, cfg):
    by_seed = defaultdict(dict)
    for row in rows:
        group = by_seed[row["seed"]]
        if row["policy"] in group:
            raise ValueError("Duplicate traffic result")
        group[row["policy"]] = row["success_pct"]
    if any(set(r) != set(POLICIES) for r in by_seed.values()):
        raise ValueError("Incomplete traffic pair")
    delta = np.array([v["aware"] - v[baseline] for v in by_seed.values()])
    rng = np.random.default_rng(cfg["bootstrap_seed"])
    means = rng.choice(delta, (cfg["bootstrap_draws"], len(delta))).mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return dict(mean_pp=float(delta.mean()), low_pp=float(lo), high_pp=float(hi),
                wins=int((delta > 0).sum()), ties=int((delta == 0).sum()))


def summarize(rows):
    return {p: {k: mean(r[k] for r in rows if r["policy"] == p and r[k] is not None)
                for k in rows[0] if k not in ("scenario", "policy", "seed")
                and any(r[k] is not None for r in rows if r["policy"] == p)} for p in POLICIES}


def pilot(root):
    cfg = settings(root, "queues")
    data = Sample(root)
    sem = read(data.out / "semantics.json")
    if sem["development_sha256"] != data.hash:
        raise ValueError("Semantic run belongs to different development data")
    for key, expected in sem["sha256"].items():
        verify_file(root / key, expected)
    tasks, params = prepare(data, cfg, sem["selected"])
    seeds = pilot_seeds(cfg)
    pct = data.cfg["primary_percent"]
    ledger, summaries = [], {}
    for label, case in cases(cfg).items():
        rows = []
        for seed in seeds:
            stream = arrivals(tasks, seed, case, data.pool.premium)
            for policy in POLICIES:
                cancel = case["cancel"]
                router = Scheduler(**params, seed=seed, policy=policy, slots=case["slots"],
                                   cancel=None if cancel is None else cancel * 1000)
                rows.append(dict(scenario=label, policy=policy, seed=seed, **simulate(stream, router, pct)))
        ledger.extend(rows)
        metrics = summarize(rows)
        if label == "primary":
            control = max(("fixed", "least_loaded"), key=lambda k: metrics[k]["success_pct"])
        effect = paired_interval(rows, control, cfg)
        summaries[label] = dict(metrics=metrics, paired_vs_control=effect)
        print(label, {k: round(v["success_pct"], 2) for k, v in metrics.items()}, flush=True)
    primary = summaries["primary"]["paired_vs_control"]
    passed = primary["mean_pp"] >= cfg["minimum_gain_pp"] and primary["low_pp"] > 0
    write_table(data.out / "queue_runs.csv", ledger)
    write_json(data.out / "queue_pilot.json", dict(
        scenarios=summaries, control=control, router=sem["selected"], runs=len(ledger),
        budget_violations=sum(r["credits"] > r["cap"] for r in ledger), validation_pass=passed))
    sources = [root / f"configs/v2/{key}.toml" for key in ("pools", "semantics", "queues")]
    sources += [root / "configs/frozen.toml", data.out / "semantics.json", data.out / "queue_runs.csv",
                data.out / "queue_pilot.json", data.local / "deadline_grid.npz"]
    sources += [root / f"src/agenthub/experiments/{m}.py" for m in ("queue_pilot", "queueing")]
    lock = dict(version=1, status="validation_only", selected=sem["selected"], control=control,
                candidate="aware", pool=asdict(data.pool), cases=cases(cfg),
                primary="primary", decision="mean_pp >= 2 and low_pp > 0 and zero violations",
                reserved_start=cfg["reserved_start"], reserved_runs=cfg["reserved_runs"],
                reference_for_validation="fit", reference_for_final="validation",
                sha256={p.relative_to(root).as_posix(): checksum(p) for p in sources})
    write_json(data.out / "queue_protocol.json", lock)
    print("Validation contrast:", primary, "Control:", control, "Passed:", passed)
