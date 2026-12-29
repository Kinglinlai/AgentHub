"""Open-loop arrivals in a process separate from the actual loopback broker."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
from threading import Event, Thread
from time import perf_counter as clock, sleep, time_ns
import tomllib

import psutil

from ..demo.cluster import CTX, end, receive
from ..service.broker import encode
from ..service.worker import compute, registration
from .profile import owner, stats

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "configs/v2/load.toml"


def settings():
    return tomllib.loads(CONFIG.read_text(encoding="utf-8"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False)+"\n",
                    encoding="utf-8", newline="\n")


def cpu(p):
    c = p.cpu_times()
    return c.user + c.system


def sample(procs, cfg, path):
    if any(sorted(p.cpu_affinity()) != cfg["cpu_ids"] for p in procs):
        raise RuntimeError("CPU affinity mismatch")
    return dict(rss=sum(p.memory_info().rss for p in procs)/2**20,
                threads=sum(p.num_threads() for p in procs),
                db=sum(p.stat().st_size for p in path.parent.glob("trial.db*") if p.exists()))


class Clients:
    def __init__(self, cfg, port, n):
        self.cfg, self.port, self.n = cfg, port, n
        self.stop = Event()
        self.costs = defaultdict(list)
        self.errors = Counter()
        self.rows = []
        self.workers = [f"w{i:03}" for i in range(n)]
        self.payload = [(37*i+11) % 99 for i in range(cfg["payload_ints"])]

    def request(self, route, data=None):
        t = clock()
        tag = route if data is not None else "/status"
        conn = HTTPConnection("127.0.0.1", self.port, timeout=self.cfg["max_http_s"])
        try:
            conn.request("POST" if data is not None else "GET", route,
                         encode(data).encode() if data is not None else None,
                         {"Content-Type": "application/json"})
            res = conn.getresponse()
            msg = json.loads(res.read())
            if res.status == 200:
                return msg
            self.errors[tag + str(res.status)] += 1
        except (OSError, HTTPException, ValueError) as error:
            self.errors[tag + type(error).__name__] += 1
        finally:
            self.costs[tag].append((clock()-t)*1000)
            conn.close()
        return None

    def answer(self, job, worker):
        sleep(self.cfg["delay_ms"][int(job["kind"] == "sort")]/1000)
        self.request("/result", dict(worker=worker, attempt=job["attempt"], result=compute(job, worker)))

    def poll(self, ordinal, worker, replies):
        pause = self.cfg["claim_pause_ms"]/1000
        self.stop.wait(pause*ordinal/self.n)
        renewal = clock() + self.cfg["renew_s"]
        while not self.stop.is_set():
            if clock() >= renewal:
                self.request("/renew", dict(worker=worker))
                renewal = clock() + self.cfg["renew_s"]
            job = self.request("/claim", dict(worker=worker))
            if job:
                replies.submit(self.answer, job, worker)
            else:
                self.stop.wait(pause)

    def register(self):
        if self.cfg["slots"] % self.n:
            raise ValueError("Active capacity must stay fixed")
        for worker in self.workers:
            args = registration(worker, lease=self.cfg["lease_ms"])
            args["capacity"] = self.cfg["slots"]//self.n
            if not self.request("/register", args):
                raise RuntimeError("Failed to register " + worker)

    def status(self, row, receipt, expected, due):
        while clock() < due + self.cfg["deadline_ms"]/1000 and not self.stop.is_set():
            self.stop.wait(self.cfg["status_pause_ms"]/1000)
            msg = self.request(receipt)
            if not msg:
                row["outcome"] = "status_error"
                return
            if msg["finished"] is not None:
                row["latency"] = 1000*(clock()-due)
                row["outcome"] = msg["state"] if msg["result"] == expected else (
                    "incorrect" if msg["state"] == "success" else msg["state"])
                return

    def send(self, row, due, readers):
        kind = ("sum", "sort")[row["i"] % 2]
        args = dict(kind=kind, payload=self.payload, id=str(row["i"]), cap=1,
                    deadline_ms=row["deadline"])
        row["lag"] = 1000*(clock()-due)
        receipt = self.request("/tasks", args)
        row["accepted"] = bool(receipt)
        if receipt:
            row["outcome"] = "unobserved"
            expected = sum(self.payload) if kind == "sum" else sorted(self.payload)
            readers.submit(self.status, row, receipt["receipt"], expected, due)

    def run(self, rate, procs, path):
        cfg = self.cfg
        self.register()
        peak = dict(rss=0, threads=0, db=0)
        samples = []
        def monitor():
            while not self.stop.is_set():
                try:
                    snapshot = sample(procs, cfg, path)
                    for k, v in snapshot.items():
                        peak[k] = max(peak[k], v)
                    samples.append(clock())
                    if peak["rss"] > cfg["resource_stop_mib"]:
                        self.stop.set()
                except Exception:
                    self.stop.set()
                    raise
                self.stop.wait(.2)

        duration = cfg["warm_s"] + cfg["window_s"]
        with (ThreadPoolExecutor(64) as replies, ThreadPoolExecutor(self.n+1) as workers,
              ThreadPoolExecutor(128) as readers,
              ThreadPoolExecutor(rate*cfg["max_http_s"] + 16) as sends):
            polls = [workers.submit(self.poll, j, worker, replies) for j, worker in enumerate(self.workers)]
            watcher = workers.submit(monitor)
            futures = []
            try:
                start = clock()
                epoch = time_ns()//1_000_000
                for i in range(rate*duration):
                    due = start + i/rate
                    sleep(max(0, due-clock()))
                    if self.stop.is_set():
                        raise RuntimeError("Monitor stopped trial")
                    if i == rate*cfg["warm_s"]:
                        base = [cpu(p) for p in procs]
                        db_start = sample(procs, cfg, path)["db"]
                    row = dict(i=i, deadline=epoch+round(i*1000/rate)+cfg["deadline_ms"],
                               accepted=False, outcome="send_error", latency=None)
                    self.rows.append(row)
                    futures.append(sends.submit(self.send, row, due, readers))
                sleep(max(0, start+duration-clock()))
                usage = [cpu(p)-b for p, b in zip(procs, base)]
                finish = start + duration + cfg["drain_s"]
                for f in futures:
                    f.result(timeout=max(0, finish-clock()))
                while clock() < finish and any(
                        r["outcome"] == "unobserved" and clock() < start+r["i"]/rate+1.2
                        for r in self.rows[-2*rate:]):
                    sleep(.01)
            finally:
                self.stop.set()
            watcher.result()
            for f in polls:
                f.result()
        drain = clock()-start-duration
        return dict(start_ms=epoch, cpu_s=usage, peak=peak, db_start=db_start, samples=len(samples),
                    drain_s=drain, errors=dict(self.errors), costs={k:stats(v) for k,v in self.costs.items()},
                    rows=self.rows)


def trial(folder, cfg, mode, rate, n):
    folder.mkdir(parents=True, exist_ok=False)
    path = folder/"trial.db"
    parent = psutil.Process()
    parent.cpu_affinity(cfg["cpu_ids"])
    read, write = CTX.Pipe(False)
    stop = CTX.Event()
    total = rate*(cfg["warm_s"]+cfg["window_s"])*2
    process = CTX.Process(target=owner, args=(path, total, cfg["attempt_ms"], write, stop, mode))
    process.start()
    write.close()
    try:
        clients = Clients(cfg, receive(read), n)
        data = clients.run(rate, [parent, psutil.Process(process.pid)], path)
    finally:
        read.close()
        stop.set()
        end(process)
    data.update(mode=mode, rate=rate, workers=n, config=cfg, credits=total,
                profile=json.loads(path.with_suffix(".json").read_text()))
    save(folder/"raw.json", data)
    return data
