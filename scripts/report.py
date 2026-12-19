"""Three-page measured engineering note, vector text and plots, using ReportLab."""

from __future__ import annotations
from pathlib import Path
import sys
import csv

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from infer.evidence import read, rows
from scripts.figures import NAMES, SHAPES, INK, NAVY, MUTED, LINE, RED, TEAL, SAND

W, H = A4
L, R = 43, W - 43
WIDTH = R - L


class Note:
    def __init__(self, path):
        self.c = Canvas(str(path), pagesize=A4, invariant=True)
        self.c.setTitle("Two slots and a correction | Local inference study")
        self.c.setAuthor("llama-slot-bench")

    def text(self, x, y, s, size=10, color=INK, bold=False, align="left", font=None):
        c = self.c
        font = font or ("Helvetica-Bold" if bold else "Helvetica")
        s = str(s)
        c.setFont(font, size)
        c.setFillColor(HexColor(color))
        width = stringWidth(s, font, size)
        if align == "right":
            x -= width
        if align == "center":
            x -= width / 2
        if x < L - 3 or x + width > R + 3 or y > H - 20:
            raise ValueError(f"page boundary {x} {y} {s}")
        c.drawString(x, H - y, s)

    def para(self, y, s, x=L, w=WIDTH, size=10.5, leading=14.5, color=INK, limit=None):
        lines = simpleSplit(s, "Helvetica", size, w)
        for i, line in enumerate(lines):
            self.text(x, y + i * leading, line, size, color)
        bottom = y + (len(lines) - 1) * leading
        if limit and bottom > limit:
            raise ValueError(f"paragraph overrun at {bottom} > {limit}: {s[:38]}")
        return bottom

    def line(self, x, y, u, v, color=LINE, width=0.7):
        self.c.setStrokeColor(HexColor(color))
        self.c.setLineWidth(width)
        self.c.line(x, H - y, u, H - v)

    def box(self, x, y, w, h, color=SAND):
        self.c.setFillColor(HexColor(color))
        self.c.rect(x, H - y - h, w, h, fill=1, stroke=0)

    def head(self, page, section, title):
        self.text(L, 40, "SYSTEMS LAB    /    LOCAL INFERENCE", 9, TEAL, True)
        self.text(R, 40, section.upper(), 9, MUTED, True, "right")
        self.line(L, 52, R, 52)
        self.text(L, 90, title, 23, NAVY, True)
        self.line(L, 790, R, 790)
        self.text(
            L,
            807,
            "ENGINEERING NOTE      •      ONE HOST      •      SYNTHETIC TASKS",
            8,
            MUTED,
            True,
        )
        self.text(R, 807, f"{page}   /   3", 9, TEAL, True, "right")

    def sub(self, y, s):
        self.text(L, y, s, 13, NAVY, True)

    def table(self, y, headers, records, xs, dy=24):
        self.box(L, y - 15, WIDTH, 22, NAVY)
        for j, (x, h) in enumerate(zip(xs, headers)):
            self.text(x, y, h, 8.7, "#ffffff", True, "left" if j == 0 else "right")
        for i, row in enumerate(records, 1):
            yy = y + i * dy
            if i % 2 == 0:
                self.box(L, yy - dy + 7, WIDTH, dy, SAND)
            for j, (x, value) in enumerate(zip(xs, row)):
                self.text(x, yy, value, 9.5, INK, j == 0, "left" if j == 0 else "right")
        self.line(L, yy + 7, R, yy + 7)
        return yy + 7

    def finish(self):
        self.c.showPage()


def pct(v):
    return f"{v:+.2%}" if v is not None else "n/a"


def number(v, d=1):
    return f"{v:,.{d}f}" if v is not None else "n/a"


def make(out, held, probe):
    s = read(out / "summary.json")
    assert read(held / "manifest.json")["note"]["baseline"] == s["baseline"]
    pairs = read(out / "primary-pairs.json")
    m = read(out / "mechanism.json")
    c = read(out / "contexts.json")
    with (out / "long-inputs.csv").open() as stream:
        long_inputs = list(csv.DictReader(stream))
    overlap = sum(len(set(q["new_errors"]) & set(q["new_stale"])) for q in pairs)
    long_summary = (
        f"Of {len(long_inputs)} trials on {len({v['rid'] for v in long_inputs})} distinct long inputs, "
        f"{sum(r['ok'] == 'True' for r in long_inputs)} returned the required action."
    )
    if long_inputs and all(
        r["ok"] == "False"
        and r["answer"].split()[:-1] == r["expected"].split()[:-1]
        and r["answer"].split()[-1].startswith("R")
        and r["ttft"]
        and float(r["ttft"]) <= 1500
        for r in long_inputs
    ):
        long_summary = f"All {len(long_inputs)} calls on the {len({v['rid'] for v in long_inputs})} long inputs met 1.5 s but gave the wrong room."
    with (out / "context-actions.csv").open() as stream:
        ledger_example = next(
            (
                r
                for r in csv.DictReader(stream)
                if r["method"] == "ledger"
                and r["key"] in c["methods"]["ledger"]["lost"]
            ),
            None,
        )
    example = (
        f"One lost case needed {ledger_example['expected']}. It returned {ledger_example['text']}."
        if ledger_example
        else "Inspect the final edits independently."
    )
    base = s["baseline"]
    a, b = s["primary"][base], s["primary"]["protect"]
    A = NAMES[base]
    ci = s["ci"]
    gain = ci["reduction"]
    aa = m["arms"][base]
    bb = m["arms"]["protect"]
    difference = bb["prompt_n"] / aa["prompt_n"] - 1
    note = Note(out / "engineering-note.pdf")
    n = note
    n.head(1, "01   /   Deployment decision", "Does protecting a prefix help the tail?")
    n.para(
        116,
        f"Under a 1,024 MiB budget, a dispatcher penalized destroying the only useful prefix of a waiting request. We measured time to first token (TTFT) against {A.lower()}, selected on development data.",
        limit=153,
    )
    n.box(L, 162, WIDTH, 86)
    n.box(L, 162, 4, 86, TEAL if s["result"] == "PASS" else RED)
    n.text(57, 185, "PAIRED p95 REDUCTION", 8.7, MUTED, True)
    n.text(57, 220, pct(gain["mean"]), 26, NAVY, True)
    n.text(218, 185, "95% INTERVAL", 8.7, MUTED, True)
    n.text(218, 217, f"{pct(gain['lo'])} to {pct(gain['hi'])}", 14, NAVY, True)
    n.text(428, 185, "ENGINEERING GATE", 8.7, MUTED, True)
    n.text(
        428,
        217,
        s["result"],
        10 if len(s["result"]) > 5 else 17,
        TEAL if s["result"] == "PASS" else RED,
        True,
    )
    n.sub(278, "What changed for a caller")
    n.table(
        304,
        ["Primary burst load", A, "Penalty"],
        [
            (
                "Correct final actions",
                f"{a['correct']} / {a['n']}",
                f"{b['correct']} / {b['n']}",
            ),
            (
                "TTFT, mean of run p50 / p95 (ms)",
                *(
                    f"{v['scheduled_p50']:.1f} / {v['scheduled_p95']:.1f}"
                    for v in (a, b)
                ),
            ),
            (
                "Cold p95 (ms) and cold completions",
                *(f"{v['cold_p95']:.1f}  ({v['cold_completions']})" for v in (a, b)),
            ),
            ("Correct tasks/s", *(number(v["goodput"], 3) for v in (a, b))),
            (
                "Service seconds / correct task",
                *(number(v["seconds_per_correct"], 3) for v in (a, b)),
            ),
            (
                "Processed tokens / correct task",
                *(number(v.get("tokens_per_correct")) for v in (a, b)),
            ),
            (
                "Missing TTFT / deadline misses",
                *(f"{v['scheduled_missing']} / {v['misses']}" for v in (a, b)),
            ),
        ],
        [51, 425, 542],
        dy=21,
    )
    n.para(
        483,
        f"The penalty changed {b['changed']} greedy placements. The engine evaluated {bb['prompt_n']:,} prompt tokens versus {aa['prompt_n']:,} ({difference:+.1%}). Preclassified cold requests set p95 in {m['cold_rank']} of {m['ranks']} runs. The role-means table separates branch, sibling and cold requests.",
        limit=525,
    )
    n.sub(552, "What the decision rule protects")
    stop_note = " A guard interrupted a primary comparison." if s.get("primary_guard_stops") else ""
    n.para(
        573,
        f"The target was at least 10% reduction with a positive lower bound. Mean goodput loss was {pct(ci['goodput_loss']['mean'])} (upper limit {pct(ci['goodput_loss']['hi'])}, tolerance 2%). Cold p95 regression was {pct(ci['cold_regression']['mean'])} (upper limit {pct(ci['cold_regression']['hi'])}, tolerance 5%). The paired results contain {s['new_errors']} new wrong answers and {s['new_stale']} newly stale answers. {overlap} appear in both counts.{stop_note}",
        limit=632,
    )
    worst = min(pairs, key=lambda r: r["reduction"])
    best = max(pairs, key=lambda r: r["reduction"])
    n.para(
        656,
        f"The strongest trace for the penalty was {best['seed']} ({pct(best['reduction'])}). On {worst['seed']}, p95 went from {worst['A']:.1f} to {worst['B']:.1f} ms ({pct(worst['reduction'])}). The decision uses all primary pairs.",
        limit=698,
    )
    n.box(L, 716, WIDTH, 58, SAND)
    action = (
        "Keep this service in supervised local use only. Require a person to check every proposed action. No booking changes are authorized."
        if s["result"] != "PASS"
        else "Recheck every required action before deployment. Passing a timing gate alone cannot authorize automatic booking changes."
    )
    n.para(737, action, L + 12, WIDTH - 24, 10.5, 14, TEAL, limit=764)
    n.finish()

    n.head(2, "02   /   Context and correctness", "Which turns can safely disappear?")
    n.para(
        116,
        "A fictional workshop moves from Tuesday in R2 to Thursday. A later request changes only the room to R5. The correct action preserves Thursday, the event duration and an unrelated appointment. A cancelled event must stay cancelled. An unresolved choice requires ASK.",
        limit=159,
    )
    n.sub(184, "Visible text in, independent board state out")
    n.para(
        205,
        "Twelve correction families use separate development and holdout wording. Hidden labels never reach the model or dispatcher. A grammar limits output syntax. The evaluator applies the command to a copied board and checks the full resulting state. The four short methods get 32 tokens above the rendered question and framing.",
        limit=251,
    )
    methods = c["methods"]
    table = []
    for k in ("full", "summary", "recent", "flat", "ledger"):
        v = methods[k]
        table.append(
            (
                NAMES[k],
                f"{v['correct']}/{v['n']}",
                str(v["flags"].get("stale", 0)),
                f"{v['prefill']:,}",
                number(v["build_seconds"], 2),
                number(v["service_seconds"] / v["n"], 3),
                number(v["model_tokens_per_correct"], 0),
            )
        )
    n.table(
        288,
        ["Context", "Right", "Stale", "Prefill", "Build s", "s / case", "Tok / right"],
        table,
        [51, 215, 262, 327, 383, 453, 543],
        dy=23,
    )
    n.para(
        430,
        "Each method shown uses two live calls, extraction, rendering and tokenization. Prefill is the total number of prompt tokens actually evaluated. Tokens per correct case include decode and incorrect work. Build seconds sum across cases. Only complete matched blocks enter this table.",
        size=9.5,
        leading=13,
        color=MUTED,
        limit=470,
    )
    e = methods["ledger"]
    n.sub(499, "How the last edit can disappear")
    lost = len(e["lost"])
    noun = "case" if lost == 1 else "cases"
    n.para(
        520,
        f"The versioned ledger remembers up to three visible revisions per field. The flat ablation keeps one and removes version marks. The ledger readback matched {e['readback'].get('correct', 0)} prior fields. Relative to full history it lost {lost} correct {noun}, recovered {len(e['recovered'])} errors and missed {e['flags'].get('missed_clarification', 0)} clarifications. {example}",
        limit=574,
    )
    n.para(
        599,
        f"Cold full-history generation was repeated three times per case. There were {len(c['cold_disagreements'])} cases with different cold strings and {len(c['warm_cold_differences'])} with a warm versus cold difference. Greedy decoding does not imply exact batch invariance. Every method must retain all required actions to qualify.",
        limit=644,
    )
    n.sub(672, "Why the scheduling experiment stays separate")
    n.para(
        694,
        "A summary rewrite changes the prefix seen by the cache. To isolate scheduling, precompile a separate set of complete histories and give every arm the exact same token IDs, output budget and arrivals. Those traffic cases include explicit final restatements. Their accuracy is not directly comparable with the context experiment.",
        limit=752,
    )
    n.text(
        L,
        773,
        "Evidence     contexts.json   /   docs/context-lock.json   /   scripts/contexts.py",
        9,
        TEAL,
        True,
    )
    n.finish()

    n.head(3, "03   /   Controls and limits", "Where the intervention can matter")
    n.para(
        116,
        "Scheduling used one CPU-only Qwen2.5-0.5B-Instruct Q4_K_M model on llama-server (171527522), four threads, two 1,024-token slots, 12 reserved decode positions and continuous batching. KV storage was 24 MiB. For each trial, a fresh process received a fixed warmup and both slots were erased.",
        limit=161,
    )
    n.sub(191, "Offered load and p95, two matched runs per row")
    by = {(x["shape"], x["arm"]): x for x in s["matched"]}
    sample = []
    for shape in SHAPES:
        x = by[shape, base]
        z = by[shape, "protect"]
        sample.append(
            (
                SHAPES[shape],
                f"{x['offered']:.2f}",
                str(x["n"] // 2),
                *(
                    number(by[shape, k]["scheduled_p95"], 0)
                    for k in (base, "zero", "joint", "protect")
                ),
                str(z["changed"]),
            )
        )
    n.table(
        218,
        ["Shape", "req/s", "n/run", A, "Zero", "Joint", "Penalty", "Changes"],
        sample,
        [51, 178, 224, 288, 346, 403, 471, 543],
        dy=21,
    )
    n.para(
        350,
        "Times in ms, averaged over per-run empirical p95s. For 12 arrivals this equals the maximum. Changes count observed diversions from greedy placement. The burst row uses just the first two of the primary seeds. These small secondary comparisons cannot select a winner.",
        size=9.6,
        leading=13,
        color=MUTED,
        limit=393,
    )
    n.sub(419, "Counter checks and uncertainty")
    probe0, probe24 = [read(probe / f"ram{j}/timing.json") for j in (0, 24)]
    rr = rows(probe / "ram0/probe.jsonl")
    flag = next(x for x in rr if x["label"] == "difference81")
    n.para(
        441,
        f"A controlled pair shared 80 of {flag['n']} input tokens. The second request reused {flag['timings']['cache_n']} and evaluated {flag['timings']['prompt_n']}. The reset probe also tests a rewritten prefix. After overwriting a longer slot, median return TTFT was {probe0['back']:.0f} ms without extra RAM and {probe24['back']:.0f} ms with 24 MiB. A surviving copy removes the opportunity to help.",
        limit=492,
    )
    n.para(
        515,
        f"Primary load was {a['offered']:.2f} requests/s. Each of {s['pairs']} independent seeds contributed 20 arrivals per arm, ten cold. Reduction averages 1 minus the paired p95 ratio. Whole-seed resampling used 10,000 draws and nearest-rank limits. Half-width was {100 * gain['half']:.1f} percentage points against an eight-point target. The run order was balanced AB/BA.",
        limit=569,
    )
    n.para(
        588,
        f"Across {s['trials']} held trials and {s['total_attempts']:,} arrivals, {s['missing_total']} first-token times were missing, {s['timeouts']} timed out, {s['rejected']} were rejected and {s['deadline_misses']} missed 1.5 seconds. Peak sampled RSS was {s['peak']:.1f} MiB. For a failure type absent in {s['pairs']} independent primary blocks, the one-sided 95% upper risk is still {s['zero_harm_block_bound']:.1%} per block.",
        limit=645,
    )
    n.sub(674, "Limits and provenance")
    n.para(
        696,
        f"The clock ran from scheduled arrival to the first nonempty token received. No separate reasoning stream was exposed. {long_summary} Another engine was visible in {s['foreign_count']} trials. One shared host, a small model, constrained syntax and short blocks limit generalization. FreeInference gaps were rescaled. Tasks were synthetic.",
        size=10,
        leading=13.7,
        limit=755,
    )
    n.text(
        L,
        775,
        "Audit     primary-pairs.csv   /   per-run.csv   /   docs/pre-registration.md   /   docs/sources.md",
        9,
        TEAL,
        True,
    )
    n.finish()
    n.c.save()


if __name__ == "__main__":
    make(*(Path(x) for x in sys.argv[1:]))
