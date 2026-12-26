"""Data for the owner's own virtual bets on the Premier League and La Liga (owner request 2026-12-25).

Read-only: the owner's bets are kept in the owner's browser and never enter the engines' ledgers. A result appears here
only when the engines' own bets could settle on it (`result_settleable`), so human and engine bets follow one rule.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import select

from .betting import POSTPONE_VOID_HOURS
from .db import Competition, EBPrediction, Fixture, OddsObservation, Prediction, Team, TeamShape
from .engine_b.betting import RISK
from .ingest import result_settleable
from .injuries import availability
from .providers.footballdata_uk import BOOKMAKER_LABELS
from .timeutil import iso

COMPS = ("ENG1", "ESP1")
AHEAD = timedelta(days=9)
SINCE = datetime(2026, 12, 25)  # the day this page started: no human bet is older
START, STAKE = 500.0, 10.0      # same virtual capital and flat stake as the engines


def _prices(snaps: dict) -> dict | None:
    """The price an engine would have to take: the first of its bookmakers that offers the whole market."""
    out = {}
    for cols, names in ((("home", "draw", "away"), ("home", "draw", "away")), (("over25", "under25"), ("over", "under"))):
        o = next((snaps[b] for b in RISK.bet_books if b in snaps and all(getattr(snaps[b], c) for c in cols)), None)
        if o is not None:
            out |= {n: getattr(o, c) for c, n in zip(cols, names)}
            out.setdefault("bookmaker", BOOKMAKER_LABELS.get(o.bookmaker, o.bookmaker))
            out.setdefault("at", iso(o.retrieved_at))
    return out or None


def _season(rows: list[tuple[int, int]]) -> dict:
    """Points, last five results (oldest first) and goals per match from (scored, conceded), oldest first."""
    n = len(rows)
    letter = ["W" if a > b else "D" if a == b else "L" for a, b in rows]
    return {"played": n, "points": 3 * letter.count("W") + letter.count("D"), "last5": "".join(letter[-5:]),
            "scored": round(sum(a for a, _ in rows) / n, 1) if n else None,
            "conceded": round(sum(b for _, b in rows) / n, 1) if n else None}


def _engine(x12: dict, over: float, goals) -> dict:
    return {k: round(float(x12[k]), 3) for k in ("home", "draw", "away")} | {
        "over": round(float(over), 3), "goals": [round(float(g), 1) for g in goals]}


def payload(s, now: datetime) -> dict:
    comps = {c.id: c for c in s.scalars(select(Competition).where(Competition.code.in_(COMPS)))}
    names = dict(s.execute(select(Team.id, Team.name)).all())
    season = datetime(now.year if now.month >= 7 else now.year - 1, 7, 1)
    fixtures = s.scalars(select(Fixture).where(Fixture.competition_id.in_(comps), Fixture.kickoff_utc >= min(season, SINCE))
                         .order_by(Fixture.kickoff_utc, Fixture.id)).all()
    played = defaultdict(list)
    for f in fixtures:
        if f.kickoff_utc >= season and f.status == "finished" and f.home_goals is not None:
            played[f.home_team_id].append((f.home_goals, f.away_goals))
            played[f.away_team_id].append((f.away_goals, f.home_goals))
    shapes = {r.team_id: r for r in s.scalars(select(TeamShape).order_by(TeamShape.retrieved_at))}  # latest wins
    matches = []
    for f in (f for f in fixtures if now < f.kickoff_utc < now + AHEAD and f.status in ("scheduled", "unknown")):
        a = s.scalars(select(Prediction).where(Prediction.fixture_id == f.id).order_by(Prediction.revision.desc())).first()
        b = s.scalars(select(EBPrediction).where(EBPrediction.fixture_id == f.id).order_by(EBPrediction.revision.desc())).first()
        snaps = {o.bookmaker: o for o in s.scalars(select(OddsObservation).where(
            OddsObservation.fixture_id == f.id, OddsObservation.kind == "pre_match").order_by(OddsObservation.retrieved_at))}
        missing = availability(s, f, comps[f.competition_id].code, now) or {}
        teams = {}
        for side, tid in (("home", f.home_team_id), ("away", f.away_team_id)):
            sh, out = shapes.get(tid), missing.get(side)
            teams[side] = _season(played[tid]) | {
                "shape": sh and {"shape": sh.shape, "used": sh.used, "of": sh.of_last, "url": sh.source_url},
                "missing": out and {k: out[k] for k in ("out", "doubtful", "suspended", "source_url")}}
        matches.append({
            "id": f.id, "league": comps[f.competition_id].code, "home": names[f.home_team_id], "away": names[f.away_team_id],
            "kickoff_utc": iso(f.kickoff_utc), "teams": teams, "prices": _prices(snaps),
            "a": a and _engine(a.probs["1X2"], a.probs["OU25"]["over"], (a.exp_home_goals, a.exp_away_goals)),
            "b": b and _engine(b.markets["1X2"], b.markets["OU25"]["over"],
                               (b.markets["EXPECTED_GOALS"]["home"], b.markets["EXPECTED_GOALS"]["away"]))})
    return {
        "generated_at": iso(now), "start": START, "stake": STAKE, "void_hours": POSTPONE_VOID_HOURS,
        "leagues": [{"code": k, "name": next((c.name for c in comps.values() if c.code == k), k)} for k in COMPS],
        "matches": matches,
        # every match since the page exists, however far it was moved:
        # [home, away, kick-off, status, settled score, reported score (shown while it waits for confirmation)]
        "fixtures": {f.id: [names[f.home_team_id], names[f.away_team_id], iso(f.kickoff_utc), f.status,
                            f"{f.home_goals}-{f.away_goals}" if result_settleable(s, f, now)[0] else None,
                            f"{f.home_goals}-{f.away_goals}" if f.status == "finished" and f.home_goals is not None else None]
                     for f in fixtures if f.kickoff_utc >= SINCE}}
