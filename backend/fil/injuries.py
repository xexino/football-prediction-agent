"""Daily injury / suspension counts per club (owner request 2026-12-25: free sources that allow automated reading).

DATA AND DISPLAY ONLY: nothing here feeds Engine A, Engine B or a bet. A model may use it only after a pre-registered
walk-forward test passes the evidence bar (fil-guardrails); that needs months of this history first.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from .db import Competition, Fixture, InjuryClub, InjuryDay, Team, TeamAlias, log, session_scope
from .providers.base import ProviderError
from .providers.starting11 import LEAGUES, Starting11
from .teamnames import normalize
from .timeutil import iso, utcnow

SOURCE = Starting11.key
MAX_AGE = timedelta(days=3)  # an older report says nothing useful about the next match
# source names that no stored alias or word match resolves -> our team name
NAMES = {"Başakşehir": "Buyuksehyr", "Amed": "Amedspor", "Peterborough": "Peterboro", "Sheffield Wednesday": "Sheffield Weds",
         "Stade Brestois 29": "Brest"}


def _teams(s, comp_code: str, now: datetime) -> tuple[dict[str, int], dict[str, set[int]]]:
    """(our exact name -> id, normalised name or alias -> ids), only clubs with a fixture in this competition lately."""
    cid = s.scalar(select(Competition.id).where(Competition.code == comp_code))
    rows = s.execute(select(Fixture.home_team_id, Fixture.away_team_id).where(
        Fixture.competition_id == cid, Fixture.kickoff_utc > now - timedelta(days=150),
        Fixture.kickoff_utc < now + timedelta(days=60))).all()
    ids = {i for r in rows for i in r}
    exact: dict[str, int] = {}
    out: dict[str, set[int]] = {}
    for tid, name in s.execute(select(Team.id, Team.name).where(Team.id.in_(ids))):
        exact[name.casefold()] = tid
        out.setdefault(normalize(name), set()).add(tid)
    for tid, alias in s.execute(select(TeamAlias.team_id, TeamAlias.alias_norm).where(TeamAlias.team_id.in_(ids))):
        out.setdefault(alias, set()).add(tid)
    return exact, out


def match_team(name: str, known: tuple[dict[str, int], dict[str, set[int]]]) -> int | None:
    """Our exact name first ("Paris FC" while the alias "paris" also means PSG), then a normalised name or alias, then a
    unique whole-word match. Never guesses, never creates an alias."""
    exact, teams = known
    name = NAMES.get(name, name)
    if name.casefold() in exact:
        return exact[name.casefold()]
    n = normalize(name)
    if len(teams.get(n, ())) == 1:
        return next(iter(teams[n]))
    words = set(n.split())
    hits = {i for k, ids in teams.items() for i in ids if words and k and (words <= set(k.split()) or set(k.split()) <= words)}
    return next(iter(hits)) if len(hits) == 1 else None


def collect(now: datetime | None = None, client: Starting11 | None = None) -> dict:
    """Once per UTC day and league; a later run only retries leagues that failed."""
    now = now or utcnow()
    day = now.strftime("%Y-%m-%d")
    with session_scope() as s:
        done = set(s.scalars(select(InjuryDay.comp_code).where(InjuryDay.source == SOURCE, InjuryDay.report_date == day)))
    todo = [c for c in LEAGUES if c not in done]
    if not todo:
        return {"skipped": "already collected today"}
    p = client or Starting11()
    p.register()
    if p.circuit_open():
        return {"skipped": "circuit open"}
    out = {"leagues": 0, "empty": [], "players": 0, "clubs": 0, "unmatched": [], "errors": []}
    try:
        p.check_robots()
    except ProviderError as exc:
        p.mark_error(str(exc), requests=1)
        return out | {"errors": [str(exc)]}
    for code in todo:
        try:
            clubs, url = p.league(code)
        except ProviderError as exc:
            out["errors"].append(f"{code}: {exc}")
            continue
        players = sum(c["out"] + c["doubtful"] + c["suspended"] for c in clubs)
        with session_scope() as s:
            teams = _teams(s, code, now) if clubs else ({}, {})
            s.add(InjuryDay(source=SOURCE, report_date=day, comp_code=code, status="reported" if clubs else "empty",
                            players=players, clubs=len(clubs), source_url=url, retrieved_at=now))
            for c in clubs:
                tid = match_team(c["name"], teams)
                if tid is None:
                    out["unmatched"].append(f"{code}: {c['name']}")
                s.add(InjuryClub(source=SOURCE, report_date=day, comp_code=code, team_id=tid, team_name=c["name"],
                                 team_slug=c["slug"], out=c["out"], doubtful=c["doubtful"], suspended=c["suspended"],
                                 positions=c["positions"], reasons=c["reasons"],
                                 source_url=f"{p.base_url}/{c['slug']}/injuries", retrieved_at=now))
        out["leagues"] += 1
        out["players"] += players
        out["clubs"] += len(clubs)
        if not clubs:
            out["empty"].append(code)
    if out["unmatched"]:
        log("WARNING", "injuries", f"clubs without a match in our data: {'; '.join(out['unmatched'])}")
    if out["errors"]:
        p.mark_error("; ".join(out["errors"]), requests=len(todo) + 1)
    else:
        p.mark_success(records=out["clubs"], requests=len(todo) + 1)
    return out


def availability(s, fixture: Fixture, comp_code: str, now: datetime | None = None) -> dict | None:
    """Latest report made BEFORE kick-off (and at most 3 days old) for both clubs; None when there is none."""
    ref = min(now or utcnow(), fixture.kickoff_utc)
    day = s.scalars(select(InjuryDay).where(InjuryDay.comp_code == comp_code, InjuryDay.retrieved_at <= ref,
                                           InjuryDay.retrieved_at >= ref - MAX_AGE)
                    .order_by(InjuryDay.retrieved_at.desc())).first()
    if day is None:
        return None
    out = {"source": day.source, "source_url": day.source_url, "retrieved_at": iso(day.retrieved_at), "status": day.status,
           "home": None, "away": None}
    if day.status != "reported":
        return out
    for side, tid in (("home", fixture.home_team_id), ("away", fixture.away_team_id)):
        r = s.scalars(select(InjuryClub).where(InjuryClub.source == day.source, InjuryClub.report_date == day.report_date,
                                               InjuryClub.comp_code == comp_code, InjuryClub.team_id == tid)).first()
        if r is not None:  # a club missing from the page stays None: "not listed", never "everybody fit"
            out[side] = {"out": r.out, "doubtful": r.doubtful, "suspended": r.suspended, "positions": r.positions,
                         "reasons": r.reasons, "source_url": r.source_url}
    return out
