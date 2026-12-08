"""API-Football daily collector (owner request 2026-12-07: "yes build the daily collector").

What the free plan allows (probe 2026-12-07, docs/council/cycles/2026-12-07-probe-api-football.md):
queries by DATE only, and only for yesterday / today / tomorrow; nothing older can ever be backfilled.
So each day, once:
  1. list yesterday's finished fixtures (1 request) and keep those of our competitions;
  2. fetch team match statistics (shots, on target, corners, fouls, cards, possession, passes, xG) per fixture;
  3. for the scouting competitions (Botola Pro, CAF, AFCON) also per-player statistics (Raja scouting project);
  4. today's injury / unavailability list (1 request).

Budget: 100 requests/day shared with Engine B's live polling (11:00-23:00 UTC). The collector only runs between
03:00 and 11:00 UTC (quota resets at 00:00 UTC), spends at most MAX_CALLS_PER_DAY, and always leaves
LIVE_RESERVE requests untouched. `/status` does not count against the quota.

DATA ONLY: nothing here feeds Engine A or Engine B. A model may use it only after a pre-registered walk-forward
test passes the evidence bar (fil-guardrails). Betting rules are untouched.

The key is read from settings (API_FOOTBALL_KEY env var, stripped) and sent only as a header; it is never logged.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .catalog import APIF_LEAGUE, BY_CODE
from .config import settings
from .db import (
    ApifDay,
    ApifFixture,
    ApifInjury,
    ApifPlayerStats,
    ApifTeamStats,
    Competition,
    Fixture,
    Team,
    TeamAlias,
    log,
    session_scope,
)
from .timeutil import to_utc_naive, utcnow

BASE = "https://v3.football.api-sports.io"
MAX_CALLS_PER_DAY = 55      # collector share of the 100/day free quota
LIVE_RESERVE = 45           # requests always left for Engine B live polling
RUN_HOURS = range(3, 11)    # UTC: after late matches finished, before live polling starts
MIN_INTERVAL_S = 6.5        # the free plan also allows only 10 requests per MINUTE (first run, 2026-12-08)
FINISHED = {"FT", "AET", "PEN"}
SCOUTING = ("MAR1", "CAFCL", "CAFCC", "AFCON")  # per-player statistics (Raja Scout Intelligence)


class QuotaStop(Exception):
    """Rate limit / daily quota reached: stop this run, keep pending work for the next one."""


class AccountBlocked(QuotaStop):
    """The provider refuses the account itself (e.g. 'Your account is suspended', 2026-12-08 14:47 UTC)."""


# Circuit breaker shared with Engine B live polling: after an account-level refusal no API-Football request is made
# for BLOCK_BACKOFF (then one attempt re-checks), so a suspended account is not hit every 20 minutes.
BLOCK_BACKOFF = timedelta(hours=24)
SOURCE_KEY = "api_football"


def blocked_until(now: datetime | None = None) -> datetime | None:
    """End of the current back-off, or None when calls are allowed. Stored in data_sources.quota_info (never
    rewritten by Provider.register, unlike `status`, which processes without the key reset)."""
    from .db import DataSource

    now = now or utcnow()
    with session_scope() as s:
        ds = s.scalar(select(DataSource).where(DataSource.key == SOURCE_KEY))
        at = ((ds.quota_info or {}).get("account_blocked") or {}).get("at") if ds is not None else None
    if not at:
        return None
    until = datetime.fromisoformat(at) + BLOCK_BACKOFF
    return until if until > now else None


def mark_blocked(message: str, now: datetime | None = None) -> None:
    from .db import DataSource
    from .security import redact

    now = now or utcnow()
    msg = redact(message)[:300]
    with session_scope() as s:
        ds = s.scalar(select(DataSource).where(DataSource.key == SOURCE_KEY))
        if ds is None:
            return
        ds.quota_info = {**(ds.quota_info or {}), "account_blocked": {"at": now.isoformat(), "reason": msg}}
        ds.status, ds.last_error_at, ds.last_error = "error", now, msg
    log("ERROR", "apif", f"API-Football refused the account; no requests until {now + BLOCK_BACKOFF:%Y-%m-%d %H:%M} UTC: {msg[:200]}")


def account_error(errs) -> str | None:
    """The provider's account-level refusal text ('access' / 'token'), if any."""
    if isinstance(errs, dict):
        for k in ("access", "token"):
            if errs.get(k):
                return f"{k}: {errs[k]}"
    return None


class Client:
    def __init__(self, get=None, min_interval: float | None = None, sleep=None, clock=None):
        import time

        self.calls = 0
        self._get = get or self._http
        # throttle real HTTP only (tests inject `get` and run unthrottled unless they ask otherwise)
        self.min_interval = (MIN_INTERVAL_S if get is None else 0.0) if min_interval is None else min_interval
        self._sleep, self._clock, self._last = sleep or time.sleep, clock or time.monotonic, None

    @staticmethod
    def _http(path: str, params: dict) -> tuple[int, dict]:
        import httpx

        with httpx.Client(timeout=30, headers={"x-apisports-key": settings.api_football_key}) as c:
            r = c.get(BASE + path, params=params)
        try:
            body = r.json()
        except ValueError:
            body = {}
        return r.status_code, body

    def get(self, path: str, params: dict | None = None, count: bool = True) -> dict:
        if count:
            self.calls += 1
        if self._last is not None and self.min_interval > 0:
            wait = self.min_interval - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self._last = self._clock()
        code, body = self._get(path, params or {})
        errs = body.get("errors") if isinstance(body, dict) else None
        acct = account_error(errs)
        if acct:
            raise AccountBlocked(f"API-Football account refused on {path}: {acct}")
        if code == 429 or (isinstance(errs, dict) and ("requests" in errs or "rateLimit" in errs)):
            raise QuotaStop(f"API-Football quota/rate limit on {path}")
        if code != 200:
            raise RuntimeError(f"API-Football HTTP {code} on {path}")
        if errs:
            raise RuntimeError(f"API-Football error on {path}: {str(errs)[:160]}")
        return body


def comp_rank(code: str) -> tuple:
    """Collection order: scouting competitions, then competitions with NO match stats today (football-data.co.uk
    main files carry stats; extra leagues and the rest do not), then the rest, each by catalogue priority."""
    c = BY_CODE.get(code, {})
    has_stats = "fd_uk" in c.get("sources", {})
    return (code not in SCOUTING, has_stats, c.get("priority", 9), code)


def _int(v):
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _num(v):
    if v is None:
        return None
    if isinstance(v, str):
        v = v.strip().rstrip("%")
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


TEAM_STAT = {"Total Shots": ("shots", _int), "Shots on Goal": ("sot", _int), "Shots insidebox": ("shots_inside", _int),
             "Corner Kicks": ("corners", _int), "Fouls": ("fouls", _int), "Offsides": ("offsides", _int),
             "Yellow Cards": ("yellow", _int), "Red Cards": ("red", _int), "Ball Possession": ("possession", _num),
             "Total passes": ("passes", _int), "Passes accurate": ("passes_accurate", _int),
             "Goalkeeper Saves": ("saves", _int), "expected_goals": ("xg", _num)}


def parse_team_stats(body: dict, home_id: int, away_id: int) -> list[dict]:
    """Rows for the two teams. A statistic the provider leaves null stays None (never zero)."""
    out = []
    for team in body.get("response") or []:
        tid = (team.get("team") or {}).get("id")
        side = "home" if tid == home_id else "away" if tid == away_id else None
        if side is None:
            continue
        raw = {i.get("type"): i.get("value") for i in team.get("statistics") or []}
        row = {"side": side, "team_apif_id": tid, "team_name": (team.get("team") or {}).get("name") or "", "raw": raw}
        for k, (col, conv) in TEAM_STAT.items():
            row[col] = conv(raw.get(k))
        out.append(row)
    return out if {r["side"] for r in out} == {"home", "away"} else []


def parse_player_stats(body: dict) -> list[dict]:
    out = []
    for team in body.get("response") or []:
        t = team.get("team") or {}
        for p in team.get("players") or []:
            pl, st = p.get("player") or {}, (p.get("statistics") or [{}])[0]
            if pl.get("id") is None:
                continue
            g = lambda a, b, st=st: (st.get(a) or {}).get(b)
            out.append(dict(
                team_apif_id=t.get("id"), team_name=t.get("name") or "", player_apif_id=pl["id"], player_name=pl.get("name") or "",
                position=g("games", "position"), minutes=_int(g("games", "minutes")), rating=_num(g("games", "rating")),
                substitute=g("games", "substitute"), goals=_int(g("goals", "total")), assists=_int(g("goals", "assists")),
                shots=_int(g("shots", "total")), shots_on=_int(g("shots", "on")), passes=_int(g("passes", "total")),
                key_passes=_int(g("passes", "key")), tackles=_int(g("tackles", "total")),
                interceptions=_int(g("tackles", "interceptions")), duels=_int(g("duels", "total")),
                duels_won=_int(g("duels", "won")), dribbles=_int(g("dribbles", "attempts")),
                dribbles_won=_int(g("dribbles", "success")), fouls_drawn=_int(g("fouls", "drawn")),
                fouls_committed=_int(g("fouls", "committed")), yellow=_int(g("cards", "yellow")),
                red=_int(g("cards", "red")), saves=_int(g("goals", "saves")), raw=st))
    return out


def _link(s, comp_code: str, date: str, home: str, away: str, apif_id: int) -> int | None:
    """Our fixture for this match, only when unambiguous. Never creates fixtures, teams or aliases."""
    from .collect import names_match
    from .teamnames import normalize

    hit = s.scalar(select(Fixture.id).where(func.json_extract(Fixture.external_ids, "$.api_football") == str(apif_id)))
    if hit:
        return hit
    comp = s.scalar(select(Competition.id).where(Competition.code == comp_code))
    if comp is None:
        return None
    cands = s.scalars(select(Fixture).where(Fixture.competition_id == comp, Fixture.match_date == date)).all()
    if not cands:
        return None
    tids = {t for f in cands for t in (f.home_team_id, f.away_team_id)}
    names: dict[int, set] = {t: set() for t in tids}
    for tid, n in s.execute(select(Team.id, Team.name).where(Team.id.in_(tids))):
        names[tid].add(normalize(n))
    for tid, a in s.execute(select(TeamAlias.team_id, TeamAlias.alias_norm).where(TeamAlias.team_id.in_(tids))):
        names[tid].add(a)
    hn, an = normalize(home), normalize(away)
    hits = [f.id for f in cands if any(names_match(hn, x) for x in names[f.home_team_id])
            and any(names_match(an, x) for x in names[f.away_team_id])]
    return hits[0] if len(hits) == 1 else None


def _list_day(s, cli: Client, date: str, now: datetime) -> int:
    body = cli.get("/fixtures", {"date": date})
    n = 0
    for it in body.get("response") or []:
        try:
            fx, lg, tm, gl = it["fixture"], it["league"], it["teams"], it.get("goals") or {}
            code = APIF_LEAGUE.get(lg.get("id"))
            short = (fx.get("status") or {}).get("short")
            if code is None or short not in FINISHED:
                continue
            kick = to_utc_naive(datetime.fromisoformat(fx["date"]))
            vals = dict(apif_fixture_id=fx["id"], comp_code=code, league_id=lg["id"], season=str(lg.get("season") or ""),
                        match_date=date, kickoff_utc=kick, status=short, home_name=tm["home"]["name"],
                        away_name=tm["away"]["name"], home_apif_id=tm["home"]["id"], away_apif_id=tm["away"]["id"],
                        home_goals=_int(gl.get("home")), away_goals=_int(gl.get("away")),
                        fixture_id=_link(s, code, date, tm["home"]["name"], tm["away"]["name"], fx["id"]),
                        players_status="pending" if code in SCOUTING else "skip", listed_at=now)
        except (KeyError, TypeError, ValueError):
            continue
        n += s.execute(sqlite_insert(ApifFixture).values(**vals).on_conflict_do_nothing()).rowcount
    return n


def _injuries(s, cli: Client, date: str, now: datetime) -> int:
    body = cli.get("/injuries", {"date": date})
    n = 0
    for it in body.get("response") or []:
        try:
            code = APIF_LEAGUE.get((it.get("league") or {}).get("id"))
            pl, tm, fx = it["player"], it["team"], it["fixture"]
            if code is None or pl.get("id") is None:
                continue
            vals = dict(report_date=date, apif_fixture_id=fx["id"], comp_code=code, team_apif_id=tm["id"],
                        team_name=tm.get("name") or "", player_apif_id=pl["id"], player_name=pl.get("name") or "",
                        kind=(pl.get("type") or "")[:32], reason=(pl.get("reason") or "")[:128], retrieved_at=now)
        except (KeyError, TypeError):
            continue
        n += s.execute(sqlite_insert(ApifInjury).values(**vals).on_conflict_do_nothing()).rowcount
    return n


def budget(cli: Client, used_today: int) -> int:
    """Requests this run may spend: within the collector's daily share and above the live reserve."""
    st = cli.get("/status", count=False).get("response") or {}
    req = st.get("requests") or {} if isinstance(st, dict) else {}
    limit, current = _int(req.get("limit_day")), _int(req.get("current"))
    if limit is None or current is None:
        return 0
    return max(0, min(MAX_CALLS_PER_DAY - used_today, limit - current - LIVE_RESERVE))


def collect(now: datetime | None = None, client: Client | None = None) -> dict:
    now = now or utcnow()
    if not settings.api_football_key:
        return {"skipped": "not configured (API_FOOTBALL_KEY not set)"}
    if now.hour not in RUN_HOURS:
        return {"skipped": f"outside {RUN_HOURS.start:02d}:00-{RUN_HOURS.stop:02d}:00 UTC (quota kept for live polling)"}
    until = blocked_until(now)
    if until:
        return {"skipped": f"API-Football account refused; backing off until {until:%Y-%m-%d %H:%M} UTC"}
    cli = client or Client()
    today, yesterday = now.strftime("%Y-%m-%d"), (now - timedelta(days=1)).strftime("%Y-%m-%d")
    out = {"listed": 0, "team_stats": 0, "player_rows": 0, "injuries": 0, "calls": 0, "expired": 0, "stopped": None}
    with session_scope() as s:
        # work older than yesterday is outside the free plan's window: it can never be fetched
        out["expired"] = s.query(ApifFixture).filter(ApifFixture.match_date < yesterday, ApifFixture.stats_status == "pending").update(
            {"stats_status": "expired"}) + s.query(ApifFixture).filter(
            ApifFixture.match_date < yesterday, ApifFixture.players_status == "pending").update({"players_status": "expired"})
        used = s.scalar(select(ApifDay.calls).where(ApifDay.match_date == today)) or 0
    try:
        room = budget(cli, used)
        if room <= 0:
            out["stopped"] = "no budget left today"
            return out
        with session_scope() as s:
            day = s.get(ApifDay, yesterday) or ApifDay(match_date=yesterday)
            s.add(day)
            if day.listed_at is None and cli.calls < room:
                day.fixtures = _list_day(s, cli, yesterday, now)
                day.listed_at = now
                out["listed"] = day.fixtures
        with session_scope() as s:
            tday = s.get(ApifDay, today) or ApifDay(match_date=today)
            s.add(tday)
            if tday.injuries_at is None and cli.calls < room:
                tday.injuries = _injuries(s, cli, today, now)
                tday.injuries_at = now
                out["injuries"] = tday.injuries
        with session_scope() as s:
            todo = s.scalars(select(ApifFixture).where(ApifFixture.match_date >= yesterday).where(
                (ApifFixture.stats_status == "pending") | (ApifFixture.players_status == "pending"))).all()
            todo.sort(key=lambda f: (comp_rank(f.comp_code), f.kickoff_utc, f.apif_fixture_id))
            for f in todo:
                if f.stats_status == "pending" and cli.calls < room:
                    try:
                        rows = parse_team_stats(cli.get("/fixtures/statistics", {"fixture": f.apif_fixture_id}),
                                                f.home_apif_id, f.away_apif_id)
                    except QuotaStop as exc:  # stop here, but COMMIT what this session already stored
                        out["stopped"] = str(exc)
                        break
                    except RuntimeError as exc:
                        f.stats_status = "error"
                        log("WARNING", "apif", f"statistics {f.apif_fixture_id}: {exc}")
                    else:
                        for r in rows:
                            s.execute(sqlite_insert(ApifTeamStats).values(apif_fixture_id=f.apif_fixture_id, retrieved_at=now, **r)
                                      .on_conflict_do_nothing())
                        f.stats_status = "done" if rows else "empty"
                        out["team_stats"] += int(bool(rows))
                if f.players_status == "pending" and cli.calls < room:
                    try:
                        rows = parse_player_stats(cli.get("/fixtures/players", {"fixture": f.apif_fixture_id}))
                    except QuotaStop as exc:
                        out["stopped"] = str(exc)
                        break
                    except RuntimeError as exc:
                        f.players_status = "error"
                        log("WARNING", "apif", f"players {f.apif_fixture_id}: {exc}")
                    else:
                        for r in rows:
                            s.execute(sqlite_insert(ApifPlayerStats).values(apif_fixture_id=f.apif_fixture_id, retrieved_at=now, **r)
                                      .on_conflict_do_nothing())
                        f.players_status = "done" if rows else "empty"
                        out["player_rows"] += len(rows)
                if cli.calls >= room:
                    out["stopped"] = "run budget spent"
                    break
    except QuotaStop as exc:  # from /status, the day list or the injury list (their session is rolled back)
        out["stopped"] = str(exc)
    finally:
        if out["stopped"] and "account refused" in out["stopped"]:
            mark_blocked(out["stopped"], now)
        if out["stopped"] and "limit" in out["stopped"]:
            log("WARNING", "apif", out["stopped"])
        out["calls"] = cli.calls
        with session_scope() as s:
            row = s.get(ApifDay, today) or ApifDay(match_date=today)
            row.calls = (row.calls or 0) + cli.calls
            s.add(row)
        with session_scope() as s:
            out["pending"] = s.scalar(select(func.count()).select_from(ApifFixture).where(
                ApifFixture.match_date >= yesterday, ApifFixture.stats_status == "pending")) or 0
    return out
