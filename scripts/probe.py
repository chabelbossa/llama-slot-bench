"""Verify controls before interpreting any speed change."""
import asyncio
from pathlib import Path
import statistics
import sys

from infer.core import Request, CTX, now, compact, digest, prefix
from infer.engine import engine, Settings

PROMPT = "Return the current booking. Use the latest day and room, event first."


async def probe(directory, ram):
    out = directory / f"ram{ram}"
    rows = []
    async with engine(out, Settings(ram=ram, verbose=5)) as (server, watch, proc):
        props = await server.api("/props")
        (out / "template.jinja").write_text(props["chat_template"])
        slots = [(), ()]

        async def build(alias, count, day, suffix=""):
            prompt = await server.render(PROMPT, alias + " note" * count + "\nA " + day + " R5." + suffix)
            ids = await server.tokens(prompt)
            assert ids == await server.tokens(prompt, True)
            return ids, prompt

        a0, b0 = await build("First", 0, "Tue"), await build("First", 0, "Thu")
        pad = 80 - prefix(a0[0], b0[0])
        a, b = await build("First", pad, "Tue"), await build("First", pad, "Thu")
        assert prefix(a[0], b[0]) == 80
        more = await build("First", pad, "Thu", "\nMove only room to R4.")
        edit = await build("Second", pad, "Thu", "\nMove only room to R4.")
        other = await build("Separate", 20, "Fri")
        bank = await build("Reserve", 235, "Wed")
        alt = await build("Reserve", 235, "Mon")

        async def go(label, pair, slot):
            ids, prompt = pair
            req = Request(label, "s" + str(slot), ids)
            previous = list(slots)
            events = []

            async def emit(r):
                events.append(r)
            dispatch = now()
            result = await server.stream(req, slot, emit)
            end = now()
            actual = result["slot"]
            slots[actual] = ids
            first = next(x["backend_ns"] for x in events if x["kind"] == "visible")
            row = {"label": label, "req": req.wire(), "prompt": prompt, "sha": digest(ids),
                   "template_sha": digest(props["chat_template"]), "bos_added": False,
                   "requested_slot": slot, "n": len(ids), "room_left": CTX - len(ids),
                   "after_reserve": CTX - len(ids) - req.limit, "slot_lcp": prefix(previous[actual], ids),
                   "all_lcp": [prefix(prev, ids) for prev in previous], "dispatch_ns": dispatch,
                   "first_ns": first, "finish_ns": end, "ttft_ms": (first - dispatch) / 1e6,
                   "events": events, **result}
            rows.append(row)
            with (out / "probe.jsonl").open("ab") as f:
                f.write(compact(row) + b"\n")
            print(ram, label, slot, actual, len(ids), row["slot_lcp"], result["timings"]["cache_n"],
                  result["timings"]["prompt_n"], round(row["ttft_ms"], 2), flush=True)
            watch.check()
            return row

        if not ram:
            cold = await go("cold", a, 1)
            warm = await go("difference81", b, 1)
            identical = await go("identical", b, 1)
            append = await go("append", more, 1)
            early = await go("early_rewrite", edit, 1)
            left, right = await asyncio.gather(go("concurrent0", other, 0), go("concurrent1", edit, 1))
            await go("evict", other, 1)
            evicted = await go("return", edit, 1)
            assert cold["timings"]["cache_n"] == 0
            assert warm["timings"]["cache_n"] == 80
            assert identical["timings"]["prompt_n"] == 1
            assert early["timings"]["cache_n"] < append["timings"]["cache_n"]
            assert max(left["dispatch_ns"], right["dispatch_ns"]) < min(left["finish_ns"], right["finish_ns"])
            assert evicted["timings"]["cache_n"] == evicted["slot_lcp"]
            await server.erase()
            slots[:] = [(), ()]
            await go("native0", other, -1)
            await go("native1", edit, -1)
        else:
            await go("fill", other, 0)
        # Compare a RAM round trip to a resident continuation on the same prompt.
        times = {"resident": [], "back": []}
        for i in range(4):
            await go(f"bank{i}", bank, 1)
            r = await go(f"resident{i}", alt, 1)
            await go(f"replace{i}", other, 1)
            t = await go(f"back{i}", bank, 1)
            assert t["timings"]["cache_n"] > t["slot_lcp"] if ram else t["timings"]["cache_n"] == t["slot_lcp"]
            times["resident"].append(r["ttft_ms"])
            times["back"].append(t["ttft_ms"])
        (out / "timing.json").write_bytes(compact({k: statistics.median(v) for k, v in times.items()}))
        print(watch.stats(), flush=True)


async def main(out):
    for ram in (0, 24):
        await probe(out, ram)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
