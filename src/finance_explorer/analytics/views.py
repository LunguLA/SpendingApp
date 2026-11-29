"""v0's analysis, ported from ``analyse`` and the ``*_view`` functions in legacy/spending_report.py.

The code is v0's, statement for statement, so every number is the same; it reads only the frames
built by :mod:`finance_explorer.analytics.frame`. Two changes: daily spending leaves out rows
tagged ``one-off`` instead of a category list (ENR-08), and recurring payments come from the
``recurring`` step instead of being recomputed here. To be rewritten metric by metric in M1.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

SPEND_FLOWS = {"expense", "refund"}
CARD_TYPES = {"Card Payment", "Card Refund", "ATM", "Rev Payment"}


def txt(x: Any) -> str:
    return "" if x is None or (isinstance(x, float) and math.isnan(x)) else str(x)


def r2(x: Any) -> float | None:
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 2)


def month_range(a: Any, b: Any) -> list[str]:
    return [str(p) for p in pd.period_range(a, b, freq="M")]


def analyse(df: pd.DataFrame, pairs: pd.DataFrame, trips: pd.DataFrame, recurring: list[dict[str, Any]],
            rules: Mapping[str, Any]) -> dict[str, Any]:  # fmt: skip
    excluded_cats = set(rules.get("excluded_from_monthly_spending", []))
    months = month_range(df.completed.min(), df.completed.max())
    spend = df[df.flow.isin(SPEND_FLOWS) & ~df.category.isin(excluded_cats)]      # all-time spending
    # spending that is real but not part of day-to-day life (e.g. tuition) carries the one-off tag:
    # counted in all-time totals, left out of monthly / per-period / behaviour figures
    one_offs = spend[spend.one_off]
    daily = spend[~spend.one_off]
    one_off_cats = set(one_offs.category)
    daily_cats = set(daily.category)
    data = {"generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "range": [df.completed.min().strftime("%Y-%m-%d"), df.completed.max().strftime("%Y-%m-%d")],
            "months": months, "categories": rules["categories"]}

    # ---------- spending by category & month
    cat_all = spend.pivot_table(index="month", columns="category", values="net_cost_eur", aggfunc="sum").reindex(months).fillna(0)
    cat_tot = cat_all.sum().sort_values(ascending=False)
    cat_month = cat_all[[c for c in cat_all.columns if c in daily_cats]]
    data["one_off_categories"] = sorted(one_off_cats)
    data["category_totals"] = [{"category": c, "net": r2(v), "daily": c in daily_cats,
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
    data["periods"] = period_view(daily, rules, df, one_offs)

    # ---------- trips
    data["trips"] = trip_view(df, trips)

    # ---------- behaviour
    data["behaviour"] = behaviour_view(df, spend, fam, pairs)

    # ---------- recurring
    data["recurring"] = recurring  # written by the recurring step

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
        "one_off_eur": r2(one_offs.net_cost_eur.sum()),
        "daily_spending_eur": r2(daily.net_cost_eur.sum()),
        "months": len(months),
        "avg_month_eur": r2(daily.net_cost_eur.sum() / max(len(months), 1)),
        "fx_fees_eur": data["fx"]["fees_total"],
        "trips": len(data["trips"]),
        "unrecognised": int((df.category == "Unrecognised").sum()),
        "unidentified": int((df.category == "Unidentified person").sum()),
    }
    return data


def family_view(fam: pd.DataFrame, pairs: pd.DataFrame, months: list[str], df: pd.DataFrame) -> dict[str, Any]:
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


def fx_view(pairs: pd.DataFrame) -> dict[str, Any]:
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


def housing_view(df: pd.DataFrame, rules: Mapping[str, Any]) -> dict[str, Any]:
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


def period_view(spend: pd.DataFrame, rules: Mapping[str, Any], df: pd.DataFrame,
                one_offs: pd.DataFrame | None = None) -> list[dict[str, Any]]:  # fmt: skip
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


def trip_view(df: pd.DataFrame, trips: pd.DataFrame) -> list[dict[str, Any]]:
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


def behaviour_view(df: pd.DataFrame, spend: pd.DataFrame, fam: pd.DataFrame, pairs: pd.DataFrame) -> dict[str, Any]:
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


def friends_view(df: pd.DataFrame) -> list[dict[str, Any]]:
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


def ledger_for_html(df: pd.DataFrame) -> list[list[Any]]:
    d = df.sort_values(["completed", "started"], ascending=False)
    rows = []
    for r in d.itertuples():
        rows.append([r.id, r.date, r.when, r.Currency, r.flow, txt(r.category), txt(r.merchant), txt(r.person),
                     txt(r.description), txt(r.context), txt(r.trip), r2(r.Amount), r2(r.Fee), r2(r.net_eur),
                     r2(r.reimbursed_eur) or 0, r2(r.net_cost_eur),
                     txt(r.matched_to), txt(r.suggestion), r.Description, r.Type])
    return rows
