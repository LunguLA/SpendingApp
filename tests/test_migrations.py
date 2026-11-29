"""Migrations apply on an empty database, are idempotent, and refuse unsafe states (ADR-001)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from finance_explorer.db import MigrationError, connect, load_migrations, migrate

CORE_TABLES = {"schema_version", "accounts", "imports", "raw_rows", "transactions"}


def schema(conn: sqlite3.Connection) -> list[tuple[str, str, str | None]]:
    return conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall()


def tables(conn: sqlite3.Connection) -> set[str]:
    return {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def versions(conn: sqlite3.Connection) -> list[int]:
    return [v for (v,) in conn.execute("SELECT version FROM schema_version ORDER BY version")]


def write_migrations(folder: Path, files: dict[str, str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, sql in files.items():
        (folder / name).write_text(sql, encoding="utf-8")
    return folder


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = connect(tmp_path / "ledger.sqlite")
    yield c
    c.close()


# ---------------------------------------------------------------- the packaged migrations
def test_packaged_migrations_are_numbered_from_one() -> None:
    migs = load_migrations()
    assert [m.version for m in migs] == list(range(1, len(migs) + 1))
    assert migs[0].file_name == "001_initial.sql"


def test_migrations_apply_on_empty_db(conn: sqlite3.Connection) -> None:
    applied = migrate(conn)
    assert applied == [m.version for m in load_migrations()]
    assert tables(conn) >= CORE_TABLES
    assert versions(conn) == applied
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "ledger.sqlite"
    with connect(path) as c:
        migrate(c)
        before = schema(c)
    c.close()
    c = connect(path)  # a fresh connection, as a second run of finex would
    assert migrate(c) == []
    assert migrate(c) == []
    assert schema(c) == before
    assert versions(c) == [m.version for m in load_migrations()]
    c.close()


def test_foreign_keys_are_enforced(conn: sqlite3.Connection) -> None:
    migrate(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO transactions (id, legacy_id, account_id, type, started_at, amount_minor, currency,"
            " description, state) VALUES (1, 'abc', 99, 'Card Payment', '2024-01-01 10:00:00', -100, 'EUR',"
            " 'x', 'COMPLETED')"
        )


def test_constraints_guard_core_tables(conn: sqlite3.Connection) -> None:
    migrate(conn)
    add_account = "INSERT INTO accounts (bank, name, type, currency) VALUES ('revolut', ?, ?, 'EUR')"
    conn.execute(add_account, ("EUR Current", "current"))
    with pytest.raises(sqlite3.IntegrityError):  # DAT-05: only known account types
        conn.execute(add_account, ("X", "cash"))
    conn.execute(
        "INSERT INTO imports (file_name, sha256, stored_path, importer, imported_at, rows_read, rows_added,"
        " rows_skipped) VALUES ('a.csv', ?, 'data/imports/a.csv', 'revolut', '2026-11-29T10:00:00', 1, 1, 0)",
        ("0" * 64,),
    )
    row = ("revolut", "abc123:1", 2, json.dumps({"Type": "Topup", "Amount": "5"}))
    conn.execute("INSERT INTO raw_rows (import_id, importer, row_key, line_no, data) VALUES (1, ?, ?, ?, ?)", row)
    with pytest.raises(sqlite3.IntegrityError):  # DAT-02: the same row key is stored once
        conn.execute("INSERT INTO raw_rows (import_id, importer, row_key, line_no, data) VALUES (1, ?, ?, ?, ?)", row)
    with pytest.raises(sqlite3.IntegrityError):  # raw data must be a JSON object
        conn.execute(
            "INSERT INTO raw_rows (import_id, importer, row_key, line_no, data) VALUES (1, 'revolut', 'k:1', 3, '[1]')"
        )
    with pytest.raises(sqlite3.IntegrityError):  # STRICT: no text in an integer column
        conn.execute(
            "INSERT INTO transactions (id, legacy_id, account_id, type, started_at, amount_minor, currency,"
            " description, state) VALUES (1, 'abc', 1, 'Topup', '2024-01-01 10:00:00', 'five', 'EUR', 'x', 'C')"
        )


# ---------------------------------------------------------------- unsafe states
def test_changed_migration_is_rejected(tmp_path: Path) -> None:
    folder = write_migrations(tmp_path / "m", {"001_one.sql": "CREATE TABLE a (x INTEGER) STRICT;"})
    with connect(tmp_path / "db.sqlite") as c:
        migrate(c, load_migrations(folder))
        (folder / "001_one.sql").write_text("CREATE TABLE a (x TEXT) STRICT;", encoding="utf-8")
        with pytest.raises(MigrationError, match="changed after it was applied"):
            migrate(c, load_migrations(folder))
    c.close()


def test_crlf_checkout_is_not_a_change(tmp_path: Path) -> None:
    folder = write_migrations(tmp_path / "m", {"001_one.sql": "CREATE TABLE a (\n x INTEGER\n) STRICT;\n"})
    with connect(tmp_path / "db.sqlite") as c:
        migrate(c, load_migrations(folder))
        (folder / "001_one.sql").write_bytes(b"CREATE TABLE a (\r\n x INTEGER\r\n) STRICT;\r\n")
        assert migrate(c, load_migrations(folder)) == []
    c.close()


def test_failed_migration_rolls_back(tmp_path: Path) -> None:
    folder = write_migrations(
        tmp_path / "m",
        {
            "001_one.sql": "CREATE TABLE a (x INTEGER) STRICT;",
            "002_two.sql": "CREATE TABLE b (x INTEGER) STRICT;\nINSERT INTO no_such_table VALUES (1);",
        },
    )
    with connect(tmp_path / "db.sqlite") as c:
        with pytest.raises(MigrationError, match=r"002_two\.sql failed"):
            migrate(c, load_migrations(folder))
        assert "a" in tables(c)
        assert "b" not in tables(c)
        assert versions(c) == [1]
        assert not c.in_transaction
    c.close()


def test_database_newer_than_code_is_rejected(tmp_path: Path) -> None:
    both = write_migrations(
        tmp_path / "both", {"001_one.sql": "CREATE TABLE a (x INTEGER);", "002_two.sql": "CREATE TABLE b (x INTEGER);"}
    )
    old = write_migrations(tmp_path / "old", {"001_one.sql": "CREATE TABLE a (x INTEGER);"})
    with connect(tmp_path / "db.sqlite") as c:
        migrate(c, load_migrations(both))
        with pytest.raises(MigrationError, match="newer version"):
            migrate(c, load_migrations(old))
    c.close()


@pytest.mark.parametrize(
    "files",
    [
        {"1_one.sql": ""},  # badly named
        {"001_one.sql": "", "003_three.sql": ""},  # gap
        {"002_two.sql": ""},  # does not start at 001
    ],
)
def test_bad_migration_files_are_rejected(tmp_path: Path, files: dict[str, str]) -> None:
    with pytest.raises(MigrationError):
        load_migrations(write_migrations(tmp_path / "m", files))
