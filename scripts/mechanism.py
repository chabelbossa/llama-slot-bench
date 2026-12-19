"""Explain which requests set the tail and where work was saved, from measured counters."""

from __future__ import annotations
from collections import Counter, defaultdict
from math import ceil
from pathlib import Path
from statistics import mean
import sys
from infer.evidence import read, rows, write
from infer.stats import metrics
from scripts.trial import check, done, output_dir
from scripts.analyse import table


def explain(root, out):
    out.mkdir(parents=True, exist_ok=True)
    spec = check(root)
    base = spec["note"]["baseline"]
    changes = []
    totals = defaultdict(Counter)
    groups = defaultdict(list)
    tail = []
    for b in spec["plans"]:
        if not b.get("primary"):
            continue
        data = read(root / "traces" / f"{b['seed']}.json")
        results = {}
        for name in (base, "protect"):
            match = rows(done(output_dir(root, b, name)) / "arrivals.jsonl")
            results[name] = match
            ix = sorted(
                range(len(match)),
                key=lambda k: (
                    metrics(match[k])["scheduled"] is None,
                    metrics(match[k])["scheduled"] or 0,
                ),
            )[ceil(0.95 * len(match)) - 1]
            x = match[ix]
            tail.append(
                {
                    "seed": b["seed"],
                    "arm": name,
                    "role": data["items"][ix]["role"],
                    "cold": x["cold"],
                    "rid": x["rid"],
                    "scheduled_ms": metrics(x)["scheduled"],
                }
            )
            for row, entry in zip(match, data["items"]):
                sample = metrics(row)
                groups[name, entry["role"]].append(sample)
                for col in ("cache_n", "prompt_n", "decode_n"):
                    totals[name][col] += sample[col] or 0
                totals[name]["n"] += 1
                totals[name]["cold_tail"] += int(row is x and x["cold"])
                totals[name]["peak_tail"] += int(row is x)
        for a, p, entry in zip(results[base], results["protect"], data["items"]):
            if a["text"] == p["text"]:
                continue
            changes.append(
                {
                    "seed": b["seed"],
                    "role": entry["role"],
                    "rid": a["rid"],
                    "sha": a["hash"],
                    "expected": a["verdict"]["expected"],
                    "baseline": a["text"],
                    "proposal": p["text"],
                    "base_cache": metrics(a)["cache_n"],
                    "proposal_cache": metrics(p)["cache_n"],
                    "base_flags": a["verdict"]["flags"],
                    "proposal_flags": p["verdict"]["flags"],
                }
            )
    table(out / "tail-ranks.csv", tail)
    if changes:
        table(out / "output-differences.csv", changes)
    table(
        out / "role-means.csv",
        [
            {
                "arm": name,
                "role": role,
                "n": len(v),
                **{
                    k: mean(x[k] for x in v if x[k] is not None)
                    for k in ("scheduled", "sent", "prompt_n", "cache_n")
                },
            }
            for (name, role), v in groups.items()
        ],
    )
    write(
        out / "mechanism.json",
        {
            "arms": {k: dict(v) for k, v in totals.items()},
            "different": len(changes),
            "cold_rank": sum(x["cold"] for x in tail),
            "ranks": len(tail),
        },
    )
    print(totals)


if __name__ == "__main__":
    explain(Path(sys.argv[1]), Path(sys.argv[2]))
