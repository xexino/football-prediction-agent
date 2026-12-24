"""Read-only backtest of Engine B's sure-favourite rule with the engine's own de-vig, book order and thresholds.
Usage: python scripts/research/sure_favourite_backtest.py <path-to-fil.db>
Closing prices only; the model >= 65 % condition is NOT applied (no stored pre-match model probabilities that far back)."""
import collections
import datetime as dt
import random
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from fil.models.markets import devig
from fil.engine_b.betting import RISK
c=sqlite3.connect(f'file:{sys.argv[1]}?mode=ro',uri=True)
odds=collections.defaultdict(dict)
for fid,bk,H,D,A in c.execute("select o.fixture_id,o.bookmaker,o.home,o.draw,o.away from odds_observations o join fixtures f on f.id=o.fixture_id join competitions co on co.id=f.competition_id where co.code in ('POR1','SCO1','TUR1') and f.kickoff_utc>='2023-08-01' and f.home_goals is not null and o.kind='closing' and o.home>1 and o.draw>1 and o.away>1"):
    odds[fid][bk]=(H,D,A)
B=[]; first=last=None
for fid,code,ko,hg,ag in c.execute("select f.id,co.code,f.kickoff_utc,f.home_goals,f.away_goals from fixtures f join competitions co on co.id=f.competition_id where co.code in ('POR1','SCO1','TUR1') and f.kickoff_utc>='2023-08-01' and f.home_goals is not null"):
    o=odds.get(fid,{}); ref=next((o[b] for b in RISK.ref_books if b in o),None); bet=next((o[b] for b in RISK.bet_books if b in o),None)
    if not ref or not bet: continue
    p=devig(list(ref)); k=0 if p[0]>=p[2] else 2
    if p[k]<RISK.fav_min_market_prob or bet[k]<RISK.fav_min_odds: continue
    ovr=sum(1/x for x in ref)-1
    if ovr<-0.02 or ovr>0.15 or abs(devig(list(bet))[k]-p[k])>0.06: continue
    B.append((code,dt.datetime.fromisoformat(ko[:19]).isocalendar()[:2],p[k],bet[k],(hg>ag) if k==0 else (ag>hg),ko[:10]))
def roi(d,l):
    wk=collections.defaultdict(list)
    for b in d: wk[b[1]].append(b[3]-1 if b[4] else -1)
    ws=list(wk); f=lambda w: sum(sum(wk[x]) for x in w)/sum(len(wk[x]) for x in w)
    random.seed(2); bs=sorted(f([random.choice(ws) for _ in ws]) for _ in range(2000))
    print(f"{l:10s} n={len(d):4d} hit={sum(b[4] for b in d)/len(d):.1%} odds={sum(b[3] for b in d)/len(d):.3f} ROI={f(ws):+.1%} CI[{bs[50]:+.1%},{bs[1949]:+.1%}] €{10*len(d)*f(ws):+.0f}")
print(min(b[5] for b in B),max(b[5] for b in B)); roi(B,'ALL')
for l in ('POR1','SCO1','TUR1'): roi([b for b in B if b[0]==l],l)
for a,z in (('2023-07','2024-07'),('2024-07','2025-07'),('2025-07','2026-07'),('2026-07','2027-07')): roi([b for b in B if a<=b[5]<z],a)
# chance of a losing streak hitting the stop within 50 bets, at the backtest's own results
random.seed(5); hits=0
for _ in range(20000):
    x=0
    for _ in range(50):
        b=random.choice(B); x+=10*(b[3]-1) if b[4] else -10
        if x<=-60: hits+=1; break
print("P(stop hit within 50 bets) =",hits/20000)
