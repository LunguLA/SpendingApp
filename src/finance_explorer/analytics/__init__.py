"""Analytics: everything the report shows, computed from the ledger database. Never writes.

``report_data(conn, rules)`` returns the same dictionary v0's ``build()`` + ``main()`` hand to the
HTML template: the analysis, the data checks, and the ledger table.
"""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Mapping
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from finance_explorer.analytics.frame import ledger_frame, pairs_frame, recurring_list, trips_frame
from finance_explorer.analytics.views import analyse, ledger_for_html, r2
from finance_explorer.enrichment.base import first_match
from finance_explorer.enrichment.exchanges import find_pairs
from finance_explorer.enrichment.normalise import BEFORE_MOVE, DUPLICATE

LEDGER_COLS = ["id", "date", "when", "cur", "flow", "category", "merchant", "person", "description", "context",
               "trip", "amount", "fee", "net_eur", "reimbursed", "net_cost", "matched_to", "suggestion", "original",
               "type"]  # fmt: skip


def all_rows(conn: sqlite3.Connection) -> pd.DataFrame:
    """Every transaction except exact duplicates (v0's frame before exclusions), for the data checks."""
    rows = conn.execute(
        "SELECT t.id, t.legacy_id, a.name, a.type, t.currency, t.amount_minor, t.fee_minor, t.balance_minor,"
        " t.state, t.started_at, t.completed_at, t.description, t.excluded_reason"
        " FROM transactions t JOIN accounts a ON a.id = t.account_id ORDER BY t.id"
    ).fetchall()
    df = pd.DataFrame(rows, columns=["tid", "id", "account", "account_type", "Currency", "amount_minor", "fee_minor",
                                     "balance_minor", "State", "started_at", "completed_at", "Description",
                                     "excluded_reason"])  # fmt: skip
    df["Amount"] = (df.amount_minor / 100).astype(float)
    df["Fee"] = (df.fee_minor / 100).astype(float)
    df["Balance"] = [np.nan if m is None or (isinstance(m, float) and math.isnan(m)) else m / 100
                     for m in df.balance_minor]  # fmt: skip
    df["started"] = pd.to_datetime(df.started_at, format="%Y-%m-%d %H:%M:%S")
    df["completed"] = pd.to_datetime(df.completed_at, format="%Y-%m-%d %H:%M:%S")
    return df


def checks(conn: sqlite3.Connection, rules: Mapping[str, Any], kept: pd.DataFrame, n_pairs: int) -> dict[str, Any]:
    """v0's data checks (DAT-08): rows read, exclusions, exchange pairs, balance reconciliation."""
    df = all_rows(conn)
    counts = df.groupby("account").size().to_dict()
    df = df[df.excluded_reason.fillna("") != DUPLICATE]
    balances = []
    for cur, g in df[(df.State == "COMPLETED") & (df.account_type == "current")].groupby("Currency"):
        g = g.sort_values(["completed", "started"])
        recomputed = round((g.Amount - g.Fee).sum(), 2)
        last = g.dropna(subset=["Balance"]).iloc[-1]
        balances.append({"currency": cur, "recomputed": recomputed, "reported": round(last.Balance, 2),
                         "as_of": last.completed.strftime("%Y-%m-%d"),
                         "ok": abs(recomputed - last.Balance) < 0.01})  # fmt: skip
    reasons = conn.execute(
        "SELECT excluded_reason, count(*) FROM transactions WHERE excluded_reason IS NOT NULL"
        " AND excluded_reason != ? GROUP BY 1 ORDER BY 2 DESC, min(id)",  # ties: first seen (v0 value_counts)
        (DUPLICATE,),
    ).fetchall()
    exclusions = {reason: n for reason, n in reasons}
    exclusions[DUPLICATE] = conn.execute(
        "SELECT count(*) FROM transactions WHERE excluded_reason = ?", (DUPLICATE,)
    ).fetchone()[0]
    _, unpaired = find_pairs(conn, rules)
    unpaired_rows = df[df.tid.isin(set(unpaired))]
    return {
        "input_rows": len(all_rows(conn)),
        "input_by_currency_product": {k: int(v) for k, v in counts.items()},
        "kept_rows": len(kept),
        "exclusions": exclusions,
        "exchange_pairs": n_pairs,
        "exchange_unpaired": [
            {"date": f"{r.completed:%Y-%m-%d}", "currency": r.Currency, "description": r.Description,
             "amount": r2(r.Amount)}
            for r in unpaired_rows.itertuples()
        ],
        "balances": balances,
    }


def crypto_before_move(conn: sqlite3.Connection, rules: Mapping[str, Any]) -> dict[str, dict[str, float | None]]:
    df = all_rows(conn)
    pre = df[(df.excluded_reason == BEFORE_MOVE) & df.Description.map(
        lambda d: first_match(rules["patterns"]["crypto"], d) is not None
    )]  # fmt: skip
    return {str(cur): {"put_in": r2(-g[g.Amount < 0].Amount.sum()), "taken_out": r2(g[g.Amount > 0].Amount.sum())}
            for cur, g in pre.groupby("Currency")}  # fmt: skip


def report_data(conn: sqlite3.Connection, rules: Mapping[str, Any], generated: str | None = None) -> dict[str, Any]:
    """The report's data, as v0 builds it. ``generated`` defaults to now (v0's format)."""
    before = conn.total_changes
    df = ledger_frame(conn)
    pairs = pairs_frame(conn)
    data = analyse(df, pairs, trips_frame(conn), recurring_list(conn), rules)
    data["generated"] = generated or datetime.now().strftime("%Y-%m-%d %H:%M")
    data["checks"] = checks(conn, rules, df, len(pairs))
    data["crypto"]["before_move"] = crypto_before_move(conn, rules)
    data["ledger"] = ledger_for_html(df)
    data["ledger_cols"] = LEDGER_COLS
    assert conn.total_changes == before, "analytics must not write to the ledger"
    return data


__all__ = ["LEDGER_COLS", "report_data"]
