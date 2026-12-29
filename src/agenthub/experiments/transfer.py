"""Separate, unqueued GSM8K evaluation. No fitting, model selection or queue policy here."""

from collections import Counter, defaultdict
from random import Random
from statistics import mean, quantiles

from ..core import Budget, Request, Worker
from ..pools import Pool
from .develop import write_table
from .pool_data import Row, transfer_audit, valid
from .pool_replay import order, panel
from .prepare import digest, family
from .replay import Outcome


def eligible(records, reserved, names):
    """Exclude the whole prompt for a missing, ambiguous or unusable candidate."""
    by_key, texts = defaultdict(dict), {}
    bad = defaultdict(set)
    for text, name, y, t in records:
        key = digest(text)
        if key not in reserved or name not in names:
            continue
        if name in by_key[key] or texts.setdefault(key, text) != text:
            bad[key].add("ambiguous")
        if not valid(y, t):
            bad[key].add("invalid")
        by_key[key][name] = (y, t)
    reasons, rows = Counter(), []
    for key in sorted(reserved):
        if set(by_key[key]) != set(names):
            bad[key].add("missing")
        if bad[key]:
            reasons["+".join(sorted(bad[key]))] += 1
            continue
        text = texts[key]
        rows.append(Row(Request(text, family(text)), {
            name: Outcome(int(by_key[key][name][0]), by_key[key][name][1]) for name in names}))
    return rows, dict(reasons)


def load_transfer(db, root, cfg, registry, reserve):
    raw = root / "data/raw"
    names = [m["id"] for m in registry["models"]]
    audit, recomputed = transfer_audit(db, raw, names, registry["transfer_training_percentile"])
    if (reserve != recomputed or len(reserve["test"]) != cfg["expected"]
            or not audit["ready_for_later_audit"]
            or round(audit["proposed_deadline_s"] * 1000) != cfg["deadline_ms"]):
        raise ValueError("Transfer reservation or training deadline changed")
    # First outcome projection for the reserved prompts. The protocol must be verified first.
    records = db.execute("""
        SELECT query, model_name, performance, response_time FROM read_parquet(?)
        WHERE task_name=? AND metric=? AND model_name IN (?, ?, ?, ?)
    """, [str(raw / "test.parquet"), cfg["task"], cfg["metric"], *names[:4]]).fetchall()
    rows, excluded = eligible(records, set(reserve["test"]), names[:4])
    audit.update(usable=len(rows), excluded=excluded, outcome_rows=len(records))
    return rows, audit


def count_wins(p, indices, rule, deadline, pct, seed):
    """Same streaming policy and credit guard as Panel.trace without storing each draw."""
    rng = Random(seed + 1_000_000)
    budget = Budget.start(len(indices), pct)
    choose = p.policies[rule]
    wins = 0
    for i in indices:
        item = p.examples[i]
        tier = choose(item.request, budget, rng)
        budget = budget.issue(tier)
        observed = item.premium if tier is Worker.PREMIUM else item.standard
        wins += observed.success(deadline)
    return wins


def bootstrap(n, panels, streams, cfg, pct):
    """Each draw samples prompt groups once, then replays every paired order."""
    rng = Random(cfg["bootstrap_seed"])
    deadline = cfg["deadline_ms"] / 1000
    draws = []
    for i in range(cfg["bootstrap_draws"]):
        sample = [rng.randrange(n) for _ in range(n)]
        net = 0
        for seed, positions in streams.items():
            indices = [sample[j] for j in positions]
            a, b = [count_wins(p, indices, cfg["policy"], deadline, pct, seed) for p in panels]
            net += a - b
        draws.append(dict(draw=i, difference_pp=100 * net / (n * len(streams))))
        if (i+1) % 250 == 0:
            print("Paired transfer draws:", i+1, flush=True)
    return draws


def transfer(rows, timings, forecasts, selection, cfg, pct, output):
    n = len(rows)
    if n < cfg["minimum"]:
        return dict(eligible=False, n=n, reason="Below predeclared complete prompt count")
    charged = [Row(r.request, {m: Outcome(y.correct, float(y.seconds + us/1e6))
                               for m, y in r.outcomes.items()})
               for r, us in zip(rows, timings, strict=True)]
    settings = dict(deadline_s=cfg["deadline_ms"]/1000, primary_percent=pct)
    streams = {s: order(n, s) for s in range(cfg["order_start"], cfg["order_start"]+cfg["orders"])}
    panels, ledger, results = [], [], {}
    for key in (cfg["candidate"], cfg["baseline"]):
        ref = selection["calibrations"][key]
        pool = Pool(tuple(ref["standard"]), tuple(ref["premium"]))
        p = panel(charged, pool, forecasts, ref, settings)
        panels.append(p)
        results[key] = {}
        for rule in (cfg["policy"], cfg["secondary"]):
            runs = []
            for seed, indices in streams.items():
                r = p.run(indices, rule, settings, seed)
                if r["successes"] != count_wins(p, indices, rule, settings["deadline_s"], pct, seed):
                    raise RuntimeError("Transfer replay mismatch")
                calls = r.pop("calls")
                ledger.append(dict(pool=key, **r, **{f"calls_{m}": calls.get(m, 0)
                                                    for m in rows[0].outcomes}))
                runs.append(r)
            results[key][rule] = dict(success_pct=100 * mean(r["successes"] for r in runs) / n,
                                      mean_credits=mean(r["credits"] for r in runs),
                                      mean_premium=mean(r["premium"] for r in runs),
                                      mean_timeouts=mean(r["timeouts"] for r in runs))
    write_table(output / "transfer_runs.csv", ledger)
    by_order = {(r["pool"], r["order_seed"]): r["successes"] for r in ledger
                if r["policy"] == cfg["policy"]}
    delta = [100 * (by_order[cfg["candidate"], s] - by_order[cfg["baseline"], s]) / n for s in streams]
    draws = bootstrap(n, panels, streams, cfg, pct)
    write_table(output / "transfer_bootstrap.csv", draws)
    q = quantiles([d["difference_pp"] for d in draws], n=200, method="inclusive")
    return dict(eligible=True, n=n, cap=Budget.start(n, pct).credits,
                deadline_ms=cfg["deadline_ms"], results=results, primary=dict(
                    mean_pp=mean(delta), low_pp=q[4], high_pp=q[194], orders=len(streams),
                    wins=sum(v > 0 for v in delta), ties=delta.count(0), min_pp=min(delta),
                    max_pp=max(delta), bootstrap_draws=len(draws)))
