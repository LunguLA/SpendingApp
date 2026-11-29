-- 001_initial: the ledger's core tables. See docs/adr/ADR-001-sqlite-plain-sql-migrations.md.
-- Money from the bank is stored in minor units (cents) as INTEGER; dates as ISO 8601 text.
-- Applied by finance_explorer.db.migrate inside one transaction; do not add BEGIN/COMMIT here.
-- Never edit this file once it has been applied to a real database: add a new migration instead.

-- A place money sits (DAT-05), e.g. "Revolut EUR Current". Created by importers.
CREATE TABLE accounts (
    id        INTEGER PRIMARY KEY,
    bank      TEXT NOT NULL,
    name      TEXT NOT NULL,
    type      TEXT NOT NULL CHECK (type IN ('current', 'savings', 'broker', 'crypto_wallet', 'physical_asset')),
    currency  TEXT NOT NULL CHECK (length(currency) = 3 AND currency = upper(currency)),
    UNIQUE (bank, name)
) STRICT;

-- One row per imported file (DAT-03). The file itself is kept, unchanged, at stored_path.
CREATE TABLE imports (
    id            INTEGER PRIMARY KEY,
    file_name     TEXT NOT NULL,
    sha256        TEXT NOT NULL UNIQUE CHECK (length(sha256) = 64),
    stored_path   TEXT NOT NULL,
    importer      TEXT NOT NULL,
    imported_at   TEXT NOT NULL,
    rows_read     INTEGER NOT NULL CHECK (rows_read >= 0),
    rows_added    INTEGER NOT NULL CHECK (rows_added >= 0),
    rows_skipped  INTEGER NOT NULL CHECK (rows_skipped >= 0),
    CHECK (rows_added + rows_skipped = rows_read)
) STRICT;

-- Every row exactly as the bank wrote it: the original columns and strings, in order, as a JSON object.
-- Never changed after import; every rebuild starts from here (DAT-04).
-- row_key = hash of the original row + ':' + its occurrence number within the file, so two genuinely
-- identical rows in one export are both kept, and an overlapping re-import adds only new rows (DAT-02).
CREATE TABLE raw_rows (
    id         INTEGER PRIMARY KEY,
    import_id  INTEGER NOT NULL REFERENCES imports (id),
    importer   TEXT NOT NULL,
    row_key    TEXT NOT NULL,
    line_no    INTEGER NOT NULL CHECK (line_no >= 1),
    data       TEXT NOT NULL CHECK (json_valid(data) AND json_type(data) = 'object'),
    UNIQUE (importer, row_key)
) STRICT;
CREATE INDEX raw_rows_import ON raw_rows (import_id);

-- One normalised movement per raw row. Written by the `normalise` enrichment step, rebuilt from raw_rows.
-- Excluded rows (reverted, before the move date, internal moves) stay here with a reason, so balances
-- reconcile and the data check can count them (DAT-08, DAT-09, ENR-10). Analyses use excluded_reason IS NULL.
CREATE TABLE transactions (
    id               INTEGER PRIMARY KEY REFERENCES raw_rows (id),  -- = raw_rows.id, so stable across rebuilds
    legacy_id        TEXT NOT NULL,                                  -- v0 row id; rules.json overrides use it
    account_id       INTEGER NOT NULL REFERENCES accounts (id),
    type             TEXT NOT NULL,                                  -- the bank's own type, e.g. 'Card Payment'
    started_at       TEXT NOT NULL,
    completed_at     TEXT,
    amount_minor     INTEGER NOT NULL,                               -- signed: negative = money out
    fee_minor        INTEGER NOT NULL DEFAULT 0,
    balance_minor    INTEGER,
    currency         TEXT NOT NULL CHECK (length(currency) = 3 AND currency = upper(currency)),
    description      TEXT NOT NULL,                                  -- repaired text (DAT-06); original in raw_rows
    state            TEXT NOT NULL,
    excluded_reason  TEXT                                            -- NULL = counted in analyses
) STRICT;
CREATE INDEX transactions_account ON transactions (account_id);
CREATE INDEX transactions_completed ON transactions (completed_at);
CREATE INDEX transactions_started ON transactions (started_at);
CREATE INDEX transactions_legacy ON transactions (legacy_id);
