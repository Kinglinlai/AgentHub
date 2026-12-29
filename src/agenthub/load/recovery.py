"""Loopback fault injection in a fresh database. Only our own child processes are stopped."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

from ..demo.cluster import CTX, end, receive, require
from ..demo.scenarios import audit
from ..service.broker import Problem, clock_ms
from ..service.http import call
from ..service.v2 import serve
from ..service.worker import registration, compute
from .driver import ROOT, save


def wait_until(stamp):
    sleep(max(0, (stamp-clock_ms())/1000))


def packet(key, kind="sum", cap=1):
    return dict(id=key, payload=[i*37 % 99 for i in range(32)], kind=kind,
                cap=cap, deadline_ms=clock_ms()+1000)


def holder(pipe):
    while (cmd := pipe.recv()) is not None:
        port, path, body = cmd
        pipe.send(call(port, path, body))


class Rig:
    def __init__(self, path, indexed, credits):
        self.path, self.indexed, self.credits = path, indexed, credits
        self.peer = self.server = None

    def boot(self):
        start = perf_counter()
        self.stop = CTX.Event()
        read, write = CTX.Pipe(False)
        self.server = CTX.Process(target=serve, args=(self.path, 0, self.credits, 700),
                                 kwargs=dict(indexed=self.indexed, ready=write, stop=self.stop))
        self.server.start()
        write.close()
        self.port = receive(read)
        read.close()
        return round((perf_counter()-start)*1000, 3)

    def halt(self, kill=False):
        if self.server:
            server, self.server = self.server, None
            if not kill:
                self.stop.set()
            end(server, kill)

    def spawn(self):
        self.pipe, other = CTX.Pipe()
        self.peer = CTX.Process(target=holder, args=(other,))
        self.peer.start()
        other.close()

    def retire(self, kill=False):
        if self.peer:
            peer, self.peer = self.peer, None
            if not kill:
                self.pipe.send(None)
            end(peer, kill)
            self.pipe.close()

    def remote(self, path, body):
        self.pipe.send((self.port, path, body))
        return receive(self.pipe)

    def post(self, route, args, expected=200):
        return call(self.port, route, args, expect=expected)

    def task(self, key):
        return call(self.port, "/tasks/"+key)

    def submit(self, args):
        return self.post("/tasks", args)


def drain(rig, worker, count):
    start = perf_counter()
    for _ in range(count):
        while not (job := rig.post("/claim", worker)):
            require(perf_counter()-start < 8, "background worker did not drain")
            sleep(.005)
        sleep(.02)
        reply = rig.post("/result", worker | dict(attempt=job["attempt"], result=compute(job,"")))
        require(reply["status"] == "success", "background result failed")


def recover_paid_batch(rig, worker):
    """A crash can consume the remaining lease. Never retry a one-credit task."""
    stale = 0
    while job := rig.post("/claim", worker):
        sleep(.02)
        try:
            answer = rig.post("/result", worker | dict(attempt=job["attempt"], result=compute(job,"")))
            require(answer["status"]=="success", "wrong recovered answer")
        except Problem as error:
            if error.status != 409 or rig.task(job["id"])["state"] != "timeout":
                raise
            # The result arrived after expiry. Computation has stopped, so a separate
            # cancellation acknowledgment can now safely release the held slot.
            rig.post("/cancelled", worker | dict(attempt=job["attempt"]))
            stale += 1
    return stale


def background(rig, start, n):
    # Four clients drain the same logical worker. One-second deadlines start at submission.
    def submit(i):
        return rig.submit(packet("sort"+str(i), "sort"))
    with ThreadPoolExecutor(8) as pool:
        serving = [pool.submit(drain, rig, {"worker":"sorter","session":"s"}, n//4) for _ in range(4)]
        for i in range(start, start+n, 4):
            list(pool.map(submit, range(i, i+4)))
            sleep(.08)
        for future in serving:
            future.result()


def reply(rig, worker, job):
    args = worker | dict(attempt=job["attempt"], result=compute(job,""))
    result = rig.post("/result", args)
    require(result["status"] == "success" and rig.post("/result", args)==result, "delivery mismatch")
    rig.post("/result", args | {"result":-999}, 409)


def faults(path, indexed):
    initial, wave = 12, 48
    # One intentional timeout, one recovered job, a paid retry, a second
    # intentional timeout, a replacement job and one winner in the final race.
    total = initial + wave*2 + 7
    rig = Rig(path, indexed, total)
    peer = dict(worker="sum", session="v1")
    sorter = dict(worker="sorter", session="s")
    details = {}
    try:
        rig.boot()
        rig.spawn()
        rig.remote("/register", registration("sum",lease=5000) | peer | dict(kinds=["sum"]))
        rig.post("/register", registration("sorter",lease=30000) | sorter |
                 dict(kinds=["sort"],capacity=16))
        with ThreadPoolExecutor(6) as pool:
            list(pool.map(lambda i:rig.submit(packet("sort"+str(i),"sort")),range(initial)))
        first = packet("first")
        receipt = rig.submit(first)
        held = rig.remote("/claim", peer)
        require(held["id"]=="first", "missing held attempt")
        last = rig.task("sort11")["attempts"][0]
        require(last["amount"] == 1 and last["claimed"] is None, "missing committed debit")
        cut = clock_ms()
        rig.halt(kill=True)
        details["occupied_restart_ms"] = rig.boot()
        require(rig.submit(first)==receipt, "duplicate changed receipt")
        rig.post("/tasks", first | {"cap":2}, 409)
        require(rig.task("sort11")["attempts"][0]["id"]==last["id"], "lost paid assignment")
        with ThreadPoolExecutor(4) as pool:
            started = [pool.submit(recover_paid_batch, rig, sorter) for _ in range(4)]
            details["late_replies"] = sum(f.result() for f in started)
        details["crash_to_batch_done_ms"] = clock_ms()-cut
        with ThreadPoolExecutor(1) as pool:
            load = pool.submit(background, rig, initial, wave)
            wait_until(held["expires"]+15)
            pending = rig.remote("/cancellations", peer)
            require(pending["attempts"]==[held["attempt"]], "timeout did not hold slot")
            require(rig.task("first")["state"]=="timeout", "timeout hidden")
            rig.submit(packet("second"))
            rig.post("/result", peer | dict(attempt=held["attempt"], result=compute(held,"")), 409)
            sleep(.12)
            require(not rig.remote("/claim", peer), "premature reuse")
            ack = peer | dict(attempt=held["attempt"])
            stamp = rig.remote("/cancelled", ack)
            require(rig.remote("/cancelled", ack)==stamp, "duplicate ack")
            details["ack_lag_ms"] = stamp["released"]-held["expires"]
            reply(rig, peer, rig.remote("/claim", peer))
            rig.submit(packet("retry",cap=2))
            job = rig.remote("/claim",peer)
            wait_until(job["expires"]+10)
            rig.remote("/cancelled", peer | dict(attempt=job["attempt"]))
            retry = rig.remote("/claim",peer)
            require(retry["attempt"] != job["attempt"], "retry not charged separately")
            reply(rig, peer, retry)
            load.result()
        renewed = rig.remote("/register", registration("sum",lease=1750) | peer | dict(kinds=["sum"]))
        with ThreadPoolExecutor(1) as pool:
            load = pool.submit(background, rig, initial+wave, wave)
            rig.submit(packet("orphan"))
            orphan = rig.remote("/claim",peer)
            wait_until(orphan["expires"]+15)
            require(rig.remote("/cancellations",peer)["attempts"]==[orphan["attempt"]], "missing cancellation")
            rig.retire(kill=True)
            load.result()
        rig.halt(kill=True)
        details["quarantined_restart_ms"] = rig.boot()
        held_state = rig.task("orphan")
        require(held_state["state"]=="timeout", "lost terminal outcome")
        rig.spawn()
        wait_until(renewed["until_ms"]+10)
        rig.post("/renew",peer,409)
        rig.submit(packet("replacement"))
        require(rig.task("replacement")["state"]=="queued", "disappeared worker selected")
        new = dict(worker="sum",session="v2")
        rig.remote("/register",registration("sum") | new | dict(kinds=["sum"]))
        rig.post("/cancelled",peer | dict(attempt=orphan["attempt"]),409)
        reply(rig,new,rig.remote("/claim",new))
        require(call(rig.port,"/health")["remaining"]==1, "race budget")
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(rig.submit,[packet("left"),packet("right")]))
        reply(rig,new,rig.remote("/claim",new))
        details["race"] = sorted(rig.task(i)["state"] for i in ("left","right"))
        require(details["race"]==["rejected","success"], "last credit overspent")
        ids = ["sort"+str(i) for i in range(initial+2*wave)]
        records = [rig.task(key) for key in ids+["first","second","retry","orphan","replacement","left","right"]]
        require(all(r["state"] in ("success","timeout") and len(r["attempts"])==1
                    for r in records[:initial]), "invalid recovered batch")
        details["precrash_tasks"] = initial
        details["precrash_timeouts"] = sum(r["state"]=="timeout" for r in records[:initial])
        require(all(r["state"]=="success" and r["finished"]-r["submitted"]<=1000
                    for r in records[initial:len(ids)]), "missed background deadline")
        details["background"] = len(ids)
    finally:
        rig.retire()
        rig.halt()
    result = audit(path, records, total)
    with closing(sqlite3.connect(path)) as db:
        require(not db.execute("SELECT 1 FROM occupancy WHERE released IS NULL").fetchone(), "slot leak")
        releases = list(db.execute("""SELECT o.attempt,a.issued,o.cancelled,o.released,o.reason
            FROM occupancy o JOIN attempts a ON a.id=o.attempt WHERE o.worker='sum' ORDER BY a.id"""))
        require(all(r[3] is not None for r in releases), "slot leak")
        require(all(a[3] <= b[1] for a,b in zip(releases,releases[1:])), "overlap before release")
        require([r[4] for r in releases].count("ack")==2 and
                [r[4] for r in releases].count("replacement")==1, "missing release")
        origin = releases[0][1]
        details["sum_timeline"] = [dict(attempt=i,issued_ms=s-origin,cancelled_ms=c-origin if c else None,
                                      released_ms=e-origin,reason=why) for i,s,c,e,why in releases]
    missed = details["precrash_timeouts"]
    require(result["spent"] == total and result["outcomes"] == {"success":112-missed,"timeout":2+missed,"rejected":1},
            "unexpected outcomes")
    return dict(**details, **result)


def run(root=ROOT, runs=3, indexed=False):
    out = root/"reports/v2/week7"
    out.mkdir(exist_ok=True, parents=True)
    (root/"data/local/v2").mkdir(exist_ok=True, parents=True)
    trials = []
    with TemporaryDirectory(dir=root/"data/local/v2") as folder:
        for i in range(runs):
            row = faults(Path(folder)/f"recovery{i}.db", indexed)
            trials.append(row)
            print(i+1, row["outcomes"], row["spent"], row["occupied_restart_ms"], flush=True)
    save(out/("recovery_indexed.json" if indexed else "recovery.json"), dict(indexed=indexed,trials=trials))
