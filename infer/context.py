"""Context builders see chronological text and a question, never the hidden task."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import re
from typing import Protocol

from .core import CTX, DECODE, IDs, digest, now
from .visible import TurnLog

METHODS = ("full", "summary", "recent", "ledger", "flat")
BUDGET = 32  # extra prompt tokens over the rendered question and framing
SYSTEM = "Choose the action. ASK for an unresolved choice. DROP plus event for a cancellation. Typically update: output the event and its latest weekday and room, in that order. Later edits take precedence."
DAY = re.compile(r"\b(Mon|Tue|Wed|Thu|Fri)\b")
ROOM = re.compile(r"\bR[1-8]\b")
KEY = re.compile(r"\b[AB]\b")


class Tokenizer(Protocol):
    async def render(self, system: str, user: str) -> str: ...
    async def tokens(self, text: str, special: bool = False) -> IDs: ...


@dataclass(frozen=True)
class Version:
    turn: int
    value: str


class Ledger:
    """A small, fallible extractor. Retain up to three versions per field."""
    def __init__(self, versioned=True):
        self.versioned = versioned
        self.fields: dict[tuple[str, str], list[Version]] = defaultdict(list)
        self.skipped = 0

    def add(self, i, key, field, value):
        versions = self.fields[key, field]
        versions.append(Version(i, value))
        del versions[:-(3 if self.versioned else 1)]

    def observe(self, turn: int, text: str):
        event = KEY.search(text)
        if not event:
            return
        key = event[0]
        if re.search(r"\b(undo|retract)\b", text, re.I):
            field = "room" if "room" in text.lower() else "day"
            versions = self.fields[key, field]
            if versions:
                versions.pop()
            if not versions:
                self.skipped += 1
            return
        if re.search(r"\b(cancel|remove)\b", text, re.I):
            self.add(turn, key, "status", "cancelled")
            return
        if re.search(r"\b(or|undecided|clarify)\b", text, re.I):
            self.add(turn, key, "status", "ask")
            return
        # Intentionally limited. Does not handle arbitrary negation or co-reference.
        filtered = re.sub(r"\bnot\s+(?:R[1-8]|Mon|Tue|Wed|Thu|Fri)\b", "", text, flags=re.I)
        for field, pattern in (("day", DAY), ("room", ROOM)):
            values = pattern.findall(filtered)
            if values:
                self.add(turn, key, field, values[-1])

    def read(self, key):
        return {name: versions[-1].value for (event, name), versions in self.fields.items()
                if event == key and versions}

    def serialize(self, focus):
        values = []
        for name in ("day", "room", "status"):
            versions = self.fields.get((focus, name))
            if versions:
                last = versions[-1]
                values.append(f"{last.value}@{last.turn}" if self.versioned else last.value)
        return f"{focus}: " + " ".join(values) + "." if values else ""


def recap(text: str) -> str:
    """Ordinary extractive running digest. Drop neutral prose, keep salient clauses."""
    if not KEY.search(text):
        return ""
    words = re.sub(r"\b(Workshop|Separate|event|book|only|the|in|for|to|on|room|booking|instead)\b", "", text, flags=re.I)
    return " ".join(words.split())


@dataclass(frozen=True)
class Built:
    ids: IDs
    prompt: str
    info: dict


async def compose(server: Tokenizer, log: TurnLog, method: str, budget=BUDGET) -> Built:
    """Rebuild from visible turns on every call. Count tokenizer round trips too."""
    if method not in METHODS or not log.turns or log.focus not in ("A", "B"):
        raise ValueError("unknown method or missing turns")
    start = now()
    work = {"tokenize_calls": 0, "tokenized": 0}
    async def tokenize(text):
        ids = await server.tokens(text)
        work["tokenize_calls"] += 1
        work["tokenized"] += len(ids)
        return ids

    async def formatted(lines):
        text = await server.render(SYSTEM, "\n".join([*lines, log.query]))
        return text, await tokenize(text)

    lines = list(log.turns)
    info = {"method": method, "budget": None, "dropped": 0, "history": "",
            "record": None, "extractor_misses": None}
    if method != "full":
        _, base_ids = await formatted([])
        cap = len(base_ids) + budget
        info.update(budget=budget, cap=cap)
        current = lines[-1]
        prior = []
        extractor = Ledger(method == "ledger") if method in ("ledger", "flat") else None
        for i, turn in enumerate(lines[:-1], 1):
            if extractor:
                extractor.observe(i, turn)
            item = turn if method == "recent" else recap(turn)
            if item:
                prior.append(item)
                # Bounded running state. The final token check also covers BPE boundaries.
                while prior and len(await tokenize("\n".join(prior))) > budget:
                    prior.pop(0)
        record = extractor.serialize(log.focus) if extractor else ""
        required = [current]
        if record:
            required.insert(0, record)
        history = []
        # Preserve the entire last instruction. Long neutral notes may be omitted.
        if len((await formatted(required))[1]) > cap and record:
            required = [current]
            info["record_overflow"] = True
        if len((await formatted(required))[1]) > cap:
            if not current.startswith("Reference "):
                raise ValueError("latest instruction exceeds history cap")
            required = []
            info["neutral_omitted"] = True
        for candidate in reversed(prior):
            if len((await formatted([candidate, *history, *required]))[1]) > cap:
                break
            history.insert(0, candidate)
        lines = history + required
        info["history"] = "\n".join(history + ([record] if record and record in required else []))
        info["dropped"] = len(log.turns) - len(history) - int(current in required)
        if extractor:
            info.update(record=extractor.read(log.focus), extractor_misses=extractor.skipped)
    prompt, ids = await formatted(lines)
    if len(ids) + DECODE > CTX or len(ids) > info.get("cap", CTX):
        raise ValueError("no headroom")
    info.update(**work, n=len(ids), sha=digest(ids), elapsed_ns=now() - start)
    return Built(ids, prompt, info)
