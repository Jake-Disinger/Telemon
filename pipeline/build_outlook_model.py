#!/usr/bin/env python3
"""Train the experimental teleconnection outlook (run by the Setup workflow; uses the
downloads already cached by build_composites.py, so it mostly just computes).

For each 3-month season, period (6-10 day, 8-14 day, week 3-4), variable (temperature,
precipitation) and version (teleconnections, + Bering Sea Rule) it fits a ridge
regression at every US grid cell (see tele/outlook.py for the predictors):

  * history 1979-2025 of NAO/AO/PNA/EPO (live index formulas applied to Reanalysis-1 daily
    heights), AAM, MJO RMM, GWO, Bering index and ONI;
  * targets: US temperature (trend-adjusted anomaly, F) and precipitation (cube root of the
    period total, anomaly) averaged over the period;
  * ridge strength and whether to keep interaction terms are chosen by leave-one-year-out
    cross-validation; the same cross-validated forecasts give honest skill maps
    (correlation, Heidke skill for 2 and 3 categories) and the forecast error spread.

Analogs (version "analog"): for every historical day the closest past days in other
years are found from the same predictors (standardized, weighted distance); their average
outcome is blended with the Bering-version regression at the weight that cross-validation
finds best (0 = regression only ... 1 = analogs only).

Writes <state_dir>/outlook_model.npz (weights, used daily by make_outlook.py),
<state_dir>/analog_db.npz (daily history for the live analog search),
<data_dir>/outlook/skill.json (skill maps for the Outlook tab) and
<data_dir>/analogs/history.json + months.json (for browsing analogs on the Analogs tab).

  python build_outlook_model.py --climatology climatology.npz
"""
import argparse
import datetime as dt
import json
import logging
import os
import sys
import warnings

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import build_composites as bc                      # noqa: E402
from tele import outlook as ol                     # noqa: E402
from tele import reanalysis as ra                  # noqa: E402
from tele.climo import Climatology, cal_index      # noqa: E402

log = logging.getLogger("tele")
MODEL_VERSION = 2
# analogs: number of analog days averaged, at most this many from one year, and how much
# each predictor counts in the distance (MJO and GWO are 2-D, so each half counts 0.75)
ANALOG_K, ANALOG_PER_YEAR = 30, 3
ANALOG_WEIGHTS = {"nao": 1, "ao": 1, "pna": 1, "epo": 1, "aam": 1, "rmm1": 0.75, "rmm2": 0.75,
                  "gwox": 0.75, "gwoy": 0.75, "oni": 1.5, "bering": 1}
BLEND_W = [0.0, 0.25, 0.5, 0.75, 1.0]
Z5_LAT, Z5_LON = (20.0, 80.0), (140.0, 340.0)               # monthly 500 hPa maps for browsing
ALPHAS = [0.003, 0.01, 0.03, 0.1, 0.3, 1.0]        # ridge strength x number of rows
VARS = ["t", "p"]


# ---------------------------------------------------------------------------
def pattern_history(cl, years, dates, read=None, bad_years=()):
    """Daily standardized NAO, AO, PNA, EPO from Reanalysis-1 daily heights, using the
    same formulas as the live indices (no GFS offsets: history is in reanalysis terms)."""
    read = read or (lambda y: ra.read_levels("hgt", y, [500, 1000], bc.NH))
    pos = {d: i for i, d in enumerate(dates)}
    out = {k: np.full(len(dates), np.nan) for k in ("nao", "ao", "pna", "epo")}
    lat_nh = 90.0 - 2.5 * np.arange(37)
    zr = np.where((lat_nh >= Z5_LAT[0]) & (lat_nh <= Z5_LAT[1]))[0]
    zc = np.arange(int(Z5_LON[0] / 2.5), int(Z5_LON[1] / 2.5) + 1) % 144
    zsum, zn = {}, {}

    def safe(y):
        with bc.short_retries():
            return read(y)
    for y, (ts, z) in sorted(bc.per_year(years, safe, "500/1000 hPa heights").items()):
        if y in bad_years:
            continue
        for t, f in zip(ts, z):
            d = t.date() if isinstance(t, dt.datetime) else t
            i = pos.get(d)
            if i is None or not np.isfinite(f).all():
                continue
            k = cal_index(d)
            z5 = np.concatenate([f[0], cl.z500_mean[k][37:]], 0)       # NH data, SH = normal
            z1 = np.concatenate([f[1], cl.z1000_mean[k][37:]], 0)
            r = cl.raw_indices(dt.datetime(d.year, d.month, d.day), z500=z5, z1000=z1)
            an = (f[0] - cl.z500_mean[k][:37])[zr][:, zc]
            key = (d.year, d.month)
            zsum[key] = zsum.get(key, 0.0) + an; zn[key] = zn.get(key, 0) + 1
            for name in out:
                if r.get(name) is not None:
                    out[name][i] = cl.standardize(name, r[name])
    for name, v in out.items():
        wild = np.abs(v) > 8
        v[wild] = np.nan
        log.info("%s history: %d days, sd %.2f", name.upper(), np.isfinite(v).sum(), np.nanstd(v))
    out["_z500m"] = {k: zsum[k] / zn[k] for k in zsum if zn[k] >= 20}
    out["_z500grid"] = {"lat_n": float(lat_nh[zr[0]]), "lon_w": float(Z5_LON[0]), "res": 2.5,
                        "nrows": int(zr.size), "ncols": int(zc.size)}
    return out


def predictor_table(dates, hist, period, version):
    """Daily predictor columns for issue days (row = issue day)."""
    pa, pb = ol.pattern_window(period)
    ba, bb = ol.bering_window(period)
    vals = {}
    for k in ol.PATTERNS:
        vals[k] = bc.window_mean(hist[k][:, None], pa, pb)[:, 0]
    for k in ol.PRECURSORS:
        vals[k] = hist[k]
    if version == "bsr":
        vals["bering"] = bc.window_mean(hist["bering"][:, None], ba, bb)[:, 0]
    return vals


# ---------------------------------------------------------------------------
def fit_combo(X, Y, groups, alphas=ALPHAS):
    """Ridge regression with leave-one-group(year)-out CV. X (n,k), Y (n,c).
    Returns dict with the chosen alpha, final weights and the CV predictions."""
    n, k = X.shape
    xmu, xsd = X.mean(0), X.std(0)
    xsd[xsd == 0] = 1.0
    Z = (X - xmu) / xsd
    ymean = Y.mean(0)
    Yc = Y - ymean
    ug = np.unique(groups)
    Sxx = Z.T @ Z
    Sxy = Z.T @ Yc
    parts = {g: (Z[groups == g].T @ Z[groups == g], Z[groups == g].T @ Yc[groups == g]) for g in ug}
    best = None
    for a in alphas:
        lam = a * n * np.eye(k)
        pred = np.empty_like(Yc)
        for g in ug:
            gx, gy = parts[g]
            W = np.linalg.solve(Sxx - gx + lam, Sxy - gy)
            pred[groups == g] = Z[groups == g] @ W
        mse = float(np.mean((pred - Yc) ** 2))
        if best is None or mse < best["mse"]:
            best = {"alpha": a, "mse": mse, "cv": pred + ymean}
    W = np.linalg.solve(Sxx + best["alpha"] * n * np.eye(k), Sxy)
    best.update(W=W, xmu=xmu, xsd=xsd, ymean=ymean, mse_clim=float(np.mean(Yc ** 2)))
    return best


def skill(cv, Y, q):
    """Cross-validated skill per cell: correlation, Heidke 2-category, Heidke 3-category.
    Also the forecast error sd used for probabilities."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        sdres = np.std(Y - cv, 0)
        cvc, yc = cv - cv.mean(0), Y - Y.mean(0)
        corr = (cvc * yc).sum(0) / np.sqrt((cvc ** 2).sum(0) * (yc ** 2).sum(0))
        n = Y.shape[0]
        hits2 = ((cv > q[1]) == (Y > q[1])).sum(0)
        hss2 = (hits2 - n / 2) / (n - n / 2)
        pr = ol.probabilities(cv, sdres, q[0], q[1], q[2])
        fc = np.argmax(np.stack([pr["b3"], pr["n3"], pr["a3"]]), 0)
        ob = np.where(Y < q[0], 0, np.where(Y > q[2], 2, 1))
        hss3 = ((fc == ob).sum(0) - n / 3) / (n - n / 3)
    return {"corr": corr, "hss2": hss2, "hss3": hss3, "sdres": sdres}


def analog_pick(D, years, k=ANALOG_K, per_year=ANALOG_PER_YEAR):
    """D: (n_targets, n_cand) distances (inf = not allowed). Returns (n_targets, k) indices
    of the closest candidates, at most `per_year` from any one year (-1 = none)."""
    out = np.full((D.shape[0], k), -1, int)
    pre = min(D.shape[1], max(20 * k, 400))
    part = np.argpartition(D, pre - 1, axis=1)[:, :pre] if pre < D.shape[1] else np.tile(np.arange(D.shape[1]), (D.shape[0], 1))
    for i in range(D.shape[0]):
        cand = part[i][np.argsort(D[i, part[i]])]
        if pre < D.shape[1]:                                   # enough near candidates? else full sort
            yc = years[cand[np.isfinite(D[i, cand])]]
            if np.unique(yc).size < k / per_year + 1:
                cand = np.argsort(D[i])
        cnt, got = {}, 0
        for j in cand:
            if not np.isfinite(D[i, j]):
                break
            y = years[j]
            if cnt.get(y, 0) >= per_year:
                continue
            cnt[y] = cnt.get(y, 0) + 1
            out[i, got] = j; got += 1
            if got == k:
                break
    return out


def analog_mean(idx, Y):
    """Average of Y over the picked rows (missing picks ignored)."""
    ok = idx >= 0
    s = np.zeros((idx.shape[0], Y.shape[1])); n = ok.sum(1, keepdims=True)
    for c in range(idx.shape[1]):
        s += np.where(ok[:, c:c + 1], Y[np.maximum(idx[:, c], 0)], 0.0)
    return s / np.maximum(n, 1)


def analog_features(vals):
    names = ol.feature_names("bsr", False)
    return names, ol.features(vals, "bsr", False)


def weighted_distance(Z, Zc, w):
    """Euclidean distance between rows of Z (targets) and Zc (candidates), feature weights w."""
    A, B = Z * np.sqrt(w), Zc * np.sqrt(w)
    d2 = (A ** 2).sum(1)[:, None] + (B ** 2).sum(1)[None, :] - 2 * A @ B.T
    return np.sqrt(np.maximum(d2, 0))


def smooth(us, v, passes=2):
    g = us.grid(np.asarray(v, float))
    for _ in range(passes):
        g = bc.smooth121(g)
    return us.ungrid(g)


# ---------------------------------------------------------------------------
def train(us, hist, years, out_npz, out_skill, min_rows=300):
    dates = us.dates
    N = len(dates)
    month = np.array([d.month for d in dates])
    year = np.array([d.year for d in dates])
    ks = np.array([cal_index(d) for d in dates])
    targets = {}
    for period, (a, b) in ol.PERIODS.items():
        T = bc.window_mean(us.T, a, b)
        Pw = bc.window_mean(us.P, a, b)
        z = np.cbrt(np.maximum(Pw, 0.0))
        zc = bc.doy_climo(z, ks, 3)[ks]
        targets[period] = {"t": T, "p": z - zc, "zc": zc, "pw": Pw}
    arrays, meta_combos, skill_maps = {}, {}, {}
    analog_db = {}
    for period in ol.PERIODS:
        blend_jobs = {}
        for version in ol.VERSIONS:
            vals = predictor_table(dates, hist, period, version)
            for m in range(1, 13):
                smon = [(m - 2) % 12 + 1, m, m % 12 + 1]
                for var in VARS:
                    Yall = targets[period][var]
                    fits = {}
                    for full in (False, True):
                        X = ol.features(vals, version, full)
                        rows = np.isin(month, smon) & np.isfinite(X).all(1) & (np.isfinite(Yall).mean(1) > 0.8)
                        if rows.sum() < min_rows:
                            continue
                        Y = np.where(np.isfinite(Yall[rows]), Yall[rows], np.nanmean(Yall[rows], 0))
                        Y = np.nan_to_num(Y)
                        f = fit_combo(X[rows], Y, year[rows])
                        f.update(rows=rows, Y=Y, full=full)
                        fits[full] = f
                    if not fits:
                        log.warning("outlook %s %s %s month %d: not enough data", var, period, version, m)
                        continue
                    f = min(fits.values(), key=lambda r: r["mse"])
                    rows, Y = f["rows"], f["Y"]
                    q = np.percentile(Y, [100 / 3, 50, 200 / 3], axis=0)
                    sk = skill(f["cv"], Y, q)
                    # cells are fitted independently; smooth the weights lightly across
                    # neighbours so the maps are not speckled by sampling noise
                    f["W"] = np.stack([smooth(us, w) for w in f["W"]])
                    f["ymean"] = smooth(us, f["ymean"])
                    key = f"{var}|{period}|{version}|{m}"
                    arrays.update({f"{key}|W": f["W"].astype(np.float32), f"{key}|xmu": f["xmu"], f"{key}|xsd": f["xsd"],
                                   f"{key}|ymean": f["ymean"].astype(np.float32), f"{key}|sdres": sk["sdres"].astype(np.float32),
                                   f"{key}|q": q.astype(np.float32)})
                    if var == "p":
                        arrays[f"{key}|zc"] = np.nanmean(targets[period]["zc"][rows], 0).astype(np.float32)
                        arrays[f"{key}|pw"] = np.nanmean(targets[period]["pw"][rows], 0).astype(np.float32)
                    if version == "bsr":
                        blend_jobs[(var, period, m)] = (f["cv"], rows, Y, q)
                    meta_combos[key] = {"features": ol.feature_names(version, f["full"]), "alpha": f["alpha"],
                                        "interactions": bool(f["full"]), "rows": int(rows.sum()),
                                        "msss": round(1 - f["mse"] / f["mse_clim"], 4),
                                        "corr": round(float(np.nanmean(sk["corr"])), 3),
                                        "hss2": round(float(np.nanmean(sk["hss2"])), 3),
                                        "hss3": round(float(np.nanmean(sk["hss3"])), 3)}
                    skill_maps[key] = {"corr": bc.pack(smooth(us, sk["corr"], 1), 100), "hss2": bc.pack(smooth(us, sk["hss2"], 1), 100),
                                       "hss3": bc.pack(smooth(us, sk["hss3"], 1), 100)}
                    del fits
            log.info("outlook %s / %s trained", period, version)
        # ---- analogs for this period: cross-validated analog forecasts, blended with the
        #      Bering-version regression at the weight that verifies best
        names, XA = analog_features(predictor_table(dates, hist, period, "bsr"))
        wv = np.array([ANALOG_WEIGHTS[n] for n in names])
        analog_db[f"X__{period}"] = XA.astype(np.float32)
        pick_cache = {}
        for (var, per, m), (cvreg, rows, Y, q) in blend_jobs.items():
            Xr = XA[rows]
            mu, sd = Xr.mean(0), Xr.std(0); sd[sd == 0] = 1
            ck = (m, rows.tobytes())
            if ck not in pick_cache:
                Z = (Xr - mu) / sd
                yrs = year[rows]
                D = weighted_distance(Z, Z, wv).astype(np.float32)
                D[yrs[:, None] == yrs[None, :]] = np.inf                   # other years only
                pick_cache = {ck: analog_pick(D, yrs)}
                del D
            A = analog_mean(pick_cache[ck], Y)
            best = None
            for w in BLEND_W:
                pred = (1 - w) * cvreg + w * A
                mse = float(np.mean((Y - pred) ** 2))
                if best is None or mse < best[1]:
                    best = (w, mse, pred)
            w, mse, pred = best
            sk = skill(pred, Y, q)
            ska = skill(A, Y, q)
            key = f"{var}|{per}|analog|{m}"
            arrays.update({f"{key}|w": np.array([w]), f"{key}|sdres": sk["sdres"].astype(np.float32),
                           f"{key}|q": q.astype(np.float32), f"{key}|amu": mu, f"{key}|asd": sd})
            if var == "p":
                for extra in ("zc", "pw"):
                    arrays[f"{key}|{extra}"] = arrays[f"{var}|{per}|bsr|{m}|{extra}"]
            mse_clim = float(np.mean((Y - Y.mean(0)) ** 2))
            meta_combos[key] = {"features": names, "weights": [float(x) for x in wv], "k": ANALOG_K,
                                "per_year": ANALOG_PER_YEAR, "blend_weight": w, "rows": int(rows.sum()),
                                "msss": round(1 - mse / mse_clim, 4),
                                "corr": round(float(np.nanmean(sk["corr"])), 3), "hss2": round(float(np.nanmean(sk["hss2"])), 3),
                                "hss3": round(float(np.nanmean(sk["hss3"])), 3),
                                "analog_only": {"corr": round(float(np.nanmean(ska["corr"])), 3),
                                                "hss2": round(float(np.nanmean(ska["hss2"])), 3)}}
            skill_maps[key] = {"corr": bc.pack(smooth(us, sk["corr"], 1), 100), "hss2": bc.pack(smooth(us, sk["hss2"], 1), 100),
                               "hss3": bc.pack(smooth(us, sk["hss3"], 1), 100)}
        del blend_jobs
        log.info("outlook %s / analogs blended", period)
    nr, nc = us.shape
    grid = {"lat_n": float(us.lats[0]), "lon_w": float(us.lons[0]), "res": float(abs(us.lats[1] - us.lats[0])),
            "nrows": int(nr), "ncols": int(nc)}
    meta = {"version": MODEL_VERSION, "built": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "period": [years[0], years[-1]], "grid": grid,
            "cells": bc.bits_hex(np.isin(np.arange(nr * nc), us.cells)), "combos": meta_combos}
    os.makedirs(os.path.dirname(out_npz) or ".", exist_ok=True)
    np.savez_compressed(out_npz, meta=np.array(json.dumps(meta)), **{k.replace("|", "__"): v for k, v in arrays.items()})
    os.makedirs(os.path.dirname(out_skill), exist_ok=True)
    regions = [{"key": k, "name": n, "lat": list(la), "lon": [lo[0] % 360, lo[1] % 360]} for k, n, la, lo in bc.REGIONS]
    with open(out_skill, "w") as fh:
        json.dump({"version": MODEL_VERSION, "built": meta["built"], "period": meta["period"], "grid": grid,
                   "cells": meta["cells"], "regions": regions, "enc": [100, 0],
                   "summary": meta_combos, "maps": skill_maps}, fh, separators=(",", ":"))
    write_analog_files(us, hist, targets_for_db(us), analog_db, out_npz, out_skill, years)
    for period in ol.PERIODS:
        for var in VARS:
            for version in list(ol.VERSIONS) + ["analog"]:
                v = [meta_combos[k] for k in meta_combos if k.startswith(f"{var}|{period}|{version}|")]
                if v:
                    log.info("skill %-5s %-3s %-4s: corr %.2f, HSS2 %.2f, HSS3 %.2f (mean of seasons); interactions kept in %d of %d",
                             period, var, version, np.mean([x["corr"] for x in v]), np.mean([x["hss2"] for x in v]),
                             np.mean([x["hss3"] for x in v]), sum(x.get("interactions", False) for x in v), len(v))
    return meta


def targets_for_db(us):
    """Daily US data packed for the live analog search: temperature anomaly (F, steps of
    1/3) and precipitation as round(10 * cube root(mm/day))."""
    T = np.where(np.isfinite(us.T), np.clip(np.round(us.T * 3), -127, 127), -128).astype(np.int8)
    P = np.where(np.isfinite(us.P), np.clip(np.round(10 * np.cbrt(np.maximum(us.P, 0))), 0, 127), -128).astype(np.int8)
    return T, P


def write_analog_files(us, hist, TP, analog_db, out_npz, out_skill, years):
    dates = us.dates
    ks = np.array([cal_index(d) for d in dates])
    zcd = {}
    for period, (a, b) in ol.PERIODS.items():
        z = np.cbrt(np.maximum(bc.window_mean(us.P, a, b), 0))
        zcd[f"zcd__{period}"] = bc.doy_climo(z, ks, 3).astype(np.float32)          # (366, cells)
        zcd[f"pcd__{period}"] = bc.doy_climo(bc.window_mean(us.P, a, b), ks, 3).astype(np.float32)
    np.savez_compressed(os.path.join(os.path.dirname(out_npz), "analog_db.npz"),
                        version=np.array(MODEL_VERSION), dates=np.array([int(d.strftime("%Y%m%d")) for d in dates]),
                        T=TP[0], P=TP[1], **analog_db, **zcd)
    data_dir = os.path.dirname(os.path.dirname(out_skill))
    adir = os.path.join(data_dir, "analogs")
    os.makedirs(adir, exist_ok=True)
    keys = ["nao", "ao", "pna", "epo", "aam", "rmm1", "rmm2", "gwox", "gwoy", "oni", "bering"]
    rnd = lambda v: [None if not np.isfinite(x) else round(float(x), 2) for x in v]
    with open(os.path.join(adir, "history.json"), "w") as f:
        json.dump({"version": MODEL_VERSION, "start": str(dates[0]), "series": {k: rnd(hist[k]) for k in keys}},
                  f, separators=(",", ":"))
    # monthly maps: US temperature anomaly, precipitation % of normal, 500 hPa height anomaly
    month_key = np.array([d.year * 100 + d.month for d in dates])
    cal_m = np.array([d.month for d in dates])
    pclim = {m: np.nanmean(us.P[cal_m == m], 0) for m in range(1, 13)}
    months = {}
    zm = hist.get("_z500m", {})
    for mk in np.unique(month_key):
        sel = month_key == mk
        y, m = divmod(int(mk), 100)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            t = np.nanmean(us.T[sel], 0)
            p = np.where(pclim[m] > 0.3, 100 * np.nanmean(us.P[sel], 0) / pclim[m], np.nan)
        entry = {"t": bc.pack(t, 5), "p": bc.pack(p, 0.5, 100, -50, 127)}
        if (y, m) in zm:
            entry["z"] = bc.pack(zm[(y, m)].ravel(), 0.5)                         # 2 m steps
        months[f"{y}-{m:02d}"] = entry
    with open(os.path.join(adir, "months.json"), "w") as f:
        json.dump({"version": MODEL_VERSION, "grid": us_grid(us), "cells": bc.bits_hex(np.isin(np.arange(us.shape[0] * us.shape[1]), us.cells)),
                   "zgrid": hist.get("_z500grid"), "enc": {"t": [5, 0], "p": [0.5, 100], "z": [0.5, 0]}, "months": months},
                  f, separators=(",", ":"))
    log.info("analog files written: %d days, %d months", len(dates), len(months))


def us_grid(us):
    return {"lat_n": float(us.lats[0]), "lon_w": float(us.lons[0]), "res": float(abs(us.lats[1] - us.lats[0])),
            "nrows": int(us.shape[0]), "ncols": int(us.shape[1])}


def histories(clim_dict, cl, years, dates, readers):
    """All predictor histories on `dates`."""
    hist = {}
    z, sd, bad = readers["bering"](dates)
    hist["bering"] = z
    pats = readers["patterns"](dates, bad)
    hist.update(pats)
    sig, _ = readers["aam"](dates)
    hist["aam"] = bc.window_mean(sig[:, None], -2, 2, min_frac=0.5)[:, 0]
    hist["gwox"], hist["gwoy"] = bc.gwo_xy(sig)
    hist["rmm1"], hist["rmm2"] = readers["rmm"](dates)
    oni = bc.parse_oni(readers["oni"]())
    hist["oni"] = np.array([oni.get((d.year, d.month), np.nan) for d in dates])
    for k, v in hist.items():
        if not k.startswith("_"):
            log.info("predictor %-6s %5.1f%% of days available", k, 100 * np.isfinite(v).mean())
    return hist


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--climatology", default=os.environ.get("TELE_CLIMATOLOGY", os.path.join(HERE, "climatology.npz")))
    ap.add_argument("--state", default=os.environ.get("TELE_STATE_DIR", os.path.join(HERE, "..", "web", "_state")))
    ap.add_argument("--data", default=os.environ.get("TELE_DATA_DIR", os.path.join(HERE, "..", "web", "data")))
    ap.add_argument("--start", type=int, default=1979)
    ap.add_argument("--end", type=int, default=dt.date.today().year - 1)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    clim = dict(np.load(a.climatology, allow_pickle=False))
    cl = Climatology(a.climatology)
    years = list(range(a.start, a.end + 1))
    dates = [dt.date(years[0], 1, 1) + dt.timedelta(days=i)
             for i in range((dt.date(years[-1], 12, 31) - dt.date(years[0], 1, 1)).days + 1)]
    readers = {
        "rmm": lambda d: bc.rmm_history(clim, years, d),
        "aam": lambda d: bc.aam_history(clim, years, d),
        "bering": lambda d: bc.bering_history(clim, years, d, monthly=bc.official_bering_monthly(years)),
        "patterns": lambda d, bad: pattern_history(cl, years, d, bad_years=bad),
        "oni": lambda: bc.fetch_text(bc.ONI_URL, "oni.txt"),
    }
    us = bc.load_us_data(years, dates, bc.read_cpc)
    hist = histories(clim, cl, years, dates, readers)
    train(us, hist, years, os.path.join(a.state, "outlook_model.npz"), os.path.join(a.data, "outlook", "skill.json"))


if __name__ == "__main__":
    main()
