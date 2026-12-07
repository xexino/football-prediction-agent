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
