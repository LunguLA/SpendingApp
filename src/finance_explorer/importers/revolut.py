"""The combined Revolut EUR + RON CSV export (port of ``load_csv`` in legacy/spending_report.py)."""

from __future__ import annotations

import csv
import re
from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar

from finance_explorer.importers.base import (
    AccountSpec,
    AccountType,
    Importer,
    ImportFileError,
    Movement,
    RawRow,
    parse_timestamp,
    repair_text,
    row_hash,
    to_minor,
    with_occurrence,
)

COLUMNS = ["Type", "Product", "Started Date", "Completed Date", "Description",
           "Amount", "Fee", "Currency", "State", "Balance"]  # fmt: skip
PRODUCTS: dict[str, AccountType] = {"Current": "current", "Savings": "savings"}
DEFAULT_CURRENCIES = ("EUR", "RON")
CURRENCY = re.compile(r"^[A-Z]{3}$")
TEXT_COLUMNS = ("Description",)  # v0 repairs only the description


class RevolutImporter(Importer):
    name: ClassVar[str] = "revolut"
    bank: ClassVar[str] = "revolut"

    def detect(self, path: Path) -> bool:
        try:
            with path.open(encoding="utf-8-sig", newline="") as f:
                header = next(csv.reader(f), [])
        except (OSError, UnicodeDecodeError, csv.Error):
            return False
        return sorted(header) == sorted(COLUMNS)

    def parse(self, path: Path) -> list[RawRow]:
        try:
            with path.open(encoding="utf-8-sig", newline="") as f:
                records = [r for r in csv.reader(f) if r]
        except UnicodeDecodeError as exc:
            raise ImportFileError(f"{path.name} is not UTF-8 text: {exc}") from exc
        except csv.Error as exc:
            raise ImportFileError(f"{path.name} is not a readable CSV file: {exc}") from exc
        if not records:
            raise ImportFileError(f"{path.name} is empty")

        header, body = records[0], records[1:]
        if sorted(header) != sorted(COLUMNS):
            missing = [c for c in COLUMNS if c not in header]
            extra = [c for c in header if c not in COLUMNS]
            raise ImportFileError(
                f"{path.name} does not look like the combined Revolut export.\n"
                f"  missing columns: {missing or 'none'}\n  unexpected columns: {extra or 'none'}"
            )

        datas: list[dict[str, str]] = []
        for i, values in enumerate(body, start=2):
            if len(values) != len(header):
                raise ImportFileError(f"{path.name}, row {i}: {len(values)} fields, expected {len(header)}")
            datas.append(dict(zip(header, values, strict=True)))
        # hashed in the canonical column order, so the key (and the v0 id) does not depend on column order
        keys = with_occurrence([row_hash(d[c] for c in COLUMNS) for d in datas])
        return [RawRow(line_no=i, row_key=k, data=d) for i, (k, d) in enumerate(zip(keys, datas, strict=True), 2)]

    def default_accounts(self) -> list[AccountSpec]:
        return [self._account(product, cur) for cur in DEFAULT_CURRENCIES for product in PRODUCTS]

    def account_for(self, data: Mapping[str, str]) -> AccountSpec:
        product, cur = data["Product"], data["Currency"]
        if product not in PRODUCTS:
            raise ImportFileError(f"unknown Revolut product {product!r}; expected one of {sorted(PRODUCTS)}")
        if not CURRENCY.match(cur):
            raise ImportFileError(f"unreadable currency {cur!r}")
        return self._account(product, cur)

    def clean(self, data: Mapping[str, str]) -> dict[str, str]:
        out = dict(data)
        for c in TEXT_COLUMNS:
            out[c] = repair_text(out[c])
        return out

    def normalise(self, data: Mapping[str, str]) -> Movement:
        d = self.clean(data)
        return Movement(
            account=self.account_for(d),
            type=d["Type"],
            started_at=parse_timestamp(d["Started Date"]),
            completed_at=parse_timestamp(d["Completed Date"]) if d["Completed Date"].strip() else None,
            amount_minor=to_minor(d["Amount"]),
            fee_minor=to_minor(d["Fee"]) if d["Fee"].strip() else 0,  # v0: a missing fee is 0
            balance_minor=to_minor(d["Balance"]) if d["Balance"].strip() else None,
            currency=d["Currency"],
            description=d["Description"],
            state=d["State"],
        )

    def _account(self, product: str, currency: str) -> AccountSpec:
        return AccountSpec(bank=self.bank, name=f"{currency} {product}", type=PRODUCTS[product], currency=currency)
