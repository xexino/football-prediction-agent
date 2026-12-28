---
name: fil-council-cycle
description: Run one AI Product Council cycle for Football Intelligence Lab — gather state, convene the ops / data / UI / models agents in parallel, a skeptic challenge, a dated cycle report with a NEXT TASK PROMPT, then implement, test, merge, republish and verify. Use when the 6-hourly scheduled council fires, or when asked to "run the council", review the app end to end, or find and fix what is wrong.
---

# AI Product Council cycle

Follow `fil-guardrails` throughout. The CFO is paused (no CFO work, no betting-rule proposals).

## 1. State (≈5 min)
- `git fetch`, reset to `origin/main`, note the SHA.
- Run history via `gh api` (GET): `autopilot.yml`, `dispatcher.yml`, `watchdog.yml`; open `autopilot-incident` issues.
- Download the live `data/{ops_status,health_detail,engine_compare,overview}.json` and the `db-latest` release DB
  (`fil.db.gz`) into a new scratch dir; open the DB read-only (`sqlite3` URI `mode=ro`).
- Read the latest `docs/council/cycles/*.md` and `docs/AI_PRODUCT_COUNCIL_ROADMAP.md` — never redo finished work, and
  re-check anything the last cycle said it would verify.

## 2. Meeting (parallel, read-only sub-agents)
Brief each agent with the snapshot paths, what changed last cycle and what is deferred.
- **Ops/reliability:** slots vs runs (`backend/fil/ops/schedule.py`), dispatcher hand-overs, gate skips, provider
  errors/429s with timestamps from job logs, step durations (`job_runs`), overdue results. A `name_mismatch` in the
  results job means a club has another name at TheSportsDB: check the event, then add it to `SEARCH_NAME_HINTS`.
- **Data & results:** web-verify a sample of new results (search snippets; no forbidden scraping), conflicts,
  duplicates, ledgers of both engines, prediction coverage.
- **UI/console:** Playwright crawl of every route (desktop 1366×900 + iPhone 13), console/network errors, numbers vs the
  JSON, clock-shifted checks for match states (`lib/matchState.ts` is the single rule).
- **Models:** live LL/Brier/favourite-hit for A, B, market, naive on identical matches with CIs; the next pre-registered
  walk-forward idea, or an honest "none".
Then a **skeptic** agent challenges the combined list (and later the actual diff): AGREE / CHANGE / REJECT per item.

**Skills per seat.** Load a skill when its "when" applies, not before: a quiet cycle needs none beyond this one and
`fil-guardrails`. A seat run as a sub-agent gets its skills named in the brief; a seat run inline loads them itself.

| Seat | Skill | When |
|---|---|---|
| Every seat | `investigate` | something looks wrong: prove it before listing it |
| Ops/reliability | `ecc-github-ops` | a run, check or workflow failed |
| Data & results | `ecc-deep-research` | sources disagree, or a new data source is considered |
| UI/console | `ecc-e2e-testing` | the crawl needs a new check, or a check is flaky |
| UI/console | `design:accessibility-review` * | a page was added or its look changed |
| Models | `ecc-eval-harness` | a model is compared or a walk-forward test is planned |
| Skeptic | `devils-advocate` | the list has at least one finding or proposal |
| Whoever builds the fix (section 4) | `ecc-ai-regression-testing` | a bug is fixed: write the test that would have caught it |
| Whoever builds the fix (section 4) | `ecc-security-review` | the change touches keys, providers, exports or workflows |
| Whoever builds the fix (section 4) | `frontend-design:frontend-design` * | a new page or a redesign |
| Whoever builds the fix (section 4) | `ecc-verification-loop` | code changed, before opening the PR |
| Writer (sections 3 and 5) | `layman` | the newspaper edition and the message to the owner |

\* From the owner's Claude account, not this repository: skip it if it is not available.
Scheduled cycles never wait for an answer. If a skill says to ask the owner, put the question in `waiting`
(`council-news.json`) and go on. If a skill says to start sub-agents, do so only if the owner asked for them.

## 3. Report
`docs/council/cycles/<YYYY-MM-DD-HHMM>-cycle.md` (≤ ~1,000 words): status, findings table with evidence, rulings,
and a **NEXT TASK PROMPT** (top 1–3 fixes with acceptance tests). Append dated lines to the roadmap register
(IN PROGRESS / IMPLEMENTED / VERIFIED / REJECTED / DEFERRED + reason). Correct earlier claims that turned out wrong.

**Newspaper edition (owner, 2026-12-27).** Every report also gets an entry at the top of `meetings` in
`frontend/src/data/council-news.json`, shown on `#/news`; `frontend/tests/news.test.ts` fails without it.
- `at` (UTC meeting time), `report` (path under `docs/council/`), `main` (true when something was changed, decided or
  settled; quiet meetings are false), `headline` (≤ 60 characters), `story` (≤ 60 words).
- `next`: the next decision as a question (`ask`), `who` takes it (`you` = owner, `council`, `engines`, or `check` when
  there is nothing to choose) and `when`.
- Write for the owner: plain English, no codes or jargon, nothing the report does not say. Never type money totals or
  settled bets as a list: the page reads them from the ledgers.
- `waiting`: decisions only the owner can take. Remove one as soon as it is answered.

## 4. Act
Branch `cycle/<date>-<HHMM>` off main → implement → tests that fail on the old code → the four gates in
`fil-guardrails` → PR → CI green → merge → dispatch `autopilot.yml` (`results,fixtures_odds`) → verify in production
(job logs, `job_runs`, live JSON, Playwright). If the verification reveals a bug, fix it in a follow-up PR the same cycle.

## 5. Message to the owner
Plain language, short: what the council found, what was fixed (PR links), what is still open, what is next.
If nothing important is found, say so and change nothing.
