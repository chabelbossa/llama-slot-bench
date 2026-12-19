"""Native /completion SSE. JSON actions, prompt tokenization and slot controls are local."""
from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass
import http.client
import json
import socket
import threading
from typing import Awaitable, Callable

from .core import HOST, SEED, SLOTS, Request, compact, now

# Syntax only. The server is never told which event, day, room or verb is right.
GRAMMAR = r'''root ::= "ASK" | "DROP " event | event " " day " R" [1-8]
event ::= "A" | "B"
day ::= "Mon" | "Tue" | "Wed" | "Thu" | "Fri"
'''
Sink = Callable[[dict], Awaitable[None]]


class EngineError(RuntimeError):
    pass


def parse_sse(line: bytes) -> dict | None:
    if not line.startswith(b"data:"):
        return None
    payload = line[5:].strip()
    if not payload or payload == b"[DONE]":
        return None
    obj = json.loads(payload)
    if "error" in obj:
        raise EngineError("SSE error")
    return obj


def visible_token(frame: dict) -> bool:
    return (not frame.get("stop") and not frame.get("prompt_progress")
            and bool(frame.get("content")) and bool(frame.get("tokens"))
            and frame.get("tokens_predicted", 0) > 0)


def json_call(port: int, path: str, data=None, timeout=15):
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)
    try:
        conn.request("GET" if data is None else "POST", path,
                     None if data is None else compact(data), {"Content-Type": "application/json"})
        res = conn.getresponse()
        raw = res.read()
        if res.status != 200:
            raise EngineError(f"{path.split('?')[0]} HTTP {res.status}: {raw[:120]!r}")
        return json.loads(raw)
    finally:
        conn.close()


@dataclass
class Llama:
    port: int
    cache: bool = True

    async def api(self, path, data=None):
        return await asyncio.to_thread(json_call, self.port, path, data)

    async def render(self, system: str, user: str) -> str:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        return (await self.api("/apply-template", {"messages": messages}))["prompt"]

    async def tokens(self, text: str, special=False):
        obj = await self.api("/tokenize", {"content": text, "add_special": special, "parse_special": True})
        return tuple(obj["tokens"])

    async def erase(self):
        return [await self.api(f"/slots/{i}?action=erase", {}) for i in range(SLOTS)]

    async def stream(self, req: Request, slot: int, emit: Sink) -> dict:
        """Use the stdlib HTTP parser in a worker. Close a cancelled stream eagerly."""
        if slot not in (-1, 0, 1):
            raise ValueError("invalid slot")
        body = compact({"prompt": req.ids, "id_slot": slot, "cache_prompt": self.cache,
                        "stream": True, "n_predict": req.limit, "return_tokens": True,
                        "temperature": 0.0, "seed": SEED, "grammar": GRAMMAR,
                        "timings_per_token": False, "ignore_eos": False})
        loop = asyncio.get_running_loop()
        ch = asyncio.Queue()
        cancelled = threading.Event()
        conn = http.client.HTTPConnection(HOST, self.port, timeout=20)

        def worker():
            try:
                conn.request("POST", "/completion", body, {"Content-Type": "application/json"})
                res = conn.getresponse()
                if res.status != 200:
                    raise EngineError(f"completion HTTP {res.status}")
                for raw in res:
                    received = now()
                    if cancelled.is_set():
                        break
                    frame = parse_sse(raw)
                    if frame is not None:
                        loop.call_soon_threadsafe(ch.put_nowait, (received, frame))
                        if frame.get("stop"):
                            break
            except Exception as exc:
                loop.call_soon_threadsafe(ch.put_nowait, (now(), exc))
            finally:
                conn.close()
                loop.call_soon_threadsafe(ch.put_nowait, (now(), None))

        handle = loop.run_in_executor(None, worker)
        try:
            while True:
                stamp, frame = await ch.get()
                if frame is None:
                    raise EngineError("stream ended before stop")
                if isinstance(frame, Exception):
                    raise EngineError("engine connection failed") from frame
                if frame.get("stop"):
                    actual = frame["id_slot"]
                    timings = frame["timings"]
                    if actual not in (0, 1) or slot not in (-1, actual):
                        raise EngineError("slot mismatch")
                    if timings["cache_n"] + timings["prompt_n"] != len(req.ids):
                        raise EngineError("token accounting mismatch")
                    return {"slot": actual, "engine_stop_ns": stamp, "timings": timings,
                            **{k: frame.get(k) for k in ("tokens_cached", "tokens_evaluated",
                                                          "tokens_predicted", "truncated", "stop_type")}}
                await emit({"backend_ns": stamp, "text": frame.get("content", ""),
                            "ids": frame.get("tokens", []), "generated": frame.get("tokens_predicted", 0),
                            "kind": "visible" if visible_token(frame) else "empty"})
        finally:
            cancelled.set()
            if not handle.done() and conn.sock is not None:
                with suppress(OSError, AttributeError):
                    conn.sock.shutdown(socket.SHUT_RDWR)
            # Never leave a reader for the next lease. A late frame stays on this private queue.
            await asyncio.shield(handle)
