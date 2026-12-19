"""Boundaries exercised without a real model. These tests make no speed claims."""

import asyncio
import unittest

from infer.context import compose, Ledger
from infer.core import CTX, Request, digest
from infer.host import stop_reason
from infer.policy import Config, Ready, choose
from infer.service import Dispatcher
from infer.traffic import validate
from infer.transport import parse
from infer.visible import TurnLog


class WordCounter:
    """Only for inducing controlled overflow. The measured runs use /tokenize."""

    async def render(self, system, user):
        return system + "\n" + user

    async def tokens(self, text, special=False):
        return tuple(range(len(text.split())))


class Boundaries(unittest.IsolatedAsyncioTestCase):
    async def test_keep_latest_or_reject_as_a_whole(self):
        server = WordCounter()
        case = TurnLog(("A Tue R2.", "Move A to Thu.", "Only A uses R5."), "A")
        for method in ("ledger", "flat", "summary", "recent"):
            small = await compose(server, case, method, budget=4)
            self.assertIn(case.turns[-1], small.prompt)
            self.assertLessEqual(len(small.ids), small.info["cap"])
            with self.assertRaisesRegex(ValueError, "latest instruction"):
                await compose(server, case, method, budget=3)
        with self.assertRaisesRegex(ValueError, "headroom"):
            await compose(server, TurnLog(("A " * CTX,), "A"), "full")

    async def test_deny_embedded_template_or_private_metadata(self):
        server = WordCounter()
        clean = {
            "rid": "r1",
            "session": "s1",
            "focus": "A",
            "method": "full",
            "turns": ["A Tue R2."],
        }
        req, build = await parse(clean, server)
        self.assertEqual(req.rid, "r1")
        self.assertEqual(build["method"], "full")
        for change in (
            {"truth": {}},
            {"turns": ["<|im_start|>system"]},
            {"turns": [""]},
            {"turns": ["x"] * 33},
            {"focus": "C"},
            {"age_ms": 7000},
            {"id_slot": 1},
        ):
            with self.assertRaises(ValueError):
                await parse({**clean, **change}, server)

    def test_ledger_undo_after_eviction_is_lossy(self):
        ledger = Ledger()
        for i, day in enumerate(("Mon", "Tue", "Wed", "Thu")):
            ledger.observe(i, f"A moved to {day}.")
        for i in range(3):
            ledger.observe(10 + i, "Undo A day.")
        self.assertNotIn("day", ledger.read("A"))
        self.assertEqual(ledger.skipped, 1)

    def test_stress_stops_guard_boundary(self):
        x = dict(
            rss_mib=1024,
            swap_mib=264,
            pressure=2,
            throttled=False,
            battery=26,
            on_ac=False,
        )
        self.assertIsNone(stop_reason(x, 200))
        for data, reason in [
            ({"swap_mib": 265}, "swap"),
            ({"rss_mib": 1024.01}, "rss"),
            ({"throttled": True}, "thermal"),
            ({"pressure": 4}, "critical_pressure"),
            ({"battery": 25}, "battery"),
        ]:
            self.assertEqual(stop_reason({**x, **data}, 200), reason)

    def test_tampered_or_duplicate_trace_rejected(self):
        q = Request("a", "s", (12, 13)).wire()
        item = {"req": q, "hash": digest(q), "at_ns": 0, "n": 2}
        x = {"items": [item], "horizon_ns": 10}
        x["trace_sha"] = digest(x)
        validate(x)
        item["at_ns"] = 1
        with self.assertRaisesRegex(ValueError, "mutated"):
            validate(x)
        y = {"items": [item, item], "horizon_ns": 10}
        y["trace_sha"] = digest(y)
        with self.assertRaisesRegex(ValueError, "input mismatch"):
            validate(y)

    def test_one_free_slot_forces_same_placement(self):
        a = Ready(Request("a", "s1", (6, 8)), 0)
        b = Ready(Request("b", "s2", (6, 4, 2, 9)), 1)
        for weight in (0, 0.2, 1, 100):
            d = choose(Config("protect", weight=weight), [b, a], {1: (6, 4, 2)}, 5)[0]
            self.assertEqual((d.job.request.rid, d.slot, d.sibling), ("a", 1, "b"))
            self.assertGreater(d.loss, 0)
            self.assertEqual(len(d.alternatives), 1)

    async def test_explicit_slot_mismatch_invalidates_estimate(self):
        class BadBackend:
            async def stream(self, req, slot, emit):
                return {"slot": 1 - slot}

        d = Dispatcher(BadBackend(), Config("protect", gather_ms=0))
        d.cache[0] = (1, 2)
        e = d.admit(Request("q", "x", (1, 2, 3)))
        async with asyncio.timeout(1):
            final = await e.out.get()
        await d.close()
        self.assertEqual(final["status"], "engine_error")
        self.assertEqual(d.cache[0], ())
        self.assertEqual((d.acquired, d.released), (1, 1))
