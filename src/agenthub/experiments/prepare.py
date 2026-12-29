"""Prepare de-duplicated development data, reading only prompt text from test."""

import csv
import hashlib
import json
import math
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ..scorer import option_count
from .source import REVISION, SHA256, ensure_files


def digest(prompt: str) -> str:
    normalized = " ".join(unicodedata.normalize("NFKC", prompt).casefold().split())
    return hashlib.sha256(normalized.encode()).hexdigest()


def family(prompt: str) -> str:
    """Group requests by visible format, without using a benchmark source label."""
    count = option_count(prompt)
    if count == 2:
        return "binary"
    if count in (3, 4):
        return "short_choice"
    if count >= 5:
        return "extended_choice"
    return "other"


@dataclass
class Pair:
    task: str
    task_id: str | None
    key: str
    prompt: str
    results: dict = field(default_factory=dict)
    duplicate: bool = False


def partition(pairs: list[Pair], seed: int) -> dict[str, str]:
    """Deterministic 80/20 by task. Round the validation count per stratum."""
    groups = defaultdict(list)
    for pair in pairs:
        groups[pair.task].append(pair.key)
    split = {}
    for keys in groups.values():
        keys.sort(key=lambda key: digest(f"{seed}/{key}"))
        n = round(len(keys) / 5)
        for i, key in enumerate(keys):
            split[key] = "validation" if i < n else "fit"
    if len(split) != len(pairs):
        raise ValueError("Duplicate prompt across development groups")
    return split


def collect(db, raw: Path, models: tuple[str, str], seed: int):
    if models[0] == models[1]:
        raise ValueError("Expected distinct candidates")
    # Enforce a narrow projection even when 'test.parquet' contains other fields.
    test_rows = db.execute("SELECT DISTINCT query FROM read_parquet(?)",
                           [str(raw / "test.parquet")]).fetchall()
    held_out = {digest(text) for text, in test_rows if text}
    if not held_out:
        raise ValueError("Empty test prompt index")
    kept, audit = read_pairs(db, raw / "train.parquet", models, held_out)
    if held_out.intersection(kept):
        raise ValueError("Test contamination")
    split = partition(list(kept.values()), seed)
    if set(split.values()) != {"fit", "validation"}:
        raise ValueError("Need both development partitions")
    for pair in kept.values():
        audit["tasks"][pair.task][split[pair.key]] += 1
    audit.update(revision=REVISION, sha256=SHA256, models=models, split_seed=seed,
                 train_inventory=audit.pop("inventory"), train_rows=audit.pop("rows"),
                 test_unique_prompt_digests=len(held_out), remaining_test_overlap=0,
                 sizes=Counter(split.values()))
    return kept, split, audit


def read_pairs(db, path: Path, models: tuple[str, str], excluded: set[str]):
    """Apply identical pairing and validity checks to either benchmark split."""
    source_path = str(path)
    counts = db.execute("""
        SELECT task_name, metric, count(*), count(DISTINCT model_name)
        FROM read_parquet(?) GROUP BY 1, 2 ORDER BY 1, 2
    """, [source_path]).fetchall()
    source = [dict(task=t, metric=m, rows=r, workers=w) for t, m, r, w in counts]
    # Inventory all candidate-independent keys so even a pair missing both
    # workers gets counted. SQL NULL task IDs remain valid components of a key.
    pairs = {}
    for task, tid, prompt in db.execute("""
        SELECT DISTINCT task_name, task_id, query FROM read_parquet(?)
        WHERE metric='em_mc' ORDER BY 1, 2, 3
    """, [source_path]).fetchall():
        if not prompt or not prompt.strip():
            raise ValueError("Missing prompt in em_mc inventory")
        key = digest(prompt)
        pairs.setdefault((task, tid, key), Pair(task, tid, key, prompt))
    stats = {(t, w): Counter() for t, _, _ in pairs for w in models}
    rows = db.execute("""
        SELECT task_name, task_id, query, model_name, performance, response_time
        FROM read_parquet(?) WHERE metric='em_mc' AND model_name IN (?, ?)
    """, [source_path, *models]).fetchall()
    for task, tid, text, model, score, duration in rows:
        pair = pairs[task, tid, digest(text)]
        count = stats[task, model]
        count["rows"] += 1
        count["null_task_ids"] += tid is None
        count["bad_score"] += score not in (0, 1)
        count["bad_time"] += duration is None or not math.isfinite(duration) or duration <= 0
        if model in pair.results:
            count["extra_rows"] += 1
            pair.duplicate = True
        pair.results[model] = score, duration
    for model in models:
        if not any(model in p.results for p in pairs.values()):
            raise ValueError(f"Model absent from em_mc data: {model}")

    kept = {}
    reasons = Counter()
    per_task = defaultdict(Counter)
    for pair in pairs.values():
        for model in models:
            stats[pair.task, model]["missing"] += model not in pair.results
        if pair.key in excluded:
            reason = "test_overlap"
        elif pair.duplicate:
            reason = "ambiguous_pair"
        elif len(pair.results) != 2:
            reason = "missing_candidate"
        elif any(y not in (0, 1) for y, _ in pair.results.values()):
            reason = "nonbinary"
        elif any(t is None or not math.isfinite(t) or t <= 0 for _, t in pair.results.values()):
            reason = "invalid_time"
        elif pair.key in kept:
            reason = "repeat_prompt"
        else:
            kept[pair.key] = pair
            reason = "retained"
        reasons[reason] += 1
        per_task[pair.task][reason] += 1

    audit = {
        "inventory": source, "rows": sum(x["rows"] for x in source),
        "candidate_keys": len(pairs), "disposition": reasons, "tasks": per_task,
        "candidate_audit": [dict(task=t, worker=w, extra_rows=0) | dict(c)
                            for (t, w), c in sorted(stats.items())],
    }
    return kept, audit


def write_cache(folder: Path, kept: dict, split: dict, audit: dict):
    folder.mkdir(parents=True, exist_ok=True)
    staging = folder / "development.partial"
    staging.unlink(missing_ok=True)
    con = sqlite3.connect(staging)
    try:
        con.executescript("""
            CREATE TABLE requests (
                id TEXT PRIMARY KEY, split TEXT NOT NULL CHECK(split IN ('fit','validation')),
                prompt TEXT NOT NULL, family TEXT NOT NULL
            );
            CREATE TABLE outcomes (
                id TEXT, worker TEXT, correct INTEGER CHECK(correct IN (0,1)),
                seconds REAL CHECK(seconds > 0), PRIMARY KEY (id, worker)
            );
            CREATE TABLE metadata (audit TEXT NOT NULL);
        """)
        for key, pair in sorted(kept.items()):
            con.execute("INSERT INTO requests VALUES (?, ?, ?, ?)",
                        (key, split[key], pair.prompt, family(pair.prompt)))
            con.executemany("INSERT INTO outcomes VALUES (?, ?, ?, ?)",
                            [(key, m, int(y), t) for m, (y, t) in pair.results.items()])
        con.execute("INSERT INTO metadata VALUES (?)", [json.dumps(audit, sort_keys=True)])
        con.commit()
    finally:
        con.close()
    staging.replace(folder / "development.sqlite")
    with (folder / "manifest.csv").open("w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(["prompt_digest", "task", "split"])
        writer.writerows((k, kept[k].task, split[k]) for k in sorted(kept))


def prepare(root: Path, cfg: dict, offline: bool):
    import duckdb

    raw = root / "data/raw"
    ensure_files(raw, offline=offline)
    with duckdb.connect(config={"threads": 1, "memory_limit": "128MB"}) as db:
        kept, split, audit = collect(db, raw, (cfg["standard"], cfg["premium"]), cfg["split_seed"])
    write_cache(root / "data/local", kept, split, audit)
    report = root / "reports"
    report.mkdir(exist_ok=True)
    (report / "audit.json").write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return audit
