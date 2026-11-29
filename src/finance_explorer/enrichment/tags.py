"""``tags``: extra labels, many per transaction (ENR-08). New in M0; v0 has no tags.

- ``travel``: every row that shows a trip;
- ``one-off``: every row whose final category is in ``excluded_from_daily_spending`` or
  ``excluded_from_monthly_spending`` (by default Education, Deposits, crypto);
- manual tags from the rules win: ``"tags": {"<row id>": {"add": ["shared"], "remove": ["travel"]}}``.

The final category is the ledger's (after housing and reimbursement matching), the one v0's
analyses use, so the report can compute daily spending from the ``one-off`` tag instead.
"""

from __future__ import annotations

import sqlite3

from finance_explorer.enrichment.base import Rules, Step, StepError

TRAVEL, ONE_OFF = "travel", "one-off"


class Tags(Step):
    name = "tags"
    depends_on = ("trips", "housing", "reimbursements")
    outputs = ("tags",)

    def run(self, conn: sqlite3.Connection, rules: Rules) -> str:
        conn.execute("DELETE FROM tags")
        one_off = {*rules.get("excluded_from_daily_spending", []), *rules.get("excluded_from_monthly_spending", [])}
        tags: dict[tuple[int, str], str] = {}
        rows = conn.execute("SELECT id, legacy_id, category, trip FROM ledger ORDER BY id").fetchall()
        for tid, _, category, trip in rows:
            if trip is not None:
                tags[tid, TRAVEL] = "trip"
            if category in one_off:
                tags[tid, ONE_OFF] = "category"

        by_legacy = {legacy: tid for tid, legacy, _, _ in rows}
        for rid, edit in rules.get("tags", {}).items():
            if not isinstance(edit, dict) or set(edit) - {"add", "remove"}:
                raise StepError(f'rules: tags.{rid} must look like {{"add": [...], "remove": [...]}}')
            tid = by_legacy.get(rid)
            if tid is None:
                continue
            for tag in edit.get("remove", []):
                tags.pop((tid, tag), None)
            for tag in edit.get("add", []):
                tags[tid, tag] = "rule"

        conn.executemany(
            "INSERT INTO tags (transaction_id, tag, source) VALUES (?, ?, ?)",
            [(tid, tag, src) for (tid, tag), src in sorted(tags.items())],
        )
        travel = sum(tag == TRAVEL for _, tag in tags)
        once = sum(tag == ONE_OFF for _, tag in tags)
        return f"{len(tags)} tags ({travel} travel, {once} one-off)"
