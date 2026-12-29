"""Executable acceptance checks for the live service and the frozen model."""

from collections import Counter
from contextlib import closing
import csv
from pathlib import Path
import sqlite3
from statistics import median, quantiles
import time
import tomllib

from ..experiments.replay import replay
from ..service.benchmark import Benchmark
from ..service.broker import clock_ms
from ..service.worker import compute
from .cluster import cluster, race, require, task


def wait_past(deadline):
    time.sleep(max(0, deadline - clock_ms() + 30) / 1000)


def audit(db_path, records, total):
    """Reconcile externally visible receipts with committed rows after shutdown."""
    with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        require(db.execute("PRAGMA integrity_check").fetchone() == ("ok",), "storage integrity")
        require(not db.execute("PRAGMA foreign_key_check").fetchall(), "invalid reference")
        ids = dict(db.execute("SELECT id,state FROM tasks WHERE finished IS NOT NULL"))
        attempts = list(db.execute("""
            SELECT a.id,a.task,a.worker,d.amount,f.status FROM attempts a
            JOIN debits d ON d.attempt=a.id JOIN feedback f ON f.attempt=a.id ORDER BY a.id"""))
        for table in ("tasks", "attempts", "feedback", "debits", "pending"):
            count = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            expected = {"tasks": len(records), "pending": 0}.get(table, len(attempts))
            require(count == expected, f"{table} count mismatch")
        over = db.execute("""SELECT t.id FROM tasks t JOIN attempts a ON a.task=t.id
             JOIN debits d ON d.attempt=a.id GROUP BY t.id HAVING sum(d.amount)>t.cap""").fetchall()
        require(not over, "per-task spend exceeded cap")
    seen = sorted((a["id"], r["id"], a["worker"], a["amount"], a["status"])
                  for r in records for a in r["attempts"])
    require(attempts == seen and ids == {r["id"]: r["state"] for r in records}, "receipt mismatch")
    spent = sum(row[3] for row in attempts)
    require(spent <= total, "global spend exceeded cap")
    return dict(tasks=len(ids), outcomes=Counter(ids.values()), attempts=len(attempts), debits=len(attempts),
                feedback=len(attempts), spent=spent, cap=total, integrity="ok", unresolved=0,
                worker_attempts=Counter(row[2] for row in attempts))


def write_trace(path, records):
    with path.open("w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(["task", "state", "attempt", "worker", "status", "credits",
                         "submit_ms", "issue_ms", "claim_ms", "resolve_ms", "latency_ms"])
        for r in records:
            for a in r["attempts"]:
                writer.writerow([r["id"], r["state"], a["id"], a["worker"], a["status"],
                                 a["amount"], r["submitted"], a["issued"], a["claimed"],
                                 a["resolved"], r["finished"] - r["submitted"]])


def live(folder: Path, fault=True):
    path = folder / ("fault.sqlite" if fault else "clean.sqlite")
    names = ["alpha", "bravo", "charlie"]
    total = 102 if fault else 100
    bad = {"job031", "job078"} if fault else set()
    duplicates = {"job001", "job043", "job079"} if fault else set()
    submissions, details = {}, {}
    with cluster(path, total, names) as c:
        def submit(i):
            body = task(i)
            submissions[body["id"]] = body
            receipt = c.http("/tasks", body)
            if body["id"] in duplicates:
                require(c.http("/tasks", body) == receipt, "changed receipt")
                c.http("/tasks", dict(body, payload=[999]), expect=409)
            return receipt

        def drain(n):
            served = 0
            stop = time.monotonic() + 10
            while served < n and time.monotonic() < stop:
                work = c.peers(bad=bad, duplicate=duplicates)
                done = sum(bool(x) for x in work.values())
                served += done
                if not done:
                    time.sleep(.01)
            require(served == n, "requester did not observe expected completions")

        def batch(start, stop):
            for lo in range(start, stop, 10):
                c.peers("renew")
                for i in range(lo, min(lo + 10, stop)):
                    submit(i)
                # This requester makes no status calls while the workers drain.
                drain(min(10, stop - lo))

        if fault:
            batch(0, 20)
            receipt = submit(20)
            a = c.get("job020")["attempts"][0]
            require(a["claimed"] is None and a["amount"] == 1, "crash boundary missed")
            require(c.http("/health") == dict(remaining=total - 21, feedback=20), "pre-crash mismatch")
            start = time.perf_counter()
            c.stop_server(kill=True)
            wait_past(a["expires"])
            start_boot = time.perf_counter()
            c.start()
            health = c.http("/health")
            details["restart_ms"] = round((time.perf_counter() - start_boot) * 1000, 2)
            require(health == dict(remaining=total - 22, feedback=21), "startup reconciliation failed")
            require(c.http("/tasks", submissions["job020"]) == receipt, "reconnect lost receipt")
            drain(1)
            require(c.get("job020")["state"] == "success", "broker recovery")
            details["crash_to_success_ms"] = round((time.perf_counter() - start) * 1000, 2)

            submit(21)
            held = [(name, job) for name, job in c.peers("hold").items() if job]
            require(len(held) == 1, "worker disconnect boundary missed")
            name, job = held[0]
            # A short lease makes the failed peer ineligible before its attempt expires.
            c.peers("register", [name], lease=200)
            c.stop_worker(name, kill=True)
            wait_past(job["expires"])
            drain(1)
            recovered = c.get("job021")
            require(recovered["state"] == "success" and recovered["attempts"][1]["worker"] != name,
                    "retry did not move to another worker")
            c.http("/result", dict(attempt=job["attempt"], worker=name, result=compute(job, name)),
                   expect=409)
            require(c.get("job021") == recovered, "late result overwrote receipt")
            c.spawn(name)
            c.peers("register", [name], lease=15000)
            batch(22, 100)
        else:
            batch(0, 100)
        records = [c.get(key) for key in submissions]
        require(c.http("/health") == dict(remaining=0, feedback=total), "live accounting mismatch")
        for r in records:
            key = r["id"]
            body = submissions[key]
            expected = sum(body["payload"]) if body["kind"] == "sum" else sorted(body["payload"])
            require(r["state"] == ("incorrect" if key in bad else "success"), "bad outcome")
            require(r["result"] == (None if key in bad else expected), "wrong verified result")
            retry = fault and key in ("job020", "job021")
            expected_status = (["timeout"] if retry else []) + [r["state"]]
            require([a["status"] for a in r["attempts"]] == expected_status, "unexpected attempts")
    stats = audit(path, records, total)
    write_trace(path.with_suffix(".csv"), records)
    latency = [r["finished"] - r["submitted"] for r in records]
    stats.update(details, server_processes=c.process_stats,
                 p50_ms=median(latency), p95_ms=quantiles(latency, n=100, method="inclusive")[94],
                 peak_latency_ms=max(latency), injected_wrong=len(bad), duplicate_submissions=len(duplicates),
                 duplicate_results=len(duplicates), conflicting_submissions=len(duplicates),
                 stale_replies=int(fault), forced_retries=2 if fault else 0)
    if fault:
        stats["last_credit_race"] = race(folder / "race.sqlite")
    return stats


def benchmark(root, folder):
    model = Benchmark(root)
    expected = replay(model.examples, model.policy, model.deadline, model.pct, model.seed)
    path = folder / "benchmark.sqlite"
    records, virtual_us = [], 0
    with cluster(path, model.budget.credits, ["standard", "premium"], expiry=5000,
                 benchmark_root=root) as c:
        for i, decision in enumerate(expected):
            key = f"q{i}"
            c.http("/tasks", dict(id=key, kind="benchmark", payload=i, cap=3,
                                  deadline_ms=clock_ms() + 10000))
            jobs = c.peers()
            require(sum(bool(j) for j in jobs.values()) == 1, "replay delivery mismatch")
            r = c.get(key)
            a, = r["attempts"]
            require(a["worker"] == decision.worker.name.lower()
                    and a["amount"] == decision.worker.value
                    and (r["state"] == "success") == decision.reward
                    and (r["state"] == "timeout") == decision.timed_out
                    and a["elapsed_us"] == round(decision.elapsed * 1_000_000),
                    f"routing parity failed at {key}")
            virtual_us += a["elapsed_us"]
            records.append(r)
    result = audit(path, records, model.budget.credits)
    result.update(mismatches=0, virtual_elapsed_us=virtual_us, server_processes=c.process_stats)
    write_trace(path.with_suffix(".csv"), records)
    return result


def simulator(root):
    from ..experiments.synthetic import potential_outcomes, run, POLICIES
    cfg = tomllib.loads((root / "configs/study.toml").read_text())["simulation"]
    seed = cfg["seed_start"]
    draws = potential_outcomes(seed, cfg["tasks"])
    return [run(cfg, seed, "swap", name, draws)[0] for name in POLICIES]
