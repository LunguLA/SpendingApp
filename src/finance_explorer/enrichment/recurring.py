"""``recurring``: recurring payments and subscriptions per merchant, across currencies (ENR-11).

Port of v0 ``recurring_view``. Expenses are grouped by merchant name, whatever the currency.
A group is recurring when it spans at least 3 months and either it is monthly (median gap of
20-40 days) and steady (standard deviation under 25% of the median cost), or its category is a
subscription, utility or rent. It is active if the last payment is within 45 days of the
ledger's last completed date.
"""

from __future__ import annotations

import sqlite3
import statistics
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from itertools import pairwise

from finance_explorer.enrichment.base import Rules, Step
from finance_explorer.enrichment.frame import Tx, counted

ALWAYS = ("Subscriptions", "Utilities", "Housing – rent")


@dataclass
class Found:
    merchant: str
    category: str
    payments: int
    months: int
    first_date: str
    last_date: str
    typical_eur: float
    total_eur: float
    active: int
    currencies: str
    members: list[int] = field(default_factory=list)


def r2(x: float) -> float:
    return round(float(x), 2)


def month(r: Tx) -> str:
    return f"{r.completed:%Y-%m}" if r.completed else "NaT"


class Recurring(Step):
    name = "recurring"
    depends_on = ("classify", "exchanges")
    outputs = ("recurring", "recurring_members")

    def run(self, conn: sqlite3.Connection, rules: Rules) -> str:
        conn.execute("DELETE FROM recurring_members")
        conn.execute("DELETE FROM recurring")
        rows = counted(conn)
        ends = [r.completed for r in rows if r.completed]
        if not ends:
            return "no completed rows"
        end = max(ends)
        groups: dict[str, list[Tx]] = defaultdict(list)
        for r in rows:
            if r.flow == "expense" and r.merchant is not None:
                groups[r.merchant].append(r)

        found: list[Found] = []
        for merchant in sorted(groups):
            g = groups[merchant]
            months = len({month(r) for r in g})
            if months < 3:
                continue
            dated = sorted(((r.completed, r) for r in g if r.completed), key=lambda x: (x[0], x[1].id))
            times: list[datetime] = [t for t, _ in dated]
            if not times:
                continue
            gaps = [(b - a).days for a, b in pairwise(times)]
            monthly = bool(gaps) and 20 <= statistics.median(gaps) <= 40
            costs = [r.cost_eur for r in g]
            steady = len(costs) > 1 and statistics.stdev(costs) / max(statistics.median(costs), 0.01) < 0.25
            category = dated[0][1].category
            if not ((monthly and steady) or category in ALWAYS):
                continue
            found.append(Found(
                merchant, category, len(g), months, f"{times[0]:%Y-%m-%d}", f"{times[-1]:%Y-%m-%d}",
                r2(statistics.median(costs)), r2(sum(costs)), int((end - times[-1]).days <= 45),
                "/".join(sorted({r.currency for r in g})), [r.id for r in g],
            ))  # fmt: skip
        found.sort(key=lambda x: (-x.active, -x.total_eur))
        for f in found:
            values = asdict(f)
            members = values.pop("members")
            rid = conn.execute(
                "INSERT INTO recurring (merchant, category, payments, months, first_date, last_date, typical_eur,"
                " total_eur, active, currencies) VALUES (:merchant, :category, :payments, :months, :first_date,"
                " :last_date, :typical_eur, :total_eur, :active, :currencies)",
                values,
            ).lastrowid
            conn.executemany(
                "INSERT INTO recurring_members (transaction_id, recurring_id) VALUES (?, ?)",
                [(m, rid) for m in members],
            )
        active = sum(f.active for f in found)
        return f"{len(found)} recurring payments ({active} active)"
