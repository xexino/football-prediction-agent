# Pre-registered "trap game" test (2026-12-22). Usage: python3 -I scripts/research/trap_game_test.py <path-to-fil.db>
# Read-only; see docs/council/cycles/2026-12-22-trap-game-test.md
import sqlite3, sys, re, unicodedata, random, collections, datetime as dt
c = sqlite3.connect(f'file:{sys.argv[1]}?mode=ro', uri=True)
LEAGUES = ('ENG1','ESP1','ITA1','GER1','FRA1','POR1','NED1','BEL1','TUR1','SCO1','GRE1','AUT1','SUI1','DEN1')
EURO = ('UCL','UEL','UECL')
def norm(s):
    s = unicodedata.normalize('NFKD', s).encode('ascii','ignore').decode().lower()
    s = re.sub(r'[^a-z0-9 ]', ' ', s)
    toks = [t for t in s.split() if t not in {'fc','ac','sc','sl','cf','afc','as','ss','ssc','fk','sk','sv','vfb','vfl','bv','rc','rcd','ca','cd','ud','sd','club','de','calcio','1','04','05','09'}]
    return ' '.join(toks)
SPECIAL = {'bayern':'bayern munich','psg':'paris sg','paris saint germain':'paris sg','inter':'inter','man city':'man city',
           'manchester city':'man city','manchester united':'man united','atletico madrid':'ath madrid','atletico':'ath madrid',
           'athletic club':'ath bilbao','athletic bilbao':'ath bilbao','dortmund':'dortmund','borussia dortmund':'dortmund',
           'leverkusen':'leverkusen','bayer leverkusen':'leverkusen','sporting':'sp lisbon','sporting cp':'sp lisbon','sporting lisbon':'sp lisbon',
           'psv':'psv eindhoven','club brugge':'club brugge','brugge':'club brugge','real sociedad':'sociedad','olympique marseille':'marseille',
           'olympique lyonnais':'lyon','lyon':'lyon','monaco':'monaco','eintracht frankfurt':'ein frankfurt','frankfurt':'ein frankfurt',
           'red bull salzburg':'salzburg','salzburg':'salzburg','tottenham hotspur':'tottenham','newcastle united':'newcastle','atleti':'ath madrid','barca':'barcelona','olympiacos':'olympiakos','kobenhavn':'fc copenhagen','union sg':'st gilloise','union saint gilloise':'st gilloise'}
# league teams per league code
lt = collections.defaultdict(set)
for code, h, a in c.execute(f"select co.code, f.home_team_id, f.away_team_id from fixtures f join competitions co on co.id=f.competition_id where co.code in {LEAGUES}"):
    lt[h].add(code); lt[a].add(code)
names = dict(c.execute('select id,name from teams'))
by_norm = collections.defaultdict(set)
for t in lt: by_norm[norm(names[t])].add(t)
for alias, tid in c.execute('select alias_norm, team_id from team_aliases'):
    if tid in lt: by_norm[norm(alias)].add(tid)
BAD = {"Inter Club d'Escaldes", 'Inter Turku'}
def mapteam(eid):
    if eid in lt: return eid
    if names[eid] in BAD: return None
    n = norm(names[eid]); n = SPECIAL.get(n, n)
    if len(by_norm.get(n, ())) == 1: return next(iter(by_norm[n]))
    cand = {t for k, ts in by_norm.items() for t in ts if k and (set(n.split()) <= set(k.split()) or set(k.split()) <= set(n.split()))}
    return next(iter(cand)) if len(cand) == 1 else None
euro = collections.defaultdict(list); unmapped = set(); mapped = {}
for h, a, ko in c.execute(f"select home_team_id, away_team_id, kickoff_utc from fixtures f join competitions co on co.id=f.competition_id where co.code in {EURO}"):
    for e in (h, a):
        m = mapteam(e)
        if m: euro[m].append(dt.datetime.fromisoformat(ko[:19])); mapped[names[e]] = names[m]
        else: unmapped.add(names[e])
# closing market probs
odds = {}
for fid, bk, H, D, A in c.execute("select fixture_id, bookmaker, home, draw, away from odds_observations where kind='closing' and bookmaker in ('PS','BFE','Avg') and home>1 and draw>1 and away>1"):
    rank = {'PS':0,'BFE':1,'Avg':2}[bk]
    if fid not in odds or rank < odds[fid][0]:
        s = 1/H + 1/D + 1/A
        odds[fid] = (rank, (1/H/s, 1/D/s, 1/A/s))
rows = c.execute(f"""select f.id, co.code, f.home_team_id, f.away_team_id, f.kickoff_utc, f.home_goals, f.away_goals from fixtures f
  join competitions co on co.id=f.competition_id where co.code in {LEAGUES} and f.home_goals is not null and f.kickoff_utc>='2023-08-01'
  and f.kickoff_utc < '2026-12-22' order by f.kickoff_utc""").fetchall()
hist = collections.defaultdict(list)  # team -> list of (ko, goal diff) league matches
data = []
for fid, code, h, a, ko, hg, ag in rows:
    k = dt.datetime.fromisoformat(ko[:19])
    if fid in odds:
        ph, pd, pa = odds[fid][1]
        fav, pf, won = (h, ph, hg > ag) if ph >= pa else (a, pa, ag > hg)
        if pf >= 0.45:
            h1 = any(abs((e - k).total_seconds()) <= 4*86400 and e != k for e in euro.get(fav, ()))
            past = hist[fav][-4:]
            h2 = bool(past) and (past[-1][1] >= 3 or (len(past) == 4 and all(g > 0 for _, g in past)))
            data.append(dict(code=code, week=k.isocalendar()[:2], pf=pf, won=int(won), h1=h1, h2=h2, h3=h1 or h2))
    hist[h].append((k, hg - ag)); hist[a].append((k, ag - hg))
print(f"matches with favourite >=0.45 and closing odds: {len(data)}; European teams mapped {len(mapped)}, unmapped {len(unmapped)}")
print("unmapped sample:", sorted(unmapped)[:25])
def effect(flag, sub=None):
    d = [x for x in data if sub is None or x['code'] in sub]
    by_week = collections.defaultdict(list)
    for x in d: by_week[x['week']].append(x)
    weeks = list(by_week)
    def stat(ws):
        t = [x['won'] - x['pf'] for w in ws for x in by_week[w] if x[flag]]
        n = [x['won'] - x['pf'] for w in ws for x in by_week[w] if not x[flag]]
        return (sum(t)/len(t) - sum(n)/len(n)) if t and n else None, len(t), len(n)
    est, nt, nn = stat(weeks)
    random.seed(1); bs = []
    for _ in range(2000):
        v = stat([random.choice(weeks) for _ in weeks])[0]
        if v is not None: bs.append(v)
    bs.sort(); lo, hi = bs[int(.025*len(bs))], bs[int(.975*len(bs))]
    t = [x for x in d if x[flag]]; n = [x for x in d if not x[flag]]
    return dict(n_trap=nt, n_other=nn, win_trap=round(sum(x['won'] for x in t)/len(t),3), exp_trap=round(sum(x['pf'] for x in t)/len(t),3),
                win_other=round(sum(x['won'] for x in n)/len(n),3), exp_other=round(sum(x['pf'] for x in n)/len(n),3),
                effect=round(est,4), ci95=(round(lo,4), round(hi,4)))
for f in ('h1','h2','h3'): print(f, effect(f))
print('h1 Serie A only', effect('h1', {'ITA1'}))
print('h2 Serie A only', effect('h2', {'ITA1'}))
