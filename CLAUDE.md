# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## State of the repo

**Finance explorer**, a local-first personal finance app. Milestone M0 (`docs/milestones/M0.md`, one step per branch, v0.2.0) is built: the v0 script is now the typed package `finance_explorer` (`src/finance_explorer/`, Python ≥ 3.11) with a local SQLite ledger that reproduces the v0 numbers exactly. The `finex` CLI (`cli.py`, argparse) has `import`, `rebuild`, `check` and `report`. User docs are in `README.md`, the history in `CHANGELOG.md`.

- `legacy/spending_report.py` is the v0 prototype and the reference implementation that the parity tests compare against. **Never modify `legacy/`.** Its report template hard-codes the flatmate's real first name; the packaged copy in `report/assets/` uses `__FLATMATE__` instead.
- `legacy/rules.json` is the real rules file and the default `--rules`. It contains personal data and is git-ignored.
- `data/` holds the real exports, `ledger.sqlite`, `imports/` and `anon_review/`. **Real bank data: never commit it, copy it into code or tests, or send it anywhere.**
- `docs/requirements.md` is the requirements' source of truth: read and update it, with statuses and the change log. The Word document it was exported from is no longer updated.
- `tests/test_repo_privacy.py` scans the repository against a private deny-list outside it (`~/.finance_explorer/denylist.txt` or `FINEX_DENYLIST`; `!path` lines accept known files). Never write a real person's name into a committed file, even as an example.

## Commands

    python -m venv .venv && .venv/Scripts/python -m pip install -e ".[dev]"   # Windows path; bin/ elsewhere
    finex --help                         # or: python -m finance_explorer --help
    pytest                               # all tests (pytest.ini puts . and src on the path)
    pytest tests/test_cli.py::test_help  # a single test
    ruff check .                         # lint (config in pyproject.toml; legacy/ excluded)
    mypy src                             # strict type check

The M0 gate is `ruff check .`, `mypy src` and `pytest` all green. One exemption: `analytics/views.py` is v0's analysis copied statement for statement, so `pyproject.toml` exempts it from mypy errors and three ruff rules until M1 rewrites it; don't "clean it up" in M0, because that risks changing numbers.

## Ledger database (ADR-001)

SQLite, one file, via stdlib `sqlite3`. `finance_explorer.db.connect(path)` enables foreign keys; `migrate(conn)` applies `src/finance_explorer/db/migrations/NNN_name.sql` in order, each once and atomically, recorded with a checksum in `schema_version`. Never edit an applied migration: add the next number. Migration files contain no BEGIN/COMMIT (the runner wraps them). Tables are `STRICT`; bank money is integer cents (`*_minor`), calculated EUR values are REAL.

- `raw_rows` keeps each original row as a JSON object; `row_key` = row hash + `:` + occurrence in its file.
- `transactions` has one row per raw row, **including excluded ones** (`excluded_reason`, NULL = counted), and `transactions.id = raw_rows.id` so ids survive rebuilds. `legacy_id` is the v0 id used by `rules.json` overrides.
- Enrichment tables (`002`, `003`, see the ADR) are disposable: each step deletes and rewrites only its own rows. User decisions must never live only in derived tables.

## Importers and `finex import`

`finex import <csv> [--data-dir data]` uses `data/ledger.sqlite` (migrated on open) and keeps the file byte for byte as `data/imports/<sha256>.csv` (DAT-03). A file whose sha256 is already in `imports` is skipped whole; otherwise only rows whose `row_key` is new are inserted (DAT-02), and the import is recorded with rows read/added/skipped. All or nothing: an unreadable file, wrong columns or an unknown product/currency writes nothing (`importing.import_file`).

- `importers/base.py`: the `Importer` interface (`detect`, `parse` → `RawRow`s with original strings, `default_accounts`, `account_for`, `clean`), plus `row_hash` and `with_occurrence`. Add a bank by writing an importer and listing it in `importers.IMPORTERS` (DAT-07).
- `importers/revolut.py` ports v0 `load_csv`. The row hash is computed over the 10 columns in canonical order, so the `row_key` prefix equals the v0 row id (`legacy_id`). Text repair (`repair_text`, DAT-06) happens in `clean`, never in `raw_rows`. Accounts: `EUR/RON Current/Savings` (bank `revolut`) are created on first import.
- v0 drops exact duplicate rows; the importer keeps them (`:2`, `:3`) and `normalise` excludes them as "Exact duplicate".

## Enrichment steps and `finex rebuild`

`finex rebuild [--step NAME] [--rules legacy/rules.json] [--data-dir data]` runs the steps in `enrichment.STEPS` in dependency order, all in one transaction (a failure changes nothing). `--step NAME` runs that step plus everything downstream of it. A `Step` (`enrichment/base.py`) has `name`, `depends_on`, `outputs` and `run(conn, rules)`, which first deletes its own outputs and then rewrites them (ENR-12); it never commits and never touches another step's rows. Derived rows cascade-delete with their transaction.

- `normalise`: raw_rows → transactions via `Importer.normalise` (`Movement`). Exclusion reasons use v0's exact labels, first match wins: Exact duplicate, Reverted / not charged, Before the move (the label hard-codes `pre-2022-08-11`, as v0 does), Internal move (Savings account or `patterns.internal`). Dates must be ISO; an Excel re-save (`31-05-23 3:13`) is rejected with the file and row.
- `exchanges`: v0 `pair_exchanges` + `attach_rates` → `links` (kind `exchange`, from = the leg money left), `fx_rates` (realised, EUR→RON, pairs ≥ 1 EUR only), `conversions` (every counted row; nearest rate in time, ties go to the earlier rate as in `merge_asof`). The float arithmetic copies v0 step by step, so EUR amounts are bit-identical. Only EUR and RON are supported; anything else is an error.
- `classify`: v0 `Classifier` plus the label passes in v0 `build()` (merchant edits on transfers, overrides by `legacy_id`, people roles) → `classifications`, with `rule` saying what decided each row.

- `periods` (rules periods → `periods`, `period_members`; by Started Date, a later overlapping period wins), `trips` (v0 `detect_trips` → `trips`, `trip_members`: `trip_id` is the detected trip used for matching, `trip_name` what the row shows; `overrides.<id>.trip` changes only the name, as in v0), `housing` (flatmate rent contributions → `links` kind `housing`), `reimbursements` (v0 `match_reimbursements` → `links` kind `reimbursement`; `overrides.<id>.match_to` forces or, if empty, forbids a match), `deposits` (new: refunds paired with deposits by merchant or `match_to` → `links` kind `deposit`), `recurring` (v0 `recurring_view` → `recurring`, `recurring_members`), `tags` (new: `travel` for rows showing a trip, `one-off` for categories in `excluded_from_daily_spending` + `excluded_from_monthly_spending`, manual `rules.tags.<id> = {"add": [...], "remove": [...]}`).
- Matching steps never rewrite `classifications`. The `ledger` view (migration `003`) combines them: a housing link → `housing_contribution` / `Housing – rent`, a reimbursement link → `reimbursement_matched` with the covered expense's category, any other `reimbursement` → `settlement`; plus `reimbursed_eur`, `cost_eur`, `net_cost_eur`, period, trip and `matched_to`. Read the final ledger from this view, not from `classifications`.

Parity (`tests/test_parity.py`, helper `tests/legacy_reference.py`): runs the unmodified v0 `build()` and snapshots its rows when it calls `housing_contributions` (labels after classification) and its final `ledger_df`, trips and recurring list. Every counted row must equal both exactly (sums of several reimbursements within 1e-9), on the fixture and with synthetic overrides (forced matches, trip renames). The same comparison on the real data (local only) also gives 0 differences.

## Analytics and `finex report`

`finex report [--rules legacy/rules.json] [--out report.html] [--data-dir data]` opens the ledger **read-only** (`connect(path, read_only=True)`; it refuses an outdated or never-rebuilt ledger) and writes the v0 report.

- `analytics/frame.py` rebuilds v0's pandas frames from the DB, with v0's column names (`ledger_frame`, `pairs_frame`, `trips_frame`, `recurring_list`). `reimbursed_eur` is summed link by link in write order (housing, then reimbursements), so floats match v0 bit for bit; `description`/`context` follow v0 `build_descriptions`.
- `analytics/views.py` is v0 `analyse` and its `*_view` functions. It has two changes: daily spending excludes rows tagged `one-off` (not the `excluded_from_daily_spending` list), and recurring payments come from the `recurring` table. `analytics.report_data` adds v0's data checks, crypto before the move, and the ledger table.
- `report/` is v0 `render` + `clean`, with the template copied to `report/assets/`. The template used to name the flatmate; it now says `__FLATMATE__`, which `flatmate_name(rules)` fills in from `housing_contribution.person`. Never put a real name into committed files.

Golden test: `tests/golden/expected.json` is v0's report data for the fixture, written once by `tests/golden/make_expected.py` from the unmodified v0, with the stamp `generated` = `2000-01-01 00:00`. **Never regenerate it to make a test pass.** `tests/test_golden.py` computes the same data from the new pipeline (import → rebuild → `report_data`) and requires it to be equal. It also requires `report.html` to be byte-identical to v0's `render` (apart from the flatmate name). On the real data (checked locally) the snapshot has 0 differences, all-time spending is €64,808.87 and the HTML is identical.

## Running the v0 script

Needs only pandas, numpy and the standard library; no network access.

    python legacy/spending_report.py <euro_and_ron.csv> [--rules legacy/rules.json] [--out report.html] [--ledger ledger.csv]

The input CSV must have exactly the Revolut columns `Type, Product, Started Date, Completed Date, Description, Amount, Fee, Currency, State, Balance`, or it exits. The raw export is not in the repo. The console output (rows kept/excluded by reason, exchange pairs, per-currency balance reconciliation OK/MISMATCH) is the v0 golden check.

## Test fixtures and anonymisation

`tests/fixtures/revolut_sample.csv` + `tests/fixtures/rules.json` are the committable, anonymised sample (raw Revolut format), generated by `tools/anonymise.py` from the private export in `data/`. See `tests/fixtures/README.md`. The tool imports the v0 pipeline from `legacy/spending_report.py`. The real→fake name map in `data/anon_review/name_map.csv` is private and grows as new people are sampled. Tests read only the fixtures; their totals differ from the real v0 totals because dates are shifted and amounts scaled. `.gitignore` excludes `data/`, `legacy/rules.json` and generated reports.

## v0 pipeline (`build()` in spending_report.py)

1. `load_csv` — validate columns, row id = first 12 hex chars of sha1 of the raw row, repair mojibake (`fix_text`).
2. Drop exact duplicates; reconcile balances per currency on Current accounts over the full file.
3. Exclude: non-COMPLETED rows, rows before `client.move_date` (2022-08-11), Savings product / internal-move patterns.
4. `pair_exchanges` + `attach_rates` — pair RON↔EUR exchange legs by identical Started Date; every row gets the nearest-in-time realised rate (`merge_asof`).
5. `Classifier.classify` — sets `flow` (expense, refund, income, exchange, investment, own_topup, reimbursement, …) and category. Order: exchange → crypto → Revolut fees → card payments (amount_rules › merchants › merchant_patterns › Unrecognised) → transfers (own top-up, unidentified user, income_rules, counterparties, people, company-name heuristic, else a friend).
6. Merchant-level edits applied to transfers, then row-level `overrides` (win over everything), then people roles.
7. `assign_periods`, `detect_trips` (runs of days with spending at a place away from the period's home, `max_gap_days`; untagged same-day spending joins the trip), `housing_contributions` (flatmate payments near rent), `match_reimbursements` (friend payments netted against eligible expenses within `window_days`; unmatched become settlements).
8. `analyse` → the `*_view` functions build the JSON blob; `render` inlines CSS/JS/data into one HTML file.

Money conventions: totals use **Completed Date** and are in EUR; where/when (trips, time of day, periods) uses **Started Date**; cost of a row = |Amount| + Fee; `net_cost_eur = cost_eur − reimbursed_eur`. Categories in `excluded_from_monthly_spending` (deposits, crypto) are left out of spending entirely; `excluded_from_daily_spending` (one-offs such as Education) count in all-time totals but not monthly/period/behaviour figures.

## rules.json

Top-level keys: `client`, `categories`, `periods` (life periods with home city), `people`, `income_rules`, `counterparties` (regex `match`, optional `sign` in/out, `flow`/`flow_in`, `role`), `merchants` (exact card-merchant name → category/description/place/suggestion), `merchant_patterns`, `amount_rules`, `patterns` (exchange, crypto, internal, own_topup, unidentified), `housing_contribution`, `reimbursement`, `trip_detection`, `trip_names`, `overrides` (row id → fields, incl. `match_to`, `trip`), `excluded_from_*`. The HTML report can export an edited copy ("Download rules"). Category names use en dash and accents (`Housing – rent`, `Restaurants & cafés`) — match them exactly. The file is personal data too.

## Requirements and design rules for the rewrite

- Requirement IDs (`DAT-`, `ENR-`, `LNS-`, `ANA-`, `UI-`, `PRT-`, `NFR-` + number) are permanent; reference them in code, tests and commits. Dropped items become Deferred, never deleted or renumbered. New ideas go to the Idea inbox, not straight into the build.
- *How* something is built (libraries, schema, trade-offs) goes into short decision records (ADRs) in the repo, not into the requirements. ADRs live in `docs/adr/ADR-NNN-*.md` (ADR-001: SQLite with plain SQL migrations). Open: frontend React vs Svelte (next free ADR, before M1), FX reference rate.
- Use the glossary terms from the requirements consistently in code and UI: Account, Transaction, Transfer, Category (exactly one per transaction), Tag (many), Life period, Segment, Trip, Scope, Lens, Rule, Override, Enrichment step, Metric.
- Principles: local-first, nothing leaves the machine; every number traceable to its transactions; every analysis works under any lens; grow by adding (importers, enrichment steps, metrics, screens plug in without changing others); the user decides labels and corrections are remembered; money is accounts and movements (exchanges/own-account moves are transfers, never income or spending).
- Real data stays out of the repository (`data/` git-ignored); development and tests use an anonymised sample.
- Golden checks on every change: balance reconciliation per account, parent (family support) totals, and v0 totals reproduced (e.g. all-time spending €64,809 for the v0 data).
