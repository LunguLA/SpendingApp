"""The counted transactions with what earlier steps found about them, for steps that need many columns.

Rows come in transaction id order, which is file order: the order v0 keeps its rows in.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class Tx:
    id: int
    legacy_id: str
    type: str
    currency: str
    started: datetime
    completed: datetime | None
    flow: str
    category: str
    merchant: str | None
    person: str | None
    place: str | None
    amount_eur: float
    net_eur: float
    home: str | None  # from the row's life period, once `periods` ran
    trip_id: str | None  # the detected trip, once `trips` ran

    @property
    def sday(self) -> date:
        """The day the payment started: v0 groups trips, periods and matches by it."""
        return self.started.date()

    @property
    def cost_eur(self) -> float:
        return -self.net_eur  # positive = money out


def counted(conn: sqlite3.Connection) -> list[Tx]:
    rows = conn.execute(
        "SELECT t.id, t.legacy_id, t.type, t.currency, t.started_at, t.completed_at, k.flow, k.category,"
        " k.merchant, k.person, k.place, c.amount_eur, c.net_eur, p.home, tm.trip_id"
        " FROM transactions t"
        " JOIN classifications k ON k.transaction_id = t.id"
        " JOIN conversions c ON c.transaction_id = t.id"
        " LEFT JOIN period_members pm ON pm.transaction_id = t.id LEFT JOIN periods p ON p.id = pm.period_id"
        " LEFT JOIN trip_members tm ON tm.transaction_id = t.id"
        " WHERE t.excluded_reason IS NULL ORDER BY t.id"
    ).fetchall()
    out = []
    for tid, lid, typ, cur, s, c, flow, cat, mer, per, place, amt, net, home, trip in rows:
        completed = datetime.fromisoformat(c) if c else None
        out.append(Tx(tid, lid, typ, cur, datetime.fromisoformat(s), completed, flow, cat, mer, per, place, amt, net,
                      home, trip))  # fmt: skip
    return out
