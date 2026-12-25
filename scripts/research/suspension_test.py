"""Pre-registered test: red card in the previous league match -> suspended player in this one (2026-12-25).
Rules: docs/council/cycles/2026-12-25-1000-suspension-test.md. Reads the database, never writes to it.

    PYTHONPATH=backend FIL_DB_PATH=<copy of fil.db> python scripts/research/suspension_test.py
"""
from __future__ import annotations

import os
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta

import numpy as np
from scipy.optimize import minimize
from sqlalchemy import select

from fil.db import OddsObservation, init_db, session_scope
from fil.engine_b.features import build_rows, load_history
from fil.engine_b.model import EngineBModel, score_matrix
from fil.models.markets import devig

START, SPLIT, END = datetime(2024, 8, 1), datetime(2025, 8, 1), datetime(2026, 12, 25)
STEP, MAX_GAP = timedelta(days=14), timedelta(days=30)
ROWS: list[dict] = []


def bans(hist: list[dict]) -> dict[int, tuple[int, int]]:
    """fixture id -> (home ban, away ban), from each team's previous match of the same league only."""
    last: dict[tuple, tuple] = {}
    out = {}
    for m in hist:  # ordered by kick-off
        flags = []
        for side in ("home", "away"):
            prev = last.get((m["comp"], m[side]))
            recent = prev is not None and timedelta(0) < m["kickoff"] - prev[0] <= MAX_GAP
            flags.append(int(bool(recent and prev[1])))
        out[m["id"]] = tuple(flags)
        for side, key in (("home", "h_red"), ("away", "a_red")):
            last[(m["comp"], m[side])] = (m["kickoff"], (m[key] or 0) > 0)
    return out


def step(t: datetime) -> list[tuple]:
    window = [r for r in ROWS if t <= r["kickoff"] < min(t + STEP, END)]
    if not window:
        return []
    mb = EngineBModel().fit(ROWS, t, metrics=("goals",))
    out = []
    for r in window:
        if mb.predict(r)["markets"]:
            lh, la = mb.expectations(r, "goals")
            out.append((r["id"], r["comp"], r["kickoff"], lh, la, mb.rho, r["y_h_goals"], r["y_a_goals"]))
    return out


def x12(lh, la, rho):
    m = score_matrix(lh, la, rho)
    i, j = np.indices(m.shape)
    return np.array([m[i > j].sum(), m[i == j].sum(), m[i < j].sum()])


def cluster_ci(values, weeks, draws=4000, seed=1):
    by = defaultdict(lambda: [0.0, 0])
    for v, w in zip(values, weeks):
        by[w][0] += v
        by[w][1] += 1
    s, n = np.array([b[0] for b in by.values()]), np.array([b[1] for b in by.values()])
    k = np.random.default_rng(seed).integers(0, len(s), (draws, len(s)))
    b = s[k].sum(1) / n[k].sum(1)
    return float(np.mean(values)), float(np.quantile(b, .025)), float(np.quantile(b, .975)), len(values)


def main():
    global ROWS
    init_db(os.environ["FIL_DB_PATH"])
    hist = load_history(before=END)
    has_red = defaultdict(int)
    for m in hist:
        has_red[m["comp"]] += m["h_red"] is not None
    leagues = {c for c, n in has_red.items() if n > 200}
    ban = bans(hist)
    ROWS = build_rows(hist)[0]
    steps = [START + i * STEP for i in range((END - START) // STEP + 1)]
    with ProcessPoolExecutor(3) as ex:
        preds = [p for part in ex.map(step, steps) for p in part if p[1] in leagues]
    dev, hold = [p for p in preds if p[2] < SPLIT], [p for p in preds if p[2] >= SPLIT]

    def nll(b):  # Poisson likelihood with the baseline as offset
        t = 0.0
        for fid, _, _, lh, la, _, gh, ga in dev:
            h, a = ban[fid]
            for lam, own, opp, g in ((lh, h, a, gh), (la, a, h, ga)):
                e = b[0] * own + b[1] * opp
                t += lam * np.exp(e) - g * e
        return t
    fit = minimize(nll, [0.0, 0.0], method="BFGS")
    a, b = fit.x
    se = np.sqrt(np.diag(fit.hess_inv))
    print(f"leagues {len(leagues)}; development {len(dev)} matches, holdout {len(hold)}")
    print(f"own ban: goals x{np.exp(a):.3f} (a={a:+.3f}, se {se[0]:.3f}); opponent ban: goals x{np.exp(b):.3f} (b={b:+.3f}, se {se[1]:.3f})")
    delta, wk, one = [], [], []
    for fid, _, ko, lh, la, rho, gh, ga in hold:
        h, w = ban[fid]
        o = 0 if gh > ga else 1 if gh == ga else 2
        p0, p1 = x12(lh, la, rho), x12(lh * np.exp(a * h + b * w), la * np.exp(a * w + b * h), rho)
        delta.append(-np.log(p1[o]) + np.log(p0[o]))
        wk.append(ko.isocalendar()[:2])
        one.append(h != w)
    m, lo, hi, n = cluster_ci(delta, wk)
    print(f"PRIMARY change in 1X2 log loss, all holdout matches: {m:+.6f}  95% CI [{lo:+.6f}, {hi:+.6f}]  n={n}")
    d = [x for x, k in zip(delta, one) if k]
    m1, lo1, hi1, n1 = cluster_ci(d, [w for w, k in zip(wk, one) if k])
    print(f"ban on exactly one side: {m1:+.5f}  [{lo1:+.5f}, {hi1:+.5f}]  n={n1}")
    print("DECISION:", "ADOPT" if hi < 0 else "REJECT (interval includes 0)" if lo <= 0 else "REJECT (worse)")
    # descriptive: does the team with the ban win as often as the baseline / the closing market expect?
    ids, close = [p[0] for p in preds], {}
    with session_scope() as s:
        for i in range(0, len(ids), 900):
            for q in s.scalars(select(OddsObservation).where(OddsObservation.fixture_id.in_(ids[i:i + 900]), OddsObservation.kind == "closing",
                                                             OddsObservation.bookmaker.in_(("BFE", "PS", "Avg")))):
                rank = ("BFE", "PS", "Avg").index(q.bookmaker)
                if q.home and q.draw and q.away and rank < close.get(q.fixture_id, (9,))[0]:
                    close[q.fixture_id] = (rank, devig([q.home, q.draw, q.away]))
    model, market, wks = [], [], []
    for fid, _, ko, lh, la, rho, gh, ga in preds:
        h, w = ban[fid]
        if h == w or fid not in close:
            continue
        side = 0 if h else 2
        won = float((gh > ga) if h else (ga > gh))
        model.append(won - x12(lh, la, rho)[side])
        market.append(won - close[fid][1][side])
        wks.append(ko.isocalendar()[:2])
    for name, v in (("Engine B", model), ("closing market", market)):
        m2, l2, h2, n2 = cluster_ci(v, wks)
        print(f"wins of the team with the ban minus expected by {name}: {100*m2:+.1f} pp  [{100*l2:+.1f}, {100*h2:+.1f}]  n={n2}")


if __name__ == "__main__":
    main()
