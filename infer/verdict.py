"""Private labels and evaluation, separate from the dispatcher and prompt builders."""
from dataclasses import dataclass, replace
import re

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri")
ROOMS = tuple(f"R{i}" for i in range(1, 9))


@dataclass(frozen=True)
class Event:
    day: str
    room: str
    duration: int = 45
    active: bool = True


@dataclass(frozen=True)
class Truth:
    target: str
    before: dict[str, Event]
    after: dict[str, Event]
    clarify: bool = False
    old: tuple[str, ...] = ()
    peer: str = ""

    def answer(self):
        e = self.after[self.target]
        if self.clarify:
            return "ASK"
        return f"{self.target} {e.day} {e.room}" if e.active else f"DROP {self.target}"


def execute(board: dict[str, Event], text: str):
    """Apply exactly one model command to a copy. Illegal commands never mutate."""
    out = board.copy()
    if text == "ASK":
        return out
    if re.fullmatch(r"DROP [AB]", text):
        key = text[-1]
        out[key] = replace(out[key], active=False)
    elif re.fullmatch(r"[AB] (Mon|Tue|Wed|Thu|Fri) R[1-8]", text):
        key, day, room = text.split()
        out[key] = replace(out[key], day=day, room=room, active=True)
    else:
        raise ValueError("invalid action")
    return out


def judge(truth: Truth, text: str, *, clipped=False, status="ok") -> dict:
    """Hardware failure, ambiguity and stale fields are distinct, overlapping flags."""
    text = text.strip()
    issues = set()
    if clipped:
        issues.add("clipping")
    if status != "ok":
        issues.add("unresolved")
    if not text:
        issues.update(("omission", "unresolved"))
    if re.search(r"\b(refuse|cannot|sorry|unable)\b", text, flags=re.I):
        issues.update(("refusal", "unresolved"))
    try:
        got = execute(truth.before, text)
    except ValueError:
        got = truth.before
        issues.update(("incorrect_action", "unresolved"))
        if len(text.split()) < 3:
            issues.add("omission")
    if truth.clarify and text != "ASK":
        issues.update(("missed_clarification", "unresolved"))
    if not truth.after[truth.target].active and text.startswith(truth.target + " "):
        issues.add("stale")
    if text == "ASK" and not truth.clarify:
        issues.update(("unresolved", "omission"))
    if (text == "ASK") != truth.clarify or got != truth.after or text != truth.answer():
        issues.add("incorrect_action")
    if any(got[k] != v for k, v in truth.before.items() if k != truth.target):
        issues.add("collateral")
    if text == truth.peer and text and text != truth.answer():
        issues.add("cross_session_match")
    if text != truth.answer() and text.startswith(truth.target + " "):
        goal = truth.after[truth.target]
        if any(v in truth.old and v not in (goal.day, goal.room) for v in text.split()[1:]):
            issues.add("stale")
    return {"ok": not issues, "expected": truth.answer(), "flags": sorted(issues)}
