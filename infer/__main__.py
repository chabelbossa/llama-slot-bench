"""Local CLI. Defaults are private and use no model."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import tempfile
import uuid

from .context import METHODS
from .core import HOST, Request, compact
from .demo import demo
from .evidence import read
from .policy import Config, MODES
from .replay import Replay
from .service import Dispatcher
from .transport import Client, listen
from .visible import TurnLog


async def serve(args):
    cfg = Config(**read("fixtures/profiles.json")[args.policy])
    if args.backend == "replay":
        local = Replay(read("fixtures/booking.json"), paced=args.paced)
        async with listen(Dispatcher(local, cfg), args.port) as port:
            print(f"Recorded replies only. {HOST} port {port}", flush=True)
            await asyncio.Event().wait()
    else:
        from .engine import Settings, engine

        parent = Path("runs/manual")
        parent.mkdir(parents=True, exist_ok=True)
        out = (
            Path(tempfile.mkdtemp(dir=parent, prefix="session-"))
            .resolve()
            .relative_to(Path.cwd())
        )
        settings = Settings(
            ram=cfg.ram, similarity=cfg.similarity, cache=cfg.mode != "off"
        )
        async with engine(out, settings) as (local, watch, child):
            async with listen(Dispatcher(local, cfg), args.port) as port:
                print(
                    f"Live synthetic sandbox. {HOST} port {port}. {args.policy}. Logs in {out}.",
                    flush=True,
                )
                while child.poll() is None:
                    await asyncio.sleep(0.5)
                    watch.sample(child.pid, False)
                    if len(watch.records) % 24 < 4:
                        await asyncio.to_thread(watch.sample, child.pid)
                    watch.check()
                watch.check()
                raise RuntimeError(
                    "engine exited. Restart the service with the native profile."
                )


async def stream(args):
    rid = args.rid or uuid.uuid4().hex
    if args.fixture is not None:
        data = read("fixtures/booking.json")[args.fixture]["request"]
        payload = {**data, "rid": rid, "session": args.session}
    else:
        turns = args.turn or [
            "Workshop A: book Tue in R2.",
            "Move A to Thu.",
            "Change only A's room to R5.",
        ]
        payload = {
            "rid": rid,
            "session": args.session,
            "turns": turns,
            "method": args.method,
            "focus": args.focus,
        }
    async with asyncio.timeout(25):
        reader, writer = await asyncio.open_connection(HOST, args.port)
        try:
            writer.write(compact(payload) + b"\n")
            await writer.drain()
            import json

            while True:
                raw = await reader.readline()
                if not raw:
                    raise RuntimeError("closed before terminal frame")
                frame = json.loads(raw)
                if frame.get("rid", rid) != rid:
                    raise RuntimeError("unexpected response ID")
                if frame["type"] == "end":
                    print(f"\n{rid}  {frame['status']}  |  proposed action only")
                    if args.detail:
                        print(json.dumps(frame, indent=2))
                    if frame["status"] != "ok":
                        raise SystemExit(1)
                    return
                if frame.get("kind") == "visible":
                    print(frame["text"], end="", flush=True)
        finally:
            writer.close()
            await writer.wait_closed()


def main():
    p = argparse.ArgumentParser(
        description="Two-slot local inference lab. Synthetic data only."
    )
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("demo").add_argument("--paced", action="store_true")
    srv = sub.add_parser("serve")
    srv.add_argument("--backend", choices=["live", "replay"], default="replay")
    srv.add_argument("--policy", choices=[*MODES, "zero_tuned"], default="native")
    srv.add_argument("--paced", action="store_true")
    ask = sub.add_parser("ask")
    for which in (srv, ask):
        which.add_argument("--port", type=int, default=18771)
    ask.add_argument("--rid")
    ask.add_argument("--session", default="desk")
    ask.add_argument("--turn", action="append")
    ask.add_argument("--focus", choices=["A", "B"], default="A")
    ask.add_argument("--method", choices=METHODS, default="full")
    ask.add_argument("--fixture", type=int, choices=[0, 1])
    ask.add_argument("--detail", action="store_true")
    args = p.parse_args()
    try:
        if args.command == "serve":
            asyncio.run(serve(args))
        elif args.command == "ask":
            asyncio.run(stream(args))
        else:
            asyncio.run(demo(args.paced))
    except KeyboardInterrupt:
        print("Local service stopped.")


if __name__ == "__main__":
    main()
