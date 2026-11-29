-- 003_periods_trips_tags: tables for the M0 step-5 enrichment steps, and the `ledger` view. See ADR-001.
-- All derived: each step deletes and rewrites only its own rows (ENR-12). Rows referring to a
-- transaction are deleted with it.
-- Applied by finance_explorer.db.migrate inside one transaction; do not add BEGIN/COMMIT here.

-- Life periods, copied from rules.json by `periods`, and the period of each counted transaction
-- (by Started Date; when periods overlap, the later one in the rules wins, as in v0).
CREATE TABLE periods (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    start_date  TEXT NOT NULL,
    end_date    TEXT NOT NULL,
    home        TEXT,                -- 'City, Country' or 'Country'; NULL = no home (e.g. a summer away)
    CHECK (start_date <= end_date)
) STRICT;

CREATE TABLE period_members (
    transaction_id  INTEGER PRIMARY KEY REFERENCES transactions (id) ON DELETE CASCADE,
    period_id       INTEGER NOT NULL REFERENCES periods (id) ON DELETE CASCADE
) STRICT;

-- Trips found by `trips` (ENR-07). id is v0's: start date + destination, e.g. '2024-05-01-greece'.
CREATE TABLE trips (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,     -- rules trip_names, or default_name
    default_name  TEXT NOT NULL,
    key           TEXT NOT NULL,     -- the destination: a city at home, a country abroad
    country       TEXT,
    start_date    TEXT NOT NULL,
    end_date      TEXT NOT NULL,
    days          INTEGER NOT NULL CHECK (days >= 1)
) STRICT;

-- Which trip a transaction belongs to. trip_id is the detected trip (used for matching);
-- trip_name is what the row shows, which a rules override can change or clear (v0 behaviour).
CREATE TABLE trip_members (
    transaction_id  INTEGER PRIMARY KEY REFERENCES transactions (id) ON DELETE CASCADE,
    trip_id         TEXT REFERENCES trips (id) ON DELETE CASCADE,
    trip_name       TEXT,
    source          TEXT NOT NULL CHECK (source IN ('place', 'same_day', 'override')),
    CHECK (trip_id IS NOT NULL OR trip_name IS NOT NULL)
) STRICT;
CREATE INDEX trip_members_trip ON trip_members (trip_id);

-- Recurring payments (ENR-11): one row per merchant, across currencies, and its payments.
CREATE TABLE recurring (
    id           INTEGER PRIMARY KEY,
    merchant     TEXT NOT NULL UNIQUE,
    category     TEXT NOT NULL,
    payments     INTEGER NOT NULL,
    months       INTEGER NOT NULL,
    first_date   TEXT NOT NULL,
    last_date    TEXT NOT NULL,
    typical_eur  REAL NOT NULL,      -- median cost
    total_eur    REAL NOT NULL,
    active       INTEGER NOT NULL CHECK (active IN (0, 1)),  -- last payment within 45 days of the ledger's end
    currencies   TEXT NOT NULL       -- e.g. 'EUR/RON'
) STRICT;

CREATE TABLE recurring_members (
    transaction_id  INTEGER PRIMARY KEY REFERENCES transactions (id) ON DELETE CASCADE,
    recurring_id    INTEGER NOT NULL REFERENCES recurring (id) ON DELETE CASCADE
) STRICT;

-- Tags (ENR-08): many per transaction. source says who set it; rules can add and remove tags.
CREATE TABLE tags (
    transaction_id  INTEGER NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
    tag             TEXT NOT NULL CHECK (tag <> ''),
    source          TEXT NOT NULL CHECK (source IN ('trip', 'category', 'rule')),
    PRIMARY KEY (transaction_id, tag)
) STRICT;
CREATE INDEX tags_tag ON tags (tag);

-- The final ledger: classifications combined with the links later steps wrote, as v0's ledger.csv.
-- A housing link makes a row a housing contribution; a reimbursement link makes it a matched
-- reimbursement with the category of what it covers; any other reimbursement is a settlement.
CREATE VIEW ledger AS
WITH covered AS (
    SELECT to_id AS id, sum(amount_eur) AS reimbursed_eur
    FROM links WHERE kind IN ('housing', 'reimbursement') GROUP BY to_id
),
row_flow AS (
    SELECT
        k.transaction_id AS id,
        CASE
            WHEN h.to_id IS NOT NULL THEN 'housing_contribution'
            WHEN r.to_id IS NOT NULL THEN 'reimbursement_matched'
            WHEN k.flow = 'reimbursement' THEN 'settlement'
            ELSE k.flow
        END AS flow,
        CASE
            WHEN h.to_id IS NOT NULL THEN 'Housing – rent'
            WHEN r.to_id IS NOT NULL THEN rk.category
            WHEN k.flow = 'reimbursement' THEN 'Settlements with friends'
            ELSE k.category
        END AS category,
        coalesce(h.to_id, r.to_id) AS matched_to_id,
        CASE WHEN h.to_id IS NOT NULL THEN 'housing' WHEN r.to_id IS NOT NULL THEN 'friend' END AS match_kind
    FROM classifications k
    LEFT JOIN links h ON h.kind = 'housing' AND h.from_id = k.transaction_id
    LEFT JOIN links r ON r.kind = 'reimbursement' AND r.from_id = k.transaction_id
    LEFT JOIN classifications rk ON rk.transaction_id = r.to_id
)
SELECT
    t.id, t.legacy_id, t.account_id, t.type, t.started_at, t.completed_at, t.currency,
    t.amount_minor, t.fee_minor, t.description AS original_description,
    f.flow, f.category, k.merchant, k.person, k.role, k.description, k.income_type, k.place, k.suggestion,
    k.rule,
    p.name AS period, p.home,
    tm.trip_id, tm.trip_name AS trip,
    c.rate, c.amount_eur, c.fee_eur, c.net_eur,
    -c.net_eur AS cost_eur,
    coalesce(cv.reimbursed_eur, 0.0) AS reimbursed_eur,
    CASE WHEN f.flow IN ('expense', 'refund') THEN -c.net_eur - coalesce(cv.reimbursed_eur, 0.0) END AS net_cost_eur,
    mt.legacy_id AS matched_to, f.match_kind
FROM transactions t
JOIN classifications k ON k.transaction_id = t.id
JOIN row_flow f ON f.id = t.id
JOIN conversions c ON c.transaction_id = t.id
LEFT JOIN covered cv ON cv.id = t.id
LEFT JOIN period_members pm ON pm.transaction_id = t.id
LEFT JOIN periods p ON p.id = pm.period_id
LEFT JOIN trip_members tm ON tm.transaction_id = t.id
LEFT JOIN transactions mt ON mt.id = f.matched_to_id
WHERE t.excluded_reason IS NULL;
