"""Small offline SVGs with aggregate data only."""

from math import sqrt
from xml.sax.saxutils import escape

INK, MUTED, TEAL, BLUE = "#162c42", "#466079", "#057667", "#3955a3"


def label(x, y, text, size=14, color=MUTED, anchor="start", bold=False):
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'font-weight="{700 if bold else 400}" text-anchor="{anchor}">{escape(str(text))}</text>')


def line(x, y, u, v, color="#dce3ec", dashed=False):
    dash = ' stroke-dasharray="5 5"' if dashed else ""
    return f'<line x1="{x}" y1="{y}" x2="{u}" y2="{v}" stroke="{color}"{dash}/>'


def save(path, title, subtitle, elements, height):
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="920" height="{height}" '
           f'viewBox="0 0 920 {height}" font-family="Segoe UI,Arial,sans-serif">',
           f'<title>{escape(title)}</title>', '<rect width="100%" height="100%" fill="#fff"/>',
           label(34, 41, title, 24, INK, bold=True), label(34, 69, subtitle, 15),
           *elements, "</svg>"]
    path.write_text("\n".join(svg) + "\n", encoding="utf-8", newline="\n")


def reliability(path, calibration, split="validation"):
    svg = []
    for i, (key, title, color) in enumerate((("standard", "Gemma 9B", BLUE),
                                             ("premium", "Llama 70B", TEAL))):
        x, y, width = 93 + 445 * i, 447, 310
        series = calibration[key]
        svg += [label(x, 110, title, 18, color, bold=True),
                label(x + width, 110, f"Brier score {series['brier']:.4f}", anchor="end")]
        for t in range(0, 101, 25):
            d = width * t / 100
            svg += [line(x + d, y, x + d, y - width), line(x, y - d, x + width, y - d),
                    label(x - 10, y - d + 5, f"{t}%", 13, anchor="end"),
                    label(x + d, y + 22, f"{t}%", 13, anchor="middle")]
        svg += [line(x, y, x + width, y - width, MUTED, True),
                label(x + width / 2, 498, "Predicted probability", anchor="middle")]
        for b in series["bins"]:
            cx, cy = x + width * b["predicted"], y - width * b["observed"]
            radius = max(3, sqrt(b["n"]) * 0.65)
            svg.append(f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="{color}" '
                       f'fill-opacity=".76" stroke="white"><title>n = {b["n"]}, '
                       f'predicted {b["predicted"]:.1%}, observed {b["observed"]:.1%}</title></circle>')
    svg.append('<g transform="translate(19 292) rotate(-90)">' +
               label(0, 0, "Observed success", anchor="middle") + '</g>')
    n = sum(b["n"] for b in calibration["standard"]["bins"])
    save(path, "How well do the worker probabilities match outcomes?",
         f"{n} {split} prompts per worker. Larger dots contain more prompts. The dashed line shows perfect calibration.",
         svg, 525)


def adaptation_chart(path, online):
    slow = online["scenarios"]["slow"]
    svg = []
    for i, (key, title, color) in enumerate((("exploring", "Fixed weights", BLUE),
                                             (online["chosen"], "Online updates", TEAL))):
        x = 35 + 187 * i
        svg += [f'<rect x="{x}" y="92" width="13" height="13" fill="{color}"/>',
                label(x + 20, 104, title, 15, INK)]
    for i, (metric, title) in enumerate((("premium_pct", "Premium share"),
                                         ("success_pct", "On-time success"))):
        base = 436
        x = 82 + 448 * i
        svg.append(label(x, 149, title, 17, INK, bold=True))
        for t in range(0, 81, 20):
            svg += [line(x, base - t * 3, x + 350, base - t * 3),
                    label(x - 8, base - t * 3 + 5, f"{t}%", 13, anchor="end")]
        for j, (phase, name) in enumerate((("before", "Before"), ("middle", "Slowdown"),
                                           ("after", "Restored"))):
            cx = x + 58 + j * 116
            svg.append(label(cx, base + 25, name, anchor="middle"))
            for dx, key, color in ((-23, "exploring", BLUE), (23, online["chosen"], TEAL)):
                value = slow[key][phase][metric]
                y = base - 3 * value
                svg += [f'<rect x="{cx + dx - 19}" y="{y}" width="38" height="{base - y}" fill="{color}"/>',
                        label(cx + dx, y - 8, f"{value:.1f}", 13, color, "middle", True)]
    save(path, "The router moved calls away from the slower worker",
         "Premium duration tripled in the middle third. Both policies explored on 5% of decisions and saw immediate feedback.",
         svg, 490)


def swap_chart(path, rows):
    blocks = [r for r in rows if r["scenario"] == "swap" and r["policy"] == "thompson"]
    svg = []
    for tick in (0, 25, 50, 75, 100):
        y = 415 - 2.5 * tick
        svg += [label(78, y + 4, f"{tick}%", anchor="end"), line(90, y, 865, y)]
    for i in range(5):
        svg.append(label(90 + 775 * i / 4, 442, f"{2500 * i:,}", anchor="middle"))
    svg += [line(477.5, 152, 477.5, 415, MUTED, True),
            label(477.5, 144, "Reliability swap", anchor="middle"),
            label(477.5, 469, "Submitted tasks", anchor="middle")]
    for i, (key, title, color) in enumerate((("share_0", "Initially strongest", BLUE),
                                            ("share_3", "Initially weakest", TEAL),
                                            ("success_pct", "On-time success", "#b44916"))):
        x = 90 + 252 * i
        svg += [label(x + 27, 109, title, 15, color, bold=True), line(x, 104, x + 20, 104, color)]
        points = []
        for j, row in enumerate(blocks):
            height = row[key] / 100 if key == "success_pct" else row[key]
            points.append(f"{90 + 775 * (j + .5) / len(blocks):.1f},{415 - 250 * height:.1f}")
        svg.append(f'<polyline points="{" ".join(points)}" fill="none" stroke="{color}" stroke-width="3"/>')
    save(path, "How quickly does Thompson sampling change workers?",
         "Synthetic control. Each point covers 250 submissions across 30 seeds. Worker shares include retries.",
         svg, 490)
