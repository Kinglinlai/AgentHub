"""Durability, accounting, lease and time-boundary tests with a manual clock."""

from contextlib import closing
import sqlite3

import pytest

from agenthub.service.broker import Broker, Problem
from agenthub.service.worker import registration


class Clock:
    now = 1000

    def __call__(self):
        return self.now


def post(b, path, **body):
    return b.handle("POST", "/" + path, body)


def submit(b, key, *, cap=2, deadline=1200, kind="sum"):
    return post(b, "tasks", id=key, kind=kind, payload=[3, 1, 2], deadline_ms=deadline, cap=cap)


def get(b, key):
    return b.handle("GET", "/tasks/" + key, {})


def register(b, name="alpha", **overrides):
    return post(b, "register", **(registration(name) | overrides))


def reply(b, job, result=6, worker="alpha"):
    return post(b, "result", attempt=job["attempt"], result=result, worker=worker)


@pytest.fixture
def broker(tmp_path):
    with closing(Broker(tmp_path / "live.db", 4, 50, clock=Clock())) as b:
        yield b


def test_identity_duplicates_verification_and_immutable_debits(broker):
    b = broker
    register(b)
    receipt = submit(b, "a")
    assert submit(b, "a") == receipt
    with pytest.raises(Problem, match="conflict"):
        submit(b, "a", cap=1)
    job = post(b, "claim", worker="alpha")
    assert not post(b, "claim", worker="alpha")
    with pytest.raises(Problem, match="unknown"):
        reply(b, job, worker="bravo")
    assert reply(b, job) == reply(b, job)
    assert submit(b, "a") == receipt
    with pytest.raises(Problem, match="conflicting"):
        reply(b, job, 99)
    assert b.remaining() == 3 and get(b, "a")["result"] == 6
    assert list(b.policy.history["sum", "alpha"]) == [True]
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        b.db.execute("DELETE FROM debits")
    with pytest.raises(sqlite3.IntegrityError, match="terminal"):
        b.db.execute("UPDATE tasks SET result='999'")
    submit(b, "b", kind="sort")
    job = post(b, "claim", worker="alpha")
    assert reply(b, job, [3, 1, 2])["status"] == "incorrect"
    assert get(b, "b")["result"] is None


def test_deadline_tie_and_exhausted_attempts(broker):
    b = broker
    register(b)
    submit(b, "a", deadline=1050)
    first = post(b, "claim", worker="alpha")
    b.clock.now = 1050
    assert reply(b, first)["status"] == "success"
    submit(b, "b")
    second = post(b, "claim", worker="alpha")
    b.clock.now = 1101
    b.tick()
    new = post(b, "claim", worker="alpha")
    assert new["attempt"] != second["attempt"]
    with pytest.raises(Problem, match="stale"):
        reply(b, second)
    b.clock.now = 1152
    b.tick()
    assert get(b, "b")["state"] == "timeout"
    assert b.remaining() == 1
    assert list(b.policy.history["sum", "alpha"]) == [True, False, False]


def test_per_task_cap_blocks_retry(broker):
    b = broker
    register(b, price=2)
    submit(b, "a", cap=1)
    assert get(b, "a")["state"] == "rejected"
    submit(b, "b", cap=2)
    b.clock.now = 1051
    assert get(b, "b")["state"] == "timeout"
    assert b.remaining() == 2 and len(get(b, "b")["attempts"]) == 1


def test_leases_capacity_and_unavailable_capability(broker):
    b = broker
    register(b, lease_ms=10, kinds=["sum"])
    submit(b, "a")
    submit(b, "b")
    submit(b, "c", kind="sort", deadline=1030)
    assert get(b, "b")["state"] == "queued"
    a = post(b, "claim", worker="alpha")
    b.clock.now = 1011
    reply(b, a)
    assert get(b, "b")["state"] == "queued"
    with pytest.raises(Problem, match="registration"):
        post(b, "claim", worker="alpha")
    post(b, "renew", worker="alpha")
    assert post(b, "claim", worker="alpha")["id"] == "b"
    b.clock.now = 1031
    assert get(b, "c")["state"] == "expired"
    assert b.remaining() == 2


def test_rollback_between_issue_and_commit(broker):
    b = broker
    register(b)
    b.db.execute("""CREATE TRIGGER fail AFTER INSERT ON debits
                   BEGIN SELECT RAISE(ABORT,'power cut'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="power cut"):
        submit(b, "a")
    assert b.remaining() == 4
    assert b.one("SELECT count(*) FROM attempts")[0] == 0
    assert b.one("SELECT count(*) FROM tasks")[0] == 0
    b.db.execute("DROP TRIGGER fail")
    submit(b, "a")
    assert b.remaining() == 3


def test_rollback_does_not_train_on_uncommitted_feedback(broker):
    b = broker
    register(b)
    submit(b, "a")
    job = post(b, "claim", worker="alpha")
    b.db.execute("""CREATE TRIGGER fail BEFORE UPDATE ON tasks
                   BEGIN SELECT RAISE(ABORT,'no commit'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        reply(b, job)
    assert not b.policy.history["sum", "alpha"]
    assert b.one("SELECT count(*) FROM feedback")[0] == 0
    b.db.execute("DROP TRIGGER fail")
    assert reply(b, job)["status"] == "success"


def test_recovery_rebuilds_ordered_window_and_unclaimed_work(tmp_path):
    path, clock = tmp_path / "test.db", Clock()
    with closing(Broker(path, 70, 50, clock=clock)) as b:
        register(b)
        for i in range(55):
            submit(b, f"t{i}")
            reply(b, post(b, "claim", worker="alpha"), 6 if i % 3 else 9)
        before = list(b.policy.history["sum", "alpha"])
        assert len(before) == 50
        submit(b, "pending")
    with pytest.raises(ValueError, match="differ"):
        Broker(path, 71, 50, clock=clock)
    with closing(Broker(path, 70, 50, clock=clock)) as b:
        assert list(b.policy.history["sum", "alpha"]) == before
        assert post(b, "claim", worker="alpha")["attempt"] == 56
        assert b.remaining() == 14


def test_poll_order_cannot_choose_route(broker):
    b = broker
    register(b)
    register(b, "bravo")
    submit(b, "a")
    chosen = get(b, "a")["attempts"][0]["worker"]
    other = "alpha" if chosen == "bravo" else "bravo"
    assert post(b, "claim", worker=other) == {}
    assert post(b, "claim", worker=chosen)["id"] == "a"


@pytest.mark.parametrize("cap", [True, -1, 1.5, "2"])
def test_invalid_task_caps_never_debit(broker, cap):
    with pytest.raises(Problem):
        submit(broker, "a", cap=cap)
    assert broker.remaining() == 4
