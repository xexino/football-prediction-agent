"""The owner's "Place a bet" page: its data feed and the formation collector. Club pages below are made up."""
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from fil import jobs, pipeline, play, shapes
from fil.db import (BankrollTransaction, EBBet, Fixture, InjuryClub, Prediction, Team, TeamShape, VirtualBet, session_scope)
from fil.engine_b import pipeline as pb
from fil.ingest import ingest_records
from fil.providers.base import FetchResult, ProviderError
from fil.providers.starting11 import Starting11, parse_shape
from fil.timeutil import utcnow
from tests.test_system import _league_with_upcoming, rec


def club(shape="4-2-3-1", used=26, of=30, shares=(("4-2-3-1", 87), ("4-3-3", 13))):
    rows = "".join(f"<div><span>{s}</span><div><div></div></div><span>{p}<!-- -->%</span></div>" for s, p in shares)
    return (f'<script>"4-4-2"</script><section><div>Formation tendency</div><div><span>{shape}</span><span>most-used · <!-- -->{used}<!-- --> of last '
            f"<!-- -->{of}</span></div><div>{rows}</div></section>")


class Fake(Starting11):
    def __init__(self, page=None, robots="User-agent: *\nAllow: /\n"):
        super().__init__()
        self.page, self.robots, self.urls = page or club(), robots, []

    def get(self, url, params=None, ttl=None, retries=3):
        self.urls.append(url)
        return FetchResult(self.robots if url.endswith("robots.txt") else self.page, url, utcnow())


def _slugs(fid):
    with session_scope() as s:
        f = s.get(Fixture, fid)
        for t in (f.home_team_id, f.away_team_id):
            n = s.get(Team, t).name
            s.add(InjuryClub(source="starting11", report_date="2026-12-25", comp_code="ENG1", team_id=t, team_name=n,
                             team_slug=n.lower().replace(" ", "-")))


def test_parse_shape():
    assert parse_shape(club()) == {"shape": "4-2-3-1", "used": 26, "of_last": 30, "others": [["4-3-3", 13]]}


@pytest.mark.parametrize("bad", ["<html>new layout</html>", club(used=31), club(used=10),
                                 club(shape="4-2-3-2", shares=(("4-2-3-2", 87),)), club(shape="4-4-2")])
def test_inconsistent_club_page_is_rejected(bad):
    with pytest.raises(ProviderError):
        parse_shape(bad)


def test_shapes_read_only_clubs_that_play_soon_and_only_every_few_days(db):
    fid = _league_with_upcoming(db)
    assert shapes.collect(client=Fake()) == {"skipped": "all formations are recent"}  # no page known yet: nothing fetched
    _slugs(fid)
    f = Fake()
    assert shapes.collect(client=f) == {"stored": 2, "left": 0, "errors": []} and len(f.urls) == 3
    assert "skipped" in shapes.collect(client=f) and len(f.urls) == 3
    blocked = Fake(robots="User-agent: *\nAllow: /\nDisallow: /team-0\n")
    with session_scope() as s:
        s.query(TeamShape).delete()
    assert "no longer allows" in shapes.collect(client=blocked)["errors"][0] and len(blocked.urls) == 1
    assert shapes.collect(client=Fake("<html></html>"))["stored"] == 0


def test_jobs_run_the_formations_after_the_injuries():
    for steps in (jobs._steps_daily, jobs._steps_results):
        names = [n for n, *_ in steps()]
        assert names.index("injuries") < names.index("shapes")


def test_play_feed_has_predictions_prices_and_stats_and_writes_nothing(db):
    fid = _league_with_upcoming(db)
    pipeline.predict_upcoming(pipeline.get_engine(force=True))
    pb._CACHE.clear()
    pb.predict_upcoming()
    _slugs(fid)
    shapes.collect(client=Fake())
    with session_scope() as s:
        count = lambda: [s.scalar(select(func.count()).select_from(t)) for t in (VirtualBet, EBBet, Prediction, BankrollTransaction)]  # noqa: E731
        before = count()
        d = play.payload(s, utcnow())
        assert count() == before
    m = d["matches"][0]
    assert (d["start"], d["stake"], d["void_hours"]) == (500.0, 10.0, 48) and [x["id"] for x in d["matches"]] == [fid]
    assert m["prices"] == {"home": 2.1, "draw": 3.4, "away": 3.5, "over": 1.9, "under": 1.95, "bookmaker": "Bet365", "at": m["prices"]["at"]}
    for e in (m["a"], m["b"]):
        assert abs(e["home"] + e["draw"] + e["away"] - 1) < 0.01 and 0 < e["over"] < 1 and len(e["goals"]) == 2
    t = m["teams"]["home"]
    assert t["shape"]["shape"] == "4-2-3-1" and (t["shape"]["used"], t["shape"]["of"]) == (26, 30)
    assert set(t["last5"]) <= set("WDL") and t["points"] <= 3 * t["played"]
    assert d["fixtures"][fid][3:] == ["scheduled", None, None]


def test_result_is_published_only_when_an_engine_bet_could_settle(db):
    ko = utcnow() - timedelta(hours=3)
    ingest_records([rec("Alfa", "Beta", ko)], "football_data_uk")
    ingest_records([rec("Alfa", "Beta", ko, status="finished", hg=2, ag=1)], "thesportsdb")
    with session_scope() as s:
        fid = s.scalars(select(Fixture)).one().id
        assert play.payload(s, utcnow())["fixtures"][fid][3:] == ["finished", None, "2-1"]  # one live source: shown, but
        assert play.payload(s, utcnow() + timedelta(days=2))["fixtures"][fid][4] == "2-1"    # it settles later, like the engines


def test_season_figures():
    assert play._season([(1, 0), (0, 0), (0, 2), (3, 1), (2, 2), (1, 0)]) == {
        "played": 6, "points": 11, "last5": "DLWDW", "scored": 1.2, "conceded": 0.8}
    assert play._season([])["scored"] is None
