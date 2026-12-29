"""Ten synthetic arrivals, no downloads. Run the real scheduler and virtual SQLite broker."""

from contextlib import closing

from .experiments.queueing import Scheduler, ServiceHistory, Traffic, simulate
from .pools import Pool
from .service.benchmark import NamedBenchmark
from .service.virtual import VirtualBroker


def example():
    pool = Pool(("cedar", "elm"), ("ash", "oak"))
    names = pool.standard + pool.premium
    slots = {name: ServiceHistory([270000, 360000, 470000]) for name in names}
    params = dict(pool=pool, grid=[250000, 502000], histories=slots, cutoffs=[.05, .15, .25],
                  seed=41, slots=1, cancel=100000)
    stream = []
    for i, at in enumerate((0, 50, 110, 210, 320, 420, 520, 610, 735, 875)):
        scores = dict(cedar=[.25, .80], elm=[.21, .68], ash=[.28, .84], oak=[.22, .76])
        if i in (2, 5, 8):
            scores.update(cedar=[.12, .38], elm=[.09, .29])
        durations = (760 if i==0 else 320, 300, 280, 340)
        outcomes = {m: (True, ms*1000) for m, ms in zip(names, durations, strict=True)}
        stream.append(Traffic(at*1000, 0, scores, outcomes))
    return stream, params


def check():
    stream, params = example()
    controls = {}
    for policy in ("fixed", "least_loaded", "aware"):
        trace = []
        stats = simulate(stream, Scheduler(**params, policy=policy), 30, trace=trace)
        controls[policy] = stats["success"]
    bench = NamedBenchmark(stream, Scheduler(**params, policy="aware"), 30, "tiny-v1")
    rows = []
    with closing(VirtualBroker(":memory:", bench)) as b:
        for i in bench.order:
            body = dict(id=f"q{i}", kind="benchmark", payload=i, cap=3,
                        deadline_us=stream[i].arrival+bench.deadline)
            b.handle("POST", "/tasks", body)
        b.handle("POST", "/advance", {"until_us": 2000000})
        for i in range(bench.size):
            result = b.handle("GET", f"/tasks/q{i}", {})
            route = result["route"]
            attempt = next(iter(result["attempts"]), {})
            rows.append(dict(index=i, arrival=result["submitted"], issued=attempt.get("issued"),
                             model=route["worker"], credits=attempt.get("amount", 0),
                             status="correct" if result["state"]=="success" else result["state"],
                             finished=result["finished"], released=route["released"]))
        if (rows != sorted(trace, key=lambda row: row["index"]) or b.health()["occupied"]
                or b.remaining()!=bench.budget.credits-stats["credits"]):
            raise ValueError("Fixture differs from standalone routing")
    return controls, rows, stats["credits"], bench.budget.credits


def show():
    controls, rows, spent, cap = check()
    print("AgentHub  /  synthetic requests  /  virtual milliseconds  /  502 ms deadline")
    print(" ID  arrival   model    issue   finish  release   debit    outcome")
    def ms(value):
        return "-" if value is None else str(value//1000)
    for r in rows:
        print(f"{r['index']:3} {ms(r['arrival']):>8}   {r['model']:<6} {ms(r['issued']):>6} "
              f"{ms(r['finished']):>8} {ms(r['released']):>8} {r['credits']:>7}    {r['status']}")
    print(f"Credits used {spent}/{cap}. All SQLite events match the offline scheduler.")
    print("Correct by deadline out of 10  |  " + "  |  ".join(f"{p} {n}" for p,n in controls.items()))
    print("Request 0 times out at 502 ms. Its slot remains occupied until 602 ms.")
