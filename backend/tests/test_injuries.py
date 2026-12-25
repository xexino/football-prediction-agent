"""Injury counts (owner request 2026-12-25). Pages below are made up; only the markup follows the real site."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from fil import injuries, jobs
from fil.db import DataSource, Fixture, InjuryClub, InjuryDay, Prediction, Team, TeamAlias, VirtualBet, session_scope
from fil.providers.base import FetchResult, ProviderError
from fil.providers.starting11 import LEAGUES, Starting11, parse_league, robots_allows
from fil.timeutil import utcnow
from tests.test_system import _league_with_upcoming

EMPTY = "<main><h2>No current injuries</h2><p>No injuries or suspensions reported in <!-- -->Some League<!-- --> right now.</p></main>"
ROBOTS = "User-agent: *\nAllow: /\nDisallow: /admin/\n"


def li(name, pos, why, status, extra=""):
    return (f'<li class="x"><span aria-hidden="true">9</span><div><div><a href="/player/{name.lower()}">{name}</a><span class="p">{pos}</span></div>'
            f'<p class="r">{why}</p></div><div><span><svg><path d="M1"></path></svg>{status}</span>{extra}</div></li>')


def page(clubs: dict, totals=None, across=None):
    n = {k: sum(r.count(f"{k}</span>") for rows in clubs.values() for r in rows) for k in ("Out", "Doubtful", "Suspended")}
    t = totals or (n["Out"], n["Doubtful"], n["Suspended"])
    arts = "".join(f'<article id="club-{name.lower().replace(" ", "-")}" class="c"><h3 class="h">{name}</h3><ul>{"".join(rows)}</ul></article>'
                   for name, rows in clubs.items())
    return (f"<script>var x='<li>not data</li>'</script><p>{sum(t)}<!-- --> Test player<!-- -->s are currently out, doubtful or suspended across "
            f"<!-- -->{across or len(clubs)}<!-- --> club<!-- -->s.</p><b>{t[0]}</b> Out <b>{t[1]}</b> Doubtful <b>{t[2]}</b> Suspended{arts}")


class Fake(Starting11):
    def __init__(self, pages, robots=ROBOTS, stale=False):
        super().__init__()
        self.pages, self.robots, self.stale, self.urls = pages, robots, stale, []

    def get(self, url, params=None, ttl=None, retries=3):
        self.urls.append(url)
        body = self.robots if url.endswith("robots.txt") else self.pages.get(url.rsplit("/", 1)[-1], EMPTY)
        return FetchResult(body, url, utcnow(), from_cache=self.stale)


def test_parse_counts_positions_and_reasons():
    p = page({"Team 0": [li("Alfa", "DEF", "Knee Injury", "Out"), li("Beta", "MID", "Knee Injury", "Doubtful")],
              "Team 1": [li("Gamma", "FWD", "Suspended", "Suspended", "<span>0<!-- -->% chance</span>")]})
    a, b = parse_league(p)
    assert (a["name"], a["out"], a["doubtful"], a["suspended"]) == ("Team 0", 1, 1, 0)
    assert a["positions"] == {"out": {"DEF": 1}, "doubtful": {"MID": 1}} and a["reasons"] == {"Knee Injury": 2}
    assert b["suspended"] == 1  # the Premier League "% chance" suffix does not hide the status
    assert parse_league(EMPTY) == []


@pytest.mark.parametrize("bad", [
    "<html>completely different page</html>",
    page({"Team 0": [li("Alfa", "DEF", "Knee", "Out")]}, totals=(2, 0, 0)),   # the page states more than we parsed
    page({"Team 0": [li("Alfa", "DEF", "Knee", "Out")]}, across=2),
    page({"Team 0": [li("Alfa", "DEF", "Knee", "Resting")]}),
])
def test_changed_markup_is_rejected_not_stored(bad):
    with pytest.raises(ProviderError):
        parse_league(bad)


def test_collect_stores_counts_only_once_a_day(db):
    fid = _league_with_upcoming(db)  # ENG1, "Team 0" ... "Team 15"
    with session_scope() as s:
        home = s.get(Team, s.get(Fixture, fid).home_team_id).name
        aliases, bets, preds = s.query(TeamAlias).count(), s.query(VirtualBet).count(), s.query(Prediction).count()
    f = Fake({"premier-league": page({home: [li("Secretname", "DEF", "Knee Injury", "Out")], "Unknown Rovers": [li("Beta", "GK", "", "Doubtful")]})})
    out = injuries.collect(client=f)
    assert out["leagues"] == len(LEAGUES) and out["players"] == 2 and out["errors"] == []
    assert out["unmatched"] == ["ENG1: Unknown Rovers"] and "SCO1" in out["empty"]
    assert len(f.urls) == len(LEAGUES) + 1  # robots.txt + one page per league
    assert injuries.collect(client=f) == {"skipped": "already collected today"} and len(f.urls) == len(LEAGUES) + 1
    with session_scope() as s:
        rows = {r.team_name: r for r in s.scalars(select(InjuryClub))}
        assert rows[home].team_id and rows[home].out == 1 and rows["Unknown Rovers"].team_id is None
        assert not any("secretname" in str(vars(r)).lower() for r in rows.values())  # public database: no player names
        assert (aliases, bets, preds) == (s.query(TeamAlias).count(), s.query(VirtualBet).count(), s.query(Prediction).count())
        assert s.scalars(select(DataSource).where(DataSource.key == "starting11")).one().status == "ok"


def test_robots_longest_rule_wins():
    p = "/injuries/super-lig"
    assert robots_allows(ROBOTS, p) and not robots_allows(ROBOTS, "/admin/x")
    assert not robots_allows("User-agent: *\nAllow: /\nDisallow: /injuries/\n", p)  # the standard library says yes here
    assert not robots_allows("User-agent: *\nAllow: /\nDisallow: /*/super-lig$\n", p)
    assert robots_allows("User-agent: OtherBot\nDisallow: /\n\nUser-agent: *\nDisallow:\n", p)
    assert not robots_allows("User-agent: *\nAllow: /\n\nUser-agent: FootballIntelligenceLab\nDisallow: /\n", p)


def test_robots_withdrawal_and_old_copies_stop_the_collector(db):
    f = Fake({}, robots="User-agent: *\nAllow: /\nDisallow: /injuries/\n")
    assert "robots.txt no longer allows" in injuries.collect(client=f)["errors"][0] and len(f.urls) == 1
    assert "old copy" in injuries.collect(client=Fake({}, stale=True))["errors"][0]
    with session_scope() as s:
        assert s.query(InjuryDay).count() == 0


def test_one_failed_league_is_retried_later(db):
    f = Fake({"super-lig": "<html>error</html>"})
    out = injuries.collect(client=f)
    assert out["leagues"] == len(LEAGUES) - 1 and out["errors"][0].startswith("TUR1")
    f.pages.clear()
    assert injuries.collect(client=f)["leagues"] == 1  # only the league that failed


def test_availability_uses_only_reports_before_kickoff(db):
    fid = _league_with_upcoming(db)
    with session_scope() as s:
        fx = s.get(Fixture, fid)
        home, ko = s.get(Team, fx.home_team_id).name, fx.kickoff_utc
    f = Fake({"premier-league": page({home: [li("Alfa", "DEF", "Knee Injury", "Out")]})})
    injuries.collect(now=ko - timedelta(days=1), client=f)
    f.pages["premier-league"] = page({home: [li("Alfa", "DEF", "Knee", "Out"), li("Beta", "MID", "Knee", "Out")]})
    injuries.collect(now=ko + timedelta(days=1), client=f)  # after the match: must never be shown for it
    with session_scope() as s:
        fx = s.get(Fixture, fid)
        a = injuries.availability(s, fx, "ENG1", now=ko + timedelta(days=2))
        assert a["status"] == "reported" and a["home"]["out"] == 1 and a["away"] is None
        assert a["home"]["source_url"].startswith("https://starting11.com/")
        assert injuries.availability(s, fx, "SCO1", now=ko)["status"] == "empty"
        assert injuries.availability(s, fx, "ENG1", now=ko - timedelta(days=5)) is None


def test_exact_name_wins_over_a_shared_alias():
    known = ({"paris sg": 1, "paris fc": 2}, {"paris sg": {1}, "paris": {1, 2}})
    assert injuries.match_team("Paris FC", known) == 2 and injuries.match_team("Paris", known) is None


def test_jobs_run_the_collector():
    assert all("injuries" in [n for n, *_ in steps()] for steps in (jobs._steps_daily, jobs._steps_results))
