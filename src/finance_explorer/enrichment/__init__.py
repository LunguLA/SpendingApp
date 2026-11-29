"""Enrichment steps and the runner behind ``finex rebuild`` (ENR-12, DAT-04).

Steps run in dependency order. ``rebuild(conn, rules, only=NAME)`` runs that step and every step
that depends on it, directly or not, because their inputs change; the steps it depends on are
left as they are. A rebuild is one transaction: if a step fails, the ledger is unchanged.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from finance_explorer.enrichment.base import Rules, Step, StepError
from finance_explorer.enrichment.classify import Classify
from finance_explorer.enrichment.deposits import Deposits
from finance_explorer.enrichment.exchanges import Exchanges
from finance_explorer.enrichment.housing import Housing
from finance_explorer.enrichment.normalise import Normalise
from finance_explorer.enrichment.periods import Periods
from finance_explorer.enrichment.recurring import Recurring
from finance_explorer.enrichment.reimbursements import Reimbursements
from finance_explorer.enrichment.tags import Tags
from finance_explorer.enrichment.trips import Trips

STEPS: list[Step] = [
    Normalise(),
    Exchanges(),
    Classify(),
    Periods(),
    Trips(),
    Housing(),
    Reimbursements(),
    Deposits(),
    Recurring(),
    Tags(),
]


def ordered(steps: Sequence[Step]) -> list[Step]:
    """Steps in dependency order (stable: ties keep the listed order). Raises on a cycle or unknown name."""
    by_name = {s.name: s for s in steps}
    if len(by_name) != len(steps):
        raise StepError("two steps have the same name")
    for s in steps:
        missing = [d for d in s.depends_on if d not in by_name]
        if missing:
            raise StepError(f"step {s.name!r} depends on unknown step(s) {missing}")
    done: list[Step] = []
    placed: set[str] = set()
    while len(done) < len(steps):
        ready = [s for s in steps if s.name not in placed and all(d in placed for d in s.depends_on)]
        if not ready:
            stuck = sorted(s.name for s in steps if s.name not in placed)
            raise StepError(f"steps depend on each other in a cycle: {stuck}")
        done.append(ready[0])
        placed.add(ready[0].name)
    return done


def plan(steps: Sequence[Step], only: str | None = None) -> list[Step]:
    """The steps a rebuild runs: all of them, or ``only`` and everything downstream of it."""
    order = ordered(steps)
    if only is None:
        return order
    if only not in {s.name for s in order}:
        raise StepError(f"no step called {only!r}; steps: {[s.name for s in order]}")
    chosen = {only}
    for s in order:  # dependency order, so one pass collects every descendant
        if any(d in chosen for d in s.depends_on):
            chosen.add(s.name)
    return [s for s in order if s.name in chosen]


@dataclass(frozen=True)
class StepRun:
    name: str
    summary: str


def rebuild(
    conn: sqlite3.Connection, rules: Rules, only: str | None = None, steps: Sequence[Step] | None = None
) -> list[StepRun]:
    todo = plan(STEPS if steps is None else steps, only)
    runs = []
    with conn:  # one transaction for the whole rebuild
        for step in todo:
            runs.append(StepRun(step.name, step.run(conn, rules)))
    return runs


__all__ = ["STEPS", "Rules", "Step", "StepError", "StepRun", "ordered", "plan", "rebuild"]
