"""Paired context comparison. The first request is real work, not a free warmup."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
from pathlib import Path
from random import Random

from infer.cases import DEV, HELD, corpus
from infer.context import METHODS, SYSTEM, BUDGET, Ledger, compose
from infer.core import Request, now, prefix, digest
from infer.engine import engine
from infer.evidence import fresh, read, rows, sha, record, utc, write
from infer.verdict import judge
from infer.visible import TurnLog


def readback(info, truth):
    """Diagnostic only. Probe retained prior fields with a rule reader, outside timers."""
    if info["method"] == "full":
        return None
    fields = info["record"]
    if fields is None or info.get("record_overflow"):
        reader = Ledger()
        for i, line in enumerate(info["history"].splitlines(), 1):
            reader.observe(i, line)
        fields = reader.read(truth.target)
    wanted = truth.after[truth.target]
    return {name: "missing" if name not in fields else "correct" if fields[name] == getattr(wanted, name)
            else "wrong" for name in ("day", "room")}


async def call(client, rid, log, method):
    start = now()
    built = await compose(client, log, method)
    req = Request(rid, "test", built.ids)
    frames = []

    async def emit(x):
        frames.append(x)

    dispatch = now()
    res = await client.stream(req, 0, emit)
    finish = now()
    first = next((x["backend_ns"] for x in frames if x["kind"] == "visible"), None)
    return {"start": start, "dispatch": dispatch, "first": first, "finish": finish, "rendered": built.prompt,
            "req": req.wire(), "build": built.info, "frames": frames, "res": res,
            "answer": "".join(x["text"] for x in frames), "seconds": (finish - start) / 1e9,
            "ttft_ms": (first - start) / 1e6 if first else None}


def completed(paths, plan, batch):
    """Resume complete, pre-stress, matched sets. Never select individual winners."""
    kept = []
    counts = []
    for root in paths:
        if read(root / "plan.json") != plan:
            raise ValueError("resume plan changed")
        stream = rows(root / "contexts.jsonl") if (root / "contexts.jsonl").exists() else []
        # No completed work can be retained from a segment that never started.
        host = rows(root / "host.jsonl") if stream else []
        if stream and not host:
            raise ValueError("missing guard evidence for recorded rows")
        cut = min((x["t_ns"] for x in host if x.get("stress")), default=2**63)
        state = root / "guard-state.json"
        if stream and state.exists():
            # A monitor failure or unsealed shutdown leaves this marker.
            # Only complete blocks covered by a durable sample can survive.
            marker = read(state)
            cut = min(cut, marker.get("cut_ns", host[-1]["t_ns"]))
        by_key = {}
        for row in stream:
            by_key.setdefault(row["case"]["key"], []).append(row)
        n=0
        for key, data in by_key.items():
            if sorted(r["method"] for r in data) != sorted(plan["methods"]):
                break
            if max(r["final"]["finish"] for r in data) >= cut:
                break
            if batch[len(kept)].key != key:
                raise ValueError("case order differs")
            kept.append(data)
            n += 1
        counts.append({"directory":str(root), "kept_cases":n, "excluded_rows":len(stream)-n*len(plan["methods"]),
                       "sha":sha(root/"contexts.jsonl") if stream else None})
    return kept, counts


async def compare(out, split, base, groups, resume=()):
    start = now()
    fresh(out)
    methods = [*METHODS, "cold1", "cold2", "cold3"]
    batch = list(corpus(split, base, groups))
    rng = Random(base)
    rng.shuffle(batch)
    plan = {"split": split, "base": base, "groups": groups, "budget": BUDGET,
                              "system": SYSTEM, "methods": methods, "order_seed": base,
                              "criterion": "All required final actions correct. Any error disqualifies automatic use."}
    write(out/"plan.json", plan)
    kept, counts = completed(resume,plan,batch)
    write(out/"resume.json",counts)
    if not batch:
        raise ValueError("empty context plan")
    # A teardown guard may fire after the last complete matched block. Check
    # its order before sealing that data, without launching another engine.
    for data in kept:
        if [row["method"] for row in data] != rng.sample(methods, len(methods)):
            raise ValueError("method order differs")
    if len(kept) == len(batch):
        write(out / "complete.json", {"sources": counts, "utc": utc(),
              "seconds": (now() - start) / 1e9, "cases": len(batch),
              "rows": len(batch) * len(methods)})
        return
    async with engine(out) as (server, watch, proc):
        props = await server.api("/props")
        write(out / "meta.json", {"template": props["chat_template"], "bos_added": False,
                                   "template_sha": digest(props["chat_template"])})
        for k, case in enumerate(batch[len(kept):], start=len(kept)):
            order = rng.sample(methods, len(methods))
            for spec in order:
                await server.erase()
                cold = spec.startswith("cold")
                rid = f"c{k}-{spec}"
                previous = None
                if not cold:
                    log = TurnLog(case.log.turns[:-1], case.log.focus)
                    previous = await call(server, rid + "-prior", log, spec)
                final = await call(server, rid, case.log, "full" if cold else spec)
                answer = final["answer"]
                result = judge(case.truth, answer, clipped=final["res"]["truncated"])
                both = [previous, final] if previous else [final]
                base_ids = previous["req"]["ids"] if previous else []
                reused = final["res"]["timings"]["cache_n"]
                if both[0]["res"]["timings"]["cache_n"] != 0:
                    raise RuntimeError("cache survived cold reset")
                row = {"case": asdict(case), "method": spec, "order": order.index(spec),
                       "prior": previous, "final": final, "verdict": result,
                       "prior_fields": readback(final["build"], case.prior_truth),
                       "lcp": prefix(base_ids, final["req"]["ids"]), "reused": reused,
                       "lost_prior": len(base_ids) - prefix(base_ids, final["req"]["ids"]),
                       "prefill": sum(x["res"]["timings"]["prompt_n"] for x in both),
                       "decode": sum(x["res"]["timings"]["predicted_n"] for x in both),
                       "seconds": sum(x["seconds"] for x in both),
                       "build_seconds": sum(x["build"]["elapsed_ns"] / 1e9 for x in both)}
                record(out / "contexts.jsonl", row)
                watch.check()
            print(k + 1, case.key, round((now() - start) / 1e9, 2), flush=True)
    selected, sources = completed([*resume,out], plan, batch)
    if len(selected) != len(batch):
        raise RuntimeError("incomplete block")
    write(out / "complete.json", {"sources": sources, ** {"utc": utc(), "seconds": (now() - start) / 1e9,
                                  "cases": len(batch), "rows": len(batch)*len(methods)}})


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    p.add_argument("--split", choices=[DEV, HELD], required=True)
    p.add_argument("--base", type=int, required=True)
    p.add_argument("--groups", type=int, required=True)
    p.add_argument("--resume", type=Path, nargs="*", default=[])
    a = p.parse_args()
    asyncio.run(compare(a.directory, a.split, a.base, a.groups, a.resume))
