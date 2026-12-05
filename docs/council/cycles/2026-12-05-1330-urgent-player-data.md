# AI Product Council — URGENT meeting 2026-12-05 13:30 UTC: player data for every match

**Called by the owner.** Request: for every match, the data of every player (what he did and did not do), at the depth
of Transfermarkt / SofaScore, to feed the Raja scouting project (`xexino/football-scouting`, "Raja Scout Intelligence").

## Findings
| Source | Per-player per-match data | Botola Pro | Licence / rules | Ruling |
|---|---|---|---|---|
| Transfermarkt, SofaScore, FBref, WhoScored, FotMob, Flashscore | full | yes | terms forbid scraping; `fil-guardrails` and the scouting repo's own `DATA_LICENSING_REGISTER.md` mark them **EXCLUDED** | **REJECTED** |
| TheSportsDB free key `123` (tested today) | `lookuptimeline`: goals, assists, cards, subs per player (Chelsea–Liverpool 5 Dec: yes); `lookuplineup` / `lookupeventstats`: null for current matches | **no** (Moroccan Championship id 4520 and Botola 2 id 4657: lineup and timeline null) | display & monetise allowed, no scraping | usable for European leagues, basic events only |
| API-Football (api-sports.io) free plan | `/fixtures/players`: minutes, position, rating, shots, goals, assists, passes, key passes, accuracy, tackles, blocks, interceptions, duels, dribbles, fouls, cards, penalties, saves; `/fixtures/lineups`, `/fixtures/events` | listed (league coverage to be tested) | free plan: 100 requests/day, all endpoints; **season range on free plan unverified**; terms UNVERIFIED (Cloudflare) | **ADOPTED for testing** — owner decision |
| StatsBomb open data | full event data | historical selected competitions only | non-commercial: research only, never in customer data | methodology only |
| Wyscout / Sportmonks / Opta | full | yes | paid contract | not now |

## Owner decision (2026-12-05, in this session)
"API-Football free (Recommended)": the owner registers a **free** API-Football account and stores the key as the GitHub
Actions secret `API_FOOTBALL_KEY`. This is the owner-approved exception to "no new external accounts" for this source
only. Free plan only — no paid upgrade without a new owner decision.

## Rules for the build
- Secret handling exactly as `FOOTBALL_DATA_ORG_KEY`: env var only, never logged/printed/exported/committed; header
  `x-apisports-key` redacted from debug logs; never in dashboard JSON or the frontend.
- Budget: ≤ 100 requests/day, hard counter in the provider (stop at 90, keep 10 for retries); respect 429.
- Internal / testing use until API-Football's terms are read and archived in the scouting repo's licensing register
  (that repo is a SaaS: customer use needs `VERIFIED-COMMERCIAL-OK`).
- Player-data rules from the scouting repo: whitelist fields only, record source + date for every field, minors
  minimal. Separate tables; Engine A/B models and betting are not touched (frozen).

## NEXT TASK PROMPT
1. **Probe (first run with the key):** status endpoint (quota), `/leagues?country=Morocco` (Botola Pro id + seasons
   flagged `coverage.fixtures.statistics_players`), one finished Raja Casablanca match `/fixtures/players`. Acceptance:
   a report stating whether the current Botola season has player stats on the free plan.
2. **If yes:** provider `api_football.py` + tables `player_match_stats` (fixture, player, team, minutes, position,
   rating, shots, goals, assists, passes, key passes, tackles, interceptions, duels, dribbles, fouls, cards, saves,
   source, retrieved_at); daily job: finished matches of Botola Pro first (Raja first), then followed leagues while
   budget remains; JSON/CSV export in the scouting repo's import format. Tests with recorded fixtures, no network.
3. **If no (free plan lacks current seasons):** report back to the owner with the exact limitation before any spend.
