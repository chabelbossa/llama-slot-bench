import asyncio
from dataclasses import replace
import json
import unittest

from infer.core import HOST, Request, compact, now
from infer.llama import parse_sse, visible_token
from infer.policy import Config
from infer.service import Dispatcher
from infer.transport import Client, listen


def request(name, token=12):
    return Request(name, "session-" + name, (1, 1, 1, token))


class Stub:
    """Fault injection only. No cache counters are returned."""
    def __init__(self, linger=False):
        self.started = asyncio.Event()
        self.gate = asyncio.Event()
        self.linger = linger
        self.failed = False

    async def stream(self, req, slot, emit):
        self.started.set()
        if self.failed:
            raise ConnectionError("down")
        await emit({"text": "", "kind": "empty", "ids": []})
        try:
            await self.gate.wait()
        except asyncio.CancelledError:
            if not self.linger:
                raise
            await emit({"text": "late", "ids": [5], "kind": "visible"})
            return {"slot": slot}
        await emit({"text": "r", "kind": "reasoning", "ids": [4]})
        await emit({"text": str(req.ids[-1]), "kind": "visible", "ids": [req.ids[-1]]})
        return {"slot": max(0, slot)}


async def pending_until(condition):
    async with asyncio.timeout(1):
        while not condition():
            await asyncio.sleep(0.002)


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    async def test_malformed_overflow_duplicate_then_recovery(self):
        stub = Stub()
        d = Dispatcher(stub, Config("protect", capacity=1, gather_ms=10))
        async with listen(d) as port:
            client = Client(port)
            for payload in ({}, {"turns": [], "rid": "x"}, {**request("a").wire(), "ids": [False]},
                            {**request("b").wire(), "limit": 200}):
                self.assertEqual((await client.send(payload))["status"], "malformed")
            reader, writer = await asyncio.open_connection(HOST, port)
            writer.write(b"{\n")
            self.assertEqual(json.loads(await reader.readline())["status"], "malformed")
            writer.close()
            await writer.wait_closed()
            first = d.admit(request("x"))
            self.assertEqual(d.admit(request("y")).terminal["status"], "overload")
            self.assertEqual(d.admit(request("x")).terminal["status"], "duplicate")
            await stub.started.wait()
            self.assertEqual((await client.submit(request("x")))["status"], "duplicate")
            stub.gate.set()
            await pending_until(lambda: first.terminal is not None)
            self.assertEqual((await client.submit(request("x")))["status"], "duplicate")
            self.assertEqual((await client.submit(request("y")))["status"], "ok")
        self.assertEqual(d.acquired, d.released)

    async def test_timeout_no_late_frame(self):
        stub = Stub(linger=True)
        d = Dispatcher(stub, Config("zero", stream_ms=30))
        async with listen(d) as port:
            client = Client(port)
            reply = await client.submit(request("a"))
            self.assertEqual(reply["status"], "timeout")
            self.assertIsNone(reply["first_ns"])
            stub.gate.set()
            fresh = await client.submit(request("b", 15))
            self.assertEqual(fresh["text"], "15")
            self.assertEqual([x["text"] for x in fresh["events"]], ["", "r", "15"])
            self.assertLess(fresh["first_reasoning_ns"], fresh["first_text_ns"])
            self.assertEqual(fresh["first_ns"], fresh["first_reasoning_ns"])
        self.assertEqual((d.acquired, d.released), (2, 2))

    async def test_queue_timeout_and_disconnect(self):
        stub = Stub()
        d = Dispatcher(stub, Config("short", hard_ms=12, wait_ms=50))
        async with listen(d) as port:
            writers = []
            for rid in ("a", "b"):
                reader, w = await asyncio.open_connection(HOST, port)
                w.write(compact(request(rid).wire()) + b"\n")
                await w.drain()
                writers.append(w)
            await pending_until(lambda: len(d.busy) == 2)
            r = await Client(port).submit(request("waiting"))
            self.assertEqual(r["status"], "queue_timeout")
            self.assertIsNone(r["first_ns"])
            for w in writers:
                w.close()
                await w.wait_closed()
            await pending_until(lambda: d.released == 2)
            self.assertEqual(sum(x["status"] == "disconnect" for x in d.history), 2)
        self.assertEqual(d.acquired, d.released)

    async def test_cancel_before_task_starts_releases_once(self):
        d = Dispatcher(Stub(), Config("protect"))
        e = d.admit(request("x"))
        d._pump.cancel()
        d.dispatch()
        d.cancel(e)
        d.cancel(e)
        await d.close()
        self.assertEqual((d.acquired, d.released, len(d.history)), (1, 1, 1))

    async def test_engine_failure_restart_isolation(self):
        stub = Stub()
        stub.failed = True
        d = Dispatcher(stub, Config("native"))
        async with listen(d) as port:
            client = Client(port)
            self.assertEqual((await client.submit(request("a")))["status"], "engine_error")
            stub.failed = False
            stub.gate.set()
            x, y = await asyncio.gather(client.submit(request("b", 11)), client.submit(request("c", 55)))
            self.assertEqual([x["text"], y["text"]], ["11", "55"])
            self.assertEqual([x["end"]["slot_request"], y["end"]["slot_request"]], [-1, -1])
        self.assertEqual(d.acquired, d.released)

    async def test_queued_cancel_not_charged(self):
        stub = Stub()
        d = Dispatcher(stub, Config("protect", slope=1, intercept=0, gather_ms=2))
        d.cache[0] = (1,) * 91
        q = d.admit(Request("q", "x", (1,)*11 + (2,)*14))
        w = d.admit(Request("w", "y", (1,)*91 + (3,)))
        d.cancel(w)
        stub.gate.set()
        await pending_until(lambda: q.terminal is not None)
        self.assertEqual(q.decision["slot_request"], 0)
        self.assertEqual(q.decision["loss_ms"], 0)
        await d.close()


class SSETests(unittest.TestCase):
    def test_empty_is_not_a_token(self):
        self.assertIsNone(parse_sse(b"HTTP/1.1 200 OK"))
        self.assertIsNone(parse_sse(b": ping"))
        self.assertIsNone(parse_sse(b"data: [DONE]"))
        for frame in ({}, {"content": "", "tokens": [151645], "tokens_predicted": 1},
                      {"content": "x", "tokens": [], "tokens_predicted": 1},
                      {"content": "x", "tokens": [4], "tokens_predicted": 1, "stop": True}):
            self.assertFalse(visible_token(frame))
        self.assertTrue(visible_token(parse_sse(b'data: {"content":"A","tokens":[32],"tokens_predicted":1}')))
