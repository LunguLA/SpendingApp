"""Run the v0 script (legacy/spending_report.py, unmodified) on the fixture, for parity tests.

``run_legacy`` returns two views of v0's rows, keyed by v0 row id:

- ``before_matching``: the labels right after classification, overrides and people roles, taken
  when v0 calls ``housing_contributions``. This is the state the M0 step-4 steps reproduce.
- ``final``: v0's ledger rows after housing and reimbursement matching, with period, trip,
  match and net-cost columns;

plus v0's trips, recurring payments, deposits list, exclusions and number of exchange pairs.
"""

from __future__ import annotations

import importlib.util
import json
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "revolut_sample.csv"
FIXTURE_RULES = ROOT / "tests" / "fixtures" / "rules.json"
LABELS = ("flow", "category", "merchant", "description", "person", "role", "income_type", "place", "suggestion")
MONEY = ("rate", "amount_eur", "fee_eur", "net_eur")
FINAL = ("period", "home", "trip_id", "trip", "matched_to", "match_kind", "cost_eur", "reimbursed_eur", "net_cost_eur")


def load_legacy() -> ModuleType:
    spec = importlib.util.spec_from_file_location("spending_report_v0", ROOT / "legacy" / "spending_report.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _value(v: Any) -> Any:
    if v is None:
        return None
    try:
        if v != v:  # NaN
            return None
    except (TypeError, ValueError):
        pass
    return v.item() if hasattr(v, "item") else v


def _rows(df: Any, cols: tuple[str, ...]) -> dict[str, dict[str, Any]]:
    return {r["id"]: {c: _value(r[c]) for c in cols} for r in df[["id", *cols]].to_dict("records")}


@cache
def run_legacy(csv_path: Path = FIXTURE, rules_path: Path = FIXTURE_RULES) -> dict[str, Any]:
    legacy = load_legacy()  # a private copy of the module, so patching it changes nothing else
    rules = json.loads(rules_path.read_text(encoding="utf-8"))
    snapshot: dict[str, dict[str, Any]] = {}
    trips: list[dict[str, Any]] = []
    original_housing, original_trips = legacy.housing_contributions, legacy.detect_trips

    def capture(df: Any, rules: Any) -> Any:
        snapshot.update(_rows(df, LABELS + MONEY))
        return original_housing(df, rules)

    def capture_trips(df: Any, rules: Any) -> Any:
        out = original_trips(df, rules)
        for t in out.to_dict("records") if len(out) else []:
            trips.append({"id": t["id"], "name": t["name"], "default_name": t["default_name"], "key": t["key"],
                          "country": _value(t["country"]), "start_date": f"{t['start']:%Y-%m-%d}",
                          "end_date": f"{t['end']:%Y-%m-%d}", "days": int(t["days"])})  # fmt: skip
        return out

    legacy.housing_contributions = capture
    legacy.detect_trips = capture_trips
    data = legacy.build(csv_path, rules)
    df = data["ledger_df"]
    return {
        "before_matching": snapshot,
        "final": _rows(df, (*LABELS, *MONEY, *FINAL)),
        "trips": trips,
        "recurring": data["recurring"],
        "deposits": data["deposits"],
        "exclusions": {k: v for k, v in data["checks"]["exclusions"].items() if v},
        "exchange_pairs": data["checks"]["exchange_pairs"],
    }
