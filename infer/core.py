"""Data shared by the client and the scheduler. No labels or targets live here."""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Sequence

HOST = "127.0.0.1"
CTX = 1024
DECODE = 12
SLOTS = 2
SEED = 1781
IDs = tuple[int, ...]


def now() -> int:
    return time.monotonic_ns()


def compact(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def digest(value) -> str:
    return hashlib.sha256(compact(value)).hexdigest()


def prefix(a: Sequence[int], b: Sequence[int]) -> int:
    """Length of the longest equal initial segment, including special tokens."""
    for i, (left, right) in enumerate(zip(a, b)):
        if left != right:
            return i
    return min(len(a), len(b))


@dataclass(frozen=True)
class Request:
    rid: str
    session: str
    ids: IDs
    limit: int = DECODE

    def __post_init__(self):
        import re
        for value in (self.rid, self.session):
            if not isinstance(value, str) or not re.fullmatch("[a-zA-Z0-9._-]{1,64}", value):
                raise ValueError("invalid identifier")
        if type(self.limit) is not int or not 1 <= self.limit <= DECODE:
            raise ValueError("decode budget")
        if not isinstance(self.ids, tuple) or not self.ids or any(type(v) is not int or v < 0 or v >= 151936 for v in self.ids):
            raise ValueError("invalid token list")
        if len(self.ids) + self.limit > CTX:
            raise ValueError("context and decode space")

    def wire(self) -> dict:
        return {"rid": self.rid, "session": self.session, "ids": list(self.ids), "limit": self.limit}

    @classmethod
    def parse(cls, data) -> Request:
        if not isinstance(data, dict) or set(data) != {"rid", "session", "ids", "limit"} or not isinstance(data["ids"], list):
            raise ValueError("request schema")
        return cls(data["rid"], data["session"], tuple(data["ids"]), data["limit"])
