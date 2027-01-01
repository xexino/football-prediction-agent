"""API-Football daily collector: parsing, budget, priority, linking, idempotence. No network (fake client)."""
from datetime import datetime

import pytest
from sqlalchemy import select

KEY = "k" * 32


def _fx(fid, league, home, away, hid, aid, short="FT", date="2026-12-06T15:00:00+00:00", hg=1, ag=0):
    return {"fixture": {"id": fid, "date": date, "status": {"short": short}}, "league": {"id": league, "season": 2026},
            "teams": {"home": {"id": hid, "name": home}, "away": {"id": aid, "name": away}}, "goals": {"home": hg, "away": ag}}


def _stats(hid, aid, xg_home="1.83"):
    def team(tid, name, xg):
        return {"team": {"id": tid, "name": name}, "statistics": [
            {"type": "Shots on Goal", "value": 6}, {"type": "Total Shots", "value": 17}, {"type": "Corner Kicks", "value": 2},
            {"type": "Fouls", "value": 7}, {"type": "Yellow Cards", "value": 1}, {"type": "Red Cards", "value": None},
            {"type": "Ball Possession", "value": "55%"}, {"type": "expected_goals", "value": xg}]}
    return {"errors": [], "response": [team(hid, "H", xg_home), team(aid, "A", None)]}


PLAYERS = {"errors": [], "response": [{"team": {"id": 976, "name": "Raja Casablanca"}, "players": [
    {"player": {"id": 501, "name": "A. Player"}, "statistics": [{
        "games": {"minutes": 90, "position": "M", "rating": "7.4", "substitute": False}, "shots": {"total": 2, "on": 1},
        "goals": {"total": 1, "assists": 0, "saves": None}, "passes": {"total": 54, "key": 3, "accuracy": "88"},
        "tackles": {"total": 4, "interceptions": 2}, "duels": {"total": 11, "won": 7}, "dribbles": {"attempts": 3, "success": 2},
        "fouls": {"drawn": 2, "committed": 1}, "cards": {"yellow": 0, "red": 0}}]}]}]}


class FakeAPI:
    def __init__(self, day, current=0, limit=100):
        self.day, self.current, self.limit, self.paths = day, current, limit, []

    def __call__(self, path, params):
        self.paths.append((path, dict(params)))
        if path == "/status":
            return 200, {"errors": [], "response": {"requests": {"current": self.current, "limit_day": self.limit}}}
        self.current += 1
        if path == "/fixtures":
            return 200, {"errors": [], "response": self.day}
        if path == "/injuries":
            return 200, {"errors": [], "response": [
                {"player": {"id": 9, "name": "Injured", "type": "Missing Fixture", "reason": "Knee Injury"},
                 "team": {"id": 976, "name": "Raja Casablanca"}, "fixture": {"id": 999}, "league": {"id": 200}},
                {"player": {"id": 10, "name": "Elsewhere"}, "team": {"id": 1}, "fixture": {"id": 998}, "league": {"id": 99999}}]}
        if path == "/fixtures/statistics":
            fid = params["fixture"]
            f = next(x for x in self.day if x["fixture"]["id"] == fid)
            return 200, _stats(f["teams"]["home"]["id"], f["teams"]["away"]["id"])
        if path == "/fixtures/players":
            return 200, PLAYERS
        raise AssertionError(path)


@pytest.fixture()
def keyed(db, monkeypatch):
    from fil.config import settings

    monkeypatch.setattr(settings, "api_football_key", KEY)
    return db


NOW = datetime(2026, 12, 7, 5, 10)
DAY = [_fx(1, 39, "Everton", "Fulham", 45, 36),                       # ENG1: has fd_uk stats -> last
       _fx(2, 103, "Sarpsborg 08 FF", "Brann", 327, 319),            # NOR1: no stats today -> before ENG1
       _fx(3, 200, "Mouloudia Oujda", "Raja Casablanca", 980, 976),  # MAR1: scouting -> first, players too
       _fx(4, 39, "Arsenal", "Chelsea", 42, 49, short="NS"),         # not finished -> ignored
       _fx(5, 99999, "Foo", "Bar", 7, 8)]                            # not our competition -> ignored


def test_team_stats_parsing_keeps_missing_missing():
    from fil.apif_collect import parse_team_stats

    rows = parse_team_stats(_stats(10, 20), 10, 20)
    h, a = rows
    assert (h["side"], h["xg"], h["sot"], h["shots"], h["possession"]) == ("home", 1.83, 6, 17, 55.0)
    assert h["red"] is None and a["xg"] is None  # null stays null, never 0
    assert parse_team_stats(_stats(10, 20), 10, 30) == []  # an unknown team id -> nothing stored


def test_player_stats_parsing():
    from fil.apif_collect import parse_player_stats

    (p,) = parse_player_stats(PLAYERS)
    assert (p["player_name"], p["minutes"], p["rating"], p["goals"], p["key_passes"], p["duels_won"]) == ("A. Player", 90, 7.4, 1, 3, 7)
    assert p["saves"] is None and p["raw"]["passes"]["accuracy"] == "88"


def test_collect_without_key_makes_no_call(db):
    from fil.apif_collect import Client, collect

    api = FakeAPI(DAY)
    assert "not configured" in collect(NOW, Client(api))["skipped"]
    assert api.paths == []


def test_collect_outside_hours_keeps_quota_for_live(keyed):
    from fil.apif_collect import Client, collect

    api = FakeAPI(DAY)
    assert "outside" in collect(datetime(2026, 12, 7, 14, 0), Client(api))["skipped"]
    assert api.paths == []


def test_collect_day_priority_players_injuries_and_idempotence(keyed):
    from fil.apif_collect import Client, collect
    from fil.db import (
        ApifDay,
        ApifFixture,
        ApifInjury,
        ApifPlayerStats,
        ApifTeamStats,
        session_scope,
    )

    api = FakeAPI(DAY)
    out = collect(NOW, Client(api))
    assert out["listed"] == 3 and out["team_stats"] == 3 and out["player_rows"] == 1 and out["injuries"] == 1
    called = [(p, q.get("fixture") or q.get("date")) for p, q in api.paths if p != "/status"]
    assert called[0] == ("/fixtures", "2026-12-06") and called[1] == ("/injuries", "2026-12-07")
    # scouting (MAR1, with players) first, then a league without stats today (NOR1), then ENG1
    assert called[2:] == [("/fixtures/statistics", 3), ("/fixtures/players", 3), ("/fixtures/statistics", 2),
                          ("/fixtures/statistics", 1)]
    with session_scope() as s:
        st = {r.apif_fixture_id: r.stats_status for r in s.scalars(select(ApifFixture))}
        assert st == {1: "done", 2: "done", 3: "done"}
        assert s.scalar(select(ApifFixture.players_status).where(ApifFixture.apif_fixture_id == 1)) == "skip"
        assert len(s.scalars(select(ApifTeamStats)).all()) == 6
        assert s.scalars(select(ApifPlayerStats)).one().player_name == "A. Player"
        assert s.scalars(select(ApifInjury)).one().comp_code == "MAR1"
        assert s.get(ApifDay, "2026-12-07").calls == 6
    # second run the same day: nothing left to do, no list / injuries request repeated
    api2 = FakeAPI(DAY, current=6)
    out2 = collect(NOW.replace(hour=8), Client(api2))
    assert out2["calls"] == 0 and [p for p, _ in api2.paths] == ["/status"]


def test_collect_budget_leaves_live_reserve_and_resumes(keyed):
    from fil import apif_collect
    from fil.apif_collect import Client, collect
    from fil.db import ApifFixture, session_scope

    # 100 - 52 used - 45 reserve = 3 requests: list + injuries + one statistics call
    out = collect(NOW, Client(FakeAPI(DAY, current=52)))
    assert out["calls"] == 3 and out["stopped"] == "run budget spent" and out["pending"] == 2
    # next run (quota still there): picks up the rest without listing again
    api = FakeAPI(DAY, current=0)
    out = collect(NOW.replace(hour=8), Client(api))
    assert out["listed"] == 0 and out["team_stats"] == 2
    # the collector's own daily share is capped too
    assert apif_collect.MAX_CALLS_PER_DAY + apif_collect.LIVE_RESERVE <= 100
    with session_scope() as s:
        assert {r.stats_status for r in s.scalars(select(ApifFixture))} == {"done"}


def test_pending_work_expires_outside_the_free_window(keyed):
    from fil.apif_collect import Client, collect
    from fil.db import ApifFixture, session_scope

    collect(NOW, Client(FakeAPI(DAY, current=52)))  # leaves 2 pending
    out = collect(datetime(2026, 12, 9, 5, 10), Client(FakeAPI([], current=0)))
    assert out["expired"] >= 2
    with session_scope() as s:
        assert "pending" not in {r.stats_status for r in s.scalars(select(ApifFixture))}


def test_collect_links_our_fixture_only_when_unambiguous(keyed):
    from fil.apif_collect import Client, collect
    from fil.db import ApifFixture, Competition, Fixture, Team, session_scope

    with session_scope() as s:
        comp = s.scalar(select(Competition.id).where(Competition.code == "NOR1"))
        h, a = Team(name="Sarpsborg 08", country="Norway"), Team(name="Brann", country="Norway")
        s.add_all([h, a])
        s.flush()
        s.add(Fixture(competition_id=comp, home_team_id=h.id, away_team_id=a.id, kickoff_utc=datetime(2026, 12, 6, 15),
                      match_date="2026-12-06"))
    collect(NOW, Client(FakeAPI(DAY)))
    with session_scope() as s:
        linked = {r.apif_fixture_id: r.fixture_id for r in s.scalars(select(ApifFixture))}
        assert linked[2] is not None and linked[1] is None and linked[3] is None


def test_quota_error_stops_the_run_and_key_is_never_logged(keyed):
    from fil.apif_collect import Client, collect
    from fil.db import SystemLog, session_scope

    def limited(path, params):
        if path == "/status":
            return 200, {"errors": [], "response": {"requests": {"current": 0, "limit_day": 100}}}
        return 429, {"errors": {"requests": "You have reached the request limit for the day"}}

    out = collect(NOW, Client(limited))
    assert "quota" in out["stopped"]
    with session_scope() as s:
        assert all(KEY not in (m or "") for m in s.scalars(select(SystemLog.message)))


def test_live_stops_statistics_calls_when_quota_is_low(monkeypatch):
    from fil.config import settings
    from fil.engine_b import live

    monkeypatch.setattr(settings, "api_football_key", KEY)
    payload = {"errors": [], "response": [_fx(77, 39, "Arsenal", "Chelsea", 1, 2, short="2H") | {"events": []}]}
    calls = []

    def fake_get(path, params):
        calls.append(path)
        return payload if path == "/fixtures" else {"response": []}

    p = live.APIFootballLive()
    monkeypatch.setattr(p, "_get", fake_get)
    p.remaining = "12"
    p.live_matches()
    assert calls == ["/fixtures"]
    p.remaining, calls[:] = "80", []
    p.live_matches()
    assert calls == ["/fixtures", "/fixtures/statistics"]


def test_rate_limit_mid_run_keeps_the_stats_already_fetched(keyed):
    """Regression (first production run, 2026-12-08): a 429 on the 3rd statistics call rolled back the two stored
    before it, so every run re-fetched the same fixtures and kept nothing."""
    from fil.apif_collect import Client, collect
    from fil.db import ApifFixture, ApifTeamStats, session_scope

    api = FakeAPI(DAY)
    n = {"stats": 0}

    def limited(path, params):
        if path == "/fixtures/statistics":
            n["stats"] += 1
            if n["stats"] == 3:
                return 429, {"errors": {"rateLimit": "Too many requests. Your rate limit is 10 requests per minute."}}
        return api(path, params)

    out = collect(NOW, Client(limited))
    # statistics order: MAR1 (3), NOR1 (2), then ENG1 (1) hits the limit
    assert "limit" in out["stopped"] and out["team_stats"] == 2 and out["pending"] == 1
    with session_scope() as s:
        st = {r.apif_fixture_id: (r.stats_status, r.players_status) for r in s.scalars(select(ApifFixture))}
        assert st == {3: ("done", "done"), 2: ("done", "skip"), 1: ("pending", "skip")}
        assert {r.apif_fixture_id for r in s.scalars(select(ApifTeamStats))} == {2, 3}
    # the next run fetches only what is left
    api2 = FakeAPI(DAY)
    out = collect(NOW.replace(hour=8), Client(api2))
    assert [q.get("fixture") for p, q in api2.paths if p == "/fixtures/statistics"] == [1] and out["pending"] == 0

def test_client_throttles_to_ten_requests_per_minute():
    from fil.apif_collect import MIN_INTERVAL_S, Client

    t = {"now": 0.0}
    slept = []

    def sleep(x):
        slept.append(x)
        t["now"] += x

    cli = Client(lambda p, q: (200, {"errors": [], "response": []}), min_interval=MIN_INTERVAL_S, sleep=sleep,
                 clock=lambda: t["now"])
    for _ in range(3):
        cli.get("/fixtures", {})
    assert slept == [MIN_INTERVAL_S, MIN_INTERVAL_S] and MIN_INTERVAL_S * 10 >= 60


SUSPENDED = {"errors": {"access": "Your account is suspended, check on https://dashboard.api-football.com."}, "response": []}


def test_suspended_account_trips_the_breaker_for_collector_and_live(keyed, monkeypatch):
    """Production 2026-12-08 14:47 UTC: every call answered 'Your account is suspended'; live kept calling every 20 min."""
    from fil import apif_collect
    from fil.apif_collect import Client, blocked_until, collect
    from fil.collect import register_all
    from fil.engine_b import live
    from fil.providers.base import ProviderError

    register_all()
    calls = []

    def suspended(path, params):
        calls.append(path)
        return 200, SUSPENDED

    out = collect(NOW, Client(suspended))
    assert "account refused" in out["stopped"] and calls == ["/status"]
    assert blocked_until(NOW) == NOW + apif_collect.BLOCK_BACKOFF
    register_all()  # a process without the key re-registers providers: the breaker must survive
    # while blocked: neither the collector nor live polling makes a request
    calls.clear()
    assert "backing off" in collect(NOW.replace(hour=8), Client(suspended))["skipped"] and calls == []
    monkeypatch.setattr(apif_collect, "utcnow", lambda: NOW.replace(hour=9))
    with pytest.raises(ProviderError, match="backing off"):
        live.APIFootballLive()._get("/fixtures", {"live": "all"})
    # after the back-off one attempt is allowed again
    assert blocked_until(NOW + apif_collect.BLOCK_BACKOFF) is None


def test_live_marks_the_account_blocked(keyed, monkeypatch):
    import httpx

    from fil.apif_collect import blocked_until
    from fil.collect import register_all
    from fil.engine_b import live
    from fil.providers.base import ProviderError

    register_all()

    class R:
        status_code, headers = 200, {}

        @staticmethod
        def json():
            return SUSPENDED

    class C:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, *a, **k):
            return R()

    monkeypatch.setattr(httpx, "Client", C)
    with pytest.raises(ProviderError, match="account refused"):
        live.APIFootballLive()._get("/fixtures", {"live": "all"})
    assert blocked_until() is not None


def test_a_refusal_makes_the_live_run_save_the_database(keyed):
    """Production 2026-12-31: live runs got the refusal but made no new records, so the database was not saved, the
    breaker was forgotten and the next live run asked again (10 requests instead of one)."""
    import json

    from fil.apif_collect import BLOCK_BACKOFF, mark_blocked
    from fil.collect import register_all
    from fil.config import settings
    from fil.integrity import guard_replace, manifest

    register_all()
    mark_blocked("live /fixtures: access: suspended", NOW)
    first = manifest()
    assert manifest() == first  # nothing new: the live run still skips the upload
    mark_blocked("live /fixtures: access: suspended", NOW + BLOCK_BACKOFF)
    second = manifest()
    assert second != first  # the workflow compares the two manifests and uploads the database when they differ
    assert guard_replace(str(settings.db_path), json.dumps(first))[0]  # and the guard accepts it
