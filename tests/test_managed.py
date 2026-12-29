from contextlib import closing
import sqlite3

import pytest

from agenthub.service.broker import Broker, Problem
from agenthub.service.managed import ManagedBroker, IndexedManagedBroker
from agenthub.service.worker import registration


@pytest.fixture(params=[ManagedBroker, IndexedManagedBroker])
def make(request, tmp_path):
    def create():
        return request.param(tmp_path/"jobs.db", 20, 50, clock=lambda: create.now)
    create.now = 1000
    return create


def job(b, i):
    return b.handle("POST", "/tasks", dict(id=i, payload=[1, 2], kind="sum",
                                          cap=1, deadline_ms=1600))


def peer(b, op, token="v1", **kw):
    body = {"worker":"a", "session":token}
    if op == "register":
        body.update(registration("a", lease=200))
    return b.handle("POST", "/"+op, body | kw)


def test_hold_survives_restart_retry_and_duplicate_ack(make):
    with closing(make()) as b:
        peer(b, "register")
        job(b, "one")
        attempt = peer(b, "claim")["attempt"]
        with pytest.raises(Problem):
            peer(b, "cancelled", attempt=attempt)
        make.now += 51
        job(b, "two")
        assert b.retrieve("one")["state"] == "timeout"
        assert b.retrieve("two")["state"] == "queued"
    with closing(make()) as b:
        peer(b, "register")
        assert peer(b, "cancellations") == {"attempts":[attempt]}
        assert not peer(b, "claim")
        with pytest.raises(Problem, match="conflicting"):
            peer(b, "result", attempt=attempt, result=3)
        first = peer(b, "cancelled", attempt=attempt)
        make.now += 1
        assert peer(b, "cancelled", attempt=attempt) == first
        assert peer(b, "claim")["id"] == "two"
        assert b.remaining() == 18
        assert b.one("SELECT capacity FROM workers")[0] == 1


def test_expired_generation_cannot_renew_or_release_new_work(make):
    with closing(make()) as b:
        peer(b, "register")
        job(b, "one")
        peer(b, "claim")
        job(b, "two")
        make.now += 201
        b.tick()
        for op in ("register", "renew", "claim"):
            with pytest.raises(Problem):
                peer(b, op)
        assert b.retrieve("two")["state"] == "queued"
        peer(b, "register", "v2")
        with pytest.raises(Problem):
            peer(b, "cancelled", "v1", attempt=1)
        new = peer(b, "claim", "v2")
        assert new["id"] == "two"
        peer(b, "result", "v2", attempt=new["attempt"], result=3)
        assert not b.one("SELECT 1 FROM pending")
        assert not b.one("SELECT 1 FROM occupancy WHERE released IS NULL")
        make.now += 201
        with pytest.raises(Problem, match="retired"):
            peer(b, "register", "v1")


def test_pending_index_rolls_back_and_rebuilds(make):
    with closing(make()) as b:
        peer(b, "register")
        job(b, "one")
        b.db.execute("""CREATE TRIGGER stop BEFORE INSERT ON debits
                       BEGIN SELECT RAISE(ABORT,'stop'); END""")
        peer(b, "claim")
        job(b, "two")
        with pytest.raises(sqlite3.IntegrityError):
            peer(b, "result", attempt=1, result=3)
        assert b.remaining() == 19
        assert b.one("SELECT count(*) FROM pending")[0] == 1
        assert b.one("SELECT released FROM occupancy")[0] is None
        b.db.execute("DROP TRIGGER stop")
    with closing(make()) as b:
        assert tuple(b.one("SELECT * FROM pending")) == tuple(b.one("SELECT * FROM main.pending"))
        peer(b, "result", attempt=1, result=3)
        assert peer(b, "claim")["id"] == "two"


def test_one_held_slot_does_not_block_other_slots(make, tmp_path):
    with closing(make()) as b:
        peer(b, "register", capacity=2)
        job(b, "a")
        first = peer(b, "claim")
        make.now += 30
        job(b, "b")
        second = peer(b, "claim")
        make.now += 21
        job(b, "c")
        assert b.retrieve("c")["state"] == "queued"
        peer(b, "result", attempt=second["attempt"], result=3)
        assert peer(b, "claim")["id"] == "c"
        peer(b, "cancelled", attempt=first["attempt"])
        assert b.one("SELECT capacity FROM workers")[0] == 2
    with pytest.raises(ValueError, match="settings differ"):
        Broker(tmp_path/"jobs.db", 20, 50)
