# 2026-12-25 — free injury data collector (owner request)

**Request:** find out why injury data is thin and add a free source that permits automated reading.

**Why it was thin:** API-Football was the only injury source and has been suspended since about 8 December. It left 148
rows from one day, none of them for POR1, SCO1 or TUR1.

## Sources checked (rules read on 2026-12-25)
| Source | Verdict |
|---|---|
| starting11.com | **Used.** robots.txt allows `/injuries/` and declares `search=yes, ai-input=yes, ai-train=yes`; terms do not ban automated reading, but do forbid distributing the content |
| soccernews.com | Rejected: its policy says the data may not be scraped |
| sportsgambler.com | Rejected: its terms ban bots and scrapers |
| SofaScore, Flashscore, Transfermarkt (and datasets copied from it) | Rejected: terms forbid scraping |

## What was added
- `providers/starting11.py`, `injuries.py`: 13 league pages once a day, 5 s apart, robots.txt re-read on every run.
- Tables `injury_days`, `injury_clubs`: **counts per club** (out / doubtful / suspended, positions, reasons). No player
  names, because this database is public and the source forbids distributing its content; its page is linked instead.
- Each page prints its own totals. If the parsed counts differ, the page is rejected and logged, never stored.
- Match page: "Injuries and suspensions" card. Only reports made before kick-off, at most 3 days old.
- **Display only.** Neither engine and no bet uses it. A model may use it only after a pre-registered walk-forward test.

## First read (25 December, database copy)
1,049 players at 180 clubs, all clubs matched to ours. TUR1: 82 players at 18 clubs.
**Empty at the source: POR1, SCO1, ENG4, BEL1.** Two of the three betting leagues therefore have no injury data yet; the
page says so and never presents it as "everybody fit".

## Limits
- "Out" can include players listed as inactive or on loan, so counts overstate injuries.
- History starts today; months are needed before any model test.
- For open bets in POR1 and SCO1, council cycles check team news by web search and record it.
