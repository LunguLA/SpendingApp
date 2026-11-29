"""A tiny migration runner for plain SQL files (ADR-001).

Migrations are files named ``NNN_name.sql`` (e.g. ``001_initial.sql``) in
``finance_explorer/db/migrations``. Each is applied once, in number order, inside
one transaction, and recorded in ``schema_version`` with a checksum of its text.
A migration that was applied and later edited, a gap or duplicate in the numbers,
or a database newer than the code all stop with :class:`MigrationError`.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

MIN_SQLITE = (3, 37, 0)  # STRICT tables
FILE_NAME = re.compile(r"^(\d{3})_([a-z0-9_]+)\.sql$")

SCHEMA_VERSION_DDL = """
CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    checksum    TEXT NOT NULL,
    applied_at  TEXT NOT NULL
) STRICT
"""


class MigrationError(RuntimeError):
    """The database and the migration files do not agree."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str

    @property
    def file_name(self) -> str:
        return f"{self.version:03d}_{self.name}.sql"

    @property
    def checksum(self) -> str:
        # line endings normalised, so a git checkout with CRLF does not look like an edit
        return hashlib.sha256(self.sql.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def _default_source() -> Traversable:
    return resources.files("finance_explorer.db") / "migrations"


def load_migrations(source: Traversable | Path | None = None) -> list[Migration]:
    """Read and validate every ``.sql`` file in ``source`` (default: the packaged migrations)."""
    folder = _default_source() if source is None else source
    found: list[Migration] = []
    for item in folder.iterdir():
        if not item.name.endswith(".sql"):
            continue
        m = FILE_NAME.match(item.name)
        if m is None:
            raise MigrationError(f"badly named migration {item.name!r}: expected NNN_name.sql")
        found.append(Migration(int(m.group(1)), m.group(2), item.read_text(encoding="utf-8")))
    found.sort(key=lambda mig: mig.version)
    versions = [mig.version for mig in found]
    if versions != list(range(1, len(found) + 1)):
        raise MigrationError(f"migration numbers must be 001, 002, ... with no gaps or duplicates: {versions}")
    return found


def connect(path: str | Path, read_only: bool = False) -> sqlite3.Connection:
    """Open the ledger with foreign keys enforced. Does not migrate.

    ``read_only=True`` opens an existing file so that SQLite refuses any write (used by analytics).
    """
    if sqlite3.sqlite_version_info < MIN_SQLITE:
        need = ".".join(map(str, MIN_SQLITE))
        raise MigrationError(f"SQLite {sqlite3.sqlite_version} is too old; {need} or newer is needed")
    uri = f"{Path(path).resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True) if read_only else sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def pending(conn: sqlite3.Connection, migrations: Sequence[Migration] | None = None) -> list[int]:
    """Versions not yet applied to this database (without changing it)."""
    known = load_migrations() if migrations is None else list(migrations)
    has_table = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'").fetchone()
    applied = set(_applied(conn)) if has_table else set()
    return [m.version for m in known if m.version not in applied]


def _applied(conn: sqlite3.Connection) -> dict[int, tuple[str, str]]:
    rows: Iterable[tuple[int, str, str]] = conn.execute("SELECT version, name, checksum FROM schema_version")
    return {version: (name, checksum) for version, name, checksum in rows}


def migrate(conn: sqlite3.Connection, migrations: Sequence[Migration] | None = None) -> list[int]:
    """Apply every migration not yet applied. Returns the versions applied now (empty if up to date)."""
    pending_list = load_migrations() if migrations is None else list(migrations)
    known = {mig.version: mig for mig in pending_list}

    conn.execute(SCHEMA_VERSION_DDL)
    conn.commit()
    applied = _applied(conn)

    for version, (name, checksum) in sorted(applied.items()):
        mig = known.get(version)
        if mig is None:
            raise MigrationError(
                f"the database has migration {version:03d}_{name} but this code does not; "
                "it was made by a newer version of finance_explorer"
            )
        if mig.checksum != checksum:
            raise MigrationError(f"{mig.file_name} was changed after it was applied; add a new migration instead")

    done: list[int] = []
    for mig in pending_list:
        if mig.version in applied:
            continue
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        # name is [a-z0-9_]+, checksum is hex and stamp is ISO, so inlining them is safe
        script = (
            f"BEGIN;\n{mig.sql}\n;\n"
            f"INSERT INTO schema_version (version, name, checksum, applied_at) "
            f"VALUES ({mig.version}, '{mig.name}', '{mig.checksum}', '{stamp}');\n"
            "COMMIT;"
        )
        try:
            conn.executescript(script)
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise MigrationError(f"{mig.file_name} failed and was rolled back: {exc}") from exc
        done.append(mig.version)
    return done
