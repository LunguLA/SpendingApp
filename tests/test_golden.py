"""Golden test: the NEW pipeline's report data equals v0's snapshot, tests/golden/expected.json.

The snapshot was written once by the unmodified v0 (tests/golden/make_expected.py) and is never
regenerated to make this pass. Here it is computed from the database: finex import, finex
rebuild, then the analytics that feed finex report.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from legacy_reference import FIXTURE, FIXTURE_RULES

from finance_explorer.analytics import report_data
from finance_explorer.db import connect, migrate
from finance_explorer.enrichment import rebuild
from finance_explorer.importing import LEDGER_FILE, import_file
from finance_explorer.report import clean

EXPECTED = Path(__file__).parent / "golden" / "expected.json"
GENERATED = "2000-01-01 00:00"  # the stamp make_expected.py uses


def rules() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE_RULES.read_text(encoding="utf-8"))
    return data


@pytest.fixture(scope="module")
def ledger(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    data_dir = tmp_path_factory.mktemp("data")
    conn = connect(data_dir / LEDGER_FILE)
    migrate(conn)
    import_file(conn, FIXTURE, data_dir)
    rebuild(conn, rules())
    conn.close()
    yield data_dir / LEDGER_FILE


def new_snapshot(ledger: Path) -> dict[str, Any]:
    conn = connect(ledger, read_only=True)
    try:
        data = report_data(conn, rules(), generated=GENERATED)
    finally:
        conn.close()
    snapshot: dict[str, Any] = json.loads(json.dumps(clean(data), ensure_ascii=False, default=str))
    return snapshot


def diff(got: Any, want: Any, path: str = "") -> list[str]:
    if isinstance(want, dict) and isinstance(got, dict):
        out = [f"{path}.{k}: missing" for k in want.keys() - got.keys()]
        out += [f"{path}.{k}: unexpected" for k in got.keys() - want.keys()]
        return out + [d for k in want.keys() & got.keys() for d in diff(got[k], want[k], f"{path}.{k}")]
    if isinstance(want, list) and isinstance(got, list) and len(want) == len(got):
        return [d for i, (g, w) in enumerate(zip(got, want, strict=True)) for d in diff(g, w, f"{path}[{i}]")]
    return [] if got == want else [f"{path}: new {got!r} != v0 {want!r}"[:300]]


def test_new_pipeline_matches_the_v0_snapshot(ledger: Path) -> None:
    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
    differences = diff(new_snapshot(ledger), expected)
    assert differences == [], f"{len(differences)} differences:\n" + "\n".join(differences[:40])


def test_golden_numbers(ledger: Path) -> None:
    # the headline figures, spelled out so a change is easy to read in a failing test
    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
    got = new_snapshot(ledger)
    for key in ("spending_eur", "daily_spending_eur", "one_off_eur", "family_eur", "family_ron", "trips"):
        assert got["overview"][key] == expected["overview"][key], key
    assert [b["ok"] for b in got["checks"]["balances"]] == [True, True]
    assert got["one_off_categories"] == ["Education"]  # derived from the one-off tag, not the rules list


def test_analytics_never_write(ledger: Path) -> None:
    conn = connect(ledger, read_only=True)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM tags")
    report_data(conn, rules(), generated=GENERATED)
    conn.close()


def test_daily_spending_follows_the_one_off_tag(tmp_path: Path) -> None:
    # tag one everyday row one-off by hand: it moves from daily spending to one-offs, the total stays
    conn = connect(tmp_path / LEDGER_FILE)
    migrate(conn)
    import_file(conn, FIXTURE, tmp_path)
    rebuild(conn, rules())
    before = report_data(conn, rules(), generated=GENERATED)["overview"]
    lid, cost = conn.execute(
        "SELECT legacy_id, net_cost_eur FROM ledger WHERE category = 'Groceries' AND net_cost_eur > 1 LIMIT 1"
    ).fetchone()
    r = rules()
    r["tags"] = {lid: {"add": ["one-off"]}}
    rebuild(conn, r, only="tags")
    after = report_data(conn, r, generated=GENERATED)["overview"]
    conn.close()
    assert after["spending_eur"] == before["spending_eur"]
    assert after["one_off_eur"] == pytest.approx(before["one_off_eur"] + cost, abs=0.011)
    assert after["daily_spending_eur"] == pytest.approx(before["daily_spending_eur"] - cost, abs=0.011)


def test_report_html_is_v0s(ledger: Path) -> None:
    # finex report's HTML equals v0's render() of v0's own data, byte for byte (same generated stamp);
    # the only difference allowed is the flatmate's name, which the packaged template fills in from the rules
    import re

    from golden.make_expected import v0_snapshot
    from legacy_reference import load_legacy

    from finance_explorer.report import FLATMATE, flatmate_name, render

    legacy = load_legacy()
    v0_html = legacy.render(v0_snapshot(), rules())
    conn = connect(ledger, read_only=True)
    new_html = render(clean(report_data(conn, rules(), generated=GENERATED)), rules())
    conn.close()

    parts = (Path(__file__).parents[1] / "src/finance_explorer/report/assets/report.js").read_text(encoding="utf-8")
    pattern = r"(\w+)".join(re.escape(p) for p in parts.split(FLATMATE))
    match = re.fullmatch(pattern, legacy.JS, flags=re.S)
    assert match, "the packaged JS differs from v0's beyond the flatmate's name"
    v0_name = match.group(1)
    assert new_html == v0_html.replace(v0_name, flatmate_name(rules()))


def test_finex_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from finance_explorer.cli import main

    data = ["--data-dir", str(tmp_path / "data")]
    out = tmp_path / "report.html"
    args = ["--rules", str(FIXTURE_RULES), "--out", str(out)]
    assert main(["report", *data, *args]) == 1
    assert "run finex import" in capsys.readouterr().err
    assert main(["import", str(FIXTURE), *data]) == 0
    assert main(["report", *data, *args]) == 1
    assert "finex rebuild" in capsys.readouterr().err
    assert main(["rebuild", *data, "--rules", str(FIXTURE_RULES)]) == 0
    capsys.readouterr()
    assert main(["report", *data, *args]) == 0
    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
    assert f"{expected['overview']['spending_eur']} EUR spending" in capsys.readouterr().out
    html = out.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>") and "__FLATMATE__" not in html
