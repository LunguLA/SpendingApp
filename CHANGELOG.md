# Changelog

## v0.2.1 — 2026-11-29

### Fixed
- Dates with a single-digit hour, as Revolut writes them (`2023-05-31 3:13:04`), were rejected by `finex rebuild`. They are read now; day-first dates from an Excel re-save are still rejected.

## v0.2.0 — 2026-11-29 — M0 Foundation

The v0 script becomes the `finance_explorer` package with a local SQLite ledger. Every number is unchanged: on the anonymised fixture and on the real data, the report data and `report.html` equal v0's (all-time spending €64,809 for the v0 data).

### Added
- `finex` command line: `import`, `rebuild [--step]`, `check`, `report`.
- SQLite ledger with plain-SQL migrations `001`–`003` (ADR-001). The tables are STRICT, bank money is stored as integer cents, and the original rows are kept as JSON.
- Revolut importer (DAT-01..03, DAT-05, DAT-06). Each imported file is kept unchanged under its sha256. Row keys are the row hash plus its occurrence number, so overlapping exports add only new rows and two identical rows are both kept. EUR/RON Current and Savings accounts are created on the first import.
- Enrichment steps that each rewrite only their own outputs and run in dependency order (ENR-12). They are `normalise` (exclusions, DAT-09, ENR-10), `exchanges` (ENR-01, ENR-02), `classify` (ENR-03, ENR-04), `periods`, `trips` (ENR-07), `housing` (ENR-06), `reimbursements` (ENR-05) and `recurring` (ENR-11).
- New steps:
  - `deposits` (ENR-09): pairs refunds with deposits, by merchant or `match_to`.
  - `tags` (ENR-08): `travel`, `one-off`, and manual tags from `rules.json`.
- A `ledger` view that combines classifications with the links from the matching steps.
- `finex check`, the data check (DAT-08): rows read per account, exclusions by reason, exchange pairs, and balance reconciliation for every account. v0 checked only the Current accounts.
- `finex report`: v0's report, computed from the database, which it opens read-only.

### Changed
- Daily spending leaves out rows tagged `one-off` instead of a category list. The results are identical.
- The report template no longer contains a personal name. The flatmate's name comes from the rules.
- An Excel re-saved export (dates like `31-05-23 3:13`) is rejected with the file and row. v0 silently misread such dates.
- A currency other than EUR or RON is an error. v0 silently treated it as EUR.

### Tests
- Parity with v0 for every step, on the anonymised fixture and with synthetic overrides.
- A golden snapshot of v0's report data (`tests/golden/expected.json`), and a byte-for-byte check of `report.html`.
- Reproducibility (NFR-05): rebuilding twice, or into two fresh ledgers, gives identical tables.
- Privacy (NFR-02): no file under `data/` is in git, and no deny-listed real name is in the repository.

## v0.1 — v0 prototype
- `legacy/spending_report.py`: one script that turns the Revolut export into `report.html` and `ledger.csv`.
