"""Independent polling worker. Demo orchestration can pause it between requests."""

import time

from .broker import Problem
from .http import call


def registration(worker, benchmark=False, lease=5000):
    return dict(worker=worker, kinds=["benchmark"] if benchmark else ["sum", "sort"],
                capacity=1, price=3 if benchmark and worker == "premium" else 1, lease_ms=lease)


def compute(job, worker):
    data = job["payload"]
    if job["kind"] == "benchmark":
        return f"{worker}/{data}"
    if job["kind"] == "sum":
        total = 0
        for v in data:
            total += v
        return total
    values = list(data)
    values.sort()
    return values


def respond(port, job, worker, *, corrupt=False, duplicate=False):
    value = compute(job, worker)
    packet = dict(attempt=job["attempt"], worker=worker,
                  result="injected incorrect answer" if corrupt else value)
    reply = call(port, "/result", packet)
    if duplicate and call(port, "/result", packet) != reply:
        raise RuntimeError("Duplicate reply changed receipt")
    return reply


def work(port, worker):
    registered_until = 0
    while True:
        try:
            if time.monotonic() >= registered_until:
                call(port, "/register", registration(worker))
                registered_until = time.monotonic() + 2
            job = call(port, "/claim", {"worker": worker})
            if job:
                respond(port, job, worker)
            else:
                time.sleep(0.03)
        except (OSError, Problem):
            registered_until = 0
            time.sleep(0.2)
        except KeyboardInterrupt:
            return
