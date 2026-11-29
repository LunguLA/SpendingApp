"""The ``finex`` command line."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from finance_explorer import __version__
from finance_explorer.db import MigrationError, connect, migrate
from finance_explorer.enrichment import STEPS, StepError, rebuild
from finance_explorer.importers import ImportFileError
from finance_explorer.importing import LEDGER_FILE, import_file

DEFAULT_DATA_DIR = Path("data")
DEFAULT_RULES = Path("legacy/rules.json")  # where v0 keeps it; private, git-ignored


def _not_implemented(args: argparse.Namespace) -> int:
    print(f"finex {args.command}: not implemented yet")
    return 1


def _import(args: argparse.Namespace) -> int:
    path: Path = args.csv
    data_dir: Path = args.data_dir
    if not path.is_file():
        print(f"finex import: no such file: {path}", file=sys.stderr)
        return 1
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        conn = connect(data_dir / LEDGER_FILE)
        try:
            migrate(conn)
            res = import_file(conn, path, data_dir)
        finally:
            conn.close()
    except (ImportFileError, MigrationError) as exc:
        print(f"finex import: {exc}", file=sys.stderr)
        return 1
    if res.already_imported:
        print(f"{res.file_name}: this file was already imported (import #{res.import_id}); nothing added.")
        return 0
    print(
        f"{res.file_name} ({res.importer}): {res.rows_read} rows read, {res.rows_added} added, "
        f"{res.rows_skipped} already in the ledger. Kept as {data_dir / res.stored_path}"
    )
    if res.accounts_created:
        print(f"Accounts created: {', '.join(res.accounts_created)}")
    return 0


def _rebuild(args: argparse.Namespace) -> int:
    data_dir: Path = args.data_dir
    rules_path: Path = args.rules
    ledger = data_dir / LEDGER_FILE
    if not ledger.is_file():
        print(f"finex rebuild: no ledger at {ledger}; run finex import first", file=sys.stderr)
        return 1
    try:
        rules = json.loads(rules_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"finex rebuild: cannot read rules {rules_path}: {exc}", file=sys.stderr)
        return 1
    try:
        conn = connect(ledger)
        try:
            migrate(conn)
            runs = rebuild(conn, rules, only=args.step)
        finally:
            conn.close()
    except (StepError, MigrationError) as exc:
        print(f"finex rebuild: {exc}; nothing was changed", file=sys.stderr)
        return 1
    for run in runs:
        print(f"{run.name}: {run.summary}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="finex",
        description="Finance explorer: import bank exports into a local ledger and analyse them.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--data-dir", type=Path, default=DEFAULT_DATA_DIR,
        help=f"where the ledger and the kept import files live (default: {DEFAULT_DATA_DIR})",
    )  # fmt: skip

    p = sub.add_parser("import", parents=[common], help="import a bank export into the ledger (DAT-01..03)")
    p.add_argument("csv", type=Path, help="the export file, e.g. a combined Revolut EUR + RON CSV")
    p.set_defaults(func=_import)

    p = sub.add_parser(
        "rebuild", parents=[common], help="recreate every derived result from the kept files and the rules (DAT-04)"
    )
    p.add_argument(
        "--step", choices=[s.name for s in STEPS],
        help="run only this enrichment step and the steps that depend on it",
    )  # fmt: skip
    p.add_argument("--rules", type=Path, default=DEFAULT_RULES, help=f"the rules file (default: {DEFAULT_RULES})")
    p.set_defaults(func=_rebuild)

    p = sub.add_parser("report", parents=[common], help="write the HTML report from the ledger")
    p.set_defaults(func=_not_implemented)

    p = sub.add_parser("check", parents=[common], help="print the data-check report (DAT-08)")
    p.set_defaults(func=_not_implemented)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
