from dataclasses import replace
import asyncio
from pathlib import Path
import unittest

from infer.core import now, Request
from infer.measure import inject
from infer.stats import distribution, interval, metrics, pct, zero_bound
from infer.traffic import pattern


class TimingTests(unittest.IsolatedAsyncioTestCase):
    async def test_open_loop_launch_survives_blocked_first(self):
        arrived = []
        barrier = asyncio.Event()

        class WaitingClient:
            async def submit(self, req, stamp):
                arrived.append(req.rid)
                if req.rid == "a":
                    await asyncio.wait_for(barrier.wait(), 1)
                else:
                    barrier.set()
                return stamp

        items = [dict(req=Request(n,n,(1,2)).wire(),at_ns=i*2_000_000) for i,n in enumerate(("a","b"))]
        t=now()+3_000_000
        sent=await inject(WaitingClient(), items, t)
        self.assertEqual(arrived, ["a","b"])
        self.assertEqual(sent, [t,t+2_000_000])

    def test_graph_lies_if_send_lag_hidden(self):
        row={"scheduled_ns":0, "send_ns":800_000_000, "first_ns":850_000_000,
             "finish_ns":910_000_000, "end":{"enqueue_ns":805_000_000,"dispatch_ns":820_000_000}}
        times=metrics(row)
        self.assertEqual((times["scheduled"], times["sent"], times["lag"],times["queue"]), (850,50,800,15))
        row["first_ns"]=None
        self.assertIsNone(metrics(row)["scheduled"])

    def test_empirical_percentile_and_bounds(self):
        self.assertEqual(pct(range(1,21),.95),19)
        self.assertEqual(distribution([1,None,3]),{"n":2,"missing":1,"p50":1,"p95":3,"p99":3})
        self.assertAlmostEqual(zero_bound(14),.192636,places=5)
        self.assertEqual(interval([1,0],draws=100)["mean"],.5)
        self.assertIsNone(interval([1,None],draws=100)["lo"])

    def test_supported_shapes_and_seed(self):
        a=pattern("sustained",20,11,3.4,.7)
        self.assertEqual(a,pattern("sustained",20,11,3.4,.7))
        self.assertNotEqual(a[0],pattern("sustained",20,12,3.4,.7)[0])
        self.assertAlmostEqual(20e9/a[1],3.4*.94,places=6)
        self.assertEqual(pattern("burst",12,11,3.4,.7)[0][:3],[0,800000,700000000])
