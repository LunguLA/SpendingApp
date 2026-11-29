"""Read the ledger into the pandas frames v0's analysis works on. Read-only.

``ledger_frame`` has one row per counted transaction, in file order, with v0's column names
(``Currency``, ``Amount``, ``flow``, ``net_cost_eur``, ...), so the ported views run unchanged.
Values are rebuilt exactly as v0 computes them: money from cents, ``reimbursed_eur`` summed link
by link in the order the matching steps wrote them, ``description`` and ``context`` as v0's
``build_descriptions``. ``one_off`` comes from the ``one-off`` tag (ENR-08).
"""

from __future__ import annotations

import sqlite3
from typing import Any

import numpy as np
import pandas as pd

SPEND_FLOWS = {"expense", "refund"}
ONE_OFF = "one-off"


def _txt(x: Any) -> str:
    return "" if x is None or (isinstance(x, float) and x != x) else str(x)


def ledger_frame(conn: sqlite3.Connection) -> pd.DataFrame:
    rows = conn.execute(
        "SELECT l.id, l.legacy_id, l.currency, l.type, t.amount_minor, t.fee_minor, t.balance_minor,"
        " t.description, json_extract(r.data, '$.Description'), l.started_at, l.completed_at, l.rate,"
        " l.amount_eur, l.fee_eur, l.net_eur, l.flow, l.category, l.merchant, l.description, l.person, l.role,"
        " l.income_type, l.place, l.suggestion, l.period, l.home, l.trip_id, l.trip, l.matched_to, l.match_kind,"
        " EXISTS (SELECT 1 FROM tags g WHERE g.transaction_id = l.id AND g.tag = ?)"
        " FROM ledger l JOIN transactions t ON t.id = l.id JOIN raw_rows r ON r.id = l.id ORDER BY l.id",
        (ONE_OFF,),
    ).fetchall()
    cols = ["tid", "id", "Currency", "Type", "amount_minor", "fee_minor", "balance_minor", "Description",
            "raw_description", "started_at", "completed_at", "rate", "amount_eur", "fee_eur", "net_eur", "flow",
            "category", "merchant", "description", "person", "role", "income_type", "place", "suggestion", "period",
            "home", "trip_id", "trip", "matched_to", "match_kind", "one_off"]  # fmt: skip
    df = pd.DataFrame(rows, columns=cols, dtype=object)
    df["Amount"] = [m / 100 for m in df.amount_minor]
    df["Fee"] = [m / 100 for m in df.fee_minor]
    df["Balance"] = [np.nan if m is None else m / 100 for m in df.balance_minor]
    for c in ("Amount", "Fee", "Balance", "rate", "amount_eur", "fee_eur", "net_eur"):
        df[c] = df[c].astype(float)
    df["started"] = pd.to_datetime(df.started_at, format="%Y-%m-%d %H:%M:%S")
    df["completed"] = pd.to_datetime(df.completed_at, format="%Y-%m-%d %H:%M:%S")
    df["one_off"] = df.one_off.astype(bool)

    # reimbursed_eur: housing contributions first, then friends' reimbursements, in the order written
    covered: dict[int, float] = {}
    for to_id, amount in conn.execute(
        "SELECT to_id, amount_eur FROM links WHERE kind IN ('housing', 'reimbursement')"
        " ORDER BY CASE kind WHEN 'housing' THEN 0 ELSE 1 END, id"
    ):
        covered[to_id] = covered.get(to_id, 0.0) + amount
    df["cost_eur"] = -df.net_eur
    df["reimbursed_eur"] = [covered.get(t, 0.0) for t in df.tid]
    spend = df.flow.isin(SPEND_FLOWS)
    df["net_cost_eur"] = np.where(spend, df.cost_eur - df.reimbursed_eur, np.nan)
    df["month"] = df.completed.dt.to_period("M").astype(str)
    df["date"] = df.completed.dt.strftime("%Y-%m-%d")
    df["when"] = df.started.dt.strftime("%Y-%m-%d %H:%M")
    df["sday"] = df.started.dt.normalize()
    df["trip"] = [np.nan if t is None else t for t in df.trip]  # v0 maps trip ids to names: missing is NaN

    def desc(r: Any) -> str:
        if _txt(r.description):
            return str(r.description)
        if _txt(r.place):
            return f"{r.category} · {r.place}"
        return _txt(r.category)

    def ctx(r: Any) -> str:
        bits = []
        if _txt(r.trip):
            bits.append(f"during {r.trip}")
        elif _txt(r.period):
            bits.append(r.period)
        if (r.Currency == "RON" and r.flow in SPEND_FLOWS and _txt(r.home).endswith(("Spain", "Netherlands", "France"))
                and not _txt(r.trip)):  # fmt: skip
            bits.append("paid from RON (EUR balance empty)")
        return "; ".join(bits)

    df["description"] = df.apply(desc, axis=1)
    df["context"] = df.apply(ctx, axis=1)
    df["paid_from_ron"] = (df.Currency == "RON") & df.flow.isin(SPEND_FLOWS) & df.context.str.contains("paid from RON")
    return df.drop(columns=["amount_minor", "fee_minor", "balance_minor", "started_at", "completed_at"])


def pairs_frame(conn: sqlite3.Connection) -> pd.DataFrame:
    """v0's exchange pairs: one row per RON<->EUR exchange, in time order."""
    rows = conn.execute(
        "SELECT r.started_at, r.legacy_id, e.legacy_id, r.amount_minor, r.fee_minor, e.amount_minor, e.fee_minor"
        " FROM links l JOIN transactions a ON a.id = l.from_id JOIN transactions b ON b.id = l.to_id"
        " JOIN transactions r ON r.id = CASE WHEN a.currency = 'RON' THEN a.id ELSE b.id END"
        " JOIN transactions e ON e.id = CASE WHEN a.currency = 'RON' THEN b.id ELSE a.id END"
        " WHERE l.kind = 'exchange' ORDER BY r.started_at, l.id"
    ).fetchall()
    out = []
    for started, ron_id, eur_id, r_amt, r_fee, e_amt, e_fee in rows:
        ron, eur = r_amt / 100, e_amt / 100
        rate = abs(ron) / abs(eur)
        ts = pd.Timestamp(started)
        out.append({"ts": ts, "date": ts.strftime("%Y-%m-%d"), "direction": "RON→EUR" if eur > 0 else "EUR→RON",
                    "ron": round(abs(ron), 2), "eur": round(abs(eur), 2), "rate": rate,
                    "fee_eur": e_fee / 100 + (r_fee / 100) / rate, "ron_id": ron_id, "eur_id": eur_id})  # fmt: skip
    cols = ["ts", "date", "direction", "ron", "eur", "rate", "fee_eur", "ron_id", "eur_id"]
    return pd.DataFrame(out, columns=cols) if out else pd.DataFrame(columns=cols)


def trips_frame(conn: sqlite3.Connection) -> pd.DataFrame:
    rows = conn.execute(
        "SELECT id, name, default_name, key, country, start_date, end_date, days FROM trips ORDER BY start_date, key"
    ).fetchall()
    df = pd.DataFrame(rows, columns=["id", "name", "default_name", "key", "country", "start", "end", "days"])
    if len(df):
        df["start"] = pd.to_datetime(df.start)
        df["end"] = pd.to_datetime(df.end)
    return df


def recurring_list(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT merchant, category, payments, months, first_date, last_date, typical_eur, total_eur, active,"
        " currencies FROM recurring ORDER BY id"
    ).fetchall()
    return [{"merchant": m, "category": c, "count": n, "months": mo, "first": f, "last": la, "typical_eur": ty,
             "total_eur": to, "active": bool(a), "currencies": cu}
            for m, c, n, mo, f, la, ty, to, a, cu in rows]  # fmt: skip
