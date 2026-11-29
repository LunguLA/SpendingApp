-- 002_enrichment: tables written by the first enrichment steps (M0 step 4). See ADR-001.
-- Every table here is derived: a step deletes and rewrites only its own rows (ENR-12), and
-- `finex rebuild` can recreate all of it from raw_rows and rules.json. Rows referring to a
-- transaction are deleted with it (ON DELETE CASCADE), because `normalise` rewrites transactions
-- and the steps after it run again anyway.
-- Applied by finance_explorer.db.migrate inside one transaction; do not add BEGIN/COMMIT here.

-- Two transactions that belong together (ENR-01, later ENR-05/06/09).
-- exchange: from_id = the leg money left, to_id = the leg it arrived in.
CREATE TABLE links (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('exchange', 'transfer', 'reimbursement', 'housing', 'deposit')),
    from_id     INTEGER NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
    to_id       INTEGER NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
    amount_eur  REAL,                -- the amount the link covers, when it is a part (reimbursements)
    step        TEXT NOT NULL,       -- the enrichment step that wrote it, and the only one that deletes it
    UNIQUE (kind, from_id, to_id)
) STRICT;
CREATE INDEX links_from ON links (from_id);
CREATE INDEX links_to ON links (to_id);

-- Exchange rates over time (ENR-02): 1 base = rate quote, e.g. base EUR, quote RON, rate 4.97.
-- 'realised' rates come from an exchange pair (link_id); 'official' ones are for later.
CREATE TABLE fx_rates (
    id       INTEGER PRIMARY KEY,
    at       TEXT NOT NULL,          -- when the rate applied (Started Date of the exchange)
    base     TEXT NOT NULL CHECK (length(base) = 3),
    quote    TEXT NOT NULL CHECK (length(quote) = 3),
    rate     REAL NOT NULL CHECK (rate > 0),
    source   TEXT NOT NULL CHECK (source IN ('realised', 'official')),
    link_id  INTEGER REFERENCES links (id) ON DELETE CASCADE,
    CHECK ((source = 'realised') = (link_id IS NOT NULL))
) STRICT;
CREATE INDEX fx_rates_at ON fx_rates (base, quote, at);

-- How each counted transaction is expressed in EUR. rate is RON per EUR, as in v0;
-- to_eur multiplies the original amount (1.0 for EUR).
CREATE TABLE conversions (
    transaction_id  INTEGER PRIMARY KEY REFERENCES transactions (id) ON DELETE CASCADE,
    fx_rate_id      INTEGER REFERENCES fx_rates (id) ON DELETE CASCADE,  -- the nearest rate in time
    rate            REAL,
    to_eur          REAL NOT NULL,
    amount_eur      REAL NOT NULL,   -- signed, like the amount
    fee_eur         REAL NOT NULL,
    net_eur         REAL NOT NULL    -- amount_eur - fee_eur: the effect on the balance
) STRICT;

-- What a counted transaction is (ENR-03, ENR-04): one flow and exactly one category,
-- plus which rule decided it, so every label can be traced.
CREATE TABLE classifications (
    transaction_id  INTEGER PRIMARY KEY REFERENCES transactions (id) ON DELETE CASCADE,
    flow            TEXT NOT NULL,
    category        TEXT NOT NULL,
    merchant        TEXT,
    description     TEXT,
    person          TEXT,
    role            TEXT,
    income_type     TEXT,
    place           TEXT,
    suggestion      TEXT,
    rule            TEXT NOT NULL    -- e.g. 'merchant', 'pattern:exchange', 'counterparty:<match>', 'override'
) STRICT;
CREATE INDEX classifications_flow ON classifications (flow);
CREATE INDEX classifications_category ON classifications (category);
