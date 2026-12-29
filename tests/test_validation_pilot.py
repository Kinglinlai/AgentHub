"""Check the published ledgers without GPU dependencies or original prompts."""
from collections import defaultdict
import csv
from pathlib import Path
from statistics import mean
from xml.etree import ElementTree

import numpy as np
import pytest

from agenthub.experiments.queue_pilot import POLICIES, cases, forecasts, paired_interval, pilot_seeds
from agenthub.experiments.source import checksum
from agenthub.experiments.validation import encoder_files, read, settings

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports/v2"


def ledger(name):
    with (REPORT / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_no_implicit_network_and_corrupt_model_fails(tmp_path):
    cfg = settings(ROOT, "semantics")
    with pytest.raises(FileNotFoundError):
        encoder_files(tmp_path, cfg, False)
    (tmp_path / "minilm" / cfg["revision"] / "config.json").write_text("changed")
    with pytest.raises(ValueError, match="checksum"):
        encoder_files(tmp_path, cfg, False)


def test_grid_is_monotone_and_anchored():
    x = np.array([[0.], [1.]])
    weights = np.array([[[0., 3.]], [[1., -1.]], [[0., 0.]]])
    scores = forecasts(x, weights)
    assert np.all(np.diff(scores, axis=2) >= 0)
    assert np.allclose(scores[:, :, -1], .5)


def test_validation_and_final_traffic_are_disjoint():
    cfg = settings(ROOT, "queues")
    lock = settings(ROOT, "frozen_queue")
    assert cfg["reserved_start"] == lock["seed_start"]
    assert cfg["reserved_runs"] == lock["seed_count"]
    assert not set(pilot_seeds(cfg)).intersection(range(lock["seed_start"], lock["seed_start"] + 30))
    with pytest.raises(ValueError):
        pilot_seeds(cfg | {"reserved_start": cfg["pilot_start"]})
    for name, expected in lock["sha256"].items():
        if not name.startswith("data/"):
            assert checksum(ROOT / name) == expected


def test_semantic_costs_and_decision():
    result = read(REPORT / "semantics.json")
    cfg = settings(ROOT, "semantics")
    groups = defaultdict(list)
    for r in ledger("semantic_orders.csv"):
        assert int(r["successes"]) <= int(r["uncharged_successes"]) <= int(r["n"]) == 523
        assert int(r["credits"]) <= int(r["cap"]) == 835
        model = "mlp_" + r["train_seed"] if r["model"] == "mlp" else r["model"]
        groups[model, r["pool"] + "_" + r["rule"]].append(r)
    assert len(groups) == (len(cfg["mlp_seeds"]) + 2) * 4
    for (model, run), rows in groups.items():
        assert {int(r["order_seed"]) for r in rows} == set(range(1000, 1030))
        assert len(rows) == 30
        stats = result["results"][model][run]
        for field, count in (("raw_pct", "uncharged_successes"), ("success_pct", "successes")):
            assert stats[field] == pytest.approx(mean(int(r[count]) for r in rows) / 5.23)
    sem, numeric = (result["results"][name] for name in ("semantic", "numeric"))
    delta = sem["pool_4_gain"]["success_pct"] - numeric["pool_4_gain"]["success_pct"]
    passed = delta >= cfg["minimum_gain_pp"] and sem["p95_ms"] <= cfg["maximum_p95_ms"]
    assert result["selected"] == ("semantic" if passed else "numeric")
    bins = ledger("semantic_calibration.csv")
    assert sum(int(b["n"]) for b in bins) == 2 * 4 * 523
    assert read(REPORT / "dispatch.json")["unlimited_matches"] == 30


def test_queue_ledgers_and_paired_intervals():
    report = read(REPORT / "queue_pilot.json")
    cfg = settings(ROOT, "queues")
    seeds = set(pilot_seeds(cfg))
    groups = defaultdict(list)
    for r in ledger("queue_runs.csv"):
        calls = {k[6:]: int(v) for k, v in r.items() if k.startswith("calls_")}
        n = int(r["n"])
        assert sum(int(r[k]) for k in ("success", "wrong", "timeout", "expired")) == n == 523
        assert int(r["premium"]) <= 156 and sum(calls.values()) == n - int(r["expired"])
        assert sum(calls.values()) + 2 * int(r["premium"]) == int(r["credits"]) <= int(r["cap"])
        assert all(0 <= float(r["util_" + m]) <= 1 for m in calls)
        assert float(r["success_pct"]) == 100 * int(r["success"]) / n
        groups[r["scenario"]].append(dict(seed=int(r["seed"]), policy=r["policy"],
                                          success_pct=float(r["success_pct"])))
    assert groups.keys() == cases(cfg).keys()
    assert sum(map(len, groups.values())) == report["runs"] == 810
    for name, rows in groups.items():
        scenario = report["scenarios"][name]
        for p in POLICIES:
            subset = [r for r in rows if r["policy"] == p]
            assert {r["seed"] for r in subset} == seeds
            assert mean(r["success_pct"] for r in subset) == scenario["metrics"][p]["success_pct"]
        assert paired_interval(rows, report["control"], cfg) == scenario["paired_vs_control"]
    primary = report["scenarios"]["primary"]
    assert max(("fixed", "least_loaded"), key=lambda p: primary["metrics"][p]["success_pct"]) == report["control"]
    assert report["budget_violations"] == 0
    ElementTree.parse(REPORT / "queue_effects.svg")
