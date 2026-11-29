"""``periods``: copy the life periods from the rules and give each counted row its period (v0 ``assign_periods``).

A row belongs to a period when its Started Date falls between start and end, both included.
If periods overlap, the one listed later in the rules wins, as in v0.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from finance_explorer.enrichment.base import Rules, Step, StepError


class Periods(Step):
    name = "periods"
    depends_on = ("normalise",)
    outputs = ("periods", "period_members")

    def run(self, conn: sqlite3.Connection, rules: Rules) -> str:
        conn.execute("DELETE FROM period_members")
        conn.execute("DELETE FROM periods")
        spans: list[tuple[int, date, date]] = []
        for p in rules.get("periods", []):
            try:
                start, end = date.fromisoformat(p["start"]), date.fromisoformat(p["end"])
                name = p["name"]
            except (KeyError, TypeError, ValueError) as exc:
                raise StepError(f"rules: a period needs name, start and end dates: {p!r} ({exc})") from exc
            pid = conn.execute(
                "INSERT INTO periods (name, start_date, end_date, home) VALUES (?, ?, ?, ?)",
                (name, start.isoformat(), end.isoformat(), p.get("home")),
            ).lastrowid
            assert pid is not None
            spans.append((pid, start, end))

        members = []
        for tid, started in conn.execute("SELECT id, started_at FROM transactions WHERE excluded_reason IS NULL"):
            day = date.fromisoformat(started[:10])
            pid = next((pid for pid, start, end in reversed(spans) if start <= day <= end), None)
            if pid is not None:
                members.append((tid, pid))
        conn.executemany("INSERT INTO period_members (transaction_id, period_id) VALUES (?, ?)", members)
        return f"{len(spans)} periods, {len(members)} rows placed"
