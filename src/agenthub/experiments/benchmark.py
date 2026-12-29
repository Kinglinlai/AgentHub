"""Supplement to week 5. Select one control on old traffic before generating fresh arrivals."""

import csv
from dataclasses import replace
from statistics import mean
from time import perf_counter_ns

import duckdb
import numpy as np

from ..core import Request
from ..scorer import features
from .baselines import HISTORICAL, SIMPLE, Rule, records
from .develop import write_json, write_table
from .locked_eval import (PROTOCOL, load_queue, model_inputs, profile, queue_tasks, reconcile,
                          verify)
from .prepare import family
from .queue_pilot import POLICIES, arrivals, cases, forecasts, pilot_seeds
from .queueing import Scheduler, Traffic, simulate
from .source import checksum
from .validation import read, settings, verify_file


ALL = (*SIMPLE, "matched_grid", *POLICIES)


def ranges(cfg, lock, queue):
    old = range(lock["seed_start"], lock["seed_start"] + lock["seed_count"])
    fresh = range(cfg["fresh_start"], cfg["fresh_start"] + cfg["runs"])
    if (len(fresh) != len(old) or len(old) <= cfg["profile_passes"]
            or set(fresh).intersection(old) or set(fresh).intersection(pilot_seeds(queue))):
        raise ValueError("Invalid or overlapping traffic seeds")
    return old, fresh


def summarize(rows, policies, seeds, cfg):
    index = {(r["policy"], r["seed"]): r for r in rows}
    if len(index) != len(rows) or set(index) != {(p, s) for p in policies for s in seeds}:
        raise ValueError("Each policy must have one observation per traffic seed")
    draws = np.random.default_rng(cfg["bootstrap_seed"]).integers(
        len(seeds), size=(cfg["bootstrap_draws"], len(seeds)))
    result = {}
    for p in policies:
        group = [index[p, s] for s in seeds]
        metric = {k: mean(r[k] for r in group) for k in
                  ("success_pct", "success", "credits", "premium", "timeout", "expired", "wrong")}
        delta = np.array([index["aware", s]["success_pct"] - index[p, s]["success_pct"] for s in seeds])
        lo, hi = np.percentile(delta[draws].mean(axis=1), [2.5, 97.5])
        result[p] = dict(**metric, mean_pp=float(delta.mean()), low_pp=float(lo), high_pp=float(hi),
                         wins=int((delta > 0).sum()), ties=int((delta == 0).sum()))
    return result


def calibrate(data, params, stats, case, queue):
    """Reference gains at simulated queue states on the 523 validation prompts only."""
    tasks = []
    for i in range(data.nfit, len(data.requests)):
        y = {m: (bool(data.correct[i, j]), round(data.times[i, j]*1e6))
             for j, m in enumerate(data.names)}
        tasks.append(Traffic(0, round(queue["dispatch_ms"]*1000), {}, y))
    refs = {p: [] for p in HISTORICAL}
    for seed in pilot_seeds(queue):
        stream = arrivals(tasks, seed, case, data.pool.premium)
        for policy in refs:
            router = Rule(policy, **params, seed=seed, stats=stats,
                          slots=case["slots"], cancel=case["cancel"]*1000)
            simulate(stream, router, data.cfg["primary_percent"])
            refs[policy].extend(router.calibration)
    return refs


class Timed:
    """Time uncached single-request scoring and dispatch. Exclude the simulator and outcomes."""
    def __init__(self, router, samples, prompts, model, learned):
        self.pool, self.slots, self.cancel, self.grid = router.pool, router.slots, router.cancel, router.grid
        self.router, self.samples, self.prompts = router, samples, prompts
        self.model, self.learned = model, learned

    def choose(self, scores, *args):
        index, text = self.prompts[id(scores)]
        start = perf_counter_ns()
        if self.learned:
            center, scale, _, _, weights, _ = self.model
            x = (np.asarray(features(Request(text, family(text)), True)) - center) / scale
            values = forecasts(x[None, :], weights if self.router.policy == "aware" else weights[-1:])[0]
            calculated = {m: row.tolist() for m, row in zip(scores, values, strict=True)}
        else:
            calculated = {}
        answer = self.router.choose(calculated, *args)
        self.samples[index].append(perf_counter_ns() - start)
        return answer


class Matched(Scheduler):
    """Change only the grid probabilities. Retain the trained router's upgrade cutoffs."""
    def __init__(self, table, **kwargs):
        super().__init__(policy="aware", **kwargs)
        self.table = table

    def choose(self, scores, *args):
        return super().choose(self.table, *args)


def compare_old(rows, path):
    with path.open(encoding="utf-8", newline="") as f:
        expected = {(int(r["seed"]), r["policy"]): r for r in csv.DictReader(f)
                    if r["scenario"] == "primary"}
    for r in rows:
        if r["policy"] in POLICIES:
            prior = expected.pop((r["seed"], r["policy"]))
            if any(str(v) != prior[k] for k, v in r.items() if k != "phase"):
                raise ValueError("Original week 5 result did not reproduce")
    if expected:
        raise ValueError("Missing primary comparisons")


def run(root):
    frozen, data, lock, queue, selection = verify(root)
    cfg = settings(root, "baselines")
    old, fresh = ranges(cfg, lock, queue)
    scenarios = cases(queue)
    primary = cfg["primary"]
    week5, out = data.out / "week5", data.out / "baselines"
    out.mkdir(exist_ok=True)
    receipt = read(week5 / "receipt.json")
    verify_file(week5 / "queue_runs.csv", receipt["outputs"]["queue_runs.csv"])
    model = model_inputs(data, selection)
    with duckdb.connect(config={"threads": 1, "memory_limit": "192MB"}) as db:
        rows, _ = load_queue(db, root, data, frozen["queue_count"])
    overhead, timing = profile(rows, data.local / "week5/queue.json", frozen, data, model)
    if timing["sha256"] != receipt["timing"]["multiple_choice"]["sha256"]:
        raise ValueError("Run evaluate-v2 first to align the week 5 timing ledger")
    tasks, params = queue_tasks(rows, overhead, model, data, queue)
    cutoffs = params.pop("cutoffs")
    stats = records(data)
    refs = calibrate(data, params, stats, scenarios[primary], queue)
    table = {m: [r.score(t, True) for t in params["grid"]] for m, r in stats.items()}
    pct = data.cfg["primary_percent"]
    prompts = {id(t.scores): (i, rows[i].request.prompt) for i, t in enumerate(tasks)}
    samples = {p: [[] for t in tasks] for p in ALL}
    ledger = []

    def evaluate(phase, scenario, policies, seeds, costs=None):
        case = scenarios[scenario]
        observations = []
        for seed in seeds:
            stream = arrivals(tasks, seed, case, data.pool.premium)
            cancel = case["cancel"]
            shared = dict(**params, slots=case["slots"], seed=seed,
                          cancel=cancel*1000 if cancel is not None else None)
            for p in policies:
                if p in SIMPLE:
                    router = Rule(p, **shared, stats=stats, reference=refs.get(p))
                elif p == "matched_grid":
                    router = Matched(table, **shared, cutoffs=cutoffs)
                else:
                    router = Scheduler(policy=p, **shared, cutoffs=cutoffs)
                if phase == "explore" and seed in old[1:1+cfg["profile_passes"]]:
                    router = Timed(router, samples[p], prompts, model, p in POLICIES)
                traffic = stream if costs is None else [
                    replace(t, overhead=costs[p][prompts[id(t.scores)][0]]) for t in stream]
                result = simulate(traffic, router, pct)
                reconcile(result, data.pool, pct)
                observations.append(dict(phase=phase, scenario=scenario, seed=seed, policy=p, **result))
        if phase == "explore":
            compare_old(observations, week5 / "queue_runs.csv")
        ledger.extend(observations)
        metrics = summarize(observations, policies, seeds, cfg)
        print(phase, scenario, {p: round(r["success_pct"], 2) for p, r in metrics.items()}, flush=True)
        return metrics

    explore = evaluate("explore", primary, ALL, old)
    control = max(SIMPLE, key=lambda p: explore[p]["success_pct"])
    costs, profile_ms = {}, {}
    for p, observations in samples.items():
        ns = np.array(observations)
        if ns.shape != (len(tasks), cfg["profile_passes"]) or ns.min() <= 0:
            raise ValueError("Incomplete overhead measurements")
        costs[p] = np.rint(np.median(ns, axis=1)/1000).astype(int).tolist()
        profile_ms[p] = dict(p50=float(np.median(ns)/1e6), p95=float(np.percentile(ns, 95)/1e6))
    # Save the comparison and its exact inputs before generating any new streams.
    sources = ["configs/v2/baselines.toml", "src/agenthub/experiments/benchmark.py",
               "src/agenthub/experiments/baselines.py", "src/agenthub/experiments/locked_eval.py"]
    protocol = dict(parent=PROTOCOL, sha256={p: checksum(root/p) for p in sources},
                    timing=timing["sha256"], selected=control, fresh_start=fresh.start,
                    streams=len(fresh), explore=explore)
    write_json(out / "selection.json", protocol)
    print("Selected prompt-free comparator:", control, flush=True)
    result = evaluate("fresh", primary, ALL, fresh)
    effect = result[control]
    passed = effect["mean_pp"] >= cfg["minimum_gain_pp"] and effect["low_pp"] > 0
    subset = tuple(dict.fromkeys((control, "empirical", "matched_grid", *POLICIES)))
    stress = {k: evaluate("fresh", k, subset, fresh) for k in scenarios if k != primary}
    measured = evaluate("measured", primary, ALL, fresh, costs)
    write_table(out / "runs.csv", ledger)
    write_json(out / "results.json", dict(control=control, primary=result, stress=stress,
        measured=measured, profile_ms=profile_ms, passed=passed, runs=len(ledger),
        selection_sha256=checksum(out / "selection.json"), ledger_sha256=checksum(out / "runs.csv")))
