"""Re-emit recorded pieces. No invented engine counters, slots or inference latency."""
from __future__ import annotations

import asyncio
from pathlib import Path
from .core import Request, digest, now
from .llama import Sink


class Replay:
    def __init__(self, records: list[dict], *, paced=False):
        self.records = {r["sha"]: r for r in records}
        self.paced = paced

    async def stream(self, req: Request, slot: int, emit: Sink):
        rec = self.records.get(digest(req.ids))
        if rec is None or req.limit != rec["request"]["limit"]:
            raise ValueError("fixture miss")
        start = now()
        for frame in rec["pieces"]:
            if self.paced:
                await asyncio.sleep(max(0, (start + frame["offset_ns"] - now()) / 1e9))
            await emit({"kind": frame["kind"], "text": frame["text"], "ids": frame["ids"],
                        "generated": frame["generated"], "backend_ns": now()})
        return {"replay": True, "fixture": rec["name"]}
