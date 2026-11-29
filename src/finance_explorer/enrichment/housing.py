"""``housing``: a flatmate's payments near rent become their share of the rent (ENR-06).

Port of v0 ``housing_contributions``. A payment from ``housing_contribution.person`` is a
contribution when it is at least ``min_near_rent`` and within ``window_days`` of a rent payment,
or at least ``min_any_time``. It is linked to the nearest rent payment (the earliest one on a
tie), which it reduces; the ``ledger`` view shows it as its own line, ``housing_contribution``
in ``Housing – rent``, so my share is computed in the open.
"""

from __future__ import annotations

import sqlite3

from finance_explorer.enrichment.base import Rules, Step
from finance_explorer.enrichment.classify import norm_key
from finance_explorer.enrichment.frame import counted

NAME = "housing"


class Housing(Step):
    name = NAME
    depends_on = ("classify", "exchanges")
    outputs = ("links[housing]",)

    def run(self, conn: sqlite3.Connection, rules: Rules) -> str:
        conn.execute("DELETE FROM links WHERE step = ?", (NAME,))
        hc = rules.get("housing_contribution")
        if not hc:
            return "no housing_contribution in the rules"
        rows = counted(conn)
        rent = sorted(
            (r for r in rows if r.category in hc["rent_categories"] and r.flow == "expense"), key=lambda r: r.sday
        )
        person = norm_key(hc["person"])
        links = []
        for r in rows:
            if not rent:
                break
            if r.flow != "reimbursement" or norm_key(r.person) != person:
                continue
            nearest = min(rent, key=lambda x: abs((x.sday - r.sday).days))  # first of the closest
            near = abs((nearest.sday - r.sday).days) <= hc["window_days"]
            if (near and r.amount_eur >= hc["min_near_rent"]) or r.amount_eur >= hc["min_any_time"]:
                links.append((r.id, nearest.id, r.amount_eur, NAME))
        conn.executemany(
            "INSERT INTO links (kind, from_id, to_id, amount_eur, step) VALUES ('housing', ?, ?, ?, ?)", links
        )
        return f"{len(links)} rent contributions"
