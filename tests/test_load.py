from pathlib import Path

import pytest

from agenthub.load.driver import settings
from agenthub.load.profile import percent
from agenthub.load.report import decision, flatten, read, verify_recovery


def test_empirical_quantile_includes_misses():
    assert percent([120]*94+[1000]*6) == 1000
    assert percent([120]*95+[1000]*5) == 120
    assert percent([]) is None


def sample():
    measures = ("p95_ms","p99_ms","lag_ms","correct_pct","useful_s","driver_cpu_s","broker_cpu_s",
                "db_peak_bytes","db_growth_bytes","drain_s","utilization","expire_total_ms",
                "dispatch_total_ms","begin_wait_p95_ms","backlog_delta","rss_mib")
    return [dict.fromkeys(measures, 100) | dict(mode=m,rate=r,trial=i,pass_generator=True,
            accounting=True,ok=r==40 or m=="indexed" and i<5)
            for m in ("baseline","indexed") for r in (40,80) for i in range(1,6)]


def test_decision_rules_and_incomplete_runs():
    cfg = settings()
    rows = sample()
    out = decision(rows,cfg)
    assert out["highest_passing"] == {"baseline":40,"indexed":80}
    assert out["rate_gain"] == 1 and out["selected"]=="indexed"
    rows[-2]["ok"] = False
    assert decision(rows,cfg)["selected"]=="baseline"
    for row in rows:
        if row["mode"]=="indexed" and row["rate"]==40:
            row["p95_ms"]=75
    assert decision(rows,cfg)["selected"]=="indexed"
    rows[0]["accounting"]=False
    assert decision(rows,cfg)["selected"]=="baseline"
    with pytest.raises(ValueError,match="Incomplete"):
        decision(rows[:-1],cfg)
    rows[0]["pass_generator"]=False
    with pytest.raises(ValueError,match="generator"):
        decision(rows,cfg)


def test_published_aggregate_reconciliation():
    folder = Path(__file__).resolve().parents[1]/"reports/v2/week7"
    verify_recovery(folder)
    runs = read(folder/"trials.json")
    measured = []
    for key, s in runs["trials"].items():
        name, case = key.split("/")
        ledger = s["ledger"]
        assert ledger["attempts"] == ledger["debits"] == ledger["feedback"] == ledger["spent"]
        assert s["scheduled"]==s["rate"]*60
        assert s["correct_pct"]==round(100*s["on_time"]/s["scheduled"],3)
        assert sum(s["statuses"].values())==s["scheduled"]
        assert s["ok"]==all(s["checks"].values())
        assert s["checks"]["generator"] == (s["lag_ms"]<=25)
        assert s["checks"]["quality"] == (s["on_time"]>=.99*s["scheduled"])
        assert s["checks"]["latency"] == (s["p95_ms"]<=500)
        assert s["checks"]["backlog"] == (s["backlog_delta"]<=1)
        assert s["accounting"] and 0 <= s["utilization"] <= 1
        if (runs["launches"][name]["args"]["mode"]=="paired"
                and runs["launches"][name]["args"]["rounds"]==settings()["repeat"]):
            measured.append(flatten(name,int(case.split("-")[-1]),s))
    assert decision(measured,settings()) == read(folder/"decision.json")
    parity = read(folder/"parity.json")
    for item in parity.values():
        ledger = item["counts"]
        assert not item["mismatches"] and ledger["tasks"] == 2150
        assert ledger["attempts"] == ledger["debits"] == ledger["feedback"]
        assert ledger["spent"] == ledger["issued"]+2*ledger["premium"] <= item["cap"]
        assert ledger["pending"] == ledger["events"] == 0
        assert item["restart"]["occupied"] > 0
    for path in folder.glob("recovery*.json"):
        for trial in read(path)["trials"]:
            assert trial["unresolved"]==0 and trial["integrity"]=="ok"
            assert trial["attempts"]==trial["spent"]==trial["debits"]==trial["feedback"]
            assert trial["race"]==["rejected","success"]
            events = trial["sum_timeline"]
            assert all(a["released_ms"]<=b["issued_ms"] for a,b in zip(events,events[1:]))
