"""Single event-loop ownership. One lease per dispatched job, one terminal notification."""
from __future__ import annotations

import asyncio
from collections import deque
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Protocol

from .core import Request, SLOTS, now, prefix
from .llama import Sink
from .policy import Choice, Config, Ready, choose


class Backend(Protocol):
    async def stream(self, req: Request, slot: int, emit: Sink) -> dict: ...


@dataclass
class Entry:
    job: Ready
    out: asyncio.Queue = field(default_factory=asyncio.Queue)
    timer: asyncio.TimerHandle | None = None
    work: asyncio.Task | None = None
    decision: dict = field(default_factory=dict)
    terminal: dict | None = None


class Dispatcher:
    """The backend knows about ids and slots only. The evaluator is outside."""
    def __init__(self, backend: Backend, cfg: Config):
        self.backend = backend
        self.cfg = cfg
        self.pending: dict[str, Entry] = {}
        self.busy: dict[int, Entry] = {}
        self.cache = {s: () for s in range(SLOTS)}
        self.finished = deque(maxlen=4096)
        self.history = deque(maxlen=4096)
        self.acquired = self.released = 0
        self._pump = None
        self.closed = False

    def finish(self, e, status, **extra):
        if e.terminal is not None:
            return
        if e.timer:
            e.timer.cancel()
        rid = e.job.request.rid
        e.terminal = {"type": "end", "rid": rid, "status": status,
                      "enqueue_ns": e.job.arrived_ns, **e.decision, "server_finish_ns": now(),
                      "cancelled": status in ("disconnect", "cancelled", "timeout", "queue_timeout", "shutdown"),
                      **extra}
        self.history.append(e.terminal)
        if status not in ("duplicate", "overload"):
            self.finished.append(rid)
        e.out.put_nowait(e.terminal)

    def admit(self, req: Request):
        e = Entry(Ready(req, now()))
        if self.closed:
            self.finish(e, "shutdown")
        elif (req.rid in self.pending or req.rid in self.finished or
              any(b.job.request.rid == req.rid for b in self.busy.values())):
            self.finish(e, "duplicate")
        elif len(self.pending) >= self.cfg.capacity:
            self.finish(e, "overload")
        else:
            self.pending[req.rid] = e
            e.timer = asyncio.get_running_loop().call_later(self.cfg.wait_ms / 1000,
                                                            self.cancel, e, "queue_timeout")
            self.wake()
        return e

    def wake(self):
        if not self.closed and self.pending and len(self.busy) < SLOTS and self._pump is None:
            self._pump = asyncio.get_running_loop().call_later(self.cfg.gather_ms / 1000, self.dispatch)

    def cancel(self, e: Entry, status="cancelled"):
        if e.terminal is not None:
            return
        self.pending.pop(e.job.request.rid, None)
        self.finish(e, status)
        if e.work is not None:
            e.work.cancel()
        self.wake()

    def dispatch(self):
        self._pump = None
        while not self.closed and self.pending and len(self.busy) < SLOTS:
            start = now()
            for e in list(self.pending.values()):
                if start - e.job.arrived_ns >= self.cfg.wait_ms * 1e6:
                    self.cancel(e, "queue_timeout")
            ready = [e.job for e in self.pending.values()]
            idle = {s: ids for s, ids in self.cache.items() if s not in self.busy}
            decisions = choose(self.cfg, ready, idle, start)
            if not decisions:
                break
            elapsed = now() - start
            if any(now() - d.job.arrived_ns >= self.cfg.wait_ms * 1e6 for d in decisions):
                continue  # Recompute after removing any job whose deadline passed during matching.
            for i, d in enumerate(decisions):
                self.launch(d, elapsed if i == 0 else 0, len(ready), len(idle))

    def launch(self, d: Choice, assignment_ns: int, n_ready: int, n_idle: int):
        entry = self.pending.pop(d.job.request.rid)
        entry.timer.cancel()
        if d.permit in self.busy:
            raise RuntimeError("lease collision")
        self.busy[d.permit] = entry
        self.acquired += 1
        entry.decision = {"dispatch_ns": now(), "assignment_ns": assignment_ns,
                          "slot_request": d.slot, "permit": d.permit, "n_ready": n_ready,
                          "n_idle": n_idle, "aged": d.aged, "cost_ms": d.cost, "loss_ms": d.loss,
                          "sibling": d.sibling, "alternatives": d.alternatives, "joint_totals": d.joint_totals,
                          "lcp_all": [prefix(old, d.job.request.ids) for old in self.cache.values()]}
        entry.timer = asyncio.get_running_loop().call_later(self.cfg.stream_ms / 1000,
                                                           self.cancel, entry, "timeout")
        entry.work = asyncio.create_task(self.generate(entry, d))
        # Includes cancellation in the gap between task creation and its first instruction.
        entry.work.add_done_callback(lambda task: self.release(entry, d, task))

    async def generate(self, e: Entry, d: Choice):
        async def emit(frame):
            if e.terminal is None:
                e.out.put_nowait({"type": "event", "rid": d.job.request.rid, **frame})
        try:
            meta = await self.backend.stream(d.job.request, d.slot, emit)
            if e.terminal is None:
                if d.slot != -1 and meta.get("slot", d.slot) != d.slot:
                    raise ValueError("wrong slot")
                self.finish(e, "ok", backend=meta)
        except asyncio.CancelledError:
            if e.terminal is None:
                self.finish(e, "cancelled")
            raise
        except Exception as exc:
            self.finish(e, "engine_error", error=type(exc).__name__)

    def release(self, entry: Entry, d: Choice, task: asyncio.Task):
        if self.busy.pop(d.permit) is not entry:
            raise RuntimeError("lease mismatch")
        self.released += 1
        if entry.terminal is None:
            self.finish(entry, "engine_error")
        if entry.terminal["status"] == "ok":
            actual = entry.terminal["backend"].get("slot", d.permit)
            if actual in self.cache:
                self.cache[actual] = entry.job.request.ids
        elif d.slot == -1:
            self.cache = {s: () for s in range(SLOTS)}
        else:
            self.cache[d.slot] = ()
        self.wake()

    async def close(self):
        self.closed = True
        if self._pump:
            self._pump.cancel()
        entries = list(self.pending.values()) + list(self.busy.values())
        for e in entries:
            self.cancel(e, "shutdown")
        await asyncio.gather(*(e.work for e in entries if e.work is not None), return_exceptions=True)
        await asyncio.sleep(0)
        if self.acquired != self.released or self.busy:
            raise RuntimeError("unreleased leases")
