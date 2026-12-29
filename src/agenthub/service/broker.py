"""Durable broker for side-effect-free tasks. One serialized SQLite writer."""

import json
import re
import sqlite3
import time
from random import Random

from ..online import Thompson


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=FULL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS settings (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), credits INTEGER NOT NULL,
    attempt_ms INTEGER NOT NULL, seed INTEGER NOT NULL, mode TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workers (
    id TEXT PRIMARY KEY, kinds TEXT NOT NULL, capacity INTEGER NOT NULL,
    price INTEGER NOT NULL, lease_ms INTEGER NOT NULL, until_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, cap INTEGER NOT NULL,
    submitted INTEGER NOT NULL, deadline INTEGER NOT NULL, state TEXT NOT NULL,
    finished INTEGER, result TEXT
);
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks(id),
    worker TEXT NOT NULL REFERENCES workers(id), number INTEGER NOT NULL CHECK(number IN (1,2)),
    issued INTEGER NOT NULL, expires INTEGER NOT NULL, claimed INTEGER,
    UNIQUE(task,number)
);
CREATE TABLE IF NOT EXISTS debits (
    attempt INTEGER PRIMARY KEY REFERENCES attempts(id), amount INTEGER NOT NULL CHECK(amount>0)
);
CREATE TRIGGER IF NOT EXISTS debit_update BEFORE UPDATE ON debits
BEGIN SELECT RAISE(ABORT,'immutable debit'); END;
CREATE TRIGGER IF NOT EXISTS debit_delete BEFORE DELETE ON debits
BEGIN SELECT RAISE(ABORT,'immutable debit'); END;
CREATE TABLE IF NOT EXISTS feedback (
    seq INTEGER PRIMARY KEY, attempt INTEGER NOT NULL UNIQUE REFERENCES attempts(id),
    resolved INTEGER NOT NULL, status TEXT NOT NULL, reply TEXT, elapsed_us INTEGER
);
CREATE TRIGGER IF NOT EXISTS terminal_once BEFORE UPDATE ON tasks WHEN OLD.finished IS NOT NULL
BEGIN SELECT RAISE(ABORT,'terminal task'); END;
CREATE INDEX IF NOT EXISTS queue ON tasks(state);
CREATE INDEX IF NOT EXISTS by_worker ON attempts(worker);
CREATE VIEW IF NOT EXISTS pending AS SELECT a.* FROM attempts a
    LEFT JOIN feedback f ON a.id=f.attempt WHERE f.attempt IS NULL;
"""


def clock_ms():
    return time.time_ns() // 1_000_000


class Problem(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def check(condition, message, status=400):
    if not condition:
        raise Problem(status, message)


def identifier(value):
    check(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value), "invalid ID")
    return value


def integer(value, minimum=1):
    check(type(value) is int and minimum <= value <= 2**62, "invalid integer")
    return value


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False)


class Broker:
    def __init__(self, path, credits, attempt_ms=1500, seed=42, *, clock=clock_ms, benchmark=None):
        self.clock, self.seed = clock, seed
        self.benchmark = benchmark
        self.total = integer(credits, 0)
        self.attempt_ms = integer(attempt_ms)
        self.db = db = sqlite3.connect(path, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.executescript(SCHEMA)
            settings = (credits, attempt_ms, seed, benchmark.identity if benchmark else "live")
            db.execute("INSERT OR IGNORE INTO settings VALUES(1,?,?,?,?)", settings)
            if tuple(db.execute("SELECT * FROM settings").fetchone())[1:] != settings:
                raise ValueError("Existing broker settings differ")
            self.restore()
            self.tick()
        except Exception:
            db.close()
            raise

    def restore(self):
        self.policy = Thompson(50, self.seed)
        for row in self.db.execute("""
                SELECT t.kind,a.worker,f.status FROM feedback f JOIN attempts a ON a.id=f.attempt
                JOIN tasks t ON a.task=t.id ORDER BY f.seq"""):
            self.policy.history[row["kind"], row["worker"]].append(row["status"] == "success")

    def close(self):
        self.db.close()

    def one(self, sql, *params):
        return self.db.execute(sql, params).fetchone()

    def remaining(self):
        return self.total - self.one("SELECT coalesce(sum(amount),0) FROM debits")[0]

    def register(self, body, now):
        worker = identifier(body.get("worker"))
        kinds = body.get("kinds")
        allowed = ("benchmark",) if self.benchmark else ("sum", "sort")
        check(isinstance(kinds, list) and kinds and all(k in allowed for k in kinds), "invalid capability")
        capacity = integer(body.get("capacity"))
        price = integer(body.get("price"))
        lease = integer(body.get("lease_ms"))
        check(lease <= 3_600_000, "lease too long")
        if self.benchmark:
            check(self.benchmark.prices.get(worker) == price, "unexpected benchmark worker")
        check(not self.one("SELECT 1 FROM pending WHERE worker=? GROUP BY worker HAVING count(*)>?",
                           worker, capacity), "capacity below current load", 409)
        self.db.execute("""INSERT INTO workers VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            kinds=excluded.kinds,capacity=excluded.capacity,price=excluded.price,
            lease_ms=excluded.lease_ms,until_ms=excluded.until_ms""",
            (worker, encode(sorted(set(kinds))), capacity, price, lease, now + lease))
        return {"until_ms": now + lease}

    def submit(self, body, now):
        key = identifier(body.get("id"))
        kind, payload = body.get("kind"), body.get("payload")
        deadline, cap = integer(body.get("deadline_ms")), integer(body.get("cap"), 0)
        if self.benchmark:
            check(kind == "benchmark" and type(payload) is int and 0 <= payload < self.benchmark.size
                  and key == f"q{payload}" and cap == 3, "invalid replay task")
        else:
            check(kind in ("sum", "sort") and isinstance(payload, list) and len(payload) <= 4096
                  and all(type(v) is int and abs(v) <= 10**12 for v in payload), "invalid task")
        signature = kind, encode(payload), cap, deadline
        old = self.one("SELECT kind,payload,cap,deadline FROM tasks WHERE id=?", key)
        if old:
            check(tuple(old) == signature, "idempotency conflict", 409)
        else:
            if self.benchmark:
                check(self.one("SELECT count(*) FROM tasks WHERE finished IS NOT NULL")[0] == payload,
                      "benchmark requires serial requests", 409)
            self.db.execute("""INSERT INTO tasks(id,submitted,kind,payload,cap,deadline,state)
                            VALUES(?,?,?,?,?,?,'queued')""", (key, now, *signature))
        return {"id": key, "receipt": f"/tasks/{key}"}

    def retrieve(self, key):
        t = self.one("SELECT * FROM tasks WHERE id=?", identifier(key))
        check(t, "unknown task", 404)
        attempts = [dict(a) for a in self.db.execute("""
            SELECT a.id,a.worker,a.issued,a.claimed,a.expires,d.amount,f.status,f.resolved,
                   f.elapsed_us FROM attempts a JOIN debits d ON d.attempt=a.id
            LEFT JOIN feedback f ON f.attempt=a.id WHERE a.task=? ORDER BY a.number""", (key,))]
        return dict(id=key, state=t["state"], submitted=t["submitted"], finished=t["finished"],
                    result=json.loads(t["result"]) if t["result"] else None, attempts=attempts)

    def finish(self, task, now, state, result=None):
        self.db.execute("UPDATE tasks SET state=?,finished=?,result=? WHERE id=?",
                        (state, now, result, task))

    def resolve(self, attempt, now, status, reply=None, elapsed=None):
        self.db.execute("""INSERT INTO feedback(attempt,resolved,status,reply,elapsed_us)
                         VALUES(?,?,?,?,?)""", (attempt["id"], now, status, reply, elapsed))
        key = attempt["task"]
        self.policy.history[attempt["kind"], attempt["worker"]].append(status == "success")
        if (status == "timeout" and attempt["number"] == 1 and now < attempt["deadline"]
                and not self.benchmark):
            self.db.execute("UPDATE tasks SET state='queued' WHERE id=?", (key,))
        else:
            self.finish(key, now, status, reply if status == "success" else None)

    def result(self, body, now):
        worker, attempt = identifier(body.get("worker")), integer(body.get("attempt"))
        check("result" in body, "missing result")
        reply = encode(body["result"])
        a = self.one("""SELECT a.*,t.kind,t.payload,t.deadline,f.status,f.reply
            FROM attempts a JOIN tasks t ON t.id=a.task LEFT JOIN feedback f ON f.attempt=a.id
            WHERE a.id=? AND a.worker=?""", attempt, worker)
        check(a, "unknown assignment", 404)
        check(a["claimed"] is not None, "unclaimed attempt", 409)
        if a["status"]:
            check(a["reply"] == reply, "stale or conflicting reply", 409)
            status = a["status"]
        else:
            payload = json.loads(a["payload"])
            elapsed = None
            if self.benchmark:
                status, elapsed = self.benchmark.verify(payload, worker, body["result"])
            else:
                expected = sum(payload) if a["kind"] == "sum" else sorted(payload)
                status = "success" if reply == encode(expected) else "incorrect"
            self.resolve(a, now, status, reply, elapsed)
        return {"attempt": attempt, "status": status}

    def claim(self, body, now):
        worker = identifier(body.get("worker"))
        check(self.one("SELECT 1 FROM workers WHERE id=? AND until_ms>?", worker, now),
              "registration required", 409)
        a = self.one("""SELECT a.*,t.kind,t.payload FROM pending a JOIN tasks t ON a.task=t.id
            WHERE worker=? AND claimed IS NULL ORDER BY a.id LIMIT 1""", worker)
        if not a:
            return {}
        self.db.execute("UPDATE attempts SET claimed=? WHERE id=?", (now, a["id"]))
        return dict(attempt=a["id"], id=a["task"], kind=a["kind"], payload=json.loads(a["payload"]),
                    expires=a["expires"])

    def dispatch(self, now):
        queued = self.db.execute("SELECT * FROM tasks WHERE state='queued' ORDER BY rowid").fetchall()
        if not queued:
            return
        workers = self.db.execute("SELECT * FROM workers WHERE until_ms>? ORDER BY id", (now,)).fetchall()
        loads = dict(self.db.execute("SELECT worker,count(*) FROM pending GROUP BY worker"))
        remaining = self.remaining()
        for t in queued:
            key = t["id"]
            if t["deadline"] <= now:
                self.finish(key, now, "expired")
                continue
            count, cost = self.one("""SELECT count(*),coalesce(sum(d.amount),0)
                         FROM attempts a JOIN debits d ON d.attempt=a.id WHERE task=?""", key)
            budget = min(remaining, t["cap"] - cost)
            matching = [w for w in workers if t["kind"] in json.loads(w["kinds"])]
            affordable = [w for w in matching if w["price"] <= budget]
            if budget <= 0 or (matching and not affordable and not self.benchmark):
                self.finish(key, now, "timeout" if count else "rejected")
                continue
            candidates = [w for w in affordable if loads.get(w["id"], 0) < w["capacity"]]
            if not candidates:
                continue
            seq = self.one("SELECT count(*) FROM attempts")[0]
            if self.benchmark:
                route = self.benchmark.choose(json.loads(t["payload"]), remaining)
                chosen = next((w for w in candidates if w["id"] == route), None)
                if not chosen:
                    continue
            else:
                rng = Random(self.seed + seq)

                def sample(w):
                    h = self.policy.history[t["kind"], w["id"]]
                    wins = sum(h)
                    return rng.betavariate(1 + wins, 1 + len(h) - wins)

                chosen = max(candidates, key=sample)
            worker, price = chosen["id"], chosen["price"]
            expires = min(now + self.attempt_ms, t["deadline"])
            attempt = self.db.execute("""INSERT INTO attempts(task,worker,number,issued,expires)
                VALUES(?,?,?,?,?)""", (key, worker, count + 1, now, expires)).lastrowid
            self.db.execute("INSERT INTO debits VALUES(?,?)", (attempt, price))
            self.db.execute("UPDATE tasks SET state='assigned' WHERE id=?", (key,))
            remaining -= price
            loads[worker] = loads.get(worker, 0) + 1

    def expire(self, now):
        for a in self.db.execute("""SELECT a.*,t.kind,t.deadline FROM pending a
                JOIN tasks t ON a.task=t.id WHERE a.expires<? ORDER BY a.expires,a.id""", (now,)).fetchall():
            self.resolve(a, now, "timeout")

    def tick(self):
        return self.handle("TICK", "", {})

    def handle(self, method, path, body):
        now = self.clock()
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                self.expire(now)
                if method in ("GET", "TICK"):
                    self.dispatch(now)
                if method == "TICK":
                    response = None
                elif method == "GET" and path.startswith("/tasks/"):
                    response = self.retrieve(path[7:])
                elif method == "GET" and path == "/health":
                    response = {"remaining": self.remaining(),
                                "feedback": self.one("SELECT count(*) FROM feedback")[0]}
                elif method == "POST" and path == "/renew":
                    key = identifier(body.get("worker"))
                    cursor = self.db.execute("UPDATE workers SET until_ms=?+lease_ms WHERE id=?", (now, key))
                    check(cursor.rowcount, "unknown worker", 404)
                    response = dict(self.one("SELECT until_ms FROM workers WHERE id=?", key))
                else:
                    actions = {"/register": self.register, "/tasks": self.submit,
                               "/claim": self.claim, "/result": self.result}
                    check(method == "POST" and path in actions, "unknown route", 404)
                    response = actions[path](body, now)
                if method == "POST":
                    self.dispatch(now)
                return response
        except Exception:
            # SQL rollback includes feedback rows. Never retain speculative wins.
            self.restore()
            raise
