"""Recorded pieces through the real transport. Timing is deliberately not benchmarked."""
import asyncio
from dataclasses import replace

from .core import Request, digest, prefix
from .evidence import read
from .policy import Config, Ready, choose
from .replay import Replay
from .service import Dispatcher
from .transport import Client, listen
from .verdict import Event, Truth, judge


def hand():
    q = Ready(Request("q", "first", (1,) * 11 + (2,) * 14), 0)
    w = Ready(Request("sibling", "next", (1,) * 91 + (3,)), 1)
    slots = {0: (1,) * 91, 1: ()}
    for weight in (0, 11 / 80, 0.2):
        cfg = Config("protect", weight=weight, intercept=0, slope=1)
        d = choose(cfg, [q, w], slots, 2)[0]
        print(f"lambda {weight:g}  scores {[round(x[4],2) for x in d.alternatives]}  S{d.slot+1}")
    assert d.slot == 1
    changed = choose(cfg, [q], slots, 3)[0]
    assert changed.slot == 0
    print("sibling cancelled  S1")


async def demo(paced=False):
    data = read("fixtures/booking.json")
    for x in data:
        if digest(x["request"]["ids"]) != x["sha"]:
            raise ValueError("fixture changed")
    before = {"A": Event("Tue","R2"), "B": Event("Wed","R8",50)}
    truth = Truth("A",before,{**before,"A":Event("Thu","R5")},old=("Tue","R2"))
    d = Dispatcher(Replay(data, paced=paced), Config("native"))
    print("OFFLINE REPLAY | recorded text and token IDs | no live timing claim")
    print("Tue R2 -> Thu -> room R5. Target",truth.answer())
    async with listen(d) as port:
        c = Client(port)
        requests = [Request.parse(x["request"]) for x in data]
        for k,req in enumerate(requests):
            result = await c.submit(req)
            decision = judge(truth,result["text"],status=result["status"])
            assert decision["ok"] == bool(k) and result["status"] == "ok"
            print(data[k]["name"],result["text"],decision["flags"] or "correct")
            if k == 0:
                duplicate = await c.submit(req)
                assert duplicate["status"] == "duplicate"
                print("repeat ID rejected. Recover with a fresh ID and the second recorded prompt.")
        print("shared prompt tokens",prefix(requests[0].ids, requests[1].ids))
    print("leases acquired / released",d.acquired,d.released)
    hand()
    return d.acquired,d.released
