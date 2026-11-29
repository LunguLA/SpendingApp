"""Write tests/golden/expected.json: v0's report data for the anonymised fixture.

This is the reference snapshot. It is made by the unmodified v0 script (legacy/spending_report.py)
and must not be regenerated to make a test pass; tests/test_golden.py checks the NEW pipeline
against it. Run from the repository root:

    python tests/golden/make_expected.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

from legacy_reference import FIXTURE, FIXTURE_RULES, load_legacy  # noqa: E402

EXPECTED = ROOT / "tests" / "golden" / "expected.json"
GENERATED = "2000-01-01 00:00"  # a fixed stamp, so the snapshot does not depend on the clock


def v0_snapshot() -> dict[str, object]:
    legacy = load_legacy()
    rules = json.loads(FIXTURE_RULES.read_text(encoding="utf-8"))
    data = legacy.build(FIXTURE, rules)  # exactly what v0's main() does
    df = data.pop("ledger_df")
    data["ledger"] = legacy.ledger_for_html(df)
    data["ledger_cols"] = ["id", "date", "when", "cur", "flow", "category", "merchant", "person", "description",
                           "context", "trip", "amount", "fee", "net_eur", "reimbursed", "net_cost", "matched_to",
                           "suggestion", "original", "type"]  # fmt: skip
    data["generated"] = GENERATED
    snapshot: dict[str, object] = json.loads(json.dumps(legacy.clean(data), ensure_ascii=False, default=str))
    return snapshot


if __name__ == "__main__":
    text = json.dumps(v0_snapshot(), ensure_ascii=False, indent=1, sort_keys=True)
    EXPECTED.write_text(text + "\n", encoding="utf-8")
    print(f"wrote {EXPECTED.relative_to(ROOT)}")
