"""Fault drill restricted to the process created in this context."""
import asyncio
from contextlib import suppress
from pathlib import Path
import sys

from infer.core import Request, now
from infer.engine import engine
from infer.evidence import fresh, read, write, record
from infer.policy import Config
from infer.service import Dispatcher
from infer.transport import Client, listen
from infer.visible import TurnLog


async def drill(root):
    fresh(root)
    sample=read("fixtures/booking.json")[1]
    cfg=Config(**read("fixtures/profiles.json")["native"])
    async with engine(root/"before") as (api,watch,child):
        d=Dispatcher(api,cfg)
        async with listen(d) as port:
            c=Client(port)
            query=Request("inflight","simulated",tuple(sample["request"]["ids"]))
            future=asyncio.create_task(c.submit(query))
            async with asyncio.timeout(3):
                while not d.busy:
                    await asyncio.sleep(.001)
            await asyncio.sleep(.025)
            # Abrupt loss, even if a graceful shutdown would have let the stream finish.
            assert child.poll() is None
            cut=now()
            child.kill()
            await asyncio.to_thread(child.wait)
            result=await future
            record(root/"drill.jsonl",{"cut_ns":cut,"response":result})
            assert result["status"]=="engine_error"
            down=await c.submit(Request("down","simulated",query.ids))
            record(root/"drill.jsonl",{"response":down})
            assert down["status"]=="engine_error"
            print("Interrupted and down",result["status"],down["status"],flush=True)
        assert d.acquired==d.released==2
    async with engine(root/"after") as (api,watch,child):
        d2=Dispatcher(api,cfg)
        async with listen(d2) as port:
            c=Client(port)
            ok=await c.submit(Request("recovered","simulated",query.ids))
            record(root/"drill.jsonl",{"response":ok})
            assert ok["status"]=="ok" and ok["end"]["backend"]["timings"]["cache_n"]==0
            assert ok["text"]=="A Thu R5"
            test=TurnLog(("Workshop A: book Tue in R2.","Move A to Thu.","Change only A's room to R5."),"A")
            for method in ("full","ledger"):
                r=await c.ask("text-"+method,"test",test,method)
                record(root/"drill.jsonl",{"response":r})
                assert r["status"]=="ok" and r["end"]["build"]["method"]==method
                print(method,r["text"],"expected A Thu R5",flush=True)
            print("Recovered",ok["text"],"native requested",ok["end"]["slot_request"],flush=True)
        assert d2.acquired==d2.released==3
    write(root/"complete.json",{"leases_before":[d.acquired,d.released],"leases_after":[d2.acquired,d2.released],
                               "restart":"operator restarts wrapper and engine. No automatic replay."})


if __name__=="__main__":
    asyncio.run(drill(Path(sys.argv[1])))
