#!/usr/bin/env python3
"""
Spending tracker & behaviour analysis for a combined Revolut EUR + RON export.

Usage:
    python spending_report.py euro_and_ron.csv [--rules rules.json] [--out report.html] [--ledger ledger.csv]

Inputs
    * the combined Revolut CSV (EUR and RON accounts, Current and Savings)
    * rules.json — everything person- or merchant-specific (people, roles,
      categories, descriptions, places, manual overrides). Nothing about the
      client is hard-coded here, so another CSV in the same format works with
      its own rules file.

Outputs
    * report.html — one self-contained, offline report with interactive charts
      and in-report labelling (exported back as rules.json)
    * ledger.csv  — the cleaned, categorised ledger

Conventions
    * Money totals use the Completed Date (settlement) and are in EUR.
    * Where/when a payment happened (trips, time of day, life period) uses the
      Started Date — the moment the card was used.
    * Cost of a row = |Amount| + Fee.
    * RON is converted at the realised rate of the nearest real RON↔EUR exchange.

Only pandas and the standard library are needed. No network access is used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

EXPECTED_COLUMNS = ["Type", "Product", "Started Date", "Completed Date", "Description",
                    "Amount", "Fee", "Currency", "State", "Balance"]
CARD_TYPES = {"Card Payment", "Card Refund", "ATM", "Rev Payment"}
SPEND_FLOWS = {"expense", "refund"}


# ============================================================== helpers
def fix_text(s: str) -> str:
    """Repair UTF-8 text that was decoded as cp1252/Latin-1 (e.g. 'CafÃ©')."""
    if not s or s.isascii():
        return s
    for enc in ("cp1252", "latin-1"):
        try:
            return s.encode(enc).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return s


def norm_key(s: str) -> str:
    """Upper-case, accent-free key for matching people's names."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip().upper()


def rx(pattern: str, text: str) -> bool:
    return re.search(pattern, text or "", flags=re.IGNORECASE) is not None


def split_place(place):
    """'Thessaloniki, Greece' -> ('Thessaloniki', 'Greece'); 'Greece' -> (None, 'Greece')."""
    if not place:
        return None, None
    parts = [p.strip() for p in place.split(",")]
    return (parts[0], parts[-1]) if len(parts) > 1 else (None, parts[0])


def txt(x):
    return "" if x is None or (isinstance(x, float) and math.isnan(x)) else str(x)


def r2(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 2)


# ============================================================== loading
def load_csv(path: Path) -> pd.DataFrame:
    try:
        raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    except Exception as exc:  # noqa: BLE001
        sys.exit(f"Could not read {path}: {exc}")
    cols = list(raw.columns)
    if set(cols) != set(EXPECTED_COLUMNS):
        missing = [c for c in EXPECTED_COLUMNS if c not in cols]
        extra = [c for c in cols if c not in EXPECTED_COLUMNS]
        sys.exit("This does not look like the combined Revolut export.\n"
                 f"  missing columns: {missing or 'none'}\n  unexpected columns: {extra or 'none'}")
    df = raw[EXPECTED_COLUMNS].copy()
    df["id"] = [hashlib.sha1("|".join(r).encode("utf-8")).hexdigest()[:12]
                for r in df.itertuples(index=False, name=None)]
    df["raw_description"] = df["Description"]
    df["Description"] = df["Description"].map(fix_text)
    for c in ("Amount", "Fee", "Balance"):
        df[c] = pd.to_numeric(df[c].replace("", np.nan), errors="coerce")
    df["Fee"] = df["Fee"].fillna(0.0)
    df["started"] = pd.to_datetime(df["Started Date"], format="mixed", errors="coerce")
    df["completed"] = pd.to_datetime(df["Completed Date"].replace("", None), format="mixed", errors="coerce")
    if df["started"].isna().any():
        sys.exit("Some rows have an unreadable Started Date.")
    return df


# ============================================================== exchange pairs & rates
def pair_exchanges(df: pd.DataFrame, rules) -> tuple[pd.DataFrame, list]:
    """Match each RON↔EUR exchange leg with its twin (same Started Date)."""
    pat = rules["patterns"]["exchange"]
    ex = df[df.Description.apply(lambda d: any(rx(p, d) for p in pat))]
    pairs, unpaired = [], []
    for ts, g in ex.groupby("Started Date"):
        ron, eur = g[g.Currency == "RON"], g[g.Currency == "EUR"]
        if len(ron) == 1 and len(eur) == 1:
            r, e = ron.iloc[0], eur.iloc[0]
            if abs(e.Amount) < 1e-9:
                unpaired += list(g.id)
                continue
            rate = abs(r.Amount) / abs(e.Amount)
            to_eur = e.Amount > 0
            pairs.append({
                "ts": r.started, "date": r.started.strftime("%Y-%m-%d"),
                "direction": "RON→EUR" if to_eur else "EUR→RON",
                "ron": round(abs(r.Amount), 2), "eur": round(abs(e.Amount), 2),
                "rate": rate, "fee_eur": e.Fee + r.Fee / rate,
                "ron_id": r.id, "eur_id": e.id,
            })
        else:
            unpaired += list(g.id)
    pairs = pd.DataFrame(pairs).sort_values("ts").reset_index(drop=True) if pairs else pd.DataFrame(
        columns=["ts", "date", "direction", "ron", "eur", "rate", "fee_eur", "ron_id", "eur_id"])
    return pairs, unpaired


def attach_rates(df: pd.DataFrame, pairs: pd.DataFrame) -> pd.DataFrame:
    """Nearest-in-time realised rate for every row (RON per EUR)."""
    good = pairs[(pairs.eur >= 1)][["ts", "rate"]].sort_values("ts")
    if good.empty:
        sys.exit("No RON↔EUR exchanges found, so RON cannot be converted.")
    tmp = df[["started"]].reset_index().sort_values("started")
    tmp = pd.merge_asof(tmp, good.rename(columns={"ts": "started"}), on="started", direction="nearest")
    df["rate"] = tmp.set_index("index")["rate"]
    df["to_eur"] = np.where(df.Currency == "RON", 1.0 / df["rate"], 1.0)
    df["amount_eur"] = df.Amount * df.to_eur
    df["fee_eur"] = df.Fee * df.to_eur
    df["net_eur"] = df.amount_eur - df.fee_eur          # signed effect on the balance
    return df


# ============================================================== classification
class Classifier:
    def __init__(self, rules):
        self.r = rules
        self.merchants = rules.get("merchants", {})
        self.people = {norm_key(k): v for k, v in rules.get("people", {}).items()}
        self.company_hint = re.compile(r"\b(b\.?v\.?|bv|nv|ltd|limited|gmbh|s\.?l\.?u?|sa|srl|stichting|via|\.com|bank|foundation|group|groep)\b", re.I)

    @staticmethod
    def counterparty(desc: str) -> str:
        return re.sub(r"^(Transfer from |Transfer to |Payment from |To )", "", desc).strip()

    def merchant_info(self, name: str, amount: float):
        for ar in self.r.get("amount_rules", []):
            if ar["merchant"] == name and abs(abs(amount) - ar["amount"]) < 0.005:
                return {"category": ar["category"], "description": ar.get("description"),
                        "place": self.merchants.get(name, {}).get("place")}
        if name in self.merchants:
            return dict(self.merchants[name])
        for mp in self.r.get("merchant_patterns", []):
            if rx(mp["match"], name):
                return {"category": mp["category"]}
        return {"category": "Unrecognised"}

    def classify(self, row) -> dict:
        d, pats = row.Description, self.r["patterns"]
        incoming = row.Amount > 0
        out = {"flow": None, "category": None, "merchant": d, "description": None, "person": None,
               "role": None, "income_type": None, "place": None, "suggestion": None}

        if any(rx(p, d) for p in pats["exchange"]):
            out.update(flow="exchange", category="Currency exchange", merchant="Currency exchange")
            return out
        if any(rx(p, d) for p in pats["crypto"]):
            out.update(flow="investment", category="Investments – Crypto", merchant="Revolut crypto",
                       description="Buying/selling crypto with Revolut Digital Assets")
            return out
        if row.Type in ("Fee", "Charge"):
            out.update(flow="expense", category="Revolut spending", merchant="Revolut",
                       description=f"Revolut {d.lower()}")
            return out

        if row.Type in CARD_TYPES:
            info = self.merchant_info(d, row.Amount)
            out.update(flow="refund" if incoming else "expense", category=info.get("category", "Unrecognised"),
                       description=info.get("description"), place=info.get("place"),
                       suggestion=info.get("suggestion"))
            return out

        # ---- Transfers and top-ups
        cp = self.counterparty(d)
        if any(rx(p, d) for p in pats["own_topup"]):
            out.update(flow="own_topup", category="Own top-ups", merchant="Top-up from own card",
                       description="Money added from your own external card")
            return out
        if any(rx(p, d) for p in pats["unidentified"]):
            out.update(flow="unidentified_in" if incoming else "expense", category="Unidentified person",
                       merchant="Unidentified Revolut user", person="Unidentified",
                       description="Transfer with another Revolut user whose name the export hides")
            return out
        if incoming:
            for ir in self.r.get("income_rules", []):
                if rx(ir["match"], cp) and ir.get("currency", row.Currency) == row.Currency:
                    out.update(flow="income", category="Income", income_type=ir["income_type"],
                               merchant=ir.get("person", cp), person=ir.get("person", cp),
                               description=ir["income_type"])
                    return out
        for c in self.r.get("counterparties", []):
            if not rx(c["match"], cp):
                continue
            if c.get("sign") == "in" and not incoming or c.get("sign") == "out" and incoming:
                continue
            if c.get("role") == "friend":
                out.update(flow="reimbursement" if incoming else "expense", category="Friends – shared costs",
                           merchant=c.get("name") or cp, person=c.get("name") or cp, role="friend",
                           description=c.get("description"))
                return out
            flow = c.get("flow") or (c.get("flow_in") if incoming else None) or ("refund" if incoming else "expense")
            out.update(flow=flow, category=c["category"], merchant=c.get("name") or cp,
                       description=c.get("description"), role=c.get("role"))
            return out

        # a person
        key = norm_key(cp)
        person = self.people.get(key, {})
        name = person.get("name") or cp.title()
        role = person.get("role", "friend")
        if not person and self.company_hint.search(cp):
            out.update(flow="refund" if incoming else "expense", category="Unrecognised", merchant=cp,
                       description="Payment to/from a company not yet in the rules")
            return out
        out.update(person=name, role=role, merchant=name)
        if incoming:
            out.update(flow="reimbursement", category="Friends – shared costs")
        else:
            out.update(flow="expense", category="Friends – shared costs",
                       description=f"Money sent to {name} ({role})")
        return out


# ============================================================== pipeline
def build(csv_path: Path, rules: dict) -> dict:
    df = load_csv(csv_path)
    n_input = len(df)
    counts_input = df.groupby(["Currency", "Product"]).size().to_dict()

    # duplicates
    dup_mask = df.duplicated(subset=EXPECTED_COLUMNS, keep="first")
    df = df[~dup_mask].copy()

    # balance reconciliation over the full file (before any filtering)
    balance_checks = []
    for cur, g in df[(df.State == "COMPLETED") & (df.Product == "Current")].groupby("Currency"):
        g = g.sort_values(["completed", "started"])
        recomputed = round((g.Amount - g.Fee).sum(), 2)
        last = g.dropna(subset=["Balance"]).iloc[-1]
        balance_checks.append({"currency": cur, "recomputed": recomputed, "reported": round(last.Balance, 2),
                               "as_of": last.completed.strftime("%Y-%m-%d"),
                               "ok": abs(recomputed - last.Balance) < 0.01})

    move = pd.Timestamp(rules["client"]["move_date"])
    pats = rules["patterns"]
    reason = pd.Series("", index=df.index)
    reason[df.State != "COMPLETED"] = "Reverted / not charged"
    reason[(reason == "") & (df.completed < move)] = "Before the move (pre-2022-08-11)"
    is_internal = (df.Product == "Savings") | df.Description.apply(lambda d: any(rx(p, d) for p in pats["internal"]))
    reason[(reason == "") & is_internal] = "Internal move (pockets, migration, spare change)"
    exclusions = reason[reason != ""].value_counts().to_dict()
    exclusions["Exact duplicate"] = int(dup_mask.sum())
    kept = df[reason == ""].copy()

    pairs, unpaired = pair_exchanges(df[(df.State == "COMPLETED") & (df.completed >= move)], rules)
    kept = attach_rates(kept, pairs)

    clf = Classifier(rules)
    cls = pd.DataFrame([clf.classify(r) for r in kept.itertuples(index=False)], index=kept.index)
    kept = pd.concat([kept, cls], axis=1)

    # merchant-level edits also apply to transfers (cards already read them in the classifier)
    mer = rules.get("merchants", {})
    for idx in kept.index[~kept.Type.isin(CARD_TYPES) & kept.flow.isin(SPEND_FLOWS)]:
        info = mer.get(kept.at[idx, "merchant"])
        if info:
            for k in ("category", "description"):
                if info.get(k):
                    kept.at[idx, k] = info[k]

    # manual overrides from rules.json (row level wins over everything)
    for rid, ov in rules.get("overrides", {}).items():
        m = kept.id == rid
        if not m.any():
            continue
        if ov.get("person") and (kept.loc[m, "category"] == "Unidentified person").all():
            # an unidentified Revolut user was named in the report
            incoming = (kept.loc[m, "Amount"] > 0).all()
            kept.loc[m, "flow"] = "reimbursement" if incoming else "expense"
            kept.loc[m, "category"] = "Friends – shared costs"
            kept.loc[m, "role"] = ov.get("role", "friend")
        for k in ("category", "person", "role", "description", "income_type"):
            if k in ov and ov[k] not in (None, ""):
                kept.loc[m, k] = ov[k]
        if ov.get("person") and kept.loc[m, "person"].notna().any():
            kept.loc[m, "merchant"] = ov["person"]

    # people relabelled in the report (e.g. an unidentified Revolut user)
    people = {norm_key(k): v for k, v in rules.get("people", {}).items()}
    for idx in kept.index[kept.person.notna()]:
        p = people.get(norm_key(kept.at[idx, "person"]))
        if p:
            kept.at[idx, "role"] = p.get("role", kept.at[idx, "role"])

    # money
    kept["cost_eur"] = -kept.net_eur                  # positive = money out
    kept["month"] = kept.completed.dt.to_period("M").astype(str)
    kept["date"] = kept.completed.dt.strftime("%Y-%m-%d")
    kept["when"] = kept.started.dt.strftime("%Y-%m-%d %H:%M")
    kept["sday"] = kept.started.dt.normalize()

    assign_periods(kept, rules)
    trips = detect_trips(kept, rules)
    housing = housing_contributions(kept, rules)
    reimb = match_reimbursements(kept, rules)

    kept["reimbursed_eur"] = kept["reimbursed_eur"].fillna(0.0)
    spend = kept.flow.isin(SPEND_FLOWS)
    kept["net_cost_eur"] = np.where(spend, kept.cost_eur - kept.reimbursed_eur, np.nan)
    kept = build_descriptions(kept)

    data = analyse(kept, pairs, trips, housing, reimb, rules)
    data["checks"] = {
        "input_rows": n_input, "input_by_currency_product": {f"{k[0]} {k[1]}": int(v) for k, v in counts_input.items()},
        "kept_rows": int(len(kept)), "exclusions": {k: int(v) for k, v in exclusions.items()},
        "exchange_pairs": int(len(pairs)),
        "exchange_unpaired": [{"date": r.completed.strftime("%Y-%m-%d"), "currency": r.Currency,
                               "description": r.Description, "amount": r2(r.Amount)}
                              for r in df[df.id.isin(unpaired)].itertuples()],
        "balances": balance_checks,
    }
    pre = df[(df.State == "COMPLETED") & (df.completed < move) &
             df.Description.apply(lambda d: any(rx(p, d) for p in pats["crypto"]))]
    data["crypto"]["before_move"] = {cur: {"put_in": r2(-g[g.Amount < 0].Amount.sum()), "taken_out": r2(g[g.Amount > 0].Amount.sum())}
                                     for cur, g in pre.groupby("Currency")}
    data["ledger_df"] = kept
    return data


def assign_periods(df, rules):
    df["period"] = None
    df["home"] = None
    for p in rules["periods"]:
        m = (df.sday >= pd.Timestamp(p["start"])) & (df.sday <= pd.Timestamp(p["end"]))
        df.loc[m, "period"] = p["name"]
        df.loc[m, "home"] = p.get("home")


def detect_trips(df, rules) -> pd.DataFrame:
    """Trips = runs of days with spending tagged at a place away from the period's home."""
    gap = rules.get("trip_detection", {}).get("max_gap_days", 3)
    df["trip_id"] = None
    df["trip"] = None
    rows = []
    for idx, r in df[df.place.notna() & df.flow.isin(SPEND_FLOWS)].iterrows():
        city, country = split_place(r.place)
        hcity, hcountry = split_place(r.home)
        if hcountry and country == hcountry:
            if city is None or city == hcity:
                continue            # at home
            key = city
        else:
            key = country
        rows.append((r.sday, key, city, country, idx))
    if not rows:
        return pd.DataFrame()
    rows.sort(key=lambda x: (x[0], x[4]))
    trips = []
    by_key = {}
    for row in rows:
        by_key.setdefault(row[1], []).append(row)
    for key, items in by_key.items():          # cluster each destination on its own
        cur = None
        for day, _, city, country, idx in items:
            if cur and (day - cur["end"]).days <= gap:
                cur["end"] = max(cur["end"], day)
                if city:
                    cur["cities"].add(city)
                cur["idx"].append(idx)
            else:
                cur = {"key": key, "country": country, "start": day, "end": day,
                       "cities": {city} if city else set(), "idx": [idx]}
                trips.append(cur)
    trips.sort(key=lambda t: (t["start"], t["key"]))
    names = rules.get("trip_names", {})
    out = []
    skip_cats = {"Housing – rent", "Housing – other", "Utilities", "Taxes", "Subscriptions", "Education",
                 "Deposits", "Friends – shared costs", "Revolut spending", "Unidentified person", "Sports & clubs"}
    for t in trips:
        tid = f"{t['start']:%Y-%m-%d}-{re.sub(r'[^a-z0-9]+', '-', norm_key(t['key']).lower()).strip('-')}"
        cities = sorted(c for c in t["cities"] if c and c != t["key"])
        label = t["key"] + (f" ({', '.join(cities)})" if cities else "")
        default = f"{label} · {t['start']:%b %Y}"
        out.append({"id": tid, "name": names.get(tid, default), "default_name": default, "key": t["key"],
                    "country": t["country"], "start": t["start"], "end": t["end"],
                    "days": (t["end"] - t["start"]).days + 1})
        df.loc[t["idx"], "trip_id"] = tid
    trips_df = pd.DataFrame(out)
    # untagged spending on trip days joins the shortest trip covering that day
    # (chains, rides, flights paid on the road)
    free = df.trip_id.isna() & df.flow.isin(SPEND_FLOWS) & df.place.isna() & ~df.category.isin(skip_cats)
    for t in trips_df.sort_values("days").itertuples():
        m = free & (df.sday >= t.start) & (df.sday <= t.end)
        df.loc[m, "trip_id"] = t.id
        free &= ~m
    df["trip"] = df.trip_id.map(dict(zip(trips_df.id, trips_df.name)))
    # rules.json may pin a row to a trip
    for rid, ov in rules.get("overrides", {}).items():
        if "trip" in ov:
            df.loc[df.id == rid, "trip"] = ov["trip"] or None
    return trips_df


def housing_contributions(df, rules):
    """Flatmate payments near rent dates become visible housing contributions."""
    hc = rules.get("housing_contribution")
    df["reimbursed_eur"] = 0.0
    df["matched_to"] = None
    df["match_kind"] = None
    if not hc:
        return []
    rent = df[(df.category.isin(hc["rent_categories"])) & (df.flow == "expense")].sort_values("sday")
    person = norm_key(hc["person"])
    cand = df[(df.flow == "reimbursement") & (df.person.fillna("").map(norm_key) == person)]
    lines = []
    for idx, r in cand.iterrows():
        if rent.empty:
            break
        dist = (rent.sday - r.sday).abs().dt.days
        j = dist.idxmin()
        near = dist[j] <= hc["window_days"]
        if (near and r.amount_eur >= hc["min_near_rent"]) or r.amount_eur >= hc["min_any_time"]:
            df.at[idx, "flow"] = "housing_contribution"
            df.at[idx, "category"] = "Housing – rent"
            df.at[idx, "matched_to"] = df.at[j, "id"]
            df.at[idx, "match_kind"] = "housing"
            df.at[j, "reimbursed_eur"] += r.amount_eur
            lines.append(idx)
    return lines


def match_reimbursements(df, rules):
    """Net friends' reimbursements against the expense they most likely cover."""
    cfg = rules["reimbursement"]
    window = cfg["window_days"]
    eligible = df[(df.flow == "expense") & df.category.isin(cfg["eligible_categories"])].copy()
    remaining = eligible.cost_eur.copy()
    forced = {rid: ov.get("match_to") for rid, ov in rules.get("overrides", {}).items() if "match_to" in ov}
    id_to_idx = dict(zip(df.id, df.index))
    results = []
    for idx, r in df[df.flow == "reimbursement"].sort_values("started").iterrows():
        amt = r.amount_eur
        target = None
        if r.id in forced:
            target = id_to_idx.get(forced[r.id]) if forced[r.id] else None
        else:
            lo = r.sday - pd.Timedelta(days=window)
            c = eligible[(eligible.sday >= lo) & (eligible.started <= r.started)]
            c = c[remaining.loc[c.index] >= amt - 0.005]
            if not c.empty:
                days = (r.sday - c.sday).dt.days
                bucket = np.select([days == 0, days <= 2, days <= 7], [0, 1, 2], 3)
                trip_miss = (c.trip_id != r.trip_id).astype(int) if r.trip_id else 1
                gap = remaining.loc[c.index] - amt
                score = pd.DataFrame({"b": bucket, "t": trip_miss, "g": gap}, index=c.index)
                target = score.sort_values(["b", "t", "g"]).index[0]
        if target is not None:
            df.at[target, "reimbursed_eur"] += amt
            if target in remaining.index:
                remaining.loc[target] -= amt
            df.at[idx, "flow"] = "reimbursement_matched"
            df.at[idx, "matched_to"] = df.at[target, "id"]
            df.at[idx, "match_kind"] = "friend"
            df.at[idx, "category"] = df.at[target, "category"]
        else:
            df.at[idx, "flow"] = "settlement"
            df.at[idx, "category"] = "Settlements with friends"
        results.append(idx)
    return results


def build_descriptions(df):
    """Plain-English description + context for every row."""
    def desc(r):
        if txt(r.description):
            return r.description
        if txt(r.place):
            return f"{r.category} · {r.place}"
        return txt(r.category)

    def ctx(r):
        bits = []
        if txt(r.trip):
            bits.append(f"during {r.trip}")
        elif txt(r.period):
            bits.append(r.period)
        if r.Currency == "RON" and r.flow in SPEND_FLOWS and txt(r.home).endswith(("Spain", "Netherlands", "France")) \
                and not txt(r.trip):
            bits.append("paid from RON (EUR balance empty)")
        return "; ".join(bits)

    df["description"] = df.apply(desc, axis=1)
    df["context"] = df.apply(ctx, axis=1)
    df["paid_from_ron"] = (df.Currency == "RON") & df.flow.isin(SPEND_FLOWS) & df.context.str.contains("paid from RON")
    return df


# ============================================================== analysis
def month_range(a, b):
    return [str(p) for p in pd.period_range(a, b, freq="M")]


def analyse(df, pairs, trips, housing_idx, reimb_idx, rules):
    excluded_cats = set(rules.get("excluded_from_monthly_spending", []))
    months = month_range(df.completed.min(), df.completed.max())
    spend = df[df.flow.isin(SPEND_FLOWS) & ~df.category.isin(excluded_cats)]      # all-time spending
    # categories that are real spending but not part of day-to-day life (e.g. tuition):
    # counted in all-time totals, left out of monthly / per-period / behaviour figures
    one_off_cats = set(rules.get("excluded_from_daily_spending", []))
    daily = spend[~spend.category.isin(one_off_cats)]
    data = {"generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "range": [df.completed.min().strftime("%Y-%m-%d"), df.completed.max().strftime("%Y-%m-%d")],
            "months": months, "categories": rules["categories"]}

    # ---------- spending by category & month
    cat_all = spend.pivot_table(index="month", columns="category", values="net_cost_eur", aggfunc="sum").reindex(months).fillna(0)
    cat_tot = cat_all.sum().sort_values(ascending=False)
    cat_month = cat_all[[c for c in cat_all.columns if c not in one_off_cats]]
    data["one_off_categories"] = sorted(one_off_cats)
    data["category_totals"] = [{"category": c, "net": r2(v), "daily": c not in one_off_cats,
                                "gross": r2(spend[spend.category == c].cost_eur.sum()),
                                "reimbursed": r2(spend[spend.category == c].reimbursed_eur.sum()),
                                "count": int((spend.category == c).sum())} for c, v in cat_tot.items()]
    data["category_month"] = {c: [r2(x) for x in cat_month[c]] for c in cat_month.columns}
    data["spend_month"] = [r2(x) for x in cat_month.sum(axis=1)]

    # ---------- income
    inc = df[df.flow == "income"].copy()
    inc_eur = inc.pivot_table(index="month", columns="income_type", values="amount_eur", aggfunc="sum").reindex(months).fillna(0)
    data["income_types"] = {t: [r2(x) for x in inc_eur[t]] for t in inc_eur.columns}
    data["income_totals"] = {t: r2(inc_eur[t].sum()) for t in inc_eur.columns}
    data["income_rows"] = inc_rows = [{"date": r.date, "type": r.income_type, "from": r.person,
                                       "currency": r.Currency, "amount": r2(r.Amount), "eur": r2(r.amount_eur)}
                                      for r in inc.sort_values("completed").itertuples()]
    fam = inc[inc.income_type.str.startswith("Family support")].copy()
    fam["parent"] = fam.income_type.str.replace("Family support – ", "", regex=False)
    data["family"] = family_view(fam, pairs, months, df)
    data["other_inflows"] = {
        "own_topups_eur": r2(df[df.flow == "own_topup"].amount_eur.sum()),
        "refunds_eur": r2(-df[df.flow == "refund"].cost_eur.sum()),
        "settlements_eur": r2(df[df.flow == "settlement"].amount_eur.sum()),
    }

    # ---------- exchange rate impact
    data["fx"] = fx_view(pairs)

    # ---------- housing
    data["housing"] = housing_view(df, rules)

    # ---------- deposits & crypto
    dep = df[df.category == "Deposits"]
    data["deposits"] = [{"date": r.date, "who": r.merchant, "description": r.description,
                         "paid": r2(r.cost_eur) if r.cost_eur > 0 else None,
                         "returned": r2(-r.cost_eur) if r.cost_eur < 0 else None}
                        for r in dep.sort_values("completed").itertuples()]
    cr = df[df.flow == "investment"]
    data["crypto"] = {"put_in": r2(-cr[cr.net_eur < 0].net_eur.sum()), "taken_out": r2(cr[cr.net_eur > 0].net_eur.sum()),
                      "rows": int(len(cr)), "net": r2(cr.net_eur.sum())}

    # ---------- periods
    data["periods"] = period_view(daily, rules, df, spend[spend.category.isin(one_off_cats)])

    # ---------- trips
    data["trips"] = trip_view(df, trips)

    # ---------- behaviour
    data["behaviour"] = behaviour_view(df, spend, fam, pairs)

    # ---------- recurring
    data["recurring"] = recurring_view(df)

    # ---------- top merchants & one-offs
    tm = spend.groupby("merchant").agg(net=("net_cost_eur", "sum"), n=("id", "size"),
                                       category=("category", "first")).sort_values("net", ascending=False).head(25)
    data["top_merchants"] = [{"merchant": k, "net": r2(v.net), "n": int(v.n), "category": v.category} for k, v in tm.iterrows()]
    big = spend[(spend.cost_eur >= 150) & ~spend.category.isin(["Housing – rent", "Education"])].sort_values("cost_eur", ascending=False)
    data["one_offs"] = [{"date": r.date, "merchant": r.merchant, "category": r.category, "eur": r2(r.cost_eur),
                         "description": r.description, "context": r.context} for r in big.itertuples()]

    # ---------- friends
    data["friends"] = friends_view(df)

    # ---------- overview
    fam_total = data["family"]["total_eur"]
    data["overview"] = {
        "family_eur": fam_total, "family_ron": data["family"]["total_ron"],
        "other_income_eur": r2(sum(v for k, v in data["income_totals"].items() if not k.startswith("Family"))),
        "spending_eur": r2(spend.net_cost_eur.sum()),
        "one_off_eur": r2(spend[spend.category.isin(one_off_cats)].net_cost_eur.sum()),
        "daily_spending_eur": r2(daily.net_cost_eur.sum()),
        "months": len(months),
        "avg_month_eur": r2(daily.net_cost_eur.sum() / max(len(months), 1)),
        "fx_fees_eur": data["fx"]["fees_total"],
        "trips": len(data["trips"]),
        "unrecognised": int((df.category == "Unrecognised").sum()),
        "unidentified": int((df.category == "Unidentified person").sum()),
    }
    return data


def family_view(fam, pairs, months, df):
    res = {"total_ron": r2(fam[fam.Currency == "RON"].Amount.sum()), "total_eur": r2(fam.amount_eur.sum())}
    res["by_parent"] = []
    for p, g in fam.groupby("parent"):
        ron = g[g.Currency == "RON"].Amount
        res["by_parent"].append({
            "parent": p, "count": int(len(g)), "eur": r2(g.amount_eur.sum()),
            "ron": r2(ron.sum()), "median_ron": r2(ron.median()) if len(ron) else None,
            "typical_ron": r2(ron.mode().iloc[0]) if len(ron) else None,
            "first": g.date.min(), "last": g.date.max(),
            "median_gap_days": r2(g.sort_values("completed").completed.diff().dt.days.median()),
        })
    pm = fam.pivot_table(index="month", columns="parent", values="amount_eur", aggfunc="sum").reindex(months).fillna(0)
    res["monthly_eur"] = {p: [r2(x) for x in pm[p]] for p in pm.columns}
    fam = fam.assign(year=fam.completed.dt.year)
    py = fam.pivot_table(index="year", columns="parent", values="amount_eur", aggfunc="sum").fillna(0)
    pyr = fam[fam.Currency == "RON"].pivot_table(index="year", columns="parent", values="Amount", aggfunc="sum").fillna(0)
    res["yearly"] = [{"year": int(y), **{p: r2(py.loc[y, p]) for p in py.columns},
                      "ron": {p: r2(pyr.loc[y, p]) if y in pyr.index and p in pyr.columns else 0 for p in py.columns}}
                     for y in py.index]
    # day-of-month histogram (Mom vs Dad)
    res["day_of_month"] = {p: [int(((g.completed.dt.day) == d).sum()) for d in range(1, 32)]
                           for p, g in fam.groupby("parent")}
    # how long money sits in RON before an exchange
    r2e = pairs[pairs.direction == "RON→EUR"]
    waits = []
    for r in fam[fam.Currency == "RON"].itertuples():
        nxt = r2e[r2e.ts >= r.started]
        if not nxt.empty:
            waits.append((nxt.ts.iloc[0] - r.started).total_seconds() / 86400)
    res["wait_days_median"] = r2(float(np.median(waits))) if waits else None
    res["wait_days_mean"] = r2(float(np.mean(waits))) if waits else None
    res["wait_hist"] = [int(sum(1 for w in waits if lo <= w < hi)) for lo, hi in
                        [(0, 1), (1, 3), (3, 7), (7, 14), (14, 30), (30, 9999)]]
    res["wait_labels"] = ["< 1 day", "1–3 days", "3–7 days", "1–2 weeks", "2–4 weeks", "> 4 weeks"]
    # coverage: family money vs spending
    return res


def fx_view(pairs):
    p = pairs[(pairs.direction == "RON→EUR") & (pairs.eur >= 1)].copy()
    if p.empty:
        return {}
    first_rate = p.rate.iloc[0]
    p["eur_at_first"] = p.ron / first_rate
    p["gain"] = p.eur - p.eur_at_first
    res = {
        "first_rate": r2(first_rate), "last_rate": r2(p.rate.iloc[-1]),
        "series": [{"date": r.date, "rate": round(r.rate, 4), "ron": r.ron, "eur": r.eur, "fee": r2(r.fee_eur),
                    "per1000": r2(1000 / r.rate), "gain": r2(r.gain)} for r in p.itertuples()],
        "cum_gain": [r2(x) for x in p.gain.cumsum()],
        "total_gain": r2(p.gain.sum()),
        "fees_total": r2(pairs.fee_eur.sum()),
        "fees_count": int((pairs.fee_eur > 0.005).sum()),
        "ron_total": r2(p.ron.sum()), "eur_total": r2(p.eur.sum()),
        "avg_rate": r2(p.ron.sum() / p.eur.sum()),
        "best": p.nsmallest(3, "rate")[["date", "rate", "ron", "eur"]].round(4).to_dict("records"),
        "worst": p.nlargest(3, "rate")[["date", "rate", "ron", "eur"]].round(4).to_dict("records"),
        "count": int(len(p)),
    }
    return res


def housing_view(df, rules):
    rent = df[(df.category == "Housing – rent") & (df.flow == "expense")].sort_values("completed")
    contrib = df[df.flow == "housing_contribution"]
    by_target = contrib.groupby("matched_to")
    rows = []
    for r in rent.itertuples():
        c = by_target.get_group(r.id) if r.id in by_target.groups else None
        rows.append({"date": r.date, "month": r.month, "landlord": r.merchant, "rent": r2(r.cost_eur),
                     "contributions": [{"date": x.date, "eur": r2(x.amount_eur)} for x in c.itertuples()] if c is not None else [],
                     "contrib_total": r2(c.amount_eur.sum()) if c is not None else 0.0,
                     "share": r2(r.cost_eur - (c.amount_eur.sum() if c is not None else 0)), "period": r.period})
    other = df[df.category.isin(["Utilities", "Taxes", "Housing – other"]) & df.flow.isin(SPEND_FLOWS)]
    util = other.pivot_table(index="month", columns="merchant", values="net_cost_eur", aggfunc="sum").fillna(0)
    hc = rules.get("housing_contribution", {})
    return {
        "rows": rows,
        "rent_total": r2(rent.cost_eur.sum()), "contrib_total": r2(contrib.amount_eur.sum()),
        "share_total": r2(rent.cost_eur.sum() - contrib.amount_eur.sum()),
        "flatmate": hc.get("person", "").title(),
        "rule": f"A transfer from {hc.get('person', '').title()} counts as a housing contribution when it is at least "
                f"€{hc.get('min_near_rent')} and within {hc.get('window_days')} days of a rent payment, or at least "
                f"€{hc.get('min_any_time')} at any time. Each one is attached to the nearest rent payment.",
        "utilities": [{"merchant": m, "net": r2(util[m].sum()),
                       "category": other[other.merchant == m].category.iloc[0]} for m in util.columns],
        "utilities_total": r2(other.net_cost_eur.sum()),
    }


def period_view(spend, rules, df, one_offs=None):
    out = []
    for p in rules["periods"]:
        s, e = pd.Timestamp(p["start"]), min(pd.Timestamp(p["end"]), df.completed.max().normalize())
        if e < s:
            continue
        g = spend[spend.period == p["name"]]
        days = (e - s).days + 1
        months = days / 30.44
        cats = g.groupby("category").net_cost_eur.sum().sort_values(ascending=False)
        out.append({"name": p["name"], "start": p["start"], "end": e.strftime("%Y-%m-%d"), "home": p.get("home"),
                    "note": p.get("note"), "days": days, "total": r2(g.net_cost_eur.sum()),
                    "per_month": r2(g.net_cost_eur.sum() / months),
                    "per_month_ex_rent": r2(g[g.category != "Housing – rent"].net_cost_eur.sum() / months),
                    "one_off": r2(one_offs[one_offs.period == p["name"]].net_cost_eur.sum()) if one_offs is not None else 0,
                    "categories": {c: r2(v / months) for c, v in cats.items()}})
    return out


def trip_view(df, trips):
    if trips is None or trips.empty:
        return []
    out = []
    for t in trips.itertuples():
        g = df[(df.trip_id == t.id) & df.flow.isin(SPEND_FLOWS) & ~df.category.isin(["Deposits", "Investments – Crypto"])]
        cats = g.groupby("category").net_cost_eur.sum().sort_values(ascending=False)
        out.append({"id": t.id, "name": g.trip.iloc[0] if len(g) else t.name, "default_name": t.default_name,
                    "start": t.start.strftime("%Y-%m-%d"), "end": t.end.strftime("%Y-%m-%d"), "days": int(t.days),
                    "country": t.country, "total": r2(g.net_cost_eur.sum()), "n": int(len(g)),
                    "per_day": r2(g.net_cost_eur.sum() / t.days),
                    "categories": {c: r2(v) for c, v in cats.items() if abs(v) >= 0.01}})
    return sorted(out, key=lambda x: x["start"])


def behaviour_view(df, spend, fam, pairs):
    res = {}
    day_spend = spend.copy()
    # discretionary spending = excludes rent, utilities, taxes, education, subscriptions
    fixed = {"Housing – rent", "Housing – other", "Utilities", "Taxes", "Education", "Subscriptions",
             "Revolut spending", "Sports & clubs"}
    disc = day_spend[~day_spend.category.isin(fixed)]
    cards = disc[disc.Type.isin(CARD_TYPES)]
    hours = cards.groupby(cards.started.dt.hour).net_cost_eur.agg(["sum", "size"]).reindex(range(24)).fillna(0)
    res["hour_sum"] = [r2(x) for x in hours["sum"]]
    res["hour_count"] = [int(x) for x in hours["size"]]
    night = cards[cards.started.dt.hour < 5]
    res["night"] = {"eur": r2(night.net_cost_eur.sum()), "share": r2(100 * night.net_cost_eur.sum() / cards.net_cost_eur.sum()),
                    "count": int(len(night)),
                    "top": night.groupby("category").net_cost_eur.sum().sort_values(ascending=False).head(5).round(2).to_dict()}
    # weekday vs weekend (average per calendar day)
    alldays = pd.date_range(df.sday.min(), df.sday.max(), freq="D")
    daily = disc.groupby("sday").net_cost_eur.sum().reindex(alldays).fillna(0)
    wd = daily.groupby(daily.index.dayofweek).mean()
    res["weekday_avg"] = [r2(wd.get(i, 0)) for i in range(7)]
    res["weekday_labels"] = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    # week after family money arrives
    arrivals = sorted(set(fam.sday))
    after = pd.Series(False, index=alldays)
    for a in arrivals:
        after[(alldays >= a) & (alldays < a + pd.Timedelta(days=7))] = True
    res["after_money"] = {"avg_7days_after": r2(daily[after].mean()), "avg_other_days": r2(daily[~after].mean()),
                          "lift_pct": r2(100 * (daily[after].mean() / daily[~after].mean() - 1)) if daily[~after].mean() else None,
                          "arrivals": len(arrivals)}
    # runway: how long each RON→EUR top-up lasts (until the next top-up), and whether
    # the EUR balance ran below €50 before the next one arrived
    eur = df[(df.Currency == "EUR") & df.Balance.notna()].sort_values(["completed", "started"])
    tops = pairs[(pairs.direction == "RON→EUR") & (pairs.eur >= 100)].reset_index(drop=True)
    runway = []
    for i, p in tops.iterrows():
        nxt = tops.ts.iloc[i + 1] if i + 1 < len(tops) else None
        win = eur[(eur.completed >= p.ts) & ((eur.completed < nxt) if nxt is not None else True)]
        low = win[win.Balance < 50]
        runway.append({"date": p.date, "eur": p.eur,
                       "days": int((nxt - p.ts).days) if nxt is not None else None,
                       "ran_low": bool(len(low)),
                       "days_to_low": int((low.completed.iloc[0] - p.ts).days) if len(low) else None})
    res["runway"] = runway
    done = [x for x in runway if x["days"] is not None]
    res["runway_median"] = r2(float(np.median([x["days"] for x in done]))) if done else None
    res["ran_low_share"] = r2(100 * sum(x["ran_low"] for x in done) / len(done)) if done else None
    lows = [x["days_to_low"] for x in done if x["ran_low"]]
    res["days_to_low_median"] = r2(float(np.median(lows))) if lows else None
    # habits by month
    months = month_range(df.completed.min(), df.completed.max())
    hab = spend[spend.category.isin(["Smoking", "Food delivery", "Going out"])]
    hm = hab.pivot_table(index="month", columns="category", values="net_cost_eur", aggfunc="sum").reindex(months).fillna(0)
    res["habits"] = {c: [r2(x) for x in hm[c]] for c in hm.columns}
    res["habit_totals"] = {c: r2(hm[c].sum()) for c in hm.columns}
    return res


def recurring_view(df):
    s = df[df.flow == "expense"].copy()
    end = df.completed.max()
    out = []
    for m, g in s.groupby("merchant"):
        months = g.month.nunique()
        if months < 3:
            continue
        g = g.sort_values("completed")
        gaps = g.completed.diff().dt.days.dropna()
        monthly = 20 <= gaps.median() <= 40 if len(gaps) else False
        steady = g.cost_eur.std() / max(g.cost_eur.median(), 0.01) < 0.25
        if not ((monthly and steady) or g.category.iloc[0] in ("Subscriptions", "Utilities", "Housing – rent")):
            continue
        last = g.completed.max()
        out.append({"merchant": m, "category": g.category.iloc[0], "count": int(len(g)), "months": int(months),
                    "first": g.date.min(), "last": g.date.max(), "typical_eur": r2(g.cost_eur.median()),
                    "total_eur": r2(g.cost_eur.sum()), "active": bool((end - last).days <= 45),
                    "currencies": "/".join(sorted(g.Currency.unique()))})
    return sorted(out, key=lambda x: (-x["active"], -x["total_eur"]))


def friends_view(df):
    p = df[df.person.notna() & ~df.flow.isin(["income"]) & (df.role.fillna("friend").isin(["friend", "flatmate"]))]
    out = []
    for name, g in p.groupby("person"):
        sent = -g[g.net_eur < 0].net_eur.sum()
        got = g[g.net_eur > 0]
        out.append({"person": name, "role": g.role.dropna().iloc[0] if g.role.notna().any() else "friend",
                    "sent": r2(sent), "received": r2(got.net_eur.sum()),
                    "matched": r2(got[got.flow == "reimbursement_matched"].net_eur.sum()),
                    "housing": r2(got[got.flow == "housing_contribution"].net_eur.sum()),
                    "settlement": r2(got[got.flow.isin(["settlement", "unidentified_in"])].net_eur.sum()),
                    "n": int(len(g))})
    return sorted(out, key=lambda x: -(x["sent"] + x["received"]))


# ============================================================== outputs
LEDGER_COLS = ["id", "date", "when", "Currency", "Type", "flow", "category", "merchant", "person", "role",
               "description", "context", "period", "trip", "place", "Amount", "Fee", "rate", "amount_eur",
               "fee_eur", "cost_eur", "reimbursed_eur", "net_cost_eur", "matched_to", "match_kind",
               "income_type", "paid_from_ron", "suggestion", "raw_description"]


def write_ledger(df, path):
    out = df.sort_values(["completed", "started"])[LEDGER_COLS].copy()
    for c in ("amount_eur", "fee_eur", "cost_eur", "reimbursed_eur", "net_cost_eur"):
        out[c] = out[c].round(2)
    out["rate"] = out["rate"].round(4)
    out.rename(columns={"Currency": "currency", "Type": "type", "Amount": "amount", "Fee": "fee",
                        "raw_description": "original_description"}).to_csv(path, index=False, encoding="utf-8")


def clean(o):
    """Make data JSON-safe: NaN/NA -> None, numpy scalars -> Python."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        return None if math.isnan(o) else float(o)
    if o is pd.NaT or o is pd.NA:
        return None
    return o


def ledger_for_html(df):
    d = df.sort_values(["completed", "started"], ascending=False)
    rows = []
    for r in d.itertuples():
        rows.append([r.id, r.date, r.when, r.Currency, r.flow, txt(r.category), txt(r.merchant), txt(r.person),
                     txt(r.description), txt(r.context), txt(r.trip), r2(r.Amount), r2(r.Fee), r2(r.net_eur),
                     r2(r.reimbursed_eur) or 0, r2(r.net_cost_eur),
                     txt(r.matched_to), txt(r.suggestion), r.Description, r.Type])
    return rows


# ============================================================== HTML report (self-contained)
CSS = r"""
:root{color-scheme:light;--page:#f9f9f7;--surface:#fcfcfb;--card:#ffffff;--ink:#0b0b0b;--ink2:#52514e;--muted:#898781;
--grid:#e1e0d9;--axis:#c3c2b7;--ring:rgba(11,11,11,.10);--accent:#2a78d6;--good:#006300;--bad:#d03b3b;--warnbg:#fff6e0;
--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--s4:#eda100;--s5:#e87ba4;--s6:#008300;--s7:#6250d6;--s8:#e34948;--other:#b9b7ae}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--page:#0d0d0d;--surface:#1a1a19;--card:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;
--muted:#898781;--grid:#2c2c2a;--axis:#383835;--ring:rgba(255,255,255,.10);--accent:#3987e5;--good:#0ca30c;--bad:#e66767;--warnbg:#2b2410;
--s1:#3987e5;--s2:#d95926;--s3:#199e70;--s4:#c98500;--s5:#d55181;--s6:#0ca30c;--s7:#9085e9;--s8:#e66767;--other:#5d5c57}}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:var(--page);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header.top{position:sticky;top:0;z-index:20;background:var(--page);border-bottom:1px solid var(--ring)}
.topin{max-width:1240px;margin:0 auto;padding:10px 20px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
.topin h1{font-size:16px;margin:0;font-weight:650}
nav a{color:var(--ink2);text-decoration:none;font-size:13px;padding:4px 8px;border-radius:6px;white-space:nowrap}
nav a:hover{background:var(--ring);color:var(--ink)}nav{display:flex;flex-wrap:wrap;gap:2px;flex:1}
main{max-width:1240px;margin:0 auto;padding:8px 20px 80px}
section{padding-top:28px;scroll-margin-top:56px}section>h2{font-size:22px;margin:0 0 4px;font-weight:650}
.lead{color:var(--ink2);margin:0 0 16px;max-width:860px}
.grid{display:grid;gap:14px}.g2{grid-template-columns:repeat(auto-fit,minmax(420px,1fr))}
.g3{grid-template-columns:repeat(auto-fit,minmax(300px,1fr))}.tiles{grid-template-columns:repeat(auto-fit,minmax(170px,1fr))}
.card{background:var(--card);border:1px solid var(--ring);border-radius:12px;padding:16px;min-width:0}
.card h3{font-size:14px;margin:0 0 2px;font-weight:600}.card .sub{color:var(--muted);font-size:12px;margin:0 0 10px}
.tile .v{font-size:26px;font-weight:650;letter-spacing:-.01em;font-variant-numeric:tabular-nums}
.tile .l{color:var(--ink2);font-size:12px}.tile .d{color:var(--muted);font-size:12px;margin-top:2px}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{padding:6px 8px;border-bottom:1px solid var(--grid);text-align:left;vertical-align:top}
th{color:var(--ink2);font-weight:600;font-size:12px;position:sticky;top:0;background:var(--card)}
td:first-child{white-space:nowrap}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.tw{max-height:520px;overflow:auto;border-radius:8px}
.muted{color:var(--muted)}.small{font-size:12px}.pos{color:var(--good)}.neg{color:var(--bad)}
.chip{display:inline-block;padding:1px 8px;border-radius:999px;background:var(--ring);font-size:11.5px;color:var(--ink2);white-space:nowrap}
.sw{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px}
.legend{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;color:var(--ink2);margin:4px 0 8px}
.chart{position:relative;width:100%}.chart svg{display:block;width:100%;overflow:visible}
.tip{position:absolute;pointer-events:none;background:var(--card);border:1px solid var(--ring);box-shadow:0 4px 18px rgba(0,0,0,.12);
border-radius:8px;padding:8px 10px;font-size:12px;min-width:150px;z-index:5;display:none;white-space:nowrap}
.tip b{display:block;margin-bottom:4px}.tip .r{display:flex;justify-content:space-between;gap:16px}
.tip .r span:last-child{font-variant-numeric:tabular-nums}
.hb{display:grid;grid-template-columns:minmax(120px,190px) 1fr 90px;gap:6px 10px;align-items:center;font-size:13px}
.hb .bar{height:12px;border-radius:0 4px 4px 0;background:var(--s1);min-width:1px}.hb .val{text-align:right;font-variant-numeric:tabular-nums}
.hb .lab{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
input,select,button{font:inherit;font-size:13px;color:var(--ink);background:var(--surface);border:1px solid var(--axis);border-radius:7px;padding:5px 8px}
button{cursor:pointer}button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
button.link{border:none;background:none;color:var(--accent);padding:0 4px}
.controls{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0 0 10px}
.banner{display:none;background:var(--warnbg);border:1px solid var(--ring);border-radius:10px;padding:10px 14px;margin:14px 0 0;
align-items:center;gap:12px;flex-wrap:wrap}.banner.on{display:flex}
.edited{box-shadow:inset 3px 0 0 var(--s4)}
details summary{cursor:pointer;color:var(--ink2)}
.ok{color:var(--good)}.bad{color:var(--bad)}
.pager{display:flex;gap:8px;align-items:center;margin-top:8px;font-size:12px;color:var(--ink2)}
.note{font-size:12px;color:var(--muted);margin-top:8px}
.tag{font-size:11px;color:var(--muted)}
.editor{background:var(--surface);border:1px solid var(--ring);border-radius:8px;padding:10px;display:flex;flex-wrap:wrap;gap:8px;align-items:center}
@media print{header.top,.controls,.banner,button{display:none!important}}
"""

JS = r"""
const D = JSON.parse(document.getElementById('data').textContent);
const RULES = JSON.parse(document.getElementById('rules').textContent);
const COLS = Object.fromEntries(D.ledger_cols.map((c,i)=>[c,i]));
const $ = (s,el=document)=>el.querySelector(s);
const esc = s => String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const eur = (x,d=0)=> x==null||isNaN(x)?'–':(x<0?'−':'')+'€'+Math.abs(x).toLocaleString('en-GB',{minimumFractionDigits:d,maximumFractionDigits:d});
const eur2 = x => eur(x,2);
const ron = x => x==null?'–':Math.round(x).toLocaleString('en-GB')+' RON';
const num = (x,d=0)=> x==null?'–':Number(x).toLocaleString('en-GB',{minimumFractionDigits:d,maximumFractionDigits:d});
const SER = i => `var(--s${i+1})`;
const MON = m => {const [y,mo]=m.split('-');return ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][+mo-1]+' '+y.slice(2)};
const FLOW = {expense:'Spending',refund:'Refund',income:'Income',exchange:'Currency exchange',housing_contribution:'Flatmate contribution',
  reimbursement_matched:'Reimbursement (netted)',settlement:'Settlement with friend',own_topup:'Own top-up',investment:'Crypto',
  unidentified_in:'From unidentified user'};

// ------------------------------------------------------------------ edits (kept in this browser, exported as rules.json)
const KEY='spending-report-edits-v1';
let E={overrides:{},merchants:{},people:{},trip_names:{}};
try{const s=localStorage.getItem(KEY); if(s) E=Object.assign(E,JSON.parse(s));}catch(e){}
function saveE(){try{localStorage.setItem(KEY,JSON.stringify(E));}catch(e){} refreshBanner();}
function nEdits(){return Object.keys(E.overrides).length+Object.keys(E.merchants).length+Object.keys(E.people).length+Object.keys(E.trip_names).length}
function refreshBanner(){const n=nEdits();const b=$('#banner');b.classList.toggle('on',n>0);$('#nedits').textContent=n;}
function effCat(r){const o=E.overrides[r[0]];if(o&&o.category)return o.category;const m=E.merchants[r[COLS.merchant]];if(m&&m.category)return m.category;return r[COLS.category]}
function effPerson(r){const o=E.overrides[r[0]];return (o&&o.person)||r[COLS.person]}
function isEdited(r){return !!(E.overrides[r[0]]||E.merchants[r[COLS.merchant]])}
function downloadRules(){
  const out=JSON.parse(JSON.stringify(RULES));
  out.overrides=Object.assign(out.overrides||{},E.overrides);
  out.merchants=out.merchants||{};
  for(const [k,v] of Object.entries(E.merchants)){out.merchants[k]=Object.assign(out.merchants[k]||{},v); delete out.merchants[k].suggestion;}
  out.people=Object.assign(out.people||{},E.people);
  out.trip_names=Object.assign(out.trip_names||{},E.trip_names);
  const blob=new Blob([JSON.stringify(out,null,1)],{type:'application/json'});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='rules.json';a.click();
}
function clearEdits(){if(confirm('Discard all edits made in this report?')){E={overrides:{},merchants:{},people:{},trip_names:{}};saveE();renderAll();}}
const CAT_OPTS = c => D.categories.map(x=>`<option${x===c?' selected':''}>${esc(x)}</option>`).join('');

// ------------------------------------------------------------------ mini chart library (SVG)
function niceTicks(min,max,n=5){
  if(max===min){max=min+1}
  const span=max-min, step0=span/n, mag=Math.pow(10,Math.floor(Math.log10(step0)));
  const step=[1,2,2.5,5,10].map(s=>s*mag).find(s=>span/s<=n)||10*mag;
  const lo=Math.floor(min/step)*step, hi=Math.ceil(max/step)*step, t=[];
  for(let v=lo;v<=hi+1e-9;v+=step)t.push(+v.toFixed(10));
  return t;
}
function tipHTML(title,rows){return `<b>${esc(title)}</b>`+rows.map(r=>`<div class="r"><span>${r.c?`<span class="sw" style="background:${r.c}"></span>`:''}${esc(r.k)}</span><span>${r.v}</span></div>`).join('')}
function legend(series){return series.length<2?'':`<div class="legend">${series.map((s,i)=>`<span><span class="sw" style="background:${s.color||SER(i)}"></span>${esc(s.name)}</span>`).join('')}</div>`}
/* spec: {labels:[], series:[{name, values, color}], type:'bar'|'line', stacked, height, fmt, xfmt, yfmt, dots, zero, xEvery, tipTitle, totalRow} */
function chart(el, spec){
  const H=spec.height||240, padL=56, padR=12, padT=10, padB=28;
  el.innerHTML=legend(spec.series)+'<div class="chart"><svg></svg><div class="tip"></div></div>';
  const wrap=$('.chart',el), svg=$('svg',wrap), tip=$('.tip',wrap);
  const draw=()=>{
    const W=Math.max(wrap.clientWidth,320), iw=W-padL-padR, ih=H-padT-padB, n=spec.labels.length;
    const fmt=spec.fmt||eur, yfmt=spec.yfmt||fmt;
    let vals=[];
    if(spec.stacked){for(let i=0;i<n;i++){let p=0,m=0;spec.series.forEach(s=>{const v=s.values[i]||0;v>=0?p+=v:m+=v});vals.push(p,m)}}
    else spec.series.forEach(s=>s.values.forEach(v=>v!=null&&vals.push(v)));
    let lo=Math.min(0,...vals), hi=Math.max(0,...vals);
    if(spec.zero===false&&vals.length){lo=Math.min(...vals);hi=Math.max(...vals);const pd=(hi-lo)*.08||1;lo-=pd;hi+=pd}
    const ticks=niceTicks(lo,hi,spec.ticks||5); lo=ticks[0]; hi=ticks[ticks.length-1];
    const y=v=>padT+ih-(v-lo)/(hi-lo)*ih, bw=iw/n, x=i=>padL+bw*i+bw/2;
    let g=`<g>`;
    ticks.forEach(t=>{g+=`<line x1="${padL}" x2="${W-padR}" y1="${y(t)}" y2="${y(t)}" stroke="var(--grid)" stroke-width="1"/>`+
      `<text x="${padL-8}" y="${y(t)+4}" text-anchor="end" font-size="11" fill="var(--muted)">${esc(yfmt(t))}</text>`});
    g+=`<line x1="${padL}" x2="${W-padR}" y1="${y(0)}" y2="${y(0)}" stroke="var(--axis)"/>`;
    const every=spec.xEvery||Math.max(1,Math.ceil(n/(iw/64)));
    spec.labels.forEach((l,i)=>{if(i%every===0)g+=`<text x="${x(i)}" y="${H-8}" text-anchor="middle" font-size="11" fill="var(--muted)">${esc((spec.xfmt||(z=>z))(l))}</text>`});
    if(spec.type==='bar'){
      const k=spec.stacked?1:spec.series.length, gap=Math.min(2,bw*.1), inner=Math.max(1,bw*.78), w=Math.max(1,(inner-(k-1)*gap)/k);
      for(let i=0;i<n;i++){
        let pos=0,neg=0;
        spec.series.forEach((s,j)=>{const v=s.values[i]||0;if(!v)return;
          let x0,y0,y1;
          if(spec.stacked){x0=x(i)-inner/2; if(v>=0){y0=y(pos+v);y1=y(pos);pos+=v}else{y0=y(neg);y1=y(neg+v);neg+=v}}
          else{x0=x(i)-inner/2+j*(w+gap); y0=v>=0?y(v):y(0); y1=v>=0?y(0):y(v)}
          const h=Math.max(.5,y1-y0-(spec.stacked?1:0));
          g+=`<rect x="${x0}" y="${y0}" width="${spec.stacked?inner:w}" height="${h}" rx="${Math.min(3,w/3)}" fill="${s.color||SER(j)}"/>`;
        });
      }
    } else {
      spec.series.forEach((s,j)=>{
        const pts=s.values.map((v,i)=>v==null?null:[x(i),y(v)]);
        let d='',on=false;pts.forEach(p=>{if(!p){on=false;return}d+=(on?'L':'M')+p[0].toFixed(1)+','+p[1].toFixed(1);on=true});
        g+=`<path d="${d}" fill="none" stroke="${s.color||SER(j)}" stroke-width="2" stroke-linejoin="round"/>`;
        if(spec.dots)pts.forEach(p=>{if(p)g+=`<circle cx="${p[0]}" cy="${p[1]}" r="3.5" fill="${s.color||SER(j)}" stroke="var(--card)" stroke-width="1.5"/>`});
      });
    }
    g+=`<line class="xh" x1="0" x2="0" y1="${padT}" y2="${padT+ih}" stroke="var(--axis)" stroke-dasharray="3 3" style="display:none"/>`;
    g+=`<rect class="hit" x="${padL}" y="${padT}" width="${iw}" height="${ih}" fill="transparent"/></g>`;
    svg.setAttribute('viewBox',`0 0 ${W} ${H}`); svg.setAttribute('height',H); svg.innerHTML=g;
    const hit=$('.hit',svg), xh=$('.xh',svg);
    hit.onmousemove=ev=>{
      const r=svg.getBoundingClientRect(); const px=(ev.clientX-r.left)*(W/r.width); const i=Math.max(0,Math.min(n-1,Math.floor((px-padL)/bw)));
      xh.setAttribute('x1',x(i));xh.setAttribute('x2',x(i));xh.style.display='';
      const rows=spec.series.map((s,j)=>({k:s.name,v:fmt(s.values[i]),c:s.color||SER(j),raw:s.values[i]})).filter(z=>z.raw!=null&&(z.raw!==0||spec.series.length<4));
      if(spec.totalRow&&spec.series.length>1)rows.push({k:'Total',v:fmt(spec.series.reduce((a,s)=>a+(s.values[i]||0),0))});
      if(spec.extraTip)rows.push(...spec.extraTip(i));
      tip.innerHTML=tipHTML((spec.tipTitle||spec.xfmt||(z=>z))(spec.labels[i],i),rows.length?rows:[{k:'',v:'no data'}]);
      tip.style.display='block';
      const tx=(x(i)/W)*r.width; tip.style.left=Math.min(r.width-tip.offsetWidth-4,Math.max(0,tx+12))+'px'; tip.style.top='8px';
    };
    hit.onmouseleave=()=>{tip.style.display='none';xh.style.display='none'};
  };
  draw(); new ResizeObserver(()=>draw()).observe(wrap);
}
function hbars(el, items, opt={}){
  const max=Math.max(...items.map(i=>Math.abs(i.v)),1);
  el.innerHTML=`<div class="hb">`+items.map(i=>`<div class="lab" title="${esc(i.k)}">${esc(i.k)}</div><div><div class="bar" style="width:${Math.abs(i.v)/max*100}%;background:${i.c||'var(--s1)'}" title="${esc(i.k)}: ${(opt.fmt||eur)(i.v)}"></div></div><div class="val">${(opt.fmt||eur)(i.v)}${i.s?`<div class="tag">${esc(i.s)}</div>`:''}</div>`).join('')+`</div>`;
}
function table(el, cols, rows, opt={}){
  el.innerHTML=`<div class="tw" style="${opt.maxh?`max-height:${opt.maxh}px`:''}"><table><thead><tr>${cols.map(c=>`<th class="${c.n?'n':''}">${esc(c.h)}</th>`).join('')}</tr></thead><tbody>`+
    rows.map(r=>`<tr${opt.rowAttr?opt.rowAttr(r):''}>${cols.map(c=>`<td class="${c.n?'n':''}">${c.f?c.f(r):esc(r[c.k])}</td>`).join('')}</tr>`).join('')+`</tbody></table></div>`;
}
const tile=(v,l,d='')=>`<div class="card tile"><div class="v">${v}</div><div class="l">${esc(l)}</div>${d?`<div class="d">${d}</div>`:''}</div>`;

// ------------------------------------------------------------------ sections
function rOverview(){
  const o=D.overview;
  $('#ov-tiles').innerHTML=[
    tile(eur(o.family_eur),'Received from family',`${ron(o.family_ron)} since ${D.range[0]}`),
    tile(eur(o.other_income_eur),'Other income','Scholarships, CAF aid, compensation'),
    tile(eur(o.spending_eur),'Total spending, all time (net)',`Includes ${eur(o.one_off_eur)} ${D.one_off_categories.join(', ').toLowerCase()}. After refunds, reimbursements and Morgan\'s share; excludes deposits & crypto`),
    tile(eur(o.avg_month_eur),'Day-to-day spending per month',`${o.months} months · excludes ${D.one_off_categories.join(', ').toLowerCase()}`),
    tile(String(o.trips),'Trips detected','Rename them in Life periods & trips'),
    tile(eur2(o.fx_fees_eur),'Currency conversion fees','RON→EUR exchanges'),
  ].join('');
  const fam=D.months.map((m,i)=>Object.values(D.family.monthly_eur).reduce((a,s)=>a+(s[i]||0),0));
  chart($('#ov-chart'),{type:'line',labels:D.months,xfmt:MON,height:260,series:[
    {name:'Family support received',values:fam,color:'var(--s1)'},{name:'Day-to-day net spending',values:D.spend_month,color:'var(--s2)'}],
    extraTip:i=>[{k:'Difference',v:eur(fam[i]-D.spend_month[i])}]});
  const c=D.checks;
  const ex=Object.entries(c.exclusions).map(([k,v])=>`<li>${esc(k)}: <b>${v}</b></li>`).join('');
  const bal=c.balances.map(b=>`<li>${b.currency}: recomputed ${num(b.recomputed,2)} vs reported ${num(b.reported,2)} on ${b.as_of} — <span class="${b.ok?'ok':'bad'}">${b.ok?'matches':'MISMATCH'}</span></li>`).join('');
  $('#ov-checks').innerHTML=`<h3>Data checks</h3><p class="sub">Every number in this report can be traced back to these rows.</p>
   <ul class="small"><li>Rows in file: <b>${c.input_rows}</b> (${Object.entries(c.input_by_currency_product).map(([k,v])=>k+' '+v).join(', ')})</li>
   <li>Rows analysed: <b>${c.kept_rows}</b></li>${ex}
   <li>RON↔EUR exchanges paired: <b>${c.exchange_pairs}</b>; unpaired legs: ${c.exchange_unpaired.length} ${c.exchange_unpaired.map(u=>`<span class="chip">${u.date} ${u.currency} ${u.amount}</span>`).join(' ')}</li>
   <li>Balance reconciliation (all Current rows, full file):<ul>${bal}</ul></li></ul>`;
}
function rIncome(){
  const F=D.family, ORD=['Mom','Dad','Parents (unspecified)'], P=[...F.by_parent].sort((a,b)=>ORD.indexOf(a.parent)-ORD.indexOf(b.parent));
  $('#inc-tiles').innerHTML=P.map(p=>tile(eur(p.eur),`From ${p.parent}`,p.ron?`${ron(p.ron)} · ${p.count} transfers · median ${ron(p.median_ron)} · every ~${num(p.median_gap_days)} days`:`${p.count} transfers in EUR (${p.first} → ${p.last})`)).join('')+
    tile(F.wait_days_median==null?'–':num(F.wait_days_median,1)+' days','Median time money sits in RON','Between arrival and the next RON→EUR exchange');
  const parents=ORD.filter(p=>p in F.monthly_eur);
  chart($('#inc-month'),{type:'bar',stacked:true,labels:D.months,xfmt:MON,height:260,totalRow:true,
    series:parents.map((p,i)=>({name:p,values:F.monthly_eur[p],color:SER(i)}))});
  const yr=F.yearly;
  table($('#inc-year'),[{h:'Year',k:'year'},...parents.flatMap(p=>(P.find(x=>x.parent===p).ron?[{h:p+' RON',n:1,f:r=>num(r.ron[p])}]:[]).concat([{h:p.replace(' (unspecified)','')+' EUR',n:1,f:r=>eur(r[p])}])),
    {h:'Total (EUR)',n:1,f:r=>eur(parents.reduce((a,p)=>a+(r[p]||0),0))}],
    [...yr,{year:'All time',ron:Object.fromEntries(parents.map(p=>[p,yr.reduce((a,r)=>a+(r.ron[p]||0),0)])),...Object.fromEntries(parents.map(p=>[p,yr.reduce((a,r)=>a+(r[p]||0),0)]))}]);
  const days=[...Array(31)].map((_,i)=>String(i+1));
  chart($('#inc-dom'),{type:'bar',labels:days,height:200,fmt:v=>num(v)+' transfers',yfmt:v=>num(v),xEvery:2,tipTitle:l=>'Day '+l+' of the month',
    series:parents.map((p,i)=>({name:p,values:F.day_of_month[p],color:SER(i)}))});
  hbars($('#inc-wait'),F.wait_labels.map((l,i)=>({k:l,v:F.wait_hist[i]})),{fmt:v=>num(v)+'×'});
  const other=D.income_rows.filter(r=>!r.type.startsWith('Family'));
  table($('#inc-other'),[{h:'Date',k:'date'},{h:'Type',k:'type'},{h:'From',k:'from'},{h:'Amount',n:1,f:r=>r.currency==='RON'?ron(r.amount):eur2(r.amount)},{h:'EUR',n:1,f:r=>eur2(r.eur)}],other);
  const oi=D.other_inflows;
  $('#inc-oth-note').innerHTML=`Not counted as income: refunds ${eur(oi.refunds_eur)} (netted against spending), own top-ups ${eur(oi.own_topups_eur)}, unmatched money from friends ${eur(oi.settlements_eur)}.`;
}
function rFx(){
  const F=D.fx; if(!F.series){$('#fx').innerHTML+='<p>No exchanges.</p>';return}
  $('#fx-tiles').innerHTML=[tile(num(F.avg_rate,3),'Average rate you got','RON per €1, weighted by amount'),
    tile(num(F.first_rate,3)+' → '+num(F.last_rate,3),'First → latest rate',`${F.count} RON→EUR exchanges`),
    tile(eur(F.total_gain),F.total_gain<0?'Lost to the weaker RON':'Gained vs first rate',`Compared with converting everything at ${num(F.first_rate,3)}`),
    tile(eur2(F.fees_total),'Conversion fees',`${F.fees_count} exchanges had a fee`)].join('');
  const L=F.series.map(s=>s.date);
  chart($('#fx-rate'),{type:'line',dots:true,zero:false,labels:L,xfmt:d=>d.slice(0,7),height:240,fmt:v=>num(v,4),yfmt:v=>num(v,2),
    series:[{name:'RON per €1',values:F.series.map(s=>s.rate)}],
    extraTip:i=>[{k:'Exchanged',v:ron(F.series[i].ron)+' → '+eur2(F.series[i].eur)},{k:'€ per 1,000 RON',v:eur2(F.series[i].per1000)}]});
  chart($('#fx-gain'),{type:'line',labels:L,xfmt:d=>d.slice(0,7),height:240,
    series:[{name:'Cumulative € gained (+) or lost (−) vs first rate',values:F.cum_gain,color:'var(--s7)'}],
    extraTip:i=>[{k:'This exchange',v:eur2(F.series[i].gain)}]});
  const bw=[...F.best.map(b=>({...b,k:'Best'})),...F.worst.map(b=>({...b,k:'Worst'}))];
  table($('#fx-bw'),[{h:'',k:'k'},{h:'Date',k:'date'},{h:'Rate',n:1,f:r=>num(r.rate,4)},{h:'RON',n:1,f:r=>num(r.ron)},{h:'EUR',n:1,f:r=>eur2(r.eur)}],bw);
}
let catChartPeriod='all';
function rSpending(){
  const tot=D.category_totals, dly=tot.filter(t=>t.daily), top=dly.slice(0,7).map(t=>t.category);
  const other=D.months.map((m,i)=>dly.slice(7).reduce((a,t)=>a+(D.category_month[t.category][i]||0),0));
  const series=top.map((c,i)=>({name:c,values:D.category_month[c],color:SER(i)})).concat([{name:'Other categories',values:other,color:'var(--other)'}]);
  chart($('#sp-month'),{type:'bar',stacked:true,labels:D.months,xfmt:MON,height:300,totalRow:true,series});
  const sum=tot.reduce((a,t)=>a+t.net,0);
  table($('#sp-cats'),[{h:'Category',f:r=>`${esc(r.category)}`},{h:'Payments',n:1,f:r=>num(r.count)},{h:'Paid',n:1,f:r=>eur(r.gross)},
    {h:'Reimbursed / Morgan',n:1,f:r=>r.reimbursed?'−'+eur(r.reimbursed).replace('−',''):'–'},{h:'Net',n:1,f:r=>`<b>${eur(r.net)}</b>`},
    {h:'Share',n:1,f:r=>num(100*r.net/sum,1)+'%'},{h:'Per month',n:1,f:r=>r.daily?eur(r.net/D.months.length):'<span class="chip">one-off · all-time only</span>'}],tot);
  const cr=D.crypto;
  const bm=Object.entries(cr.before_move||{}).map(([c,v])=>`${c==='RON'?ron(v.put_in):eur2(v.put_in)} put in and ${c==='RON'?ron(v.taken_out):eur2(v.taken_out)} taken out`).join('; ');
  $('#sp-crypto').innerHTML=`<h3>Investments – Crypto</h3><p class="sub">Kept out of spending. Since the move the crypto account shows the figures below. Most of the activity — and the loss — happened before the move (${bm}), which is outside this report's range.</p>
    <div class="grid tiles">${tile(eur2(cr.put_in),'Put in')}${tile(eur2(cr.taken_out),'Taken out')}${tile(eur2(cr.net),'Net result',cr.rows+' transfers since the move')}</div>`;
}
function rHousing(){
  const H=D.housing;
  $('#ho-tiles').innerHTML=[tile(eur(H.rent_total),'Rent paid (all landlords)'),tile('−'+eur(H.contrib_total),`Paid by ${H.flatmate}`,'Shown line by line below'),
    tile(eur(H.share_total),'Your share of rent','= rent paid − flatmate contributions'),tile(eur(H.utilities_total),'Utilities & taxes (net)')].join('');
  table($('#ho-rent'),[{h:'Date',k:'date'},{h:'Landlord',k:'landlord'},{h:'Rent paid',n:1,f:r=>eur2(r.rent)},
    {h:`${H.flatmate} paid`,n:1,f:r=>r.contributions.length?r.contributions.map(c=>`<div>−${eur2(c.eur).replace('−','')} <span class="tag">${c.date}</span></div>`).join(''):'<span class="muted">–</span>'},
    {h:'Your share',n:1,f:r=>`<b>${eur2(r.share)}</b>`},{h:'Period',f:r=>`<span class="tag">${esc(r.period)}</span>`}],[...H.rows].reverse(),{maxh:460});
  $('#ho-rule').textContent=H.rule;
  hbars($('#ho-util'),H.utilities.sort((a,b)=>b.net-a.net).map(u=>({k:u.merchant,v:u.net,s:u.category})));
  table($('#ho-dep'),[{h:'Date',k:'date'},{h:'Who',k:'who'},{h:'What',k:'description'},{h:'Paid',n:1,f:r=>r.paid?eur2(r.paid):''},{h:'Returned',n:1,f:r=>r.returned?`<span class="pos">+${eur2(r.returned)}</span>`:''}],D.deposits);
}
function rPeriods(){
  const P=D.periods;
  hbars($('#pe-bars'),P.map((p,i)=>({k:p.name,v:p.per_month,s:`${eur(p.per_month_ex_rent)} excl. rent`,c:p.home?'var(--s1)':'var(--s4)'})));
  $('#pe-cards').innerHTML=P.map(p=>{const cats=Object.entries(p.categories).slice(0,6);return `<div class="card"><h3>${esc(p.name)}</h3>
    <p class="sub">${p.start} → ${p.end} · ${p.home?esc(p.home):'travelling / between homes'} · ${esc(p.note||'')}</p>
    <div class="tile"><div class="v">${eur(p.per_month)}</div><div class="l">per month · ${eur(p.per_month_ex_rent)} excluding rent · total ${eur(p.total)}</div>${p.one_off?`<div class="d">+ ${eur(p.one_off)} ${D.one_off_categories.join(', ').toLowerCase()} (one-off, not in the monthly figure)</div>`:''}</div>
    <div class="hbx" style="margin-top:10px">${cats.map(([c,v])=>`<div class="small" style="display:flex;justify-content:space-between"><span>${esc(c)}</span><span>${eur(v)}/mo</span></div>`).join('')}</div></div>`}).join('');
  renderTrips();
}
function renderTrips(){
  const T=[...D.trips].reverse();
  $('#tr-count').textContent=T.length;
  table($('#tr-table'),[{h:'Trip',f:t=>`<input value="${esc(E.trip_names[t.id]||t.name)}" data-trip="${t.id}" style="width:100%;min-width:300px">`},
    {h:'Dates',f:t=>`${t.start}${t.days>1?' → '+t.end:''}`},{h:'Days',n:1,k:'days'},{h:'Payments',n:1,k:'n'},{h:'Total',n:1,f:t=>`<b>${eur(t.total)}</b>`},
    {h:'Per day',n:1,f:t=>eur(t.per_day)},{h:'Biggest categories',f:t=>Object.entries(t.categories).slice(0,3).map(([c,v])=>`<span class="chip">${esc(c)} ${eur(v)}</span>`).join(' ')},
    {h:'',f:t=>`<button class="link" data-showtrip="${t.id}">payments</button>`}],T,{maxh:560});
  document.querySelectorAll('[data-trip]').forEach(i=>i.onchange=()=>{const t=D.trips.find(x=>x.id===i.dataset.trip);
    if(i.value&&i.value!==t.name){E.trip_names[t.id]=i.value}else delete E.trip_names[t.id];saveE()});
  document.querySelectorAll('[data-showtrip]').forEach(b=>b.onclick=()=>{const t=D.trips.find(x=>x.id===b.dataset.showtrip);
    L.q='';L.trip=t.name;L.page=0;$('#lg-q').value='';renderLedger();location.hash='#ledger'});
}
function rBehaviour(){
  const B=D.behaviour;
  const hrs=[...Array(24)].map((_,i)=>String(i).padStart(2,'0')+':00');
  chart($('#be-hour'),{type:'bar',labels:hrs,height:220,xEvery:3,tipTitle:l=>l+'–'+l.slice(0,2)+':59',
    series:[{name:'Spending',values:B.hour_sum.map((v,i)=>i<5?null:v),color:'var(--s1)'},{name:'Night (00–05)',values:B.hour_sum.map((v,i)=>i<5?v:null),color:'var(--s7)'}],
    extraTip:i=>[{k:'Card payments',v:num(B.hour_count[i])}]});
  const top=Object.entries(B.night.top).map(([k,v])=>`${esc(k)} ${eur(v)}`).join(', ');
  $('#be-night').innerHTML=`Between midnight and 5 a.m. you spent <b>${eur(B.night.eur)}</b> (${num(B.night.share,1)}% of discretionary card spending, ${B.night.count} payments). Mostly: ${top}.`;
  chart($('#be-week'),{type:'bar',labels:B.weekday_labels,height:200,series:[{name:'Average discretionary spending per day',values:B.weekday_avg}],fmt:eur});
  const A=B.after_money;
  $('#be-after').innerHTML=[tile(eur(A.avg_7days_after),'Per day, first 7 days after family money arrives',`${A.arrivals} arrivals`),
    tile(eur(A.avg_other_days),'Per day, the rest of the time'),
    tile((A.lift_pct>0?'+':'')+num(A.lift_pct,0)+'%','Difference','Discretionary spending only (no rent, bills, subscriptions)')].join('');
  const R=B.runway.filter(r=>r.days!=null);
  chart($('#be-runway'),{type:'bar',stacked:true,labels:R.map(r=>r.date),xfmt:d=>d.slice(2,7),height:220,fmt:v=>num(v)+' days',yfmt:v=>num(v),
    series:[{name:'Lasted until the next top-up',values:R.map(r=>r.ran_low?null:r.days),color:'var(--s3)'},
            {name:'Ran below €50 before the next top-up',values:R.map(r=>r.ran_low?r.days:null),color:'var(--s2)'}],
    extraTip:i=>[{k:'Top-up',v:eur(R[i].eur)}].concat(R[i].ran_low?[{k:'Below €50 after',v:num(R[i].days_to_low)+' days'}]:[])});
  $('#be-runway-note').textContent=`A RON→EUR top-up (≥ €100) typically lasts ${num(B.runway_median)} days until the next one. In ${num(B.ran_low_share)}% of cases the EUR balance dropped below €50 first — typically after ${num(B.days_to_low_median)} days.`;
  const hab=Object.keys(B.habits);
  chart($('#be-habits'),{type:'line',labels:D.months,xfmt:MON,height:240,series:hab.map((h,i)=>({name:h,values:B.habits[h],color:SER([3,4,6][i]||i)}))});
  $('#be-habit-tot').innerHTML=hab.map(h=>`<span class="chip">${esc(h)}: ${eur(B.habit_totals[h])} total · ${eur(B.habit_totals[h]/D.months.length)}/month</span>`).join(' ');
}
function rRecurring(){
  table($('#re-table'),[{h:'Merchant',k:'merchant'},{h:'Category',k:'category'},{h:'Status',f:r=>r.active?'<span class="chip" style="color:var(--good)">active</span>':'<span class="chip">ended</span>'},
    {h:'Typical',n:1,f:r=>eur2(r.typical_eur)},{h:'Payments',n:1,k:'count'},{h:'From',k:'first'},{h:'Last',k:'last'},{h:'Paid from',k:'currencies'},{h:'Total',n:1,f:r=>eur(r.total_eur)}],D.recurring,{maxh:520});
  const act=D.recurring.filter(r=>r.active);
  $('#re-note').innerHTML=`Active now: ${act.length} recurring payments ≈ <b>${eur(act.reduce((a,r)=>a+r.typical_eur,0))}/month</b>. Budget Mobiel / Budget Thuis is a Dutch phone plan still paid while living abroad.`;
}
function rFriends(){
  table($('#fr-table'),[{h:'Person',k:'person'},{h:'Role',f:r=>`<span class="chip">${esc(r.role)}</span>`},{h:'You sent',n:1,f:r=>eur(r.sent)},{h:'You received',n:1,f:r=>eur(r.received)},
    {h:'…netted vs expenses',n:1,f:r=>eur(r.matched)},{h:'…housing',n:1,f:r=>r.housing?eur(r.housing):'–'},{h:'…unmatched',n:1,f:r=>eur(r.settlement)},{h:'Transfers',n:1,k:'n'}],D.friends,{maxh:420});
  const byId=Object.fromEntries(D.ledger.map(r=>[r[0],r]));
  const m=D.ledger.filter(r=>r[COLS.flow]==='reimbursement_matched'||r[COLS.flow]==='settlement');
  table($('#fr-matches'),[{h:'Date',f:r=>r[COLS.when].slice(0,10)},{h:'From',f:r=>esc(r[COLS.person])},{h:'Amount',n:1,f:r=>eur2(r[COLS.net_eur])},
    {h:'Netted against',f:r=>{const t=byId[r[COLS.matched_to]];const ov=E.overrides[r[0]];
      if(ov&&'match_to' in ov)return `<span class="chip">changed → ${ov.match_to?esc(ov.match_to):'unmatched'} (re-run)</span>`;
      return t?`${esc(t[COLS.merchant])} <span class="tag">paid ${t[COLS.when].slice(0,10)} · ${eur2(-t[COLS.net_eur])} · ${esc(t[COLS.category])}</span>`:'<span class="muted">nothing — kept as settlement</span>'}},
    {h:'',f:r=>`<button class="link" data-unmatch="${r[0]}">unmatch</button><button class="link" data-rematch="${r[0]}">match to…</button>`}],m,{maxh:440});
  document.querySelectorAll('[data-unmatch]').forEach(b=>b.onclick=()=>{E.overrides[b.dataset.unmatch]=Object.assign(E.overrides[b.dataset.unmatch]||{},{match_to:null});saveE();rFriends()});
  document.querySelectorAll('[data-rematch]').forEach(b=>b.onclick=()=>{const v=prompt('Paste the id of the expense this reimbursement covers (shown when you open a row in the ledger):');
    if(v){E.overrides[b.dataset.rematch]=Object.assign(E.overrides[b.dataset.rematch]||{},{match_to:v.trim()});saveE();rFriends()}});
}
function rOneOffs(){
  table($('#oo-table'),[{h:'Date',k:'date'},{h:'Merchant',k:'merchant'},{h:'What',f:r=>`${esc(r.description)}<div class="tag">${esc(r.context)}</div>`},{h:'Category',k:'category'},{h:'Amount',n:1,f:r=>`<b>${eur2(r.eur)}</b>`}],D.one_offs,{maxh:520});
}
function rLabel(){
  const un={};
  D.ledger.filter(r=>r[COLS.category]==='Unrecognised').forEach(r=>{const k=r[COLS.merchant];(un[k]=un[k]||{m:k,n:0,t:0,s:r[COLS.suggestion],d:r[COLS.description],last:r[COLS.date]});un[k].n++;un[k].t+=(r[COLS.net_cost]||0)});
  const U=Object.values(un).sort((a,b)=>b.t-a.t);
  $('#lb-un-count').textContent=U.length;
  table($('#lb-un'),[{h:'Merchant',f:u=>`${esc(u.m)}<div class="tag">${esc(u.d)}</div>`},{h:'Payments',n:1,k:'n'},{h:'Total',n:1,f:u=>eur2(u.t)},
    {h:'Suggestion',f:u=>u.s?`<button class="link" data-accept="${esc(u.m)}" data-cat="${esc(u.s)}">use “${esc(u.s)}”</button>`:'<span class="muted">–</span>'},
    {h:'Category',f:u=>`<select data-mcat="${esc(u.m)}"><option value="">Unrecognised</option>${CAT_OPTS((E.merchants[u.m]||{}).category)}</select>`}],U,
    {maxh:480,rowAttr:u=>E.merchants[u.m]?' class="edited"':''});
  document.querySelectorAll('[data-mcat]').forEach(s=>s.onchange=()=>{const m=s.dataset.mcat;if(s.value){E.merchants[m]=Object.assign(E.merchants[m]||{},{category:s.value})}else delete E.merchants[m];saveE();rLabel()});
  document.querySelectorAll('[data-accept]').forEach(b=>b.onclick=()=>{E.merchants[b.dataset.accept]=Object.assign(E.merchants[b.dataset.accept]||{},{category:b.dataset.cat});saveE();rLabel()});
  $('#lb-acceptall').onclick=()=>{U.forEach(u=>{if(u.s&&!E.merchants[u.m])E.merchants[u.m]={category:u.s}});saveE();rLabel()};
  const ids=D.ledger.filter(r=>r[COLS.category]==='Unidentified person');
  table($('#lb-id'),[{h:'Date',f:r=>r[COLS.date]},{h:'Direction',f:r=>r[COLS.net_eur]>0?'<span class="pos">received</span>':'sent'},{h:'Amount',n:1,f:r=>eur2(r[COLS.net_eur])},
    {h:'Original text',f:r=>`<span class="tag">${esc(r[COLS.original])}</span>`},
    {h:'Who was it?',f:r=>{const o=E.overrides[r[0]]||{};return `<input placeholder="Name" value="${esc(o.person||'')}" data-pname="${r[0]}" style="width:150px"> <select data-prole="${r[0]}">${['friend','flatmate','family','landlord','other'].map(x=>`<option${(o.role||'friend')===x?' selected':''}>${x}</option>`).join('')}</select>`}}],ids,
    {rowAttr:r=>E.overrides[r[0]]?' class="edited"':''});
  const upd=id=>{const n=$(`[data-pname="${id}"]`).value.trim(),ro=$(`[data-prole="${id}"]`).value;
    if(n){E.overrides[id]=Object.assign(E.overrides[id]||{},{person:n,role:ro});E.people[n.toUpperCase()]={name:n,role:ro}}else{if(E.overrides[id]){delete E.overrides[id].person;delete E.overrides[id].role}}saveE()};
  document.querySelectorAll('[data-pname],[data-prole]').forEach(i=>i.onchange=()=>upd(i.dataset.pname||i.dataset.prole));
}
// ------------------------------------------------------------------ ledger
const L={q:'',cat:'',flow:'',cur:'',trip:'',page:0,size:100,open:null};
function ledgerRows(){
  const q=L.q.toLowerCase();
  return D.ledger.filter(r=>(!L.cat||effCat(r)===L.cat)&&(!L.flow||r[COLS.flow]===L.flow)&&(!L.cur||r[COLS.cur]===L.cur)&&(!L.trip||r[COLS.trip]===L.trip)&&
    (!q||[r[COLS.merchant],r[COLS.description],r[COLS.context],r[COLS.person],r[COLS.original],r[COLS.trip],effCat(r),r[COLS.date]].join(' ').toLowerCase().includes(q)));
}
function renderLedger(){
  const rows=ledgerRows(), pages=Math.max(1,Math.ceil(rows.length/L.size)); L.page=Math.min(L.page,pages-1);
  const slice=rows.slice(L.page*L.size,(L.page+1)*L.size);
  const net=rows.reduce((a,r)=>a+(r[COLS.net_cost]||0),0);
  $('#lg-sum').innerHTML=`${num(rows.length)} rows · net spending in view <b>${eur2(net)}</b>${L.trip?` · trip: <span class="chip">${esc(L.trip)} <button class="link" id="lg-cleartrip">×</button></span>`:''}`;
  if($('#lg-cleartrip'))$('#lg-cleartrip').onclick=()=>{L.trip='';renderLedger()};
  let h=`<div class="tw" style="max-height:none"><table><thead><tr><th>Date</th><th>Merchant / person</th><th>What & context</th><th>Category</th><th class="n">Original</th><th class="n">EUR</th><th class="n">Net cost</th><th></th></tr></thead><tbody>`;
  slice.forEach(r=>{
    const c=effCat(r), cur=r[COLS.cur], amt=r[COLS.amount];
    h+=`<tr class="${isEdited(r)?'edited':''}"><td class="small">${r[COLS.date]}<div class="tag">${esc(r[COLS.when].slice(11))}</div></td>
     <td>${esc(effPerson(r)||r[COLS.merchant])}${r[COLS.person]&&r[COLS.person]!==r[COLS.merchant]?'':''}<div class="tag">${esc(FLOW[r[COLS.flow]]||r[COLS.flow])}</div></td>
     <td class="small">${esc(r[COLS.description])}${r[COLS.context]?`<div class="tag">${esc(r[COLS.context])}</div>`:''}</td>
     <td><span class="chip">${esc(c)}</span></td>
     <td class="n small">${cur==='RON'?num(amt,2)+' RON':eur2(amt)}${r[COLS.fee]?`<div class="tag">fee ${num(r[COLS.fee],2)}</div>`:''}</td>
     <td class="n">${eur2(r[COLS.net_eur])}</td>
     <td class="n">${r[COLS.net_cost]==null?'<span class="muted">–</span>':eur2(r[COLS.net_cost])}${r[COLS.reimbursed]?`<div class="tag">−${eur2(r[COLS.reimbursed])} back</div>`:''}</td>
     <td><button class="link" data-open="${r[0]}">edit</button></td></tr>`;
    if(L.open===r[0]){const o=E.overrides[r[0]]||{};
      h+=`<tr><td colspan="8"><div class="editor"><span class="tag">id ${r[0]} · ${esc(r[COLS.type])} · “${esc(r[COLS.original])}”</span>
       <label>Category <select id="ed-cat">${CAT_OPTS(c)}</select></label>
       <label><input type="radio" name="ed-scope" value="row" checked> this payment</label>
       <label><input type="radio" name="ed-scope" value="merchant"> every payment to “${esc(r[COLS.merchant])}”</label>
       <label>Description <input id="ed-desc" value="${esc(o.description||(E.merchants[r[COLS.merchant]]||{}).description||'')}" placeholder="${esc(r[COLS.description])}" style="width:260px"></label>
       <button class="primary" id="ed-save">Save</button><button id="ed-reset">Reset</button></div></td></tr>`}
  });
  $('#lg-table').innerHTML=h+'</tbody></table></div>';
  $('#lg-pager').innerHTML=`<button ${L.page?'':'disabled'} id="pg-prev">← Newer</button> page ${L.page+1} of ${pages} <button ${L.page<pages-1?'':'disabled'} id="pg-next">Older →</button>`;
  $('#pg-prev').onclick=()=>{L.page--;renderLedger()};$('#pg-next').onclick=()=>{L.page++;renderLedger()};
  document.querySelectorAll('[data-open]').forEach(b=>b.onclick=()=>{L.open=L.open===b.dataset.open?null:b.dataset.open;renderLedger()});
  if($('#ed-save')){const r=D.ledger.find(x=>x[0]===L.open);
    $('#ed-save').onclick=()=>{const cat=$('#ed-cat').value,desc=$('#ed-desc').value.trim(),scope=document.querySelector('[name=ed-scope]:checked').value;
      if(scope==='merchant'){E.merchants[r[COLS.merchant]]=Object.assign(E.merchants[r[COLS.merchant]]||{},{category:cat},desc?{description:desc}:{})}
      else{E.overrides[r[0]]=Object.assign(E.overrides[r[0]]||{},{category:cat},desc?{description:desc}:{})}
      L.open=null;saveE();renderLedger()};
    $('#ed-reset').onclick=()=>{delete E.overrides[r[0]];delete E.merchants[r[COLS.merchant]];L.open=null;saveE();renderLedger()};}
}
function initLedger(){
  $('#lg-cat').innerHTML='<option value="">All categories</option>'+[...new Set([...D.categories,...D.ledger.map(r=>r[COLS.category])])].map(c=>`<option>${esc(c)}</option>`).join('');
  $('#lg-flow').innerHTML='<option value="">All kinds</option>'+Object.entries(FLOW).map(([k,v])=>`<option value="${k}">${esc(v)}</option>`).join('');
  $('#lg-q').oninput=e=>{L.q=e.target.value;L.page=0;renderLedger()};
  $('#lg-cat').onchange=e=>{L.cat=e.target.value;L.page=0;renderLedger()};
  $('#lg-flow').onchange=e=>{L.flow=e.target.value;L.page=0;renderLedger()};
  $('#lg-cur').onchange=e=>{L.cur=e.target.value;L.page=0;renderLedger()};
}
function renderAll(){rOverview();rIncome();rFx();rSpending();rHousing();rPeriods();rBehaviour();rRecurring();rFriends();rOneOffs();rLabel();renderLedger();refreshBanner()}
$('#dl').onclick=downloadRules; $('#dl2').onclick=downloadRules; $('#clr').onclick=clearEdits;
initLedger(); renderAll();
"""

BODY = r"""
<header class="top"><div class="topin"><h1>Spending report</h1><nav>
<a href="#overview">Overview</a><a href="#income">Income</a><a href="#fx">Exchange rate</a><a href="#spending">Spending</a><a href="#housing">Housing</a>
<a href="#periods">Periods & trips</a><a href="#behaviour">Behaviour</a><a href="#recurring">Recurring</a><a href="#friends">Friends</a>
<a href="#oneoffs">One-offs</a><a href="#label">To label</a><a href="#ledger">Ledger</a></nav>
<button id="dl" title="Download rules.json with your edits">Download rules</button></div></header>
<main>
<div class="banner" id="banner"><span><b id="nedits">0</b> edits saved in this browser. Download them as <code>rules.json</code>, put it next to the script and run it again to update every total.</span>
<button class="primary" id="dl2">Download rules.json</button><button id="clr">Discard edits</button></div>

<section id="overview"><h2>Overview</h2><p class="lead" id="ov-lead"></p>
<div class="grid tiles" id="ov-tiles"></div>
<div class="grid g2" style="margin-top:14px"><div class="card"><h3>Money in from family vs net spending, by month</h3><p class="sub">EUR. Family money converted at the rate you actually got.</p><div id="ov-chart"></div></div>
<div class="card" id="ov-checks"></div></div></section>

<section id="income"><h2>Income & family support</h2><p class="lead">Almost all money comes from Mom and Dad in RON and is converted to EUR. Scholarships, CAF aid and compensation are listed separately.</p>
<div class="grid tiles" id="inc-tiles"></div>
<div class="card" style="margin-top:14px"><h3>Family support per month, Mom vs Dad</h3><p class="sub">EUR at the realised rate.</p><div id="inc-month"></div></div>
<div class="grid g2" style="margin-top:14px">
<div class="card"><h3>By year</h3><p class="sub">RON as sent, EUR as converted.</p><div id="inc-year"></div></div>
<div class="card"><h3>Which days of the month transfers arrive</h3><p class="sub">Number of transfers by day of month.</p><div id="inc-dom"></div></div>
<div class="card"><h3>How long money waits in RON</h3><p class="sub">Time from a transfer arriving to the next RON→EUR exchange.</p><div id="inc-wait"></div></div>
<div class="card"><h3>Other income</h3><p class="sub" id="inc-oth-note"></p><div id="inc-other"></div></div></div></section>

<section id="fx"><h2>Exchange-rate impact</h2><p class="lead">Every RON→EUR exchange, at the rate you actually got. A higher rate means more RON for each euro, so you receive fewer euros.</p>
<div class="grid tiles" id="fx-tiles"></div>
<div class="grid g2" style="margin-top:14px"><div class="card"><h3>Your exchange rate over time</h3><p class="sub">RON per €1, one point per exchange.</p><div id="fx-rate"></div></div>
<div class="card"><h3>Gain or loss vs your first rate</h3><p class="sub">Running total of the euros gained or lost compared with converting at the first rate.</p><div id="fx-gain"></div></div>
<div class="card"><h3>Best and worst exchanges</h3><div id="fx-bw"></div></div></div></section>

<section id="spending"><h2>Spending by category</h2><p class="lead">Net spending: refunds, friends' reimbursements and the flatmate's rent contributions are subtracted, line by line. Deposits and crypto are kept out.</p>
<div class="card"><h3>Day-to-day net spending per month</h3><p class="sub">The 7 largest categories; the rest are grouped as “Other categories”. Education (tuition, study fees) is one-off and only counted in all-time totals.</p><div id="sp-month"></div></div>
<div class="card" style="margin-top:14px"><h3>All categories, all time</h3><p class="sub">Paid − reimbursed (refunds, friends, Morgan's rent share) = net. One-off categories count here but not in monthly figures.</p><div id="sp-cats"></div></div><div class="card" style="margin-top:14px" id="sp-crypto"></div></section>

<section id="housing"><h2>Housing</h2><p class="lead">Rent by landlord. In Enschede (2022–2024) the flatmate's payments are shown as their own lines, and your share is calculated in the open.</p>
<div class="grid tiles" id="ho-tiles"></div>
<div class="card" style="margin-top:14px"><h3>Rent payments and your share</h3><p class="sub" id="ho-rule"></p><div id="ho-rent"></div></div>
<div class="grid g2" style="margin-top:14px"><div class="card"><h3>Utilities, taxes and other housing costs</h3><p class="sub">Net of refunds (e.g. energy settlements).</p><div id="ho-util"></div></div>
<div class="card"><h3>Deposits & booking fees</h3><p class="sub">Kept out of monthly spending. Deposits paid as part of a first rent payment can't be separated, so only the refund shows.</p><div id="ho-dep"></div></div></div></section>

<section id="periods"><h2>Life periods & trips</h2><p class="lead">What a typical month cost in each place, and every trip found in the data.</p>
<div class="grid g2"><div class="card"><h3>Net spending per month, by life period</h3><p class="sub">Blue = living there; yellow = between homes.</p><div id="pe-bars"></div></div></div>
<div class="grid g3" style="margin-top:14px" id="pe-cards"></div>
<div class="card" style="margin-top:14px"><h3><span id="tr-count"></span> trips</h3><p class="sub">Found from where payments happened (merchant location, currency) away from home. Rename a trip by typing in its name; open its payments in the ledger.</p><div id="tr-table"></div></div></section>

<section id="behaviour"><h2>Behaviour</h2><p class="lead">Patterns in discretionary spending, which excludes rent, bills, tuition and subscriptions. A first version — say what to add or drop.</p>
<div class="grid g2"><div class="card"><h3>When you spend: hour of day</h3><p class="sub" id="be-night"></p><div id="be-hour"></div></div>
<div class="card"><h3>Weekday vs weekend</h3><p class="sub">Average discretionary spending per calendar day.</p><div id="be-week"></div></div></div>
<div class="grid tiles" style="margin-top:14px" id="be-after"></div>
<div class="grid g2" style="margin-top:14px"><div class="card"><h3>How long money lasts</h3><p class="sub" id="be-runway-note"></p><div id="be-runway"></div></div>
<div class="card"><h3>Habits per month</h3><p class="sub" id="be-habit-tot"></p><div id="be-habits"></div></div></div></section>

<section id="recurring"><h2>Subscriptions & recurring payments</h2><p class="lead" id="re-note"></p><div class="card"><div id="re-table"></div></div></section>

<section id="friends"><h2>Friends & reimbursements</h2><p class="lead">When a friend sends money, it's subtracted from the payment it most likely covers: up to 30 days earlier, preferring the same day or trip and the closest amount. Anything that doesn't fit stays as a settlement.</p>
<div class="card"><h3>Money with each person</h3><div id="fr-table"></div></div>
<div class="card" style="margin-top:14px"><h3>Each reimbursement and what it was netted against</h3><p class="sub">Change a match here; it applies the next time you run the script.</p><div id="fr-matches"></div></div></section>

<section id="oneoffs"><h2>Large one-off payments</h2><p class="lead">Every payment of €150 or more, apart from rent and tuition.</p><div class="card"><div id="oo-table"></div></div></section>

<section id="label"><h2>To label</h2><p class="lead">Payments the app couldn't place with confidence. Your choices are saved in this browser and exported with “Download rules”.</p>
<div class="card"><h3><span id="lb-un-count"></span> unrecognised merchants</h3><p class="sub">Choose a category, or accept the suggestion. <button id="lb-acceptall">Accept all suggestions</button></p><div id="lb-un"></div></div>
<div class="card" style="margin-top:14px"><h3>Unidentified Revolut users</h3><p class="sub">The export hides these names. Type who it was and their role.</p><div id="lb-id"></div></div></section>

<section id="ledger"><h2>Ledger</h2><p class="lead">Every transaction analysed, newest first, with a plain-English description and context. Click “edit” to change a category for one payment or for the whole merchant.</p>
<div class="controls"><input id="lg-q" placeholder="Search merchant, description, trip, date…" style="width:300px"><select id="lg-cat"></select><select id="lg-flow"></select>
<select id="lg-cur"><option value="">EUR & RON</option><option>EUR</option><option>RON</option></select><span id="lg-sum" class="small muted"></span></div>
<div class="card" id="lg-table"></div><div class="pager" id="lg-pager"></div>
<p class="note">Money totals use the date a payment settled. Trips, time of day and life periods use the moment you paid. RON is converted at the rate of your nearest real exchange.</p></section>
</main>
"""


def render(data: dict, rules: dict) -> str:
    def blob(o):
        return json.dumps(o, ensure_ascii=False, default=str).replace("</", "<\\/")
    lead = (f"{data['range'][0]} to {data['range'][1]} · generated {data['generated']}. "
            "All amounts in EUR unless marked RON.")
    body = BODY.replace('<p class="lead" id="ov-lead"></p>', f'<p class="lead" id="ov-lead">{lead}</p>')
    return ("<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>Spending report</title>"
            f"<style>{CSS}</style></head><body>{body}"
            f"<script type=\"application/json\" id=\"data\">{blob(data)}</script>"
            f"<script type=\"application/json\" id=\"rules\">{blob(rules)}</script>"
            f"<script>{JS}</script></body></html>")


def main():
    ap = argparse.ArgumentParser(description="Spending tracker & behaviour analysis for a Revolut EUR+RON export.")
    ap.add_argument("csv", type=Path)
    ap.add_argument("--rules", type=Path, default=Path(__file__).with_name("rules.json"))
    ap.add_argument("--out", type=Path, default=Path("report.html"))
    ap.add_argument("--ledger", type=Path, default=Path("ledger.csv"))
    a = ap.parse_args()
    if not a.csv.exists():
        sys.exit(f"File not found: {a.csv}")
    if not a.rules.exists():
        sys.exit(f"Rules file not found: {a.rules}")
    rules = json.loads(a.rules.read_text(encoding="utf-8"))
    data = build(a.csv, rules)
    df = data.pop("ledger_df")
    write_ledger(df, a.ledger)
    data["ledger"] = ledger_for_html(df)
    data["ledger_cols"] = ["id", "date", "when", "cur", "flow", "category", "merchant", "person", "description",
                           "context", "trip", "amount", "fee", "net_eur", "reimbursed", "net_cost", "matched_to",
                           "suggestion", "original", "type"]
    a.out.write_text(render(clean(data), rules), encoding="utf-8")

    c = data["checks"]
    print(f"Read {c['input_rows']} rows -> kept {c['kept_rows']} for analysis")
    for k, v in c["exclusions"].items():
        print(f"  excluded: {k}: {v}")
    print(f"Exchange pairs: {c['exchange_pairs']}  (unpaired legs: {len(c['exchange_unpaired'])})")
    for b in c["balances"]:
        print(f"Balance check {b['currency']}: recomputed {b['recomputed']} vs reported {b['reported']} "
              f"on {b['as_of']} -> {'OK' if b['ok'] else 'MISMATCH'}")
    print(f"Wrote {a.out} and {a.ledger}")


if __name__ == "__main__":
    main()
