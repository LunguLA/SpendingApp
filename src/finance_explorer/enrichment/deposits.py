"""``deposits``: pair deposits and booking fees with their refunds (ENR-09). New: v0 only listed them.

Rows in the ``Deposits`` category are money paid (cost > 0) or returned (cost < 0). A returned
row is linked (kind ``deposit``, from the refund to the payment) to:

- the payment named by ``overrides.<refund id>.match_to``, if there is one (an empty value: none);
- otherwise the oldest earlier unpaired payment to the same merchant (accents and case ignored).

Deposits stay out of spending through ``excluded_from_monthly_spending``; pairing only shows
which money came back. Unpaired rows are listed by the data check.
"""

from __future__ import annotations

import sqlite3

from finance_explorer.enrichment.base import Rules, Step
from finance_explorer.enrichment.classify import norm_key
from finance_explorer.enrichment.frame import counted

NAME = "deposits"
CATEGORY = "Deposits"


class Deposits(Step):
    name = NAME
    depends_on = ("classify", "exchanges")
    outputs = ("links[deposit]",)

    def run(self, conn: sqlite3.Connection, rules: Rules) -> str:
        conn.execute("DELETE FROM links WHERE step = ?", (NAME,))
        rows = sorted((r for r in counted(conn) if r.category == CATEGORY), key=lambda r: (r.started, r.id))
        paid = [r for r in rows if r.cost_eur > 0]
        forced = {rid: ov.get("match_to") for rid, ov in rules.get("overrides", {}).items() if "match_to" in ov}
        by_legacy = {r.legacy_id: r for r in paid}
        used: set[int] = set()
        links = []
        returned = [r for r in rows if r.cost_eur < 0]
        for r in returned:
            if r.legacy_id in forced:
                target = by_legacy.get(forced[r.legacy_id] or "")
            else:
                target = next((p for p in paid if p.id not in used and p.started <= r.started
                               and norm_key(p.merchant) == norm_key(r.merchant)), None)  # fmt: skip
            if target is not None:
                used.add(target.id)
                links.append((r.id, target.id, -r.cost_eur, NAME))
        conn.executemany(
            "INSERT INTO links (kind, from_id, to_id, amount_eur, step) VALUES ('deposit', ?, ?, ?, ?)", links
        )
        return f"{len(paid)} paid, {len(returned)} returned, {len(links)} paired"
