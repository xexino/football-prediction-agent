# Test: the "trap game" idea (Italian Soccer Report), 22 Dec 2026

The owner asked us to test how the Italian Soccer Report (Drew) makes his picks.
- His method is "trap games": a favourite fails to win because it is distracted by a big match around it, or is
  riding high after a big win or a streak.
- Recent record: 5 of 5 named traps on 4–6 Dec, 0 of 2 on Sunday, and 7 of 10 on Matchday 16.

## Pre-registration (written before any outcome was computed)
- **Leagues:** ENG1, ESP1, ITA1, GER1, FRA1, POR1, NED1, BEL1, TUR1, SCO1, GRE1, AUT1, SUI1, DEN1.
- **Period:** Aug 2023 – 21 Dec 2026.
- **Favourite:** the side with the higher win probability from de-vigged closing 1X2 odds (PS, else BFE, else Avg),
  if that probability is at least 0.45.
- **Flags:**
  - **H1, distraction (primary):** the favourite has a UCL/UEL/UECL match within 4 days before or after.
  - **H2, riding high (secondary):** the favourite won its previous league match by 3+ goals, or its last 4.
  - **H3:** H1 or H2.
- **Effect:** the mean of (won − market probability) for trap favourites, minus the same for other favourites.
- **CI:** 95 % week-clustered bootstrap (2,000 draws).
- **Support** requires the H1 CI to lie entirely below 0.

**Mapping note:** European team records are matched to league teams by name. Before the final run, Inter Turku and
Inter Club d'Escaldes were removed (they had been mis-mapped to Inter), and Atlético, Barcelona, Olympiacos,
Copenhagen and Union SG were added. This was data cleaning only; the rules did not change.

## Results (9,212 favourites)

| Flag | Trap n | Won | Market expected | Other n | Won | Expected | Effect | 95 % CI |
|---|---|---|---|---|---|---|---|---|
| H1 distraction | 1,002 | 66.5 % | 66.0 % | 8,210 | 60.5 % | 59.2 % | −0.9 pp | [−4.2, +2.0] |
| H2 riding high | 1,789 | 67.0 % | 64.6 % | 7,423 | 59.8 % | 58.8 % | +1.4 pp | [−1.1, +3.9] |
| H3 either | 2,473 | 66.3 % | 64.6 % | 6,739 | 59.3 % | 58.2 % | +0.6 pp | [−1.6, +2.9] |
| H1, Serie A only | 139 | 66.2 % | 63.4 % | 691 | 61.1 % | 58.4 % | +0.2 pp | [−7.4, +7.8] |

## Ruling: REJECTED (no change to models or bets)
- Favourites with a European match nearby won exactly as often as the closing market expected.
- Favourites "riding high" did slightly better than expected, the opposite of the trap claim.
- The market already prices these situations.
- Drew's hot streak (about 17 calls) is consistent with chance plus selection: we notice the viral weeks.

**Limitations:**
- UEL/UECL dates are only in the database for 2026.
- Domestic cups are missing.
- Derbies and line-up news were not tested; there is no free data source for them.

Script: `scripts/research/trap_game_test.py` (read-only).
