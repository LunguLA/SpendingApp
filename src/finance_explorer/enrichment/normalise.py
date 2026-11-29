"""``normalise``: raw_rows -> transactions, with exclusions (DAT-09, ENR-10).

Every raw row becomes one transaction, including those left out of analyses; those get an
``excluded_reason`` (the v0 labels, so the data check reads the same). The first reason that
applies wins, in v0's order: exact duplicate, not completed, before the move, internal move.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime

from finance_explorer.enrichment.base import Rules, Step, StepError, first_match
from finance_explorer.importers import by_name
from finance_explorer.importers.base import TIMESTAMP_FORMAT, Movement
from finance_explorer.importing import ensure_accounts

DUPLICATE = "Exact duplicate"
NOT_COMPLETED = "Reverted / not charged"
BEFORE_MOVE = "Before the move (pre-2022-08-11)"  # v0's label, kept word for word
INTERNAL = "Internal move (pockets, migration, spare change)"


def move_date(rules: Rules) -> str:
    """The move date as a canonical timestamp at midnight, for comparing with completed_at."""
    try:
        return datetime.fromisoformat(rules["client"]["move_date"]).strftime(TIMESTAMP_FORMAT)
    except (KeyError, TypeError, ValueError) as exc:
        raise StepError(f"rules: client.move_date is missing or not a date ({exc})") from exc


def exclusion(mv: Movement, occurrence: int, move: str, internal_patterns: list[str]) -> str | None:
    if occurrence > 1:
        return DUPLICATE
    if mv.state != "COMPLETED":
        return NOT_COMPLETED
    if mv.completed_at is not None and mv.completed_at < move:
        return BEFORE_MOVE
    if mv.account.type == "savings" or first_match(internal_patterns, mv.description):
        return INTERNAL
    return None


class Normalise(Step):
    name = "normalise"
    depends_on = ()
    outputs = ("transactions",)

    def run(self, conn: sqlite3.Connection, rules: Rules) -> str:
        move = move_date(rules)
        internal = list(rules.get("patterns", {}).get("internal", []))
        conn.execute("DELETE FROM transactions")  # cascades to every derived row

        accounts = {(bank, name): aid for aid, bank, name in conn.execute("SELECT id, bank, name FROM accounts")}
        rows = conn.execute(
            "SELECT r.id, r.importer, r.row_key, r.line_no, r.data, i.file_name"
            " FROM raw_rows r JOIN imports i ON i.id = r.import_id ORDER BY r.id"
        ).fetchall()
        reasons: Counter[str] = Counter()
        out = []
        for rid, importer, row_key, line_no, data, file_name in rows:
            legacy_id, occurrence = row_key.rsplit(":", 1)
            try:
                mv = by_name(importer).normalise(json.loads(data))
            except ValueError as exc:  # includes ImportFileError
                raise StepError(f"{file_name}, row {line_no}: {exc}") from exc
            key = (mv.account.bank, mv.account.name)
            if key not in accounts:
                ensure_accounts(conn, [mv.account])
                accounts[key] = conn.execute(
                    "SELECT id FROM accounts WHERE bank = ? AND name = ?", key
                ).fetchone()[0]
            reason = exclusion(mv, int(occurrence), move, internal)
            reasons[reason or "counted"] += 1
            out.append((rid, legacy_id, accounts[key], mv.type, mv.started_at, mv.completed_at, mv.amount_minor,
                        mv.fee_minor, mv.balance_minor, mv.currency, mv.description, mv.state, reason))  # fmt: skip
        conn.executemany(
            "INSERT INTO transactions (id, legacy_id, account_id, type, started_at, completed_at, amount_minor,"
            " fee_minor, balance_minor, currency, description, state, excluded_reason)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            out,
        )
        counted = reasons.pop("counted", 0)
        detail = ", ".join(f"{k}: {v}" for k, v in reasons.most_common())
        summary = f"{len(out)} rows -> {counted} counted, {len(out) - counted} excluded"
        return summary + (f" ({detail})" if detail else "")
