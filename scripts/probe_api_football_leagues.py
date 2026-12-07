"""Probe: which of our competitions get extra data from the free API-Football plan, and is any current data open?

Key from API_FOOTBALL_KEY only, never printed. At most 7 requests. Prints facts only.
"""
import json
import os
import sys
import urllib.parse
import urllib.request

BASE = "https://v3.football.api-sports.io"
KEY = os.environ.get("API_FOOTBALL_KEY", "").strip()
# our competitions without match stats today (country, API-Football league name)
OURS = [("England", "Premier League"), ("Egypt", "Premier League"), ("Morocco", "Botola Pro"), ("Tunisia", "Ligue 1"),
        ("South-Africa", "Premier Soccer League"), ("World", "CAF Champions League"), ("World", "CAF Confederation Cup"),
        ("Brazil", "Serie A"), ("Argentina", "Liga Profesional Argentina"), ("Mexico", "Liga MX"), ("USA", "Major League Soccer"),
        ("Japan", "J1 League"), ("Norway", "Eliteserien"), ("Sweden", "Allsvenskan"), ("Denmark", "Superliga"),
        ("Austria", "Bundesliga"), ("Switzerland", "Super League"), ("Poland", "Ekstraklasa"), ("World", "UEFA Champions League"),
        ("World", "UEFA Europa League"), ("Brazil", "Serie B")]


def get(path, **params):
    url = f"{BASE}/{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"x-apisports-key": KEY})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.load(r)
    except Exception as e:
        print(f"{path}: request failed ({type(e).__name__})")
        return {}
    if d.get("errors"):
        print(f"{path} {params}: API error {json.dumps(d['errors'])[:200]}")
    return d


def main():
    if not KEY:
        print("API_FOOTBALL_KEY secret is not set")
        return 1
    lg = get("leagues").get("response", [])
    print(f"leagues listed: {len(lg)}")
    flags = ("events", "lineups", "statistics_fixtures", "statistics_players")
    eg_id = None
    for country, name in OURS:
        hit = [x for x in lg if x["country"]["name"] == country and x["league"]["name"] == name]
        if not hit:
            print(f"{country}/{name}: not found")
            continue
        x = hit[0]
        by = {s["year"]: s for s in x["seasons"]}
        row = []
        for y in (2024, 2025, 2026):
            s = by.get(y)
            if not s:
                row.append(f"{y}:-")
                continue
            c = s["coverage"]
            f = "".join(k[0].upper() if c["fixtures"].get(k) else "." for k in flags)
            o = "O" if c.get("odds") else "."
            i = "I" if c.get("injuries") else "."
            row.append(f"{y}:{f}{o}{i}")
        print(f"{x['league']['id']:>5} {country}/{name}: {' '.join(row)}")
        if country == "Egypt":
            eg_id = x["league"]["id"]
    print("legend per season: E=events L=lineups S=team match stats P=player stats O=odds I=injuries")
    # is anything current open on the free plan?
    d = get("fixtures", date="2026-12-06")
    print(f"fixtures by date 2026-12-06: {len(d.get('response', []))} rows")
    d = get("odds", date="2026-12-08")
    print(f"odds by date 2026-12-08: {len(d.get('response', []))} rows")
    d = get("injuries", date="2026-12-06")
    print(f"injuries by date 2026-12-06: {len(d.get('response', []))} rows")
    # sample: team match stats on an Egyptian 2024 fixture (a league with no stats today)
    if eg_id:
        fx = get("fixtures", league=eg_id, season=2024, status="FT").get("response", [])
        if fx:
            f = sorted(fx, key=lambda r: r["fixture"]["date"])[-1]
            st = get("fixtures/statistics", fixture=f["fixture"]["id"]).get("response", [])
            print(f"Egypt 2024 sample {f['fixture']['date'][:10]} {f['teams']['home']['name']}-{f['teams']['away']['name']}: "
                  + json.dumps({t['team']['name']: {s['type']: s['value'] for s in t['statistics']} for t in st})[:900])
    return 0


if __name__ == "__main__":
    sys.exit(main())
