"""Publish aggregate evidence only. Raw requests and trial databases stay local."""

import argparse
from collections import defaultdict
from contextlib import closing
import csv
import json
import re
import sqlite3
from statistics import median

from .driver import ROOT, CONFIG, digest, save, settings
from .metrics import summarize


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit(folder, data):
    """Check observable state, attempt uniqueness, per-task caps and original payloads."""
    with closing(sqlite3.connect(f"{(folder/'trial.db').as_uri()}?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("Broken reference")
        rows = db.execute("""SELECT t.id,t.state,t.kind,t.payload,t.result,t.finished,t.submitted,
            a.number,f.status,d.amount,t.cap FROM tasks t
            LEFT JOIN attempts a ON a.task=t.id LEFT JOIN debits d ON d.attempt=a.id
            LEFT JOIN feedback f ON f.attempt=a.id""")
        seen = set()
        for key, state, kind, payload, answer, end, start, number, status, price, cap in rows:
            if key in seen or end is None or end < start or (price or 0)>cap or cap!=1:
                raise ValueError(f"Invalid lifetime or double issue for {key}")
            if (number is None and state not in ("expired","rejected")) or (
                    number is not None and (number!=1 or price!=1 or state!=status)):
                raise ValueError(f"Invalid ledger for {key}")
            if state=="success":
                values = json.loads(payload)
                expected = sum(values) if kind=="sum" else sorted(values)
                if json.loads(answer)!=expected:
                    raise ValueError(f"Incorrect verified response for {key}")
            seen.add(key)
        if not all(not row["accepted"] or str(row["i"]) in seen for row in data["rows"]):
            raise ValueError("Missing accepted task")


def flatten(run, trial, summary):
    row = {k:v for k,v in summary.items() if not isinstance(v, (dict,list))}
    row.update(run=run, trial=trial, driver_cpu_s=summary["cpu_s"][0], broker_cpu_s=summary["cpu_s"][1],
               http_errors=sum(summary["errors"].values()), **summary["ledger"])
    row.update({"pass_"+k:v for k,v in summary["checks"].items()})
    for k in ("expire","dispatch","begin_wait","commit_or_rollback","http_owner","tick"):
        for metric in ("mean","p95","total"):
            row[f"{k}_{metric}_ms"] = summary["profile"][k][metric]
    for path in ("/register","/renew","/tasks","/claim","/result","/status"):
        for metric in ("n","mean","p95"):
            row[path[1:]+"_"+metric] = summary["costs"].get(path,{}).get(metric)
    return row


def decision(rows, cfg):
    groups = defaultdict(list)
    for row in rows:
        groups[row["mode"], row["rate"]].append(row)
    summaries, sustainable = [], {}
    for (mode, rate), group in sorted(groups.items()):
        if len(group)!=cfg["repeat"] or len(set(r["trial"] for r in group))!=cfg["repeat"]:
            raise ValueError("Incomplete boundary")
        if not all(r["pass_generator"] for r in group):
            raise ValueError("Replace generator-limited runs before assessing capacity")
        passed = sum(r["ok"] for r in group)
        if passed>=cfg["min_pass"]:
            sustainable[mode] = max(rate, sustainable.get(mode,0))
        keys = ("p95_ms","p99_ms","lag_ms","correct_pct","useful_s","driver_cpu_s","broker_cpu_s",
                "db_peak_bytes","db_growth_bytes","drain_s","utilization","expire_total_ms",
                "dispatch_total_ms","begin_wait_p95_ms","backlog_delta","rss_mib")
        medians = {k:median(r[k] for r in group) for k in keys}
        summaries.append(dict(mode=mode, rate=rate, passed=passed, median=medians,
                              max_rss_mib=max(r["rss_mib"] for r in group)))
    base, new = (sustainable.get(k) for k in ("baseline","indexed"))
    gain = new/base-1 if base and new else None
    # Only compare tail latency where both configurations sustain the rate.
    latency = {}
    for mode, rate in groups:
        if mode!="indexed" or ("baseline",rate) not in groups:
            continue
        a, b = (sorted(groups[m,rate],key=lambda r:r["trial"]) for m in ("baseline","indexed"))
        if min(sum(r["ok"] for r in x) for x in (a,b))>=cfg["min_pass"]:
            gains = [1-y["p95_ms"]/x["p95_ms"] for x,y in zip(a,b,strict=True)]
            latency[str(rate)] = dict(median=median(gains), passes=sum(g>=.20 for g in gains))
    target = (gain is not None and gain>=.25) or any(v["passes"]>=cfg["min_pass"] for v in latency.values())
    accounting = all(r["accounting"] for r in rows)
    return dict(summaries=summaries, highest_passing=sustainable, rate_gain=gain,
                paired_latency=latency, accounting=accounting, performance_target=target,
                selected="indexed" if target and accounting else "baseline")


def verify_recovery(output):
    parity = read(output/"parity.json")
    if set(parity) != {"primary", "burst"}:
        raise ValueError("Missing replay comparison")
    for replay in parity.values():
        counts = replay["counts"]
        if (replay["mismatches"] or not replay["restart"]["occupied"] or counts["tasks"]!=2150
                or counts["pending"] or counts["events"] or counts["spent"]>replay["cap"]
                or not counts["attempts"]==counts["debits"]==counts["feedback"]==counts["issued"]):
            raise ValueError("Replay mismatch")
    for indexed in (False, True):
        report = read(output/("recovery_indexed.json" if indexed else "recovery.json"))
        if report["indexed"]!=indexed or not report["trials"]:
            raise ValueError("Missing recovery results")
        for trial in report["trials"]:
            timeline = trial["sum_timeline"]
            if (trial["unresolved"] or trial["integrity"]!="ok" or trial["spent"]>trial["cap"]
                    or trial["race"]!=["rejected","success"]
                    or trial["tasks"]!=sum(trial["outcomes"].values())
                    or not trial["debits"]==trial["feedback"]==trial["attempts"]==trial["spent"]
                    or any(a["released_ms"]>b["issued_ms"] for a,b in zip(timeline,timeline[1:]))):
                raise ValueError("Recovery invariant failed")


def publish(root, names, paired):
    if not paired or not set(paired) <= set(names) or len(set(names)) != len(names):
        raise ValueError("Supply distinct run names including the paired trials")
    if any(not re.fullmatch(r"[a-zA-Z0-9_-]+", name) for name in names):
        raise ValueError("Invalid run name")
    output = root/"reports/v2/week7"
    output.mkdir(parents=True,exist_ok=True)
    verify_recovery(output)
    summaries, inputs, rows, boundary = {}, {}, [], []
    for name in names:
        folder = root/"data/local/v2/load"/name
        meta = read(folder/"run.json")
        if meta["args"]["smoke"] or meta["sources"]["load.toml"]!=digest(CONFIG):
            raise ValueError("Smoke or incompatible configuration")
        inputs[name] = meta
        if name in paired and (meta["args"]["mode"]!="paired"
                               or meta["args"]["rounds"]!=settings()["repeat"]):
            raise ValueError("Only repeated paired runs can determine capacity")
        rates = meta["args"]["rates"]
        if rates:
            workers = meta["args"]["workers"] or [settings()["workers"]]
            modes = ["baseline","indexed"] if meta["args"]["mode"]=="paired" else [meta["args"]["mode"]]
            expected = {f"{m}-{w}-{rate}-{i+1}" for w in workers for m in modes for rate in rates
                        for i in range(meta["args"]["rounds"])}
            if {p.parent.name for p in folder.glob("*/summary.json")}!=expected:
                raise ValueError(f"Incomplete trial set in {name}")
        for src in sorted(folder.glob("*/summary.json")):
            raw = read(src.parent/"raw.json")
            if raw["config"]!=settings():
                raise ValueError("Mismatched workload")
            s = summarize(src.parent, raw)
            if s!=read(src) or not s["accounting"]:
                raise ValueError("Aggregate changed or ledger did not reconcile")
            audit(src.parent,raw)
            summaries[name+"/"+src.parent.name] = s | dict(raw_sha256=digest(src.parent/"raw.json"))
            row = flatten(name, int(src.parent.name.split("-")[-1]), s)
            rows.append(row)
            if name in paired:
                boundary.append(row)
    outcome = decision(boundary, settings())
    with (output/"load.csv").open("w",newline="",encoding="utf-8") as f:
        writer = csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    save(output/"trials.json", dict(launches=inputs, trials=summaries))
    save(output/"decision.json", outcome)
    print(len(rows),"trials",outcome["highest_passing"],outcome["selected"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("runs", nargs="+")
    parser.add_argument("--paired", nargs="+",required=True)
    args = parser.parse_args()
    publish(ROOT, args.runs, args.paired)
