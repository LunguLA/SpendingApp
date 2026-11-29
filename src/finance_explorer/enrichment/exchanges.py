"""``exchanges``: pair RON<->EUR exchange legs and convert every counted row to EUR (ENR-01, ENR-02).

Port of v0 ``pair_exchanges`` + ``attach_rates``:

- the legs of one exchange have the same Started Date; a group with exactly one RON and one EUR
  leg is a pair, anything else is left unpaired. Only completed, non-duplicate rows on or after the
  move date take part (internal moves included, as in v0);
- the realised rate is |RON| / |EUR| (RON per EUR). Pairs under 1 EUR are linked but give no rate;
- every counted row takes the rate nearest in time to its Started Date (a tie goes to the earlier
  rate, as pandas ``merge_asof(direction="nearest")`` does). EUR rows convert at 1.

The float arithmetic follows v0 step by step, so the EUR amounts are the same to the last bit.
"""

from __future__ import annotations

import sqlite3
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from finance_explorer.enrichment.base import Rules, Step, StepError, first_match
from finance_explorer.enrichment.normalise import DUPLICATE, move_date

NAME = "exchanges"
HOME, BASE = "RON", "EUR"  # v0 converts RON to EUR and nothing else


@dataclass(frozen=True)
class Pair:
    at: str
    ron_id: int
    eur_id: int
    ron_minor: int
    eur_minor: int

    @property
    def rate(self) -> float:
        return abs(self.ron_minor / 100) / abs(self.eur_minor / 100)

    @property
    def to_eur(self) -> bool:
        return self.eur_minor > 0


def find_pairs(conn: sqlite3.Connection, rules: Rules) -> tuple[list[Pair], list[int]]:
    patterns = list(rules["patterns"]["exchange"])
    legs = conn.execute(
        "SELECT id, started_at, currency, amount_minor, description FROM transactions"
        " WHERE excluded_reason IS NOT ? AND state = 'COMPLETED' AND completed_at >= ? ORDER BY started_at, id",
        (DUPLICATE, move_date(rules)),
    ).fetchall()
    groups: dict[str, list[tuple[int, str, int]]] = defaultdict(list)
    for tid, started, currency, amount, description in legs:
        if first_match(patterns, description):
            groups[started].append((tid, currency, amount))
    pairs, unpaired = [], []
    for started in sorted(groups):
        g = groups[started]
        ron = [leg for leg in g if leg[1] == HOME]
        eur = [leg for leg in g if leg[1] == BASE]
        if len(ron) == 1 and len(eur) == 1 and eur[0][2] != 0:
            pairs.append(Pair(started, ron[0][0], eur[0][0], ron[0][2], eur[0][2]))
        else:
            unpaired += [leg[0] for leg in g]
    return pairs, unpaired


def nearest(times: list[datetime], t: datetime) -> int:
    """Index of the time nearest to t; on a tie the earlier one (merge_asof 'nearest')."""
    back = bisect_right(times, t) - 1  # last time <= t
    fwd = bisect_left(times, t)  # first time >= t
    if back < 0:
        return fwd
    if fwd >= len(times):
        return back
    return fwd if (times[fwd] - t) < (t - times[back]) else back


class Exchanges(Step):
    name = NAME
    depends_on = ("normalise",)
    outputs = ("links[exchange]", "fx_rates[realised]", "conversions")

    def run(self, conn: sqlite3.Connection, rules: Rules) -> str:
        conn.execute("DELETE FROM conversions")
        conn.execute("DELETE FROM fx_rates WHERE source = 'realised'")
        conn.execute("DELETE FROM links WHERE step = ?", (NAME,))

        pairs, unpaired = find_pairs(conn, rules)
        rate_ids: list[int] = []
        rate_times: list[datetime] = []
        rates: list[float] = []
        for p in pairs:
            ends = (p.ron_id, p.eur_id) if p.to_eur else (p.eur_id, p.ron_id)
            link_id = conn.execute(
                "INSERT INTO links (kind, from_id, to_id, step) VALUES ('exchange', ?, ?, ?)", (*ends, NAME)
            ).lastrowid
            if round(abs(p.eur_minor / 100), 2) >= 1:  # v0: pairs under 1 EUR give no rate
                rid = conn.execute(
                    "INSERT INTO fx_rates (at, base, quote, rate, source, link_id) VALUES (?, ?, ?, ?, 'realised', ?)",
                    (p.at, BASE, HOME, p.rate, link_id),
                ).lastrowid
                assert rid is not None
                rate_ids.append(rid)
                rate_times.append(datetime.fromisoformat(p.at))
                rates.append(p.rate)

        counted = conn.execute(
            "SELECT id, started_at, currency, amount_minor, fee_minor FROM transactions"
            " WHERE excluded_reason IS NULL ORDER BY id"
        ).fetchall()
        others = sorted({c for _, _, c, _, _ in counted} - {HOME, BASE})
        if others:
            raise StepError(f"no exchange rate source for {', '.join(others)}; only {HOME} and {BASE} are supported")
        if not rates and any(c == HOME for _, _, c, _, _ in counted):
            raise StepError(f"no {HOME}<->{BASE} exchanges found, so {HOME} cannot be converted")

        out = []
        for tid, started, currency, amount_minor, fee_minor in counted:
            i = nearest(rate_times, datetime.fromisoformat(started)) if rates else None
            rate = rates[i] if i is not None else None
            to_eur = 1.0 / rate if currency == HOME and rate is not None else 1.0
            amount_eur = (amount_minor / 100) * to_eur
            fee_eur = (fee_minor / 100) * to_eur
            out.append((tid, rate_ids[i] if i is not None else None, rate, to_eur, amount_eur, fee_eur,
                        amount_eur - fee_eur))  # fmt: skip
        conn.executemany(
            "INSERT INTO conversions (transaction_id, fx_rate_id, rate, to_eur, amount_eur, fee_eur, net_eur)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            out,
        )
        return (
            f"{len(pairs)} exchange pairs ({len(unpaired)} unpaired legs), {len(rates)} rates, {len(out)} rows in EUR"
        )
