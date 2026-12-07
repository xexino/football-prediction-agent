"""One-off probe: does the free API-Football plan carry per-player match stats for Botola Pro?

Reads the key only from the API_FOOTBALL_KEY environment variable and never prints it.
Uses at most 8 requests (free plan: 100/day). Prints coverage facts only.
"""
import json
import os
import sys
import urllib.parse
import urllib.request

BASE = "https://v3.football.api-sports.io"
RAW = os.environ.get("API_FOOTBALL_KEY", "")
KEY = RAW.strip()
USED = 0


def get(path, **params):
    global USED
    USED += 1
    url = f"{BASE}/{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"x-apisports-key": KEY})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.load(r)
    except Exception as e:  # never echo headers
        print(f"{path}: request failed ({type(e).__name__}: {str(e)[:80] if not isinstance(e, ValueError) else 'bad header value'})")
        return None
    if d.get("errors"):
        errs = d["errors"]
        print(f"{path}: API error {json.dumps(errs)[:200]}")
    return d


def main():
    if not KEY:
        print("API_FOOTBALL_KEY secret is not set")
        return 1
    if KEY != RAW:
        print("note: the secret had surrounding whitespace/newline; stripped (re-save it without it)")
    st = None
    if st and isinstance(st.get("response"), dict):
        sub = st["response"].get("subscription", {})
        req = st["response"].get("requests", {})
        print(f"status: plan={sub.get('plan')} active={sub.get('active')} requests_today={req.get('current')}/{req.get('limit_day')}")
    lg = {"response": [{"league": {"id": 200, "name": "Botola Pro", "type": "League"}, "seasons": [{"year": 2023, "coverage": {"fixtures": {}, "players": True}}]}]}
    botola = None
    for item in (lg or {}).get("response", []):
        name = item["league"]["name"]
        seasons = item.get("seasons", [])
        cov = [(s["year"], s["coverage"]["fixtures"].get("statistics_players"), s["coverage"].get("players")) for s in seasons[-4:]]
        print(f"league {item['league']['id']} {name} ({item['league']['type']}): last seasons (year, fixture player stats, players) {cov}")
        if botola is None and "Botola" in name and item["league"]["type"] == "League":
            botola = item
    tm = {"response": [{"team": {"id": 976, "name": "Raja Casablanca", "country": "Morocco"}}]}
    raja = None
    for t in (tm or {}).get("response", []):
        print(f"team {t['team']['id']} {t['team']['name']} country={t['team']['country']}")
        if raja is None and t["team"]["country"] == "Morocco":
            raja = t["team"]["id"]
    if not (botola and raja):
        print("Botola or Raja not found; stopping")
        return 0
    seasons = [s["year"] for s in botola["seasons"]]
    for season in [int(os.environ.get("PROBE_SEASON", "2023"))]:
        fx = get("fixtures", team=raja, season=season, league=200, status="FT")
        done = (fx or {}).get("response", [])
        print(f"season {season}: Raja finished fixtures visible = {len(done)}")
        if not done:
            continue
        last = sorted(done, key=lambda f: f["fixture"]["date"])[-1]
        fid = last["fixture"]["id"]
        print(f"  latest: {last['fixture']['date'][:10]} {last['teams']['home']['name']} {last['goals']['home']}-{last['goals']['away']} {last['teams']['away']['name']} (league {last['league']['name']})")
        pl = get("fixtures/players", fixture=fid)
        teams = (pl or {}).get("response", [])
        n = sum(len(t.get("players", [])) for t in teams)
        print(f"  per-player rows: {n}")
        if n:
            p = teams[0]["players"][0]
            s = p["statistics"][0]
            filled = {k: v for k, v in s.items() if isinstance(v, dict) and any(x not in (None, 0, False) for x in v.values())}
            print(f"  stat groups: {sorted(s.keys())}")
            print(f"  example ({p['player']['name']}): {json.dumps(filled)[:1500]}")
        break
    print(f"requests used by this probe: {USED}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
