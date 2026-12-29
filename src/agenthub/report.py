"""Build a standalone portfolio report from the saved, aggregate study results."""

import csv
import json
from collections import Counter, defaultdict
from html import escape
from pathlib import Path
from statistics import mean
from string import Template

from .experiments.charts import (BLUE, INK, MUTED, TEAL, adaptation_chart, label,
                                 line, reliability, save, swap_chart)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def ledger(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def sweep(rows):
    """Pair policies by order before calculating mean gains at each cap."""
    grouped = defaultdict(dict)
    for row in rows:
        if row["scenario"] != "original":
            continue
        cap, n = int(row["quota_pct"]), int(row["n"])
        pair = grouped[cap].setdefault(int(row["order_seed"]), {})
        if row["policy"] in pair or int(row["credits"]) > int(row["cap"]):
            raise ValueError("Unexpected duplicate policy or overspend")
        pair[row["policy"]] = (100 * int(row["successes"]) / n, int(row["credits"]))
    result = []
    for cap, orders in sorted(grouped.items()):
        if any(set(pair) != {"length", "frozen"} for pair in orders.values()):
            raise ValueError("Every order must pair length and frozen")
        entry = {"cap_pct": cap, "orders": len(orders)}
        for policy in ("length", "frozen"):
            success, cost = zip(*(pair[policy] for pair in orders.values()))
            entry[policy + "_pct"] = mean(success)
            entry[policy + "_credits"] = mean(cost)
        diff = [p["frozen"][0] - p["length"][0] for p in orders.values()]
        entry.update(gain_pp=mean(diff), wins=sum(d > 0 for d in diff),
                     two_point_wins=sum(d >= 2 for d in diff))
        result.append(entry)
    return result


def spend_chart(path, series):
    """Use actual credit spend as the horizontal axis, including unused slots."""
    svg = [label(69, 113, "Correct by 502 ms", 16, INK, bold=True),
           label(632, 113, "Gain at each premium cap", 16, INK, bold=True)]
    left, bottom, width = 70, 362, 485
    x = lambda cost: left + (cost - 2000) * width / 4600
    y = lambda pct: bottom - (pct - 45) * 8
    for pct in range(45, 71, 5):
        svg += [line(left, y(pct), left + width, y(pct)),
                label(left - 9, y(pct) + 4, f"{pct}%", 12, anchor="end")]
    for cost in (2150, 3440, 4300, 5500, 6450):
        svg.append(label(x(cost), bottom + 23, f"{cost:,}", 13, anchor="middle"))
    svg += [label(310, 414, "Mean credits spent per stream", anchor="middle"),
            line(591, 99, 591, 414), line(x(3440), 148, x(3440), bottom, MUTED, True)]
    for policy, color, name, pos in (("length", BLUE, "Length", 287),
                                     ("frozen", TEAL, "Trained", 416)):
        points = [(x(row[policy + "_credits"]), y(row[policy + "_pct"])) for row in series]
        xy = " ".join(f"{u:.2f},{v:.2f}" for u, v in points)
        dash = ' stroke-dasharray="6 4"' if policy == "length" else ""
        svg += [f'<polyline points="{xy}" fill="none" stroke="{color}" stroke-width="3"{dash}/>',
                f'<path d="M{pos} 108h29" stroke="{color}" stroke-width="3"{dash}/>',
                label(pos + 38, 113, name, 14, color, bold=True)]
        for (cx, cy), row in zip(points, series):
            svg.append(f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="4" fill="{color}">'
                       f'<title>{name} at {row["cap_pct"]}% cap, {row[policy + "_pct"]:.2f}%</title></circle>')
    svg.append(line(715, 140, 715, 364, MUTED))
    for j, row in enumerate(series):
        mid = 163 + 46 * j
        diff = row["gain_pp"]
        color = TEAL if diff >= 0 else "#a24424"
        if row["cap_pct"] == 30:
            svg.append(f'<rect x="619" y="{mid-20}" width="276" height="40" rx="4" fill="#e3f3ee"/>')
        svg += [label(672, mid + 5, f"{row['cap_pct']}%", 14, INK, "end"),
                f'<rect x="{715 + min(0, diff * 76):.2f}" y="{mid-6}" '
                f'width="{abs(diff * 76):.2f}" height="12" fill="{color}"/>',
                label(876, mid + 5, f"{diff:+.2f}" if diff else "0.00", 15, color, "end", True)]
    svg.append(label(753, 414, "Trained minus length, in points", anchor="middle"))
    save(path, "How much does routing help at the same budget?",
         "Each point averages 30 orders of 2,150 held-out prompts. The primary cap allowed 645 premium calls.",
         svg, 442)


def examples(root):
    """Extract two anonymized decisions. No text, answers or prompt IDs leave the cache."""
    from .service.benchmark import Benchmark
    from .scorer import Scorer
    from .experiments.replay import replay

    model = Benchmark(root)
    scorer = Scorer.load(root / "data/local/router.json")
    decisions = replay(model.examples, model.policy, model.deadline, model.pct, model.seed)
    result = []
    for i in (0, 12):
        item = model.examples[i]
        ps, pp = scorer.predict(item.request)
        result.append(dict(position=i, selected=decisions[i].worker.name.lower(),
                           standard_p=ps, premium_p=pp,
                           standard_ms=round(1000 * item.standard.seconds),
                           premium_ms=round(1000 * item.premium.seconds),
                           both_correct=bool(item.standard.correct and item.premium.correct)))
    return result


def check_trace(rows, data):
    """Count recoveries from completed attempts, independently of injected faults."""
    by_task = defaultdict(list)
    for row in rows:
        by_task[row["task"]].append(row)
    outcomes = Counter()
    retries = 0
    for attempts in by_task.values():
        statuses = [r["status"] for r in sorted(attempts, key=lambda r: int(r["attempt"]))]
        if (statuses not in (["success"], ["incorrect"], ["timeout", "success"])
                or any(r["state"] != statuses[-1] for r in attempts)):
            raise ValueError("Unreconciled attempt sequence")
        retries += len(statuses) - 1
        outcomes[statuses[-1]] += 1
    if (data["integrity"] != "ok" or data["unresolved"] or data["spent"] > data["cap"]
            or len(rows) != len({r["attempt"] for r in rows})
            or any(data[k] != len(rows) for k in ("attempts", "feedback", "debits"))
            or sum(int(r["credits"]) for r in rows) != data["spent"]
            or outcomes != data["outcomes"] or len(by_task) != data["tasks"]
            or retries != data["forced_retries"] or outcomes["incorrect"] != data["injected_wrong"]):
        raise ValueError("Broker reconciliation failed")
    return Counter(tasks=len(by_task), correct=outcomes["success"],
                   wrong=outcomes["incorrect"], recovered=retries)


def broker_summary(folder):
    counts = Counter()
    for mode, filename in (("control", "clean.csv"), ("demo", "fault.csv")):
        runs = read(folder / mode / "resources.json")["runs"]
        if len(runs) != 3:
            raise ValueError("The case study requires three reference runs per condition")
        for i in range(1, 4):
            trial = folder / mode / f"run{i}"
            counts.update(check_trace(ledger(trial / filename), read(trial / "metrics.json")["live"]))
    attempts = [r for r in ledger(folder / "demo/run1/fault.csv") if r["task"] == "job020"]
    if [r["status"] for r in attempts] != ["timeout", "success"]:
        raise ValueError("Missing interrupted task trace")
    return dict(**counts, seconds=max(r["seconds"] for r in runs),
                memory=max(r["peak_mib"] for r in runs), latency=attempts[-1]["latency_ms"],
                recovered_at=int(attempts[-1]["issue_ms"]) - int(attempts[0]["submit_ms"]),
                first=attempts[0]["attempt"], second=attempts[1]["attempt"])


def build(root, refresh_examples=False):
    folder = root / "reports"
    study = folder / "study"
    data = read(study / "summary.json")
    series = sweep(ledger(study / "static.csv"))
    primary = next(r for r in series if r["cap_pct"] == 30)
    static = data["static"]
    if (abs(primary["gain_pp"] - static["sensitivity"]["original_30"]["mean_pp"]) > 1e-9
            or primary["wins"] != primary["orders"] or primary["two_point_wins"] != 1
            or primary["length_credits"] != primary["frozen_credits"]
            or sum(static["cells"].values()) != data["n"]):
        raise ValueError("Ledger disagrees with study summary")
    with (study / "spend.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=series[0])
        writer.writeheader()
        writer.writerows(series)
    chart = study / "spend.svg"
    spend_chart(chart, series)
    for directory, split in ((study, "test"), (folder / "development", "validation")):
        results = read(directory / "summary.json")
        reliability(directory / "calibration.svg", results["calibration"], split)
        adaptation_chart(directory / "slowdown.svg", results["online"])
    blocks = ledger(study / "blocks.csv")
    for row in blocks:
        for key in ("success_pct", "share_0", "share_3"):
            row[key] = float(row[key]) if row[key] else None
    swap_chart(study / "swap.svg", blocks)
    source = folder / "broker/examples.json"
    if refresh_examples:
        source.write_text(json.dumps(examples(root), indent=2) + "\n", encoding="utf-8", newline="\n")
    cases = read(source)
    if ([c["selected"] for c in cases] != ["premium", "standard"]
            or not all(c["both_correct"] and c["premium_ms"] <= 502 < c["standard_ms"]
                       for c in cases)):
        raise ValueError("Recheck the walkthrough examples against the selected router")
    fields = {}
    for case in cases:
        name = f"q{case['position']}"
        fields.update({f"{name}_{k}": f"{v:.1%}" if k.endswith("_p") else escape(str(v))
                       for k, v in case.items()})
    interval = data["intervals"]["clean"]
    fields.update(broker_summary(folder / "broker"))
    fields.update(n=f"{data['n']:,}", trained=f"{primary['frozen_pct']:.2f}",
                  length=f"{primary['length_pct']:.2f}", gain=f"{primary['gain_pp']:+.2f}",
                  orders=primary["orders"], credits=f"{primary['frozen_credits']:,}",
                  trained_count=f"{static['primary']['frozen']['successes']:,}",
                  length_count=f"{static['primary']['length']['successes']:,}",
                  primary_gain=f"{static['effect_pp']:.2f}",
                  accuracy_gain=f"{static['sensitivity']['accuracy_only_30']['mean_pp']:.2f}",
                  late=cases[1]["standard_ms"] - 502,
                  low=f"{interval['low_pp']:+.2f}", high=f"{interval['high_pp']:+.2f}",
                  spend=chart.read_text(encoding="utf-8"),
                  slowdown=(study / "slowdown.svg").read_text(encoding="utf-8"))
    for scenario, v in data["online"]["paired_vs_exploring"].items():
        fields[scenario] = f"{v['mean_pp']:+.2f}"
    fields.update(data["static"]["cells"])
    template = Template(Path(__file__).with_name("portfolio.html").read_text(encoding="utf-8"))
    output = folder / "AgentHub.html"
    output.write_text(template.substitute(fields), encoding="utf-8", newline="\n")
    print(f"Wrote {output} and {chart}")
