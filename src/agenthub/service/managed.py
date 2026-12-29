"""Opt-in worker sessions with durable capacity holds after client timeout."""

from .broker import Broker, check, identifier, integer
from .indexed import IndexedBroker

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
    worker TEXT PRIMARY KEY REFERENCES workers(id), token TEXT NOT NULL, slots INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS generations(
    worker TEXT NOT NULL, token TEXT NOT NULL, PRIMARY KEY(worker,token)
);
CREATE TABLE IF NOT EXISTS occupancy(
    attempt INTEGER PRIMARY KEY REFERENCES attempts(id), worker TEXT NOT NULL, token TEXT NOT NULL,
    cancelled INTEGER, released INTEGER, reason TEXT
);
CREATE INDEX IF NOT EXISTS outstanding ON occupancy(worker,released);
"""


class Sessions:
    """For a managed worker, workers.capacity is usable capacity, excluding held slots."""

    identity = "session-live-v2"

    def __init__(self, *args, **kwargs):
        # Reuse Broker's database identity guard. A legacy server cannot reopen
        # a session database and silently discard the quarantine protocol.
        super().__init__(*args, benchmark=self, **kwargs)

    def restore(self):
        self.benchmark = None  # The task contract is live arithmetic.
        super().restore()
        self.db.executescript(SCHEMA)

    def session(self, worker):
        return self.one("""SELECT s.*,w.until_ms FROM sessions s JOIN workers w ON s.worker=w.id
                         WHERE worker=?""", worker)

    def authenticate(self, body, now):
        worker = identifier(body.get("worker"))
        old = self.session(worker)
        if old:
            check(old["token"] == body.get("session") and old["until_ms"] > now,
                  "fresh registration required", 409)
        else:
            check("session" not in body, "unknown session", 409)
        return old

    def register(self, body, now):
        worker = identifier(body.get("worker"))
        old = self.session(worker)
        if old is None and "session" not in body:
            return super().register(body, now)
        token = identifier(body.get("session"))
        slots = integer(body.get("capacity"))
        if old and token == old["token"]:
            self.authenticate(body, now)
            check(slots == old["slots"], "session capacity changed", 409)
        else:
            exists = self.one("SELECT until_ms FROM workers WHERE id=?", worker)
            check(not exists or exists[0] <= now, "worker still leased", 409)
            check(not self.one("SELECT 1 FROM pending WHERE worker=?", worker),
                  "old attempts still active", 409)
            check(not self.one("SELECT 1 FROM generations WHERE worker=? AND token=?", worker, token),
                  "retired session", 409)
            self.db.execute("INSERT INTO generations VALUES(?,?)", (worker, token))
            self.db.execute("""UPDATE occupancy SET released=?,reason='replacement'
                WHERE worker=? AND released IS NULL AND cancelled IS NOT NULL""", (now, worker))
        reply = super().register(body, now)
        self.db.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?)", (worker, token, slots))
        self.refresh(worker)
        return reply

    def refresh(self, worker):
        held = self.one("""SELECT count(*) FROM occupancy WHERE worker=?
                         AND cancelled IS NOT NULL AND released IS NULL""", worker)[0]
        slots = self.session(worker)["slots"]
        check(0 <= held <= slots, "capacity imbalance", 409)
        self.db.execute("UPDATE workers SET capacity=? WHERE id=?", (slots-held, worker))

    def claim(self, body, now):
        session = self.authenticate(body, now)
        job = super().claim(body, now)
        if session and job:
            self.db.execute("INSERT INTO occupancy(attempt,worker,token) VALUES(?,?,?)",
                            (job["attempt"], session["worker"], session["token"]))
        return job

    def result(self, body, now):
        self.authenticate(body, now)
        return super().result(body, now)

    def resolve(self, attempt, now, status, reply=None, elapsed=None):
        super().resolve(attempt, now, status, reply, elapsed)
        if status == "timeout":
            changed = self.db.execute("UPDATE occupancy SET cancelled=? WHERE attempt=?",
                                      (now, attempt["id"])).rowcount
            if changed:
                self.refresh(attempt["worker"])
        else:
            self.db.execute("UPDATE occupancy SET released=?,reason='result' WHERE attempt=?",
                            (now, attempt["id"]))

    def control(self, path, body, now):
        worker = identifier(body.get("worker"))
        session = self.authenticate(body, now)
        if path == "/renew":
            cur = self.db.execute("UPDATE workers SET until_ms=?+lease_ms WHERE id=?", (now, worker))
            check(cur.rowcount, "unknown worker", 404)
            return dict(self.one("SELECT until_ms FROM workers WHERE id=?", worker))
        check(session, "managed registration required", 409)
        if path == "/cancellations":
            return {"attempts": [r[0] for r in self.db.execute("""SELECT attempt FROM occupancy
                WHERE worker=? AND token=? AND cancelled IS NOT NULL AND released IS NULL
                ORDER BY attempt""", (worker, session["token"]))]}
        attempt = integer(body.get("attempt"))
        row = self.one("""SELECT cancelled,released FROM occupancy WHERE attempt=?
                        AND worker=? AND token=?""", attempt, worker, session["token"])
        check(row and row["cancelled"] is not None, "no matching cancellation", 409)
        if row["released"] is None:
            self.db.execute("UPDATE occupancy SET released=?,reason='ack' WHERE attempt=?", (now,attempt))
            self.refresh(worker)
        return dict(attempt=attempt, released=row["released"] if row["released"] is not None else now)

    def handle(self, method, path, body):
        if method != "POST" or path not in ("/renew", "/cancellations", "/cancelled"):
            return super().handle(method, path, body)
        now = self.clock()
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                self.expire(now)
                response = self.control(path, body, now)
                self.dispatch(now)
                return response
        except Exception:
            self.restore()
            raise


class ManagedBroker(Sessions, Broker):
    pass


class IndexedManagedBroker(Sessions, IndexedBroker):
    pass
