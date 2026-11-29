"""``finex check``: the data-check report (DAT-08). Read-only.

Rows read per account, rows left out by reason, exchange pairs and unpaired legs, and the
balance reconciliation of every account: the sum of all completed movements (amount - fee,
excluded rows included, exact duplicates not) must equal the last balance the bank reported.
v0 reconciled only the Current accounts; here every account is checked.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from finance_explorer.analytics import all_rows, checks
from finance_explorer.analytics.frame import ledger_frame, pairs_frame
from finance_explorer.enrichment.normalise import DUPLICATE

TOLERANCE = 0.01


@dataclass(frozen=True)
class Balance:
    account: str
    recomputed: float
    reported: float | None
    as_of: str | None

    @property
    def ok(self) -> bool:
        return self.reported is not None and abs(self.recomputed - self.reported) < TOLERANCE


def account_balances(conn: sqlite3.Connection) -> list[Balance]:
    df = all_rows(conn)
    df = df[(df.excluded_reason.fillna("") != DUPLICATE) & (df.State == "COMPLETED")]
    out = []
    for account, g in df.groupby("account"):
        g = g.sort_values(["completed", "started"])
        recomputed = round(float((g.Amount - g.Fee).sum()), 2)
        with_balance = g.dropna(subset=["Balance"])
        if len(with_balance):
            last = with_balance.iloc[-1]
            out.append(Balance(str(account), recomputed, round(float(last.Balance), 2), f"{last.completed:%Y-%m-%d}"))
        else:
            out.append(Balance(str(account), recomputed, None, None))
    return out


def data_check(conn: sqlite3.Connection, rules: Mapping[str, Any]) -> tuple[list[str], bool]:
    """The report as lines, and whether every balance reconciles."""
    before = conn.total_changes
    c = checks(conn, rules, ledger_frame(conn), len(pairs_frame(conn)))
    balances = account_balances(conn)
    imports = conn.execute("SELECT count(*) FROM imports").fetchone()[0]
    unrecognised = conn.execute("SELECT count(*) FROM ledger WHERE category = 'Unrecognised'").fetchone()[0]

    lines = [f"Read {c['input_rows']} rows from {imports} import(s) -> kept {c['kept_rows']} for analysis"]
    lines += [f"  {account}: {n} rows" for account, n in c["input_by_currency_product"].items()]
    lines += [f"  excluded: {reason}: {n}" for reason, n in c["exclusions"].items()]
    lines.append(f"Exchange pairs: {c['exchange_pairs']}  (unpaired legs: {len(c['exchange_unpaired'])})")
    for u in c["exchange_unpaired"]:
        lines.append(f"  unpaired: {u['date']} {u['currency']} {u['amount']} {u['description']}")
    for b in balances:
        if b.reported is None:
            lines.append(f"Balance check {b.account}: recomputed {b.recomputed}, but the bank reported no balance")
        else:
            lines.append(f"Balance check {b.account}: recomputed {b.recomputed} vs reported {b.reported} "
                         f"on {b.as_of} -> {'OK' if b.ok else 'MISMATCH'}")  # fmt: skip
    lines.append(f"Rows with an unrecognised merchant, to label: {unrecognised}")
    assert conn.total_changes == before, "the data check must not write to the ledger"
    return lines, all(b.ok for b in balances)
