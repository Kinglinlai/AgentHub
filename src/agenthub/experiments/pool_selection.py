"""Validation-only model pool comparisons, paired by request order and budget."""

from collections import Counter, defaultdict
from dataclasses import asdict
from itertools import product
import json
from random import Random
from statistics import mean, quantiles

from ..pools import Pool
from .develop import write_json, write_table
from .pool_replay import cutoffs, order, panel
from .source import checksum


def candidates(config):
    models = config["models"]
    four = Pool.from_registry(models[:4])
    pairs = {f"pair_{i}": Pool((s,), (p,))
             for i, (s, p) in enumerate(product(four.standard, four.premium), 1)}
    if len(pairs) != 4:
        raise ValueError("Expected two models per price tier in the four-model pool")
    larger = {f"pool_{size}": Pool.from_registry(models[:size]) for size in config["pool_sizes"]}
    expensive = Pool((models[0]["id"],), tuple(m["id"] for m in models[1:]))
    # Removing the second premium worker is an exploratory ablation, excluded from selection.
    return pairs, larger, {"repriced_18": expensive,
                           "without_deepseek": Pool(four.standard, four.premium[:1])}


def summarize(rows, pool):
    counts = Counter()
    for row in rows:
        counts.update(row["calls"])
    return dict(success_pct=mean(100 * r["successes"] / r["n"] for r in rows),
                mean_credits=mean(r["credits"] for r in rows),
                mean_upgrades=mean(r["premium"] for r in rows),
                mean_unused=mean(r["unused_slots"] for r in rows),
                mean_timeouts=mean(r["timeouts"] for r in rows),
                mean_calls={m: counts[m] / len(rows) for m in pool.standard + pool.premium})


def select(pairs, larger, scores, margin):
    # Dictionary order breaks a tie in both validation score and total spend.
    pair = min(pairs, key=lambda k: (-scores[k]["success_pct"], scores[k]["mean_credits"]))
    ranked = [pair, *larger]
    best = max(ranked, key=lambda k: scores[k]["success_pct"])
    chosen = next(k for k in ranked if scores[best]["success_pct"] - scores[k]["success_pct"] <= margin)
    return pair, best, chosen


def paired(candidate, baseline):
    deltas = []
    for a, b in zip(candidate, baseline, strict=True):
        if any(a[k] != b[k] for k in ("order_seed", "n", "cap")):
            raise ValueError("Unmatched validation runs")
        deltas.append(100 * (a["successes"] - b["successes"]) / a["n"])
    return dict(mean_pp=mean(deltas), min_pp=min(deltas), max_pp=max(deltas),
                wins=sum(d > 0 for d in deltas), ties=deltas.count(0),
                losses=sum(d < 0 for d in deltas))


def substitutions(candidate, baseline, streams, cfg):
    """Hold the exact upgrade positions fixed and count wins and losses by model switch."""
    moves = defaultdict(Counter)
    for seed, indices in streams.items():
        a = candidate.trace(indices, "length", cfg, seed)
        b = baseline.trace(indices, "length", cfg, seed)
        for i, new, old in zip(indices, a, b, strict=True):
            if new.worker != old.worker:
                raise ValueError("Upgrade schedule changed in the model-switch control")
            request = candidate.examples[i].request
            after = candidate.offers[request].model(new.worker)
            before = baseline.offers[request].model(old.worker)
            group = moves[before, after]
            group["calls"] += 1
            group["gained"] += int(new.reward and not old.reward)
            group["lost"] += int(old.reward and not new.reward)
    return [dict(before=a, after=b, **counts) for (a, b), counts in sorted(moves.items())]


def bootstrap(rows, panels, pair, larger, cfg, config):
    """Paired resampled streams conditional on the selected pair and fixed scores."""
    seed = cfg["primary_order_seed"]
    original = order(len(rows), seed)
    groups = defaultdict(list)
    for i in original:
        groups[rows[i].request.family].append(i)
    positions = [groups[rows[i].request.family] for i in original]
    rng = Random(config["bootstrap_seed"])
    draws = []
    for i in range(config["bootstrap_draws"]):
        indices = [rng.choice(group) for group in positions]
        wins = {}
        for key in [pair, *larger]:
            trace = panels[key].trace(indices, "gain", cfg, seed)
            wins[key] = sum(d.reward for d in trace)
        # This additional contrast holds all upgrade positions fixed between pools.
        length = [sum(d.reward for d in panels[k].trace(indices, "length", cfg, seed))
                  for k in ("pool_4", pair)]
        draws.append(dict(draw=i, length_4=100 * (length[0] - length[1]) / len(rows),
                          **{k: 100 * (wins[k] - wins[pair]) / len(rows) for k in larger}))
    intervals = {}
    for k in [*larger, "length_4"]:
        q = quantiles([r[k] for r in draws], n=200, method="inclusive")
        intervals[k] = dict(low_pp=q[4], high_pp=q[194])
    return draws, intervals


def pair_sensitivity(output, all_models, rows, fit_scores, estimates, streams, cfg, four):
    """Post-selection challenge. Search every cross-tier pair and both upgrade rules."""
    table = []
    for cheap, premium in product(all_models.standard, all_models.premium):
        pool = Pool((cheap,), (premium,))
        p = panel(rows, pool, estimates, cutoffs(pool, fit_scores), cfg)
        for rule in ("gain", "length"):
            results = [p.run(indices, rule, cfg, seed) for seed, indices in streams.items()]
            metrics = summarize(results, pool)
            effect = paired(four[rule], results)
            table.append(dict(standard=cheap, premium=premium, policy=rule,
                              success_pct=metrics["success_pct"], credits=metrics["mean_credits"],
                              four_minus_pair_pp=effect["mean_pp"], four_wins=effect["wins"],
                              ties=effect["ties"], four_losses=effect["losses"]))
    write_table(output / "all_pairs.csv", table)
    return {rule: min((r for r in table if r["policy"] == rule),
                      key=lambda r: (-r["success_pct"], r["credits"])) for rule in ("gain", "length")}


def compare(output, local, cfg, config, rows, fit_scores, estimates, hashes):
    pairs, larger, stress = candidates(config)
    pools = pairs | larger | stress
    summary, panels, runs, ledger = {}, {}, {}, []
    seeds = range(cfg["order_seed"], cfg["order_seed"] + cfg["orders"])
    streams = {seed: order(len(rows), seed) for seed in seeds}
    for key, pool in pools.items():
        # Earlier development streams use historical fit scores. Only the
        # later deployment export below is calibrated on validation scores.
        p = panels[key] = panel(rows, pool, estimates, cutoffs(pool, fit_scores), cfg)
        summary[key] = dict(**asdict(pool), oracle_pct=100 * p.ceiling / len(rows))
        runs[key] = {}
        for rule in p.policies:
            results = [p.run(indices, rule, cfg, seed) for seed, indices in streams.items()]
            runs[key][rule] = results
            summary[key][rule] = summarize(results, pool)
            for r in results:
                ledger.append(dict(pool=key, **(r | {"calls": json.dumps(r["calls"], sort_keys=True)})))
        summary[key]["gain_vs_length"] = paired(runs[key]["gain"], runs[key]["length"])
        print(f"{key:12} {summary[key]['gain']['success_pct']:.3f}%", flush=True)

    scores = {k: v["gain"] for k, v in summary.items()}
    margin = config["simplicity_margin_pp"]
    pair, best, chosen = select(pairs, larger, scores, margin)
    for key in pools:
        summary[key]["vs_pair"] = paired(runs[key]["gain"], runs[pair]["gain"])
        summary[key]["length_vs_pair_length"] = paired(runs[key]["length"], runs[pair]["length"])
        summary[key]["vs_four"] = paired(runs[key]["gain"], runs["pool_4"]["gain"])
    moves = substitutions(panels["pool_4"], panels[pair], streams, cfg)
    write_table(output / "switches.csv", moves)
    print("Checking every cross-tier pair with both upgrade rules...", flush=True)
    sensitivity = pair_sensitivity(output, larger["pool_18"], rows, fit_scores, estimates,
                                   streams, cfg, runs["pool_4"])
    print("Resampling paired prompts...", flush=True)
    draws, intervals = bootstrap(rows, panels, pair, larger, cfg, config)
    write_table(output / "orders.csv", ledger)
    write_table(output / "bootstrap.csv", draws)
    decision = dict(selected_pair=pair, best_score_pool=best, selected_pool=chosen,
                    simplicity_margin_pp=margin, selection_split="validation",
                    pair_vs_original=paired(runs[pair]["gain"], runs["pair_1"]["gain"]))
    # The selected pair and four-model control are retained even if a different pool wins.
    exports = {key: dict(**asdict(pools[key]), **cutoffs(pools[key], estimates))
               for key in dict.fromkeys([chosen, pair, "pool_4"])}
    path = local / "selection.json"
    write_json(path, dict(**decision, registry_sha256=hashes["configs/v2/pools.toml"],
                          model_sha256=hashes["data/local/v2/numeric.json"], calibrations=exports))
    write_json(output / "summary.json", dict(
        **decision, validation=len(rows), orders=len(streams), results=summary,
        exploratory_best_pairs=sensitivity,
        bootstrap=dict(draws=len(draws), conditional_on=pair, intervals=intervals),
        deadline_s=cfg["deadline_s"], cap=ledger[0]["cap"], premium_pct=cfg["primary_percent"],
        selection_sha256=checksum(path), audit_sha256=checksum(output / "audit.json")))
    print("Selected pair:", pair, "Highest mean:", best, "Recommended pool:", chosen)
