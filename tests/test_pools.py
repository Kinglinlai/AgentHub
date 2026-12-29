"""No benchmark download or CUDA required."""

import csv
import json
from pathlib import Path
from statistics import mean
import tomllib

import duckdb
import pytest

from agenthub.core import Request
from agenthub.experiments.pool_data import Row, common_rows, transfer_audit
from agenthub.experiments.pool_replay import cutoffs, panel
from agenthub.experiments.pool_selection import candidates, paired, select
from agenthub.experiments.prepare import Pair, digest
from agenthub.experiments.replay import Outcome
from agenthub.experiments.source import checksum
from agenthub.pools import NumericRouter, Pool


ROOT = Path(__file__).resolve().parents[1]
CFG = {"deadline_s": .502, "primary_percent": 30}


def test_transfer_never_queries_test_labels_and_removes_overlap(tmp_path):
    # A test parquet with NO performance or timing columns.
    with duckdb.connect() as db:
        db.execute("""CREATE TABLE items AS
            SELECT 'gsm8k' AS task_name, 'GSM8K' AS metric, prompt AS query, model_name,
                   1 AS performance, 1.0::DOUBLE AS response_time
            FROM (VALUES ('fit'), ('repeat')) t(prompt) CROSS JOIN (VALUES ('a'), ('b')) m(model_name)""")
        db.execute("COPY items TO ? (FORMAT PARQUET)", [str(tmp_path / "train.parquet")])
        db.execute("""COPY (
            SELECT 'gsm8k' task_name, 'GSM8K' metric, prompt AS query, model_name
            FROM (VALUES ('hold'), ('  REPEAT '), ('shared'), ('partial')) t(prompt)
            CROSS JOIN (VALUES ('a'), ('b')) m(model_name)
            WHERE prompt != 'partial' OR model_name='a'
            UNION ALL SELECT 'mc', 'em_mc', 'Shared', 'a'
        ) TO ? (FORMAT PARQUET)""", [str(tmp_path / "test.parquet")])
        report, reserved = transfer_audit(db, tmp_path, ("a", "b"), 80)
    assert reserved == {"train": [digest("fit")], "test": [digest("hold")]}
    assert report["proposed_deadline_s"] == 1
    assert report["train_test_overlap"] == 1
    assert report["coverage"]["test"]["incomplete_or_duplicate"] == 1
    assert report["coverage"]["test"]["cross_task_overlap"] == 1


def test_common_sample_filters_missing_duplicate_invalid_and_wrong_task():
    pairs, records = {}, []
    for text in ("retained", "missing", "invalid", "duplicate"):
        pairs[digest(text)] = Pair("task", None, digest(text), text)
        records.append(("task", None, text, "a", 1, .25))
        records.append(("wrong" if text == "missing" else "task", None, text, "b", 0,
                        float("nan") if text == "invalid" else 1))
    records.append(records[-1])
    rows, audit = common_rows(records, pairs, {k: "fit" for k in pairs}, ("a", "b"))
    assert [r.request.prompt for r in rows["fit"]] == ["retained"]
    assert audit["excluded"]["fit"] == 3
    assert audit["by_model"]["b"]["duplicate"] == 1
    assert audit["by_model"]["b"]["invalid"] == 1


def test_prices_and_ties_follow_registry():
    config = tomllib.loads((ROOT / "configs/v2/pools.toml").read_text())
    pairs, larger, stress = candidates(config)
    assert len(pairs) == 4 and len(larger["pool_18"].standard) == 6
    assert len(stress["repriced_18"].standard) == 1
    p = Pool(("b", "a"), ("z",))
    assert p.offer({"a": .5, "b": .5, "z": .2}).standard == "b"
    with pytest.raises(ValueError):
        Pool(("a",), ("a",))
    with pytest.raises(ValueError):
        Pool.from_registry([dict(id="a", credits=1), dict(id="b", credits=2)])
    with pytest.raises(ValueError):
        p.offer({"a": .5, "b": float("nan"), "z": .3})


def test_oracle_and_replay_do_not_share_information():
    pool = Pool(("a", "b"), ("c", "d"))
    qs = [Request(str(i)) for i in range(10)]
    forecasts = {r: dict(a=.5, b=.1, c=.6, d=.2) for r in qs}
    refs = cutoffs(pool, {Request("historical"): forecasts[qs[0]]})

    def build(hidden):
        rows = [Row(r, dict(a=Outcome(0, .2), b=Outcome(hidden, .5),
                            c=Outcome(1, .502), d=Outcome(1, 1))) for r in qs]
        return panel(rows, pool, forecasts, refs, CFG)

    first, other = build(0), build(1)
    assert first.ceiling == 3 and other.ceiling == 10
    for rule in ("gain", "length", "cheap"):
        args = range(10), rule, CFG, 42
        assert first.trace(*args) == other.trace(*args)
        r = first.run(*args)
        assert r["successes"] == r["premium"] == (0 if rule == "cheap" else 3)
        assert r["credits"] == 10 + 2 * r["premium"]
        assert r["timeouts"] == 0
        assert r["calls"].keys() <= {"a", "c"}


def test_prefer_smallest_within_margin_and_break_pair_tie_by_spend():
    scores = {k: dict(success_pct=s, mean_credits=c) for k, s, c in (
        ("a", 68, 10), ("b", 68, 9), ("c", 68.5, 10), ("d", 68.5, 9))}
    assert select(["a", "b"], ["c", "d"], scores, .5) == ("b", "c", "b")
    assert select(["a", "b"], ["c", "d"], scores, .4) == ("b", "c", "c")
    with pytest.raises(ValueError, match="Unmatched"):
        paired([dict(order_seed=3)], [dict(order_seed=4)])


def test_published_v2_ledger_and_regression():
    report = ROOT / "reports/v2"
    summary = json.loads((report / "summary.json").read_text())
    assert summary["audit_sha256"] == checksum(report / "audit.json")
    with (report / "regression.csv").open() as f:
        checks = list(csv.DictReader(f))
    assert len(checks) == 120
    for split, scenario in (("development", "primary"), ("study", "original")):
        with (ROOT / "reports" / split / "static.csv").open() as f:
            original = {(r["policy"], r["order_seed"]): r for r in csv.DictReader(f)
                        if r["scenario"] == scenario and r["quota_pct"] == "30"}
        for r in checks:
            if r["split"] == split:
                expected = original[r["policy"], r["order_seed"]]
                assert all(r[k] == expected[k] for k in ("successes", "credits", "timeouts", "premium"))
    with (report / "orders.csv").open() as f:
        runs = list(csv.DictReader(f))
    assert len(runs) == 30 * 3 * len(summary["results"])
    for key, result in summary["results"].items():
        for rule in ("cheap", "gain", "length"):
            rows = [r for r in runs if r["pool"] == key and r["policy"] == rule]
            assert {int(r["order_seed"]) for r in rows} == set(range(1000, 1030))
            for r in rows:
                calls = json.loads(r["calls"])
                assert sum(calls.values()) == int(r["n"]) == 523
                high = sum(calls.get(m, 0) for m in result["premium"])
                assert high == int(r["premium"]) <= 156
                assert int(r["credits"]) == 523 + 2 * high <= 835
            assert mean(int(r["successes"]) for r in rows) / 5.23 == pytest.approx(result[rule]["success_pct"])
    with (report / "all_pairs.csv").open() as f:
        all_pairs = list(csv.DictReader(f))
    assert len({(r["standard"], r["premium"], r["policy"]) for r in all_pairs}) == 144
    for rule, best in summary["exploratory_best_pairs"].items():
        assert max(float(r["success_pct"]) for r in all_pairs if r["policy"] == rule) == best["success_pct"]
    with (report / "switches.csv").open() as f:
        switches = list(csv.DictReader(f))
    net = sum(int(r["gained"]) - int(r["lost"]) for r in switches)
    total = sum(int(r["calls"]) for r in switches)
    assert total == 30 * 523
    assert 100 * net / total == pytest.approx(summary["results"]["pool_4"]["length_vs_pair_length"]["mean_pp"])


def test_local_v2_calibration_and_digests():
    local = ROOT / "data/local/v2"
    if not (local / "selection.json").is_file():
        pytest.skip("Run agenthub pools to build the local export")
    from agenthub.experiments.pilot import load

    audit = json.loads((ROOT / "reports/v2/audit.json").read_text())
    for name, expected in audit["sha256"].items():
        assert checksum(ROOT / name) == expected
    summary = json.loads((ROOT / "reports/v2/summary.json").read_text())
    assert checksum(local / "selection.json") == summary["selection_sha256"]
    selection = json.loads((local / "selection.json").read_text())
    assert selection["selected_pool"] == summary["selected_pool"]
    cfg = tomllib.loads((ROOT / "configs/frozen.toml").read_text())
    _, validation = load(ROOT / "data/local", cfg)
    model = NumericRouter.load(local / "numeric.json")
    estimates = {e.request: model.predict(e.request) for e in validation}
    for key, cal in selection["calibrations"].items():
        pool = Pool(tuple(cal["standard"]), tuple(cal["premium"]))
        assert cal["standard"] == summary["results"][key]["standard"]
        assert cal["premium"] == summary["results"][key]["premium"]
        assert cutoffs(pool, estimates) == {k: cal[k] for k in ("gain", "length")}
