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
    last = get("fixtures", team=976, last=5).get("response", [])
    print(f"Raja last 5 (no season param): {len(last)} rows")
    for f in last:
        print(f"  {f['fixture']['id']} {f['fixture']['date'][:10]} {f['league']['name']}: {f['teams']['home']['name']} {f['goals']['home']}-{f['goals']['away']} {f['teams']['away']['name']} [{f['fixture']['status']['short']}]")
    done = [f for f in last if f["fixture"]["status"]["short"] in ("FT", "AET", "PEN")]
    if done:
        f = done[0]
        players(f["fixture"]["id"], f"Raja {f['fixture']['date'][:10]} {f['league']['name']}")
        caf = [x for x in done if "CAF" in x["league"]["name"]]
        if caf and caf[0] is not f:
            players(caf[0]["fixture"]["id"], f"Raja CAF {caf[0]['fixture']['date'][:10]}")
    day = get("fixtures", date="2026-12-06").get("response", [])
    want = {39: "ENG1", 233: "EGY1", 103: "NOR1"}
    for lid, code in want.items():
        fx = [x for x in day if x["league"]["id"] == lid and x["fixture"]["status"]["short"] == "FT"]
        if not fx:
            print(f"{code}: no finished fixture on 6 Dec")
            continue
        x = fx[0]
        st = get("fixtures/statistics", fixture=x["fixture"]["id"]).get("response", [])
        print(f"{code} {x['teams']['home']['name']}-{x['teams']['away']['name']} team stats: "
              + json.dumps({t['team']['name']: {s['type']: s['value'] for s in t['statistics'] if s['type'] in ('Shots on Goal', 'Total Shots', 'Corner Kicks', 'Fouls', 'Yellow Cards', 'expected_goals')} for t in st}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
