"""Usual formation of the clubs on the "Place a bet" page (owner request 2026-12-25), from their starting11.com pages.

DISPLAY ONLY, like injuries.py: no model and no bet uses it. It is the shape a club used most in its recent matches, not
the line-up of the coming one; free confirmed line-ups are not available (TheSportsDB's free key returns 5 of 22 names).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from .db import Competition, Fixture, InjuryClub, TeamShape, log, session_scope
from .play import AHEAD, COMPS
from .providers.base import ProviderError
from .providers.starting11 import Starting11
from .timeutil import utcnow

REFRESH = timedelta(days=3)
PER_RUN = 12  # about a minute at one page per 5 s; the next run continues


def due(s, now: datetime) -> list[tuple[int, str]]:
    """(team id, page slug) of clubs that play soon and were not read lately, next kick-off first."""
    cids = select(Competition.id).where(Competition.code.in_(COMPS))
    fx = s.scalars(select(Fixture).where(Fixture.competition_id.in_(cids), Fixture.kickoff_utc > now,
                                         Fixture.kickoff_utc < now + AHEAD).order_by(Fixture.kickoff_utc)).all()
    teams = list(dict.fromkeys(t for f in fx for t in (f.home_team_id, f.away_team_id)))
    recent = set(s.scalars(select(TeamShape.team_id).where(TeamShape.retrieved_at > now - REFRESH)))
    slugs = dict(s.execute(select(InjuryClub.team_id, InjuryClub.team_slug).where(  # club names were matched there
        InjuryClub.comp_code.in_(COMPS), InjuryClub.team_id.is_not(None)).order_by(InjuryClub.id)).all())
    return [(t, slugs[t]) for t in teams if t in slugs and t not in recent]


def collect(now: datetime | None = None, client: Starting11 | None = None) -> dict:
    now = now or utcnow()
    with session_scope() as s:
        todo = due(s, now)
    if not todo:
        return {"skipped": "all formations are recent"}
    p = client or Starting11()
    p.register()
    if p.circuit_open():
        return {"skipped": "circuit open"}
    batch, errors, stored = todo[:PER_RUN], [], 0
    try:
        p.check_robots([f"/{slug}" for _, slug in batch])
    except ProviderError as exc:
        p.mark_error(str(exc), requests=1)
        return {"stored": 0, "left": len(todo), "errors": [str(exc)]}
    for tid, slug in batch:
        try:
            r, url = p.shape(slug)
        except ProviderError as exc:
            errors.append(f"{slug}: {exc}")
            continue
        with session_scope() as s:
            s.add(TeamShape(source=p.key, report_date=now.strftime("%Y-%m-%d"), team_id=tid, source_url=url, retrieved_at=now, **r))
        stored += 1
    if errors:
        log("WARNING", "shapes", "; ".join(errors)[:900])
    if stored:  # one odd club page is not a source failure
        p.mark_success(records=stored, requests=len(batch) + 1)
    else:
        p.mark_error("; ".join(errors), requests=len(batch) + 1)
    return {"stored": stored, "left": len(todo) - stored, "errors": errors}
