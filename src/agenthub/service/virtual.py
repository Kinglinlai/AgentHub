"""Transactional replay in integer microseconds. No wall-clock ticks or service sleeps."""

import json

from ..core import Budget
from .broker import Broker, check, encode

SCHEMA = """
CREATE TABLE IF NOT EXISTS cursor_state(
    id INTEGER PRIMARY KEY, position INTEGER, now INTEGER, rng TEXT
);
CREATE TABLE IF NOT EXISTS routes(
    task TEXT PRIMARY KEY REFERENCES tasks(id), idx INTEGER UNIQUE, worker TEXT,
    price INTEGER, ready INTEGER, view TEXT, released INTEGER
);
CREATE TABLE IF NOT EXISTS events(
    task TEXT PRIMARY KEY, worker TEXT, idx INTEGER, resolution INTEGER,
    status TEXT, release INTEGER
);
CREATE INDEX IF NOT EXISTS by_release ON events(release,idx);
"""


class VirtualBroker(Broker):
    def __init__(self, path, bench):
        super().__init__(path, bench.budget.credits, benchmark=bench)
        self.router = bench.scheduler
        self.db.executescript(SCHEMA)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("INSERT OR IGNORE INTO cursor_state VALUES(1,0,0,?)", (encode(bench.seed),))
            for model, price in bench.prices.items():
                self.db.execute("INSERT OR IGNORE INTO workers VALUES(?,?,?,?,?,?)",
                                (model, '["benchmark"]', self.router.slots, price, 0, 0))

    def tick(self):
        pass  # Only replay events can advance this clock.

    def health(self):
        return dict(self.one("""SELECT position,now,(SELECT count(*) FROM events) AS occupied,
            (SELECT count(*) FROM feedback) AS feedback FROM cursor_state""")) | {
                "remaining": self.remaining()}

    def capacities(self):
        active, waiting = ({m: {} for m in self.benchmark.prices} for _ in range(2))
        for model, i, issued, deadline in self.db.execute("""SELECT e.worker,e.idx,a.issued,a.expires
                FROM events e JOIN attempts a ON e.task=a.task ORDER BY a.id"""):
            active[model][i] = (issued, deadline)
        for model, i, deadline in self.db.execute("""SELECT r.worker,r.idx,t.deadline
                FROM tasks t JOIN routes r ON t.id=r.task WHERE t.state='queued' ORDER BY t.rowid"""):
            waiting[model][i] = deadline
        return active, waiting

    def budget(self, position):
        held, upgrades = self.one("""SELECT coalesce(sum(price),0),coalesce(sum(price=3),0)
            FROM routes r JOIN tasks t ON t.id=r.task WHERE state='queued'""")
        used = self.one("SELECT count(*) FROM debits WHERE amount=3")[0]
        left = self.benchmark.size - position
        free = self.remaining() - held
        quota = self.benchmark.budget.slots - used - upgrades
        check(free >= left and quota >= 0, "reservation drift", 409)
        return Budget(left, min(free, left + 2*quota))

    def issue(self, worker, now):
        while self.one("SELECT count(*) FROM events WHERE worker=?", worker)[0] < self.router.slots:
            row = self.one("""SELECT r.*,t.deadline FROM tasks t JOIN routes r ON r.task=t.id
                WHERE t.state='queued' AND r.worker=? ORDER BY t.rowid LIMIT 1""", worker)
            if not row:
                return
            task, deadline = row["task"], row["deadline"]
            if now >= deadline:
                self.finish(task, deadline, "expired")
                continue
            attempt = self.db.execute("""INSERT INTO attempts(task,worker,number,issued,expires,claimed)
                VALUES(?,?,1,?,?,?)""", (task, worker, now, deadline, now)).lastrowid
            self.db.execute("INSERT INTO debits VALUES(?,?)", (attempt, row["price"]))
            self.db.execute("UPDATE tasks SET state='assigned' WHERE id=?", (task,))
            status, end, release = self.benchmark.perform(row["idx"], worker, now, deadline)
            self.db.execute("INSERT INTO events VALUES(?,?,?,?,?,?)",
                            (task, worker, row["idx"], end, status, release))

    def advance(self, until):
        # Release and refill in (time, request index) order. At ties a waiting
        # request whose deadline is reached is no longer eligible to issue.
        while True:
            row = self.one("SELECT * FROM events ORDER BY release,idx LIMIT 1")
            now = min(until, row["release"]) if row else until
            for key, deadline in self.db.execute("""SELECT id,deadline FROM tasks
                    WHERE state='queued' AND deadline<=?""", (now,)).fetchall():
                self.finish(key, deadline, "expired")
            for event in self.db.execute("""SELECT e.*,a.id FROM events e JOIN attempts a ON e.task=a.task
                    JOIN tasks t ON t.id=e.task WHERE resolution<=? AND t.finished IS NULL
                    ORDER BY resolution,idx""", (now,)).fetchall():
                self.db.execute("INSERT INTO feedback(attempt,resolved,status) VALUES(?,?,?)",
                                (event["id"], event["resolution"], event["status"]))
                self.finish(event["task"], event["resolution"], event["status"])
            if not row or row["release"] > until:
                break
            self.db.execute("UPDATE routes SET released=? WHERE task=?", (now, row["task"]))
            self.db.execute("DELETE FROM events WHERE task=?", (row["task"],))
            self.issue(row["worker"], now)
        self.db.execute("UPDATE cursor_state SET now=?", (until,))

    def enqueue(self, body):
        i = body.get("payload")
        bench = self.benchmark
        check(type(i) is int and 0 <= i < bench.size, "bad replay position")
        task = bench.stream[i]
        key, deadline = f"q{i}", task.arrival+bench.deadline
        check(body == dict(kind="benchmark", id=key, payload=i, cap=3, deadline_us=deadline),
              "invalid replay envelope", 409)
        receipt = {"id": key, "receipt": "/tasks/"+key}
        if self.one("SELECT 1 FROM tasks WHERE id=?", key):
            return receipt
        pos, state = self.one("SELECT position,rng FROM cursor_state")
        check(pos < bench.size and bench.order[pos] == i, "out-of-order replay", 409)
        now = bench.ready(i)
        self.advance(now)
        self.db.execute("""INSERT INTO tasks VALUES(?, 'benchmark', ?, 3, ?, ?, 'queued', NULL, NULL)""",
                        (key, str(i), task.arrival, deadline))
        if now >= deadline:
            self.finish(key, deadline, "expired")
            self.db.execute("INSERT INTO routes VALUES(?,?,NULL,0,?,'{}',NULL)", (key,i,now))
        else:
            active, waiting = self.capacities()
            budget = self.budget(pos)
            version, internal, gauss = json.loads(state)
            self.router.rng.setstate((version, tuple(internal), gauss))
            tier, model = self.router.choose(task.scores, budget, now, deadline, active, waiting)
            budget.issue(tier)
            state = encode(self.router.rng.getstate())
            view = dict(active=active, waiting=waiting, remaining=budget.remaining, credits=budget.credits)
            self.db.execute("INSERT INTO routes VALUES(?,?,?,?,?,?,NULL)",
                            (key, i, model, tier.value, now, encode(view)))
            self.issue(model, now)
        self.db.execute("UPDATE cursor_state SET position=?,rng=?", (pos+1,state))
        return receipt

    def handle(self, method, path, body):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if method == "GET" and path == "/health":
                return self.health()
            if method == "GET" and path.startswith("/tasks/"):
                item = self.retrieve(path[7:])
                route = dict(self.one("SELECT * FROM routes WHERE task=?", path[7:]))
                route["view"] = json.loads(route["view"])
                return item | {"route":route, "clock_unit":"us"}
            if method == "POST" and path == "/tasks":
                return self.enqueue(body)
            if method == "POST" and path == "/advance":
                pos, now = self.one("SELECT position,now FROM cursor_state")
                bench = self.benchmark
                limit = bench.ready(bench.order[pos]) if pos < bench.size else 2**62
                until = body.get("until_us")
                check(type(until) is int and now <= until <= limit, "invalid advance", 409)
                self.advance(until)
                return self.health()
            check(False, "unknown replay route", 404)
