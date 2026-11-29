# Finance explorer — requirements

Nov 28, 2026 · @Elina

Version 0.2. A living document: it grows with the app, and every change is logged at the end.

## How this document works

New ideas never go straight into the build: they land in the Idea inbox, get reviewed when a milestone is planned, and only then become numbered requirements.

- IDs. Every requirement has an area prefix and a number, e.g. LNS-03. IDs are never reused or renumbered, so code, tests and commits can point at them. A dropped requirement is marked Deferred, not deleted.

- Priority says how much the next release needs it: Must, Should, Could, or Later.

- Status tracks where it is: Idea → Proposed → Accepted → In progress → Done. Anything can move to Deferred.

- Detail grows with priority. Must items for the next milestone get acceptance criteria before building starts; Later items stay one line until they're picked up.

- The cycle. At the start of each milestone: review the Idea inbox, promote what's worth doing (new ID, priority, criteria), defer the rest, update the Milestones section, and add a line to the Change log with a new version number.

- What doesn't go here. How something is built (libraries, schema, trade-offs) goes into short decision records in the repo, not into requirements.

- Where it lives. This file, docs/requirements.md, is the source of truth since M0 (exported from the Word document, which is no longer updated). Claude Code reads and updates this copy.

## Vision, principles and scope

Vision. A private, local environment for exploring my own finances. It starts from everyday bank transactions, lets me slice them by any period of my life, and grows into a full picture of my money across banks and investments.

Principles — every design choice is checked against these:

- Local-first and private. Runs on my computer; my data never leaves it unless I connect something on purpose.

- Every number is traceable. Any total can be opened to the transactions behind it.

- Dynamic, not fixed. Any analysis works under any lens: any period, scope or filter.

- Grow by adding, not rewriting. New banks, enrichment steps, analyses and screens plug in without changing what exists.

- I stay in control of labels. The app suggests; I decide. My corrections are remembered.

- Money is accounts and movements. Spending, transfers between my own accounts and investments are all movements between accounts, so a portfolio can be added later without a redesign.

User and context. One user for now: a student who lives between countries (Netherlands, Spain, France), is mostly supported by family transfers in RON converted to EUR, travels often, and has a very different lifestyle between term-time (September–June) and summer. Later the app may load other people's data, each with their own rules.

Scope of release 1.

- In: the combined Revolut EUR + RON export; everything the v0 report does; dynamic lenses (periods, term-time vs summer, local life vs travel); a local web interface where edits save immediately.

- Out for now: other banks, investments and net worth, multiple users, cloud hosting, a mobile app. They are captured under Future so the design leaves room for them.

## Glossary

These words mean the same thing everywhere: in this doc, in the code and in the interface.

| Term | Meaning | Example |
|---|---|---|
| Account | A place money sits, with a type and a currency | Revolut EUR current, RON savings pocket, later a broker or gold |
| Transaction | One movement of money on one account | A €7.20 lunch at the UPM cafeteria |
| Transfer | Two linked transactions moving money between my own accounts; never income or spending | 2,500 RON → €465 exchange |
| Category | What a payment was for; exactly one per transaction | Groceries, Smoking, Education |
| Tag | An extra label; a transaction can have many | travel, one-off, shared-with-a-friend |
| Life period | A named stretch of life with a home city | Madrid II, Sep 2025 – Jun 2026 |
| Segment | A named set of dates, possibly repeating | Term-time = 1 Sep – 30 Jun every year |
| Trip | Consecutive days away from home, detected and editable | Morocco, Apr 2026 |
| Scope | Which kinds of spending count | Everything, or Local life only (no travel, no one-off) |
| Lens | The combination of segment, scope and filters every view uses | Term-time · Local life only · excluding rent |
| Rule | A saved instruction that labels many transactions | Every “Estanco” payment → Smoking |
| Override | A manual label on one transaction; beats every rule | This €650 to the March 2026 landlord → Deposit |
| Enrichment step | One re-runnable processing stage that adds information | Link transfers, convert currency, detect trips |
| Metric | A calculation that works under any lens | Net spending per month, runway, FX impact |

## Functional requirements — data & ledger (DAT)

The ledger is the single store every other part reads from; it must be rebuildable from the original files at any time.

| ID | Requirement | Priority | Status |
|---|---|---|---|
| DAT-01 | Import the combined Revolut export (EUR and RON, Current and Savings) into the ledger | Must | Done |
| DAT-02 | Re-importing an export that overlaps earlier ones adds only the new rows | Must | Done |
| DAT-03 | Keep every imported file unchanged and record each import: file, date, rows added and skipped | Must | Done |
| DAT-04 | Rebuild the whole ledger from the kept files and the rules, with identical results | Must | Done |
| DAT-05 | Each account has a type (current, savings, broker, crypto wallet, physical asset) and a currency | Must | Done |
| DAT-06 | Repair garbled text in descriptions (e.g. “CafÃ©” → “Café”, Greek and Romanian names) | Must | Done |
| DAT-07 | A documented importer interface: a new bank format is added without touching other layers | Should | In progress (importer interface exists; second bank in M3) |
| DAT-08 | A data-check report: rows read, rows excluded by reason, balance reconciliation per account | Must | Done |
| DAT-09 | Analysis starts from a configurable date (default 11 Aug 2022, the move to the Netherlands) | Must | Done |

## Functional requirements — enrichment (ENR)

Enrichment turns raw rows into meaningful ones; each step is separate, re-runnable, and never hides what it changed.

| ID | Requirement | Priority | Status |
|---|---|---|---|
| ENR-01 | Link both sides of currency exchanges and moves between my own accounts as transfers; they never count as income or spending | Must | In progress (exchanges linked; pocket moves are excluded, not yet linked as transfers) |
| ENR-02 | Convert foreign currency to EUR at the rate I actually got on the nearest real exchange; use an official daily rate only when there is none | Must | In progress (realised nearest rate done; no official-rate fallback yet) |
| ENR-03 | Categorise with a clear order of precedence: my override › merchant rule › keyword pattern › Unrecognised with a suggestion | Must | Done |
| ENR-04 | Every merchant has a clean English name and a short description of what it is; both editable | Should | Done (edited in rules.json; in the app with UI-04) |
| ENR-05 | Net friends' reimbursements against the expense they cover (up to 30 days earlier, same day or trip preferred); every match visible and changeable | Must | Done (changeable with match_to in rules.json) |
| ENR-06 | Show a flatmate's rent contributions as their own lines and calculate my share in the open, never silently | Must | Done |
| ENR-07 | Detect trips from merchant location, currency and dates; I can rename, merge and split trips and add or remove rows | Must | In progress (detect and rename done; merge, split, add/remove rows later) |
| ENR-08 | Tags: trip transactions are tagged travel automatically; rows or whole categories can be tagged one-off (default: Education, deposits); I can edit any tag | Must | Done (edited in rules.json) |
| ENR-09 | Pair deposits and booking fees with their refunds and keep them out of spending | Must | Done (pairing by merchant or match_to) |
| ENR-10 | Leave out reverted payments and internal moves (pockets, balance migration, spare change) | Must | Done |
| ENR-11 | Find recurring payments and subscriptions, matching the same merchant across both currencies | Should | Done |
| ENR-12 | Any enrichment step can be re-run on its own after a rule or label changes | Must | Done |

## Functional requirements — lenses (LNS)

A lens decides what counts for every view at once: which dates, which kind of spending, which accounts and categories. It is the core of the app's dynamic analysis.

| ID | Requirement | Priority | Status |
|---|---|---|---|
| LNS-01 | One global lens applies to every chart, metric and table at the same time | Must | Proposed |
| LNS-02 | Choose any custom date range, including by dragging across a chart | Must | Proposed |
| LNS-03 | Define my own recurring segments, e.g. term-time = 1 Sep – 30 Jun every year, summer = 1 Jul – 31 Aug | Must | Proposed |
| LNS-04 | Life periods (named date ranges with a home city) work as segments and are editable | Must | Accepted |
| LNS-05 | A scope switch: Everything, or Local life only, which leaves out travel and one-off | Must | Proposed |
| LNS-06 | Filters for accounts, currencies, categories, tags, people and merchants, each to include or exclude | Should | Proposed |
| LNS-07 | Save a lens under a name and reuse it | Should | Proposed |
| LNS-08 | Compare two lenses side by side: term-time vs summer, Madrid II vs Enschede I, two trips | Should | Proposed |
| LNS-09 | Every view states which lens produced its numbers | Should | Proposed |
| LNS-10 | Per-month averages divide only by the months inside the lens | Must | Proposed |

Acceptance criteria — examples of the level of detail Must items get before building

- LNS-03. Given a segment “term-time” = 1 Sep – 30 Jun repeating yearly, when I select it, then only transactions dated in those ranges in every year are counted, and July–August are excluded in every view.

- LNS-05. Given the scope “Local life only”, when I look at monthly spending, then no transaction tagged travel or one-off is counted, and switching back to Everything restores the all-time total of €64,809 for the v0 data.

## Functional requirements — analyses (ANA)

Every analysis below works under the current lens, so term-time, summer, a single trip or “local life only” all use the same screens. ANA-01 to ANA-10 already exist in the v0 report.

| ID | Requirement | Priority | Status |
|---|---|---|---|
| ANA-01 | Spending by category and month, with an all-time total and a day-to-day total | Must | Accepted |
| ANA-02 | Family support by month, year and all time; Mom vs Dad; which days of the month money arrives; how long it waits in RON | Must | Accepted |
| ANA-03 | Exchange-rate impact: my realised rate over time, gain or loss against a reference rate, conversion fees | Must | Accepted |
| ANA-04 | Housing: rent by landlord with the flatmate's share shown, utilities and taxes, deposits | Must | Accepted |
| ANA-05 | Trips: total, per day and by category; compare trips | Must | Accepted |
| ANA-06 | Life periods: typical monthly cost, with one-off items shown separately | Must | Accepted |
| ANA-07 | Behaviour: time of day, weekday vs weekend, the week after money arrives, how long money lasts, habit trends (smoking, delivery, going out) | Should | Accepted |
| ANA-08 | Subscriptions and recurring payments: active vs ended, current monthly total | Should | Accepted |
| ANA-09 | Friends: money with each person, reimbursement matches, unmatched settlements | Should | Accepted |
| ANA-10 | Large one-off payments | Could | Accepted |
| ANA-11 | Monthly summary: how a month compares with my usual month, biggest changes, new merchants | Could | Idea |
| ANA-12 | Habit goals I set (e.g. smoking under €X a month) with progress per month | Could | Idea |

## Functional requirements — interface & editing (UI)

The interface is where exploring happens: change the lens, click into any number, fix a label, and see every total update at once.

| ID | Requirement | Priority | Status |
|---|---|---|---|
| UI-01 | A local web app opened in the browser; works without internet | Must | Proposed |
| UI-02 | A lens bar at the top of every screen | Must | Proposed |
| UI-03 | Click any bar, point or tile to open the ledger filtered to the rows behind it | Must | Proposed |
| UI-04 | Edits (category, description, person, trip, tag, reimbursement match) save straight to the ledger and update every total immediately | Must | Proposed |
| UI-05 | A labelling queue for unrecognised merchants and unnamed people, with suggestions and bulk accept | Must | Accepted |
| UI-06 | Ledger with search, filters and sorting; each row shows the original bank text, its context and its id | Must | Accepted |
| UI-07 | Editors for segments, life periods and trips | Should | Proposed |
| UI-08 | Undo for edits, and a history of what I changed | Should | Proposed |
| UI-09 | Export the cleaned ledger and my rules and labels | Could | Accepted |
| UI-10 | English throughout; light and dark mode | Should | Accepted |
| UI-11 | Hover details on every chart, and a table view of every chart's numbers | Should | Proposed |

## Future — more banks and portfolio (PRT)

None of these are built in release 1, but the data model must not block them: that is why accounts have types (DAT-05) and money between accounts is a transfer (ENR-01).

| ID | Requirement | Priority | Status |
|---|---|---|---|
| PRT-01 | Import exports from other banks, each through its own importer | Later | Idea |
| PRT-02 | Connect bank accounts directly through an open-banking service instead of files | Later | Idea |
| PRT-03 | Detect transfers between my own accounts at different banks automatically | Later | Idea |
| PRT-04 | Investment accounts for crypto, gold, ETFs and stocks; a purchase is a transfer plus a change in holdings, not spending | Later | Idea |
| PRT-05 | Prices for each asset and currency over time; value of every account on any date; net worth over time | Later | Idea |
| PRT-06 | Allocation (how my money is split across assets) and performance (returns) of investments | Later | Idea |
| PRT-07 | Separate profiles so other people's data can be analysed with their own rules and income types | Later | Idea |

## Non-functional requirements (NFR)

These describe how well the app must work. Scalability here means growing in features and data sources without rewrites, more than handling huge volumes.

| ID | Requirement | How it's checked | Priority | Status |
|---|---|---|---|---|
| NFR-01 | Local-first: runs on my computer with no internet; nothing leaves it unless I enable a connection | App works with the network off | Must | Done |
| NFR-02 | Privacy: real bank data stays outside the code repository; development and tests use an anonymised sample | data/ is git-ignored; tests read only fixtures | Must | Done |
| NFR-03 | Traceability: every number opens to the transactions behind it | Every chart and tile links to the ledger | Must | Proposed |
| NFR-04 | Correctness: golden checks pass on every change | Balance reconciliation per account; parent totals; v0 totals reproduced | Must | Done |
| NFR-05 | Reproducibility: the same files and rules always give the same results | Rebuild twice, compare outputs | Must | Done |
| NFR-06 | Extensibility: a new importer, enrichment step, metric or screen is added without changing the others | Documented interfaces; adding one touches only its own folder plus registration | Must | Proposed |
| NFR-07 | Performance: the interface responds within 1 second for 10,000 transactions and stays usable at 100,000 | Timed test on a generated dataset | Should | Proposed |
| NFR-08 | Maintainability: typed Python, tests for every pipeline step, database migrations, decision records | Test suite and type checker pass in CI | Must | In progress (typed, tested, migrations, ADRs; no CI yet; analytics/views.py exempt from mypy until M1) |
| NFR-09 | Portability: macOS, Windows and Linux; Python 3.11 or newer | Runs on two operating systems | Should | Proposed |
| NFR-10 | Clarity: plain English, merchants explained, no finance jargon without a short explanation | Review of screens | Should | Accepted |
| NFR-11 | Backup: the whole state is one database file plus the original exports; easy to copy | Restore from a copy on another machine | Should | Proposed |
| NFR-12 | Secrets: future API keys are kept in the operating system's keychain, never in files or the repo | Repo scan finds no keys | Later | Idea |

## Milestones

Each milestone ends with something I can use. A milestone is "done" only when its golden checks pass and I've used it for a week. Requirements may move between milestones; the IDs keep them traceable.

| Milestone | Goal | What I can do at the end | Main requirements |
|---|---|---|---|
| M0 — Foundation | Turn the v0 script into a proper package with a database | Import the Revolut CSV into a local SQLite ledger; v0 numbers reproduced exactly | DAT-01..06, ENR-01..08, NFR-01, 02, 04, 05, 08 |
| M1 — Explorer | Local web app on top of the ledger | Open the app in the browser, pick a period with the lens bar, drill into any number, recategorise in place | LNS-01..05, ANA-01..08, UI-01..07, NFR-03, 07 |
| M2 — My lenses | Make analysis dynamic | Define segments (term-time / summer), edit trips, save and compare lenses, undo edits | LNS-06..10, ENR-09..12, ANA-09..12, UI-08..11 |
| M3 — More accounts | Beyond one Revolut export | Import a second bank; transfers between my own accounts are matched automatically | DAT-07..09, NFR-06, 09, 11 |
| M4 — Portfolio | Track where money is invested | Record holdings (ETFs, stocks, gold, crypto), see contributions and value over time | PRT-01..07, NFR-12 |

Rule of thumb: don't start a milestone until the previous one is used, not just built. New ideas never jump into the current milestone; they go to the idea inbox first.

## Open questions

Decide these before (or during) the milestone that needs them. Each answer becomes a decision record (ADR) or updates a requirement.

- ☑ App name. The package is finance_explorer and the command finex (M0); a product name can still come later.

- ☐ Frontend framework: React or Svelte. Write ADR-002 before M1 (ADR-001 became the SQLite decision).

- ☐ Reference rate for FX impact: what do I compare each realised RON→EUR rate against (first rate, yearly average, ECB rate)? (M1)

- ☐ Trips crossing segment boundaries: does a trip from 28 Jun to 5 Jul count in term-time, summer, or split by day? (M2)

- ☐ one-off tag: set per transaction, per category (like Education), or both? (M2). M0 does both: categories from rules.json lists, single rows from rules.json tags.

- ☐ Which bank or broker comes after Revolut? This decides the second importer (M3).

- ☐ The €650 payment of March 2026: deposit or rent? Label in the app once editing exists.

## Idea inbox and change log

### Idea inbox

Any new idea lands here first, as one line with the date. At each milestone review, every idea is either promoted (given an ID and priority in its section), parked, or dropped.

| Date | Idea | Decision |
|---|---|---|
| 2026-11-28 | FX what-if slider: "what if I had exchanged at a different rate?" | Review at M1 |
| 2026-11-28 | Trips on a map and a timeline | Review at M2 |
| 2026-11-28 | "Since last import" view: what changed since I last looked | Review at M1 |
| 2026-11-28 | Runway forecast: how long until money runs out at the current pace | Review at M2 |
| 2026-11-28 | Search box that shows a running total of the matching transactions | Review at M1 |

### Change log

| Version | Date | Change |
|---|---|---|
| v0.1 | 2026-11-28 | First draft from the discovery questions and the v0 prototype (report.html) |
| v0.2 | 2026-11-29 | Exported to docs/requirements.md; statuses updated after M0 (package, SQLite ledger, enrichment steps, report and data check); people's names in examples replaced |
