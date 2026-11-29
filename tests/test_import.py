"""The Revolut importer and ``finex import`` (DAT-01..03, DAT-05, DAT-06), on the anonymised fixture."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from finance_explorer.cli import main
from finance_explorer.db import connect, migrate
from finance_explorer.importers import ImportFileError, find_importer, repair_text
from finance_explorer.importers.revolut import COLUMNS, RevolutImporter
from finance_explorer.importing import LEDGER_FILE, import_file

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "revolut_sample.csv"


def fixture_records() -> tuple[list[str], list[list[str]]]:
    with FIXTURE.open(encoding="utf-8", newline="") as f:
        header, *body = list(csv.reader(f))
    return header, body


def write_csv(path: Path, header: list[str], body: list[list[str]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows([header, *body])
    return path


def count(conn: sqlite3.Connection, table: str) -> int:
    n: int = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    return n


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[tuple[sqlite3.Connection, Path]]:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    conn = connect(data_dir / LEDGER_FILE)
    migrate(conn)
    yield conn, data_dir
    conn.close()


# ---------------------------------------------------------------- the three import scenarios
def test_first_import_adds_all_rows(ledger: tuple[sqlite3.Connection, Path]) -> None:
    conn, data_dir = ledger
    _, body = fixture_records()
    res = import_file(conn, FIXTURE, data_dir)
    assert (res.rows_read, res.rows_added, res.rows_skipped) == (len(body), len(body), 0)
    assert count(conn, "raw_rows") == len(body)
    cols = "file_name, sha256, importer, rows_read, rows_added, rows_skipped"
    row = conn.execute(f"SELECT {cols} FROM imports").fetchone()
    assert row == ("revolut_sample.csv", res.sha256, "revolut", len(body), len(body), 0)


def test_second_import_adds_nothing(ledger: tuple[sqlite3.Connection, Path]) -> None:
    conn, data_dir = ledger
    import_file(conn, FIXTURE, data_dir)
    res = import_file(conn, FIXTURE, data_dir)
    assert res.already_imported
    assert res.rows_added == 0
    assert count(conn, "imports") == 1


def test_same_rows_in_a_new_file_add_nothing(ledger: tuple[sqlite3.Connection, Path], tmp_path: Path) -> None:
    # the same rows in another column order and line ending: a different file, but no new row
    conn, data_dir = ledger
    header, body = fixture_records()
    order = list(reversed(range(len(header))))
    with (tmp_path / "again.csv").open("w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\r\n").writerows([[r[i] for i in order] for r in [header, *body]])
    import_file(conn, FIXTURE, data_dir)
    res = import_file(conn, tmp_path / "again.csv", data_dir)
    assert not res.already_imported
    assert (res.rows_added, res.rows_skipped) == (0, len(body))
    assert count(conn, "imports") == 2


def test_overlapping_file_adds_only_new_rows(ledger: tuple[sqlite3.Connection, Path], tmp_path: Path) -> None:
    conn, data_dir = ledger
    header, body = fixture_records()
    half = len(body) // 2
    first = write_csv(tmp_path / "first.csv", header, body[: half + 20])  # overlap of 20 rows
    second = write_csv(tmp_path / "second.csv", header, body[half:])
    assert import_file(conn, first, data_dir).rows_added == half + 20
    res = import_file(conn, second, data_dir)
    assert (res.rows_read, res.rows_added, res.rows_skipped) == (len(body) - half, len(body) - half - 20, 20)
    assert count(conn, "raw_rows") == len(body)
    # a full export after both halves adds nothing
    assert import_file(conn, FIXTURE, data_dir).rows_added == 0


# ---------------------------------------------------------------- row keys and identical rows (DAT-02)
def test_identical_rows_in_one_file_are_all_kept(ledger: tuple[sqlite3.Connection, Path], tmp_path: Path) -> None:
    conn, data_dir = ledger
    header, body = fixture_records()
    twice = write_csv(tmp_path / "twice.csv", header, [body[0], body[1], body[0]])
    assert import_file(conn, twice, data_dir).rows_added == 3
    keys = [k for (k,) in conn.execute("SELECT row_key FROM raw_rows ORDER BY line_no")]
    assert keys[0].endswith(":1")
    assert keys[2] == keys[0][:-1] + "2"
    # an overlapping export with one copy adds nothing; one with three copies adds the third
    assert import_file(conn, write_csv(tmp_path / "once.csv", header, [body[0]]), data_dir).rows_added == 0
    thrice = write_csv(tmp_path / "thrice.csv", header, [body[0]] * 3)
    assert import_file(conn, thrice, data_dir).rows_added == 1


def load_legacy() -> ModuleType:
    spec = importlib.util.spec_from_file_location("spending_report", ROOT / "legacy" / "spending_report.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_row_keys_start_with_the_v0_row_id() -> None:
    legacy = load_legacy()
    v0_ids = list(legacy.load_csv(FIXTURE)["id"])
    rows = RevolutImporter().parse(FIXTURE)
    assert [r.row_key.split(":")[0] for r in rows] == v0_ids


# ---------------------------------------------------------------- the kept file and the raw rows (DAT-03)
def test_file_is_kept_unchanged_under_its_sha256(ledger: tuple[sqlite3.Connection, Path]) -> None:
    conn, data_dir = ledger
    res = import_file(conn, FIXTURE, data_dir)
    sha = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    assert res.sha256 == sha
    stored = data_dir / "imports" / f"{sha}.csv"
    assert stored.read_bytes() == FIXTURE.read_bytes()
    assert conn.execute("SELECT stored_path FROM imports").fetchone() == (f"imports/{sha}.csv",)


def test_raw_rows_keep_the_original_strings(ledger: tuple[sqlite3.Connection, Path]) -> None:
    conn, data_dir = ledger
    header, body = fixture_records()
    import_file(conn, FIXTURE, data_dir)
    stored = [json.loads(d) for (d,) in conn.execute("SELECT data FROM raw_rows ORDER BY line_no")]
    assert [list(d) for d in stored] == [header] * len(body)  # columns in file order
    assert [list(d.values()) for d in stored] == body
    assert [n for (n,) in conn.execute("SELECT line_no FROM raw_rows ORDER BY id")] == list(range(2, len(body) + 2))


# ---------------------------------------------------------------- accounts (DAT-05)
def test_accounts_are_created_once(ledger: tuple[sqlite3.Connection, Path], tmp_path: Path) -> None:
    conn, data_dir = ledger
    res = import_file(conn, FIXTURE, data_dir)
    expected = {("EUR Current", "current", "EUR"), ("EUR Savings", "savings", "EUR"),
                ("RON Current", "current", "RON"), ("RON Savings", "savings", "RON")}  # fmt: skip
    assert set(conn.execute("SELECT name, type, currency FROM accounts WHERE bank = 'revolut'")) == expected
    assert sorted(res.accounts_created) == sorted(name for name, _, _ in expected)
    again = import_file(conn, write_csv(tmp_path / "copy.csv", *fixture_records()), data_dir)
    assert again.accounts_created == []
    assert count(conn, "accounts") == 4


def test_unknown_product_rejects_the_whole_file(ledger: tuple[sqlite3.Connection, Path], tmp_path: Path) -> None:
    conn, data_dir = ledger
    header, body = fixture_records()
    bad = [*body[:5], [("Deposit" if c == "Product" else v) for c, v in zip(header, body[5], strict=True)]]
    with pytest.raises(ImportFileError, match="unknown Revolut product 'Deposit'"):
        import_file(conn, write_csv(tmp_path / "bad.csv", header, bad), data_dir)
    assert [count(conn, t) for t in ("accounts", "imports", "raw_rows")] == [0, 0, 0]
    assert not (data_dir / "imports").exists()


# ---------------------------------------------------------------- format checks and text repair (DAT-06)
def test_wrong_columns_are_rejected(ledger: tuple[sqlite3.Connection, Path], tmp_path: Path) -> None:
    conn, data_dir = ledger
    other = write_csv(tmp_path / "other.csv", ["Date", "Amount"], [["2024-01-01", "5"]])
    assert not RevolutImporter().detect(other)
    with pytest.raises(ImportFileError, match="no importer recognises"):
        find_importer(other)
    with pytest.raises(ImportFileError, match=r"missing columns: \['Type', 'Product'"):
        RevolutImporter().parse(other)
    with pytest.raises(ImportFileError):
        import_file(conn, other, data_dir)
    assert count(conn, "imports") == 0


def test_ragged_row_is_rejected(tmp_path: Path) -> None:
    header, body = fixture_records()
    with pytest.raises(ImportFileError, match="row 3: 9 fields"):
        RevolutImporter().parse(write_csv(tmp_path / "ragged.csv", header, [body[0], body[1][:-1]]))


def test_detects_the_fixture_with_a_byte_order_mark(tmp_path: Path) -> None:
    bom = tmp_path / "bom.csv"
    bom.write_bytes(b"\xef\xbb\xbf" + FIXTURE.read_bytes())
    assert isinstance(find_importer(bom), RevolutImporter)
    assert list(RevolutImporter().parse(bom)[0].data) == fixture_records()[0]


def test_text_repair_is_applied_by_clean_not_stored() -> None:
    assert repair_text("CafÃ© BraÈ™ov") == "Café Brașov"
    assert repair_text("Café") == "Café"  # already fine: unchanged
    assert repair_text("plain") == "plain"
    raw = dict.fromkeys(COLUMNS, "") | {"Description": "CafÃ©"}
    cleaned = RevolutImporter().clean(raw)
    assert cleaned["Description"] == "Café"
    assert raw["Description"] == "CafÃ©"


# ---------------------------------------------------------------- the command line
def test_finex_import(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data_dir = tmp_path / "data"
    _, body = fixture_records()
    assert main(["import", str(FIXTURE), "--data-dir", str(data_dir)]) == 0
    out = capsys.readouterr().out
    assert f"{len(body)} rows read, {len(body)} added, 0 already in the ledger" in out
    assert "Accounts created: EUR Current" in out
    assert main(["import", str(FIXTURE), "--data-dir", str(data_dir)]) == 0
    assert "already imported" in capsys.readouterr().out
    with sqlite3.connect(data_dir / LEDGER_FILE) as c:
        assert c.execute("SELECT count(*) FROM raw_rows").fetchone() == (len(body),)
    c.close()


def test_finex_import_reports_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["import", str(tmp_path / "missing.csv"), "--data-dir", str(tmp_path)]) == 1
    assert "no such file" in capsys.readouterr().err
    other = write_csv(tmp_path / "other.csv", ["Date"], [["x"]])
    assert main(["import", str(other), "--data-dir", str(tmp_path)]) == 1
    assert "no importer recognises" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("text", "canonical"),
    [
        ("2023-05-31 3:13:04", "2023-05-31 03:13:04"),  # Revolut writes single-digit hours
        ("2023-05-31 03:13:04", "2023-05-31 03:13:04"),
        ("2023-05-31 13:13", "2023-05-31 13:13:00"),
        ("2023-05-31T00:00:59", "2023-05-31 00:00:59"),
    ],
)
def test_timestamps_revolut_writes(text: str, canonical: str) -> None:
    from finance_explorer.importers.base import parse_timestamp

    assert parse_timestamp(text) == canonical


@pytest.mark.parametrize("text", ["31-05-23 3:13", "2023-13-01 10:00", "2023-05-31 25:00", "2023-05-31", ""])
def test_unreadable_timestamps_are_rejected(text: str) -> None:
    from finance_explorer.importers.base import parse_timestamp

    with pytest.raises(ValueError, match="unreadable date-time"):
        parse_timestamp(text)
