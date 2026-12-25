# 2026-12-25 — can the models use suspensions? (owner request, pre-registered test)

**Question:** does Engine B predict better when it knows that a team had a player sent off in its previous match (and so
normally plays the next one without that player)?

## Rules, written and committed before the test was run
- **Data:** the 22 leagues whose football-data.co.uk files carry red cards; seasons 2023/24 to 24 December 2026.
- **Signal:** `ban = 1` when the team had at least one red card in its previous match of the same league and season,
  played at most 30 days earlier. Known before kick-off, so there is no leakage.
- **Baseline:** Engine B's goal model, walk-forward, refit every 14 days on earlier matches only.
- **Candidate:** expected goals of a team × exp(a·own ban + b·opponent ban). `a` and `b` are fitted once by maximum
  likelihood on the baseline's walk-forward predictions of 1 Aug 2024 – 31 Jul 2025, then frozen.
- **Holdout:** 1 Aug 2025 – 24 Dec 2026, identical matches for both.
- **Decision:** adopt only if the change in 1X2 log loss has a week-clustered 95 % interval entirely below 0
  (4,000 bootstrap draws). One candidate, one look.
- **Described, not decisive:** the same on matches with a ban on exactly one side, and whether the closing market
  already prices the ban.

## Result (run once, after the rules above were committed in `5e2bbdb`): REJECTED
`scripts/research/suspension_test.py`, 7,517 development and 10,856 holdout matches.

| Measure | Result |
|---|---|
| Goals of the team with the ban | × 0.994 (coefficient −0.006, standard error 0.016) |
| Goals against that team | × 1.011 (coefficient +0.010, standard error 0.026) |
| **Change in 1X2 log loss, all holdout matches** | **+0.000057, 95 % interval [−0.000030, +0.000144]** (no improvement) |
| Same, ban on exactly one side (n = 1,664) | +0.00036 [−0.00020, +0.00091] |
| Wins of the team with the ban minus Engine B's expectation (n = 2,835) | +0.3 points [−1.6, +2.1] |
| Same against the closing market | +1.0 points [−0.8, +2.8] |

One suspended player does not measurably change results on average, so the models stay as they are.
**Limits:** the signal does not know who was sent off or how good the player is, misses bans from yellow-card totals, and
some bans are served in cup matches.

## Injuries: rules for the forward test, fixed today
No free source we may use has past injury lists, so this test needs the daily history that started on 25 December 2026.
- **Signal:** players out + suspended in the last report before kick-off, minus the same club's average over its earlier
  reports (this removes long-term absentees and loans that stay on the list). At least 14 earlier reports.
- **Candidate:** same form as above (own and opponent signal), coefficients refitted every 14 days on earlier matches
  only, first prediction after 400 matches.
- **Decision:** same adoption bar, one look, at 1,400 eligible matches or at the end of the 2026/27 season, whichever
  comes first. The database already lists about 1,460 remaining matches in the eight leagues with data and fixtures.
- **What it can detect:** about 1,400 matches give a standard error near 1.6 % of goals per typical swing in absences,
  so only a fairly large effect (about 4–5 %) would show this season.
