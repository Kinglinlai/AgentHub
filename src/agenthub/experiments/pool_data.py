"""Audit the pinned multiple-choice matrix and reserve GSM8K without scoring its test split."""

import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import isfinite
from statistics import quantiles

import duckdb

from ..core import Request
from .prepare import collect, digest, family
from .replay import Outcome


@dataclass(frozen=True)
class Row:
    request: Request
    outcomes: dict[str, Outcome]


def valid(y, t):
    return y in (0, 1) and t is not None and isfinite(t) and t > 0


def common_rows(records, pairs, split, names):
    """Anchor all joins to the exact v1 representative. Never impute missing outcomes."""
    cells = defaultdict(dict)
    bad = set()
    stats = {m: Counter() for m in names}
    for task, tid, text, model, score, seconds in records:
        key = digest(text)
        pair = pairs.get(key)
        if pair is None or (task, tid, text) != (pair.task, pair.task_id, pair.prompt):
            continue
        info = stats[model]
        info["rows"] += 1
        if model in cells[key]:
            info["duplicate"] += 1
            bad.add(key)
        if not valid(score, seconds):
            info["invalid"] += 1
            bad.add(key)
            continue
        cells[key][model] = Outcome(int(score), seconds)

    data = {"fit": [], "validation": []}
    for key, pair in sorted(pairs.items()):
        missing = set(names).difference(cells[key])
        for model in missing:
            stats[model]["missing_or_invalid"] += 1
        if key in bad or missing:
            continue
        req = Request(pair.prompt, family(pair.prompt))
        data[split[key]].append(Row(req, cells[key]))
    before = Counter(split.values())
    after = {part: len(rows) for part, rows in data.items()}
    return data, dict(by_model=stats, before=before, common=after,
                      excluded={s: before[s] - n for s, n in after.items()})


def transfer_audit(db, raw, names, percentile):
    """Use only prompt identities and model coverage on the GSM8K test side."""
    train, test = (str(raw / f"{s}.parquet") for s in ("train", "test"))
    other = set()
    for path in (train, test):
        other.update(digest(q) for q, in db.execute(
            "SELECT DISTINCT query FROM read_parquet(?) WHERE task_name != 'gsm8k'",
            [path]).fetchall() if q)

    coverage = {"train": defaultdict(Counter), "test": defaultdict(Counter)}
    bad = set()
    times = defaultdict(list)
    correct = Counter()
    for text, model, y, t in db.execute("""
            SELECT query, model_name, performance, response_time FROM read_parquet(?)
            WHERE task_name='gsm8k' AND metric='GSM8K'""", [train]).fetchall():
        key = digest(text)
        coverage["train"][key][model] += 1
        if not valid(y, t):
            bad.add(key)
        else:
            times[key].append(t)
            correct[key] += int(y)
    for text, model in db.execute("""
            SELECT query, model_name FROM read_parquet(?)
            WHERE task_name='gsm8k' AND metric='GSM8K'""", [test]).fetchall():
        coverage["test"][digest(text)][model] += 1

    overlap = set(coverage["train"]).intersection(coverage["test"])
    expected = Counter(names)
    retained, counts = {}, {}
    for part, inventory in coverage.items():
        keys = set(inventory)
        incomplete = {k for k, counts_by_model in inventory.items() if counts_by_model != expected}
        invalid = bad if part == "train" else set()
        retained[part] = keys - incomplete - other - overlap - invalid
        counts[part] = dict(unique=len(keys), cross_task_overlap=len(keys & other),
                            incomplete_or_duplicate=len(incomplete), retained=len(retained[part]))
    durations = [t for k in retained["train"] for t in times[k]]
    limit = quantiles(durations, n=100, method="inclusive")[percentile - 1] if len(durations) >= 2 else None
    report = dict(task="gsm8k", test_projection=["query", "model_name"], coverage=counts,
                  train_test_overlap=len(overlap), train_invalid_prompts=len(bad),
                  train_valid_cells=len(durations), train_correct=sum(correct[k] for k in retained["train"]),
                  train_deadline_percentile=percentile, proposed_deadline_s=limit,
                  ready_for_later_audit=bool(limit and retained["test"]))
    return report, {s: sorted(keys) for s, keys in retained.items()}


def audit(root, frozen, names, percentile):
    raw = root / "data/raw"
    with (root / "data/local/manifest.csv").open(encoding="utf-8") as f:
        manifest = {r["prompt_digest"]: r["split"] for r in csv.DictReader(f)}
    with duckdb.connect(config={"threads": 1, "memory_limit": "192MB"}) as db:
        pair = frozen["standard"], frozen["premium"]
        pairs, split, original = collect(db, raw, pair, frozen["split_seed"])
        if split != manifest:
            raise ValueError("Development split no longer reproduces the frozen manifest")
        rows = db.execute("""
            SELECT task_name, task_id, query, model_name, performance, response_time
            FROM read_parquet(?) WHERE metric='em_mc'""", [str(raw / "train.parquet")]).fetchall()
        data, matrix = common_rows(rows, pairs, split, names)
        transfer, reserved = transfer_audit(db, raw, names, percentile)
    report = dict(revision=frozen["revision"], original_exclusions=original["disposition"],
                  matrix=matrix, transfer=transfer)
    return data, report, reserved
