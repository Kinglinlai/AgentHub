"""An extracted checkout must still support the demo and figures with no model data."""

import csv
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
from statistics import median
from xml.etree import ElementTree

import pytest

from agenthub.fixture import check
from agenthub.showcase import build, read, throughput


ROOT = Path(__file__).resolve().parents[1]
V2 = ROOT/"reports/v2"
W8 = V2/"week8"


def test_download_free_fixture_reconciles_release_and_debits():
    scores, rows, spend, cap = check()
    assert len(rows)==10 and sum(r["credits"] for r in rows)==spend==cap==16
    assert sum(r["credits"]==3 for r in rows)==3
    assert rows[0]["finished"]==502000 and rows[0]["released"]==rows[4]["issued"]==602000
    assert rows[0]["status"]=="timeout"
    assert scores["aware"]==sum(r["status"]=="correct" for r in rows)==6
    assert scores["least_loaded"]==6 and scores["fixed"]==3


class Offline(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.refs = [], []

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if "id" in data:
            self.ids.append(data["id"])
        if "href" in data:
            self.refs.append(data["href"])
        assert "src" not in data


def test_case_study_regenerates_without_data_and_embeds_all_figures(tmp_path):
    inputs = ("study/spend.csv","v2/summary.json","v2/semantics.json",
              "v2/week5/queue.json","v2/week5/transfer.json","v2/baselines/results.json","v2/week7/decision.json",
              "v2/week7/recovery_indexed.json","v2/week7/parity.json","v2/week8/sweep.csv","v2/week8/rebuild.json")
    for name in inputs:
        path = tmp_path/"reports"/name
        path.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(ROOT/"reports"/name,path)
    build(tmp_path)
    page = (tmp_path/"reports/v2/AgentHub.html").read_text(encoding="utf-8")
    assert page==(V2/"AgentHub.html").read_text(encoding="utf-8")
    parser = Offline()
    parser.feed(page)
    assert len(parser.ids)==len(set(parser.ids))
    assert parser.refs and all(r.startswith("#") and r[1:] in parser.ids for r in parser.refs)
    assert "fetch(" not in page and "url(" not in page
    for name in ("pool","spend","latency","useful","release"):
        figure = (W8/(name+".svg")).read_text(encoding="utf-8")
        assert figure in page
        assert ElementTree.fromstring(figure).find("{*}desc").text
    scenarios = json.loads(re.search(r"const cases = (.+);",page).group(1))
    queue = read(V2/"week5/queue.json")
    assert scenarios.keys()==queue["scenarios"].keys()
    for k,v in scenarios.items():
        evidence = queue["scenarios"][k]
        assert v["gain"]==evidence["paired_vs_control"]["mean_pp"]
        assert v["values"]==[evidence["metrics"][p]["success_pct"] for p in ("aware","least_loaded","fixed")]


def test_release_measurements_and_demo_constraints():
    audit = read(W8/"rebuild.json")
    assert len(audit["deterministic"])==40
    assert audit["reference"]["selected_scorer"]==audit["fresh"]["selected_scorer"]=="numeric"
    assert audit["reference"]["selected_scheduler"]==audit["fresh"]["selected_scheduler"]=="aware"
    assert audit["fresh"]["primary"]["low_pp"]>0
    for report in audit["fresh"]["parity"].values():
        assert report["mismatches"]==0 and report["counts"]["tasks"]==2150
    assert len(audit["demo"]["runs"])==3 and audit["demo"]["passed"]
    for r in audit["demo"]["runs"]:
        assert r["seconds"]<=60 and r["peak_mib"]<=512
        assert r["live"]["attempts"]==r["live"]["debits"]==r["live"]["feedback"]==102
        assert r["cached_decisions"]==40
    with (W8/"sweep.csv").open(encoding="utf-8",newline="") as stream:
        rows=list(csv.DictReader(stream))
    assert len(rows)==10
    for row in rows:
        assert int(row["scheduled"])==60*int(row["rate"])
        assert row["accounting"]==row["pass_generator"]=="True"
        assert row["attempts"]==row["debits"]==row["feedback"]
        assert row["run"]=="release"
    with pytest.raises(ValueError):
        throughput(rows[:-1])
    with (W8/"boundary.csv").open(encoding="utf-8",newline="") as stream:
        repeated=list(csv.DictReader(stream))
    assert repeated[:2]==[r for r in rows if r["rate"]=="80"]
    assert len(repeated)==10
    for name, stats in audit["repeated_80"].items():
        subset=[r for r in repeated if r["mode"]==name]
        assert [int(r["trial"]) for r in subset]==[1,2,3,4,5]
        assert sum(r["ok"]=="True" for r in subset)==stats["passed"]
        assert (stats["passed"]>=4)==stats["qualified"]
        assert sum(int(r["on_time"]) for r in subset)==stats["on_time"]
        assert median(float(r["p95_ms"]) for r in subset)==stats["median_p95_ms"]
        assert all(r["accounting"]==r["pass_generator"]=="True" for r in subset)
    with (V2/"week7/load.csv").open(encoding="utf-8",newline="") as stream:
        measured=[r for r in csv.DictReader(stream) if r["run"]=="boundary"
                  and r["mode"]=="indexed" and r["rate"]=="80"]
    assert sum(int(r["on_time"]) for r in measured)==24000
    assert round(median(float(r["p95_ms"]) for r in measured))==393
    assert sum(r["ok"]=="True" for r in measured)==4


def test_resume_cpu_comparison_holds_at_matched_success():
    for path, expected in ((V2/"week7/load.csv",53), (W8/"sweep.csv",51)):
        with path.open(encoding="utf-8", newline="") as stream:
            rows = [r for r in csv.DictReader(stream)
                    if r["rate"]=="40" and r["run"] in {"boundary","release"}]
        assert len(rows)==(10 if expected==53 else 2)
        assert all(int(r["on_time"])==int(r["scheduled"])==2400 for r in rows)
        original, indexed = (median(float(r["broker_cpu_s"]) for r in rows if r["mode"]==mode)
                             for mode in ("baseline","indexed"))
        assert round(100*(1-indexed/original))==expected
