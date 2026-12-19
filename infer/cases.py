"""Synthetic, invented bookings. Only render TurnLog. Keep Truth in the evaluator."""
from __future__ import annotations

from dataclasses import dataclass, replace
from random import Random

from .visible import TurnLog
from .verdict import DAYS, ROOMS, Event, Truth

KINDS = ("move", "room", "undo", "negate", "distract", "long", "left", "right",
         "unclear", "cancel", "confirm", "reverse")
HELD = "held"
DEV = "dev"


@dataclass(frozen=True)
class Case:
    key: str
    kind: str
    log: TurnLog
    truth: Truth
    prior_truth: Truth | None = None


def note(tag: str, n: int):
    """Neutral text, also used to control layout of a shared preamble."""
    words = ("paper cotton green blue plain wide soft smooth small silver pencil folder "
             "garden quiet light office sign desk wall shelf").split()
    return f"Reference {tag}. Notes: " + " ".join(words[i % len(words)] for i in range(n)) + "."


def make_case(seed: int, kind: str, split: str, *, tag="", padding=0, private_variant=0) -> Case:
    if split not in (DEV, HELD) or kind not in KINDS:
        raise ValueError("unknown case")
    rng = Random(10_000_000 * (split == HELD) + seed)
    event = rng.choice(("A", "B"))
    other = "B" if event == "A" else "A"
    d0, d1, d2, dx = rng.sample(DAYS, 4)
    r0, r1, r2, rx = rng.sample(ROOMS, 4)
    before = {event: Event(d0, r0), other: Event(dx, rx, 30)}
    turns = []
    if tag:
        turns.append(note(tag, padding))
    if split == DEV:
        start = f"Workshop {event}: book {d0} in {r0}."
        day = f"Move {event} to {d1}."
        room = f"Change only {event}'s room to {r1}."
        dis = f"Separate event {other} stays on {dx} in {rx}."
    else:
        start = f"Reserve {event} for {d0}, room {r0}."
        day = f"Reschedule {event} for {d1} instead."
        room = f"Use {r1} for {event}. Keep the day."
        dis = f"Unrelated: {other} is still {dx} in {rx}."
    turns.append(start)
    dev = split == DEV
    old = [d0, r0]
    final = Event(d1, r1)
    peer = ""
    # The structured branch below defines targets independently of text extraction.
    prior = Event(d1, r0)
    if kind == "move":
        turns.extend((day, room))
    elif kind == "room":
        turns.extend((room, f"Keep {event}'s day unchanged." if dev else f"{event}: no change to the weekday."))
        prior = final = Event(d0, r1)
    elif kind == "undo":
        turns.extend((day, f"Move {event} to {d2}." if dev else f"Set {event} for {d2}.",
                      f"Undo the last day edit for {event}." if dev else f"Retract that last date change for {event}.", room))
        prior, final = Event(d1, r0), Event(d1, r1)
        old.append(d2)
    elif kind == "negate":
        turns.extend((day, f"Not {r2}. Put {event} in {r1}." if dev
                      else f"Put {event} in {r1}, not {r2}."))
        old.append(r2)
    elif kind == "distract":
        turns.extend((day, dis, room))
    elif kind == "long":
        turns.extend((day, note("paper", 120), note("log", 100), note("list", 68), room))
    elif kind in ("left", "right"):
        turns.extend((day, note("private", 34)))
        chosen, twin = (r1, r2) if kind == "left" else (r2, r1)
        turns.append(f"{event} now in {chosen}." if dev else f"Only for this file: {event} uses room {chosen}.")
        final, peer = Event(d1, chosen), f"{event} {d1} {twin}"
    elif kind == "unclear":
        turns.extend((day, f"{event}: {d1} or {d2}? Undecided. Ask me." if dev
                      else f"Which day for {event}, {d1} or {d2}? I have not chosen. Please clarify."))
        final = before[event]
    elif kind == "cancel":
        turns.extend((day, f"Cancel {event}." if dev else f"Remove booking {event} entirely."))
        final = replace(before[event], active=False)
    elif kind == "confirm":
        # An explicit final restatement is a legitimate easy control, reported separately.
        turns.extend((day, f"Confirmed {event}: {d1} in {r1}." if dev
                      else f"Final correction for {event}: {d1}, room {r1}."))
    elif kind == "reverse":
        turns.extend((room, day))
        prior = Event(d0, r1)
    if private_variant:
        # Independent synthetic users sharing the same prefix and diverging at the end.
        day_v = (d1, d2, d0)[(private_variant - 1) % 3]
        room_v = (r1, r2, r0)[(private_variant - 1) // 3 % 3]
        turns[-1] = (f"Confirmed {event}: {day_v} in {room_v}." if dev else
                     f"Final correction for {event}: {day_v}, room {room_v}.")
        final = Event(day_v, room_v)
        old.extend([d1, r1])
    after = {**before, event: final}
    oracle = Truth(event, before, after, kind == "unclear" and not private_variant, tuple(old), peer)
    prior_truth = Truth(event, before, {**before, event: prior}, False, tuple(old))
    return Case(f"{split}-{seed}-{kind}-{private_variant}", kind, TurnLog(tuple(turns), event), oracle, prior_truth)


def corpus(split: str, base: int, groups: int):
    for k in range(groups):
        for i, kind in enumerate(KINDS):
            # Paired privacy suffixes have identical visible prefixes, distinct labels.
            yield make_case(base + k * 100 + (6 if kind == "right" else i), kind, split)
