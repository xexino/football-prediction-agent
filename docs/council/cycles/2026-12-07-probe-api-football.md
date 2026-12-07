# 7 Dec 2026: API-Football free-plan probe (owner: "start test")

Run in GitHub Actions on the working branch, with the `API_FOOTBALL_KEY` repository secret. The key was never
printed. 9 of 100 daily requests were used.

| Check | Result |
|---|---|
| Key / plan | Valid, plan **Free**, active, limit 100 requests/day |
| Secret format | The stored secret has extra whitespace or a newline around the key; the probe strips it. Re-save it clean. |
| Botola Pro | League id 200; Raja Casablanca team id 976 |
| Seasons open to the free plan | **2022–2024 only.** 2025 and 2026 return "Free plans do not have access to this season". |
| Coverage flag "fixture player stats" | Botola 2023 only (2024: no, 2025: no, 2026: no) |
| Actual per-player rows | Raja 2023 Botola match (Oujda 0-3 Raja, 14 Jun 2024): **0**. Cup match (Raja 2-1 FAR, 1 Jul 2024): **0** |

## Conclusion
The free API-Football plan gives **no usable per-player match data** for Raja or Botola Pro: no current season,
and empty player rows even for the one old season flagged as covered. Nothing was built. Spending money or opening
a new account requires the owner's approval (guardrails).

## Options for the owner
1. A paid API-Football plan unlocks current seasons. Botola player rows would still need to be verified on one
   match before relying on them, because the coverage flag is already "no" for 2024–2026.
2. Use the free plan for the leagues where it does carry player stats (2022–2024 seasons only). This is history,
   not live data.
3. Stop here; the scouting repo keeps API-Football as UNVERIFIED.

`scripts/probe_api_football.py` is kept for re-running the check later.

## Follow-up (owner: "check if it gives details for other leagues that will help our engine be more precise")
About 27 more requests (about 36 of 100 used today). Scripts: `scripts/probe_api_football_leagues.py`,
`scripts/probe_api_football_current.py`.

**What the free plan does open:** queries **by date**, but only within a rolling window of yesterday, today and
tomorrow ("try from 2026-12-06 to 2026-12-08"). Asking by season (2025, 2026) or by "last N" is blocked, and so is
any older date.

| Within that window | Result |
|---|---|
| Fixtures by date | 842 fixtures on 6 Dec |
| Team match stats per fixture | Yes, **including xG**. Everton–Fulham: xG 2.49–1.84, shots 20–15, on target 6–6, corners 11–5, fouls 5–12, cards. Sarpsborg–Brann (NOR1): xG 1.83–1.37, shots 17–10. |
| Player stats per fixture | Yes: Everton–Fulham gave 40 player rows (minutes, rating, shots, passes, key passes, tackles, duels, dribbles, fouls, cards, saves). |
| Injuries by date | 319 rows on 6 Dec |
| Odds by date | Returned (paginated, 10 rows per page) |
| Botola / CAF | No finished match in the window; untested. Coverage flags for Botola 2026: events, lineups and team stats yes, player stats no. |

Coverage flags (2026) for competitions that have **no match stats today** (Engine B uses only football-data.co.uk
stats): team stats are flagged for Egypt, South Africa, CAF CL and CC, Brazil A and B, Argentina, Mexico, MLS, J1,
Norway, Sweden, Denmark, Austria, Switzerland, Poland, UCL and UEL. Tunisia has none. Injuries are flagged for many
of them.

**What it means for the engines:** Engine B's features (shots, shots on target, corners, fouls, cards) could be
extended to about 17 more competitions, and xG could be added for every league. There is no history to backfill, so
the data builds up only from the day a collector starts. At about 95 fixture-stat calls per day, weekends will need
priority ordering. Under the guardrails, a model change still needs a walk-forward ΔLL CI entirely below 0, which
realistically means two to three months of collected data first. Betting rules are not affected.

**Proposal (awaiting the owner's go):** a daily job pulls yesterday's finished fixtures in our competitions with team
stats and xG (and player stats for Raja when covered), plus injuries, into new tables. It records data only, with no
model change, until the evidence bar is met. It needs the `API_FOOTBALL_KEY` secret, re-saved without the trailing
whitespace.

## Build (owner: "yes build the daily collector")
`backend/fil/apif_collect.py` is a `apif_collect` step in the `daily` job (05:10 UTC) and in `results` (every 3 h,
catch-up). It runs only between 03:00 and 11:00 UTC and does each part once per day:
1. Lists yesterday's finished fixtures in our competitions (1 request).
2. Lists today's injuries (1 request).
3. Fetches team statistics per fixture: shots, on target, inside the box, corners, fouls, offsides, cards,
   possession, passes, saves, xG.
4. Fetches per-player statistics for Botola Pro, the CAF CL and CC, and AFCON (scouting).

- **Order:** scouting competitions first, then competitions with no match stats today, then the rest, each by
  catalogue priority.
- **Budget:** at most 55 requests/day, always leaving 45 untouched. Engine B live polling (11:00-23:00 UTC, one
  request per poll) now skips its optional statistics calls once fewer than 40 requests remain.
- **Expiry:** work that slips outside the free window is marked `expired`; it can never be fetched.
- **Tables:** `apif_days`, `apif_fixtures` (linked to our fixture only when unambiguous; never creates fixtures,
  teams or aliases), `apif_team_stats`, `apif_player_stats`, `apif_injuries`.
- **Data only:** no engine reads these tables. Betting rules are untouched.
- **Known limit:** busy weekends exceed 55 fixtures, so lower-ranked competitions stay partial on those days.
