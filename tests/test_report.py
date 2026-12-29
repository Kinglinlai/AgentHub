from html.parser import HTMLParser
from pathlib import Path
from shutil import copytree
from xml.etree import ElementTree

import pytest

from agenthub.report import build, check_trace, examples, ledger, read, sweep

ROOT = Path(__file__).resolve().parents[1]


class Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.targets, self.stack = set(), set(), []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag not in {"meta", "input", "br", "hr"}:
            self.stack.append(tag)
        if "id" in attrs:
            assert attrs["id"] not in self.ids
            self.ids.add(attrs["id"])
        if tag == "label":
            self.targets.add(attrs["for"])
        if tag == "a" and attrs["href"].startswith("#"):
            self.targets.add(attrs["href"][1:])
        assert "src" not in attrs

    def handle_endtag(self, tag):
        assert self.stack.pop() == tag


def test_both_policies_must_be_present():
    rows = [dict(scenario="original", quota_pct=30, n=10, policy="length",
                 order_seed=1, successes=6, credits=16, cap=16)]
    with pytest.raises(ValueError, match="pair"):
        sweep(rows)
    with pytest.raises(ValueError, match="duplicate"):
        sweep(rows * 2)


def test_published_metrics_from_raw_runs():
    series = sweep(ledger(ROOT / "reports/study/static.csv"))
    assert [row["cap_pct"] for row in series] == [0, 10, 30, 50, 100]
    primary = series[2]
    assert primary["wins"] == primary["orders"] == 30
    assert primary["two_point_wins"] == 1
    assert primary["length_credits"] == primary["frozen_credits"] == 3440
    assert round(primary["gain_pp"], 2) == 1.36


def test_missing_retry_cannot_be_reported_as_recovered():
    demo = ROOT / "reports/broker/demo/run1"
    rows = ledger(demo / "fault.csv")
    data = read(demo / "metrics.json")["live"]
    assert check_trace(rows, data)["recovered"] == 2
    with pytest.raises(ValueError, match="sequence"):
        check_trace([r for r in rows if r["attempt"] != "22"], data)
    rows[0]["credits"] = "2"
    with pytest.raises(ValueError, match="reconciliation"):
        check_trace(rows, data)


def test_build_from_reports_without_model_or_network(tmp_path):
    copytree(ROOT / "reports", tmp_path / "reports")
    output = tmp_path / "reports/AgentHub.html"
    output.write_text("", encoding="utf-8")
    build(tmp_path)
    doc = Document()
    html = output.read_text(encoding="utf-8")
    doc.feed(html)
    doc.close()
    assert not doc.stack and doc.targets <= doc.ids
    assert {"hit", "miss", "decision", "broker", "test", "drift"} <= doc.targets
    assert "57.10%" in html and "+1.36 pp" in html and "544 ms" in html
    assert "2,150" in html and "job020" in html and "$" not in html
    assert html.count("<svg ") == 2
    for chart in (tmp_path / "reports").rglob("*.svg"):
        ElementTree.parse(chart)


def test_demo_examples_match_export_if_present():
    if not (ROOT / "data/local/cutoffs.json").is_file():
        pytest.skip("Rebuild the local development cache to check individual decisions")
    assert examples(ROOT) == read(ROOT / "reports/broker/examples.json")
