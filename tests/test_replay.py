"""An original six-request stream with a hand-calculated allocation."""

from dataclasses import replace
from itertools import combinations

import pytest

from agenthub.core import Budget, Request, Worker
from agenthub.experiments.replay import Example, Outcome, disagreement, oracle, replay
from agenthub.policies import paced, random_quota, standard

S, P = Worker.STANDARD, Worker.PREMIUM
YES, NO, LATE = Outcome(1, 1), Outcome(0, 0.5), Outcome(1, 1.1)
STREAM = [
    Example(Request("A"), YES, YES),
    Example(Request("BB"), YES, NO),
    Example(Request("CCC"), NO, YES),
    Example(Request("DDDD"), LATE, YES),
    Example(Request("EEEEE"), NO, NO),
    Example(Request("FFFFFF"), NO, LATE),
]


def test_hand_calculation():
    cells = disagreement(STREAM, 1)
    assert cells == {"both": 1, "standard_only": 1, "premium_only": 2, "neither": 2}
    assert oracle(cells, 30) == (3, 1)
    assert oracle(cells, 0) == (2, 0)
    assert oracle(cells, 100) == (4, 2)
    trace = replay(STREAM, lambda r, b, rng: P if r.prompt == "DDDD" else S, 1, 30, 42)
    assert [d.reward for d in trace] == [1, 1, 0, 1, 0, 0]
    assert [d.credits_left for d in trace] == [7, 6, 5, 2, 1, 0]
    simple = replay(STREAM, standard, 1, 30, 42)
    assert sum(d.reward for d in simple) == 2
    assert simple[3].timed_out and simple[3].elapsed == 1
    assert simple[0].reward and not simple[0].timed_out


@pytest.mark.parametrize("pct", [0, 10, 30, 50, 100])
def test_random_spends_quota_and_oracle_matches_exhaustive_search(pct):
    k = len(STREAM) * pct // 100
    for seed in range(10):
        trace = replay(STREAM, random_quota, 1, pct, seed)
        assert sum(d.worker is P for d in trace) == k
        assert trace[-1].credits_left == 0
    best = max(sum((x.premium if i in use else x.standard).success(1)
                   for i, x in enumerate(STREAM))
               for size in range(k + 1) for use in combinations(range(len(STREAM)), size))
    assert best == oracle(disagreement(STREAM, 1), pct)[0]


def test_budget_rejects_overspend():
    with pytest.raises(ValueError):
        replay(STREAM, lambda *args: P, 1, 30, 42)
    with pytest.raises(ValueError):
        Budget.start(1, 0).issue(S).issue(S)


def test_tied_cutoffs_and_nonpositive_scores():
    for value, expected in [(0, 0), (-1, 0), (1, 3)]:
        choose = paced(lambda r: value, [Request("reference")])
        a = replay(STREAM, choose, 1, 50, 3)
        assert a == replay(STREAM, choose, 1, 50, 3)
        assert sum(d.worker is P for d in a) == expected


def test_policy_has_no_outcomes_or_lookahead():
    choose = paced(lambda r: len(r.prompt), [Request("Q"), Request("QQQ")])
    trace = replay(STREAM, choose, 1, 30, 123)
    changed = [replace(x, premium=LATE) if d.worker is S else replace(x, standard=LATE)
               for x, d in zip(STREAM, trace)]
    assert trace == replay(changed, choose, 1, 30, 123)
    changed[-1] = replace(changed[-1], request=Request("changed future prompt"))
    assert trace[:-1] == replay(changed, choose, 1, 30, 123)[:-1]


@pytest.mark.parametrize("score,seconds", [(0.5, 1), (1, 0), (0, float("nan")), (1, float("inf"))])
def test_invalid_outcomes(score, seconds):
    with pytest.raises(ValueError):
        Outcome(score, seconds)
