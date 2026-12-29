"""Cross-check the week 5 scheduler against independently persisted HTTP replay."""

from contextlib import closing
from collections import Counter
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from ..demo.cluster import CTX, end, receive, require
from ..experiments.queueing import Scheduler, simulate
from ..service.http import call
from ..service.broker import encode
from ..service.benchmark import NamedBenchmark
from ..service.v2 import serve
from .driver import ROOT, digest, save


class Observed(Scheduler):
    def choose(self, scores, budget, now, deadline, active, waiting):
        self.views.append(json.loads(encode(dict(active=active, waiting=waiting,
                        remaining=budget.remaining, credits=budget.credits))))
        return super().choose(scores, budget, now, deadline, active, waiting)


def workload(root, scenario, seed):
    import duckdb
    from ..experiments.locked_eval import (verify, load_queue, model_inputs, profile, queue_tasks,
                                          PROTOCOL)
    from ..experiments.queue_pilot import arrivals, cases
    cfg, data, lock, queue, selection = verify(root)
    if seed not in range(lock["seed_start"], lock["seed_start"] + lock["seed_count"]):
        raise ValueError("Choose one of the measured week 5 seeds")
    model = model_inputs(data, selection)
    with duckdb.connect(config={"threads":1, "memory_limit":"192MB"}) as db:
        rows, _ = load_queue(db, root, data, cfg["queue_count"])
    cache = data.local/"week5"/"queue.json"
    receipt = json.loads((data.out/"week5"/"receipt.json").read_text())
    if digest(cache) != receipt["timing"]["multiple_choice"]["sha256"]:
        raise ValueError("Week 5 timing input mismatch")
    overhead, _ = profile(rows, cache, cfg, data, model)
    tasks, params = queue_tasks(rows, overhead, model, data, queue)
    case = cases(queue)[scenario]
    stream = arrivals(tasks, seed, case, data.pool.premium)
    params.update(seed=seed, policy=receipt["selected"], slots=case["slots"],
                  cancel=None if case["cancel"] is None else case["cancel"]*1000)
    identity = f"{PROTOCOL}-{scenario}-{seed}-{digest(cache)}-{params['policy']}"
    return NamedBenchmark(stream, Scheduler(**params), data.cfg["primary_percent"], identity), params


def envelope(bench, index):
    return dict(id=f"q{index}", payload=index, kind="benchmark", cap=3,
                deadline_us=bench.stream[index].arrival+bench.deadline)


def reference(bench, params, percent):
    policy = Observed(**params)
    policy.views = []
    trace = []
    stats = simulate(bench.stream, policy, percent, trace=trace)
    expected = {row["index"]:row for row in trace}
    views = iter(policy.views)
    for index in bench.order:
        item = expected[index]
        item["view"] = next(views) if item["model"] else {}
    return stats, expected


def compare(path, expected, cap):
    counts = Counter()
    samples = {}
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        require(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "corrupt database")
        require(not db.execute("PRAGMA foreign_key_check").fetchall(), "foreign key violation")
        rows = db.execute("""SELECT r.idx,r.worker,r.view,r.released,t.submitted,t.finished,t.state,
            a.issued,a.worker AS assigned,d.amount,f.status,f.resolved FROM routes r
            JOIN tasks t ON t.id=r.task LEFT JOIN attempts a ON a.task=t.id
            LEFT JOIN debits d ON d.attempt=a.id LEFT JOIN feedback f ON f.attempt=a.id ORDER BY r.idx""")
        for r in rows:
            i = r["idx"]
            actual = dict(index=i, model=r["worker"], arrival=r["submitted"], issued=r["issued"],
                          finished=r["finished"], released=r["released"], credits=r["amount"] or 0,
                          status={"success":"correct","incorrect":"wrong"}.get(r["state"], r["state"]),
                          view=json.loads(r["view"]))
            require(expected[i] == actual, f"Replay mismatch at {i}")
            counts["tasks"] += 1
            counts[actual["status"]] += 1
            if r["issued"] is not None:
                require(r["assigned"] == r["worker"] and r["status"] == r["state"]
                        and r["resolved"] == r["finished"], "attempt ledger mismatch")
                counts["issued"] += 1
                counts["spent"] += r["amount"]
                counts["premium"] += r["amount"] == 3
                counts["late_release"] += r["released"] > r["finished"]
            samples.setdefault(actual["status"], actual)
        require(counts["tasks"] == len(expected) and counts["spent"] <= cap, "task or budget drift")
        for name in ("attempts", "debits", "feedback", "pending", "events"):
            n = db.execute("SELECT count(*) FROM "+name).fetchone()[0]
            require(n == (0 if name in ("pending", "events") else counts["issued"]), name)
            counts[name] = n
    return dict(counts=counts, examples=samples, mismatches=0)


def _start(path, write, stop, stream, params, pct, identity):
    # Rebuild the policy closure in the spawned process on Windows.
    bench = NamedBenchmark(stream, Scheduler(**params), pct, identity)
    serve(path, 0, 1, 1, ready=write, stop=stop, replay=bench)


def replay(path, bench, params, pct=30):
    stats, expected = reference(bench, params, pct)
    boundary = next((p for p,i in enumerate(bench.order) if p >= bench.size//2
                     and any(row["issued"] is not None and row["issued"] <= bench.ready(i) < row["released"]
                             for row in expected.values())), bench.size//2)
    crashes = []
    # Force a real process restart in the middle of the schedule, then redeliver a submission.
    for part, indices in enumerate((bench.order[:boundary+1], bench.order[boundary+1:])):
        read, write = CTX.Pipe(False)
        stop = CTX.Event()
        child = CTX.Process(target=_start, args=(path,write,stop,bench.stream,params,pct,
                                                bench.identity.removeprefix("named-")))
        child.start()
        write.close()
        try:
            port = receive(read)
            if part:
                require(call(port, "/health") == crashes[0], "restart changed committed state")
                call(port, "/tasks", envelope(bench, bench.order[boundary]))
                require(call(port, "/health") == crashes[0], "duplicate reservation")
            for i in indices:
                receipt = call(port, "/tasks", envelope(bench, i))
                require(receipt["id"] == f"q{i}", "wrong receipt")
            if not part:
                crashes.append(call(port, "/health"))
            else:
                target = max(max(r["finished"], r["released"] or 0) for r in expected.values())
                final = call(port, "/advance", {"until_us":target})
                require(final["occupied"] == 0 and final["remaining"] == bench.budget.credits-stats["credits"],
                        "incomplete drain")
        finally:
            read.close()
            if part:
                stop.set()
            end(child, kill=not part)
    return compare(path, expected, bench.budget.credits) | dict(restart=crashes[0], cap=bench.budget.credits)


def run(root=ROOT):
    out = root/"reports/v2/week7"
    out.mkdir(exist_ok=True, parents=True)
    results = {}
    with TemporaryDirectory(dir=root/"data/local/v2") as folder:
        for scenario in ("primary", "burst"):
            bench, params = workload(root, scenario, 81000)
            report = replay(Path(folder)/(scenario+".db"), bench, params)
            require(report["restart"]["occupied"] > 0, "restart did not exercise occupied capacity")
            results[scenario] = dict(seed=81000, identity=bench.identity, **report)
            print(scenario, report["counts"], flush=True)
    save(out/"parity.json", results)
