"""``finex report``: the self-contained HTML report, from the ledger database.

For M0 this reuses v0's template (``assets/``: CSS, JS and body copied from
legacy/spending_report.py) and v0's ``render``, so the report is the same as v0's. The one
change: the template named the flatmate; it now says ``__FLATMATE__``, filled in from
``housing_contribution.person`` in the rules, so no personal name is in the repository.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from importlib import resources
from typing import Any

import numpy as np
import pandas as pd

FLATMATE = "__FLATMATE__"


def _asset(name: str) -> str:
    return (resources.files("finance_explorer.report") / "assets" / name).read_text(encoding="utf-8")


def clean(o: Any) -> Any:
    """Make data JSON-safe: NaN/NA -> None, numpy scalars -> Python (v0 ``clean``)."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, list | tuple):
        return [clean(v) for v in o]
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, float | np.floating):
        return None if math.isnan(o) else float(o)
    if o is pd.NaT or o is pd.NA:
        return None
    return o


def flatmate_name(rules: Mapping[str, Any]) -> str:
    """The flatmate's first name, as the v0 template wrote it; safe inside HTML and a JS string."""
    person = str(rules.get("housing_contribution", {}).get("person", "")).title().split()
    name = re.sub(r"[^\w\- ]", "", person[0]) if person else ""
    return name or "the flatmate"


def render(data: Mapping[str, Any], rules: Mapping[str, Any]) -> str:
    """v0 ``render``: one HTML file with the data and rules inlined."""

    def blob(o: Any) -> str:
        return json.dumps(o, ensure_ascii=False, default=str).replace("</", "<\\/")

    name = flatmate_name(rules)
    css, js, body = (_asset(n).replace(FLATMATE, name) for n in ("report.css", "report.js", "body.html"))
    lead = (f"{data['range'][0]} to {data['range'][1]} · generated {data['generated']}. "
            "All amounts in EUR unless marked RON.")  # fmt: skip
    body = body.replace('<p class="lead" id="ov-lead"></p>', f'<p class="lead" id="ov-lead">{lead}</p>')
    return ("<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>Spending report</title>"
            f"<style>{css}</style></head><body>{body}"
            f"<script type=\"application/json\" id=\"data\">{blob(data)}</script>"
            f"<script type=\"application/json\" id=\"rules\">{blob(rules)}</script>"
            f"<script>{js}</script></body></html>")  # fmt: skip


__all__ = ["clean", "flatmate_name", "render"]
