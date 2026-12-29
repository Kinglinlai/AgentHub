from random import Random

import pytest

from agenthub.core import Budget, Worker
from agenthub.policies import with_cutoffs
from agenthub.pools import Pool
from agenthub.experiments.queueing import (
    Credits, Scheduler, ServiceHistory, Traffic, probability, simulate, wait_us,
)


def traffic(at, duration, overhead=0):
    return Traffic(at, overhead, {"a": [.9], "b": [.8], "p": [.1]},
                   {"a": (True, duration), "b": (True, 10000), "p": (False, 1000)})


def scheduler(policy="fixed", delay=100000, slots=1):
    pool = Pool(("a", "b"), ("p",))
    histories = {k: ServiceHistory([450000, 550000]) for k in ("a", "b", "p")}
    return Scheduler(pool, [502000], histories, [.1, .2], 42, policy, slots, delay)


def test_deadline_tie_and_same_time_reuse():
    rows = []
    stats = simulate([traffic(0, 502000), traffic(502000, 10000)], scheduler(), 30, trace=rows)
    assert stats["success"] == 2
    assert rows[0]["released"] == rows[1]["issued"] == 502000
    assert stats["late_work_s"] == 0


@pytest.mark.parametrize("delay,release,wins", [(None, 1000000, 0), (0, 502000, 1), (100000, 602000, 1)])
def test_expiry_and_delayed_release(delay, release, wins):
    rows = []
    stats = simulate([traffic(0, 1000000), traffic(0, 1000), traffic(300000, 10000)],
                     scheduler(delay=delay), 30, trace=rows)
    by_id = {r["index"]: r for r in rows}
    assert by_id[0]["finished"] == 502000 and by_id[0]["released"] == release
    assert by_id[1]["status"] == "expired" and by_id[1]["credits"] == 0
    assert stats["late_work_s"] == pytest.approx((release-502000)/1e6)
    assert stats["success"] == wins and stats["credits"] == 1 + wins
    if wins:
        assert by_id[2]["issued"] == release


def test_expired_reservations_and_last_upgrade():
    budget = Credits(4, 6, 1)
    budget.reserve(Worker.PREMIUM)
    with pytest.raises(ValueError):
        budget.reserve(Worker.PREMIUM)
    budget.release(Worker.PREMIUM, False)
    assert budget.view().slots == 1
    budget.reserve(Worker.PREMIUM)
    budget.release(Worker.PREMIUM, True)
    assert budget.view().slots == 0
    budget.reserve(Worker.STANDARD)
    budget.release(Worker.STANDARD, False)
    assert budget.view().slots == 0
    with pytest.raises(ValueError):
        budget.reserve(Worker.PREMIUM)


def test_changing_hidden_remaining_duration_does_not_affect_route():
    for duration in (150000, 2000000):
        rows = []
        simulate([traffic(0, duration), traffic(100000, 10000)], scheduler("aware"), 30, trace=rows)
        assert [r["model"] for r in rows] == ["a", "b"]


def test_unlimited_capacity_matches_serial_quota_decisions():
    items = [Traffic(i*100, 0, {"a": [.5], "b": [.3], "p": [.6 + (i%3)*.1]},
                     {"a": (True, 502000), "b": (False, 1), "p": (True, 1000)}) for i in range(30)]
    router = scheduler(slots=len(items))
    rows = []
    simulate(items, router, 30, trace=rows)
    choose = with_cutoffs(lambda r: r.scores["p"][0] - .5, [.1, .2])
    rng = Random(1000042)
    budget = Budget.start(len(items), 30)
    for item, row in zip(items, rows, strict=True):
        choice = choose(item, budget, rng)
        budget = budget.issue(choice)
        assert row["credits"] == choice.value
        assert row["issued"] == item.arrival


def test_residual_life_and_interpolation():
    h = ServiceHistory([10, 30, 50])
    assert h.remaining(10, None) == 30
    assert h.remaining(10, 25) == 22.5
    assert wait_us(10, 1, {0: (0, 100)}, {1: 15, 2: 55}, h, 0) == 30 + (10+15+15)/3
    assert probability([10, 20], [.25, .75], 15) == .5
    assert probability([10, 20], [.25, .75], 0) == 0
