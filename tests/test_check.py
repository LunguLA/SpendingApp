"""``finex check`` (DAT-08) and the reproducibility guarantee (NFR-05)."""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from legacy_reference import FIXTURE, FIXTURE_RULES, run_legacy

from finance_explorer.analytics.check import account_balances, data_check
from finance_explorer.cli import main
from finance_explorer.db import connect, migrate
from finance_explorer.enrichment import rebuild
from finance_explorer.importing import LEDGER_FILE, import_file

DERIVED = [
    "transactions", "links", "fx_rates", "conversions", "classifications", "periods", "period_members", "trips",
    "trip_members", "recurring", "recurring_members", "tags", "accounts",
]  # fmt: skip


def rules() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE_RULES.read_text(encoding="utf-8"))
    return data


def built(data_dir: Path, csv_path: Path = FIXTURE) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = connect(data_dir / LEDGER_FILE)
    migrate(conn)
    import_file(conn, csv_path, data_dir)
    rebuild(conn, rules())
    return conn


def dump(conn: sqlite3.Connection) -> dict[str, list[tuple[Any, ...]]]:
    return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in DERIVED} | {
        "ledger": conn.execute("SELECT * FROM ledger ORDER BY id").fetchall()
    }


# ---------------------------------------------------------------- NFR-05: same files + rules -> same results
def test_rebuild_twice_gives_identical_results(tmp_path: Path) -> None:
    conn = built(tmp_path)
    first = dump(conn)
    rebuild(conn, rules())
    assert dump(conn) == first
    conn.close()


def test_two_fresh_ledgers_are_identical(tmp_path: Path) -> None:
    a, b = built(tmp_path / "a"), built(tmp_path / "b")
    assert dump(a) == dump(b)
    assert all(dump(a)[t] for t in ("transactions", "links", "classifications", "trips", "tags", "ledger"))
    a.close()
    b.close()


# ---------------------------------------------------------------- DAT-08: the data check
def test_data_check_report(tmp_path: Path) -> None:
    conn = built(tmp_path)
    lines, ok = data_check(conn, rules())
    conn.close()
    v0 = run_legacy()
    text = "\n".join(lines)
    assert ok
    assert text.startswith(f"Read 265 rows from 1 import(s) -> kept {len(v0['final'])} for analysis")
    for reason, n in v0["exclusions"].items():
        assert f"  excluded: {reason}: {n}" in lines
    assert f"Exchange pairs: {v0['exchange_pairs']}  (unpaired legs: 0)" in lines
    assert sum(line.startswith("Balance check ") and line.endswith("-> OK") for line in lines) == 4


def test_current_account_balances_match_v0(tmp_path: Path) -> None:
    conn = built(tmp_path)
    balances = {b.account: b for b in account_balances(conn)}
    conn.close()
    legacy_checks = json.loads((Path(__file__).parent / "golden" / "expected.json").read_text(encoding="utf-8"))
    for v0 in legacy_checks["checks"]["balances"]:
        b = balances[f"{v0['currency']} Current"]
        assert (b.recomputed, b.reported, b.as_of, b.ok) == (v0["recomputed"], v0["reported"], v0["as_of"], v0["ok"])


def test_a_wrong_balance_is_a_mismatch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with FIXTURE.open(encoding="utf-8", newline="") as f:
        header, *body = list(csv.reader(f))
    i = max(n for n, r in enumerate(body) if r[1] == "Current" and r[7] == "EUR" and r[8] == "COMPLETED")
    body[i][-1] = f"{float(body[i][-1]) + 10:.2f}"  # the bank's last EUR balance is now off by 10
    path = tmp_path / "wrong.csv"
    with path.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows([header, *body])
    built(tmp_path / "data", path).close()
    assert main(["check", "--data-dir", str(tmp_path / "data"), "--rules", str(FIXTURE_RULES)]) == 1
    out = capsys.readouterr().out
    assert "Balance check EUR Current:" in out and "-> MISMATCH" in out


def test_finex_check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["--data-dir", str(tmp_path / "data"), "--rules", str(FIXTURE_RULES)]
    assert main(["check", *args]) == 1
    assert "run finex import" in capsys.readouterr().err
    built(tmp_path / "data").close()
    before = (tmp_path / "data" / LEDGER_FILE).read_bytes()
    assert main(["check", *args]) == 0
    assert "-> OK" in capsys.readouterr().out
    assert (tmp_path / "data" / LEDGER_FILE).read_bytes() == before  # read-only
