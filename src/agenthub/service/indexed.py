"""One-writer active-set index. Authoritative attempts and feedback remain in WAL."""

from .broker import Broker


# The private TEMP table shadows the durable 'pending' view for this connection.
# A crash discards the index. SQLite rolls its updates back with the main writes.
INDEX = """
CREATE TEMP TABLE pending (
    id INTEGER PRIMARY KEY, task TEXT NOT NULL, worker TEXT NOT NULL, number INTEGER NOT NULL,
    issued INTEGER NOT NULL, expires INTEGER NOT NULL, claimed INTEGER
);
CREATE INDEX temp.by_expiry ON pending(expires);
CREATE INDEX temp.by_owner ON pending(worker, claimed);
INSERT INTO pending SELECT * FROM main.pending;
CREATE TEMP TRIGGER track_issue AFTER INSERT ON main.attempts BEGIN
    INSERT INTO pending VALUES(new.id,new.task,new.worker,new.number,new.issued,new.expires,new.claimed);
END;
CREATE TEMP TRIGGER track_claim AFTER UPDATE OF claimed ON main.attempts BEGIN
    UPDATE pending SET claimed=new.claimed WHERE id=new.id;
END;
CREATE TEMP TRIGGER track_resolution AFTER INSERT ON main.feedback BEGIN
    DELETE FROM pending WHERE id=new.attempt;
END;
"""


class IndexedBroker(Broker):
    def restore(self):
        super().restore()
        if not self.one("SELECT 1 FROM sqlite_temp_master WHERE name='pending'"):
            self.db.executescript(INDEX)
