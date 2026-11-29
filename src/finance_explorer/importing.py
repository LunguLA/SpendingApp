"""``finex import``: keep the file, store its new rows, record the import (DAT-01..03, DAT-05).

Layout under the data directory (``data/`` by default, git-ignored):

- ``ledger.sqlite`` — the ledger (ADR-001);
- ``imports/<sha256><suffix>`` — every imported file, byte for byte as it was given.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from finance_explorer.importers import Importer, find_importer
from finance_explorer.importers.base import AccountSpec

LEDGER_FILE = "ledger.sqlite"
IMPORTS_DIR = "imports"


@dataclass(frozen=True)
class ImportResult:
    import_id: int
    file_name: str
    importer: str
    sha256: str
    stored_path: str  # relative to the data directory
    rows_read: int
    rows_added: int
    rows_skipped: int
    already_imported: bool = False  # the very same file was imported before; nothing was read
    accounts_created: list[str] = field(default_factory=list)


def ensure_accounts(conn: sqlite3.Connection, specs: list[AccountSpec]) -> list[str]:
    """Create the accounts that do not exist yet; returns the names created."""
    created = []
    for spec in dict.fromkeys(specs):  # unique, in order
        cur = conn.execute(
            "INSERT INTO accounts (bank, name, type, currency) VALUES (?, ?, ?, ?) ON CONFLICT (bank, name) DO NOTHING",
            (spec.bank, spec.name, spec.type, spec.currency),
        )
        if cur.rowcount:
            created.append(spec.name)
    return created


def import_file(
    conn: sqlite3.Connection, path: Path, data_dir: Path, importer: Importer | None = None
) -> ImportResult:
    """Import one export into a migrated ledger. All or nothing: on any error the ledger is unchanged."""
    content = path.read_bytes()
    sha = hashlib.sha256(content).hexdigest()

    prev = conn.execute(
        "SELECT id, importer, stored_path, rows_read FROM imports WHERE sha256 = ?", (sha,)
    ).fetchone()
    if prev is not None:
        import_id, name, stored, rows_read = prev
        return ImportResult(import_id, path.name, name, sha, stored, rows_read, 0, rows_read, already_imported=True)

    imp = importer or find_importer(path)
    rows = imp.parse(path)
    accounts = imp.default_accounts() + [imp.account_for(r.data) for r in rows]  # unknown account -> error now
    stored_rel = f"{IMPORTS_DIR}/{sha}{path.suffix.lower()}"
    stamp = datetime.now(UTC).isoformat(timespec="seconds")

    with conn:  # one transaction: commit on success, roll back on any exception
        created = ensure_accounts(conn, accounts)
        import_id = conn.execute(
            "INSERT INTO imports (file_name, sha256, stored_path, importer, imported_at, rows_read, rows_added,"
            " rows_skipped) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
            (path.name, sha, stored_rel, imp.name, stamp, len(rows), len(rows)),
        ).lastrowid
        assert import_id is not None
        before = conn.total_changes
        conn.executemany(
            "INSERT INTO raw_rows (import_id, importer, row_key, line_no, data) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT (importer, row_key) DO NOTHING",
            [(import_id, imp.name, r.row_key, r.line_no, json.dumps(r.data, ensure_ascii=False)) for r in rows],
        )
        added = conn.total_changes - before
        conn.execute(
            "UPDATE imports SET rows_added = ?, rows_skipped = ? WHERE id = ?", (added, len(rows) - added, import_id)
        )
        # keep the file before committing; if this fails the import is rolled back
        stored = data_dir / stored_rel
        if not stored.exists():  # same name means same content
            stored.parent.mkdir(parents=True, exist_ok=True)
            tmp = stored.with_suffix(stored.suffix + ".part")
            tmp.write_bytes(content)
            tmp.replace(stored)

    return ImportResult(import_id, path.name, imp.name, sha, stored_rel, len(rows), added, len(rows) - added,
                        accounts_created=created)  # fmt: skip
