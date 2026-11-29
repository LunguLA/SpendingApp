"""``classify``: give every counted transaction a flow and one category (ENR-03, ENR-04).

Port of v0 ``Classifier`` plus the label passes in v0 ``build()``. Precedence, first match wins:

1. exchange, crypto, Revolut fees (patterns and type);
2. card rows: amount rule > exact merchant > merchant pattern > Unrecognised (with suggestion);
3. transfers: own top-up, unidentified user, income rules, counterparties, people,
   company-name hint, else a friend;

then merchant edits also apply to transfers, row-level overrides win over everything, and
people's roles from the rules are applied last. ``rule`` records what decided each row.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from dataclasses import asdict, dataclass
from typing import Any

from finance_explorer.enrichment.base import Rules, Step, first_match, rx

CARD_TYPES = {"Card Payment", "Card Refund", "ATM", "Rev Payment"}
SPEND_FLOWS = {"expense", "refund"}
COMPANY_HINT = re.compile(
    r"\b(b\.?v\.?|bv|nv|ltd|limited|gmbh|s\.?l\.?u?|sa|srl|stichting|via|\.com|bank|foundation|group|groep)\b", re.I
)
COUNTERPARTY_PREFIX = re.compile(r"^(Transfer from |Transfer to |Payment from |To )")
OVERRIDE_FIELDS = ("category", "person", "role", "description", "income_type")


def norm_key(s: str | None) -> str:
    """Upper-case, accent-free key for matching people's names (v0 ``norm_key``)."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip().upper()


def counterparty(description: str) -> str:
    return COUNTERPARTY_PREFIX.sub("", description).strip()


@dataclass
class Label:
    flow: str
    category: str
    rule: str
    merchant: str | None = None
    description: str | None = None
    person: str | None = None
    role: str | None = None
    income_type: str | None = None
    place: str | None = None
    suggestion: str | None = None


@dataclass(frozen=True)
class Row:
    legacy_id: str
    type: str
    description: str
    amount: float  # in the row's currency, as v0 reads it
    currency: str


class Classifier:
    def __init__(self, rules: Rules) -> None:
        self.r = rules
        self.patterns: dict[str, list[str]] = rules["patterns"]
        self.merchants: dict[str, dict[str, Any]] = rules.get("merchants", {})
        self.people: dict[str, dict[str, Any]] = {norm_key(k): v for k, v in rules.get("people", {}).items()}

    def merchant_info(self, name: str, amount: float) -> tuple[dict[str, Any], str]:
        for ar in self.r.get("amount_rules", []):
            if ar["merchant"] == name and abs(abs(amount) - ar["amount"]) < 0.005:
                info = {"category": ar["category"], "description": ar.get("description"),
                        "place": self.merchants.get(name, {}).get("place")}  # fmt: skip
                return info, "amount_rule"
        if name in self.merchants:
            return dict(self.merchants[name]), "merchant"
        for mp in self.r.get("merchant_patterns", []):
            if rx(mp["match"], name):
                return {"category": mp["category"]}, f"merchant_pattern:{mp['match']}"
        return {"category": "Unrecognised"}, "unrecognised"

    def classify(self, row: Row) -> Label:
        d, pats = row.description, self.patterns
        incoming = row.amount > 0

        if first_match(pats["exchange"], d):
            return Label("exchange", "Currency exchange", "pattern:exchange", merchant="Currency exchange")
        if first_match(pats["crypto"], d):
            return Label("investment", "Investments – Crypto", "pattern:crypto", merchant="Revolut crypto",
                         description="Buying/selling crypto with Revolut Digital Assets")  # fmt: skip
        if row.type in ("Fee", "Charge"):
            return Label("expense", "Revolut spending", "type:fee", merchant="Revolut",
                         description=f"Revolut {d.lower()}")  # fmt: skip

        if row.type in CARD_TYPES:
            info, rule = self.merchant_info(d, row.amount)
            return Label("refund" if incoming else "expense", info.get("category", "Unrecognised"), rule,
                         merchant=d, description=info.get("description"), place=info.get("place"),
                         suggestion=info.get("suggestion"))  # fmt: skip

        # ---- transfers and top-ups
        cp = counterparty(d)
        if first_match(pats["own_topup"], d):
            return Label("own_topup", "Own top-ups", "pattern:own_topup", merchant="Top-up from own card",
                         description="Money added from your own external card")  # fmt: skip
        if first_match(pats["unidentified"], d):
            return Label("unidentified_in" if incoming else "expense", "Unidentified person", "pattern:unidentified",
                         merchant="Unidentified Revolut user", person="Unidentified",
                         description="Transfer with another Revolut user whose name the export hides")  # fmt: skip
        if incoming:
            for ir in self.r.get("income_rules", []):
                if rx(ir["match"], cp) and ir.get("currency", row.currency) == row.currency:
                    who = ir.get("person", cp)
                    return Label("income", "Income", f"income_rule:{ir['match']}", merchant=who, person=who,
                                 income_type=ir["income_type"], description=ir["income_type"])  # fmt: skip
        for c in self.r.get("counterparties", []):
            if not rx(c["match"], cp):
                continue
            if (c.get("sign") == "in" and not incoming) or (c.get("sign") == "out" and incoming):
                continue
            rule = f"counterparty:{c['match']}"
            name = c.get("name") or cp
            if c.get("role") == "friend":
                return Label("reimbursement" if incoming else "expense", "Friends – shared costs", rule,
                             merchant=name, person=name, role="friend", description=c.get("description"))  # fmt: skip
            flow = c.get("flow") or (c.get("flow_in") if incoming else None) or ("refund" if incoming else "expense")
            return Label(flow, c["category"], rule, merchant=name, description=c.get("description"),
                         role=c.get("role"))  # fmt: skip

        # ---- a person
        person = self.people.get(norm_key(cp), {})
        name = person.get("name") or cp.title()
        role = person.get("role", "friend")
        if not person and COMPANY_HINT.search(cp):
            return Label("refund" if incoming else "expense", "Unrecognised", "company_hint", merchant=cp,
                         description="Payment to/from a company not yet in the rules")  # fmt: skip
        rule = "person" if person else "person:default_friend"
        if incoming:
            return Label("reimbursement", "Friends – shared costs", rule, merchant=name, person=name, role=role)
        return Label("expense", "Friends – shared costs", rule, merchant=name, person=name, role=role,
                     description=f"Money sent to {name} ({role})")  # fmt: skip


def label_rows(rows: list[Row], rules: Rules) -> list[Label]:
    """Classify, then apply v0's passes in order: merchant edits on transfers, overrides, people roles."""
    clf = Classifier(rules)
    labels = [clf.classify(r) for r in rows]

    merchants: dict[str, dict[str, Any]] = rules.get("merchants", {})
    for row, lab in zip(rows, labels, strict=True):
        if row.type not in CARD_TYPES and lab.flow in SPEND_FLOWS:
            info = merchants.get(lab.merchant or "")
            if info:
                for k in ("category", "description"):
                    if info.get(k):
                        setattr(lab, k, info[k])
                lab.rule += "+merchant"

    by_id: dict[str, list[tuple[Row, Label]]] = {}
    for row, lab in zip(rows, labels, strict=True):
        by_id.setdefault(row.legacy_id, []).append((row, lab))
    for rid, ov in rules.get("overrides", {}).items():
        group = by_id.get(rid)
        if not group:
            continue
        if ov.get("person") and all(lab.category == "Unidentified person" for _, lab in group):
            # an unidentified Revolut user was named in the report
            incoming = all(row.amount > 0 for row, _ in group)
            for _, lab in group:
                lab.flow = "reimbursement" if incoming else "expense"
                lab.category = "Friends – shared costs"
                lab.role = ov.get("role", "friend")
        for k in OVERRIDE_FIELDS:
            if k in ov and ov[k] not in (None, ""):
                for _, lab in group:
                    setattr(lab, k, ov[k])
        if ov.get("person") and any(lab.person is not None for _, lab in group):
            for _, lab in group:
                lab.merchant = ov["person"]
        if any(ov.get(k) not in (None, "") for k in OVERRIDE_FIELDS):  # not for trip / match_to only
            for _, lab in group:
                lab.rule = "override"

    people = {norm_key(k): v for k, v in rules.get("people", {}).items()}
    for lab in labels:
        if lab.person is not None:
            p = people.get(norm_key(lab.person))
            if p:
                lab.role = p.get("role", lab.role)
    return labels


class Classify(Step):
    name = "classify"
    depends_on = ("normalise",)
    outputs = ("classifications",)

    def run(self, conn: sqlite3.Connection, rules: Rules) -> str:
        conn.execute("DELETE FROM classifications")
        found = conn.execute(
            "SELECT id, legacy_id, type, description, amount_minor, currency FROM transactions"
            " WHERE excluded_reason IS NULL ORDER BY id"
        ).fetchall()
        ids = [f[0] for f in found]
        rows = [Row(legacy_id, typ, desc, amount / 100, cur) for _, legacy_id, typ, desc, amount, cur in found]
        labels = label_rows(rows, rules)
        conn.executemany(
            "INSERT INTO classifications (transaction_id, flow, category, merchant, description, person, role,"
            " income_type, place, suggestion, rule) VALUES (:id, :flow, :category, :merchant, :description,"
            " :person, :role, :income_type, :place, :suggestion, :rule)",
            [{"id": tid, **asdict(lab)} for tid, lab in zip(ids, labels, strict=True)],
        )
        unrecognised = sum(lab.category == "Unrecognised" for lab in labels)
        return f"{len(labels)} rows classified ({unrecognised} Unrecognised)"
