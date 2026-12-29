from contextlib import closing

import pytest

from agenthub.experiments.queueing import Scheduler, ServiceHistory, Traffic
from agenthub.load.parity import compare, envelope, reference, replay
from agenthub.pools import Pool
from agenthub.service.benchmark import NamedBenchmark
from agenthub.service.broker import Problem
from agenthub.service.virtual import VirtualBroker


def fixture(delay=100, policy="aware"):
    pool = Pool(("a.1","b"), ("premium.1",))
    names = pool.standard+pool.premium
    params = dict(pool=pool, grid=[502], histories={m:ServiceHistory([410,590]) for m in names},
                  cutoffs=[.125], seed=99, policy=policy, slots=1, cancel=delay)
    stream = [Traffic(i//4*350, (i%3)*10, dict(zip(names, [[.625],[.5],[.75]])),
                      {m:(i%7 != 0, (1100,200,502)[(i+j)%3]) for j,m in enumerate(names)})
              for i in range(52)]
    return NamedBenchmark(stream, Scheduler(**params), 30, f"fixture-{policy}-{delay}"), params


@pytest.mark.parametrize("delay", [None,0,100])
@pytest.mark.parametrize("policy", ["fixed","least_loaded","aware"])
def test_named_sqlite_scheduler_matches_full_trace(tmp_path, delay, policy):
    path = tmp_path/"test.db"
    bench, params = fixture(delay, policy)
    stats, expected = reference(bench, params, 30)
    with closing(VirtualBroker(path, bench)) as b:
        with pytest.raises(Problem, match="order"):
            b.handle("POST", "/tasks", envelope(bench, bench.order[1]))
        with pytest.raises(Problem, match="advance"):
            b.handle("POST", "/advance", {"until_us":1000})
        for i in bench.order:
            body = envelope(bench,i)
            assert b.handle("POST", "/tasks", body) == b.handle("POST", "/tasks", body)
        b.handle("POST", "/advance", {"until_us":100000})
    counts = compare(path, expected, bench.budget.credits)["counts"]
    assert counts["spent"] == stats["credits"]
    assert counts["issued"] < bench.size


def test_virtual_timeout_and_occupancy_are_independent(tmp_path):
    _, params = fixture(policy="fixed")
    stream = [Traffic(0,0,{"a.1":[1.],"b":[.1],"premium.1":[.2]}, {"a.1":(True,1200)})]
    bench = NamedBenchmark(stream, Scheduler(**params), 30, "timeout")
    with closing(VirtualBroker(tmp_path/"hold.db", bench)) as b:
        b.handle("POST","/tasks",envelope(bench,0))
        b.handle("POST","/advance",{"until_us":502})
        info = b.handle("GET","/tasks/q0",{})
        assert info["state"] == "timeout" and info["route"]["released"] is None
        assert b.health()["occupied"] == 1
        assert b.handle("POST","/advance",{"until_us":602})["occupied"] == 0


def test_http_restart_and_redelivery(tmp_path):
    bench, params = fixture()
    report = replay(tmp_path/"trace.db", bench, params)
    assert report["restart"]["occupied"] > 0 and report["mismatches"] == 0
