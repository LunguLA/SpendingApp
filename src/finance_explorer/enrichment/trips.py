"""``trips``: runs of days with spending away from home (ENR-07). Port of v0 ``detect_trips``.

1. Spending rows with a place: at home (same country, and same city or no city) they are skipped;
   in the home country the destination is the city, abroad it is the country.
2. Each destination is clustered on its own: a row joins the current trip if it is at most
   ``trip_detection.max_gap_days`` after the trip's last day.
3. Spending without a place on a trip day joins the shortest trip covering that day (chains,
   rides, flights paid on the road), unless its category is never travel (rent, taxes, ...).
4. ``overrides.<id>.trip`` changes or clears the trip name a row shows; it does not move the row
   between trips (v0 behaviour, so reimbursement matching still uses the detected trip).
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date

from finance_explorer.enrichment.base import Rules, Step
from finance_explorer.enrichment.classify import SPEND_FLOWS, norm_key
from finance_explorer.enrichment.frame import Tx, counted

NEVER_TRAVEL = {
    "Housing – rent", "Housing – other", "Utilities", "Taxes", "Subscriptions", "Education",
    "Deposits", "Friends – shared costs", "Revolut spending", "Unidentified person", "Sports & clubs",
}  # fmt: skip


def split_place(place: str | None) -> tuple[str | None, str | None]:
    """'Thessaloniki, Greece' -> ('Thessaloniki', 'Greece'); 'Greece' -> (None, 'Greece')."""
    if not place:
        return None, None
    parts = [p.strip() for p in place.split(",")]
    return (parts[0], parts[-1]) if len(parts) > 1 else (None, parts[0])


@dataclass
class Trip:
    key: str | None
    country: str | None
    start: date
    end: date
    cities: set[str] = field(default_factory=set)
    members: list[int] = field(default_factory=list)

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def id(self) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", norm_key(self.key).lower()).strip("-")
        return f"{self.start:%Y-%m-%d}-{slug}"

    @property
    def default_name(self) -> str:
        cities = sorted(c for c in self.cities if c and c != self.key)
        label = (self.key or "") + (f" ({', '.join(cities)})" if cities else "")
        return f"{label} · {self.start:%b %Y}"


def detect(rows: list[Tx], gap: int) -> list[Trip]:
    found: list[tuple[date, int, str | None, str | None, str | None]] = []
    for r in rows:
        if r.place is None or r.flow not in SPEND_FLOWS:
            continue
        city, country = split_place(r.place)
        hcity, hcountry = split_place(r.home)
        key: str | None
        if hcountry and country == hcountry:
            if city is None or city == hcity:
                continue  # at home
            key = city
        else:
            key = country
        found.append((r.sday, r.id, key, city, country))
    found.sort(key=lambda x: (x[0], x[1]))
    by_key: dict[str | None, list[tuple[date, int, str | None, str | None]]] = {}
    for day, tid, key, city, country in found:
        by_key.setdefault(key, []).append((day, tid, city, country))
    trips: list[Trip] = []
    for dest, items in by_key.items():
        cur: Trip | None = None
        for day, tid, city, country in items:
            if cur and (day - cur.end).days <= gap:
                cur.end = max(cur.end, day)
                if city:
                    cur.cities.add(city)
                cur.members.append(tid)
            else:
                cur = Trip(dest, country, day, day, {city} if city else set(), [tid])
                trips.append(cur)
    trips.sort(key=lambda t: (t.start, t.key or ""))
    return trips


class Trips(Step):
    name = "trips"
    depends_on = ("classify", "periods")
    outputs = ("trips", "trip_members")

    def run(self, conn: sqlite3.Connection, rules: Rules) -> str:
        conn.execute("DELETE FROM trip_members")
        conn.execute("DELETE FROM trips")
        rows = counted(conn)
        gap = int(rules.get("trip_detection", {}).get("max_gap_days", 3))
        names: dict[str, str] = rules.get("trip_names", {})
        trips = detect(rows, gap)

        trip_of: dict[int, str] = {}
        source: dict[int, str] = {}
        for t in trips:
            for tid in t.members:
                trip_of[tid] = t.id
                source[tid] = "place"
        free = [r for r in rows if r.id not in trip_of and r.flow in SPEND_FLOWS and r.place is None
                and r.category not in NEVER_TRAVEL]  # fmt: skip
        for t in sorted(trips, key=lambda t: t.days):  # shortest first; stable, so ties keep start order
            for r in free:
                if r.id not in trip_of and t.start <= r.sday <= t.end:
                    trip_of[r.id] = t.id
                    source[r.id] = "same_day"

        name_of = {t.id: names.get(t.id, t.default_name) for t in trips}
        shown: dict[int, str | None] = {tid: name_of[trip] for tid, trip in trip_of.items()}
        by_legacy = {r.legacy_id: r.id for r in rows}
        for rid, ov in rules.get("overrides", {}).items():
            if "trip" in ov and rid in by_legacy:
                tid = by_legacy[rid]
                shown[tid] = ov["trip"] or None
                source[tid] = "override"

        conn.executemany(
            "INSERT INTO trips (id, name, default_name, key, country, start_date, end_date, days)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(t.id, name_of[t.id], t.default_name, t.key or "", t.country, f"{t.start}", f"{t.end}", t.days)
             for t in trips],
        )
        members = [(tid, trip_of.get(tid), shown.get(tid), source[tid]) for tid in sorted(source)]
        conn.executemany(
            "INSERT INTO trip_members (transaction_id, trip_id, trip_name, source) VALUES (?, ?, ?, ?)",
            [m for m in members if m[1] is not None or m[2] is not None],
        )
        return f"{len(trips)} trips, {len(trip_of)} rows on a trip"
