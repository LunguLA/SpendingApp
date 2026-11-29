# ADR-001: SQLite with plain SQL migrations

- **Status:** Accepted
- **Date:** 2026-11-29
- **Milestone:** M0, step 2
- **Requirements:** DAT-01..05, DAT-08, NFR-01, NFR-05, NFR-08, NFR-11

## Context

The v0 prototype keeps everything in memory and writes a CSV and an HTML file. The rewrite needs a ledger that:
- lives on my computer with no server (NFR-01) and can be backed up by copying one file (NFR-11);
- keeps imported rows unchanged, and rebuilds every derived result from them (DAT-04, NFR-05);
- can grow new tables as enrichment steps, banks and investments are added, without a rewrite (NFR-06);
- can be read by the analytics with plain queries, and opened in any SQLite browser to check a number by hand (NFR-03).

## Decision

- **Store the ledger in one SQLite file**, using the `sqlite3` module from the standard library. Foreign keys are switched on for every connection. Tables are `STRICT`, so SQLite rejects a value of the wrong type instead of storing it. The default rollback journal is used (not WAL), so the database is a single file when closed.
- **Change the schema only through numbered plain SQL files**, in `src/finance_explorer/db/migrations/NNN_name.sql`, applied by a small runner (`finance_explorer.db.migrate`):
  - `schema_version` records each applied migration with a SHA-256 checksum of its text;
  - pending files are applied in number order, each inside one transaction, so a failing migration leaves nothing behind;
  - a migration edited after it was applied, a gap or duplicate in the numbers, or a database newer than the code stops with an error. A schema fix is always a new file.
- **Store money from the bank as integer minor units** (`amount_minor`, in cents), so sums and balance reconciliation are exact. Values that are calculated, such as EUR conversions at a realised rate, are REAL and compared with a tolerance of half a cent.
- **Keep original rows as JSON** in `raw_rows.data`: the exact column names and strings, in file order. Only an importer's `normalise` step reads them, so a new bank format (DAT-07) needs a new importer, not a schema change.

## The shape of the data

`001_initial.sql` holds the four core tables:

| Table | Owned by | Contents |
|---|---|---|
| `accounts` | importers | A place money sits, with a type and a currency (DAT-05) |
| `imports` | `finex import` | One row per imported file: name, sha256, where the unchanged copy is kept, rows read/added/skipped (DAT-03) |
| `raw_rows` | `finex import` | Each original row, with `row_key` = row hash + occurrence number within its file, unique per importer (DAT-02) |
| `transactions` | the `normalise` step | One normalised movement per raw row, **including excluded ones**, with `excluded_reason` |

Two rules make rebuilds safe:
1. `transactions.id` equals `raw_rows.id`, so a transaction keeps its id across rebuilds, and links, tags and later user edits can refer to it. `legacy_id` holds the v0 id that `rules.json` overrides use.
2. Excluded rows stay in `transactions`. The balance check sums every completed row, including those before the move date. The data check counts exclusions by reason (DAT-08). Pocket moves are transfers between my own accounts, not deleted rows.

### Enrichment tables

These are added when the code that fills them is ported, so their columns follow the real code instead of a guess. `002_enrichment.sql` (step 4) created `links`, `fx_rates`, `conversions` and `classifications`; `003_periods_trips_tags.sql` (step 5) added `periods`, `period_members`, `trips`, `trip_members`, `recurring`, `recurring_members`, `tags` and the `ledger` view. Rows that refer to a transaction use `ON DELETE CASCADE`, because `normalise` rewrites `transactions` and every later step runs again after it.

| Table | Step | Contents |
|---|---|---|
| `fx_rates` | `exchanges` | A series of rates over time: date, base, quote, rate, source (`realised` from an exchange pair, or `official`), and the exchange link it came from (ENR-02) |
| `conversions` | `exchanges` | Per transaction: the rate used, which `fx_rates` row it came from, and the amount and fee in EUR |
| `links` | several | Pairs of transactions: `exchange`, `transfer`, `reimbursement`, `housing`, `deposit`, with an amount and the step that wrote them (ENR-01, 05, 06, 09) |
| `classifications` | `classify` | Flow, category, merchant, description, person, role, income type, place, suggestion, and which rule decided it (ENR-03, 04) |
| `trips`, `trip_members` | `trips` | Detected trips and which transactions belong to each (ENR-07) |
| `tags` | `tags` | Transaction, tag, and where the tag came from (ENR-08) |

Each enrichment step deletes and rewrites only its own tables, or its own rows in a shared table such as `links` (ENR-12). Two consequences follow:
- **Derived tables are disposable.** My decisions (overrides, trip names, manual tags, forced matches) must never exist only there. In M0 they live in `rules.json`; a user-edits table can follow with editing in the interface (UI-04).
- **Later steps add facts instead of rewriting earlier ones.** In v0, housing and reimbursement matching overwrite a row's flow and category. Here they write `links`, and a view combines classifications and links into the final ledger.

## Alternatives considered

- **SQLAlchemy + Alembic.** Mature, but two large dependencies, a second way to describe the schema (Python models alongside the SQL), and autogenerated migrations that still need reading. For one local database with a dozen tables, plain SQL is easier to review and to open by hand.
- **DuckDB.** Faster for analytics, but the ledger is small (thousands of rows; NFR-07 asks for 100,000). Row-by-row imports and edits are SQLite's strength, and SQLite ships with Python. Analytics can still attach the SQLite file to DuckDB later if needed.
- **CSV or Parquet files per step.** No constraints or foreign keys, no transactions, and every reader re-implements joins. It also breaks the single-file backup.
- **Recreating the database from scratch on every run** (no migrations). It would lose import history and any user edits once they are stored in the database.

## Consequences

- No runtime dependency beyond the standard library for storage. SQLite 3.37 or newer is required for `STRICT` tables; Python 3.11+ on Windows and macOS bundles a newer one, and `connect()` checks it.
- An applied migration is frozen: fixing a mistake means writing `00N_fix.sql`. Line endings do not count as a change, so git's CRLF conversion on Windows is harmless.
- Migrations run forward only. Going back means restoring a copy of the file, which is also the backup story.
- Schema changes are reviewed as SQL diffs in pull requests.
- The frontend decision (React or Svelte) that the requirements called "ADR-001" becomes the next free ADR number.
