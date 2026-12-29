"""Reconcile actual SQLite state with observed client outcomes, including failed sends."""

from collections import Counter
import sqlite3
from statistics import mean
from contextlib import closing

from .profile import percent


def summarize(folder, data):
    cfg, rate = data["config"], data["rate"]
    warm, seconds = cfg["warm_s"], cfg["window_s"]
    start = data["start_ms"] + warm*1000
    rows = data["rows"][warm*rate:]
    with closing(sqlite3.connect(folder/"trial.db")) as db:
        tasks = {int(i):(t, f, s) for i,t,f,s in db.execute("SELECT id,submitted,finished,state FROM tasks")}
        attempts, debits, feedback = [db.execute("SELECT count(*) FROM "+name).fetchone()[0]
                                      for name in ("attempts","debits","feedback")]
        spent = db.execute("SELECT coalesce(sum(amount),0) FROM debits").fetchone()[0]
        dangling = db.execute("""SELECT count(*) FROM attempts a LEFT JOIN feedback f ON a.id=f.attempt
            LEFT JOIN debits d ON d.attempt=a.id WHERE f.seq IS NULL OR d.amount IS NULL""").fetchone()[0]
        occupancy = db.execute("""SELECT sum(max(0,min(?,f.resolved)-max(?,a.issued)))
            FROM attempts a JOIN feedback f ON f.attempt=a.id""", (start+1000*seconds,start)).fetchone()[0]
        queue = list(db.execute("""SELECT submitted,coalesce(issued,finished) FROM tasks
                                  LEFT JOIN attempts ON task=tasks.id"""))
        valid = db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    ok = (valid and not dangling and attempts == debits == feedback == spent <= data["credits"]
          and all(f is not None for _,f,_ in tasks.values())
          and all(not row["accepted"] or row["i"] in tasks for row in data["rows"]))
    counts = Counter(r["outcome"] for r in rows)
    success = sum(r["outcome"] == "success" and r["latency"] <= cfg["deadline_ms"] for r in rows)
    lat = [r["latency"] if r["latency"] is not None else cfg["deadline_ms"] for r in rows]
    lag = percent([r["lag"] for r in rows])
    t = [start+1000*i+500 for i in range(seconds)]
    def depths(pairs):
        return [sum(s <= point < (e or float("inf")) for s,e in pairs) for point in t]
    backlog = depths([(s,e) for s,e,_ in tasks.values()])
    queued = depths(queue)
    width = min(10, max(1, seconds//2))
    delta = mean(backlog[-width:])-mean(backlog[:width])
    checks = dict(quality=success >= cfg["min_success"]*len(rows),
                  latency=percent(lat) <= cfg["max_p95_ms"], backlog=delta <= cfg["backlog_tolerance"],
                  generator=lag <= cfg["max_lag_p95_ms"] and len(rows) == seconds*rate, accounting=ok)
    return dict(mode=data["mode"], rate=rate, workers=data["workers"], ok=all(checks.values()),
        checks=checks, scheduled=len(rows), accepted=sum(r["accepted"] for r in rows),
        completed=sum(i>=warm*rate and s=="success" for i,(_,_,s) in tasks.items()),
        on_time=success, correct_pct=round(success*100/len(rows),3), useful_s=success/seconds,
        p50_ms=percent(lat,50), p95_ms=percent(lat), p99_ms=percent(lat,99), lag_ms=lag,
        backlog_delta=delta, backlog_peak=max(backlog), queue_peak=max(queued), queue_mean=mean(queued),
        statuses=dict(counts), accounting=ok, ledger=dict(tasks=len(tasks), attempts=attempts,
        debits=debits, feedback=feedback, spent=spent), errors=data["errors"], drain_s=data["drain_s"],
        cpu_s=data["cpu_s"], rss_mib=data["peak"]["rss"], peak_threads=data["peak"]["threads"],
        db_peak_bytes=data["peak"]["db"], db_growth_bytes=data["peak"]["db"]-data["db_start"],
        utilization=(occupancy or 0)/(1000*seconds*cfg["slots"]), profile=data["profile"], costs=data["costs"])
