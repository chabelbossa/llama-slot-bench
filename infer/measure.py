"""Live open-loop demand and accounting. No hidden case information on the server."""
from __future__ import annotations

import asyncio
from dataclasses import asdict
from pathlib import Path

from .context_report import restore_truth
from .core import Request, compact, now
from .engine import Settings, engine
from .evidence import read, record, utc, write
from .policy import Config
from .service import Dispatcher
from .traffic import validate
from .transport import Client, listen
from .verdict import judge


async def inject(client, items, target, journal=None):
    """Launch each precomputed deadline in order. Enqueuing a new request never awaits a completion."""
    requests = [Request.parse(item["req"]) for item in items]

    async def send(req, at_ns):
        due = target + at_ns
        reply = await client.submit(req, due)
        if journal:
            record(journal, reply)
        return reply

    inflight = []
    try:
        for req, item in zip(requests, items):
            delay = (target + item["at_ns"] - now()) / 1e9
            if delay > 0:
                await asyncio.sleep(delay)
            inflight.append(asyncio.create_task(send(req, item["at_ns"])))
        return await asyncio.gather(*inflight)
    finally:
        for t in inflight:
            if not t.done():
                t.cancel()
        await asyncio.gather(*inflight, return_exceptions=True)


def evaluate(items, replies):
    if len(items) != len(replies):
        raise ValueError("dropped request")
    judged = []
    for item, rep in zip(items, replies):
        assert item["req"]["rid"] == rep["rid"]
        meta = rep["end"].get("backend", {})
        verdict = judge(restore_truth(item["case"]["truth"]), rep["text"], status=rep["status"],
                        clipped=bool(meta.get("truncated") or meta.get("stop_type") == "limit"))
        judged.append({**rep, "hash": item["hash"], "cold": item["cold"], "input_n": item["n"],
                       "kind": item["case"]["kind"], "verdict": verdict})
    return judged


async def one_run(out: Path, data: dict, cfg: Config, *, base_swap=None):
    validate(data)
    out.mkdir(parents=True, exist_ok=False)
    start = now()
    settings = Settings(ram=cfg.ram, similarity=cfg.similarity, cache=cfg.mode!="off")
    info = {"start_utc":utc(), "cfg":asdict(cfg), "seed":data["seed"],"shape":data["shape"],
            "trace_sha":data["trace_sha"], "horizon_ns":data["horizon_ns"], "n":len(data["items"])}
    write(out/"plan.json", info)
    async with engine(out, settings, base_swap=base_swap) as (server, watch, proc):
        async def noop(_):
            pass

        # A new process per trial also clears the RAM cache. Identical model warmup.
        warm = Request.parse(data["warm"])
        warm_meta = await server.stream(warm, 0, noop)
        erased = await server.erase()
        info["warm"] = warm_meta
        info["reset"] = erased
        watch.sample(proc.pid)
        watch.check()
        service = Dispatcher(server, cfg)
        async with listen(service) as port:
            target = now() + 50_000_000
            info["target_ns"] = target
            replies = await inject(Client(port), data["items"], target, out/"received.jsonl")
            last = max(rep["finish_ns"] for rep in replies)
        watch.sample(proc.pid)
        watch.check()
        for row in evaluate(data["items"], replies):
            record(out/"arrivals.jsonl", row)
        info.update(first_to_finish_ns=last-target, acquired=service.acquired, released=service.released)
    info.update(seconds=(now()-start)/1e9, end_utc=utc(), **watch.stats())
    write(out/"complete.json", info)
    return info
