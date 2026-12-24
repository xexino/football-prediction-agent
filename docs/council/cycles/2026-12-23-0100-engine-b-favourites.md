# Owner decision and council: Engine B becomes the "sure-favourite" engine (23 Dec 2026)

> **Correction (24 Dec 2026):** the +3.0 % below came from a script that did not match the live rule: it had no 1.15
> odds floor, another reference-bookmaker order and another way of removing the margin. With the engine's own code the
> result is **+2.2 %, 95 % CI [−2.0, +6.4], 462 bets, 81.4 % won**. See `2026-12-24-1850-cycle.md`.

## The owner, in their own words
- "reduce guardrails for one engine for betting even for low margin if we are so sure of a game result bet"
- Then: "I take responsibility, take whatever it should be done … I want to see profits"
- Then: "go with it."

## Evidence shown to the council
- **Method:** backtest of backing the 1X2 favourite at Bet365 closing prices. "Sure" means de-vigged closing
  probability from Pinnacle, Betfair or the average. Period: Aug 2023 – Dec 2026. Confidence intervals are
  week-clustered bootstraps.

| Set | Bets | Won | Avg odds | ROI | 95 % CI |
|---|---|---|---|---|---|
| 14 leagues, favourite ≥ 60 % | 3,649 | 73.7 % | 1.36 | −1.0 % | [−3.0, +1.0] |
| 14 leagues, favourite ≥ 70 % | 1,846 | 80.9 % | 1.24 | +0.2 % | [−2.1, +2.4] |
| POR1/SCO1/TUR1, favourite ≥ 60 % | 915 | 77.5 % | 1.32 | +1.1 % | [−2.5, +4.7] |
| **POR1/SCO1/TUR1, favourite ≥ 70 %** | **547** | **84.6 %** | **1.22** | **+3.0 %** | **[−0.6, +6.4]** |

## Council
- **Models:** "sure" is not "profitable". Favourites pay about 1.22, so one loss erases 4–5 wins. Across 14 leagues the
  result is flat. Only the three chosen leagues show a positive result, and it is not yet significant.
- **Betting:** this is the best-supported strategy found so far, at roughly 13 bets a month in season.
  - Accept it on ONE engine only.
  - Keep flat €10 stakes; no stake increase "for more gain" (that turns a +3 % edge into ruin risk).
- **Skeptic:**
  - The CI includes 0.
  - Add a hard stop (−€60 settled on these bets) and a review point (50 bets).
  - Keep Engine A strict so the two can be compared.
- **Ops:** implement inside Engine B's candidate step so the league list, data checks and odds-sanity checks still
  apply. Record each bet with the reason "sure favourite: …".

## Implemented (Engine B only)
- **Strategy:** `RiskB.strategy = "favourite"`. Engine B backs the favourite when the de-vigged market gives it
  ≥ 70 %, the model gives it ≥ 65 %, and the odds are ≥ 1.15.
- **Removed:** the minimum-edge rule, for Engine B only.
- **Kept:**
  - POR1/SCO1/TUR1 only.
  - Data quality ≥ 60 and confidence ≥ 50.
  - Reference and bookmaker sanity checks.
  - Flat €10 stake, at most one favourite bet per match, the daily exposure cap.
- **Stop-loss:** no new favourite bets once their settled P&L reaches −€60.
- **Unchanged:**
  - The previous O/U 2.5 value rules remain available as `strategy="value"`, and Engine B's walk-forward validation
    still measures those, so its history stays comparable.
  - Engine A is unchanged.
  - Past records are untouched.

## Monitoring (council, each cycle)
- Favourite bets placed, won and lost, and P&L.
- Distance to the stop-loss.
- At 50 bets: compare with the backtest (+3 %, 84.6 % won) and report to the owner.
