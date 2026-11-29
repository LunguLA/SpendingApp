# Finance explorer

A private, local environment for exploring my own finances. It imports Revolut CSV exports into a SQLite ledger on this computer, enriches every transaction (exchanges, categories, trips, rent shares, reimbursements, tags) and writes an offline HTML report. Nothing leaves the machine.

Version 0.2.0 (milestone M0) reproduces the v0 prototype (`legacy/spending_report.py`) exactly, now read from the database.

## Install

Python 3.11 or newer.

    python -m venv .venv
    .venv/Scripts/python -m pip install -e ".[dev]"     # Windows; on macOS/Linux: .venv/bin/python

This installs the `finex` command into the virtual environment. `python -m finance_explorer` works too.

## Use

    finex import data/<revolut export>.csv     # keep the file, store its new rows
    finex rebuild                              # run every enrichment step
    finex check                                # rows read, exclusions, exchange pairs, balances
    finex report                               # write report.html

- **`finex import <csv>`**: copies the file unchanged to `data/imports/<sha256>.csv` and adds only rows the ledger does not have yet. Importing the same file again adds nothing, and an overlapping export adds only its new rows. The first import creates the accounts EUR/RON Current and Savings.
- **`finex rebuild [--step NAME]`**: recreates every derived result from the stored rows and the rules, in one transaction. `--step classify` (for example) reruns that step and the steps after it. The steps are `normalise`, `exchanges`, `classify`, `periods`, `trips`, `housing`, `reimbursements`, `deposits`, `recurring` and `tags`.
- **`finex check`**: the data check. It exits with 1 if any account's balance does not reconcile.
- **`finex report [--out report.html]`**: the self-contained report. It opens the ledger read-only.

Every command takes `--data-dir` (default `data/`, where `ledger.sqlite` and `imports/` live). `rebuild`, `check` and `report` also take `--rules` (default `legacy/rules.json`).

After changing the rules, run `finex rebuild`, then `finex report`.

The export must be the combined Revolut EUR + RON CSV with ISO dates (`2024-01-31 09:05:00`). A file re-saved by Excel has dates like `31-05-23 3:13`; `finex rebuild` rejects them and names the file and row. Use a fresh export from Revolut instead.

## Rules

`rules.json` holds everything personal: life periods, people, merchants, patterns, overrides and trip names. It is described in `CLAUDE.md`. It contains real names, so it stays out of git (`legacy/rules.json` is ignored). A few keys were added in M0:

- `overrides.<row id>.match_to`: forces or forbids (with `""`) a reimbursement match, or pairs a returned deposit with its payment.
- `tags.<row id>`: `{"add": ["shared"], "remove": ["travel"]}`.

## Privacy

- `data/` (exports, ledger, name map) is git-ignored. Tests read only the anonymised fixture in `tests/fixtures/`, which is made by `tools/anonymise.py` (see `tests/fixtures/README.md`).
- `tests/test_repo_privacy.py` fails if a file under `data/` is in git. It also fails if the repository contains a word from a private deny-list kept outside it: `~/.finance_explorer/denylist.txt`, or the file named by `FINEX_DENYLIST`. Without a deny-list, that part is skipped.

## Development

    pytest                    # all tests
    ruff check .              # lint
    mypy src                  # strict type check

All three must pass. The parity tests compare every step with the unmodified v0 on the fixture. `tests/golden/expected.json` is v0's report data for the fixture; it is never regenerated to make a test pass.

- Requirements: `docs/requirements.md` (IDs such as `DAT-02` are referenced in code and tests).
- Milestones: `docs/milestones/`.
- Decisions: `docs/adr/`.
- Changes: `CHANGELOG.md`.
