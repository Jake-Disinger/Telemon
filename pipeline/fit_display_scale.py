#!/usr/bin/env python3
"""Fit the page's optional "weathermodels.com scale" from saved weathermodels.com charts.

weathermodels.com draws the same NAO/AO/PNA/EPO patterns as this site, but on a
different scale (their NAO and PNA swing about twice as far, their EPO about a quarter
less). This script reads their chart images, digitizes the observed line and the GFS
and ECMWF HRES forecasts, pairs every point with this site's value for the same run and
time, and fits  theirs = gain * ours + offset  for each index. The page applies that
fit when the viewer picks the weathermodels.com scale. The scorecard, outlook and
everything stored in data/ stay on the CPC scale.

Save charts as  reference/weathermodels/<YYYYMMDDHH>_<index>.png  (e.g.
2026121500_nao.png; the run is the one in their "Updated -->" label). Every saved
chart whose run is still stored is used, so the fit improves as more are added.

  python fit_display_scale.py            # writes <data_dir>/display_scale.json
"""
import argparse
import datetime as dt
import glob
import json
import logging
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

log = logging.getLogger("tele")
INDICES = ("nao", "ao", "pna", "epo")
REF_DIR = os.path.join(HERE, "..", "reference", "weathermodels")
MIN_POINTS, MIN_CORR = 25, 0.9


# ---- chart geometry ------------------------------------------------------------
def _runs_of_true(mask):
    """Start/end of consecutive True stretches."""
    idx = np.flatnonzero(mask)
    if not idx.size:
        return []
    cuts = np.flatnonzero(np.diff(idx) > 1)
    starts = np.r_[idx[0], idx[cuts + 1]]
    ends = np.r_[idx[cuts], idx[-1]]
    return list(zip(starts, ends))


def geometry(img):
    """Plot box, zero line, pixels per index unit and pixels per day from the image."""
    s = img.astype(int).sum(2)
    dark = s < 150
    h, w = dark.shape
    rows = [r for r in range(h) if dark[r].sum() > 0.8 * w]          # top/bottom frame lines
    cols = [c for c in range(w) if dark[:, c].sum() > 0.6 * h]       # left/right frame lines
    if len(rows) < 2 or len(cols) < 2:
        raise ValueError("chart frame not found")
    top, bot = min(rows), max(rows)
    left, right = min(cols), max(cols)
    inner = dark[top + 3:bot - 2, left + 3:right - 2]
    zr = int(np.argmax(inner.sum(1))) + top + 3                       # thick zero line
    zero = float(np.mean([r for r in range(zr - 2, zr + 3) if dark[r, left + 3:right - 2].mean() > 0.5]))
    # dotted grid: grey pixels, every index unit (rows) and every 2 days (columns)
    b, g, r = (img[..., i].astype(int) for i in range(3))
    grey = (abs(r - g) < 12) & (abs(g - b) < 12) & (r > 120) & (r < 225)
    gr = grey[top + 3:bot - 2, left + 3:right - 2]
    row_hits = [top + 3 + (a + e) / 2 for a, e in _runs_of_true(gr.sum(1) > 0.15 * gr.shape[1])]
    col_hits = [left + 3 + (a + e) / 2 for a, e in _runs_of_true(gr.sum(0) > 0.15 * gr.shape[0])]
    if len(row_hits) < 3 or len(col_hits) < 3:
        raise ValueError("grid lines not found")
    px_unit = float(np.median(np.diff(sorted(row_hits))))
    px_day = float(np.median(np.diff(sorted(col_hits)))) / 2.0
    return dict(top=top, bot=bot, left=left, right=right, zero=zero, px_unit=px_unit, px_day=px_day)


def _components(mask, min_area):
    import cv2
    m = mask.astype(np.uint8) * 255
    k, lab, st, cen = cv2.connectedComponentsWithStats(m)
    return [(cx, cy) for (cx, cy), s in zip(cen[1:], st[1:]) if s[4] >= min_area]


def digitize(path):
    """-> geometry, observed points [(x_px, value)], gfs [(x_px, value)], hres [...]."""
    import cv2
    img = cv2.imread(path)
    if img is None:
        raise ValueError("cannot read image")
    G = geometry(img)
    b, g, r = (img[..., i].astype(int) for i in range(3))
    val = lambda y: (G["zero"] - y) / G["px_unit"]
    inside = np.zeros(r.shape, bool)
    inside[G["top"] + 4:G["bot"] - 3, G["left"] + 4:G["right"] - 3] = True
    # observed: black hollow circles
    blk = ((r + g + b) < 200) & inside
    blk_img = cv2.GaussianBlur(blk.astype(np.uint8) * 255, (3, 3), 0)
    c = cv2.HoughCircles(blk_img, cv2.HOUGH_GRADIENT, dp=1, minDist=7, param1=50, param2=9,
                         minRadius=4, maxRadius=8)
    obs = [] if c is None else [(float(x), val(float(y))) for x, y, _ in c[0]]
    # the observed line ends where the coloured model markers begin (the run time)
    sat = (np.max(img, 2).astype(int) - np.min(img, 2).astype(int) > 90) & inside
    colored_cols = np.flatnonzero(sat.sum(0) >= 3)
    if colored_cols.size:
        obs = [p for p in obs if p[0] <= colored_cols[0] + 8]
    # filled markers survive an erosion that removes outlines and connecting lines
    kern = np.ones((5, 5), np.uint8)
    out = {}
    for name, mask in (("gfs", (r > 200) & (g < 110) & (b < 110)),
                       ("hres", (b > 200) & (r < 90) & (g > 70) & (g < 160))):
        m = cv2.erode((mask & inside).astype(np.uint8) * 255, kern) > 0
        out[name] = [(cx, val(cy)) for cx, cy in _components(m, 4)]
    return G, obs, out["gfs"], out["hres"]


# ---- pairing with this site's values -------------------------------------------
def _ms(run):
    return dt.datetime.strptime(run, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc).timestamp() / 86400.0


def our_series(data_dir, model, run, idx):
    p = os.path.join(data_dir, "runs", model, run + ".json")
    if not os.path.exists(p):
        return None
    j = json.load(open(p))
    d = j["indices"].get(idx)
    if not d:
        return None
    v = d.get("value") or d.get("mean")
    t = np.array([_ms(run) + s / 24.0 for s in j["steps"]])
    y = np.array([np.nan if a is None else a for a in v], float)
    ok = np.isfinite(y)
    return (t[ok], y[ok]) if ok.sum() > 2 else None


def pairs_for_chart(path, run, idx, data_dir, analysis):
    G, obs, gfs, hres = digitize(path)
    if not obs:
        raise ValueError("no observed line found")
    t0 = _ms(run)
    x_init = max(x for x, _ in obs)                       # last observed point = run time
    day = lambda x: t0 + (x - x_init) / G["px_day"]
    P = []
    if analysis and idx in analysis:
        ta = np.array([_ms(t) for t in analysis["times"]])
        ya = np.array([np.nan if a is None else a for a in analysis[idx]], float)
        ok = np.isfinite(ya)
        for x, v in obs:
            t = day(x)
            k = np.argmin(abs(ta[ok] - t))
            if abs(ta[ok][k] - t) < 0.13:
                P.append((ya[ok][k], v, "obs"))
    for model, pts in (("gfs", gfs), ("hres", hres)):
        s = our_series(data_dir, model, run, idx)
        if s is None:
            continue
        for x, v in pts:
            t = day(x)
            if s[0][0] - 0.01 <= t <= s[0][-1] + 0.01 and t > t0 + 0.1:
                P.append((float(np.interp(t, *s)), v, model))
    return P, G


def fit(pairs):
    o = np.array([p[0] for p in pairs]); t = np.array([p[1] for p in pairs])
    gain, off = np.polyfit(o, t, 1)
    return {"gain": round(float(gain), 3), "offset": round(float(off), 3), "n": int(len(o)),
            "corr": round(float(np.corrcoef(o, t)[0, 1]), 3),
            "rms_before": round(float(np.sqrt(np.mean((o - t) ** 2))), 3),
            "rms_after": round(float(np.sqrt(np.mean((gain * o + off - t) ** 2))), 3)}


def main(argv=None):
    from run_ingest import load_config
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--ref", default=REF_DIR)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    cfg = load_config(a.config)
    data_dir = cfg["data_dir"]
    try:
        analysis = json.load(open(os.path.join(data_dir, "analysis.json")))
    except OSError:
        analysis = None
    pairs = {i: [] for i in INDICES}
    charts = []
    for path in sorted(glob.glob(os.path.join(a.ref, "*.png"))):
        m = re.match(r"(\d{10})_(nao|ao|pna|epo)\.png$", os.path.basename(path).lower())
        if not m:
            log.warning("skipping %s (name it YYYYMMDDHH_index.png)", os.path.basename(path))
            continue
        run, idx = m.groups()
        try:
            P, G = pairs_for_chart(path, run, idx, data_dir, analysis)
        except Exception as e:                                  # noqa: BLE001
            log.warning("%s: %s", os.path.basename(path), e)
            continue
        log.info("%s: %d points (%.1f px/day, %.1f px/unit)", os.path.basename(path), len(P), G["px_day"], G["px_unit"])
        pairs[idx] += P
        charts.append(os.path.basename(path))
    out_path = os.path.join(data_dir, "display_scale.json")
    old = json.load(open(out_path)) if os.path.exists(out_path) else {}
    out = {"updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "charts": charts, "indices": {}}
    for idx in INDICES:
        if len(pairs[idx]) < MIN_POINTS:
            if idx in old.get("indices", {}):
                out["indices"][idx] = old["indices"][idx]
            continue
        f = fit(pairs[idx])
        f["by_source"] = {s: sum(1 for p in pairs[idx] if p[2] == s) for s in ("obs", "gfs", "hres")}
        if f["corr"] < MIN_CORR:
            # their observed line can come from a different analysis than ours; try the
            # forecasts alone before giving up
            fc = [p for p in pairs[idx] if p[2] != "obs"]
            f2 = fit(fc) if len(fc) >= MIN_POINTS else None
            if f2 is None or f2["corr"] < MIN_CORR:
                log.warning("%s: fit rejected (corr %.2f < %.2f)", idx.upper(), f["corr"], MIN_CORR)
                continue
            log.info("%s: observed points disagree (corr %.2f with them); using the forecasts only",
                     idx.upper(), f["corr"])
            f2["by_source"] = {s: sum(1 for p in fc if p[2] == s) for s in ("obs", "gfs", "hres")}
            f2["forecast_only"] = True
            f2["corr_with_obs"] = f["corr"]
            f = f2
        out["indices"][idx] = f
        log.info("%-3s theirs = %.2f x ours %+.2f  (r %.2f, %d points; rms %.2f -> %.2f)",
                 idx.upper(), f["gain"], f["offset"], f["corr"], f["n"], f["rms_before"], f["rms_after"])
    if charts or out["indices"]:
        with open(out_path, "w") as fh:
            json.dump(out, fh, indent=1)
    return out


if __name__ == "__main__":
    main()
