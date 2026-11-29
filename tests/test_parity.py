"""Parity with v0 (legacy/spending_report.py, unmodified) on the fixture (M0 steps 4 and 5).

Every counted fixture row must get the same labels and EUR amounts as v0 right after
classification (step 4), and the same final flow, category, period, trip, housing and
reimbursement match and net cost as v0's ledger (step 5). v0's trips and recurring payments
must be reproduced too. Floats are compared exactly, except sums of several reimbursements,
whose order of addition SQLite does not fix (within 1e-9).
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from legacy_reference import FINAL, FIXTURE, FIXTURE_RULES, LABELS, MONEY, run_legacy

from finance_explorer.db import connect, migrate
from finance_explorer.enrichment import rebuild
from finance_explorer.importing import import_file

SUMS = {"reimbursed_eur", "net_cost_eur"}  # sums of links: compared within 1e-9


def build_new(data_dir: Path, rules_path: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = connect(data_dir / "ledger.sqlite")
    migrate(conn)
    import_file(conn, FIXTURE, data_dir)
    rebuild(conn, json.loads(rules_path.read_text(encoding="utf-8")))
    return conn


def classified_rows(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    cols = ", ".join([*(f"k.{c}" for c in LABELS), *(f"v.{c}" for c in MONEY)])
    rows = conn.execute(
        f"SELECT t.legacy_id, {cols} FROM transactions t"
        " JOIN classifications k ON k.transaction_id = t.id JOIN conversions v ON v.transaction_id = t.id"
    ).fetchall()
    return {r[0]: dict(zip(LABELS + MONEY, r[1:], strict=True)) for r in rows}


FINAL_COLS = ("flow", "category", "amount_eur", *FINAL)


def ledger_rows(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    rows = conn.execute(f"SELECT legacy_id, {', '.join(FINAL_COLS)} FROM ledger").fetchall()
    return {r[0]: dict(zip(FINAL_COLS, r[1:], strict=True)) for r in rows}


def same(col: str, got: Any, want: Any) -> bool:
    if col in SUMS and isinstance(got, float) and isinstance(want, float):
        return math.isclose(got, want, rel_tol=0, abs_tol=1e-9)
    return bool(got == want)


def differences(got: dict[str, dict[str, Any]], want: dict[str, dict[str, Any]]) -> list[str]:
    assert set(got) == set(want)
    return [
        f"{rid} {col}: new {v!r} != v0 {want[rid][col]!r}"
        for rid in sorted(got)
        for col, v in got[rid].items()
        if not same(col, v, want[rid][col])
    ]


def recurring(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT merchant, category, payments, months, first_date, last_date, typical_eur, total_eur, active,"
        " currencies FROM recurring ORDER BY id"
    ).fetchall()
    keys = ("merchant", "category", "count", "months", "first", "last", "typical_eur", "total_eur", "active",
            "currencies")  # fmt: skip
    return [dict(zip(keys, r, strict=True)) | {"active": bool(r[8])} for r in rows]


def trips(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    cols = ("id", "name", "default_name", "key", "country", "start_date", "end_date", "days")
    rows = conn.execute(f"SELECT {', '.join(cols)} FROM trips ORDER BY start_date, key").fetchall()
    return [dict(zip(cols, r, strict=True)) for r in rows]


@pytest.fixture(scope="module")
def v0() -> dict[str, Any]:
    return run_legacy()


@pytest.fixture(scope="module")
def new(tmp_path_factory: pytest.TempPathFactory) -> Iterator[sqlite3.Connection]:
    conn = build_new(tmp_path_factory.mktemp("data"), FIXTURE_RULES)
    yield conn
    conn.close()


# ---------------------------------------------------------------- step 4: normalise, exchanges, classify
def test_same_rows_are_counted(new: sqlite3.Connection, v0: dict[str, Any]) -> None:
    assert set(classified_rows(new)) == set(v0["before_matching"])
    excluded = dict(
        new.execute("SELECT excluded_reason, count(*) FROM transactions WHERE excluded_reason IS NOT NULL GROUP BY 1")
    )
    assert excluded == v0["exclusions"]


def test_same_exchange_pairs(new: sqlite3.Connection, v0: dict[str, Any]) -> None:
    assert new.execute("SELECT count(*) FROM links WHERE kind = 'exchange'").fetchone() == (v0["exchange_pairs"],)


def test_every_row_matches_v0_before_matching(new: sqlite3.Connection, v0: dict[str, Any]) -> None:
    diffs = differences(classified_rows(new), v0["before_matching"])
    assert diffs == [], "\n".join(diffs)


# ---------------------------------------------------------------- step 5: periods, trips, housing, reimbursements
def test_every_row_matches_v0_ledger(new: sqlite3.Connection, v0: dict[str, Any]) -> None:
    diffs = differences(ledger_rows(new), {rid: {c: r[c] for c in FINAL_COLS} for rid, r in v0["final"].items()})
    assert diffs == [], "\n".join(diffs)


def test_matching_is_exercised(new: sqlite3.Connection) -> None:
    flows = dict(new.execute("SELECT flow, count(*) FROM ledger GROUP BY flow"))
    assert flows["housing_contribution"] and flows["reimbursement_matched"] and flows["settlement"]
    assert "reimbursement" not in flows  # every reimbursement ends matched, housing or settlement


def test_same_trips(new: sqlite3.Connection, v0: dict[str, Any]) -> None:
    assert trips(new) == v0["trips"]
    assert trips(new)


def test_same_recurring_payments(new: sqlite3.Connection, v0: dict[str, Any]) -> None:
    assert recurring(new) == v0["recurring"]


def test_same_deposit_rows(new: sqlite3.Connection, v0: dict[str, Any]) -> None:
    rows = new.execute(
        "SELECT substr(completed_at, 1, 10), merchant, round(cost_eur, 2) FROM ledger"
        " WHERE category = 'Deposits' ORDER BY completed_at"
    ).fetchall()
    want = [(d["date"], d["who"], d["paid"] if d["paid"] is not None else -d["returned"]) for d in v0["deposits"]]
    assert rows == want


# ---------------------------------------------------------------- rules the fixture does not use
def test_overrides_match_v0(tmp_path: Path) -> None:
    # the fixture rules have no overrides or trip names, so add some of each kind v0 handles, then compare
    conn = build_new(tmp_path / "plain", FIXTURE_RULES)
    pick = dict(
        conn.execute(
            "SELECT k.rule, min(t.legacy_id) FROM transactions t JOIN classifications k ON k.transaction_id = t.id"
            " WHERE k.rule IN ('merchant', 'pattern:unidentified', 'person', 'income_rule:UNIVERSITEIT TWENTE')"
            " GROUP BY k.rule"
        ).fetchall()
    )
    matched = conn.execute(
        "SELECT legacy_id, matched_to FROM ledger WHERE flow = 'reimbursement_matched' ORDER BY legacy_id"
    ).fetchall()
    settled = conn.execute("SELECT legacy_id FROM ledger WHERE flow = 'settlement' ORDER BY legacy_id").fetchall()
    on_trip = conn.execute("SELECT legacy_id, trip_id FROM ledger WHERE trip_id IS NOT NULL ORDER BY 1").fetchall()
    some_expense = conn.execute(
        "SELECT legacy_id FROM ledger WHERE flow = 'expense' AND category = 'Groceries' ORDER BY 1"
    ).fetchone()[0]
    conn.close()
    assert len(pick) == 4 and len(matched) >= 2 and settled and len(on_trip) >= 2

    rules = json.loads(FIXTURE_RULES.read_text(encoding="utf-8"))
    rules["overrides"] = {
        pick["merchant"]: {"category": "Groceries", "description": "a corrected label"},
        pick["pattern:unidentified"]: {"person": "Ana Test", "role": "flatmate"},  # naming a hidden user
        pick["person"]: {"person": "Someone Else", "role": "family", "category": ""},  # empty = no change
        pick["income_rule:UNIVERSITEIT TWENTE"]: {"income_type": "Salary"},
        matched[0][0]: {"match_to": ""},  # forced: no match, so a settlement
        matched[1][0]: {"match_to": some_expense},  # forced to another expense
        settled[0][0]: {"match_to": matched[1][1]},  # forced onto an expense already covered
        on_trip[0][0]: {"trip": "Renamed by hand"},
        on_trip[1][0]: {"trip": ""},  # cleared
        "000000000000": {"category": "Groceries"},  # no such row: ignored
    }
    rules["trip_names"] = {on_trip[-1][1]: "A named trip"}
    rules_path = tmp_path / "rules.json"
    rules_path.write_text(json.dumps(rules, ensure_ascii=False), encoding="utf-8")

    conn = build_new(tmp_path / "new", rules_path)
    want = run_legacy(FIXTURE, rules_path)
    diffs = differences(classified_rows(conn), want["before_matching"])
    diffs += differences(ledger_rows(conn), {rid: {c: r[c] for c in FINAL_COLS} for rid, r in want["final"].items()})
    assert diffs == [], "\n".join(diffs)
    assert trips(conn) == want["trips"]
    led = {r[0]: r[1:] for r in conn.execute("SELECT legacy_id, flow, trip, matched_to FROM ledger")}
    assert led[matched[0][0]][0] == "settlement"
    assert led[matched[1][0]][2] == some_expense
    assert led[on_trip[0][0]][1] == "Renamed by hand"
    assert led[on_trip[1][0]][1] is None
    assert "A named trip" in {t["name"] for t in trips(conn)}
    rules_used = dict(conn.execute("SELECT legacy_id, rule FROM ledger"))
    assert rules_used[pick["merchant"]] == "override"
    conn.close()
