"""Bank importers. Add a new format by writing an :class:`Importer` and listing it in ``IMPORTERS`` (DAT-07)."""

from __future__ import annotations

from pathlib import Path

from finance_explorer.importers.base import AccountSpec, Importer, ImportFileError, Movement, RawRow, repair_text
from finance_explorer.importers.revolut import RevolutImporter

IMPORTERS: list[Importer] = [RevolutImporter()]


def by_name(name: str) -> Importer:
    """The importer that wrote ``raw_rows.importer = name``."""
    for imp in IMPORTERS:
        if imp.name == name:
            return imp
    raise ImportFileError(f"no importer called {name!r} (known: {[i.name for i in IMPORTERS]})")


def find_importer(path: Path) -> Importer:
    """The importer that recognises the file; raises :class:`ImportFileError` if none or several do."""
    matches = [imp for imp in IMPORTERS if imp.detect(path)]
    if not matches:
        raise ImportFileError(f"{path.name}: no importer recognises this file (known: {[i.name for i in IMPORTERS]})")
    if len(matches) > 1:
        raise ImportFileError(f"{path.name}: several importers recognise this file: {[i.name for i in matches]}")
    return matches[0]


__all__ = [
    "IMPORTERS",
    "AccountSpec",
    "ImportFileError",
    "Importer",
    "Movement",
    "RawRow",
    "by_name",
    "find_importer",
    "repair_text",
]
