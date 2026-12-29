"""Validate the week 4 ledger and measure dispatch separately from feature extraction."""

import csv
from dataclasses import replace
from time import perf_counter_ns

import numpy as np

from ..scorer import features
from .charts import INK, MUTED, TEAL, label, line, save
from .develop import write_json, write_table
from .pool_replay import order
from .queue_pilot import POLICIES, arrivals, cases, forecasts, pilot_seeds, prepare
from .queueing import Scheduler, simulate
from .validation import Sample, read, settings


def interval_chart(summary, path, *, final=False):
    labels = {"primary": "10 requests/s", "light": "5 requests/s", "heavy": "20 requests/s",
              "burst": "Bursts of 10", "one_slot": "1 slot per model", "four_slots": "4 slots per model",
              "slowdown": "Premium 3× slower", "no_cancel": "No cancellation",
              "instant_cancel": "Instant cancellation"}
    elements = [label(34, 111, "Condition", 14, INK, bold=True),
                label(742, 111, "Gain and 95% interval", 14, INK, bold=True)]
    def x(value):
        return round(280 + (36 if final else 53) * value, 1)
    for tick in range(0, 13 if final else 9, 2):
        elements.extend([label(x(tick), 111, f"{tick:+} pp" if tick else "0", 13, anchor="middle"),
                         line(x(tick), 124, x(tick), 467, MUTED if tick == 0 else "#dce3ec", tick == 2)])
    for i, (key, title) in enumerate(labels.items()):
        effect = summary["scenarios"][key]["paired_vs_control"]
        avg, lo, hi = (effect[k] for k in ("mean_pp", "low_pp", "high_pp"))
        y = 146 + 38 * i
        color = TEAL if lo > 0 else "#ae571a"
        elements.extend([label(34, y+5, title, 15, INK, bold=i == 0),
                         f'<path d="M{x(lo)} {y} H{x(hi)}" stroke="{color}" stroke-width="3"/>',
                         f'<circle cx="{x(avg)}" cy="{y}" r="5" fill="{color}"/>',
                         label(742, y+5, f"{avg:+.2f}  [{lo:.2f}, {hi:.2f}]", 14, INK, bold=i == 0)])
    subtitle = ("30 paired traffic runs on 2,150 previously evaluated prompts. Dashed line marks the two-point target."
                if final else "Validation only. Each row pairs 30 traffic runs on the same 523 prompts. Dashed line marks the two-point target.")
    save(path, "Queue-aware routing versus " + summary["control"].replace("_", "-") + " routing",
         subtitle, elements, 480)


def check(root):
    cfg = settings(root, "queues")
    data = Sample(root)
    report = read(data.out / "queue_pilot.json")
    method = report["router"]
    tasks, params = prepare(data, cfg, method)
    with (data.out / "semantic_orders.csv").open(encoding="utf-8") as f:
        baseline = [r for r in csv.DictReader(f) if (r["model"], r["pool"], r["rule"])
                    == (method, "pool_4", "gain")]
    if len(baseline) != data.cfg["orders"]:
        raise ValueError("Missing serial reference")
    for row in baseline:
        seed = int(row["order_seed"])
        stream = [replace(tasks[i], arrival=0, overhead=0) for i in order(len(tasks), seed)]
        result = simulate(stream, Scheduler(**params, policy="fixed", slots=len(tasks), cancel=0,
                                            seed=seed), data.cfg["primary_percent"])
        if (result["success"] != int(row["uncharged_successes"])
                or result["credits"] != int(row["credits"])):
            raise ValueError("Unlimited capacity did not recover serial replay")

    # Time the grid evaluation and scheduler including wait estimation. The base
    # scoring profile already covers uncached extraction of these input features.
    with np.load(data.local / "heads.npz") as heads:
        x = (np.asarray([features(r, True) for r in data.requests]) - heads["center"]) / heads["scale"]
    with np.load(data.local / "embeddings.npz") as cache:
        combined = np.column_stack((x, cache["values"]))
    calibration = []
    with np.load(data.local / "heads.npz") as heads:
        for name, matrix in [("numeric", x), ("semantic", combined)]:
            p = forecasts(matrix[data.nfit:], heads[name][None, :, :])[:, :, 0]
            for j, model in enumerate(data.names):
                bins = np.minimum(9, (p[:, j]*10).astype(int))
                for b in sorted(set(bins)):
                    idx = bins == b
                    calibration.append(dict(head=name, model=model, bin=int(b), n=int(idx.sum()),
                                            predicted=float(p[idx, j].mean()),
                                            observed=float(data.target[data.nfit:, j][idx].mean())))
    write_table(data.out / "semantic_calibration.csv", calibration)
    x = (combined if method == "semantic" else x)[data.nfit:]
    with np.load(data.local / "deadline_grid.npz") as saved:
        weights = saved["weights"]
    lookup = {id(item.scores): i for i, item in enumerate(tasks)}
    samples = {p: [] for p in POLICIES}

    class Timed(Scheduler):
        def choose(self, scores, *args):
            i = lookup[id(scores)]
            start = perf_counter_ns()
            values = forecasts(x[i:i+1], weights)[0]
            calculated = {m: values[j].tolist() for j, m in enumerate(data.names)}
            result = super().choose(calculated, *args)
            samples[self.policy].append((perf_counter_ns() - start) / 1e6)
            return result

    case = cases(cfg)["primary"]
    for seed in list(pilot_seeds(cfg))[:5]:
        stream = arrivals(tasks, seed, case, data.pool.premium)
        for policy in POLICIES:
            router = Timed(**params, seed=seed, policy=policy, slots=case["slots"],
                           cancel=case["cancel"]*1000)
            simulate(stream, router, data.cfg["primary_percent"])
    profile = {k: dict(calls=len(v), p95_ms=float(np.percentile(v, 95))) for k, v in samples.items()}
    write_json(data.out / "dispatch.json", dict(unlimited_matches=len(baseline), profile=profile))
    interval_chart(report, data.out / "queue_effects.svg")
    print("Serial matches:", len(baseline), "Dispatch profile:", profile)
