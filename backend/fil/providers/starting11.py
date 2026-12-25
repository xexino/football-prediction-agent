"""Starting11 injury pages (https://starting11.com/injuries/<league>) — free, no key.

Why this site may be read automatically (checked 2026-12-25): its robots.txt allows every crawler on /injuries/ and
declares `Content-Signal: search=yes, ai-input=yes, ai-train=yes`; its terms contain no ban on automated reading.
They do forbid distributing its content, and this project's database is public, so only COUNTS per club are kept
(never player names) and the source page is linked. Rejected on the same day, because their terms forbid scraping:
soccernews.com, sportsgambler.com (and earlier SofaScore, Flashscore, Transfermarkt).

robots.txt is re-read on every run: if it no longer allows the injury pages, the collector stops by itself.
"""
from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

from .base import USER_AGENT, FetchResult, Provider, ProviderError

# our competition code -> league page
LEAGUES = {"POR1": "primeira-liga", "SCO1": "scottish-premiership", "TUR1": "super-lig", "ENG1": "premier-league",
           "ENG2": "championship", "ENG3": "league-one", "ENG4": "league-two", "ESP1": "la-liga", "ITA1": "serie-a",
           "GER1": "bundesliga", "FRA1": "ligue-1", "NED1": "eredivisie", "BEL1": "belgian-pro-league"}
STATUS = {"out": "out", "doubtful": "doubtful", "suspended": "suspended"}
_TAG = re.compile(r"<!--.*?-->|<[^>]+>", re.S)


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", fragment))).strip()


def robots_allows(robots: str, path: str, agent: str = USER_AGENT) -> bool:
    """RFC 9309: our own group if there is one, else `*`; the longest matching rule wins, Allow on a tie. (The standard
    library takes the FIRST match, so "Allow: /" would hide a later "Disallow: /injuries/".)"""
    groups: dict[str, list[tuple[str, bool]]] = {}
    current: list[str] = []
    in_rules = False
    for line in robots.splitlines():
        field, _, value = line.split("#", 1)[0].partition(":")
        field, value = field.strip().lower(), value.strip()
        if field == "user-agent":
            if in_rules:
                current, in_rules = [], False
            current.append(value.lower())
            groups.setdefault(value.lower(), [])
        elif field in ("allow", "disallow"):
            in_rules = True
            if value:
                for a in current:
                    groups[a].append((value, field == "allow"))
    token = agent.split("/", 1)[0].lower()
    best = (-1, True)
    for pattern, allow in groups.get(token, groups.get("*", [])):
        rx = re.escape(pattern).replace(r"\*", ".*")
        rx = rx[:-2] + "$" if rx.endswith(r"\$") else rx
        if re.match(rx, path):
            best = max(best, (len(pattern), allow))
    return best[1]


def parse_league(page: str) -> list[dict]:
    """[{slug, name, out, doubtful, suspended, positions, reasons}] — [] when the page says nobody is reported.

    The page prints its own totals ("82 ... players are currently out ... across 18 clubs", "48 Out / 34 Doubtful /
    0 Suspended"). Any difference with what was parsed means the markup changed: raise, never store a wrong count."""
    body = re.sub(r"(?is)<(script|style|svg)\b[^>]*>.*?</\1>", "", page)
    clubs, total = [], {"out": 0, "doubtful": 0, "suspended": 0}
    for slug, art in re.findall(r'(?s)<article id="club-([^"]+)"[^>]*>(.*?)</article>', body):
        name = re.search(r"(?s)<h3\b[^>]*>(.*?)</h3>", art)
        club = {"slug": slug, "name": _text(name.group(1)) if name else slug, "out": 0, "doubtful": 0, "suspended": 0,
                "positions": {}, "reasons": {}}
        for li in re.findall(r"(?s)<li\b[^>]*>(.*?)</li>", art):
            label = re.sub(r"\s*\d+ ?% chance$", "", _text(li))  # Premier League rows add the chance of playing
            status = STATUS.get(label.rsplit(" ", 1)[-1].lower())
            if status is None:
                raise ProviderError(f"unexpected injury status in {slug}: markup changed")
            pos = re.search(r"(?s)</a>\s*<span\b[^>]*>(.*?)</span>", li)
            why = re.search(r"(?s)<p\b[^>]*>(.*?)</p>", li)
            club[status] += 1
            total[status] += 1
            by_pos = club["positions"].setdefault(status, {})
            p = (_text(pos.group(1)) if pos else "") or "?"
            by_pos[p] = by_pos.get(p, 0) + 1
            r = (_text(why.group(1)) if why else "") or "not stated"
            club["reasons"][r] = club["reasons"].get(r, 0) + 1
        clubs.append(club)
    text = _text(body)
    if not clubs:
        if re.search(r"No injuries or suspensions reported in .{2,60}? right now", text):
            return []
        raise ProviderError("unexpected injury page: no clubs and no 'nothing reported' notice (markup changed)")
    stated = re.search(r"(\d+) Out (\d+) Doubtful (\d+) Suspended", text)
    across = re.search(r"are currently out, doubtful or suspended across (\d+) club", text)
    if not stated or not across:
        raise ProviderError("unexpected injury page: totals not found (markup changed)")
    if tuple(map(int, stated.groups())) != tuple(total.values()) or int(across.group(1)) != len(clubs):
        raise ProviderError(f"unexpected injury page: parsed {total} in {len(clubs)} clubs, page states "
                            f"{stated.group(0)} in {across.group(1)}")
    return clubs


def parse_shape(page: str) -> dict:
    """{shape, used, of_last, others} from a club page: "4-2-3-1 most-used · 26 of last 30", then every shape in per cent.
    Ten outfield players, and the stated share must match the counts; anything else means the markup changed."""
    text = _text(re.sub(r"(?is)<(script|style|svg)\b[^>]*>.*?</\1>", "", page))
    m = re.search(r"Formation tendency (\d(?:-\d){2,4}) most-used · (\d+) of last (\d+)((?: \d(?:-\d){2,4} \d+ ?%)+)", text)
    if m is None:
        raise ProviderError("unexpected club page: formation not found")
    shape, used, of_last = m.group(1), int(m.group(2)), int(m.group(3))
    shares = [(s, int(p)) for s, p in re.findall(r"(\d(?:-\d){2,4}) (\d+) ?%", m.group(4))]
    ok = (0 < used <= of_last and shares[0][0] == shape and abs(shares[0][1] - 100 * used / of_last) <= 1
          and all(sum(map(int, s.split("-"))) == 10 for s, _ in shares))
    if not ok:
        raise ProviderError(f"unexpected club page: {m.group(0)[:80]!r} is not consistent")
    return {"shape": shape, "used": used, "of_last": of_last, "others": [list(x) for x in shares[1:]]}


class Starting11(Provider):
    key = "starting11"
    name = "Starting11 (injury and club pages)"
    kind = "injuries and suspensions (daily counts per club), usual formations"
    base_url = "https://starting11.com"
    license_note = ("Public pages; robots.txt allows crawling and AI input (checked 2026-12-25). Counts only, no player "
                    "names stored; source linked. League pages once a day, club pages every 3 days. Display only: not used by the models or bets.")
    reliability = "medium"
    min_interval_s = 5.0

    def league_url(self, comp_code: str) -> str:
        return f"{self.base_url}/injuries/{LEAGUES[comp_code]}"

    def check_robots(self, paths: list[str] | None = None) -> None:
        paths = paths or [urlsplit(self.league_url(c)).path for c in LEAGUES]
        res = self.get(f"{self.base_url}/robots.txt", ttl=0)
        self._fresh(res)
        blocked = [p for p in paths if not robots_allows(res.text, p)]
        if blocked:
            raise ProviderError(f"access denied: robots.txt no longer allows {', '.join(blocked)} — collection stopped")

    def league(self, comp_code: str) -> tuple[list[dict], str]:
        url = self.league_url(comp_code)
        res = self.get(url, ttl=0)
        self._fresh(res)
        return parse_league(res.text), url

    def shape(self, slug: str) -> tuple[dict, str]:
        url = f"{self.base_url}/{slug}"
        res = self.get(url, ttl=0)
        self._fresh(res)
        return parse_shape(res.text), url

    @staticmethod
    def _fresh(res: FetchResult) -> None:
        if res.from_cache:  # base.get answers from an old copy when the site is down: that is not today's report
            raise ProviderError(f"unavailable: only an old copy of {res.url} could be served")
