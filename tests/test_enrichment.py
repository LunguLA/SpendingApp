"""The enrichment framework and ``finex rebuild`` (ENR-12, DAT-04, DAT-09, ENR-10), on the fixture."""

from __future__ import annotations

import csv
import json
import sqlite3
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

import pytest

from finance_explorer.cli import main
from finance_explorer.db import connect, migrate
from finance_explorer.enrichment import STEPS, Step, StepError, ordered, plan, rebuild
from finance_explorer.enrichment.base import Rules
from finance_explorer.enrichment.exchanges import nearest
from finance_explorer.enrichment.normalise import DUPLICATE
from finance_explorer.importing import LEDGER_FILE, import_file

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "revolut_sample.csv"
RULES_PATH = ROOT / "tests" / "fixtures" / "rules.json"
DERIVED = (
    "transactions", "links", "fx_rates", "conversions", "classifications", "periods", "period_members", "trips",
    "trip_members", "recurring", "recurring_members", "tags",
)  # fmt: skip
ALL_STEPS = [
    "normalise", "exchanges", "classify", "periods", "trips", "housing", "reimbursements", "deposits", "recurring",
    "tags",
]  # fmt: skip


def rules() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    return data


def dump(conn: sqlite3.Connection, table: str) -> list[tuple[Any, ...]]:
    if table == "links":  # link ids are not stable when one step rewrites its links; the content is
        return conn.execute("SELECT kind, from_id, to_id, amount_eur, step FROM links ORDER BY 1, 2, 3").fetchall()
    return conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / LEDGER_FILE)
    migrate(conn)
    import_file(conn, FIXTURE, tmp_path)
    yield conn
    conn.close()


# ---------------------------------------------------------------- ordering
class Fake(Step):
    outputs: ClassVar[tuple[str, ...]] = ()

    def run(self, conn: sqlite3.Connection, rules: Rules) -> str:
        return ""


def fake(name: str, *deps: str) -> Step:
    return type(name, (Fake,), {"name": name, "depends_on": deps})()


def test_steps_run_in_dependency_order() -> None:
    assert [s.name for s in ordered(STEPS)] == ALL_STEPS
    steps = [fake("c", "b"), fake("b", "a"), fake("a"), fake("d", "a")]
    assert [s.name for s in ordered(steps)] == ["a", "b", "c", "d"]


def test_one_step_runs_with_everything_downstream() -> None:
    assert [s.name for s in plan(STEPS, "normalise")] == ALL_STEPS
    assert [s.name for s in plan(STEPS, "classify")] == [
        "classify", "trips", "housing", "reimbursements", "deposits", "recurring", "tags",
    ]  # fmt: skip
    assert [s.name for s in plan(STEPS, "periods")] == ["periods", "trips", "reimbursements", "tags"]
    assert [s.name for s in plan(STEPS, "recurring")] == ["recurring"]
    steps = [fake("a"), fake("b", "a"), fake("c", "b"), fake("d", "a")]
    assert [s.name for s in plan(steps, "b")] == ["b", "c"]


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        ([fake("a", "b"), fake("b", "a")], "cycle"),
        ([fake("a", "zzz")], "unknown step"),
        ([fake("a"), fake("a")], "same name"),
    ],
)
def test_bad_step_graphs_are_rejected(steps: list[Step], message: str) -> None:
    with pytest.raises(StepError, match=message):
        ordered(steps)


def test_unknown_step_name_is_rejected() -> None:
    with pytest.raises(StepError, match="no step called"):
        plan(STEPS, "no-such-step")


# ---------------------------------------------------------------- rebuild guarantees
def test_rebuild_twice_gives_identical_tables(ledger: sqlite3.Connection) -> None:
    rebuild(ledger, rules())
    first = {t: dump(ledger, t) for t in DERIVED}
    rebuild(ledger, rules())
    assert {t: dump(ledger, t) for t in DERIVED} == first
    assert all(first[t] for t in DERIVED)


def test_a_step_rewrites_only_its_own_outputs(ledger: sqlite3.Connection) -> None:
    rebuild(ledger, rules())
    before = {t: dump(ledger, t) for t in (*DERIVED, "raw_rows", "imports", "accounts")}
    ledger.execute("UPDATE recurring SET total_eur = -1")
    ledger.execute("UPDATE links SET amount_eur = -1 WHERE kind = 'housing'")
    ledger.commit()
    runs = rebuild(ledger, rules(), only="recurring")
    assert [r.name for r in runs] == ["recurring"]
    after = {t: dump(ledger, t) for t in before}
    assert after["recurring"] == before["recurring"]  # recurring restored ...
    assert after["links"] != before["links"]  # ... the housing links it does not own are left alone
    runs = rebuild(ledger, rules(), only="housing")
    assert [r.name for r in runs] == ["housing", "reimbursements", "tags"]
    assert {t: dump(ledger, t) for t in before} == before


def test_a_failing_step_changes_nothing(ledger: sqlite3.Connection) -> None:
    rebuild(ledger, rules())
    before = {t: dump(ledger, t) for t in DERIVED}
    broken = rules()
    del broken["patterns"]["exchange"]  # exchanges fails after normalise rewrote transactions
    with pytest.raises(KeyError):
        rebuild(ledger, broken)
    assert {t: dump(ledger, t) for t in DERIVED} == before
    assert not ledger.in_transaction


def test_raw_rows_are_never_changed(ledger: sqlite3.Connection) -> None:
    before = dump(ledger, "raw_rows")
    rebuild(ledger, rules())
    assert dump(ledger, "raw_rows") == before


# ---------------------------------------------------------------- normalise
def test_every_raw_row_becomes_a_transaction(ledger: sqlite3.Connection) -> None:
    rebuild(ledger, rules())
    assert dump(ledger, "transactions") and [r[0] for r in dump(ledger, "transactions")] == [
        r[0] for r in dump(ledger, "raw_rows")
    ]
    counted = ledger.execute("SELECT count(*) FROM transactions WHERE excluded_reason IS NULL").fetchone()[0]
    assert ledger.execute("SELECT count(*) FROM classifications").fetchone() == (counted,)
    assert ledger.execute("SELECT count(*) FROM conversions").fetchone() == (counted,)


def test_money_is_stored_in_cents(ledger: sqlite3.Connection) -> None:
    rebuild(ledger, rules())
    with FIXTURE.open(encoding="utf-8", newline="") as f:
        first = next(csv.DictReader(f))
    row = ledger.execute("SELECT amount_minor, fee_minor, started_at, account_id FROM transactions WHERE id = 1")
    amount, fee, started, account = row.fetchone()
    assert amount == round(float(first["Amount"]) * 100)
    assert fee == round(float(first["Fee"]) * 100)
    assert started == first["Started Date"]
    assert ledger.execute("SELECT name FROM accounts WHERE id = ?", (account,)).fetchone() == (
        f"{first['Currency']} {first['Product']}",
    )


def test_duplicate_rows_are_kept_but_excluded(tmp_path: Path) -> None:
    # the fixture with one counted row repeated: v0 drops the copy as an "Exact duplicate"
    with FIXTURE.open(encoding="utf-8", newline="") as f:
        header, *body = list(csv.reader(f))
    copy = body[10]
    path = tmp_path / "twice.csv"
    with path.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows([header, *body, copy])
    conn = connect(tmp_path / LEDGER_FILE)
    migrate(conn)
    import_file(conn, path, tmp_path)
    rebuild(conn, rules())
    rows = conn.execute("SELECT r.row_key, t.excluded_reason FROM transactions t JOIN raw_rows r ON r.id = t.id")
    by_key = dict(rows.fetchall())
    first = next(k for k in by_key if k.endswith(":2"))
    assert by_key[first] == DUPLICATE
    assert by_key[first[:-1] + "1"] is None
    assert list(by_key.values()).count(DUPLICATE) == 1
    assert conn.execute("SELECT count(*) FROM classifications").fetchone() == (257,)
    conn.close()


def test_unreadable_date_names_the_file_and_row(tmp_path: Path) -> None:
    with FIXTURE.open(encoding="utf-8", newline="") as f:
        header, *body = list(csv.reader(f))
    body[2][header.index("Started Date")] = "31-05-23 3:13"  # an Excel re-save
    path = tmp_path / "excel.csv"
    with path.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows([header, *body])
    conn = connect(tmp_path / LEDGER_FILE)
    migrate(conn)
    import_file(conn, path, tmp_path)
    with pytest.raises(StepError, match=r"excel\.csv, row 4: unreadable date-time '31-05-23 3:13'"):
        rebuild(conn, rules())
    conn.close()


# ---------------------------------------------------------------- exchanges
def test_nearest_rate_ties_go_to_the_earlier_rate() -> None:
    times = [datetime(2024, 1, 1, 10), datetime(2024, 1, 1, 12), datetime(2024, 1, 1, 14)]
    assert nearest(times, datetime(2024, 1, 1, 9)) == 0  # before the first
    assert nearest(times, datetime(2024, 1, 1, 11)) == 0  # tie between 10:00 and 12:00
    assert nearest(times, datetime(2024, 1, 1, 11, 1)) == 1
    assert nearest(times, datetime(2024, 1, 1, 12)) == 1  # exact
    assert nearest(times, datetime(2024, 1, 2)) == 2  # after the last


def test_exchange_links_go_from_the_leg_money_left(ledger: sqlite3.Connection) -> None:
    rebuild(ledger, rules())
    pairs = ledger.execute(
        "SELECT f.amount_minor, t.amount_minor, f.started_at = t.started_at, f.currency != t.currency"
        " FROM links l JOIN transactions f ON f.id = l.from_id JOIN transactions t ON t.id = l.to_id"
        " WHERE l.kind = 'exchange'"
    ).fetchall()
    assert pairs
    assert all(out < 0 < arrived and same_time and two_currencies for out, arrived, same_time, two_currencies in pairs)
    rates = ledger.execute("SELECT base, quote, rate FROM fx_rates WHERE source = 'realised'").fetchall()
    assert rates and all(base == "EUR" and quote == "RON" and 4 < rate < 6 for base, quote, rate in rates)


# ---------------------------------------------------------------- classify
def test_every_counted_row_has_one_category_and_a_rule(ledger: sqlite3.Connection) -> None:
    rebuild(ledger, rules())
    assert ledger.execute(
        "SELECT count(*) FROM classifications WHERE category = '' OR flow = '' OR rule = ''"
    ).fetchone() == (0,)
    rule_kinds = {r.split(":")[0].split("+")[0] for (r,) in ledger.execute("SELECT rule FROM classifications")}
    assert {"pattern", "merchant", "amount_rule", "income_rule", "counterparty", "person"} <= rule_kinds


# ---------------------------------------------------------------- the command line
def test_finex_rebuild(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = ["--data-dir", str(tmp_path)]
    assert main(["rebuild", *data, "--rules", str(RULES_PATH)]) == 1
    assert "run finex import first" in capsys.readouterr().err
    assert main(["import", str(FIXTURE), *data]) == 0
    capsys.readouterr()
    assert main(["rebuild", *data, "--rules", str(RULES_PATH)]) == 0
    out = capsys.readouterr().out
    assert "normalise: 265 rows -> 257 counted, 8 excluded" in out
    assert "exchanges: 6 exchange pairs" in out
    assert "classify: 257 rows classified" in out
    assert main(["rebuild", *data, "--rules", str(RULES_PATH), "--step", "classify"]) == 0
    assert capsys.readouterr().out.startswith("classify:")
    assert main(["rebuild", *data, "--rules", str(tmp_path / "none.json")]) == 1
    assert "cannot read rules" in capsys.readouterr().err


# ---------------------------------------------------------------- step 5: periods, deposits, tags
def ledger_value(conn: sqlite3.Connection, col: str, legacy_id: str) -> Any:
    return conn.execute(f"SELECT {col} FROM ledger WHERE legacy_id = ?", (legacy_id,)).fetchone()[0]


def test_overlapping_periods_the_later_one_wins(ledger: sqlite3.Connection) -> None:
    r = rules()
    first = r["periods"][0]
    r["periods"].append({"name": "Overlap", "start": first["start"], "end": first["start"], "home": None})
    rebuild(ledger, r)
    day = first["start"]
    on_day = ledger.execute("SELECT DISTINCT period FROM ledger WHERE substr(started_at, 1, 10) = ?", (day,))
    assert {p for (p,) in on_day} <= {"Overlap"}
    assert ledger.execute("SELECT count(*) FROM ledger WHERE period IS NULL").fetchone() == (0,)


def test_tags_from_trips_categories_and_rules(ledger: sqlite3.Connection) -> None:
    rebuild(ledger, rules())
    travel = ledger.execute("SELECT count(*) FROM ledger WHERE trip IS NOT NULL").fetchone()[0]
    assert ledger.execute("SELECT count(*) FROM tags WHERE tag = 'travel'").fetchone() == (travel,)
    one_off_cats = {*rules()["excluded_from_daily_spending"], *rules()["excluded_from_monthly_spending"]}
    tagged = {c for (c,) in ledger.execute(
        "SELECT DISTINCT l.category FROM tags g JOIN ledger l ON l.id = g.transaction_id WHERE g.tag = 'one-off'"
    )}  # fmt: skip
    assert tagged and tagged <= one_off_cats

    trip_row, other = (r for (r,) in ledger.execute("SELECT legacy_id FROM ledger WHERE trip IS NOT NULL LIMIT 2"))
    r = rules()
    r["tags"] = {trip_row: {"remove": ["travel"]}, other: {"add": ["shared-with-eleni", "one-off"]}}
    rebuild(ledger, r, only="tags")
    tags = {(lid, tag, src) for lid, tag, src in ledger.execute(
        "SELECT t.legacy_id, g.tag, g.source FROM tags g JOIN transactions t ON t.id = g.transaction_id"
    )}  # fmt: skip
    assert not any(lid == trip_row and tag == "travel" for lid, tag, _ in tags)
    assert {(other, "shared-with-eleni", "rule"), (other, "one-off", "rule"), (other, "travel", "trip")} <= tags

    r["tags"] = {other: ["travel"]}
    with pytest.raises(StepError, match="must look like"):
        rebuild(ledger, r, only="tags")


def test_deposits_pair_with_their_refunds(ledger: sqlite3.Connection) -> None:
    # the fixture has deposits paid but none returned: label two incoming rows as returned deposits
    rebuild(ledger, rules())
    paid = ledger.execute(
        "SELECT legacy_id, merchant FROM ledger WHERE category = 'Deposits' AND cost_eur > 0 ORDER BY started_at"
    ).fetchall()
    incoming = [r for (r,) in ledger.execute(
        "SELECT legacy_id FROM ledger WHERE flow = 'income' ORDER BY started_at DESC LIMIT 2"
    )]  # fmt: skip
    assert len(paid) >= 2 and len(incoming) == 2
    r = rules()
    r["overrides"] = {
        incoming[0]: {"category": "Deposits", "match_to": paid[0][0]},  # forced pair
        incoming[1]: {"category": "Deposits", "match_to": ""},  # forced: unpaired
    }
    runs = {x.name: x.summary for x in rebuild(ledger, r)}
    assert runs["deposits"] == f"{len(paid)} paid, 2 returned, 1 paired"
    links = ledger.execute(
        "SELECT f.legacy_id, t.legacy_id, l.amount_eur > 0 FROM links l JOIN transactions f ON f.id = l.from_id"
        " JOIN transactions t ON t.id = l.to_id WHERE l.kind = 'deposit'"
    ).fetchall()
    assert links == [(incoming[0], paid[0][0], 1)]


def test_ledger_view_nets_reimbursements(ledger: sqlite3.Connection) -> None:
    rebuild(ledger, rules())
    covered = ledger.execute(
        "SELECT l.cost_eur, l.reimbursed_eur, l.net_cost_eur FROM ledger l WHERE l.reimbursed_eur > 0"
    ).fetchall()
    assert covered
    assert all(abs(cost - got - net) < 1e-9 for cost, got, net in covered)
    total_links = ledger.execute(
        "SELECT sum(amount_eur) FROM links WHERE kind IN ('housing', 'reimbursement')"
    ).fetchone()[0]
    assert abs(sum(got for _, got, _ in covered) - total_links) < 1e-9
