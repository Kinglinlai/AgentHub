"""Process harness. Only synchronization uses pipes. All broker traffic is HTTP."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import multiprocessing as mp
from pathlib import Path
import time
import psutil

from ..service.broker import clock_ms
from ..service.http import call, serve
from ..service.worker import compute, registration, respond


CTX = mp.get_context("spawn")


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def receive(conn):
    require(conn.poll(12), "Child failed to respond")
    return conn.recv()


def broker_process(path, credits, timeout, ready, stop, benchmark_root):
    benchmark = None
    if benchmark_root:
        from ..service.benchmark import Benchmark
        benchmark = Benchmark(benchmark_root)
    serve(path, 0, credits, timeout, ready=ready, stop=stop, benchmark=benchmark)


def peer_process(pipe, worker):
    while True:
        command = pipe.recv()
        if command is None:
            break
        port, op, options = command
        if op == "register":
            answer = call(port, "/register", registration(worker, **options))
        elif op == "renew":
            answer = call(port, "/renew", {"worker": worker})
        else:
            job = call(port, "/claim", {"worker": worker})
            answer = job
            if job and op != "hold":
                reply = respond(port, job, worker, corrupt=job["id"] in options.get("bad", ()),
                                duplicate=job["id"] in options.get("duplicate", ()))
                answer = dict(job, **reply)
        pipe.send(answer)


def end(process, kill=False):
    if kill and process.is_alive():
        process.kill()
    process.join(6)
    if process.is_alive():
        process.kill()
        process.join(3)
        raise RuntimeError("Child failed to stop")
    code = process.exitcode
    process.close()
    if not kill:
        require(code == 0, f"Unexpected child exit {code}")


class Cluster:
    def __init__(self, path: Path, credits, expiry=1500, benchmark_root=None):
        self.path, self.credits, self.expiry = path, credits, expiry
        self.workers = {}
        self.server = None
        self.process_stats = []
        self.benchmark_root = benchmark_root

    def start(self):
        self.stop = CTX.Event()
        read, write = CTX.Pipe(False)
        self.server = CTX.Process(target=broker_process,
                                  args=(self.path, self.credits, self.expiry, write, self.stop,
                                        self.benchmark_root))
        self.server.start()
        write.close()
        try:
            self.port = receive(read)
        finally:
            read.close()

    def stop_server(self, kill=False):
        if self.server is not None:
            server, self.server = self.server, None
            if server.is_alive():
                p = psutil.Process(server.pid)
                memory = p.memory_info()
                cpu = p.cpu_times()
                self.process_stats.append(dict(
                    killed=kill, rss_mib=round(memory.rss / 2**20, 2),
                    peak_working_set_mib=round(memory.peak_wset / 2**20, 2)
                    if hasattr(memory, "peak_wset") else None,
                    cpu_seconds=round(cpu.user + cpu.system, 4)))
            if not kill:
                self.stop.set()
            end(server, kill)

    def spawn(self, name):
        parent, child = CTX.Pipe()
        p = CTX.Process(target=peer_process, args=(child, name))
        p.start()
        child.close()
        self.workers[name] = (p, parent)

    def stop_worker(self, name, kill=False):
        p, pipe = self.workers.pop(name)
        if not kill:
            pipe.send(None)
        end(p, kill)
        pipe.close()

    def peers(self, op="step", names=None, **options):
        names = list(self.workers if names is None else names)
        for name in names:
            self.workers[name][1].send((self.port, op, options))
        return {name: receive(self.workers[name][1]) for name in names}

    def http(self, path, body=None, expect=200):
        return call(self.port, path, body, expect=expect)

    def get(self, key):
        return self.http("/tasks/" + key)


@contextmanager
def cluster(path, credits, workers, *, expiry=1500, benchmark_root=None):
    c = Cluster(path, credits, expiry, benchmark_root)
    try:
        c.start()
        for name in workers:
            c.spawn(name)
        c.peers("register", benchmark=bool(benchmark_root), lease=15000)
        yield c
    finally:
        for name in list(c.workers):
            c.stop_worker(name)
        c.stop_server()


def task(i):
    return dict(id=f"job{i:03}", kind="sum" if i % 2 == 0 else "sort",
                payload=[(i * 71 + j * j * 31) % 181 - 90 for j in range(24)],
                deadline_ms=clock_ms() + 20000, cap=2)


def race(path):
    """Two simultaneous HTTP submissions share a one-credit broker."""
    with cluster(path, 1, ["solo"]) as c:
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda i: c.http("/tasks", task(i)), range(2)))
        c.peers()
        records = [c.get(f"job{i:03}") for i in range(2)]
        require(sorted(x["state"] for x in records) == ["rejected", "success"], "last-credit race")
        require(c.http("/health") == {"remaining": 0, "feedback": 1}, "race ledger mismatch")
        return [x["state"] for x in records]
