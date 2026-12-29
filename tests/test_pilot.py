import tomllib
from dataclasses import replace
from pathlib import Path
from random import Random

from agenthub.core import Budget, Request, Worker
from agenthub.experiments.pilot import evaluate, make_policies
from agenthub.experiments.replay import Example, Outcome

CFG = tomllib.loads((Path(__file__).parents[1] / "configs/pilot.toml").read_text())
FAST = Outcome(1, 0.25)
SLOW = Outcome(1, 0.75)
WRONG = Outcome(0, 0.1)


def test_fit_only_deadline_and_reproducibility():
    fit = [Example(Request(f"fit{i}", "binary"), FAST, FAST) for i in range(10)]
    validation = [Example(Request(f"v{i}", "binary"), SLOW, FAST) for i in range(10)]
    cfg = CFG | {"orders": 2}
    result, rows = evaluate(fit, validation, cfg)
    assert (result, rows) == evaluate(fit, validation, cfg)
    assert result["deadline_s"] == 0.25
    assert result["primary"]["cells"]["premium_only"] == 10
    assert result["accuracy_only"]["cells"]["both"] == 10
    assert result["primary"]["caps"]["30"]["oracle"]["successes"] == 3
    assert result["primary"]["caps"]["30"]["headroom_pp"] == 0
    assert not any(result["gate"].values())
    assert all(r["credits"] == r["n"] + 2 * r["premium"] <= r["cap"] for r in rows)
    assert len(rows) == 4 * (5 + 3) * 2


def test_family_shrinkage_and_unknown_group():
    fit = [Example(Request("q", "bad"), FAST, WRONG),
           Example(Request("r", "good"), WRONG, FAST),
           Example(Request("s", "good"), WRONG, FAST)]
    policy = make_policies(fit, 1, 1)["family"]
    budget = Budget.start(3, 100)
    assert policy(Request("x", "unknown"), budget, Random(0)) is Worker.PREMIUM
    assert policy(Request("x", "good"), budget, Random(0)) is Worker.PREMIUM
    assert policy(Request("x", "bad"), budget, Random(0)) is Worker.STANDARD


def test_new_validation_labels_cannot_change_static_routing():
    fit = [Example(Request(f"fit{i}", "choice"), WRONG, FAST) for i in range(10)]
    cfg = CFG | {"orders": 1}
    validation = [Example(Request("v" * i, "choice"), FAST, FAST) for i in range(1, 11)]
    modified = [replace(x, premium=SLOW) for x in validation]
    a, original = evaluate(fit, validation, cfg)
    b, changed = evaluate(fit, modified, cfg)
    assert a["deadline_s"] == b["deadline_s"]
    assert a["primary"]["cells"] != b["primary"]["cells"]
    assert [r["credits"] for r in original] == [r["credits"] for r in changed]
