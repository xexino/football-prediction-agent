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
