"""Parity with v0 (legacy/spending_report.py) on the fixture: normalise, exchanges, classify (M0 step 4).

Every counted fixture row must get the same flow, category, other labels and EUR amounts as v0.
Housing and reimbursement matching (step 5) still change some v0 rows afterwards (their flow
becomes reimbursement_matched, housing_contribution or settlement); the test fails if any other
row of v0's final ledger differs.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from legacy_reference import FIXTURE, FIXTURE_RULES, LABELS, MONEY, run_legacy

from finance_explorer.db import connect, migrate
from finance_explorer.enrichment import rebuild
from finance_explorer.importing import import_file

# v0 flows that only the step-5 matching produces, from a 'reimbursement' row
STEP_5_FLOWS = {"reimbursement_matched", "housing_contribution", "settlement"}


@pytest.fixture(scope="module")
def v0() -> dict[str, Any]:
    return run_legacy()


@pytest.fixture(scope="module")
def new(tmp_path_factory: pytest.TempPathFactory) -> Iterator[sqlite3.Connection]:
    conn = build_new(tmp_path_factory.mktemp("data"), FIXTURE_RULES)
    yield conn
    conn.close()


def build_new(data_dir: Path, rules_path: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = connect(data_dir / "ledger.sqlite")
    migrate(conn)
    import_file(conn, FIXTURE, data_dir)
    rebuild(conn, json.loads(rules_path.read_text(encoding="utf-8")))
    return conn


def new_rows(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    cols = ", ".join([*(f"k.{c}" for c in LABELS), *(f"v.{c}" for c in MONEY)])
    rows = conn.execute(
        f"SELECT t.legacy_id, {cols} FROM transactions t"
        " JOIN classifications k ON k.transaction_id = t.id JOIN conversions v ON v.transaction_id = t.id"
    ).fetchall()
    return {r[0]: dict(zip(LABELS + MONEY, r[1:], strict=True)) for r in rows}


def test_same_rows_are_counted(new: sqlite3.Connection, v0: dict[str, Any]) -> None:
    assert set(new_rows(new)) == set(v0["before_matching"])
    excluded = dict(
        new.execute("SELECT excluded_reason, count(*) FROM transactions WHERE excluded_reason IS NOT NULL GROUP BY 1")
    )
    assert excluded == v0["exclusions"]


def test_same_exchange_pairs(new: sqlite3.Connection, v0: dict[str, Any]) -> None:
    assert new.execute("SELECT count(*) FROM links WHERE kind = 'exchange'").fetchone() == (v0["exchange_pairs"],)


def test_every_row_matches_v0_before_matching(new: sqlite3.Connection, v0: dict[str, Any]) -> None:
    diffs = [
        (rid, col, got, v0["before_matching"][rid][col])
        for rid, row in sorted(new_rows(new).items())
        for col, got in row.items()
        if got != v0["before_matching"][rid][col]  # exact, floats included: the arithmetic is v0's
    ]
    assert diffs == [], "\n".join(f"{rid} {col}: new {got!r} != v0 {want!r}" for rid, col, got, want in diffs)


def test_final_ledger_differs_only_where_step_5_matches(new: sqlite3.Connection, v0: dict[str, Any]) -> None:
    final = v0["final"]
    differing = {
        rid
        for rid, row in new_rows(new).items()
        if (row["flow"], row["category"], row["amount_eur"])
        != (final[rid]["flow"], final[rid]["category"], final[rid]["amount_eur"])
    }
    step_5 = {rid for rid, row in final.items() if row["flow"] in STEP_5_FLOWS}
    assert differing == step_5
    assert all(new_rows(new)[rid]["flow"] == "reimbursement" for rid in step_5)


def test_overrides_match_v0(tmp_path: Path) -> None:
    # the fixture rules have no overrides, so add some of each kind v0 handles, then compare
    conn = build_new(tmp_path / "plain", FIXTURE_RULES)
    pick = dict(
        conn.execute(
            "SELECT k.rule, min(t.legacy_id) FROM transactions t JOIN classifications k ON k.transaction_id = t.id"
            " WHERE k.rule IN ('merchant', 'pattern:unidentified', 'person', 'income_rule:UNIVERSITEIT TWENTE')"
            " GROUP BY k.rule"
        ).fetchall()
    )
    conn.close()
    assert len(pick) == 4
    rules = json.loads(FIXTURE_RULES.read_text(encoding="utf-8"))
    rules["overrides"] = {
        pick["merchant"]: {"category": "Groceries", "description": "a corrected label"},
        pick["pattern:unidentified"]: {"person": "Ana Test", "role": "flatmate"},  # naming a hidden user
        pick["person"]: {"person": "Someone Else", "role": "family", "category": ""},  # empty = no change
        pick["income_rule:UNIVERSITEIT TWENTE"]: {"income_type": "Salary", "trip": "not a label"},
        "000000000000": {"category": "Groceries"},  # no such row: ignored
    }
    rules_path = tmp_path / "rules.json"
    rules_path.write_text(json.dumps(rules, ensure_ascii=False), encoding="utf-8")

    conn = build_new(tmp_path / "new", rules_path)
    got = new_rows(conn)
    want = run_legacy(FIXTURE, rules_path)["before_matching"]
    assert set(got) == set(want)
    diffs = [(rid, c, v, want[rid][c]) for rid in sorted(got) for c, v in got[rid].items() if v != want[rid][c]]
    assert diffs == [], "\n".join(f"{rid} {col}: new {g!r} != v0 {w!r}" for rid, col, g, w in diffs)
    assert got[pick["pattern:unidentified"]]["category"] == "Friends – shared costs"
    rules_used = dict(conn.execute("SELECT t.legacy_id, k.rule FROM transactions t JOIN classifications k"
                                   " ON k.transaction_id = t.id"))  # fmt: skip
    assert rules_used[pick["merchant"]] == "override"
    assert rules_used[pick["income_rule:UNIVERSITEIT TWENTE"]] == "override"
    conn.close()
