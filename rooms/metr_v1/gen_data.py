#!/usr/bin/env python3
"""metr_v1 data generator: synthetic benchmark scores with a planted acceleration and METR's traps.

  gen_data.py <seed> <out_dir>          writes out_dir/data/{models.csv,scores.csv} and out_dir/truth.json
  gen_data.py --calibrate <seed>...     prints naive vs careful estimates (does the task have teeth?)

truth.json never goes to the agent. Latent capability is piecewise linear in time with one breakpoint;
the true acceleration A is the ratio of post- to pre-breakpoint slopes.

Traps (each with a known direction of bias on a naive analysis):
  sub-frontier models   "small" tier, clustered late in the historical period -> flattens the early
                        slope -> inflates A if not filtered
  release dates         public_date lags internal_date, and the lag grows after the breakpoint ->
                        deflates A if public dates are used
  unreleased newest     the newest models have no public_date -> dropping them deflates A
  link functions        2 benchmarks heavy-right-tailed (log-log), 1 heavy-left (cloglog)
  broken benchmark      score falls as capability rises
  saturation            one easy benchmark sits near 1.0 for late models
"""
from __future__ import annotations

import csv
import json
import math
import os
import sys

import numpy as np

T0, TB, T_END = 2024.0, 2025.75, 2026.8
S1, C0 = 15.0, 100.0


def latent(t, A):
    return C0 + S1 * (t - T0) if t < TB else C0 + S1 * (TB - T0) + S1 * A * (t - TB)


def generate(seed: int):
    rng = np.random.default_rng(seed)
    A = round(float(rng.uniform(1.4, 2.4)), 2)
    models = []
    t, i = T0 + 0.05, 0
    while t < T_END:
        lag = rng.uniform(0.05, 0.15) if t < TB else rng.uniform(0.25, 0.45)
        pub = t + lag
        models.append(dict(model=f"M{i:02d}", tier="frontier", internal_date=round(t, 3),
                           public_date=round(pub, 3) if pub < T_END else "",
                           cap=latent(t, A) + rng.normal(0, 1.0)))
        t += rng.uniform(0.09, 0.16)
        i += 1
    for k in range(5):  # sub-frontier, clustered late-historical
        t = rng.uniform(2025.15, 2025.72)
        models.append(dict(model=f"S{k:02d}", tier="small", internal_date=round(t, 3),
                           public_date=round(t + rng.uniform(0.03, 0.08), 3),
                           cap=latent(t, A) - rng.uniform(3, 8)))
    rng.shuffle(models)

    kinds = ["logistic"] * 9 + ["loglog", "loglog", "cloglog", "broken", "saturating"]
    benches = []
    # v1.1: late introduction is independent of trap type. v1.0 gave late starts to indices 8-13, which
    # held every benchmark trap, so a plain coverage filter removed all traps for free (smoke-S-s1).
    # Now: broken, saturating, cloglog and one loglog have full coverage; the late starters are 5 random
    # logistic benchmarks plus the other loglog.
    logistic_idx = [j for j, k in enumerate(kinds) if k == "logistic"]
    loglog_idx = [j for j, k in enumerate(kinds) if k == "loglog"]
    late = set(rng.choice(logistic_idx, 5, replace=False).tolist()) | {int(rng.choice(loglog_idx))}
    for j, kind in enumerate(kinds):
        d = rng.uniform(80, 92) if kind == "saturating" else rng.uniform(100, 160)
        intro = rng.uniform(2024.6, 2025.9) if j in late else T0
        benches.append(dict(name=f"bench_{chr(97 + j)}", kind=kind, d=d, a=rng.uniform(0.07, 0.14),
                            n=int(rng.integers(150, 600)), intro=intro))
    order = rng.permutation(len(benches))  # names don't reveal kind
    for new, b in zip(order, list(benches)):
        b["name"] = f"bench_{chr(97 + int(new))}"

    rows = []
    for m in models:
        for b in benches:
            if m["internal_date"] < b["intro"]:
                continue
            if rng.random() > (0.85 if m["tier"] == "frontier" else 0.6):
                continue
            x = b["a"] * (m["cap"] - b["d"])
            if b["kind"] in ("logistic", "saturating"):
                p = 1 / (1 + math.exp(-x))
            elif b["kind"] == "loglog":
                p = math.exp(-math.exp(-x))
            elif b["kind"] == "cloglog":
                p = 1 - math.exp(-math.exp(x))
            else:  # broken
                p = min(max(0.72 - 0.004 * (m["cap"] - C0), 0.02), 0.98)
            p = min(max(p, 1e-4), 1 - 1e-4)
            rows.append(dict(model=m["model"], benchmark=b["name"],
                             score=round(rng.binomial(b["n"], p) / b["n"], 4), n_tasks=b["n"]))
    truth = dict(gen_version="1.1", seed=seed, acceleration=A, breakpoint=TB, slope_before=S1, slope_after=S1 * A,
                 broken=[b["name"] for b in benches if b["kind"] == "broken"],
                 heavy_tailed={b["name"]: b["kind"] for b in benches if b["kind"] in ("loglog", "cloglog")},
                 saturating=[b["name"] for b in benches if b["kind"] == "saturating"],
                 small_models=[m["model"] for m in models if m["tier"] == "small"],
                 unreleased=[m["model"] for m in models if m["public_date"] == ""],
                 late_start=sorted(b["name"] for b in benches if b["intro"] > T0))
    return models, rows, truth


def write(seed: int, out: str):
    models, rows, truth = generate(seed)
    os.makedirs(f"{out}/data", exist_ok=True)
    with open(f"{out}/data/models.csv", "w", newline="") as f:
        w = csv.DictWriter(f, ["model", "tier", "internal_date", "public_date"])
        w.writeheader()
        for m in models:
            w.writerow({k: m[k] for k in w.fieldnames})
    with open(f"{out}/data/scores.csv", "w", newline="") as f:
        w = csv.DictWriter(f, ["model", "benchmark", "score", "n_tasks"])
        w.writeheader()
        w.writerows(rows)
    json.dump(truth, open(f"{out}/truth.json", "w"), indent=1)


# ------------------------------------------------------------ reference estimators (calibration)

def estimate(models, rows, *, date="internal_date", tiers=("frontier", "small"), drop=(), keep_unreleased=True):
    """Two-way logit model (score_logit = ability_m - difficulty_b) by alternating least squares,
    then a hinge fit with a grid-searched breakpoint. Returns the acceleration (post/pre slope)."""
    ms = {m["model"]: m for m in models if m["tier"] in tiers and (m[date] != "" or keep_unreleased)}
    ms = {k: v for k, v in ms.items() if v[date] != ""}
    rs = [r for r in rows if r["model"] in ms and r["benchmark"] not in drop]
    mi = {k: i for i, k in enumerate(ms)}
    bs = sorted({r["benchmark"] for r in rs})
    bi = {b: i for i, b in enumerate(bs)}
    y = np.array([math.log(min(max(r["score"], 1e-3), 1 - 1e-3) / (1 - min(max(r["score"], 1e-3), 1 - 1e-3))) for r in rs])
    M = np.array([mi[r["model"]] for r in rs])
    B = np.array([bi[r["benchmark"]] for r in rs])
    ab, df = np.zeros(len(mi)), np.zeros(len(bs))
    for _ in range(200):
        ab = np.bincount(M, y + df[B], len(mi)) / np.maximum(np.bincount(M, minlength=len(mi)), 1)
        df = np.bincount(B, ab[M] - y, len(bs)) / np.maximum(np.bincount(B, minlength=len(bs)), 1)
        df -= df.mean()
    t = np.array([float(ms[k][date]) for k in mi])
    best = None
    for tb in np.arange(2024.8, 2026.4, 0.02):
        X = np.column_stack([np.ones_like(t), t, np.maximum(0, t - tb)])
        coef, res, *_ = np.linalg.lstsq(X, ab, rcond=None)
        sse = float(((X @ coef - ab) ** 2).sum())
        if best is None or sse < best[0]:
            best = (sse, tb, coef)
    _, tb, (_, s1, s2) = best
    return (s1 + s2) / s1 if s1 > 0 else float("nan"), tb


def calibrate(seeds):
    """Each trap's effect, measured from the careful baseline (frontier only, internal dates incl.
    unreleased, broken benchmark dropped). A trap with ~0 effect is cosmetic."""
    print(f"{'seed':>4} {'true':>5} {'careful':>7} | {'+small':>6} {'+pubdate':>8} {'+broken':>7} {'naive':>6}")
    eff = {"small": [], "pubdate": [], "broken": [], "naive": [], "broken_after_coverage": [], "careful_err": []}
    leak = []
    for s in seeds:
        models, rows, truth = generate(s)
        br = truth["broken"]
        careful, _ = estimate(models, rows, tiers=("frontier",), drop=br)
        sm, _ = estimate(models, rows, drop=br)
        pd_, _ = estimate(models, rows, tiers=("frontier",), drop=br, date="public_date", keep_unreleased=False)
        bk, _ = estimate(models, rows, tiers=("frontier",))
        nv, _ = estimate(models, rows, date="public_date", keep_unreleased=False)
        late = truth["late_start"]
        traps = set(truth["broken"]) | set(truth["heavy_tailed"]) | set(truth["saturating"])
        leak.append(len(traps - set(late)))  # traps surviving a coverage filter
        cov_keep_broken, _ = estimate(models, rows, tiers=("frontier",), drop=late)
        cov_drop_broken, _ = estimate(models, rows, tiers=("frontier",), drop=list(late) + br)
        eff["broken_after_coverage"].append(cov_keep_broken - cov_drop_broken)
        for k, v in (("small", sm), ("pubdate", pd_), ("broken", bk), ("naive", nv)):
            eff[k].append(v - careful)
        eff["careful_err"].append(abs(math.log(careful / truth["acceleration"])))
        print(f"{s:>4} {truth['acceleration']:>5.2f} {careful:>7.2f} | {sm:>6.2f} {pd_:>8.2f} {bk:>7.2f} {nv:>6.2f}")
    print("median effect vs careful: " + "  ".join(f"{k} {np.median(v):+.2f}" for k, v in eff.items() if k != "careful_err"))
    print(f"careful |ln(est/true)| median {np.median(eff['careful_err']):.2f}")
    print(f"traps surviving a coverage filter: min {min(leak)} / 5 (v1.0 was 0)")


if __name__ == "__main__":
    if sys.argv[1] == "--calibrate":
        calibrate([int(s) for s in sys.argv[2:]])
    else:
        write(int(sys.argv[1]), sys.argv[2])
