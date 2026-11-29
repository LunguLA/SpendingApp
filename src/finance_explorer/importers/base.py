"""The importer interface: recognise a bank export and parse it into raw rows (DAT-01, DAT-02).

An importer never changes what the bank wrote. :meth:`Importer.parse` returns every row with its
original column names and strings, plus a row key; cleaning (text repair, DAT-06) is a separate
step, :meth:`Importer.clean`, applied when rows are normalised into transactions.
"""

from __future__ import annotations

import hashlib
import re
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import ClassVar, Literal

AccountType = Literal["current", "savings", "broker", "crypto_wallet", "physical_asset"]


class ImportFileError(ValueError):
    """The file cannot be imported (unreadable, or not the format the importer expects)."""


@dataclass(frozen=True)
class AccountSpec:
    """An account rows belong to (DAT-05), created on import if missing."""

    bank: str
    name: str
    type: AccountType
    currency: str


@dataclass(frozen=True)
class RawRow:
    """One original row: ``data`` holds the exact column names and strings, in file order."""

    line_no: int  # 1-based line in the file, the header being line 1
    row_key: str  # row hash + ":" + occurrence number of that hash within the file
    data: Mapping[str, str]


@dataclass(frozen=True)
class Movement:
    """A raw row read into typed fields: what ``normalise`` writes to ``transactions``."""

    account: AccountSpec
    type: str
    started_at: str  # ISO "YYYY-MM-DD HH:MM:SS"
    completed_at: str | None
    amount_minor: int  # signed cents: negative = money out
    fee_minor: int
    balance_minor: int | None
    currency: str
    description: str  # repaired text (DAT-06)
    state: str


TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"
_MONEY = re.compile(r"^-?\d+(\.\d{1,2})?$")


_TIMESTAMP = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?$")


def parse_timestamp(s: str) -> str:
    """A date-time in the canonical form 'YYYY-MM-DD HH:MM:SS'; ValueError otherwise.

    Accepts what Revolut writes: year first, the hour with or without a leading zero
    ('2023-05-31 3:13:04'), seconds optional. Day-first dates ('31-05-23 3:13', an Excel
    re-save) are rejected: the order would have to be guessed.
    """
    m = _TIMESTAMP.match(s.strip())
    try:
        if m is None:
            raise ValueError
        y, mo, d, h, mi, sec = (int(g) if g else 0 for g in m.groups())
        return datetime(y, mo, d, h, mi, sec).strftime(TIMESTAMP_FORMAT)
    except ValueError:
        raise ValueError(f"unreadable date-time {s!r}; expected YYYY-MM-DD H:MM[:SS]") from None


def to_minor(s: str) -> int:
    """A decimal string with at most 2 decimals ('-12.5') as integer cents (-1250); ValueError otherwise."""
    if not _MONEY.match(s.strip()):
        raise ValueError(f"unreadable amount {s!r}; expected e.g. -12.34")
    try:
        return int(Decimal(s.strip()) * 100)
    except InvalidOperation:  # pragma: no cover - the pattern already guards this
        raise ValueError(f"unreadable amount {s!r}") from None


def row_hash(values: Iterable[str]) -> str:
    """The v0 row id: first 12 hex chars of sha1 over the values joined by '|'."""
    return hashlib.sha1("|".join(values).encode("utf-8")).hexdigest()[:12]


def with_occurrence(hashes: Sequence[str]) -> list[str]:
    """Turn row hashes into row keys: ``hash:1`` for the first copy in the file, ``hash:2`` for the next.

    Two genuinely identical rows in one export are both kept. A later, overlapping export
    yields the same keys for the rows it shares, so they are skipped (DAT-02).
    """
    seen: Counter[str] = Counter()
    keys = []
    for h in hashes:
        seen[h] += 1
        keys.append(f"{h}:{seen[h]}")
    return keys


def repair_text(s: str) -> str:
    """Repair UTF-8 text that was decoded as cp1252/Latin-1, e.g. 'CafÃ©' -> 'Café' (DAT-06)."""
    if not s or s.isascii():
        return s
    for enc in ("cp1252", "latin-1"):
        try:
            return s.encode(enc).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return s


class Importer(ABC):
    """One bank export format. Importers are stateless; one instance can be reused."""

    name: ClassVar[str]  # stored in imports.importer and raw_rows.importer, e.g. "revolut"
    bank: ClassVar[str]

    @abstractmethod
    def detect(self, path: Path) -> bool:
        """True if the file looks like this importer's format. Must not raise for other files."""

    @abstractmethod
    def parse(self, path: Path) -> list[RawRow]:
        """Every row of the file, unchanged. Raises :class:`ImportFileError` if the file does not fit."""

    @abstractmethod
    def default_accounts(self) -> list[AccountSpec]:
        """Accounts created on the first import even if no row uses them yet."""

    @abstractmethod
    def account_for(self, data: Mapping[str, str]) -> AccountSpec:
        """The account a raw row belongs to. Raises :class:`ImportFileError` for an unknown one."""

    @abstractmethod
    def clean(self, data: Mapping[str, str]) -> dict[str, str]:
        """A copy of the raw row with text repaired (DAT-06); the raw row itself is never changed."""

    @abstractmethod
    def normalise(self, data: Mapping[str, str]) -> Movement:
        """The raw row as typed fields, text repaired. Raises ValueError for a value it cannot read."""
