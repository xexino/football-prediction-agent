"""Reliability, integrity, health and full-lifecycle tests."""
import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select

from fil.db import BankrollTransaction, DataSource, Fixture, JobRun, Prediction, VirtualBet, session_scope
from fil.ingest import ingest_records, validate
from fil.timeutil import utcnow
from tests.test_system import _force_bet, _league_with_upcoming, rec


# ------------------------------------------------------------------ integrity & persistence guard
def test_integrity_detects_broken_bankroll_chain(db):
    from fil.integrity import check_database

    fid, ids = _force_bet(db)
    assert check_database()["ok"]
    import sqlite3

    con = sqlite3.connect(str(db))
    con.execute("DROP TRIGGER trg_bankroll_transactions_noupdate")
    con.execute("UPDATE bankroll_transactions SET balance_after = balance_after + 5 WHERE tx_type='stake'")
    con.commit()
    con.close()
    res = check_database()
    assert not res["ok"]
    assert any("bankroll chain" in p for p in res["problems"])
    assert any("missing immutability triggers" in p for p in res["problems"])


def test_guard_refuses_shrinking_ledger(db):
    from fil.integrity import guard_replace, manifest

    _force_bet(db)
    big = manifest()
    ok, why = guard_replace(str(db), json.dumps(big))
    assert ok, why
    bigger = dict(big, predictions=big["predictions"] + 5)
    ok, why = guard_replace(str(db), json.dumps(bigger))
    assert not ok and "shrink" in why


def test_backup_verification_catches_corruption(db, tmp_path):
    import gzip

    from fil.backup import verify_backup

    ingest_records([rec()], "football_data_uk")
    bad = tmp_path / "bad.db.gz"
    with gzip.open(bad, "wb") as g:
        g.write(b"this is not a sqlite database" * 100)
    with pytest.raises(Exception):
        res = verify_backup(bad)
        assert not res["ok"]
        raise AssertionError("corrupt")


# ------------------------------------------------------------------ data validation
@pytest.mark.parametrize("kw,problem", [
    (dict(status="finished", hg=-1, ag=0, ko=utcnow() - timedelta(days=1)), "invalid final score"),
    (dict(status="finished", hg=25, ag=0, ko=utcnow() - timedelta(days=1)), "invalid final score"),
    (dict(status="finished", hg=1, ag=0, ko=utcnow() + timedelta(days=3)), "has not started"),
    (dict(home="Same", away="same"), "identical team"),
    (dict(ko=utcnow() + timedelta(days=900)), "implausible kickoff"),
])
def test_invalid_records_rejected(db, kw, problem):
    r = rec(**{k: v for k, v in kw.items() if k in ("home", "away", "ko", "status", "hg", "ag")})
    assert problem in (validate(r) or "")
    out = ingest_records([r], "football_data_uk")
    assert out.get("invalid_records") == 1
    with session_scope() as s:
        assert s.scalars(select(Fixture)).all() == []


# ------------------------------------------------------------------ provider reliability
class _FakeResp:
    def __init__(self, code, text="", headers=None):
        self.status_code, self.content, self.headers = code, text.encode(), headers or {}
        self.url = "https://example.test/x"


def _client_returning(responses, calls):
    class C:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, params=None):
            calls.append(url)
            r = responses.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
    return C


def test_http_429_then_success(db, monkeypatch, tmp_path):
    from fil.providers import base

    calls = []
    monkeypatch.setattr(base.httpx, "Client", _client_returning([_FakeResp(429, headers={"Retry-After": "0"}),
                                                                 _FakeResp(200, "ok")], calls))
    monkeypatch.setattr(base.time, "sleep", lambda s: None)
    p = base.Provider()
    p.cache_dir = tmp_path
    assert p.get("https://example.test/x", ttl=0).text == "ok"
    assert len(calls) == 2


def test_timeout_falls_back_to_stale_cache(db, monkeypatch, tmp_path):
    from fil.providers import base

    calls = []
    monkeypatch.setattr(base.time, "sleep", lambda s: None)
    p = base.Provider()
    p.cache_dir = tmp_path
    monkeypatch.setattr(base.httpx, "Client", _client_returning([_FakeResp(200, "fresh")], calls))
    p.get("https://example.test/y", ttl=0)
    monkeypatch.setattr(base.httpx, "Client", _client_returning([httpx.ReadTimeout("t")] * 3, calls))
    res = p.get("https://example.test/y", ttl=0)
    assert res.text == "fresh" and res.from_cache  # labelled as cached, not presented as new


def test_unavailable_provider_without_cache_raises(db, monkeypatch, tmp_path):
    from fil.providers import base

    monkeypatch.setattr(base.time, "sleep", lambda s: None)
    monkeypatch.setattr(base.httpx, "Client", _client_returning([httpx.ConnectError("down")] * 3, []))
    p = base.Provider()
    p.cache_dir = tmp_path
    with pytest.raises(base.ProviderError):
        p.get("https://example.test/z", ttl=0)


def test_malformed_responses_raise_provider_error(db, monkeypatch):
    from fil.providers.base import FetchResult, ProviderError
    from fil.providers.footballdata_uk import FootballDataUK
    from fil.providers.others import TheSportsDB

    monkeypatch.setattr(TheSportsDB, "get", lambda self, url, params=None, ttl=None: FetchResult("<html>oops", url, utcnow()))
    with pytest.raises(ProviderError):
        TheSportsDB().league_events("ENG1")
    monkeypatch.setattr(FootballDataUK, "get", lambda self, url, params=None, ttl=None: FetchResult("<!DOCTYPE html><p>maintenance", url, utcnow()))
    with pytest.raises(ProviderError):
        FootballDataUK().main_league_results("E0", "2627")


def test_circuit_breaker_opens_and_resets(db):
    from fil.collect import provider

    p = provider("thesportsdb")
    for _ in range(3):
        p.mark_error("boom")
    assert p.circuit_open()
    p.mark_success()
    assert not p.circuit_open()


def test_collect_fixtures_skips_open_circuit(db, monkeypatch):
    from fil import collect
    from fil.providers.footballdata_uk import FootballDataUK
    from fil.providers.others import TheSportsDB

    monkeypatch.setattr(FootballDataUK, "upcoming_fixtures", lambda self, ttl=1800: [])
    called = []
    monkeypatch.setattr(TheSportsDB, "league_events", lambda self, c: called.append(c) or [])
    t = collect.provider("thesportsdb")
    for _ in range(3):
        t.mark_error("x")
    out = collect.collect_fixtures()
    assert out["thesportsdb"] == {"skipped": "circuit open"} and called == []


# ------------------------------------------------------------------ health model
def test_health_states(db, monkeypatch):
    from fil import health, jobs

    h = health.compute()
    assert h["components"]["predictions"]["state"] == "UNKNOWN"
    monkeypatch.setitem(jobs.JOBS, "fixtures_odds", lambda: [("predict", lambda: {}, True), ("settle", lambda: {}, True)])
    jobs.run_job("fixtures_odds")
    h = health.compute()
    assert h["components"]["predictions"]["state"] == "HEALTHY"
    assert h["components"]["database"]["state"] == "HEALTHY"
    later = utcnow() + timedelta(hours=40)
    h = health.compute(now=later)
    assert h["components"]["predictions"]["state"] == "STALE"
    assert h["overall"] in ("STALE", "FAILED")
    monkeypatch.setitem(jobs.JOBS, "bad", lambda: [("settle", lambda: 1 / 0, True)])
    jobs.run_job("bad")
    assert health.compute()["components"]["last_run"]["state"] == "FAILED"


def test_health_collection_failed_when_provider_erroring(db):
    from fil import health
    from fil.collect import provider

    p = provider("football_data_uk")
    p.mark_error("down")
    assert health.compute()["components"]["collection"]["state"] == "FAILED"


# ------------------------------------------------------------------ explanations
def test_explanation_built_from_model_factors(db):
    from fil import pipeline

    _league_with_upcoming(db)
    pipeline.predict_upcoming(pipeline.get_engine(force=True))
    with session_scope() as s:
        p = s.scalars(select(Prediction)).one()
        ex = p.inputs["explanation"]
        assert ex["summary"].startswith("Most likely outcome")
        assert len(ex["main_factors"]) == 3
        names = {f["factor"] for f in ex["all_factors"]}
        assert "Home advantage" in names and any("attack rating" in n for n in names)
        assert any("team news" in m for m in ex["missing"])
        assert "NOT treated as a signal" in " ".join(ex["missing"])


# ------------------------------------------------------------------ full lifecycle (no mocks of core components)
def test_full_lifecycle_to_dashboard_export(db, tmp_path, monkeypatch):
    """fixture discovery -> prediction -> virtual bet -> result -> settlement -> analytics -> export."""
    from fil import cli, pipeline
    from fil.betting import settle_pending
    from fil.integrity import check_database
    from fil.stats import summary

    fid, ids = _force_bet(db)
    with session_scope() as s:
        ko = s.get(Fixture, fid).kickoff_utc
    from tests.test_system import after_kickoff

    after_kickoff(monkeypatch, ko)
    ingest_records([rec("Team 0", "Team 1", ko, status="finished", hg=3, ag=0)], "football_data_uk")
    from fil import betting

    out = settle_pending()
    assert out["settled"] == len(ids)
    pipeline.evaluate_predictions()
    sm = summary()
    assert sm["settled"] == len(ids) and sm["bets"] == len(ids)
    assert sm["prediction_metrics"]["evaluated"] == 1
    assert check_database()["ok"]
    # second settlement pass is a no-op (idempotent)
    assert settle_pending()["settled"] == 0
    site = tmp_path / "site"
    cli.export_static(site)
    data = json.loads((site / "data" / "bets.json").read_text())
    b = data["items"][0]
    assert b["bankroll_before"] is not None and b["bankroll_after_settlement"] is not None
    assert json.loads((site / "data" / "health_detail.json").read_text())["components"]["database"]["state"] == "HEALTHY"
    for f in (site / "data").glob("*.json"):
        txt = f.read_text()
        assert "FIL_ADMIN_TOKEN" not in txt and "apiKey=" not in txt  # no secrets in exports


def test_summary_survives_result_conflict_after_evaluation(db, monkeypatch, tmp_path):
    """Council 2026-12-02 00:50: Coventry–Ipswich was evaluated on a single-source 1-0, then a second source said 2-0;
    the conflict withheld the score and summary() (daily report + dashboard export) crashed on None > None."""
    from fil import pipeline
    from fil.stats import summary
    from tests.test_system import after_kickoff

    fid, _ = _force_bet(db)
    with session_scope() as s:
        ko = s.get(Fixture, fid).kickoff_utc
    after_kickoff(monkeypatch, ko)
    ingest_records([rec("Team 0", "Team 1", ko, status="finished", hg=1, ag=0)], "thesportsdb")
    assert pipeline.evaluate_predictions()["evaluated"] == 1
    ingest_records([rec("Team 0", "Team 1", ko, status="finished", hg=2, ag=0)], "football_data_uk")
    with session_scope() as s:
        assert s.get(Fixture, fid).result_conflict
    sm = summary()  # must not raise
    assert sm["prediction_metrics"]["evaluated"] == 0  # no verified score: left out until the sources agree
    from fil import cli
    from fil.reports import daily_report

    daily_report()
    cli.export_static(tmp_path / "site")  # the whole dashboard export must survive a conflict too


def test_evaluation_follows_a_corrected_score(db, monkeypatch):
    """A prediction scored on a single-source 1-1 that later becomes a verified 2-1 is re-scored (evaluation columns
    only; the prediction itself is immutable). Council cycle 2026-12-02 12:50."""
    import math

    from fil import pipeline
    from fil.db import Prediction
    from tests.test_system import after_kickoff

    fid, _ = _force_bet(db)
    with session_scope() as s:
        ko = s.get(Fixture, fid).kickoff_utc
    after_kickoff(monkeypatch, ko)
    ingest_records([rec("Team 0", "Team 1", ko, status="finished", hg=1, ag=1)], "thesportsdb")
    pipeline.evaluate_predictions()
    ingest_records([rec("Team 0", "Team 1", ko, status="finished", hg=2, ag=1)], "football_data_uk")   # conflict
    assert pipeline.evaluate_predictions()["evaluated"] == 0          # nothing re-scored while withheld
    ingest_records([rec("Team 0", "Team 1", ko, status="finished", hg=2, ag=1)], "thesportsdb")       # corrected
    out = pipeline.evaluate_predictions()
    assert out["re_evaluated"] == 1
    with session_scope() as s:
        p = s.scalars(select(Prediction).where(Prediction.fixture_id == fid, Prediction.revision == 0)).one()
        assert p.eval_logloss == round(-math.log(max(p.probs["1X2"]["home"], 1e-9)), 5)
    assert pipeline.evaluate_predictions() == {"evaluated": 0, "re_evaluated": 0}   # idempotent


def _clock(monkeypatch, t):
    import fil.betting
    import fil.engine_b.betting

    monkeypatch.setattr(fil.betting, "utcnow", lambda: t)
    monkeypatch.setattr(fil.engine_b.betting, "utcnow", lambda: t)


def _obs(fid, source, hg, ag, at, status="finished"):
    from fil.db import ResultObservation
    from fil.ingest import reconcile

    with session_scope() as s:
        s.add(ResultObservation(fixture_id=fid, source=source, status=status, home_goals=hg, away_goals=ag, retrieved_at=at))
        s.flush()
        reconcile(s, s.get(Fixture, fid))


def test_premature_live_source_final_is_not_settled(db, monkeypatch):
    """Council 2026-12-02 18:50: football-data.org said 'finished' 2-3, then corrected to 2-2 twenty minutes later.
    A single live-source score settles only after standing unchanged for SETTLE_GRACE; a correction restarts it."""
    from fil.betting import settle_pending
    from fil.db import VirtualBet

    fid, ids = _force_bet(db)
    with session_scope() as s:
        ko = s.get(Fixture, fid).kickoff_utc
    t = ko + timedelta(hours=2)
    _obs(fid, "football_data_org", 2, 3, t)
    _clock(monkeypatch, t + timedelta(minutes=5))
    assert settle_pending()["settled"] == 0                                   # premature final: wait
    _obs(fid, "football_data_org", 2, 2, t + timedelta(minutes=20))           # the provider corrects itself
    _clock(monkeypatch, t + timedelta(hours=6, minutes=19))
    assert settle_pending()["settled"] == 0                                   # 2-2 only 5 h 59 old
    _clock(monkeypatch, t + timedelta(hours=6, minutes=20))                   # exactly SETTLE_GRACE
    assert settle_pending()["settled"] == len(ids)
    with session_scope() as s:
        from fil.db import Settlement
        assert {(x.home_goals, x.away_goals) for x in s.scalars(select(Settlement))} == {(2, 2)}
        assert all(b.status != "pending" for b in s.scalars(select(VirtualBet)))


def test_two_agreeing_sources_or_post_match_source_settle_at_once(db, monkeypatch):
    from fil.betting import settle_pending

    fid, ids = _force_bet(db)
    with session_scope() as s:
        ko = s.get(Fixture, fid).kickoff_utc
    t = ko + timedelta(hours=2)
    _obs(fid, "football_data_org", 1, 0, t)
    _obs(fid, "thesportsdb", 1, 0, t + timedelta(minutes=1))
    _clock(monkeypatch, t + timedelta(minutes=30))
    assert settle_pending()["settled"] == 0                                   # two feeds may copy one early score
    _clock(monkeypatch, t + timedelta(minutes=60))
    assert settle_pending()["settled"] == len(ids)                            # confirmed by two sources, 1 h old
    from fil.ingest import result_settleable
    with session_scope() as s:
        f = s.get(Fixture, fid)
        f.result_source = "football_data_uk"
        assert result_settleable(s, f, t)[0]                                   # post-match file: no wait


def test_engine_b_waits_for_confirmation_too(db, monkeypatch):
    from fil.engine_b.betting import settle_pending as settle_b
    from fil.ingest import result_settleable

    fid, _ = _force_bet(db)
    with session_scope() as s:
        ko = s.get(Fixture, fid).kickoff_utc
    t = ko + timedelta(hours=2)
    _obs(fid, "thesportsdb", 0, 0, t)
    with session_scope() as s:
        assert not result_settleable(s, s.get(Fixture, fid), t + timedelta(hours=5))[0]
        assert result_settleable(s, s.get(Fixture, fid), t + timedelta(hours=6))[0]
    _clock(monkeypatch, t + timedelta(hours=1))
    assert settle_b()["settled"] == 0                                         # no EB bet here: path runs cleanly


def test_settleable_extra_time_and_missing_reports(db):
    """AET: only the 90-minute report counts (another source's 120-minute score is ignored); a finished fixture with
    no recorded report still settles once kick-off is SETTLE_GRACE in the past."""
    from fil.ingest import result_settleable

    fid, _ = _force_bet(db)
    with session_scope() as s:
        ko = s.get(Fixture, fid).kickoff_utc
    t = ko + timedelta(hours=2, minutes=30)
    _obs(fid, "football_data_org", 1, 1, t, status="finished_aet")
    _obs(fid, "thesportsdb", 2, 1, t + timedelta(minutes=5))                 # includes extra time
    with session_scope() as s:
        f = s.get(Fixture, fid)
        assert (f.home_goals, f.away_goals) == (1, 1) and not f.result_conflict
        assert not result_settleable(s, f, t + timedelta(hours=5))[0]
        assert result_settleable(s, f, t + timedelta(hours=6))[0]
    with session_scope() as s:  # a finished fixture without any recorded report
        from fil.db import Competition, Team
        comp = s.scalars(select(Competition).where(Competition.code == "ENG1")).one()
        h, a = Team(name="Lonely H", country="England"), Team(name="Lonely A", country="England")
        s.add_all([h, a]); s.flush()
        bare = Fixture(competition_id=comp.id, home_team_id=h.id, away_team_id=a.id, kickoff_utc=ko,
                       match_date=ko.strftime("%Y-%m-%d"), first_seen_source="football_data_org", status="finished",
                       home_goals=0, away_goals=0, result_source="football_data_org")
        s.add(bare); s.flush()
        assert not result_settleable(s, bare, ko + timedelta(hours=5))[0]
        assert result_settleable(s, bare, ko + timedelta(hours=6))[0]


def test_bets_export_flags_awaiting_confirmation(db, monkeypatch):
    """Council 2026-12-03 00:50 (display only): a pending bet on a finished match whose single live-source score is
    not yet trusted is exported with awaiting_confirmation {score, source, reason}; once settleable the flag clears."""
    import fil.api
    from fil.api import bets

    fid, ids = _force_bet(db)
    with session_scope() as s:
        ko = s.get(Fixture, fid).kickoff_utc
    t = ko + timedelta(hours=2)
    _clock(monkeypatch, t - timedelta(hours=3))
    monkeypatch.setattr(fil.api, "utcnow", lambda: t - timedelta(hours=3))
    assert all(b["awaiting_confirmation"] is None for b in bets(limit=500)["items"])     # not played yet
    _obs(fid, "football_data_org", 2, 1, t)
    monkeypatch.setattr(fil.api, "utcnow", lambda: t + timedelta(minutes=10))
    items = [b for b in bets(limit=500)["items"] if b["id"] in ids]
    assert items and all(b["status"] == "pending" for b in items)
    assert all(b["awaiting_confirmation"]["score"] == "2-1" for b in items)
    assert all("waiting" in b["awaiting_confirmation"]["reason"] for b in items)
    monkeypatch.setattr(fil.api, "utcnow", lambda: t + timedelta(hours=7))
    assert all(b["awaiting_confirmation"] is None for b in bets(limit=500)["items"])     # settleable: next run settles it


def test_engine_b_ledger_flags_awaiting_confirmation(db, monkeypatch):
    from fil import api_b
    from fil.db import EBBet, EBPrediction, EBModelVersion
    from fil.engine_b.betting import ensure_bankroll

    fid, _ = _force_bet(db)
    with session_scope() as s:
        ko = s.get(Fixture, fid).kickoff_utc
        ensure_bankroll(s)
        mv = EBModelVersion(name="eb-test", version="0", description="", params={}, features=[])
        s.add(mv); s.flush()
        p = EBPrediction(fixture_id=fid, model_version_id=mv.id, created_at=ko - timedelta(days=1), kickoff_utc=ko,
                         data_cutoff=ko - timedelta(days=1), revision=0, markets={}, score_matrix=[], features={},
                         confidence=60, data_quality=80, unavailable={}, report={}, inputs_hash="x")
        s.add(p); s.flush()
        s.add(EBBet(prediction_id=p.id, fixture_id=fid, model_version_id=mv.id, mode="prematch", market="OU25",
                    selection="over", line=2.5, price=2.0, bookmaker="B365", stake=10.0, model_prob=0.55,
                    market_prob=0.5, ev=0.05, reason="t", data_quality=80, created_at=ko - timedelta(days=1), kickoff_utc=ko))
    t = ko + timedelta(hours=2)
    _obs(fid, "thesportsdb", 1, 1, t)
    monkeypatch.setattr(api_b, "utcnow", lambda: t + timedelta(hours=1))
    led = api_b.performance()["ledger"]
    fx = led[0]["fixture"]  # the "Your bets" page needs who plays, when, and the score
    assert set(fx) == {"id", "home", "away", "kickoff_utc", "status", "score"} and fx["home"] and fx["kickoff_utc"].endswith("Z")
    assert "line" in led[0]
    assert led[0]["settled_at"] is None  # "Council news" dates a bet by it
    assert led[0]["status"] == "pending" and led[0]["awaiting_confirmation"]["score"] == "1-1"
    monkeypatch.setattr(api_b, "utcnow", lambda: t + timedelta(hours=6))
    assert api_b.performance()["ledger"][0]["awaiting_confirmation"] is None


def test_engine_b_no_bet_scan_replays_unchanged_rules(db, monkeypatch):
    """Council 2026-12-03 06:50 (display only): the Engine B page explains NO BET — matches scanned, how many had no
    odds / no O/U 2.5 price, how many qualified, and the best edge blocked only by the +3 % minimum."""
    from fil import api_b
    from fil.db import EBModelVersion, EBPrediction, OddsObservation
    from fil.engine_b import betting

    # the synthetic league is ENG1; this test is about the edge scan, so ENG1 is put on the betting list here
    # (the league list itself is covered by test_engine_b_no_bet_scan_applies_league_list)
    monkeypatch.setattr(betting.RISK, "competitions", ("ENG1",))
    monkeypatch.setattr(betting.RISK, "strategy", "value")  # this test covers the O/U 2.5 value scan

    fid = _league_with_upcoming(db)
    now = utcnow()
    with session_scope() as s:
        fx = s.get(Fixture, fid)
        ko = fx.kickoff_utc
        mv = EBModelVersion(name="eb-test", version="0", description="", params={}, features=[])
        s.add(mv); s.flush()
        o = OddsObservation(fixture_id=fid, source="football_data_uk", bookmaker="PS", kind="pre_match",
                            retrieved_at=now - timedelta(hours=1), source_url="test", is_current=True,
                            home=2.0, draw=3.4, away=3.8, over25=2.10, under25=1.80, content_hash="h1")
        s.add(o); s.flush()

        def pred(over, odds_ids, rev):
            s.add(EBPrediction(fixture_id=fid, model_version_id=mv.id, created_at=now, kickoff_utc=ko,
                               data_cutoff=now, revision=rev, markets={"OU25": {"over": over, "under": 1 - over}},
                               score_matrix=[], features={"_odds_ids": odds_ids}, confidence=70, data_quality=80,
                               unavailable={}, report={}, inputs_hash=f"x{rev}"))
            s.flush()

        pred(0.50, [], 0)                       # older revision, no odds: superseded by the latest
        pred(0.60, [o.id], 1)                   # edge ≈ +4.2 % ≥ +3 %: qualifies
        scan = api_b.no_bet_scan(s, now)
        up = scan["upcoming"] if ko >= now else scan["recent"]
        assert (up["matches"], up["without_odds"], up["priced"], up["qualified"]) == (1, 0, 1, 1)
        assert up["best_clean_edge"]["selection"] == "over" and up["best_clean_edge"]["ev"] >= 0.03
        assert scan["min_edge"] == 0.03 and scan["markets"] == ["OU25"]
        pred(0.50, [o.id], 2)                   # model now agrees with the market: no edge, no selection
        up = api_b.no_bet_scan(s, now)["upcoming" if ko >= now else "recent"]
        assert up["qualified"] == 0 and up["best_clean_edge"]["ev"] < 0.03
        pred(0.50, [], 3)                       # latest revision saw no odds
        up = api_b.no_bet_scan(s, now)["upcoming" if ko >= now else "recent"]
        assert (up["without_odds"], up["priced"], up["best_clean_edge"]) == (1, 0, None)


def test_bets_export_carries_the_rule_ev(db):
    """Council 2026-12-05 (display only): Engine A qualifies on ValueAssessment.ev_conservative; the export carries it
    as ev_rule next to the model-only ev (bet #7 Alloa–Cove: model -3.6 %, rule +2.5 %)."""
    from fil.api import bets, overview
    from fil.db import ValueAssessment

    _force_bet(db)
    items = bets(limit=500)["items"]
    assert items
    with session_scope() as s:
        for b in items:
            vb = s.get(VirtualBet, b["id"])
            assert b["ev_rule"] == s.get(ValueAssessment, vb.value_assessment_id).ev_conservative
            assert b["ev"] == vb.ev
    assert all("ev_rule" in o for o in overview()["opportunities"])


def test_engine_b_no_bet_scan_applies_league_list(db):
    """Owner decision 2026-12-22: the NO BET scan replays the league betting list too (ENG1 is not on it)."""
    from fil import api_b
    from fil.db import EBModelVersion, EBPrediction, OddsObservation

    fid = _league_with_upcoming(db)
    now = utcnow()
    with session_scope() as s:
        ko = s.get(Fixture, fid).kickoff_utc
        mv = EBModelVersion(name="eb-test", version="0", description="", params={}, features=[])
        s.add(mv); s.flush()
        o = OddsObservation(fixture_id=fid, source="football_data_uk", bookmaker="PS", kind="pre_match",
                            retrieved_at=now - timedelta(hours=1), source_url="test", is_current=True,
                            home=2.0, draw=3.4, away=3.8, over25=2.10, under25=1.80, content_hash="h1")
        s.add(o); s.flush()
        s.add(EBPrediction(fixture_id=fid, model_version_id=mv.id, created_at=now, kickoff_utc=ko, data_cutoff=now,
                           revision=0, markets={"OU25": {"over": 0.60, "under": 0.40}}, score_matrix=[],
                           features={"_odds_ids": [o.id]}, confidence=70, data_quality=80, unavailable={}, report={},
                           inputs_hash="x0"))
        s.flush()
        scan = api_b.no_bet_scan(s, now)
        up = scan["upcoming"] if ko >= now else scan["recent"]
        assert up["priced"] == 1 and up["qualified"] == 0
        assert up["best_clean_edge"] is None  # blocked by the league list, not only by the edge minimum
        assert scan["competitions"] == ["POR1", "SCO1", "TUR1"]


def test_engine_b_scan_names_big_favourite_blocked_by_price(db, monkeypatch):
    """Council 2026-12-24: the page said "cleared the +3.0% minimum edge" for a strategy without an edge minimum, and
    never told the owner why a huge favourite (Porto @ 1.08, below the 1.15 floor) gets no bet. Display only."""
    from fil import api_b
    from fil.db import EBBet, EBModelVersion, EBPrediction, OddsObservation
    from fil.engine_b import betting

    fid = _league_with_upcoming(db)  # an ENG1 fixture
    now = utcnow()
    with session_scope() as s:
        ko = s.get(Fixture, fid).kickoff_utc
        mv = EBModelVersion(name="eb-test", version="0", description="", params={}, features=[])
        s.add(mv); s.flush()
        ids = []
        for bk in ("B365", "BFE"):
            o = OddsObservation(fixture_id=fid, source="football_data_uk", bookmaker=bk, kind="pre_match",
                                retrieved_at=now - timedelta(hours=1), source_url="test", is_current=True,
                                home=1.08, draw=11.0, away=19.0, content_hash=f"h-{bk}")
            s.add(o); s.flush(); ids.append(o.id)
        s.add(EBPrediction(fixture_id=fid, model_version_id=mv.id, created_at=now, kickoff_utc=ko, data_cutoff=now,
                           revision=0, markets={"1X2": {"home": 0.87, "draw": 0.09, "away": 0.04}}, score_matrix=[],
                           features={"_odds_ids": ids}, confidence=90, data_quality=100, unavailable={}, report={},
                           inputs_hash="x0"))
        s.flush()
        window = lambda: api_b.no_bet_scan(s, now)["upcoming" if ko >= now else "recent"]  # noqa: E731
        up = window()  # ENG1 is not a betting league: nothing to explain there
        assert up["in_betting_leagues"] == 0 and up["blocked_favourites"] == []
        monkeypatch.setattr(betting.RISK, "competitions", ("ENG1",))
        up = window()
        assert up["in_betting_leagues"] == 1 and up["qualified"] == 0
        [b] = up["blocked_favourites"]
        assert b["selection"] == "home" and b["price"] == 1.08 and b["reasons"] == ["odds 1.08 < 1.15"]
        assert s.scalar(select(func.count(EBBet.id))) == 0  # the scan never places anything
