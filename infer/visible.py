"""Boundary passed to all context builders. No expected answer."""
from dataclasses import dataclass


@dataclass(frozen=True)
class TurnLog:
    turns: tuple[str, ...]
    focus: str

    @property
    def query(self):
        return f"Final booking for {self.focus}?"
