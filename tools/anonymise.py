#!/usr/bin/env python3
"""
Build a small, anonymised test fixture from a real Revolut export.

    python tools/anonymise.py data/<raw export>.csv
        [--rules legacy/rules.json] [--name-map data/anon_review/name_map.csv]
        [--out tests/fixtures] [--rows 250] [--seed 7] [--shift-days 14] [--scale 0.9]

Writes (safe to commit once the leak scan at the end is clean):
    <out>/revolut_sample.csv   raw Revolut format, about --rows rows
    <out>/rules.json           only the rules that sample needs

Keeps private (never commit):
    the name map: real name -> fake name. New people found in the sample are
    appended to it, so the same person always gets the same fake name.

What it does
    1. Runs the v0 pipeline on the full export to learn what every row is.
    2. Picks rows so every case the pipeline handles appears at least once
       (family income, rent + flatmate share, reimbursements, exchanges, a trip,
       refunds, deposits, crypto, excluded rows...), plus the rows they depend on.
    3. Replaces people's names, masks long digit runs and IBANs, shifts every date
       by --shift-days and multiplies every amount by --scale (exchange rates and
       thresholds keep working because everything moves together).
    4. Recomputes the Balance column so the balance reconciliation still passes.
    5. Writes trimmed rules with the same fake names and dates.
    6. Runs the v0 pipeline on the fixture and scans the output for real names.

Card merchants whose rules description marks them as a private person
("owner", "small business") are never sampled, nor are merchants unknown to
rules.json, because their names cannot be checked.
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import random
import re
import secrets
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
WORD = re.compile(r"[^\W\d_]+")
PREFIX = re.compile(r"^(Transfer from |Transfer to |Payment from |To )(.*)$", re.S)
PERSON_LIKE = re.compile(r"\bowner\b|small business|small shop|friend|payment to", re.I)
IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b")
LONG_DIGITS = re.compile(r"\d{6,}")
CARD_TAIL = re.compile(r"\*\d{4}\b")          # 'top-up by *5882' -> last digits of a card


def load_v0():
    spec = importlib.util.spec_from_file_location("spending_report", ROOT / "legacy" / "spending_report.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


v0 = load_v0()
nk = v0.norm_key


# ============================================================== names
class Names:
    """Real -> fake names. Tokens map consistently, so 'LUNGU PALOMA' and
    'Paloma Lungu' become the same two fake words in the same case style."""

    def __init__(self, path: Path):
        self.path = path
        self.full: dict[str, str] = {}
        if path.exists():
            with path.open(encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    self.full[r["real_name"]] = r["fake_name"]
        self.tok: dict[str, str] = {}
        for real, fake in self.full.items():
            rt, ft = WORD.findall(real), WORD.findall(fake)
            if len(rt) == len(ft):
                for a, b in zip(rt, ft, strict=True):
                    if len(a) > 1:
                        self.tok.setdefault(nk(a), nk(b))
        self.new: list[tuple[str, str]] = []
        self._rng = secrets.SystemRandom()

    def _fake_token(self, n: int) -> str:
        cons, vow = "bdfgklmnprstvz", "aeiou"
        used = set(self.tok.values())
        while True:
            t = "".join(self._rng.choice(cons) + self._rng.choice(vow) for _ in range(max(2, round(n / 2.5))))
            if self._rng.random() < 0.6:
                t += self._rng.choice(cons)
            t = t.upper()
            if t not in used:
                return t

    def fake(self, real: str) -> str:
        if real in self.full:
            return self.full[real]

        def sub(m):
            w = m.group(0)
            if len(w) == 1:
                return w
            k = nk(w)
            if k not in self.tok:
                self.tok[k] = self._fake_token(len(w))
            f = self.tok[k]
            return f if w.isupper() else f.capitalize() if w[0].isupper() else f.lower()

        fake = WORD.sub(sub, real)
        self.full[real] = fake
        self.new.append((real, fake))
        return fake

    def replace_full(self, text: str) -> str:
        for real in sorted(self.full, key=len, reverse=True):
            text = text.replace(real, self.full[real])
        return text

    def scrub(self, text):
        """For free text (descriptions, notes): full names, then any known name word."""
        if not isinstance(text, str) or not text:
            return text
        text = self.replace_full(text)

        def sub(m):
            w = m.group(0)
            f = self.tok.get(nk(w)) if len(w) >= 3 else None
            if not f:
                return w
            return f if w.isupper() else f.capitalize() if w[0].isupper() else f.lower()

        return WORD.sub(sub, text)

    def save(self):
        if not self.new:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        exists = self.path.exists()
        with self.path.open("a", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            if not exists:
                w.writerow(["real_name", "fake_name"])
            w.writerows(self.new)


# ============================================================== classification helpers
def counterparty(desc: str) -> tuple[str, str]:
    m = PREFIX.match(desc)
    return (m.group(1), m.group(2).strip()) if m else ("", desc.strip())


def is_person(desc: str, cp: str, rules, names: Names) -> bool:
    """Mirror of the v0 classifier's 'a person' branch, plus anyone already in the name map.
    Patterns are checked on the full description, as v0 does."""
    if cp in names.full or nk(cp) in {nk(k) for k in rules.get("people", {})}:
        return True
    pats = rules["patterns"]
    if any(v0.rx(p, desc) for k in ("exchange", "crypto", "own_topup", "unidentified", "internal") for p in pats[k]):
        return False
    if any(v0.rx(c["match"], cp) for c in rules.get("counterparties", [])):
        return False
    if any(v0.rx(r["match"], cp) for r in rules.get("income_rules", [])):
        return False
    return v0.Classifier(rules).company_hint.search(cp) is None


def real_people(led: pd.DataFrame, rules, names: Names) -> set[str]:
    """Every real person's name we know of (not organisations named in income rules)."""
    people = set(names.full) | set(rules.get("people", {})) | {p["name"] for p in rules.get("people", {}).values()}
    friends = led[(led.flow != "income") & (led.person.fillna("Unidentified") != "Unidentified")]
    return people | set(friends.person)


def name_words(people: set[str]) -> set[str]:
    return {nk(w) for n in people for w in WORD.findall(n) if len(w) >= 4}


def safe_merchants(rules, words: set[str]) -> set[str]:
    """Card merchants we can vouch for: known to the rules, not a private person,
    and not containing any word of a real person's name."""
    return {k for k, v in rules.get("merchants", {}).items()
            if not PERSON_LIKE.search(v.get("description") or "")
            and not any(nk(w) in words for w in WORD.findall(k))}


EXCEL_DATE = re.compile(r"^\d{2}-\d{2}-\d{2} \d{1,2}:\d{2}$")


def normalise_input(path: Path, scratch: Path) -> Path:
    """A Revolut CSV re-saved by Excel has dates like '31-05-23 3:13' (day first, no
    seconds), which v0's parser reads month-first. Rewrite such dates as ISO in a
    private copy; leave a file that is already ISO untouched."""
    raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    cols = ["Started Date", "Completed Date"]
    vals = pd.concat([raw[c] for c in cols])
    vals = vals[vals != ""]
    if not vals.str.match(EXCEL_DATE).all():
        return path
    for c in cols:
        ts = pd.to_datetime(raw[c].replace("", None), format="%d-%m-%y %H:%M")
        raw[c] = [t.strftime("%Y-%m-%d %H:%M:%S") if pd.notna(t) else "" for t in ts]
    scratch.mkdir(parents=True, exist_ok=True)
    out = scratch / "_normalised_input.csv"
    raw.to_csv(out, index=False, encoding="utf-8", lineterminator="\n")
    print(f"Dates were day-first without seconds (Excel); read them as DD-MM-YY into {out}")
    return out


# ============================================================== selection
def select(raw: pd.DataFrame, led: pd.DataFrame, rules, n: int, rng: random.Random, words: set[str]) -> set[str]:
    safe = safe_merchants(rules, words)
    led = led.copy()
    led["ok"] = ~led.Type.isin(v0.CARD_TYPES) | led.Description.isin(safe)
    pick: set[str] = set()

    def some(mask, k):
        ids = sorted(led.loc[mask & led.ok, "id"])
        rng.shuffle(ids)
        pick.update(ids[:k])

    f, c = led.flow, led.category
    for t in sorted(led.loc[f == "income", "income_type"].dropna().unique()):
        some((f == "income") & (led.income_type == t), 3)
    for flow, k in [("housing_contribution", 3), ("reimbursement_matched", 6), ("settlement", 2),
                    ("investment", 2), ("own_topup", 3), ("refund", 4), ("unidentified_in", 1)]:
        some(f == flow, k)
    some(c == "Unidentified person", 2)
    some((c == "Friends – shared costs") & (f == "expense"), 4)
    for cat in ["Housing – rent", "Housing – other", "Deposits", "Education", "Utilities", "Taxes",
                "Subscriptions", "Revolut spending", "Cash withdrawals", "Unrecognised"]:
        some(c == cat, 2)
    for typ in ["Fee", "Charge", "Card Refund", "ATM", "Rev Payment"]:
        some(led.Type == typ, 1)
    some((f == "exchange") & (led.Currency == "EUR") & (led.Amount.abs() >= 20), 6)

    # one whole trip whose card merchants are all checkable
    trips = led[led.trip_id.notna()].groupby("trip_id").agg(n=("id", "size"), ok=("ok", "all"))
    cand = sorted(trips[(trips.n >= 8) & (trips.n <= 40) & trips.ok].index)
    if cand:
        pick.update(led.loc[led.trip_id == rng.choice(cand), "id"])

    # rows the pipeline leaves out (not in the ledger)
    move = pd.Timestamp(rules["client"]["move_date"])
    out = raw[~raw.id.isin(led.id)]
    internal = out.Description.apply(lambda d: any(v0.rx(p, d) for p in rules["patterns"]["internal"]))
    for mask in [out.State != "COMPLETED", out.completed < move, out.Product == "Savings", internal]:
        ids = sorted(out.loc[mask, "id"])
        rng.shuffle(ids)
        pick.update(ids[:2])
    pick.update(raw.loc[raw.duplicated(subset=v0.EXPECTED_COLUMNS, keep=False), "id"][:1])

    # fill with ordinary card spending, two per category first
    card = led[(led.Type == "Card Payment") & (f == "expense") & led.ok & ~led.id.isin(pick)]
    for _, g in sorted(card.groupby("category"), key=lambda x: x[0]):
        ids = sorted(g.id)
        rng.shuffle(ids)
        pick.update(ids[:2])
    rest = sorted(set(card.id) - pick)
    rng.shuffle(rest)
    pick.update(rest[: max(0, n - len(pick))])

    # dependencies: reimbursement / rent targets, and the twin leg of every exchange
    for _ in range(2):
        pick.update(led.loc[led.id.isin(pick) & led.matched_to.notna(), "matched_to"])
    ex_ts = set(raw.loc[raw.id.isin(pick) & raw.Description.str.match(r"^Exchanged to [A-Z]{3}$"), "Started Date"])
    pick.update(raw.loc[raw["Started Date"].isin(ex_ts) & raw.Description.str.match(r"^Exchanged to "), "id"])
    return pick


# ============================================================== transform
def fmt_num(x: float) -> str:
    return f"{x:.2f}"


def transform(rows: pd.DataFrame, rules, names: Names, shift: int, scale: float) -> pd.DataFrame:
    out = rows[v0.EXPECTED_COLUMNS].copy()
    for i, r in out.iterrows():
        d = v0.fix_text(r.Description)
        if r.Type not in v0.CARD_TYPES and r.Type not in ("Fee", "Charge", "Exchange"):
            pre, cp = counterparty(d)
            if is_person(d, cp, rules, names):
                out.at[i, "Description"] = pre + names.fake(cp)
                continue
        masked = CARD_TAIL.sub("*****", IBAN.sub("XX00XXXX0000000000", r.Description))
        out.at[i, "Description"] = LONG_DIGITS.sub(lambda m: "0" * len(m.group(0)), masked)

    for col in ("Amount", "Fee"):
        out[col] = [fmt_num(round(float(x) * scale, 2)) if x != "" else "" for x in out[col]]
    for col in ("Started Date", "Completed Date"):
        ts = pd.to_datetime(out[col].replace("", None), format="mixed", errors="coerce") + pd.Timedelta(days=shift)
        out[col] = [t.strftime("%Y-%m-%d %H:%M:%S") if pd.notna(t) else "" for t in ts]

    # recompute balances per account, in settlement order, from an opening balance of 0
    out["Balance"] = ""
    key_cols = [c for c in v0.EXPECTED_COLUMNS if c != "Balance"]
    done = out[out.State == "COMPLETED"].drop_duplicates(subset=key_cols).copy()
    done["_c"] = pd.to_datetime(done["Completed Date"])
    done["_s"] = pd.to_datetime(done["Started Date"])
    bal = {}
    for _, g in done.groupby(["Currency", "Product"]):
        run = 0.0
        g = g.sort_values(["_c", "_s"], kind="stable")
        for key, amt, fee in zip(g[key_cols].itertuples(index=False, name=None), g.Amount, g.Fee, strict=True):
            run = round(run + float(amt) - float(fee or 0), 2)
            bal[key] = fmt_num(run)
    m = out.State == "COMPLETED"
    out.loc[m, "Balance"] = [bal[tuple(r)] for r in out.loc[m, key_cols].itertuples(index=False, name=None)]
    return out


# ============================================================== rules
def split_alternatives(pattern: str) -> list[str]:
    parts, depth, cur, esc = [], 0, "", False
    for ch in pattern:
        if esc:
            cur += ch
            esc = False
            continue
        if ch == "\\":
            esc = True
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == "|" and depth == 0:
            parts.append(cur)
            cur = ""
            continue
        cur += ch
    return [*parts, cur]


def trim_rules(rules, sample: pd.DataFrame, names: Names, shift: int, scale: float) -> dict:
    def day(s):
        return (pd.Timestamp(s) + pd.Timedelta(days=shift)).strftime("%Y-%m-%d")

    text = sample.Description.map(v0.fix_text)
    card = set(text[sample.Type.isin(v0.CARD_TYPES)])
    cps = {counterparty(d)[1] for d in text[~sample.Type.isin(v0.CARD_TYPES)]}

    def hits(rx_):
        return any(v0.rx(rx_, s) for s in cps)

    R = {"_about": "Anonymised fixture rules generated by tools/anonymise.py. Not real data."}
    R["client"] = {**rules["client"], "move_date": day(rules["client"]["move_date"])}
    for k in ("categories", "excluded_from_monthly_spending", "excluded_from_daily_spending", "patterns",
              "reimbursement", "trip_detection"):
        R[k] = rules[k]
    R["periods"] = [{**p, "start": day(p["start"]), "end": day(p["end"]),
                     "note": names.scrub(p.get("note"))} for p in rules["periods"]]
    present = {nk(c) for c in cps}
    R["people"] = {names.fake(k): {**v, "name": names.fake(v["name"])}
                   for k, v in rules.get("people", {}).items() if nk(names.fake(k)) in present}
    R["income_rules"] = [{**r, "match": names.replace_full(r["match"]), "person": names.scrub(r.get("person"))}
                         for r in rules.get("income_rules", []) if hits(names.replace_full(r["match"]))]
    R["counterparties"] = [{**c, "match": names.replace_full(c["match"]), "name": names.scrub(c.get("name")),
                            "description": names.scrub(c.get("description"))}
                           for c in rules.get("counterparties", []) if hits(names.replace_full(c["match"]))]
    R["merchants"] = {k: {**v, "description": names.scrub(v["description"])} if "description" in v else v
                      for k, v in rules.get("merchants", {}).items() if k in card}
    R["merchant_patterns"] = []
    for mp in rules.get("merchant_patterns", []):
        alts = [a for a in split_alternatives(mp["match"]) if any(v0.rx(a, m) for m in card)]
        if alts:
            R["merchant_patterns"].append({**mp, "match": "|".join(alts)})
    R["amount_rules"] = [
        {**a, "amount": round(a["amount"] * scale, 2), "description": names.scrub(a.get("description"))}
        for a in rules.get("amount_rules", [])
        if a["merchant"] in card
    ]
    hc = rules.get("housing_contribution")
    if hc:
        R["housing_contribution"] = {**hc, "person": names.fake(hc["person"]),
                                     "min_near_rent": round(hc["min_near_rent"] * scale, 2),
                                     "min_any_time": round(hc["min_any_time"] * scale, 2)}
    R["trip_names"], R["overrides"] = {}, {}
    return R


# ============================================================== checks
def leak_scan(paths: list[Path], words: set[str]) -> dict[str, int]:
    hits: dict[str, int] = {}
    for p in paths:
        for w in WORD.findall(p.read_text(encoding="utf-8")):
            if nk(w) in words:
                hits[nk(w)] = hits.get(nk(w), 0) + 1
    return hits


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("csv", type=Path)
    ap.add_argument("--rules", type=Path, default=ROOT / "legacy" / "rules.json")
    ap.add_argument("--name-map", type=Path, default=ROOT / "data" / "anon_review" / "name_map.csv")
    ap.add_argument("--out", type=Path, default=ROOT / "tests" / "fixtures")
    ap.add_argument("--rows", type=int, default=250)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--shift-days", type=int, default=14)
    ap.add_argument("--scale", type=float, default=0.9)
    ap.add_argument("--extra-words", default="", help="comma-separated extra words to scan for (e.g. your own name)")
    a = ap.parse_args()

    rules = json.loads(a.rules.read_text(encoding="utf-8"))
    names = Names(a.name_map)
    rng = random.Random(a.seed)

    src = normalise_input(a.csv, a.name_map.parent)
    print("Running the v0 pipeline on the full export...")
    raw = v0.load_csv(src)
    full = v0.build(src, rules)
    led = full["ledger_df"]
    fc = full["checks"]
    print(f"  full export: kept {fc['kept_rows']} of {fc['input_rows']}, exchange pairs {fc['exchange_pairs']}, "
          f"unpaired legs {len(fc['exchange_unpaired'])}, balances "
          + ", ".join(f"{b['currency']} {'OK' if b['ok'] else 'MISMATCH'}" for b in fc["balances"]))

    extra = {nk(w.strip()) for w in a.extra_words.split(",") if w.strip()}
    words = name_words(real_people(led, rules, names)) | extra
    pick = select(raw, led, rules, a.rows, rng, words)
    rows = raw[raw.id.isin(pick)]
    sample = transform(rows, rules, names, a.shift_days, a.scale)
    fixture_rules = trim_rules(rules, sample, names, a.shift_days, a.scale)

    a.out.mkdir(parents=True, exist_ok=True)
    csv_out, rules_out = a.out / "revolut_sample.csv", a.out / "rules.json"
    sample.to_csv(csv_out, index=False, encoding="utf-8", lineterminator="\n")
    rules_out.write_text(json.dumps(fixture_rules, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    names.save()
    print(f"Wrote {len(sample)} rows to {csv_out} and {rules_out}; {len(names.new)} new names added to {a.name_map}")

    print("\nRunning the v0 pipeline on the fixture...")
    data = v0.build(csv_out, fixture_rules)
    ch, fl = data["checks"], data["ledger_df"]
    print(f"  kept {ch['kept_rows']} of {ch['input_rows']}; exclusions {ch['exclusions']}")
    print(f"  exchange pairs {ch['exchange_pairs']}, unpaired legs {len(ch['exchange_unpaired'])}")
    for b in ch["balances"]:
        print(f"  balance {b['currency']}: {b['recomputed']} vs {b['reported']} -> {'OK' if b['ok'] else 'MISMATCH'}")
    print(f"  flows: {fl.flow.value_counts().to_dict()}")
    print(f"  trips: {len(data['trips'])}, unrecognised: {data['overview']['unrecognised']}")

    hits = leak_scan([csv_out, rules_out], name_words(set(names.full)) | words)
    print("\nLeak scan (words from real names found in the fixture; check each one):")
    print("  none" if not hits else "\n".join(f"  {w}: {n}" for w, n in sorted(hits.items())))
    bad = not all(b["ok"] for b in ch["balances"])
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
