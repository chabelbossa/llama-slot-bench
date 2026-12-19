"""One loopback connection per request. UTF-8 JSON Lines in both directions."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
import json
from typing import AsyncIterator, TypedDict

from .context import METHODS, compose
from .core import HOST, Request, compact, now
from .service import Dispatcher
from .visible import TurnLog

WIRE_LIMIT = 32768


class Reply(TypedDict, total=False):
    rid: str
    scheduled_ns: int
    connect_ns: int
    send_ns: int | None
    first_ns: int | None
    first_reasoning_ns: int | None
    first_text_ns: int | None
    finish_ns: int
    status: str
    text: str
    end: dict
    events: list[dict]
    cancelled: bool


def invalid(status="malformed"):
    return {"type": "end", "status": status, "server_finish_ns": now(), "cancelled": False}


async def parse(data, backend):
    if isinstance(data, dict) and set(data) == {"turns", "focus", "method", "rid", "session"}:
        turns = data["turns"]
        if (not isinstance(turns, list) or not 1 <= len(turns) <= 32 or
            any(not isinstance(x, str) or not x.strip() or len(x) > 4096 or "<|" in x for x in turns)
                or data["method"] not in METHODS or data["focus"] not in ("A", "B")
                or not hasattr(backend, "render")):
            raise ValueError("invalid conversation")
        result = await compose(backend, TurnLog(tuple(turns), data["focus"]), data["method"])
        return Request(data["rid"], data["session"], result.ids), result.info
    return Request.parse(data), None


@asynccontextmanager
async def listen(dispatcher: Dispatcher, port=0):
    handlers = set()
    building = 0

    async def serve(reader, writer):
        nonlocal building
        entry = monitor = get = None
        handlers.add(asyncio.current_task())
        try:
            raw = await asyncio.wait_for(reader.readline(), 3.0)
            if not raw or len(raw) > WIRE_LIMIT:
                raise ValueError("oversize")
            if building >= dispatcher.cfg.capacity:
                writer.write(compact(invalid("overload")) + b"\n")
                await writer.drain()
                return
            building += 1
            try:
                obj = json.loads(raw)
                req, build = await asyncio.wait_for(parse(obj, dispatcher.backend), 10)
            finally:
                building -= 1
            entry = dispatcher.admit(req)
            monitor = asyncio.create_task(reader.read(1))
            while True:
                get = asyncio.create_task(entry.out.get())
                done, _ = await asyncio.wait([monitor, get], return_when=asyncio.FIRST_COMPLETED)
                if monitor in done:
                    dispatcher.cancel(entry, "disconnect")
                    return
                message = get.result()
                if message["type"] == "end" and build is not None:
                    message = {**message, "build": build}
                writer.write(compact(message) + b"\n")
                await asyncio.wait_for(writer.drain(), 2)
                if message["type"] == "end":
                    return
        except (TypeError, ValueError, UnicodeError, RecursionError, TimeoutError):
            if not writer.is_closing():
                with suppress(ConnectionError):
                    writer.write(compact(invalid()) + b"\n")
                    await writer.drain()
        except (OSError, RuntimeError):
            if not entry and not writer.is_closing():
                with suppress(ConnectionError):
                    writer.write(compact(invalid("engine_error")) + b"\n")
                    await writer.drain()
        finally:
            if entry is not None and entry.terminal is None:
                dispatcher.cancel(entry, "disconnect")
            for task in (get, monitor):
                if task is not None and not task.done():
                    task.cancel()
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()
            handlers.discard(asyncio.current_task())

    srv = await asyncio.start_server(serve, HOST, port, limit=WIRE_LIMIT)
    try:
        async with srv:
            yield srv.sockets[0].getsockname()[1]
    finally:
        await dispatcher.close()
        tasks = list(handlers)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@dataclass(frozen=True)
class Client:
    port: int
    timeout: float = 25.0

    async def submit(self, req: Request, scheduled_ns: int | None = None) -> Reply:
        return await self.send(req.wire(), scheduled_ns)

    async def ask(self, rid: str, session: str, log: TurnLog, method="full") -> Reply:
        return await self.send({"rid": rid, "session": session, "turns": log.turns,
                                "focus": log.focus, "method": method})

    async def send(self, payload: dict, scheduled_ns: int | None = None) -> Reply:
        started = now()
        sent = first = reasoning = visible = writer = None
        rid = payload.get("rid", "")
        end = {}
        frames = []
        pieces = []
        try:
            async with asyncio.timeout(self.timeout):
                encoded = compact(payload) + b"\n"
                reader, writer = await asyncio.open_connection(HOST, self.port, limit=WIRE_LIMIT * 2)
                sent = now()
                writer.write(encoded)
                await writer.drain()
                while True:
                    raw = await reader.readline()
                    stamp = now()  # arrival of a whole frame at the consumer
                    if not raw:
                        raise ConnectionError("no terminal frame")
                    obj = json.loads(raw)
                    if obj.get("rid", rid) != rid:
                        raise ValueError("request mismatch")
                    if obj["type"] == "end":
                        end = obj
                        status = obj["status"]
                        break
                    frames.append({**obj, "recv_ns": stamp})
                    if obj["kind"] == "visible" and obj["text"]:
                        pieces.append(obj["text"])
                        visible = visible or stamp
                    elif obj["kind"] == "reasoning" and obj["text"]:
                        reasoning = reasoning or stamp
                    if obj["kind"] in ("visible", "reasoning") and obj["text"] and obj.get("ids"):
                        first = first or stamp
                if status == "ok" and visible is None:
                    status = "empty"
        except TimeoutError:
            status = "client_timeout"
        except (ConnectionError, OSError, ValueError, KeyError):
            status = "transport_error"
        finally:
            finish = now()
            if writer:
                writer.close()
                with suppress(ConnectionError):
                    await writer.wait_closed()
        return Reply(rid=rid, scheduled_ns=scheduled_ns if scheduled_ns is not None else started,
                     connect_ns=started, send_ns=sent, first_ns=first, first_reasoning_ns=reasoning,
                     first_text_ns=visible, finish_ns=finish, status=status, text="".join(pieces),
                     end=end, events=frames, cancelled=end.get("cancelled", status == "client_timeout"))
