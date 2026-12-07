"""Probe: are match stats and player stats open for CURRENT fixtures on the free plan? At most 7 requests."""
import json
import os
import sys
import urllib.parse
import urllib.request

BASE = "https://v3.football.api-sports.io"
KEY = os.environ.get("API_FOOTBALL_KEY", "").strip()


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


def players(fid, label):
    teams = get("fixtures/players", fixture=fid).get("response", [])
    rows = [(t["team"]["name"], p) for t in teams for p in t.get("players", [])]
    print(f"{label}: per-player rows = {len(rows)}")
    if rows:
        team, p = next(((t, p) for t, p in rows if (p["statistics"][0]["games"].get("minutes") or 0) > 60), rows[0])
        s = p["statistics"][0]
        print(f"  example {p['player']['name']} ({team}): " + json.dumps(s)[:1600])


def main():
    if not KEY:
        print("API_FOOTBALL_KEY secret is not set")
        return 1
    day = get("fixtures", date="2026-12-06").get("response", [])
    eng = [x for x in day if x["league"]["id"] == 39 and x["fixture"]["status"]["short"] == "FT"]
    if eng:
        players(eng[0]["fixture"]["id"], f"ENG1 {eng[0]['teams']['home']['name']}-{eng[0]['teams']['away']['name']}")
    for d in ("2026-12-07", "2026-12-05", "2026-12-04"):
        bot = [x for x in get("fixtures", date=d).get("response", []) if x["league"]["id"] in (200, 12, 20) and x["fixture"]["status"]["short"] == "FT"]
        print(f"{d}: finished Botola/CAF fixtures = {len(bot)}")
        if bot:
            raja = [x for x in bot if 976 in (x["teams"]["home"]["id"], x["teams"]["away"]["id"])]
            x = (raja or bot)[0]
            players(x["fixture"]["id"], f"{x['league']['name']} {x['teams']['home']['name']}-{x['teams']['away']['name']}")
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
