"""Checks for the prompt-free policies and the supplemental paired traffic study."""

from collections import defaultdict
import csv
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from agenthub.core import Budget, Worker
from agenthub.experiments.baselines import SIMPLE, Record, Rule, records
from agenthub.experiments.benchmark import ALL, Matched, compare_old, ranges, summarize
from agenthub.experiments.locked_eval import PROTOCOL, reconcile
from agenthub.experiments.queue_pilot import POLICIES, cases
from agenthub.experiments.queueing import ServiceHistory, Traffic, simulate
from agenthub.experiments.validation import read, settings, verify_file
from agenthub.pools import Pool

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports/v2/baselines"


def test_history_uses_only_fit_and_includes_ties():
    data = SimpleNamespace(nfit=3, names=["a"], times=np.array([[.03], [.02], [.01], [.001]]),
                           correct=np.array([[True], [True], [False], [True]]))
    r = records(data)["a"]
    assert r == Record((10000, 20000, 30000), (20000, 30000))
    assert r.score(19999, True) == 0
    assert r.score(20000, True) == 1/3
    assert r.score(20000, False) == 4/9
    assert r.score(-1, False) == 0


def make(policy):
    stats = {"a": Record((10,), (10,)), "b": Record((20,), (20,)), "c": Record((5,), (5,))}
    shared = dict(pool=Pool(("a", "b"), ("c",)), grid=[25], seed=10, slots=1, cancel=10,
                  histories={m: ServiceHistory(v.times) for m, v in stats.items()})
    if policy == "matched_grid":
        return Matched({m: [1.] for m in stats}, **shared, cutoffs=[0])
    return Rule(policy, **shared, stats=stats, reference=[0])


@pytest.mark.parametrize("policy", [*SIMPLE, "matched_grid"])
def test_no_prompt_scores_or_overspending_under_contention(policy):
    tasks = [Traffic(i, 0, None, {m: (True, 30) for m in "abc"}) for i in range(60)]
    router = make(policy)
    result = simulate(tasks, router, 30)
    reconcile(result, router.pool, 30)
    assert result["premium"] <= 18
    assert result == simulate(tasks, make(policy), 30)
    assert simulate(tasks, make(policy), 0)["premium"] == 0


def test_rotation_weights_and_completion_order():
    empty = {m: {} for m in "abc"}
    for policy, expected in (("round_robin", 6), ("weighted", 8)):
        rule = make(policy)
        picks = [rule.choose(None, Budget.start(12, 0), 0, 25, empty, empty)[1] for _ in range(12)]
        assert picks.count("a") == expected
    rule = make("shortest")
    assert rule.choose(None, Budget.start(10, 30), 0, 25, empty, empty) == (Worker.PREMIUM, "c")
    busy = dict(empty, a={1: (0, 25)})
    waiting = dict(empty, a={2: 25})
    assert rule.choose(None, Budget.start(10, 0), 0, 25, busy, waiting) == (Worker.STANDARD, "b")


def test_reject_overlap_missing_and_duplicate_pairs():
    cfg = settings(ROOT, "baselines")
    lock = settings(ROOT, "frozen_queue")
    queue = settings(ROOT, "queues")
    for seed in (queue["pilot_start"], lock["seed_start"]):
        with pytest.raises(ValueError, match="overlapping"):
            ranges(dict(cfg, fresh_start=seed), lock, queue)
    row = dict(policy="aware", seed=1)
    for rows in ([row], [row, row]):
        with pytest.raises(ValueError, match="one observation"):
            summarize(rows, ("aware", "random"), [1], cfg)


def test_rebuild_all_comparisons_and_reconcile_published_runs():
    cfg = settings(ROOT, "baselines")
    queue = settings(ROOT, "queues")
    old, fresh = ranges(cfg, settings(ROOT, "frozen_queue"), queue)
    pool = Pool.from_registry(settings(ROOT, "pools")["models"][:4])
    selection, result = read(OUT/"selection.json"), read(OUT/"results.json")
    assert selection["parent"] == PROTOCOL
    for name, digest in selection["sha256"].items():
        verify_file(ROOT/name, digest)
    verify_file(OUT/"selection.json", result["selection_sha256"])
    verify_file(OUT/"runs.csv", result["ledger_sha256"])
    comparator = max(SIMPLE, key=lambda k: selection["explore"][k]["success_pct"])
    assert comparator == result["control"] == selection["selected"]
    assert selection["fresh_start"] == fresh.start and selection["streams"] == len(fresh)
    groups = defaultdict(list)
    with (OUT/"runs.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            for k in ("seed", "n", "cap", "credits", "premium", "success", "wrong", "timeout",
                      "expired", *("calls_"+m for m in pool.standard + pool.premium)):
                row[k] = int(row[k])
            row["success_pct"] = float(row["success_pct"])
            assert row["n"] == 2150 and row["success_pct"] == 100*row["success"]/row["n"]
            reconcile(row, pool, 30)
            groups[row["phase"], row["scenario"]].append(row)
    assert result["runs"] == sum(map(len, groups.values()))
    compare_old(groups["explore", "primary"], ROOT/"reports/v2/week5/queue_runs.csv")
    assert set(result["stress"]) == set(cases(queue)) - {"primary"}
    controls = tuple(dict.fromkeys((comparator, "empirical", "matched_grid", *POLICIES)))
    for scenario, metrics in result["stress"].items():
        assert summarize(groups.pop(("fresh", scenario)), controls, fresh, cfg) == metrics
    for phase, metrics in (("explore", selection["explore"]), ("fresh", result["primary"]),
                           ("measured", result["measured"])):
        seeds = old if phase == "explore" else fresh
        assert summarize(groups.pop((phase, "primary")), ALL, seeds, cfg) == metrics
    assert not groups
    effect = result["primary"][comparator]
    assert result["passed"] == (effect["mean_pp"] >= cfg["minimum_gain_pp"] and effect["low_pp"] > 0)
    for p in ALL:
        times = result["profile_ms"][p]
        assert 0 < times["p50"] <= times["p95"]
