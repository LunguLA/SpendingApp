"""``reimbursements``: net friends' payments against the expense they cover (ENR-05).

Port of v0 ``match_reimbursements``. Reimbursements are taken in Started order. Each is matched
to an eligible expense (category in ``reimbursement.eligible_categories``) that started no later
than it and at most ``window_days`` before, with enough left uncovered. Preferred, in order:
the same day, within 2 days, within a week, then older; the same trip; the smallest leftover.
``overrides.<id>.match_to`` forces the target (an empty value forces no match).

Each match is a ``reimbursement`` link (from the reimbursement to the expense, with the amount).
A reimbursement with no match stays unlinked; the ``ledger`` view shows it as a settlement.
Payments the ``housing`` step linked as rent contributions are not reimbursements.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta

from finance_explorer.enrichment.base import Rules, Step
from finance_explorer.enrichment.frame import Tx, counted

NAME = "reimbursements"


def bucket(days: int) -> int:
    return 0 if days == 0 else 1 if days <= 2 else 2 if days <= 7 else 3


class Reimbursements(Step):
    name = NAME
    depends_on = ("classify", "exchanges", "trips", "housing")
    outputs = ("links[reimbursement]",)

    def run(self, conn: sqlite3.Connection, rules: Rules) -> str:
        conn.execute("DELETE FROM links WHERE step = ?", (NAME,))
        cfg = rules["reimbursement"]
        window = timedelta(days=cfg["window_days"])
        rows = counted(conn)
        housing = {f for (f,) in conn.execute("SELECT from_id FROM links WHERE kind = 'housing'")}
        eligible = [r for r in rows if r.flow == "expense" and r.category in cfg["eligible_categories"]]
        remaining = {r.id: r.cost_eur for r in eligible}
        forced = {rid: ov.get("match_to") for rid, ov in rules.get("overrides", {}).items() if "match_to" in ov}
        by_legacy = {r.legacy_id: r for r in rows}

        links: list[tuple[int, int, float, str]] = []
        todo = sorted((r for r in rows if r.flow == "reimbursement" and r.id not in housing), key=lambda r: r.started)
        for r in todo:
            amt = r.amount_eur
            target: Tx | None = None
            if r.legacy_id in forced:
                target = by_legacy.get(forced[r.legacy_id] or "")
            else:
                lo = r.sday - window
                cands = [
                    c for c in eligible if c.sday >= lo and c.started <= r.started and remaining[c.id] >= amt - 0.005
                ]
                if cands:
                    def score(c: Tx, r: Tx = r, amt: float = amt) -> tuple[int, int, float]:
                        trip_miss = int(c.trip_id != r.trip_id) if r.trip_id else 1
                        return bucket((r.sday - c.sday).days), trip_miss, remaining[c.id] - amt

                    target = min(cands, key=score)  # first of the best, in file order
            if target is not None:
                if target.id in remaining:
                    remaining[target.id] -= amt
                links.append((r.id, target.id, amt, NAME))
        conn.executemany(
            "INSERT INTO links (kind, from_id, to_id, amount_eur, step) VALUES ('reimbursement', ?, ?, ?, ?)", links
        )
        return f"{len(todo)} reimbursements: {len(links)} matched, {len(todo) - len(links)} settlements"
