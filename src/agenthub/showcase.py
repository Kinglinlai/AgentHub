"""Build the standalone portfolio and SVG figures from aggregate ledgers only."""

import csv
from html import escape
import json
from pathlib import Path
from statistics import mean
from string import Template

INK, MUTED = "#102d36", "#48626b"
GREEN, RED, LINE = "#007964", "#ae4627", "#d8e1df"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def ledger(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def label(x, y, value, size=14, color=MUTED, anchor="start", weight=500):
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="{weight}" '
            f'fill="{color}" text-anchor="{anchor}">{escape(str(value))}</text>')


def line(x, y, end, bottom, color=LINE, width=1, dash=""):
    style = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{end:.1f}" y2="{bottom:.1f}" '
            f'stroke="{color}" stroke-width="{width}"{style}/>')


def dot(x, y, color, title, hollow=False):
    fill = "white" if hollow else color
    return (f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.8" fill="{fill}" stroke="{color}" '
            f'stroke-width="2"><title>{escape(title)}</title></circle>')


def figure(title, subtitle, items, height=336):
    return "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 590 {height}" width="590" '
        f'height="{height}" role="img" aria-label="{escape(title)}" font-family="Segoe UI, Arial, sans-serif">',
        "<title>"+escape(title)+"</title><desc>"+escape(subtitle)+"</desc>",
        '<rect width="100%" height="100%" fill="#fff"/>',
        label(20, 29, title, 19, INK, weight=700), label(20, 53, subtitle, 14),
        *items, "</svg>"]) + "\n"


def curves(series, ticks, labels, x, y, title, subtitle, bottom, target=None):
    out = []
    for t, text in ticks:
        out.extend([line(68, y(t), 558, y(t)), label(57, y(t)+5, text, anchor="end")])
    for t, text in labels:
        out.append(label(x(t), 292, text, anchor="middle"))
    out.append(label(310, 321, bottom, anchor="middle"))
    if target is not None:
        out.extend([line(68, y(target), 558, y(target), MUTED, 1, "3 4"),
                    label(75, y(target)-7, "500 ms target", 13, INK)])
    for i, (name, color, values) in enumerate(series):
        left = 69+i*210
        out.extend([line(left, 79, left+32, 79, color, 3, "6 4" if i else ""),
                    label(left+41, 84, name, 15, color, weight=650)])
        points = [(x(t), y(v)) for t, v, _ in values]
        for a, b in zip(points, points[1:]):
            out.append(line(*a, *b, color, 2.6, "6 4" if i else ""))
        for (u, v), (_, _, text) in zip(points, values, strict=True):
            out.append(dot(u, v, color, name+" · "+text, hollow=bool(i)))
    return figure(title, subtitle, out)


def spending(rows):
    series = []
    for key, name, color in (("frozen","Learned router",GREEN), ("length","Prompt length",RED)):
        values = [(float(r[key+"_credits"]), float(r[key+"_pct"])) for r in rows]
        series.append((name, color, [(t,c,f"{t:,.0f} credits, {c:.2f}%") for t,c in values]))
    return curves(series, [(t, f"{t}%") for t in range(45,71,5)],
                  [(t,f"{t:,}") for t in (2150, 2580, 3440, 4300, 6450)],
                  lambda t: 82+(t-2150)*.107, lambda v: 264-(v-45)*6.1,
                  "Correct within 502 ms by actual spend",
                  "2,150 held-out prompts  /  Mean across 30 recorded replay orders",
                  "Experimental credits spent per order")


def pool_size(summary):
    items = []
    x = lambda value: 151+(value-65)*31
    for tick in range(65, 78, 2):
        items += [line(x(tick), 100, x(tick), 288), label(x(tick),310,f"{tick}%",anchor="middle")]
    for j, (key, name) in enumerate([("gain","Predicted gain"),("length","Prompt length")]):
        color = [GREEN,RED][j]
        left = 150+200*j
        items += [dot(left,79,color,name,j), label(left+12,84,name,15,color,weight=650)]
    for i, (key, name) in enumerate([(summary["selected_pair"],"Qwen–Llama"),
                                    ("pool_4","4 candidates"),("pool_8","8 candidates"),
                                    ("pool_18","18 candidates")]):
        info = summary["results"][key]
        y = 120+i*49
        items.append(label(20,y+6,name,15,INK,weight=700 if i==1 else 500))
        for j, rule in enumerate(("gain","length")):
            value = info[rule]["success_pct"]
            color = [GREEN,RED][j]
            ypos = y-9+19*j
            items += [dot(x(value),ypos,color,f"{value:.2f}%",j),
                      label(x(value)+10,ypos+5,f"{value:.2f}%",14,color,weight=650)]
    return figure("Which candidate pool is worth keeping?",
                  "523 validation prompts  /  Correct within 502 ms under an 835-credit cap",items)


def throughput(rows, *, completed=False):
    rates = [5,10,20,40,80]
    series = []
    for mode, name, color in (("indexed","Indexed",GREEN),("baseline","Original",RED)):
        vals = []
        for rate in rates:
            runs = [r for r in rows if r["mode"]==mode and int(r["rate"])==rate]
            if len(runs)!=1 or runs[0]["pass_generator"]!="True":
                raise ValueError("Missing rate or invalid generator")
            latency = float(runs[0]["p95_ms"])
            useful = float(runs[0]["useful_s"])
            vals.append((useful if completed else rate, latency,
                         f"Offered {rate}/s, useful {useful:.2f}/s, p95 {latency:.1f} ms"))
        series.append((name, color, vals))
    top = max(1500, 250*(1+int(max(v for _,_,vals in series for _,v,_ in vals)/250)))
    ticks = [(t, f"{t:,}") for t in range(0,top+1,500)]
    if completed:
        return curves(series, ticks, [(t,str(t)) for t in range(0,81,10)], lambda t: 74+t*5.85,
                      lambda v: 264-v*154/top, "Useful throughput and client p95 latency",
                      "Points connected in order of offered load  /  Latency in milliseconds",
                      "Correct arithmetic results per second within 1 s", 500)
    return curves(series, ticks, [(t, str(t)) for t in rates], lambda t: 82+rates.index(t)*115,
                  lambda v: 264-v*154/top, "Offered throughput and client p95 latency",
                  "One fresh trial per point  /  10 workers  /  Latency in milliseconds",
                  "Offered arithmetic tasks per second · doubling scale", 500)


def timeline(trial):
    a,b = trial["sum_timeline"][:2]
    if a["reason"]!="ack" or a["released_ms"]!=b["issued_ms"] or a["issued_ms"]!=0:
        raise ValueError("Unexpected cancellation trace")
    deadline, free, end = a["cancelled_ms"],a["released_ms"],b["released_ms"]
    x = lambda t: 35+t*512/(max(end, free)+68)
    left, blocked, right = x(0),x(deadline),x(free)
    items = [label(35,98,"Client-visible attempt",15,INK,weight=650),
             line(left,121,blocked,121,INK,17), line(blocked,120,blocked,229,INK,1,"4 3"),
             label(blocked-7,150,f"Timeout recorded at {deadline} ms",14,INK,"end"),
             label(35,188,"Worker slot",15,INK,weight=650),
             line(left,212,blocked,212,GREEN,20), line(blocked,212,right,212,RED,20),
             line(right,212,x(end),212,INK,20), line(right,170,right,244,RED,1.6),
             label(right,162,"Ack",14,RED,"middle",700),
             label(left,246,"0 ms",14,INK),
             label(right,264,f"{free} ms  /  Slot reused",15,INK,"end",700),
             label(35,302,f"Attempt {a['attempt']} held capacity for {free-deadline} ms after timeout.",
                   15,RED,weight=650)]
    return figure("A timeout leaves the worker occupied",
                  f"Measured local recovery  /  First indexed trial  /  Time from attempt {a['attempt']} issue",
                  items)


def build(root):
    folder = root/"reports/v2"
    output = folder/"week8"
    spend = ledger(root/"reports/study/spend.csv")
    pool = read(folder/"summary.json")
    queue = read(folder/"week5/queue.json")
    supplement = read(folder/"baselines/results.json")
    decision = read(folder/"week7/decision.json")
    recovery = read(folder/"week7/recovery_indexed.json")["trials"]
    parity = read(folder/"week7/parity.json")
    sweep = ledger(output/"sweep.csv")
    fresh = read(output/"rebuild.json")
    repeat = fresh["repeated_80"]["indexed"]
    fresh40 = {r["mode"]:float(r["broker_cpu_s"]) for r in sweep if int(r["rate"])==40}
    transfer = read(folder/"week5/transfer.json")["results"]
    main = next(r for r in spend if int(r["cap_pct"])==30)
    if (main["length_credits"]!=main["frozen_credits"] or queue["budget_violations"]
            or not decision["accounting"] or any(v["mismatches"] for v in parity.values())
            or len(sweep)!=10 or not all(r["accounting"]=="True" for r in sweep)):
        raise ValueError("Unreconciled release inputs")
    names = dict(primary="10 requests/s", light="5 requests/s", heavy="20 requests/s",
                 burst="Bursts of ten", one_slot="One slot per model", four_slots="Four slots per model",
                 slowdown="3× premium slowdown", no_cancel="No cancellation", instant_cancel="Instant cancellation")
    scenarios = {}
    comparisons = []
    for key, title in names.items():
        case = queue["scenarios"][key]
        comparison = case["paired_vs_control"]
        scenarios[key] = dict(title=title, gain=comparison["mean_pp"], low=comparison["low_pp"],
                              high=comparison["high_pp"], wins=comparison["wins"],
                              values=[case["metrics"][p]["success_pct"]
                                      for p in ("aware", "least_loaded", "fixed")])
        extra = supplement["primary"] if key == "primary" else supplement["stress"][key]
        empirical = extra["empirical"]
        comparisons.append(
            f'<tr><th scope="row">{escape(title)}</th><td>{extra["aware"]["success_pct"]:.2f}%</td>'
            f'<td>{empirical["success_pct"]:.2f}%</td><td>{empirical["mean_pp"]:+.2f}</td>'
            f'<td>{empirical["low_pp"]:+.2f} to {empirical["high_pp"]:+.2f}</td></tr>')
    charts = {"spend":spending(spend), "pool":pool_size(pool), "latency":throughput(sweep),
              "useful":throughput(sweep, completed=True),
              "release":timeline(recovery[0])}
    for name, markup in charts.items():
        (output/(name+".svg")).write_text(markup,encoding="utf-8",newline="\n")
    boundaries = sorted(decision["summaries"],key=lambda r:(r["rate"],r["mode"]))
    table = []
    for row in boundaries:
        m = row["median"]
        table.append(f'<tr><th scope="row">{row["mode"].title()}</th><td>{row["rate"]}/s</td>'
                     f'<td>{m["useful_s"]:.2f}/s</td><td>{m["p95_ms"]:.0f} ms</td>'
                     f'<td>{m["broker_cpu_s"]:.1f} s</td><td>{row["passed"]}/5</td></tr>')
    premium = pool["results"]["pool_4"]
    trial = recovery[0]["sum_timeline"][0]
    focus = supplement["primary"]
    lookup = focus["empirical"]
    data = dict(**charts, scenario_json=json.dumps(scenarios,ensure_ascii=False),
                comparison_rows="".join(comparisons), fresh_router=f'{focus["aware"]["success_pct"]:.2f}',
                lookup=f'{lookup["success_pct"]:.2f}', lookup_delta=f'{lookup["mean_pp"]:+.2f}',
                extra_answers=f'{focus["aware"]["success"] - lookup["success"]:.0f}',
                baseline=decision["highest_passing"]["baseline"], indexed=decision["highest_passing"]["indexed"],
                repeat_passes=repeat["passed"], repeat_p95=f'{repeat["median_p95_ms"]:.0f}',
                fresh_missed=sum(r["precrash_timeouts"] for r in fresh["faults"]["trials"]),
                cpu_original=f'{fresh40["baseline"]:.1f}', cpu_indexed=f'{fresh40["indexed"]:.1f}',
                rows="".join(table), trained=f'{float(main["frozen_pct"]):.2f}',
                length=f'{float(main["length_pct"]):.2f}', credits=f'{float(main["length_credits"]):,.0f}',
                gain=f'{float(main["gain_pp"]):.2f}', pool_gain=f'{premium["gain"]["success_pct"]:.2f}',
                pool_length=f'{premium["length"]["success_pct"]:.2f}',
                transfer_four=f'{transfer["pool_4"]["gain"]["success_pct"]:.2f}',
                transfer_pair=f'{transfer["pair_3"]["gain"]["success_pct"]:.2f}',
                late=sum(r["precrash_timeouts"] for r in recovery),
                precrash=sum(r["precrash_tasks"] for r in recovery),
                hold=trial["released_ms"]-trial["cancelled_ms"],
                decisions=f'{sum(r["counts"]["tasks"] for r in parity.values()):,}',
                peak=f'{max(r["max_rss_mib"] for r in boundaries if r["mode"]=="indexed"):.1f}',
                semantic_loss=f'{-read(folder/"semantics.json")["gain_pp"]:.2f}')
    doc = Template(Path(__file__).with_name("showcase.html").read_text(encoding="utf-8")).substitute(data)
    (folder/"AgentHub.html").write_text(doc, encoding="utf-8",newline="\n")
    print("Built reports/v2/AgentHub.html and five SVG figures.")
