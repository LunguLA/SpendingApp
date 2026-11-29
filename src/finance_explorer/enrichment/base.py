"""The enrichment-step interface (ENR-12).

A step reads the ledger and the rules, and writes only its own outputs: it first deletes what it
wrote last time, then writes it again. Running a step twice gives the same result, and a step
never changes another step's rows. Steps do not commit; the runner wraps a rebuild in one
transaction.
"""

from __future__ import annotations

import re
import sqlite3
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from functools import lru_cache
from typing import Any, ClassVar

Rules = Mapping[str, Any]


class StepError(RuntimeError):
    """A step cannot run: missing input, bad rules, or data it does not understand."""


class Step(ABC):
    name: ClassVar[str]
    depends_on: ClassVar[tuple[str, ...]] = ()
    outputs: ClassVar[tuple[str, ...]]  # the tables (or table rows) it owns, for documentation and checks

    @abstractmethod
    def run(self, conn: sqlite3.Connection, rules: Rules) -> str:
        """Delete and rewrite this step's outputs. Returns a one-line summary for the console."""


@lru_cache(maxsize=4096)
def _compiled(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


def rx(pattern: str, text: str | None) -> bool:
    """v0 ``rx``: case-insensitive regex search; an empty text never matches a non-empty pattern."""
    return _compiled(pattern).search(text or "") is not None


def first_match(patterns: Iterable[str], text: str | None) -> str | None:
    """The first pattern that matches, or None."""
    return next((p for p in patterns if rx(p, text)), None)
