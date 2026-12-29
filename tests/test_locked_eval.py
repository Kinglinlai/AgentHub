"""Unit checks and independent reconciliation of the week 5 published aggregates."""

from collections import defaultdict
import csv
from pathlib import Path
from statistics import mean, quantiles
from xml.etree import ElementTree

import numpy as np
import pytest

from agenthub.experiments.develop import write_json
from agenthub.experiments.locked_eval import PROTOCOL, decide, profile, reconcile
from agenthub.experiments.pool_replay import panel
from agenthub.experiments.pool_data import Row
from agenthub.experiments.prepare import digest
from agenthub.experiments.queue_pilot import POLICIES, cases, paired_interval
from agenthub.experiments.replay import Outcome
from agenthub.experiments.source import checksum
from agenthub.experiments.transfer import count_wins, eligible, transfer
from agenthub.experiments.validation import read, settings, verify_file
from agenthub.core import Request
from agenthub.pools import Pool

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports/v2/week5"


def ledger(name):
    with (OUT / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_filter_whole_prompts_before_transfer():
    prompts = ("one", "missing", "corrupt", "duplicate")
    reserved = {digest(s) for s in prompts}
    records = [(p, m, 1, .1) for p in prompts for m in ("a", "b")
               if p != "missing" or m != "b"]
    records.extend([("Duplicate ", "b", 1, .2), ("never reserved", "a", 1, .2)])
    records[3] = ("corrupt", "a", 0, float("nan"))
    rows, reasons = eligible(records, reserved, ("a", "b"))
    assert [r.request.prompt for r in rows] == ["one"]
    assert reasons == dict(missing=1, invalid=1, ambiguous=1)


def test_tied_scores_and_duplicate_draws_replay_with_fresh_budgets():
    pool = Pool(("a",), ("b",))
    rows = [Row(Request(str(i)), {"a": Outcome(0, .1), "b": Outcome(1, .5)}) for i in range(10)]
    scores = {r.request: {"a": .25, "b": .5} for r in rows}
    cfg = dict(deadline_s=.5, primary_percent=30)
    p = panel(rows, pool, scores, {"length": [1], "gain": [.25]}, cfg)
    for indices in (list(range(10)), [0]*10, [3, 2, 3, 2, 0]):
        for seed in range(5):
            trace = p.trace(indices, "gain", cfg, seed)
            assert count_wins(p, indices, "gain", .5, 30, seed) == sum(r.reward for r in trace)
            assert trace[-1].credits_left == 0


def test_transfer_charges_numpy_timings_and_writes_native_counts(tmp_path):
    cfg = settings(ROOT, "week5")["transfer"]
    cfg.update(minimum=1, orders=2, bootstrap_draws=3, deadline_ms=500)
    rows = [Row(Request(str(i)), {"a": Outcome(1, .5), "b": Outcome(1, .1)}) for i in range(10)]
    scores = {r.request: {"a": .25, "b": .5} for r in rows}
    ref = dict(standard=["a"], premium=["b"], length=[1], gain=[.25])
    selection = dict(calibrations={cfg["candidate"]: ref, cfg["baseline"]: ref})
    result = transfer(rows, np.ones(10), scores, selection, cfg, 30, tmp_path)
    write_json(tmp_path / "test.json", result)
    saved = read(tmp_path / "test.json")
    assert saved["results"][cfg["candidate"]]["gain"]["mean_timeouts"] == 7
    assert saved["primary"]["ties"] == 2
    assert saved["primary"]["high_pp"] == saved["primary"]["low_pp"] == 0


@pytest.mark.parametrize("gain,low,violations,selected", [
    (2., .01, 0, "aware"), (1.999, .01, 0, "least_loaded"),
    (4., 0., 0, "least_loaded"), (4., 1., 1, "least_loaded")])
def test_gate_requires_all_three(gain, low, violations, selected):
    outcome = decide(dict(mean_pp=gain, low_pp=low), settings(ROOT, "queues"),
                     settings(ROOT, "frozen_queue"), violations)
    assert outcome["selected"] == selected


def test_transfer_lock_and_receipt(tmp_path):
    verify_file(ROOT / "configs/v2/week5.toml", PROTOCOL)
    changed = tmp_path / "modified.toml"
    changed.write_text("version = 99")
    with pytest.raises(ValueError, match="checksum"):
        verify_file(changed, PROTOCOL)
    receipt = read(OUT / "receipt.json")
    assert receipt["protocol_sha256"] == PROTOCOL
    assert receipt["selected"] == read(OUT / "queue.json")["selected"]
    assert set(receipt["outputs"]) == {"queue.json", "queue_runs.csv", "coverage.json",
                                      "transfer.json", "transfer_runs.csv", "transfer_bootstrap.csv"}
    assert set(receipt["source"]) == {"locked_eval.py", "transfer.py"}
    for name, value in receipt["outputs"].items():
        assert checksum(OUT / name) == value
    for name, value in receipt["source"].items():
        assert checksum(ROOT / "src/agenthub/experiments" / name) == value


def test_cached_overhead_is_paired_by_prompt_and_protocol(tmp_path):
    path = tmp_path / "timing.json"
    rows = [Row(Request(s), {}) for s in ("first", "second")]
    cfg = dict(timing_passes=3)
    saved = dict(ids=[digest(r.request.prompt) for r in rows], protocol=PROTOCOL,
                 passes_ns=[[1000, 7000], [2000, 9000], [3000, 8000]])
    write_json(path, saved)
    values, _ = profile(rows, path, cfg, None, None)
    assert values.tolist() == [2., 8.]
    with pytest.raises(ValueError, match="Incompatible"):
        profile(rows[::-1], path, cfg, None, None)
    write_json(path, saved | {"protocol": "superseded"})
    with pytest.raises(ValueError, match="Incompatible"):
        profile(rows, path, cfg, None, None)


def test_all_reserved_traffic_and_paired_intervals():
    cfg, lock = settings(ROOT, "queues"), settings(ROOT, "frozen_queue")
    pool = Pool.from_registry(settings(ROOT, "pools")["models"][:4])
    results = read(OUT / "queue.json")
    assert results["control"] == lock["comparator"]
    groups = defaultdict(list)
    for raw in ledger("queue_runs.csv"):
        row = {k: v if k in ("scenario", "policy") else float(v) for k, v in raw.items()}
        assert row["n"] == 2150 and row["cap"] == 3440
        assert row["success_pct"] == 100 * row["success"] / row["n"]
        assert row["premium"] <= 645
        assert 0 <= row["p50_ms"] <= row["p95_ms"] <= row["p99_ms"] <= 502
        assert all(0 <= row["util_" + m] <= 1 for m in pool.standard + pool.premium)
        reconcile(row, pool, 30)
        groups[row["scenario"]].append(row)
    with pytest.raises(ValueError, match="accounting"):
        reconcile(row | {"credits": row["credits"] + 1}, pool, 30)
    assert groups.keys() == cases(cfg).keys()
    for scenario, rows in groups.items():
        summary = results["scenarios"][scenario]
        for p in POLICIES:
            subset = [r for r in rows if r["policy"] == p]
            assert {r["seed"] for r in subset} == set(range(81000, 81030))
            assert len(subset) == 30
            for metric in ("credits", "success_pct", "wait_ms", "late_work_s"):
                assert mean(r[metric] for r in subset) == pytest.approx(summary["metrics"][p][metric])
        assert paired_interval(rows, lock["comparator"], cfg) == summary["paired_vs_control"]
        assert paired_interval(rows, "fixed", cfg) == summary["paired_vs_fixed"]
    assert results["streams"] == sum(map(len, groups.values())) == 810
    assert results["budget_violations"] == 0
    chart = ElementTree.parse(OUT / "effects.svg")
    assert len(chart.findall(".//{*}circle")) == len(groups)
    effect = results["scenarios"]["primary"]["paired_vs_control"]
    assert results["selected"] == decide(effect, cfg, lock, 0)["selected"]


def test_unqueued_transfer_totals_and_interval():
    settings5 = settings(ROOT, "week5")["transfer"]
    report = read(OUT / "transfer.json")
    coverage = read(OUT / "coverage.json")["gsm8k"]
    assert report["eligible"] and report["n"] == coverage["usable"] == 500
    assert coverage["train_test_overlap"] == 0 and coverage["excluded"] == {}
    assert report["deadline_ms"] == settings5["deadline_ms"] == 5942
    scores = defaultdict(dict)
    for row in ledger("transfer_runs.csv"):
        assert int(row["n"]) == sum(int(v) for k, v in row.items() if k.startswith("calls_")) == 500
        assert int(row["credits"]) == 500 + 2 * int(row["premium"]) == int(row["cap"]) == 800
        group = scores[row["pool"], row["policy"]]
        seed = int(row["order_seed"])
        assert seed not in group
        group[seed] = int(row["successes"])/5
    assert len(scores) == 4
    for (key, rule), rates in scores.items():
        assert set(rates) == set(range(91000, 91030))
        assert mean(rates.values()) == pytest.approx(report["results"][key][rule]["success_pct"])
    effect = report["primary"]
    pool, pair = scores["pool_4", "gain"], scores["pair_3", "gain"]
    delta = [pool[s] - pair[s] for s in pool]
    assert mean(delta) == pytest.approx(effect["mean_pp"])
    assert sum(v > 0 for v in delta) == effect["wins"]
    assert delta.count(0) == effect["ties"]
    draws = [float(r["difference_pp"]) for r in ledger("transfer_bootstrap.csv")]
    assert len(draws) == settings5["bootstrap_draws"] == 1000
    q = quantiles(draws, n=200, method="inclusive")
    assert (q[4], q[194]) == (effect["low_pp"], effect["high_pp"])
