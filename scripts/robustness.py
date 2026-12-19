"""Supplementary diagnostics from frozen records. Never selects a run or policy."""

from collections import Counter, defaultdict
from pathlib import Path
import re
import sys
from statistics import mean, median

from infer.context_report import context_rows, restore_truth
from infer.core import CTX, DECODE, digest
from infer.evidence import read, rows, write
from infer.stats import metrics
from infer.traffic import validate
from infer.verdict import judge
from scripts.analyse import table
from scripts.trial import check, done, output_dir


def visible_basis(case, text):
    """A stale value should have appeared or been ruled out in visible turns."""
    truth = restore_truth(case["truth"])
    if not truth.after[truth.target].active:
        return True
    visible = "\n".join(case["log"]["turns"])
    goal = truth.after[truth.target]
    return any(
        x in truth.old
        and x not in (goal.day, goal.room)
        and re.search(r"\b" + re.escape(x) + r"\b", visible)
        for x in text.split()[1:]
    )


def extra(root, contexts, out):
    spec = check(root)
    left = spec["note"]["baseline"]
    arms = [left, "protect"]
    context_work = Counter()
    reasons = defaultdict(Counter)
    cases = []
    stale_without_basis = []
    prior_overflow = []
    for row in context_rows(contexts):
        name = row["method"]
        for call in (row["prior"], row["final"]):
            if not call:
                continue
            info = call["build"]
            assert info["sha"] == digest(call["req"]["ids"])
            assert info["n"] + DECODE <= CTX
            if info["budget"] is not None:
                assert info["n"] <= info["cap"]
            if info.get("record_overflow"):
                prior_overflow.append(call["req"]["rid"])
            assert call["res"]["stop_type"] != "limit" and not call["res"]["truncated"]
            context_work["calls"] += 1
            context_work["tokenize_calls"] += info["tokenize_calls"]
        text = row["final"]["answer"]
        if "stale" in row["verdict"]["flags"] and not visible_basis(row["case"], text):
            stale_without_basis.append([row["case"]["key"], name])
        cases.append(
            {
                "key": row["case"]["key"],
                "method": name,
                "expected": row["verdict"]["expected"],
                "text": text,
                "ok": row["verdict"]["ok"],
                "flags": row["verdict"]["flags"],
                "previous_fields": row["prior_fields"],
                "prefill": row["prefill"],
                "decode": row["decode"],
                "final_n": row["final"]["build"]["n"],
                "lcp": row["lcp"],
                "actual_hit": row["reused"],
                "lost_prior": row["lost_prior"],
                "seconds": row["seconds"],
            }
        )
    table(out / "context-actions.csv", cases)
    seeds = defaultdict(list)
    long = []
    tags = Counter()
    output = Counter()
    host = []
    latent = []
    all_flags = Counter()
    fit = defaultdict(list)
    probe_penalty = Counter()
    first_tokens = Counter()
    for b in spec["plans"]:
        data = read(root / "traces" / f"{b['seed']}.json")
        validate(data)
        if b["shape"] == "disjoint":
            tags.update(x["input_max_lcp"] for x in data["items"])
        if b.get("primary"):
            seeds[b["pair_order"]].append(b["seed"])
        for arm, cfg in b["order"]:
            path = done(output_dir(root, b, arm))
            info = read(path / "complete.json")
            assert info["acquired"] == info["released"]
            assert len(info["reset"]) == 2
            primary = b.get("primary") and arm in arms
            for h in rows(path / "host.jsonl"):
                assert not h.get("stress")
                host.append(h)
            counted = rows(path / "arrivals.jsonl")
            for row, x in zip(counted, data["items"], strict=True):
                t = metrics(row)
                if row["status"] == "ok":
                    assert row["end"]["backend"]["stop_type"] != "limit"
                    first = next(
                        f
                        for f in row["events"]
                        if f.get("ids") and f.get("text") and f["kind"] == "visible"
                    )
                    assert (
                        first["generated"] > 0
                        and first["recv_ns"] >= first["backend_ns"]
                    )
                    first_tokens[first["generated"]] += 1
                    assert (
                        t["scheduled"] >= 0
                        and abs(t["scheduled"] - t["sent"] - t["lag"]) < 1e-6
                    )
                    assert (
                        judge(restore_truth(x["case"]["truth"]), row["text"])
                        == row["verdict"]
                    )
                    output["ok"] += 1
                    output["cache_off_reuse"] += int(arm == "off" and t["cache_n"] != 0)
                    output[
                        "unforced" if row["end"]["slot_request"] < 0 else "explicit"
                    ] += 1
                    if x["n"] >= 240:
                        long.append(
                            {
                                "seed": b["seed"],
                                "arm": arm,
                                "rid": row["rid"],
                                "input_n": x["n"],
                                "ttft": t["scheduled"],
                                "queue": t["queue"],
                                "ok": row["verdict"]["ok"],
                                "answer": row["text"],
                                "expected": row["verdict"]["expected"],
                            }
                        )
                    choice = row["end"]
                    if arm == "protect" and choice.get("alternatives"):
                        c = min(choice["alternatives"], key=lambda u: (u[4], u[0]))
                        assert c[0] == choice["slot_request"]
                        if c[3]:
                            sibling = next(z for z in counted if z["rid"] == c[3])
                            assert sibling["end"]["enqueue_ns"] <= choice["dispatch_ns"]
                        for option in choice["alternatives"]:
                            if option[3]:
                                sibling = next(
                                    z for z in counted if z["rid"] == option[3]
                                )
                                assert (
                                    sibling["end"]["enqueue_ns"]
                                    <= choice["dispatch_ns"]
                                )
                        if primary:
                            fit["abs_ms"].append(
                                abs(
                                    c[1]
                                    - (row["first_ns"] - choice["dispatch_ns"]) / 1e6
                                )
                            )
                            fit["hit_error"].append(
                                t["cache_n"] - min(x["n"] - 1, choice["lcp_all"][c[0]])
                            )
                            probe_penalty["both_idle"] += int(
                                len(choice["alternatives"]) == 2
                            )
                            probe_penalty["two_idle_and_two_ready"] += int(
                                len(choice["alternatives"]) == 2
                                and choice["n_ready"] >= 2
                            )
                            probe_penalty["one_idle"] += int(
                                len(choice["alternatives"]) == 1
                            )
                all_flags.update(row["verdict"]["flags"])
                if primary:
                    reasons[arm].update(row["verdict"]["flags"])
                if "stale" in row["verdict"]["flags"] and not visible_basis(
                    x["case"], row["text"]
                ):
                    stale_without_basis.append([row["rid"], arm])
                if primary and x["case"]["truth"]["peer"]:
                    latent.append(
                        (
                            row["rid"],
                            arm,
                            "cross_session_match" in row["verdict"]["flags"],
                        )
                    )
    table(out / "long-inputs.csv", long)
    results = read(out / "primary-pairs.json")
    gains = [p["reduction"] for p in results]
    sub = [mean(v for j, v in enumerate(gains) if j != i) for i in range(len(gains))]
    raw = read(out / "summary.json")
    work = {k: raw["primary"][k] for k in arms}
    d = {
        "context": dict(context_work),
        "context_record_overflows": prior_overflow,
        "primary_flags": dict(reasons),
        "all_flags": all_flags,
        "stale_without_visible_basis": stale_without_basis,
        "first_nonempty_generated_index": first_tokens,
        "raw_requests": output,
        "primary_twin_requests": len(latent),
        "primary_twin_matches": [list(v) for v in latent if v[2]],
        "primary_penalty_choices": probe_penalty,
        "primary_penalty_estimate_mae_ms": mean(fit["abs_ms"]),
        "primary_penalty_median_absolute_error_ms": median(fit["abs_ms"]),
        "primary_penalty_reuse_delta": Counter(fit["hit_error"]),
        "disjoint_longest_prefix_over_earlier_inputs": tags,
        "ratio_of_means_diagnostic": 1
        - work["protect"]["scheduled_p95"] / work[left]["scheduled_p95"],
        "leave_one_seed_out_range": [min(sub), max(sub)],
        "positive_pairs": sum(v > 0 for v in gains),
        "by_order": {
            k: mean(p["reduction"] for p in results if p["seed"] in by)
            for k, by in seeds.items()
        },
        "host": {
            "samples_in_trials": len(host),
            "pressure_counts": Counter(h["pressure"] for h in host),
            "max_rss": max(x["rss_mib"] for x in host),
            "min_swap": min(x["swap_mib"] for x in host),
            "max_swap": max(x["swap_mib"] for x in host),
            "thermal_alerts": sum(x.get("throttled", False) for x in host),
            "foreign_peak": max(x.get("other_engine_mib", 0) for x in host),
        },
    }
    write(out / "diagnostics.json", d)
    print(
        "Supplementary checks",
        output,
        context_work,
        "unsupported stale flags",
        len(stale_without_basis),
    )


if __name__ == "__main__":
    extra(*(Path(x) for x in sys.argv[1:]))
