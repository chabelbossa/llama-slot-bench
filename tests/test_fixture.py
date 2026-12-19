import asyncio
import unittest
from contextlib import redirect_stdout
import io

from infer.demo import demo
from infer.replay import Replay
from infer.core import Request
from infer.evidence import read


class FixtureTest(unittest.IsolatedAsyncioTestCase):
    async def test_demo_replays_and_releases(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(await demo(), (2,2))
        self.assertIn("A Mon R2",out.getvalue())
        self.assertIn("A Thu R5 correct",out.getvalue())

    async def test_mismatched_ids_do_not_select_by_name(self):
        backend = Replay(read("fixtures/booking.json"))
        with self.assertRaises(ValueError):
            await backend.stream(Request("first","one",(1,2,3)),0,None)
