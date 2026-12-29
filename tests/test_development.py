import csv
import json
import tomllib
from dataclasses import asdict, replace
from pathlib import Path
from random import Random
from xml.etree import ElementTree

import pytest

from agenthub.core import Request, Worker
from agenthub.experiments.adaptation import disrupt, simulate
from agenthub.experiments.charts import reliability
from agenthub.experiments.pilot import load
from agenthub.experiments.replay import Example, Outcome, replay
from agenthub.experiments.source import checksum
from agenthub.experiments.train import calibration, check_export, train_pair
from agenthub.online import Correction, Thompson, exploring
from agenthub.policies import paced
from agenthub.scorer import Scorer, gain, sigmoid

S, P = Worker.STANDARD, Worker.PREMIUM
GOOD = Outcome(1, 0.4)
BAD = Outcome(0, 0.4)
STREAM = [Example(Request(f"Choose {i}\nA. Yes\nB. No", "binary"),
                  GOOD if i % 3 else BAD, GOOD if i % 4 else BAD)
          for i in range(40)]


@pytest.mark.parametrize("text", [True, False])
def test_portable_parity_fit_only_vocabulary_and_calibration(tmp_path, text):
    val = [Example(Request(f"unseenword αβ {i} YES yes yes", "other"), GOOD, BAD)
           for i in range(10)]
    model, _, scores = train_pair(STREAM, val, 1, 1, text, True, 2048)
    assert "unseenword" not in model.vocabulary
    assert bool(model.vocabulary) == text
    path = tmp_path / "model.json"
    path.write_text(json.dumps(asdict(model)), encoding="utf-8")
    restored = Scorer.load(path)
    assert check_export(restored, val, scores)[0] < 1e-10
    altered = [replace(x, standard=BAD, premium=GOOD) for x in val]
    assert train_pair(STREAM, altered, 1, 1, text, True, 2048)[0] == model
    metrics = calibration(val, scores, 1)
    for worker in metrics.values():
        assert 0 <= worker["brier"] <= 1
        assert sum(row["n"] for row in worker["bins"]) == 10
    path = tmp_path / "plot.svg"
    reliability(path, metrics)
    assert ElementTree.parse(path).getroot().tag.endswith("svg")


def test_stable_sigmoid_and_probability_gain():
    assert sigmoid(-1e5) == 0 and sigmoid(1e5) == 1
    assert gain((0, 0)) == 0
    assert gain((-1, 1)) > 0


def test_delayed_learner_uses_original_prediction_and_is_bounded():
    model = Correction(lambda r: (0, 0), 0.2)
    request = STREAM[0].request
    earlier = model.snapshot(request, S)
    later = model.snapshot(request, S)
    earlier(True)
    later(False)
    assert model.offset[S] == pytest.approx(0.99 * 0.1 - 0.1)
    assert model.offset[P] == 0
    extreme = Correction(lambda r: (-100, 100), 0.5)
    for _ in range(50):
        extreme.snapshot(request, S)(True)
        extreme.snapshot(request, P)(False)
    assert extreme.offset == {S: 3, P: -3}


def test_audit_delay_and_end_of_stream():
    received, seen = [], []

    def policy(request, budget, rng):
        seen.append(len(received))
        return S

    def snapshot(request, worker):
        assert worker is S
        return received.append

    replay(STREAM, policy, 1, 30, 42, snapshot=snapshot, audits={0, 3, 39}, delay=25)
    assert seen[:26] == [0] * 26
    assert seen[26:29] == [1] * 3
    assert seen[29:] == [2] * 11
    assert received == [False, False]


def test_thompson_window_by_route_and_family():
    bandit = Thompson(2, seed=4)
    req = STREAM[0].request
    for win in [True, False, False]:
        bandit.snapshot(req, P)(win)
    assert list(bandit.history["binary", P]) == [False, False]
    assert not bandit.history["binary", S]
    assert not bandit.history["other", P]


def test_exploration_independent_of_policy_rng():
    a = exploring(lambda r: 0.5, [0.5], 1, 20)
    b = exploring(lambda r: 0.8, [0.5], 1, 20)
    assert replay(STREAM, a, 1, 30, 1) == replay(STREAM, b, 1, 30, 2)


@pytest.mark.parametrize("policy,eta", [("eta_0.2", 0.2), ("thompson", 0)])
def test_hidden_outcomes_never_update_online_policies(policy, eta):
    settings = dict(thompson_window=50, explore=.05, audit_fraction=.5, delay=2)

    def run(stream):
        return simulate(stream, 12, policy, eta, lambda r: (0.2, 1.0),
                        [0.1, 0.2], [0.0, 0.3], 1, 30, settings, True)
    trace = run(STREAM)
    changed = [replace(x, premium=Outcome(1-x.premium.correct, 2)) if d.worker is S
               else replace(x, standard=Outcome(1-x.standard.correct, 2))
               for x, d in zip(STREAM, trace)]
    assert run(changed) == trace
    assert all(d.credits_left >= 0 for d in trace)


def test_slowdown_only_changes_premium_time_in_middle_third():
    changed = disrupt(STREAM, 3)
    assert changed[:13] == STREAM[:13] and changed[26:] == STREAM[26:]
    for x, y in zip(STREAM[13:26], changed[13:26]):
        assert x.standard == y.standard and x.request == y.request
        assert x.premium.correct == y.premium.correct
        assert y.premium.seconds == x.premium.seconds * 3


def test_local_export_matches_every_primary_replay():
    root = Path(__file__).resolve().parents[1]
    local = root / "data/local"
    if not (local / "router.json").exists():
        pytest.skip("Run develop to verify the local export")
    cfg = tomllib.loads((root / "configs/frozen.toml").read_text())
    assert checksum(local / "router.json") == cfg["model_sha256"]
    fit, validation = load(local, cfg)
    model = Scorer.load(local / "router.json")
    # Cache each probability pair once, using only the exported inference path.
    scores = {}
    for x in fit + validation:
        standard, premium = model.predict(x.request)
        scores[x.request] = premium - standard
    choose = paced(scores.__getitem__, (x.request for x in fit))
    checked = 0
    with (root / "reports/development/static.csv").open(encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if (row["scenario"] != "primary" or row["policy"] != "frozen"
                    or int(row["quota_pct"]) != cfg["primary_percent"]):
                continue
            seed = int(row["order_seed"])
            prompts = validation.copy()
            Random(seed).shuffle(prompts)
            trace = replay(prompts, choose, cfg["deadline_s"], cfg["primary_percent"],
                           seed + 1_000_000)
            assert sum(d.reward for d in trace) == int(row["successes"])
            assert sum(d.worker.value for d in trace) == int(row["credits"])
            assert sum(d.timed_out for d in trace) == int(row["timeouts"])
            checked += 1
    assert checked == cfg["orders"]
