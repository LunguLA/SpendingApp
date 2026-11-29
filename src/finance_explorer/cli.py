"""The ``finex`` command line."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from finance_explorer import __version__


def _not_implemented(args: argparse.Namespace) -> int:
    print(f"finex {args.command}: not implemented yet")
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="finex",
        description="Finance explorer: import bank exports into a local ledger and analyse them.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    p = sub.add_parser("import", help="import a bank export into the ledger (DAT-01..03)")
    p.add_argument("csv", type=Path, help="the export file, e.g. a combined Revolut EUR + RON CSV")
    p.set_defaults(func=_not_implemented)

    p = sub.add_parser("rebuild", help="recreate every derived result from the kept files and the rules (DAT-04)")
    p.set_defaults(func=_not_implemented)

    p = sub.add_parser("report", help="write the HTML report from the ledger")
    p.set_defaults(func=_not_implemented)

    p = sub.add_parser("check", help="print the data-check report (DAT-08)")
    p.set_defaults(func=_not_implemented)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
