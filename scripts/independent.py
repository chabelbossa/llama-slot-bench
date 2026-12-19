"""Independent audit from client wire receipts and precompiled inputs. No project imports."""

import argparse
from hashlib import sha256
import json
from math import ceil, fsum, isclose
from pathlib import Path
from random import Random


def get(path):
    return json.loads(Path(path).read_text())


def rank(observations, p):
    return sorted(observations)[ceil(len(observations) * p) - 1]


def audit(root, report=None):
    plan = get(root / "manifest.json")
    assert (
        sha256((root / "manifest.json").read_bytes()).hexdigest()
        == (root / "manifest.sha256").read_text().strip()
    )
    note = plan["note"]
    primary = [b for b in plan["plans"] if b.get("primary")]
    results = []
    per_seed = []
    for b in primary:
        seed = b["seed"]
        inputs = get(root / "traces" / f"{seed}.json")
        latencies = {}
        raw = {}
        for arm in (note["baseline"], "protect"):
            folder = root / f"burst-{seed}" / arm
            trial = folder / get(folder / "accepted.json")["attempt"]
            r = [
                json.loads(s)
                for s in (trial / "received.jsonl").read_text().splitlines()
            ]
            indexed = {x["rid"]: x for x in r}
            assert len(indexed) == len(r) == len(inputs["items"])
            ttfts = []
            correct = 0
            for demand in inputs["items"]:
                chan = indexed[demand["req"]["rid"]]
                # Reconstruct the timestamp from client event frames. Do not use first_ns.
                first = next((
                    x["recv_ns"]
                    for x in chan.get("events", ())
                    if x.get("text")
                    and x.get("ids")
                    and x.get("kind") in ("reasoning", "visible")
                ), None)
                if chan["status"] != "ok" or first is None:
                    where = f" See {report / 'summary.json'}." if report else ""
                    reason = chan["status"] if chan["status"] != "ok" else "missing token"
                    raise ValueError(f"Cannot audit {arm} {chan['rid']}: {reason}.{where}")
                assert (
                    chan["scheduled_ns"]
                    == get(trial / "complete.json")["target_ns"] + demand["at_ns"]
                )
                ttfts.append(first - chan["scheduled_ns"])
                truth = demand["case"]["truth"]
                event = truth["target"]
                state = truth["after"][event]
                target = (
                    "ASK"
                    if truth["clarify"]
                    else f"{event} {state['day']} {state['room']}"
                    if state["active"]
                    else f"DROP {event}"
                )
                prediction = "".join(
                    x["text"] for x in chan["events"] if x.get("kind") == "visible"
                )
                correct += int(
                    prediction.strip() == target
                    and not chan["end"]["backend"]["truncated"]
                )
            latencies[arm] = rank(ttfts, 0.95)
            raw[arm] = dict(p95_ns=latencies[arm], correct=correct, count=len(ttfts))
        rel = 1 - latencies["protect"] / latencies[note["baseline"]]
        results.append(rel)
        per_seed.append({"seed": seed, "reduction": rel, **raw})
    size = len(primary)
    assert size == note["criteria"]["pairs"]
    theta = fsum(results) / size
    rng = Random(note["criteria"]["seed"])
    # Inverse-transform sample indices explicitly, one index per matched pair.
    boot = sorted(
        fsum(results[int(rng.random() * size)] for _ in range(size)) / size
        for _ in range(note["criteria"]["bootstrap"])
    )
    lo = rank(boot, 0.025)
    hi = rank(boot, 0.975)
    totals = {"mean": theta, "lo": lo, "hi": hi, "blocks": size, "pairs": per_seed}
    if report:
        estimates = get(report / "summary.json")
        reduced = estimates["ci"]["reduction"]
        assert all(
            isclose(totals[k], reduced[k], abs_tol=1e-12, rel_tol=0)
            for k in ("mean", "lo", "hi")
        )
        for key in (note["baseline"], "protect"):
            assert (
                sum(p[key]["correct"] for p in per_seed)
                == estimates["primary"][key]["correct"]
            )
        totals["agrees_with_report"] = True
    return totals


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("--report", type=Path)
    p.add_argument("--output", type=Path)
    a = p.parse_args()
    result = audit(a.root, a.report)
    if a.output:
        a.output.write_text(json.dumps(result, indent=2) + "\n")
    print({k: v for k, v in result.items() if k != "pairs"})
