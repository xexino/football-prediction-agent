"""Data-collection jobs: run every provider adapter and store what it returns.

A failing provider never stops the others; its error is recorded on the Data Sources page.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .catalog import BY_CODE, COMPETITIONS, FD_UK_DIV, FD_UK_NEW
from .config import settings
from .db import log
from .ingest import ensure_competitions, ingest_records
from .providers.base import NotConfigured, ProviderError
from .providers.footballdata_uk import FootballDataUK, season_codes
from .providers.football_data_org import AuthError, FootballDataOrg, Restricted
from .providers.others import APIFootball, InternationalResults, ODDS_API_SPORTS, OddsAPI, TheSportsDB
from .providers.starting11 import Starting11
from .timeutil import utcnow

PROVIDERS = {p.key: p for p in (FootballDataUK, TheSportsDB, InternationalResults, FootballDataOrg, OddsAPI, APIFootball,
                                 Starting11)}


def provider(key: str):
    p = PROVIDERS[key]()
    p.register()
    return p


def _skip_if_open(p) -> dict | None:
    if p.circuit_open():
        log("WARNING", "collect", f"{p.name}: circuit open after repeated failures — skipped until cooldown ends")
        return {"skipped": "circuit open"}
    return None


def register_all() -> None:
    ensure_competitions()
    for k in PROVIDERS:
        provider(k)


def collect_history(full: bool = False) -> dict:
    """Import historical + current-season results/odds/stats from football-data.co.uk.

    full=True loads all configured seasons; otherwise only the current season (refreshed results).
    """
    p = provider("football_data_uk")
    seasons = season_codes(settings.history_seasons) if full else season_codes(1)
    summary, errors, n_req, n_rec = {}, [], 0, 0
    for div, code in FD_UK_DIV.items():
        for season in seasons:
            try:
                ttl = 30 * 24 * 3600 if season != seasons[-1] else 3 * 3600
                recs = p.main_league_results(div, season, ttl=ttl)
                n_req += 1
                n_rec += len(recs)
                st = ingest_records(recs, p.key)
                summary[f"{code}:{season}"] = len(recs)
            except ProviderError as e:
                errors.append(f"{div}/{season}: {e}")
    since = utcnow().year - (settings.history_seasons if full else 1)
    for c3, code in FD_UK_NEW.items():
        try:
            recs = p.extra_league_results(c3, since, ttl=3 * 3600)
            n_req += 1
            n_rec += len(recs)
            ingest_records(recs, p.key)
            summary[code] = len(recs)
        except ProviderError as e:
            errors.append(f"{c3}: {e}")
    if errors and not n_rec:
        p.mark_error("; ".join(errors)[:900], requests=n_req)
    else:
        p.mark_success(records=n_rec, requests=n_req)
        if errors:
            log("WARNING", "collect", f"football-data.co.uk partial errors: {'; '.join(errors)[:900]}")
    return {"files": len(summary), "records": n_rec, "errors": errors}


def collect_fixtures() -> dict:
    """Discover upcoming fixtures + current odds from every available source."""
    out = {}
    p = provider("football_data_uk")
    try:
        recs = p.upcoming_fixtures()
        out["football_data_uk"] = ingest_records(recs, p.key)
        p.mark_success(records=len(recs), requests=2)
    except ProviderError as e:
        p.mark_error(f"fixtures: {e}", requests=2)
        out["football_data_uk"] = {"error": str(e)}

    tsdb = provider("thesportsdb")
    n, errs = 0, []
    skipped_calls = False
    skipped = _skip_if_open(tsdb)
    for c in ([] if skipped else COMPETITIONS):
        if "tsdb" not in c["sources"]:
            continue
        try:
            recs = tsdb.league_events(c["code"])
            n += len(recs)
            ingest_records(recs, tsdb.key)
        except ProviderError as e:
            if "request skipped" in str(e):  # provider marked down / still locked out: not a new failure,
                skipped_calls = True          # never counted towards the 6 h circuit breaker
                break
            errs.append(f"{c['code']}: {e}")
    stale = getattr(tsdb, "stale_served", 0)  # read before mark_success resets it
    if skipped:
        out["thesportsdb"] = skipped
    elif errs and not n:
        tsdb.mark_error("; ".join(errs)[:900], requests=len(errs))
    else:
        tsdb.mark_success(records=n, requests=2 * sum(1 for c in COMPETITIONS if "tsdb" in c["sources"]))
    out.setdefault("thesportsdb", {"records": n, "errors": errs, "stale_cache": stale, "skipped_calls": skipped_calls})
    from .ingest import merge_duplicates

    out["merged_duplicates"] = merge_duplicates()

    out["football_data_org"] = collect_fdorg("quick")
    oapi = provider("the_odds_api")
    if oapi.configured:
        out["the_odds_api"] = collect_odds_api(oapi)
    return out



def collect_odds_api(oapi=None) -> dict:
    """The Odds API: one recorded outcome per run (council DP-3). Previously mark_success ran after mark_error and
    reset the failure count, so the circuit breaker could never open and outages showed as healthy."""
    oapi = oapi or provider("the_odds_api")
    n, errs, ok_calls = 0, [], 0
    for code in ODDS_API_SPORTS:
        try:
            recs = oapi.odds(code)
            n += len(recs)
            ok_calls += 1
            ingest_records(recs, oapi.key)
        except NotConfigured:
            break
        except ProviderError as e:
            errs.append(f"{code}: {e}")
    if errs:  # any failure counts (a partial 429 must not reset the circuit breaker / quota protection)
        oapi.mark_error(f"{len(errs)} of {len(errs) + ok_calls} requests failed: " + "; ".join(errs)[:850],
                        requests=len(errs) + ok_calls)
    else:
        oapi.mark_success(records=n, requests=ok_calls + len(errs), quota=getattr(oapi, "last_quota", None))
    return {"records": n, "errors": errs} if errs else {"records": n}

def collect_international() -> dict:
    p = provider("intl_results")
    try:
        recs = p.results(since_year=utcnow().year - 10)
        st = ingest_records(recs, p.key)
        p.mark_success(records=len(recs), requests=1)
        return {"records": len(recs), **st}
    except ProviderError as e:
        p.mark_error(str(e), requests=1)
        return {"error": str(e)}


def collect_results() -> dict:
    """Refresh current-season results (used for settlement) from every source."""
    out = {"football_data_uk": collect_history(full=False)}
    out["fixtures"] = collect_fixtures()  # TheSportsDB / football-data.org also report results
    return out


def collect_fdorg(mode: str = "quick") -> dict:
    """Synchronise football-data.org.

    quick    : one /matches request (±window) — fixtures, kickoff changes, results (every 3h)
    full     : competitions + current-season matches + standings for every plan competition (daily, ~25 requests)
    backfill : seasons 2023-2025 of competitions with no other history source (Champions League), once each
    """
    from datetime import timedelta as _td

    from .db import Competition, DataSource, StandingSnapshot, Team, session_scope
    from .providers.football_data_org import CUP_CODES, FREE_SEASONS, LEAGUE_CODES
    from .teamnames import TeamResolver
    from sqlalchemy import select
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    p = provider("football_data_org")
    if not p.configured:
        return {"skipped": "not configured (FOOTBALL_DATA_ORG_KEY not set)"}
    if (skipped := _skip_if_open(p)):
        return skipped
    out = {"mode": mode, "records": 0, "errors": [], "restricted": []}
    stats_total: dict = {}

    def ingest(recs):
        st = ingest_records(recs, p.key)
        out["records"] += len(recs)
        for k, v in st.items():
            stats_total[k] = stats_total.get(k, 0) + v

    try:
        if mode == "quick":
            ingest(p.matches(days_back=3, days_forward=7))
            out["in_play_seen_delayed"] = getattr(p, "in_play_seen", 0)
        elif mode == "full":
            comps = p.competitions()
            out["competitions"] = [c["code"] for c in comps if c.get("plan") == "TIER_ONE"]
            for code in [c for c in LEAGUE_CODES + CUP_CODES if c in out["competitions"] or not out["competitions"]]:
                try:
                    ingest(p.competition_matches(code, ttl=3 * 3600))
                except Restricted as e:
                    out["restricted"].append(str(e))
                if code in LEAGUE_CODES or code == "CL":
                    try:
                        rows, season, url, ts = p.standings(code)
                        out.setdefault("standings", {})[code] = _store_standings(code, rows, season, ts)
                    except Restricted as e:
                        out["restricted"].append(str(e))
        elif mode == "backfill":
            with session_scope() as s:
                ds = s.query(DataSource).filter_by(key=p.key).one()
                done = set((ds.quota_info or {}).get("backfilled", []))
            for code in CUP_CODES[:1]:  # Champions League: no other free history source
                for season in FREE_SEASONS[:-1]:
                    tag = f"{code}:{season}"
                    if tag in done:
                        continue
                    try:
                        ingest(p.competition_matches(code, season, ttl=30 * 24 * 3600))
                        done.add(tag)
                    except Restricted as e:
                        out["restricted"].append(str(e))
            out["backfilled"] = sorted(done)
    except AuthError as e:
        p.mark_error(str(e), requests=p.requests)
        out["errors"].append(str(e))
        return out
    except ProviderError as e:
        out["errors"].append(str(e))
    quota = p.quota() | {"last_sync": utcnow().isoformat(), "last_sync_mode": mode,
                         "scores": "delayed on the free plan — never displayed as live"}
    if mode == "backfill":
        quota["backfilled"] = out.get("backfilled", [])
    if out["errors"] and not out["records"]:
        p.mark_error("; ".join(out["errors"])[:900], requests=p.requests)
    else:
        p.mark_success(records=out["records"], requests=p.requests, quota=quota)
    out["ingest"] = stats_total
    out["requests"] = p.requests
    return out


def _store_standings(fd_code: str, rows: list[dict], season: str, ts) -> int:
    from sqlalchemy import select
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    from .db import Competition, Fixture, StandingSnapshot, session_scope
    from .providers.football_data_org import FootballDataOrg
    from .teamnames import TeamResolver

    comp_code = FootballDataOrg().code_map().get(fd_code)
    n = 0
    with session_scope() as s:
        comp = s.scalars(select(Competition).where(Competition.code == comp_code)).first()
        if comp is None:
            return 0
        team_ids = {t for pair in s.execute(select(Fixture.home_team_id, Fixture.away_team_id)
                                             .where(Fixture.competition_id == comp.id)).all() for t in pair}
        res = TeamResolver(s)
        # one snapshot per day: a re-run on the same day replaces that day's rows (earlier days are kept)
        s.query(StandingSnapshot).filter(StandingSnapshot.competition_id == comp.id, StandingSnapshot.season == season,
                                         StandingSnapshot.snapshot_date == ts.strftime("%Y-%m-%d"),
                                         StandingSnapshot.source == "football_data_org").delete()
        for r in rows:
            tid, _ = res.resolve(r["team"], "football_data_org", "", list(team_ids) or None, create=False)
            if tid is None and r.get("team_full"):
                tid, _ = res.resolve(r["team_full"], "football_data_org", "", list(team_ids) or None, create=False)
            vals = dict(competition_id=comp.id, season=season, snapshot_date=ts.strftime("%Y-%m-%d"), team_id=tid,
                        team_name=r["team"] + (f" ({r['group'].replace('_', ' ').title()})"
                                               if (r.get("group") or "").upper().startswith("GROUP") else ""),
                        position=r["position"],
                        played=r["played"], won=r["won"], draw=r["draw"], lost=r["lost"], goals_for=r["goals_for"],
                        goals_against=r["goals_against"], points=r["points"], form=r.get("form"),
                        source="football_data_org", retrieved_at=ts)
            n += s.execute(sqlite_insert(StandingSnapshot).values(**vals).on_conflict_do_nothing()).rowcount
    return n



# ----------------------------------------------------------------------------- overdue-results fallback
# Leagues whose only result source is football-data.co.uk, which publishes them 2-3 days late (council cycle
# 2026-11-26 00:50: the Engine A bet on Cremonese–Avellino stayed open for days). Deliberately NOT a catalog
# `tsdb` source: that would also switch on fixture discovery (more 429s, more chances of duplicate fixtures).
# Leagues in knockout rounds (USA1 MLS Cup, MEX1 Liguilla, ARG1 playoffs) are deliberately left out: Fixture has no
# stage, and a crowd-edited "FT" after extra time would settle on a 120-minute score (skeptic, cycle 2026-11-30 12:50).
OVERDUE_TSDB_LEAGUE = {"ITA2": "4394", "ENG3": "4396", "ENG4": "4397", "SCO1": "4330",
                       # UEFA club competitions (council cycle 2026-11-27 00:50): TheSportsDB is their only result source
                       # and its past-events list returns ~1 result per round, so 6 of 6 games of 26 Nov never resolved
                       "UEL": BY_CODE["UEL"]["sources"]["tsdb"], "UECL": BY_CODE["UECL"]["sources"]["tsdb"],
                       # National League (council cycle 2026-11-28 18:50): open bets of both engines waited days for
                       # football-data.co.uk; TheSportsDB league 4590 ("English National League") had the FT score
                       "ENG5": "4590",
                       # football-data.co.uk silent for 3 days (council cycle 2026-11-30 00:50): an open Engine B bet
                       # (Union SG–Gent) and 23 predicted fixtures waited; ids verified against TheSportsDB events
                       "BEL1": "4338", "GER2": "4399", "TUR1": "4339", "DEN1": "4340", "POL1": "4422",
                       # verified 2026-11-30 06:50 against real overdue matches (Leganés 0-0 Sabadell, Grazer AK 2-3
                       # Altach, Grasshoppers 2-1 Basel, Degerfors 0-2 Örgryte, Bodø/Glimt 6-0 KFUM). ROU1/GRE1 NOT
                       # added: name searches hit lower-division namesakes, so their ids are still unverified
                       "ESP2": "4400", "AUT1": "4621", "SUI1": "4675", "SWE1": "4347", "NOR1": "4358",
                       # verified 2026-11-30 12:50 by league name on eventspastleague (Japanese J1 League, Romanian
                       # Liga I): league games only, no extra time
                       "JPN1": "4633", "ROU1": "4691",
                       # football-data.org leagues. Its feed stopped on 2027-01-01 at 13:19 UTC and 11 ENG2 matches had no
                       # result 3 h after kick-off; POR1 was the only betting league without a same-day second source.
                       # Checked on 2-4 rounds per league: all 170 finished events match our fixtures, and all 159 scores we had agree.
                       "POR1": "4344", "ENG1": "4328", "ENG2": "4329", "ESP1": "4335", "ITA1": "4332", "GER1": "4331",
                       "FRA1": "4334", "NED1": "4337"}
OVERDUE_MAX_CALLS = 8  # day lists + per-fixture searches together, per run
DAY_LIST_TTL = 12 * 3600
SEARCH_TTL = 3 * 3600
OVERDUE_AFTER = timedelta(hours=3)
OVERDUE_LOOKBACK = timedelta(days=7)
FINAL_STATUSES = {"FT", "Match Finished"}  # explicit full time only: never a stuck live score, never HT/2H/AET/PST
OFF_STATUSES = {"PST": "postponed", "Postponed": "postponed", "CANC": "cancelled", "ABD": "abandoned"}


# football-data.co.uk abbreviations vs TheSportsDB full names; used ONLY by the fallback matcher (changing
# teamnames.normalize would desynchronise the stored TeamAlias.alias_norm rows)
_EXPAND = {"weds": "wednesday", "rvs": "rovers", "peterboro": "peterborough", "wand": "wanderers",
           # NOR1: football-data.co.uk "HamKam" = TheSportsDB "Hamarkameratene" (checked 2026-12-07: event
           # "Hamarkameratene vs Sandefjord" 2026-12-06 FT; open Engine A bet #6 never matched)
           "hamkam": "hamarkameratene",
           # betting leagues SCO1/TUR1 (council cycle 2026-12-27 18:50, checked against real events): "Heart of
           # Midlothian", "Amed", "İstanbul Başakşehir"
           "hearts": "midlothian", "amedspor": "amed", "buyuksehyr": "basaksehir"}


# TheSportsDB's event search only matches the START of "Home vs Away", so a home team whose football-data.co.uk name
# is not a prefix of TheSportsDB's needs its search name here. The same name also counts as a known name of the team
# (collect_overdue_results), so one entry here is enough for a new team; matching stays strict (league id + date + both
# teams + FT). Add an entry only after checking the TheSportsDB event name.
SEARCH_NAME_HINTS = {
    "St. Gilloise": "Union Saint-Gilloise",   # BEL1; council cycle 2026-11-30 00:50 (open Engine B bet)
    "HamKam": "Hamarkameratene",              # NOR1; council cycle 2026-12-07 00:50 (open Engine A bet)
    "Hearts": "Heart of Midlothian",          # SCO1; council cycle 2026-12-27 18:50, like the next two
    "Amedspor": "Amed",                       # TUR1
    "Buyuksehyr": "Istanbul Basaksehir",      # TUR1
    # council cycle 2026-12-28 00:50, each checked against a real event with the same score as ours
    "Celta B": "Celta Fortuna",                           # ESP2
    "Lillestrom": "Lillestrøm",                           # NOR1
    "Univ. Craiova": "Universitatea Craiova",             # ROU1, like the next three
    "U. Cluj": "Universitatea Cluj",
    "Csikszereda M. Ciuc": "Csíkszereda Miercurea Ciuc",
    "Sepsi Sf. Gheorghe": "Sepsi OSK",                    # matched through an alias already; needed for the search
    "Urawa Reds": "Urawa Red Diamonds",                   # JPN1
    "Wisla Plock": "Wisła Płock",                         # POL1
    # council cycle 2026-12-28 06:50, checked the same way
    "St Truiden": "Sint-Truiden",                         # BEL1
    "A. Lustenau": "Austria Lustenau",                    # AUT1
    "KFUM Oslo": "KFUM-Kameratene Oslo",                  # NOR1
    "Nordsjaelland": "FC Nordsjælland",                   # DEN1, needed for the search only
    "Malmo FF": "Malmö",                                  # SWE1, needed for the search only
    "Vasteras SK": "Västerås",                            # SWE1, needed for the search only
    "Fylde": "AFC Fylde",                                 # ENG5, council cycle 2026-12-28 18:50, search only
    "Sp Lisbon": "Sporting CP",                           # POR1, council cycle 2027-01-01 18:50 (open Engine B bet)
    "Sp Braga": "Braga",                                  # POR1; Guimaraes is found through the round list
}


def search_name(name: str) -> str:
    return SEARCH_NAME_HINTS.get(name, name)


# Letters that normalize() drops because they have no accent to strip ("Tromsø" -> "troms", "Wisła" -> "wisa"), so
# every such club in NOR1, DEN1 and POL1 went unmatched (council cycle 2026-12-28 06:50). Spelled out here only, not in
# normalize(): that one also decides team identity, and its output is stored in the alias table.
_LETTERS = str.maketrans({"ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "æ": "ae", "Æ": "Ae", "ı": "i", "đ": "d", "Đ": "D",
                          "ß": "ss", "œ": "oe", "Œ": "Oe"})


def spellings(name: str) -> set[str]:
    """The normalised name, with those letters dropped (as in stored aliases) and spelled out."""
    from .teamnames import normalize

    return {normalize(name or ""), normalize((name or "").translate(_LETTERS))} - {""}


def _same_team(event_name: str, known: set[str]) -> bool:
    return any(names_match(e, k) for e in spellings(event_name) for k in known)


def names_match(a: str, b: str) -> bool:
    """Normalised names are equal, or the shorter one's words are the start or the end of the longer one's
    ("bradford" / "bradford city", "verona" / "hellas verona"). Only used together with the strict context
    below (same league id, same date, both teams, a single candidate), never to create an alias."""
    ta, tb = [_EXPAND.get(t, t) for t in a.split()], [_EXPAND.get(t, t) for t in b.split()]
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    short, long_ = sorted((ta, tb), key=len)
    if len(short) == len(long_) or len("".join(short)) < 4:
        return False
    return long_[:len(short)] == short or long_[-len(short):] == short


def overdue_events_to_results(events: list[dict], league_id: str, fixtures: list[dict]) -> list[tuple[int, int, int]]:
    """Pure matching step: (fixture_id, home_goals, away_goals) for events that are explicitly full time, belong
    to this league, and whose BOTH team names match the fixture's known names (canonical name or an alias
    already in the DB, normalised; see names_match). Nothing created. `fixtures`: dicts with id, date,
    home_names, away_names (sets of normalised names) — only the overdue fixtures of that league and date."""
    out = []
    for e in events:
        if str(e.get("idLeague") or "") != league_id or (e.get("strStatus") or "") not in FINAL_STATUSES:
            continue
        if (e.get("strPostponed") or "no").lower() == "yes":
            continue
        try:
            hg, ag = int(e.get("intHomeScore")), int(e.get("intAwayScore"))
        except (TypeError, ValueError):
            continue
        hits = [f for f in fixtures if f["date"] == (e.get("dateEvent") or "")
                and _same_team(e.get("strHomeTeam"), f["home_names"]) and _same_team(e.get("strAwayTeam"), f["away_names"])]
        if len(hits) == 1 and 0 <= hg <= 20 and 0 <= ag <= 20:
            out.append((hits[0]["id"], hg, ag))
    # the other direction too: a fixture claimed by two events (e.g. a TheSportsDB duplicate) is dropped
    per_fixture: dict[int, int] = {}
    for fid, _, _ in out:
        per_fixture[fid] = per_fixture.get(fid, 0) + 1
    return [r for r in out if per_fixture[r[0]] == 1]


def overdue_events_not_played(events: list[dict], league_id: str, fixtures: list[dict]) -> list[tuple[int, str]]:
    """(fixture_id, status) for late matches that TheSportsDB still marks as postponed, cancelled or abandoned 48 h after
    kick-off. Not earlier: it kept 'postponed' until the day a rearranged match was played (Vallecano - Ath Bilbao and
    AmaZulu - Milford, both 9 Dec 2026). Same strict matching as for results."""
    out = []
    for e in events:
        status = OFF_STATUSES.get(e.get("strStatus") or "")
        if status is None or str(e.get("idLeague") or "") != league_id:
            continue
        hits = [f for f in fixtures if f.get("not_played_48h") and f["date"] == (e.get("dateEvent") or "")
                and _same_team(e.get("strHomeTeam"), f["home_names"]) and _same_team(e.get("strAwayTeam"), f["away_names"])]
        if len(hits) == 1:
            out.append((hits[0]["id"], status))
    return out


def round_of(events: list[dict], league_id: str, day: str) -> dict | None:
    """Round and season of a day list's events, as parameters for eventsround.php. That list is complete on the free key
    (9-12 matches in one call, checked for nine leagues on 2027-01-01), the day list stops at three. None for cups and
    play-offs (TheSportsDB numbers them 0 or above 100) and when the events of the day belong to different rounds."""
    found = {(str(e.get("intRound") or ""), e.get("strSeason") or "") for e in events
             if str(e.get("idLeague") or "") == league_id and e.get("dateEvent") == day}
    if len(found) != 1:
        return None
    (rnd, season), = found
    return {"r": rnd, "s": season} if rnd.isdigit() and 1 <= int(rnd) <= 60 and season else None


def name_mismatches(events: list[dict], league_id: str, fixtures: list[dict]) -> set[str]:
    """Same league and date, but only ONE of the two teams is recognised. A team plays once a day, so the other one is
    almost surely ours under another name: reported in the job summary, never used as a result. To fix one, check the
    event and add the name to SEARCH_NAME_HINTS."""
    out = set()
    for e in events:
        if str(e.get("idLeague") or "") != league_id:
            continue
        for f in fixtures:
            if f["date"] != (e.get("dateEvent") or ""):
                continue
            home, away = _same_team(e.get("strHomeTeam"), f["home_names"]), _same_team(e.get("strAwayTeam"), f["away_names"])
            if home != away:
                ours, theirs = (f["away_names"], e.get("strAwayTeam")) if home else (f["home_names"], e.get("strHomeTeam"))
                out.add(f"{min(ours, default='?')} = {theirs}?")
    return out


def _known_names(s, team_ids: set[int]) -> tuple[dict[int, set], dict[int, str]]:
    """Per team: every normalised name we know (own name, TheSportsDB name, stored aliases), and its own name."""
    from .db import Team, TeamAlias
    from sqlalchemy import select

    names: dict[int, set] = {t: set() for t in team_ids}
    canonical: dict[int, str] = {}
    for tid, name in s.execute(select(Team.id, Team.name).where(Team.id.in_(team_ids or [-1]))):
        names[tid] |= spellings(name) | spellings(search_name(name))
        canonical[tid] = name
    for tid, alias in s.execute(select(TeamAlias.team_id, TeamAlias.alias_norm).where(TeamAlias.team_id.in_(team_ids or [-1]))):
        names[tid].add(alias)
    return names, canonical


def collect_overdue_results(now: datetime | None = None) -> dict:
    """For fixtures >3 h past kick-off without a result: TheSportsDB's by-day list per (league, date), cached 12 h
    because the free key returns only ~3 events; then the whole round of those events, which is not capped; then a
    per-fixture event search for the rest (open bets first, newest day first). At most OVERDUE_MAX_CALLS network requests
    per run, stopping at the first rate limit.
    Matches (see overdue_events_to_results) are recorded as `thesportsdb` result observations, and so are matches still
    marked as not played after 48 h (see overdue_events_not_played). Settlement then follows the normal rules.
    Known limit: a settled bet is final. If football-data.co.uk later reports a different score, reconcile marks
    a conflict and logs an ERROR; the bet is not reversed."""
    from .db import Competition, Fixture, ResultObservation, VirtualBet, session_scope
    from .catalog import BY_CODE
    from .ingest import DUP_WINDOW, NOT_PLAYED_AFTER, reconcile
    from sqlalchemy import select
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    now = now or utcnow()
    with session_scope() as s:
        codes = {c.id: c.code for c in s.scalars(select(Competition).where(Competition.code.in_(list(OVERDUE_TSDB_LEAGUE))))}
        fx = s.scalars(select(Fixture).where(
            Fixture.competition_id.in_(list(codes) or [-1]), Fixture.status == "scheduled",
            Fixture.home_goals.is_(None), Fixture.kickoff_utc < now - OVERDUE_AFTER,
            Fixture.kickoff_utc > now - OVERDUE_LOOKBACK)).all()
        # never give a result to the leftover copy of a duplicated match (its twin, under other team ids, is already
        # finished): the match would count twice in both engines' history (council cycle 2026-11-27 00:50 skeptic).
        # DUP_WINDOW, not two days: ENG5 plays on 26 and 28 December (council cycle 2026-12-28 18:50)
        def _twin_finished(f) -> bool:
            return s.scalar(select(Fixture.id).where(
                Fixture.competition_id == f.competition_id, Fixture.id != f.id, Fixture.status == "finished",
                Fixture.kickoff_utc.between(f.kickoff_utc - DUP_WINDOW, f.kickoff_utc + DUP_WINDOW),
                (Fixture.home_team_id == f.home_team_id) | (Fixture.away_team_id == f.away_team_id)
                | (Fixture.home_team_id == f.away_team_id) | (Fixture.away_team_id == f.home_team_id)).limit(1)) is not None

        fx = [f for f in fx if not _twin_finished(f)]
        from .db import EBBet

        ids = [f.id for f in fx] or [-1]
        # open bets of BOTH engines go first (council cycle 2026-11-30 00:50: an Engine B bet was not prioritised
        # and stayed unsettled behind 41 other overdue fixtures)
        bet_fx = (set(s.scalars(select(VirtualBet.fixture_id).where(VirtualBet.fixture_id.in_(ids), VirtualBet.status == "pending")))
                  | set(s.scalars(select(EBBet.fixture_id).where(EBBet.fixture_id.in_(ids), EBBet.status == "pending"))))
        team_ids = {t for f in fx for t in (f.home_team_id, f.away_team_id)}
        names, canonical = _known_names(s, team_ids)
        by_pair: dict[tuple[str, str], list[dict]] = {}
        for f in fx:
            d = f.kickoff_utc.strftime("%Y-%m-%d")
            by_pair.setdefault((codes[f.competition_id], d), []).append(
                dict(id=f.id, date=d, home_names=names[f.home_team_id], away_names=names[f.away_team_id], bet=f.id in bet_fx,
                     home_query=canonical[f.home_team_id],
                     # football-data.org reports postponements itself, with the new date
                     not_played_48h=(f.kickoff_utc < now - NOT_PLAYED_AFTER
                                     and "fdorg" not in BY_CODE[codes[f.competition_id]]["sources"])))
    order = sorted(by_pair, key=lambda k: (not any(x["bet"] for x in by_pair[k]), [-ord(ch) for ch in k[1]], k[0]))
    out = {"overdue_fixtures": sum(len(v) for v in by_pair.values()), "pairs": len(order), "asked": 0,
           "results_found": 0, "errors": []}
    if not order:
        return out
    tsdb = provider("thesportsdb")
    skipped = _skip_if_open(tsdb)
    if skipped:
        return {**out, **skipped}
    stale0 = getattr(tsdb, "stale_served", 0)
    done: set[int] = set()

    def record(found: list[tuple[int, int, int]], ts) -> None:
        with session_scope() as s:
            for fid, hg, ag in found:
                if fid in done:
                    continue
                r = s.execute(sqlite_insert(ResultObservation).values(
                    fixture_id=fid, source=tsdb.key, status="finished", home_goals=hg, away_goals=ag,
                    retrieved_at=ts or utcnow()).on_conflict_do_nothing())
                done.add(fid)
                if r.rowcount:
                    out["results_found"] += 1
                    f = s.get(Fixture, fid)
                    reconcile(s, f)
                    f.updated_at = utcnow()
                    log("INFO", "collect", f"overdue result from TheSportsDB (single source until football-data.co.uk "
                                           f"publishes): fixture {fid} {hg}-{ag}")

    def record_not_played(found: list[tuple[int, str]], ts) -> None:
        with session_scope() as s:
            for fid, status in found:
                if fid in done:
                    continue
                done.add(fid)
                s.add(ResultObservation(fixture_id=fid, source=tsdb.key, status=status, retrieved_at=ts or utcnow()))
                s.flush()
                f = s.get(Fixture, fid)
                reconcile(s, f)
                f.updated_at = utcnow()
                out["not_played"] = out.get("not_played", 0) + 1
                log("INFO", "collect", f"TheSportsDB reports fixture {fid} as {status}, 48 h after kick-off")

    def take(res, code: str, fixtures: list[dict]) -> None:
        record(overdue_events_to_results(res[0], OVERDUE_TSDB_LEAGUE[code], fixtures), res[1])
        record_not_played(overdue_events_not_played(res[0], OVERDUE_TSDB_LEAGUE[code], fixtures), res[1])
        if odd := name_mismatches(res[0], OVERDUE_TSDB_LEAGUE[code], fixtures):
            out["name_mismatch"] = sorted(odd | set(out.get("name_mismatch", [])))

    def ask(endpoint: str, params: dict, ttl: int):
        """One budgeted call; None = stop the whole fallback (rate limit / stale cache / budget spent)."""
        if out["asked"] + len(out["errors"]) >= OVERDUE_MAX_CALLS:
            return None
        try:
            events, url, ts = tsdb._events(endpoint, params, ttl=ttl)
        except ProviderError as e:
            skipped_req = "marked down" in str(e) or "request skipped" in str(e)
            out["skipped" if skipped_req else "errors"] = out.get("skipped" if skipped_req else "errors", []) + [f"{endpoint} {params}: {e}"]
            return None if ("429" in str(e) or skipped_req) else ([], None)
        if getattr(tsdb, "last_from_cache", False):
            out["cached"] = out.get("cached", 0) + 1  # a fresh cached answer costs no request
        else:
            out["asked"] += 1
        if getattr(tsdb, "stale_served", 0) > stale0:  # an old cached answer is not a result
            out["stale_cache"] = tsdb.stale_served - stale0
            return None
        return events, ts

    def search(code: str, day: str, fx: dict) -> bool:
        res = ask("searchevents.php", {"e": search_name(fx["home_query"]).replace(" ", "_"), "d": day}, SEARCH_TTL)
        if res is None:
            return False
        take(res, code, [fx])
        return True

    def day_ttl(day: str) -> int:
        # a day's list is cached 12 h only once every match of that day is surely over (the free key returns
        # only ~3 events, the same ones every time); otherwise 2 h
        end = datetime.fromisoformat(day) + timedelta(days=1)
        return DAY_LIST_TTL if now > end + OVERDUE_AFTER else 2 * 3600

    items = [(code, day, fx) for code, day in order for fx in by_pair[(code, day)]]
    newest = lambda t: [-ord(ch) for ch in t[1]]  # noqa: E731
    ok = True
    # 1) open-bet fixtures: a direct search first (the capped day list may never contain them)
    for code, day, fx in sorted((t for t in items if t[2]["bet"]), key=newest):
        if not (ok := search(code, day, fx)):
            break
    # 2) one by-day list per (league, date)
    for code, day in (order if ok else []):
        if all(f["id"] in done for f in by_pair[(code, day)]):
            continue
        res = ask("eventsday.php", {"d": day, "l": OVERDUE_TSDB_LEAGUE[code]}, day_ttl(day))
        if res is None:
            ok = False
            break
        take(res, code, by_pair[(code, day)])
        rnd = round_of(res[0], OVERDUE_TSDB_LEAGUE[code], day)
        if rnd is None or all(f["id"] in done for f in by_pair[(code, day)]):
            continue
        res = ask("eventsround.php", {"id": OVERDUE_TSDB_LEAGUE[code], **rnd}, day_ttl(day))
        if res is None:
            ok = False
            break
        take(res, code, [f for c, d in order if c == code for f in by_pair[(c, d)]])  # a round spans several days
    # 3) per-fixture search for what the capped lists did not contain, newest day first
    for code, day, fx in (sorted((t for t in items if t[2]["id"] not in done and not t[2]["bet"]), key=newest) if ok else []):
        if not search(code, day, fx):
            break
    if out["errors"] and not out["asked"]:
        tsdb.mark_error("; ".join(out["errors"])[:900], requests=len(out["errors"]))
    out["still_overdue"] = out["overdue_fixtures"] - len(done)
    return out


CONFLICT_LOOKBACK = timedelta(days=30)
CONFLICT_MAX_CALLS = 3


def recheck_conflicts(now: datetime | None = None) -> dict:
    """Ask TheSportsDB again about matches whose sources disagree on the score. It sometimes reports a match as finished
    too early (74 minutes after kick-off on 2026-12-12) and corrects itself later, but nothing asked again, so
    Kilmarnock-Dundee and Malaga-Barcelona had no result for 17 days (council cycle 2026-12-29 00:50).
    No score is chosen here: the new answer is stored as one more observation and `reconcile` decides as always. If the
    sources still disagree, the match stays without a result."""
    from .db import Competition, Fixture, ResultObservation, session_scope
    from .ingest import reconcile
    from sqlalchemy import select
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    now = now or utcnow()
    tsdb = provider("thesportsdb")
    with session_scope() as s:
        league = {c.id: OVERDUE_TSDB_LEAGUE.get(c.code) or (c.sources or {}).get("tsdb") for c in s.scalars(select(Competition))}
        fx = [f for f in s.scalars(select(Fixture).where(
                  Fixture.result_conflict.is_(True), Fixture.kickoff_utc > now - CONFLICT_LOOKBACK,
                  Fixture.kickoff_utc < now - OVERDUE_AFTER).order_by(Fixture.kickoff_utc.desc()))
              if league.get(f.competition_id) and s.scalar(select(ResultObservation.id).where(
                  ResultObservation.fixture_id == f.id, ResultObservation.source == tsdb.key).limit(1))]
        names, canonical = _known_names(s, {t for f in fx for t in (f.home_team_id, f.away_team_id)})
        todo = [(str(league[f.competition_id]), canonical[f.home_team_id],
                 dict(id=f.id, date=f.kickoff_utc.strftime("%Y-%m-%d"), home_names=names[f.home_team_id],
                      away_names=names[f.away_team_id])) for f in fx]
    out = {"conflicts": len(todo), "asked": 0, "resolved": 0, "errors": []}
    if not todo:
        return out
    skipped = _skip_if_open(tsdb)
    if skipped:
        return {**out, **skipped}
    stale0 = getattr(tsdb, "stale_served", 0)
    for league_id, home, f in todo[:CONFLICT_MAX_CALLS]:
        try:
            events, _, ts = tsdb._events("searchevents.php", {"e": search_name(home).replace(" ", "_"), "d": f["date"]}, ttl=SEARCH_TTL)
        except ProviderError as e:
            out["errors"].append(str(e))
            break
        if getattr(tsdb, "stale_served", 0) > stale0:  # an old cached answer proves nothing
            break
        out["asked"] += 1
        for fid, hg, ag in overdue_events_to_results(events, league_id, [f]):
            with session_scope() as s:
                s.execute(sqlite_insert(ResultObservation).values(
                    fixture_id=fid, source=tsdb.key, status="finished", home_goals=hg, away_goals=ag,
                    retrieved_at=ts or utcnow()).on_conflict_do_nothing())
                row = s.get(Fixture, fid)
                reconcile(s, row)
                row.updated_at = utcnow()
                if not row.result_conflict:
                    out["resolved"] += 1
                    log("INFO", "collect", f"sources agree again on fixture {fid}: {row.home_goals}-{row.away_goals} ({row.result_source})")
    return out
