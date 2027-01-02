"""Write normalised provider records into the database.

Handles duplicates (same teams within ±36h in one competition), kickoff changes, postponements,
multi-source result verification and conflicts, and append-only odds snapshots.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .catalog import BY_CODE, COMPETITIONS
from .db import Competition, Fixture, MatchStats, OddsObservation, ResultObservation, log, session_scope
from .providers.footballdata_uk import MatchRecord
from .teamnames import TeamResolver
from .timeutil import utcnow

PRIMARY_SOURCES = {"football_data_uk", "intl_results"}  # authoritative for team naming
DUP_WINDOW = timedelta(hours=36)
NOT_PLAYED_AFTER = timedelta(hours=48)  # the published rule: a bet is refunded when its match is not played within 48 hours


def ensure_competitions() -> None:
    with session_scope() as s:
        existing = {c.code: c for c in s.scalars(select(Competition))}
        for c in COMPETITIONS:
            comp = existing.get(c["code"]) or Competition(code=c["code"])
            comp.name, comp.country, comp.region = c["name"], c["country"], c["region"]
            comp.kind, comp.priority, comp.sources = c.get("kind", "league"), c["priority"], c["sources"]
            s.add(comp)


def odds_hash(bookmaker: str, kind: str, m: dict) -> str:
    payload = json.dumps([bookmaker, kind, sorted((k, v) for k, v in m.items() if v is not None)])
    return hashlib.sha1(payload.encode()).hexdigest()


def validate(rec: MatchRecord) -> str | None:
    """Reject records that cannot be right (never 'repair' them by guessing)."""
    now = utcnow()
    if not rec.home or not rec.away or rec.home.strip().lower() == rec.away.strip().lower():
        return "missing or identical team names"
    if rec.kickoff_utc.year < 1990 or rec.kickoff_utc > now + timedelta(days=400):
        return "implausible kickoff date"
    if rec.status in ("finished", "finished_aet"):
        for g in (rec.home_goals, rec.away_goals):
            if g is None or g < 0 or g > 20:
                return f"invalid final score {rec.home_goals}-{rec.away_goals}"
        if rec.kickoff_utc > now + timedelta(hours=1):
            return "result reported for a match that has not started"
        if rec.ht_home is not None and rec.ht_away is not None and (rec.ht_home > rec.home_goals or rec.ht_away > rec.away_goals):
            return "half-time score exceeds full-time score"
    return None


class Ingestor:
    def _update_known(self, fx: "Fixture", rec: MatchRecord) -> "Fixture":
        """Fixture already linked by provider id: refresh kickoff (if not primary-owned) and record results."""
        self.stats["fixtures_dup"] += 1
        if fx.status in ("scheduled", "postponed") and fx.first_seen_source == self.source and rec.kickoff_utc != fx.kickoff_utc:
            fx.kickoff_utc = rec.kickoff_utc
            self.stats["kickoff_changes"] += 1
        self._record_status(fx, rec)
        return fx

    def __init__(self, s: Session, source: str):
        self.s, self.source = s, source
        self.resolver = TeamResolver(s)
        self.comp_ids = {c.code: c.id for c in s.scalars(select(Competition))}
        self._fx_index: dict[int, dict] = {}
        self.stats = defaultdict(int)

    def _record_status(self, fx: "Fixture", rec: MatchRecord) -> None:
        if rec.status in ("finished", "finished_aet", "postponed", "cancelled", "abandoned"):
            obs = dict(fixture_id=fx.id, source=self.source, status=rec.status, home_goals=rec.home_goals,
                       away_goals=rec.away_goals, ht_home_goals=rec.ht_home, ht_away_goals=rec.ht_away,
                       retrieved_at=rec.retrieved_at or utcnow())
            r = self.s.execute(sqlite_insert(ResultObservation).values(**obs).on_conflict_do_nothing())
            if r.rowcount:
                self.stats["result_observations"] += 1
                reconcile(self.s, fx)
            fx.updated_at = utcnow()
        elif rec.status == "scheduled" and fx.status == "postponed" and self._has_new_date(fx, rec):
            fx.status = "scheduled"
            self.stats["rearranged"] += 1
            log("INFO", "ingest", f"fixture {fx.id} was postponed and now has a new date: {fx.kickoff_utc:%Y-%m-%d %H:%M} UTC")

    def _has_new_date(self, fx: "Fixture", rec: MatchRecord) -> bool:
        """The source that reported the postponement lists the match again, in the future, and the fixture already has that
        kick-off. Without this a rearranged match stayed 'postponed' and got no forecast: only 'scheduled' ones do (Den
        Haag - Excelsior, council 2027-01-02 06:50). Another source that merely missed the postponement does not count."""
        if min(rec.kickoff_utc, fx.kickoff_utc) <= utcnow() or abs(rec.kickoff_utc - fx.kickoff_utc) > timedelta(hours=1):
            return False
        return self.s.scalar(select(ResultObservation.id).where(
            ResultObservation.fixture_id == fx.id, ResultObservation.source == self.source,
            ResultObservation.status == "postponed").limit(1)) is not None

    def _close_relisted(self, earlier: list["Fixture"], rec: MatchRecord) -> None:
        """football-data.co.uk never says 'postponed': it lists the match again on the new date, which makes a second
        fixture. The first one stayed 'scheduled' for ever, and a bet on it would never have been refunded (Dunfermline -
        Morton, 21 Nov and 15 Dec; council 2027-01-02 06:50). The second listing is the source's report."""
        for f in earlier:
            if (f.status == "scheduled" and f.home_goals is None and f.season == rec.season
                    and f.kickoff_utc < min(rec.kickoff_utc, utcnow()) - NOT_PLAYED_AFTER):
                self.s.add(ResultObservation(fixture_id=f.id, source=self.source, status="postponed",
                                             retrieved_at=rec.retrieved_at or utcnow()))
                self.s.flush()
                reconcile(self.s, f)
                self.stats["relisted"] += 1
                log("INFO", "ingest", f"fixture {f.id} was not played on {f.kickoff_utc:%Y-%m-%d}: {self.source} lists it "
                                      f"again for {rec.kickoff_utc:%Y-%m-%d}")

    def _index(self, comp_id: int) -> dict:
        if comp_id not in self._fx_index:
            idx = defaultdict(list)
            for f in self.s.scalars(select(Fixture).where(Fixture.competition_id == comp_id)):
                idx[(f.home_team_id, f.away_team_id)].append(f)
            self._fx_index[comp_id] = idx
        return self._fx_index[comp_id]

    def _candidates(self, comp_id: int) -> list[int] | None:
        idx = self._index(comp_id)
        ids = {t for k in idx for t in k}
        return list(ids) if ids else None

    def add(self, rec: MatchRecord) -> Fixture | None:
        comp_id = self.comp_ids.get(rec.comp_code)
        if comp_id is None:
            return None
        problem = validate(rec)
        if problem:
            self.stats["invalid_records"] += 1
            if self.stats["invalid_records"] <= 5:
                log("WARNING", "ingest", f"{self.source}: rejected {rec.home} v {rec.away} {rec.kickoff_utc:%Y-%m-%d}: {problem}")
            return None
        primary = self.source in PRIMARY_SOURCES
        national = BY_CODE[rec.comp_code].get("kind") == "international"
        cands = None if primary else self._candidates(comp_id)
        if primary:
            h, hc = self.resolver.resolve(rec.home, self.source, rec.country, cands, is_national=national)
            a, ac = self.resolver.resolve(rec.away, self.source, rec.country, cands, is_national=national)
        else:
            # 1) stable provider id seen before -> same fixture, no name matching needed
            if rec.external_id:
                known_fx = self.s.scalars(select(Fixture).where(
                    Fixture.competition_id == comp_id,
                    func.json_extract(Fixture.external_ids, f"$.{self.source}") == rec.external_id)).first()
                if known_fx is not None:
                    return self._update_known(known_fx, rec)
            h, hc = self.resolver.resolve(rec.home, self.source, rec.country, cands, create=False)
            a, ac = self.resolver.resolve(rec.away, self.source, rec.country, cands, create=False)
            for alt in rec.aliases or ():  # alternative names (full name / short name)
                if h is None and alt and alt[0] == "home":
                    h, hc = self.resolver.resolve(alt[1], self.source, rec.country, cands, create=False)
                if a is None and alt and alt[0] == "away":
                    a, ac = self.resolver.resolve(alt[1], self.source, rec.country, cands, create=False)
            # anchor matching: one team + kickoff identifies the fixture, so the other name is an alias
            if (h is None) != (a is None):
                known = h if h is not None else a
                hits = [f for (fh, fa), fl in self._index(comp_id).items() for f in fl
                        if (fh == known if h is not None else fa == known)
                        and abs(f.kickoff_utc - rec.kickoff_utc) <= DUP_WINDOW]
                if len(hits) == 1:
                    from .teamnames import normalize

                    other = hits[0].away_team_id if h is not None else hits[0].home_team_id
                    self.resolver._add_alias(normalize(rec.away if h is not None else rec.home), self.source, other, 0.85)
                    self.resolver._cache.pop((self.source, f"{rec.country}|{rec.away if h is not None else rec.home}"), None)
                    if h is None:
                        h, hc = other, 0.85
                    else:
                        a, ac = other, 0.85
            primary_owned = any(k in BY_CODE[rec.comp_code]["sources"] for k in ("fd_uk", "fd_uk_new", "intl"))
            if (h is None or a is None) and cands and primary_owned:
                # a competition already maintained by the primary source: a secondary source must not
                # invent new teams/fixtures it cannot match (prevents duplicates from naming differences)
                self.stats["unresolved_teams"] += 1
                return None
            if h is None:
                h, hc = self.resolver.resolve(rec.home, self.source, rec.country, cands, is_national=national)
            if a is None:
                a, ac = self.resolver.resolve(rec.away, self.source, rec.country, cands, is_national=national)
        if h is None or a is None or h == a:
            self.stats["unresolved"] += 1
            return None
        idx = self._index(comp_id)
        fx = None
        for f in idx[(h, a)]:
            if abs(f.kickoff_utc - rec.kickoff_utc) <= DUP_WINDOW:
                fx = f
                break
        now = utcnow()
        if fx is None:
            if primary:
                self._close_relisted(idx[(h, a)], rec)
            fx = Fixture(competition_id=comp_id, season=rec.season, home_team_id=h, away_team_id=a,
                         kickoff_utc=rec.kickoff_utc, match_date=rec.kickoff_utc.strftime("%Y-%m-%d"),
                         neutral=rec.neutral, status="scheduled", first_seen_source=self.source,
                         external_ids={self.source: rec.external_id} if rec.external_id else {})
            self.s.add(fx)
            self.s.flush()
            idx[(h, a)].append(fx)
            self.stats["fixtures_new"] += 1
        else:
            self.stats["fixtures_dup"] += 1
            if rec.external_id and fx.external_ids.get(self.source) != rec.external_id:
                fx.external_ids = {**fx.external_ids, self.source: rec.external_id}
            if fx.status in ("scheduled", "postponed") and rec.kickoff_utc != fx.kickoff_utc and (primary or not fx.first_seen_source):
                if abs(rec.kickoff_utc - fx.kickoff_utc) > timedelta(minutes=1):
                    self.stats["kickoff_changes"] += 1
                    fx.kickoff_utc = rec.kickoff_utc
            if rec.season and not fx.season:
                fx.season = rec.season
        if min(hc, ac) < 0.95:
            self.stats["fuzzy_team_matches"] += 1

        # -------------------------------------------------- results / status
        self._record_status(fx, rec)

        # -------------------------------------------------- stats
        if rec.stats:
            vals = dict(fixture_id=fx.id, source=self.source, retrieved_at=rec.retrieved_at or now, **rec.stats)
            self.s.execute(sqlite_insert(MatchStats).values(**vals).on_conflict_do_nothing())

        # -------------------------------------------------- odds (append-only snapshots)
        for bookmaker, kind, m in rec.odds:
            hsh = odds_hash(bookmaker, kind, m)
            vals = dict(fixture_id=fx.id, source=self.source, bookmaker=bookmaker, kind=kind,
                        retrieved_at=rec.retrieved_at or now, source_url=rec.source_url, is_current=True,
                        content_hash=hsh, **{k: m.get(k) for k in
                                             ("home", "draw", "away", "over25", "under25", "ah_line", "ah_home", "ah_away")})
            r = self.s.execute(sqlite_insert(OddsObservation).values(**vals).on_conflict_do_nothing())
            if r.rowcount:
                self.stats["odds_snapshots"] += 1
                if fx.status == "finished":
                    continue  # 'current' flag only matters for upcoming fixtures
                # older snapshots of the same book/kind are no longer current
                self.s.query(OddsObservation).filter(
                    OddsObservation.fixture_id == fx.id, OddsObservation.source == self.source,
                    OddsObservation.bookmaker == bookmaker, OddsObservation.kind == kind,
                    OddsObservation.content_hash != hsh, OddsObservation.is_current.is_(True),
                ).update({"is_current": False}, synchronize_session=False)
        return fx


def _noop():
    return None


def reconcile(s: Session, fx: Fixture) -> None:
    """Derive a fixture's verified status/result from all source observations.

    * all sources agreeing on a final score -> finished, verified
    * sources disagreeing -> result_conflict = True and the result is withheld (bets stay pending)
    * only postponed/cancelled/abandoned reports -> that status (no score)
    """
    obs = s.scalars(select(ResultObservation).where(ResultObservation.fixture_id == fx.id)
                    .order_by(ResultObservation.retrieved_at)).all()
    latest = {}
    for o in obs:
        if o.status == "finished_aet" or latest.get(o.source) is None or latest[o.source].status != "finished_aet":
            latest[o.source] = o
    aet = [o for o in latest.values() if o.status == "finished_aet" and o.home_goals is not None]
    if aet:
        # extra time was played: settlement uses the 90-minute score reported by the source that knows it;
        # other sources' figures may include extra time and are not a conflict
        o = aet[0]
        fx.status, fx.home_goals, fx.away_goals = "finished", o.home_goals, o.away_goals
        fx.result_source = f"{o.source} (90-minute score; extra time played)"
        fx.result_verified_at, fx.result_conflict = utcnow(), False
        return
    finals = {(o.home_goals, o.away_goals) for o in latest.values()
              if o.status == "finished" and o.home_goals is not None and o.away_goals is not None}
    if len(finals) == 1:
        o = next(o for o in latest.values() if o.status == "finished")
        fx.status, fx.home_goals, fx.away_goals = "finished", o.home_goals, o.away_goals
        hts = {(x.ht_home_goals, x.ht_away_goals) for x in latest.values() if x.ht_home_goals is not None}
        if len(hts) == 1:
            fx.ht_home_goals, fx.ht_away_goals = next(iter(hts))
        fx.result_source = ",".join(sorted(k for k, v in latest.items() if v.status == "finished"))
        fx.result_verified_at = utcnow()
        fx.result_conflict = False
    elif len(finals) > 1:
        if not fx.result_conflict:
            log("WARNING", "ingest", f"result conflict for fixture {fx.id}: {sorted(finals)} from {sorted(latest)}")
            from .db import EBBet, VirtualBet

            for engine, model in (("Engine A", VirtualBet), ("Engine B", EBBet)):
                settled = s.scalar(select(func.count(model.id)).where(model.fixture_id == fx.id,
                                                                      model.status != "pending"))
                if settled:  # settlements are immutable: never reversed, but never silent either
                    log("ERROR", "ingest", f"fixture {fx.id} has {settled} settled {engine} bet(s) but sources now "
                                           f"disagree {sorted(finals)}: settlement kept (immutable), needs owner review")
        fx.result_conflict = True
        fx.status, fx.home_goals, fx.away_goals = "unknown", None, None
    else:
        statuses = {o.status for o in latest.values()}
        for st in ("abandoned", "cancelled", "postponed"):
            if st in statuses and fx.status != "finished":
                fx.status = st
                break


# Settlement waits until a result is trustworthy (council cycle 2026-12-02 18:50): football-data.org published
# premature "finished" scores that it corrected 20 min - 2 h 40 later (2-3 -> 2-2, 1-2 -> 1-1, 3-0 -> 2-0), and a
# settlement is final. This changes WHEN a bet settles, never which bets exist, stakes or prices.
SETTLE_GRACE = timedelta(hours=6)          # single live source: score unchanged this long (Porto took 2 h 40)
CONFIRM_FLOOR = timedelta(minutes=60)      # two agreeing sources: earliest final at least this old (skeptic)
POST_MATCH_SOURCES = {"football_data_uk"}  # publishes finished-match files a day+ later, never a live score


def result_settleable(s: Session, fx: Fixture, now) -> tuple[bool, str]:
    """(True, why) when a bet on `fx` may settle: the only source publishes post-match files; or two sources agree and
    the first final report is CONFIRM_FLOOR old; or the current score has been reported unchanged for SETTLE_GRACE.
    Known limit: observations are unique per (source, score), so a provider flipping back to an earlier score is
    not re-recorded."""
    if fx.status != "finished" or fx.home_goals is None or fx.away_goals is None or fx.result_conflict:
        return False, "no verified result"
    sources = [x for x in (fx.result_source or "").split(" (")[0].split(",") if x]
    if sources and set(sources) <= POST_MATCH_SOURCES:
        return True, "post-match data source"
    obs = s.scalars(select(ResultObservation).where(ResultObservation.fixture_id == fx.id)
                    .order_by(ResultObservation.retrieved_at)).all()
    aet = [o for o in obs if o.status == "finished_aet"]
    finals = aet or [o for o in obs if o.status == "finished"]  # extra time: only the 90-minute reports count
    if not finals:  # a result without any recorded report (should not happen): never pending forever
        if now - fx.kickoff_utc >= SETTLE_GRACE:
            return True, "no source report recorded; kick-off long past"
        return False, "waiting"
    first_final = min(o.retrieved_at for o in finals if o.retrieved_at is not None) if finals else None
    if len(sources) >= 2 and first_final is not None and now - first_final >= CONFIRM_FLOOR:
        return True, "confirmed by two sources"
    since = None
    for o in finals:
        if o.home_goals is None or o.away_goals is None:
            continue
        if (o.home_goals, o.away_goals) == (fx.home_goals, fx.away_goals):
            since = since or o.retrieved_at
        else:
            since = None  # a different final score reported later than the current one restarts the clock
    if since is not None and now - since >= SETTLE_GRACE:
        return True, f"single source, unchanged for {SETTLE_GRACE}"
    return False, "single source, waiting for confirmation"


def awaiting_confirmation(s: Session, status: str, fx: Fixture, now) -> dict | None:
    """Display only: a pending bet whose match has a final score that is not yet trusted enough to settle
    (see result_settleable). None when the bet is not in that state."""
    if status != "pending" or fx.status != "finished" or fx.home_goals is None or fx.away_goals is None or fx.result_conflict:
        return None
    ok, why = result_settleable(s, fx, now)
    if ok:
        return None  # settles on the next run
    return {"score": f"{fx.home_goals}-{fx.away_goals}", "source": fx.result_source, "reason": why}


def ingest_records(records: list[MatchRecord], source: str) -> dict:
    with session_scope() as s:
        ing = Ingestor(s, source)
        for rec in sorted(records, key=lambda r: r.kickoff_utc):
            ing.add(rec)
        return dict(ing.stats)


# which source owns a fixture when two sources created one each: lower rank wins. football-data.org owns the
# competitions it covers (UCL...) over TheSportsDB (council cycle 2026-12-01 00:50: UCL twins were never merged)
SOURCE_RANK = {"football_data_uk": 0, "intl_results": 0, "football_data_org": 1}
NAME_TWIN_WINDOW = timedelta(minutes=15)
_TWIN_STOPWORDS = {"fc", "cf", "sc", "ac", "afc", "fk", "sk", "cd", "ud", "sv", "as", "ss", "us", "rc", "sl", "de",
                   "la", "el", "the", "club", "real", "sporting", "athletic", "atletico", "city", "united", "inter",
                   "dynamo", "dinamo", "olympique", "red", "star", "young", "boys", "borussia", "royal", "racing"}


def _rank(source: str) -> int:
    return SOURCE_RANK.get(source, 2)


NAME_TWIN_COMPS = {"UCL", "UEL", "UECL"}  # cups only: domestic rounds share kick-offs (6-10 games at 15:00)


def _sig(name: str) -> list[str]:
    return [t for t in name.split() if t not in _TWIN_STOPWORDS and not t.isdigit()]


def names_exact_word(a: str, b: str) -> bool:
    return bool({t for t in _sig(a) if len(t) >= 3} & set(_sig(b)))


def names_twin(a: str, b: str) -> bool:
    """Two normalised team names that plausibly name the same club: a shared significant word ("aek" in
    "pae aek" / "aek athens") or the same first four letters ("barca" / "barcelona"). Stop-words such as "real"
    never count. Used only with an exact kick-off, the same competition, BOTH teams and a single candidate."""
    ta, tb = _sig(a), _sig(b)
    return any((x == y and len(x) >= 3) or (len(x) >= 4 and len(y) >= 4 and x[:4] == y[:4]) for x in ta for y in tb)


def merge_duplicates() -> int:
    """Merge fixtures created by a secondary source that duplicate a primary-source fixture
    (same competition, same slot for one team, kickoff within ±36h). Only fixtures without
    predictions, bets or odds are merged, so no audit record is touched."""
    from .db import EBBet, EBPrediction, Prediction, Team, TeamAlias, VirtualBet
    from .teamnames import normalize

    merged = 0
    with session_scope() as s:
        dups = s.scalars(select(Fixture).where(Fixture.first_seen_source.not_in(PRIMARY_SOURCES))).all()
        gone: set[int] = set()
        for d in dups:
            if d.id in gone:
                continue
            if any(s.scalar(select(m.id).where(m.fixture_id == d.id).limit(1))
                   for m in (Prediction, VirtualBet, OddsObservation, EBPrediction, EBBet)):
                continue  # audit records hang on it: never merged away
            better = [src for src in (*PRIMARY_SOURCES, *SOURCE_RANK) if _rank(src) < _rank(d.first_seen_source)]
            if not better:
                continue
            cands = s.scalars(select(Fixture).where(
                Fixture.competition_id == d.competition_id, Fixture.id != d.id,
                Fixture.first_seen_source.in_(better),
                Fixture.kickoff_utc.between(d.kickoff_utc - DUP_WINDOW, d.kickoff_utc + DUP_WINDOW),
                ((Fixture.home_team_id == d.home_team_id) | (Fixture.away_team_id == d.away_team_id)))).all()
            if not cands and s.get(Competition, d.competition_id).code in NAME_TWIN_COMPS:
                # no team id in common (both names unknown to each other), European cups only: same kick-off, BOTH
                # names alike, at least one side sharing an exact word, the candidate not already linked to another
                # event of d's source, and no differing scores (skeptic, council cycle 2026-12-01 00:50)
                dh, da = (normalize(s.get(Team, t).name) for t in (d.home_team_id, d.away_team_id))
                d_ext = (d.external_ids or {}).get(d.first_seen_source)
                cands = []
                for c in s.scalars(select(Fixture).where(
                        Fixture.competition_id == d.competition_id, Fixture.id != d.id,
                        Fixture.first_seen_source.in_(better),
                        Fixture.kickoff_utc.between(d.kickoff_utc - NAME_TWIN_WINDOW, d.kickoff_utc + NAME_TWIN_WINDOW))).all():
                    ch, ca = (normalize(s.get(Team, t).name) for t in (c.home_team_id, c.away_team_id))
                    linked = (c.external_ids or {}).get(d.first_seen_source)
                    if not (names_twin(dh, ch) and names_twin(da, ca) and (names_exact_word(dh, ch) or names_exact_word(da, ca))):
                        continue
                    if linked is not None and linked != d_ext:
                        continue
                    if None not in (d.home_goals, c.home_goals) and (d.home_goals, d.away_goals) != (c.home_goals, c.away_goals):
                        continue
                    cands.append(c)
            if len(cands) != 1:
                continue
            p = cands[0]
            for wrong, right in ((d.home_team_id, p.home_team_id), (d.away_team_id, p.away_team_id)):
                if wrong != right:
                    t = s.get(Team, wrong)
                    with s.no_autoflush:
                        s.query(TeamAlias).filter(TeamAlias.team_id == wrong, TeamAlias.source == d.first_seen_source).delete()
                        exists = s.scalar(select(TeamAlias.id).where(TeamAlias.alias_norm == normalize(t.name),
                                                                     TeamAlias.source == d.first_seen_source,
                                                                     TeamAlias.team_id == right))
                    if not exists:
                        s.add(TeamAlias(alias_norm=normalize(t.name), source=d.first_seen_source, team_id=right, confidence=0.85))
            for o in s.scalars(select(ResultObservation).where(ResultObservation.fixture_id == d.id)).all():
                with s.no_autoflush:
                    same = s.scalar(select(ResultObservation.id).where(
                        ResultObservation.fixture_id == p.id, ResultObservation.source == o.source,
                        ResultObservation.status == o.status, ResultObservation.home_goals.is_(o.home_goals) if o.home_goals is None
                        else ResultObservation.home_goals == o.home_goals,
                        ResultObservation.away_goals.is_(o.away_goals) if o.away_goals is None
                        else ResultObservation.away_goals == o.away_goals))
                if same:
                    s.delete(o)  # identical report already attached to the real fixture
                else:
                    o.fixture_id = p.id
            p.external_ids = {**(p.external_ids or {}), **(d.external_ids or {})}
            s.flush()  # observations moved/removed before the fixture row goes
            s.delete(d)
            s.flush()
            gone.add(d.id)
            reconcile(s, p)
            merged += 1
    if merged:
        log("INFO", "ingest", f"merged {merged} duplicate fixtures from secondary sources")
    return merged
