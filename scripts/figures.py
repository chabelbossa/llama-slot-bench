"""Offline vector plots drawn from the measured reductions. Standard library only."""

from __future__ import annotations
from html import escape
from pathlib import Path
from math import ceil
import csv
import sys
from infer.evidence import read

NAVY = "#102d40"
INK = "#173347"
MUTED = "#496170"
BLUE = "#21599d"
TEAL = "#007660"
RED = "#b63f25"
LINE = "#d9e2e5"
SAND = "#f2f6f5"
NAMES = {
    "full": "Full history",
    "recent": "Recent turns",
    "ledger": "Versioned ledger",
    "flat": "Flat record",
    "summary": "Running summary",
    "native": "Native",
    "protect": "Penalty",
    "joint": "Joint",
    "short": "Shortest",
    "fair": "Reuse + age",
    "affinity": "Affinity",
    "zero": "Zero weight",
    "zero_tuned": "Tuned zero",
    "off": "Cache off",
}
COLORS = {
    "full": NAVY,
    "summary": BLUE,
    "recent": "#71458d",
    "ledger": TEAL,
    "flat": "#a75a15",
}
SHAPES = {
    "light": "Light",
    "cold": "Cold-heavy",
    "burst": "Burst",
    "disjoint": "Disjoint",
    "sustained": "Sustained",
}


class Plot:
    def __init__(self, title, description, h=680):
        self.h = h
        self.x = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="1140" height="{h}" viewBox="0 0 1140 {h}" role="img" aria-labelledby="title desc">',
            f'<title id="title">{escape(title)}</title><desc id="desc">{escape(description)}</desc>',
            "<style>text{font-family:Arial,Helvetica,sans-serif;font-variant-numeric:tabular-nums}</style>",
            '<rect width="100%" height="100%" fill="white"/>',
        ]
        self.text(
            46, 44, "LOCAL INFERENCE     /     MEASURED ON ONE CPU", 15, TEAL, 700
        )
        self.text(46, 93, title, 31, NAVY, 700)
        self.text(46, 128, description, 18, MUTED)

    def text(self, x, y, value, size=16, color=INK, bold=400, anchor="start"):
        self.x.append(
            f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" font-weight="{bold}" text-anchor="{anchor}" fill="{color}">{escape(str(value))}</text>'
        )

    def line(self, x, y, a, b, color=LINE, width=1, dash=False):
        dd = ' stroke-dasharray="6 5"' if dash else ""
        self.x.append(
            f'<line x1="{x}" y1="{y}" x2="{a}" y2="{b}" stroke="{color}" stroke-width="{width}"{dd}/>'
        )

    def rect(self, x, y, w, h, fill):
        self.x.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" rx="2"/>'
        )

    def dot(self, x, y, color, size=6):
        self.x.append(
            f'<circle cx="{x}" cy="{y}" r="{size}" fill="{color}" stroke="white" stroke-width="2"/>'
        )

    def save(self, path, footer):
        self.line(46, self.h - 57, 1094, self.h - 57)
        self.text(46, self.h - 25, footer, 15, MUTED)
        Path(path).write_text("\n".join([*self.x, "</svg>"]) + "\n")


def cost_plot(out):
    d = read(out / "contexts.json")["methods"]
    order = ("full", "summary", "recent", "flat", "ledger")
    p = Plot(
        "Correct actions and end-to-end work",
        "One point per context method. Each case includes its prior turn, the correction and both model calls.",
    )
    maximum = max(
        0.1,
        ceil(max(d[k]["service_seconds"] / d[k]["n"] for k in order) * 10) / 10 + 0.05,
    )
    low = max(0, min(d[k]["service_seconds"] / d[k]["n"] for k in order) - 0.03)
    low = int(low * 20) / 20
    sx = lambda x: 95 + (x - low) / (maximum - low) * 531
    sy = lambda y: 528 - 302 * y
    p.text(95, 196, "Correct final actions (%)", 17, NAVY, 700)
    for pct in (0, 25, 50, 75, 100):
        y = sy(pct / 100)
        p.line(95, y, 626, y, LINE if pct else MUTED)
        p.text(81, y + 5, pct, 15, MUTED, 400, "end")
    for i in range(6):
        v = low + i * (maximum - low) / 5
        p.text(sx(v), 553, f"{v:.2f}", 15, MUTED, 400, "middle")
    p.text(353, 590, "Service seconds per attempted case", 17, NAVY, 700, "middle")
    p.rect(670, 172, 427, 399, SAND)
    p.text(694, 208, "Context", 16, MUTED, 700)
    p.text(944, 208, "Correct", 16, MUTED, 700, "end")
    p.text(1075, 208, "s / case", 16, MUTED, 700, "end")
    for i, k in enumerate(order):
        x = d[k]
        seconds = x["service_seconds"] / x["n"]
        p.dot(sx(seconds), sy(x["accuracy"]), COLORS[k], 9)
        y = 248 + i * 53
        p.dot(700, y - 6, COLORS[k], 8)
        p.text(719, y, NAMES[k], 16, INK, 700 if k == "ledger" else 400)
        p.text(944, y, f"{x['correct']}/{x['n']}", 17, INK, 700, "end")
        p.text(1075, y, f"{seconds:.3f}", 17, INK, 400, "end")
    p.line(692, 486, 1076, 486)
    p.text(693, 520, "Each short method has the same 32-token", 16, MUTED)
    p.text(693, 545, "allowance above template and question.", 16, MUTED)
    p.save(
        out / "correctness-vs-cost.svg",
        "No model training. The separate single-call cold controls are excluded here. Read the timing differences descriptively.",
    )


def load_plot(out):
    s = read(out / "summary.json")
    base = s["baseline"]
    with (out / "per-run.csv").open() as f:
        runs = list(csv.DictReader(f))
    data = {(r["shape"], r["arm"]): r for r in s["matched"]}
    shapes = sorted(SHAPES, key=lambda k: data[k, base]["offered"])
    p = Plot(
        "First-token latency by offered load",
        "Matched controls only. Bars show the mean of two run p95s. Vertical marks span the two observations.",
        720,
    )
    p.text(95, 184, "Arrival to first visible model token (ms)", 17, INK, 700)
    for j, name in enumerate((base, "protect")):
        p.rect(777 + 153 * j, 168, 19, 19, (BLUE, TEAL)[j])
        p.text(805 + 153 * j, 183, NAMES[name], 17, INK, 700)
    ymax = 0
    points = {}
    for shape in shapes:
        for arm in (base, "protect"):
            rr = [
                float(r["scheduled_p95"])
                for r in runs
                if r["shape"] == shape and r["arm"] == arm
            ][:2]
            points[shape, arm] = rr
            ymax = max([ymax, *rr])
    top = ceil(ymax * 1.16 / 250) * 250
    sy = lambda v: 517 - v * 299 / top
    for i in range(6):
        y = sy(top * i / 5)
        p.line(94, y, 1090, y, MUTED if i == 0 else LINE)
        p.text(82, y + 5, round(top * i / 5), 15, MUTED, 400, "end")
    for i, shape in enumerate(shapes):
        x = 195 + 198 * i
        for j, arm in enumerate((base, "protect")):
            v = data[shape, arm]["scheduled_p95"]
            vals = points[shape, arm]
            cx = x - 32 + 64 * j
            color = (BLUE, TEAL)[j]
            p.rect(cx - 24, sy(v), 48, 517 - sy(v), color)
            p.line(cx, sy(min(vals)), cx, sy(max(vals)), NAVY, 2)
            for vv in vals:
                p.line(cx - 7, sy(vv), cx + 7, sy(vv), NAVY, 2)
            p.text(cx, sy(max(vals)) - 10, round(v), 16, color, 700, "middle")
        p.text(x, 550, SHAPES[shape], 18, NAVY, 700, "middle")
        p.text(
            x,
            578,
            f"{data[shape, base]['offered']:.2f} req/s",
            17,
            MUTED,
            400,
            "middle",
        )
        p.text(
            x, 604, f"{data[shape, base]['n'] // 2} per run", 15, MUTED, 400, "middle"
        )
    p.text(
        94,
        641,
        "Each group has its own arrival pattern. Equal offered rates can correspond to different reuse opportunities.",
        16,
        MUTED,
    )
    p.save(
        out / "latency-vs-load.svg",
        "Exploratory blocks only. The primary estimate uses all paired burst seeds. For 12 arrivals the empirical p95 equals the maximum.",
    )


def effect_plot(out):
    d = read(out / "primary-pairs.json")
    s = read(out / "summary.json")
    ci = s["ci"]["reduction"]
    h = 337 + len(d) * 30
    p = Plot(
        "Paired p95 reduction against " + NAMES[s["baseline"]].lower(),
        "Each row is one independent trace. Positive values mean faster first-token delivery with the penalty.",
        h,
    )
    span = max(20, ceil(max(abs(x["reduction"] * 100) for x in d) / 5) * 5)
    sx = lambda v: 588 + v * 350 / span
    bottom = 198 + len(d) * 30
    for k in (-span, -span / 2, 0, span / 2, span):
        x = sx(k)
        p.line(x, 187, x, bottom, INK if not k else LINE, 1.2)
        p.text(x, 174, f"{k:g}%", 15, MUTED, 400, "middle")
    p.text(48, 173, "SEED / ORDER", 14, MUTED, 700)
    p.line(sx(10), 187, sx(10), bottom, TEAL, 1.5, True)
    for i, row in enumerate(d):
        y = 205 + 30 * i
        v = row["reduction"] * 100
        color = TEAL if v >= 0 else RED
        p.text(48, y + 6, f"{row['seed']}   {row['order']}", 16, INK)
        p.line(sx(0), y, sx(v), y, color, 4)
        p.dot(sx(v), y, color, 6)
        p.text(1090, y + 5, f"{v:+.1f}%", 16, color, 700, "end")
    y = bottom + 29
    p.text(48, y + 5, "Mean / 95% CI", 16, NAVY, 700)
    p.line(sx(ci["lo"] * 100), y, sx(ci["hi"] * 100), y, NAVY, 4)
    p.dot(sx(ci["mean"] * 100), y, NAVY, 8)
    p.text(1090, y + 5, f"{ci['mean']:+.2%}", 16, NAVY, 700, "end")
    p.save(
        out / "paired-effects.svg",
        f"A = {NAMES[s['baseline']]}. B = penalty. Dashed rule = +10% target. 95% paired bootstrap interval [{ci['lo']:+.2%}, {ci['hi']:+.2%}].",
    )


def draw(out):
    cost_plot(out)
    load_plot(out)
    effect_plot(out)


if __name__ == "__main__":
    draw(Path(sys.argv[1]))
