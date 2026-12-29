#!/usr/bin/env python3
"""Daily experimental teleconnection outlook (run by the Ingest workflow).

Uses the model trained by build_outlook_model.py and today's inputs:
  * observed indices (analysis.json), ONI (enso.json), Bering Sea index from the stored
    North Pacific maps;
  * each model's latest index forecasts for the 6-10 and 8-14 day periods.
Each model gives its own outlook; the consensus is their average, with the spread between
models added to the forecast uncertainty. Week 3-4 uses observed precursors only.

Analogs: the same inputs (consensus of the models) are matched against every day of
1979-last year in the same season; the closest days (at most 3 per year) are averaged and
blended with the Bering-version outlook at the trained weight -> a third outlook
("Teleconnections + Analogs"). The ranked analog list with each analog's maps goes to
<data_dir>/outlook/analogs.json for the Analogs tab.

Writes <data_dir>/outlook/latest.json and an archive copy per issue day (kept 120 days)
for verification. Skips the work when nothing has changed since the last run.

  python make_outlook.py
"""
import datetime as dt
import glob
import hashlib
import json
import logging
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import build_composites as bc                  # noqa: E402
from tele import outlook as ol                 # noqa: E402
from tele.climo import cal_index               # noqa: E402

log = logging.getLogger("tele")
TFMT = "%Y%m%d%H"
KEEP_DAYS = 120
OUTPUT_VERSION = 2
TOP_EVENTS = 15                 # analogs listed on the page (separate events)
EVENT_GAP = 10                  # days: closer analogs count as the same event


class AnalogDB:
    """Daily history saved by build_outlook_model.py (analog_db.npz)."""

    def __init__(self, path):
        z = np.load(path, allow_pickle=False)
        self.dates = [dt.date(int(d) // 10000, int(d) // 100 % 100, int(d) % 100) for d in z["dates"]]
        self.month = np.array([d.month for d in self.dates])
        self.year = np.array([d.year for d in self.dates])
        self.ks = np.array([cal_index(d) for d in self.dates])
        self.T = np.where(z["T"] == -128, np.nan, z["T"] / 3.0).astype(np.float32)
        Pc = z["P"].astype(np.float32)
        self.P = np.where(z["P"] == -128, np.nan, (Pc / 10.0) ** 3).astype(np.float32)
        self.z = z

    def X(self, period):
        return self.z[f"X__{period}"]

    def window(self, i, a, b, A):
        if i + a < 0 or i + b >= len(self.dates):
            return None
        with np.errstate(invalid="ignore"):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                return np.nanmean(A[i + a:i + b + 1], 0)

    def outcome(self, i, period):
        """Observed outcome of issue day i for `period`: T anomaly (F), transformed
        precipitation anomaly (as in training), precipitation % of normal."""
        a, b = ol.PERIODS[period]
        t = self.window(i, a, b, self.T)
        pw = self.window(i, a, b, self.P)
        if t is None or pw is None:
            return None
        k = self.ks[i]
        zc = self.z[f"zcd__{period}"][k]
        pc = self.z[f"pcd__{period}"][k]
        with np.errstate(invalid="ignore", divide="ignore"):
            pct = np.where(pc > 0.3, 100.0 * pw / pc, np.nan)
        return t, np.cbrt(np.maximum(pw, 0)) - zc, pct

    def search(self, target, mu, sd, weights, months, k, per_year):
        """target: feature vector. Returns (order of candidate rows by distance,
        distances in weighted-RMS standard deviations, picked rows for the blend)."""
        X = self.X_cur
        ok = np.isin(self.month, months) & np.isfinite(X).all(1)
        rows = np.where(ok)[0]
        Z = (X[rows] - mu) / sd
        zt = (np.asarray(target) - mu) / sd
        w = np.asarray(weights)
        d = np.sqrt(((Z - zt) ** 2 * w).sum(1) / w.sum())
        order = np.argsort(d)
        picks, cnt = [], {}
        for j in order:
            y = self.year[rows[j]]
            if cnt.get(y, 0) >= per_year:
                continue
            cnt[y] = cnt.get(y, 0) + 1
            picks.append(j)
            if len(picks) == k:
                break
        return rows, d, order, picks


def run_analogs(db, model, period, m_cal, target, reg, out):
    """Analog search for one period. reg: {var: (mean, spread)} of the Bering-version
    consensus. Adds the blended maps to out["maps"] and returns the page summary."""
    kt = f"t|{period}|analog|{m_cal}"
    info = model.meta["combos"].get(kt)
    if info is None:
        return None
    names = info["features"]
    db.X_cur = db.X(period)
    smon = [(m_cal - 2) % 12 + 1, m_cal, m_cal % 12 + 1]
    rows, d, order, picks = db.search([target[n] for n in names], model.get(kt, "amu"), model.get(kt, "asd"),
                                      info["weights"], smon, info["k"], info["per_year"])
    outs = {}
    for j in picks:
        o = db.outcome(rows[j], period)
        if o is not None:
            outs[j] = o
    if len(outs) < 5:
        return None
    A = {"t": np.nanmean([o[0] for o in outs.values()], 0), "p": np.nanmean([o[1] for o in outs.values()], 0)}
    pct = np.nanmean([o[2] for o in outs.values()], 0)
    above = 100.0 * np.nanmean([o[0] > 0 for o in outs.values()], 0)
    blend = {}
    for var in ("t", "p"):
        key = f"{var}|{period}|analog|{m_cal}"
        if key not in model.meta["combos"] or var not in reg:
            continue
        w = float(model.get(key, "w")[0])
        rmean, rspread = reg[var]
        mean = (1 - w) * rmean + w * A[var]
        sdres, q = model.get(key, "sdres"), model.get(key, "q")
        pr = ol.probabilities(mean, np.sqrt(sdres ** 2 + ((1 - w) * rspread) ** 2), q[0], q[1], q[2])
        cons = {"mean": encode_mean(model, key, var, mean)}
        cons.update({k: bc.pack(100 * v, 1, 0, 0, 100) for k, v in pr.items()})
        aonly = {"mean": encode_mean(model, key, var, A[var])}
        out["maps"][f"{period}|analog|{var}"] = {"consensus": cons, "sources": {"analogs only": aonly},
                                                 "spread": round(float(np.nanmean((1 - w) * rspread)), 3)}
        out["skill"][f"{period}|analog|{var}"] = model.meta["combos"][key]
        blend[var] = w
    # separate events for the list: skip days within EVENT_GAP of one already listed
    events, taken = [], []
    for j in order:
        i = rows[j]
        if any(abs(i - t) <= EVENT_GAP for t in taken):
            continue
        o = db.outcome(i, period)
        if o is None:
            continue
        taken.append(i)
        x = db.X_cur[i]
        events.append({"date": str(db.dates[i]), "dist": round(float(d[j]), 3),
                       "values": {n: round(float(v), 2) for n, v in zip(names, x)},
                       "t": bc.pack(o[0], 5), "p": bc.pack(o[2], 0.5, 100, -50, 127),
                       "in_blend": bool(j in outs)})
        if len(events) == TOP_EVENTS:
            break
    dsorted = d[order]
    return {"target": {n: round(float(target[n]), 2) for n in names}, "weights": info["weights"],
            "features": names, "k": len(outs), "candidates": int(len(rows)),
            "median_dist": round(float(np.median(dsorted)), 3), "blend_weight": blend,
            "skill": {v: {"blend": {x: model.meta["combos"][f"{v}|{period}|analog|{m_cal}"][x] for x in ("corr", "hss2", "hss3")},
                          "analog_only": model.meta["combos"][f"{v}|{period}|analog|{m_cal}"]["analog_only"]}
                      for v in ("t", "p") if f"{v}|{period}|analog|{m_cal}" in model.meta["combos"]},
            "composite": {"t": bc.pack(A["t"], 5), "p": bc.pack(pct, 0.5, 100, -50, 127), "above": bc.pack(above, 1, 0, 0, 100)},
            "picked": [str(db.dates[rows[j]]) for j in outs],
            "events": events}


def _t(s):
    return dt.datetime.strptime(s, TFMT)


def daily_obs(an):
    """analysis.json -> {name: {date: daily mean}}"""
    out = {}
    for k in ("nao", "ao", "pna", "epo", "aam", "rmm1", "rmm2"):
        acc = {}
        for t, v in zip(an["times"], an.get(k, [])):
            if v is not None:
                acc.setdefault(_t(t).date(), []).append(v)
        out[k] = {d: float(np.mean(v)) for d, v in acc.items()}
    return out


def bias_shifts(data_dir, opts):
    """Lead-day mean errors from scorecard.json -> f(model, index, hours) to subtract.

    Shrunk toward zero for small samples (bias * n / (n + shrink_n)), the same
    correction the page's Bias menu applies. Returns None when switched off."""
    if not opts or not opts.get("enabled", True):
        return None
    try:
        sc = json.load(open(os.path.join(data_dir, "scorecard.json")))
    except (OSError, ValueError):
        return None
    k, nmin, top = opts.get("shrink_n", 40), opts.get("min_n", 20), sc.get("max_lead", 16)

    def f(model, name, h):
        scores = sc.get("models", {}).get(model, {}).get(name, {})
        # leads without enough verified runs keep the shift of the longest lead that has them
        for L in range(max(1, min(top, int((h + 12) // 24))), 0, -1):
            e = scores.get(str(L))
            if e and e.get("n", 0) >= nmin and e.get("bias") is not None:
                return e["bias"] * e["n"] / (e["n"] + k)
        return 0.0
    return f


def daily_forecast(run, name, shift=None, model=None):
    """run json -> {date: daily mean} for an index (deterministic value or ensemble mean)."""
    blk = run.get("indices", {}).get(name)
    s = blk and (blk.get("value") or blk.get("mean"))
    if not s:
        return {}
    t0 = _t(run["run"])
    acc = {}
    for h, v in zip(run["steps"], s):
        if v is not None and h > 0:
            if shift:
                v = v - shift(model, name, h)
            acc.setdefault((t0 + dt.timedelta(hours=h)).date(), []).append(v)
    return {d: float(np.mean(v)) for d, v in acc.items()}


def mean_over(series, d0, a, b, min_frac=0.8):
    vals = [series.get(d0 + dt.timedelta(days=k)) for k in range(a, b + 1)]
    vals = [v for v in vals if v is not None]
    return float(np.mean(vals)) if len(vals) >= min_frac * (b - a + 1) else None


def bering_from_map(m, si, box):
    a = m.get("z500a") and m["z500a"][si]
    if not a:
        return None
    s = w = 0.0
    for r in range(m["nrows"]):
        lat = m["lat_n"] - r * m["res"]
        if not box["lat"][0] - 1e-6 <= lat <= box["lat"][1] + 1e-6:
            continue
        cw = np.cos(np.deg2rad(lat))
        for c in range(m["ncols"]):
            lon = m["lon_w"] + c * m["res"]
            if box["lon"][0] - 1e-6 <= lon <= box["lon"][1] + 1e-6:
                v = a[r * m["ncols"] + c]
                if v is not None:
                    s += v * cw; w += cw
    return s / w if w else None


def bering_series(data_dir, box, sd):
    """Observed daily Bering index (sigma) from analysis maps, and each model's forecast."""
    def sig(v, d):
        return None if v is None else v / sd[cal_index(d)]
    obs = {}
    for p in glob.glob(os.path.join(data_dir, "maps", "analysis", "*.json")):
        try:
            m = json.load(open(p)); t = _t(os.path.basename(p)[:10])
        except (OSError, ValueError):
            continue
        v = sig(bering_from_map(m, 0, box), t.date())
        if v is not None:
            obs[t.date()] = v
    fc = {}
    for mdir in glob.glob(os.path.join(data_dir, "maps", "*")):
        model = os.path.basename(mdir)
        if model == "analysis":
            continue
        files = sorted(glob.glob(os.path.join(mdir, "*.json")))
        if not files:
            continue
        try:
            m = json.load(open(files[-1])); t0 = _t(os.path.basename(files[-1])[:10])
        except (OSError, ValueError):
            continue
        acc = {}
        for si, h in enumerate(m.get("steps", [])):
            d = (t0 + dt.timedelta(hours=h)).date()
            v = sig(bering_from_map(m, si, box), d)
            if v is not None and h > 0:
                acc.setdefault(d, []).append(v)
        fc[model] = {d: float(np.mean(v)) for d, v in acc.items()}
    return obs, fc


def latest_runs(data_dir, models, t0, max_age_h=36):
    out = {}
    for m in models:
        files = sorted(glob.glob(os.path.join(data_dir, "runs", m, "*.json")))
        for p in reversed(files):
            r = os.path.basename(p)[:10]
            try:
                age = (dt.datetime.combine(t0, dt.time()) - _t(r)).total_seconds() / 3600
            except ValueError:
                continue
            if -18 <= age <= max_age_h:
                with open(p) as f:
                    out[m] = json.load(f)
                break
    return out


class Model:
    def __init__(self, path):
        z = np.load(path, allow_pickle=False)
        self.meta = json.loads(str(z["meta"]))
        self.z = z

    def get(self, key, name):
        k = f"{key}|{name}".replace("|", "__")
        return self.z[k] if k in self.z.files else None

    def predict(self, key, vals):
        W = self.get(key, "W")
        if W is None:
            return None
        info = self.meta["combos"][key]
        version = key.split("|")[2]
        X = ol.features(vals, version, info["interactions"])[0]
        return self.get(key, "ymean") + ((X - self.get(key, "xmu")) / self.get(key, "xsd")) @ W


def make(data_dir, state_dir, config_models, now=None, bias_opts=None):
    mpath = os.path.join(state_dir, "outlook_model.npz")
    if not os.path.exists(mpath):
        log.info("no outlook model yet (run Setup); skipping"); return None
    model = Model(mpath)
    dbpath = os.path.join(state_dir, "analog_db.npz")
    db = AnalogDB(dbpath) if os.path.exists(dbpath) else None
    with open(os.path.join(data_dir, "analysis.json")) as f:
        an = json.load(f)
    obs = daily_obs(an)
    zero = [t for t in an["times"] if t.endswith("00")]
    if not zero:
        return None
    t0 = _t(zero[-1]).date()
    try:
        enso = json.load(open(os.path.join(data_dir, "enso.json")))
    except (OSError, ValueError):
        enso = None
    try:
        cidx = json.load(open(os.path.join(data_dir, "composites", "index.json")))
        bsr = cidx["products"]["bsr"]
        bobs, bfc = bering_series(data_dir, bsr["box"], bsr["sd"])
    except (OSError, ValueError, KeyError):
        bobs, bfc = {}, {}
    runs = latest_runs(data_dir, config_models, t0)
    fingerprint = hashlib.md5(json.dumps([str(t0), sorted((m, r["run"]) for m, r in runs.items()), an["times"][-1],
                                          enso, model.meta["built"], sorted(bobs.items())[-3:] if bobs else []],
                                         default=str).encode()).hexdigest()
    out_dir = os.path.join(data_dir, "outlook")
    os.makedirs(os.path.join(out_dir, "archive"), exist_ok=True)
    lpath = os.path.join(out_dir, "latest.json")
    try:
        if json.load(open(lpath)).get("fingerprint") == fingerprint:
            log.info("outlook unchanged"); return None
    except (OSError, ValueError):
        pass

    # ---- inputs ----------------------------------------------------------------
    shift = bias_shifts(data_dir, bias_opts)
    fc = {m: {k: daily_forecast(r, k, shift, m) for k in ("nao", "ao", "pna", "epo", "aam")} for m, r in runs.items()}
    cons_aam = {}
    for m in fc:
        for d, v in fc[m]["aam"].items():
            cons_aam.setdefault(d, []).append(v)
    # GWO at t0 from observed AAM plus the consensus forecast for the next days (centered)
    days = [t0 + dt.timedelta(days=k) for k in range(-30, 5)]
    aam_series = np.array([obs["aam"].get(d, np.mean(cons_aam[d]) if d in cons_aam and d > t0 else np.nan) for d in days])
    gx, gy = bc.gwo_xy(aam_series)
    i0 = days.index(t0)
    oni = enso["oni"] if enso else 0.0
    pre = {"rmm1": obs["rmm1"].get(t0), "rmm2": obs["rmm2"].get(t0),
           "gwox": None if np.isnan(gx[i0]) else float(gx[i0]), "gwoy": None if np.isnan(gy[i0]) else float(gy[i0]),
           "oni": oni}
    missing = [k for k, v in pre.items() if v is None]
    for k in missing:
        pre[k] = 0.0
    bcons = {}
    for m in bfc:
        for d, v in bfc[m].items():
            bcons.setdefault(d, []).append(v)
    bser = dict(bobs)
    for d, v in bcons.items():
        if d > t0 and d not in bser:
            bser[d] = float(np.mean(v))

    def bering(period):
        a, b = ol.bering_window(period)
        v = mean_over(bser, t0, a, b, 0.5)
        return 0.0 if v is None else v

    m_cal = t0.month
    result = {"version": OUTPUT_VERSION, "fingerprint": fingerprint, "issued": str(t0),
              "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
              "model_built": model.meta["built"], "model_period": model.meta["period"],
              "grid": model.meta["grid"], "cells": model.meta["cells"],
              "periods": {p: {"label": ol.PERIOD_LABELS[p], "start": str(t0 + dt.timedelta(days=a)),
                              "end": str(t0 + dt.timedelta(days=b))} for p, (a, b) in ol.PERIODS.items()},
              "runs": {m: r["run"] for m, r in runs.items()}, "enso": enso, "missing_inputs": missing,
              "inputs": {}, "maps": {}, "skill": {}}
    analogs = {"version": OUTPUT_VERSION, "issued": str(t0), "generated": result["generated"],
               "grid": model.meta["grid"], "cells": model.meta["cells"], "periods": result["periods"],
               "model_period": model.meta["period"], "enso": enso, "missing_inputs": missing, "analogs": {}}
    for period, (a, b) in ol.PERIODS.items():
        # pattern values per source
        sources = {}
        if period == "wk34":
            vals = {k: mean_over(obs[k], t0, -4, 0, 0.6) for k in ol.PATTERNS}
            if all(v is not None for v in vals.values()):
                sources["observed"] = vals
        else:
            for m in fc:
                vals = {k: mean_over(fc[m][k], t0, a, b) for k in ol.PATTERNS}
                if all(v is not None for v in vals.values()):
                    sources[m] = vals
        result["inputs"][period] = {"patterns": sources, "precursors": pre, "bering": bering(period)}
        if not sources:
            log.warning("outlook %s: no inputs", period); continue
        reg = {}
        for version in ol.VERSIONS:
            for var in ("t", "p"):
                key = f"{var}|{period}|{version}|{m_cal}"
                if model.get(key, "W") is None:
                    continue
                preds = {}
                for src, vals in sources.items():
                    v = dict(vals, **pre)
                    v["bering"] = bering(period)
                    preds[src] = model.predict(key, {k: [x] for k, x in v.items()})
                P = np.array(list(preds.values()))
                mean = P.mean(0)
                spread = P.std(0) if len(P) > 1 else np.zeros_like(mean)
                sdres = model.get(key, "sdres")
                q = model.get(key, "q")
                pr = ol.probabilities(mean, np.sqrt(sdres ** 2 + spread ** 2), q[0], q[1], q[2])
                cons = {"mean": encode_mean(model, key, var, mean)}
                cons.update({k: bc.pack(100 * v, 1, 0, 0, 100) for k, v in pr.items()})
                per = {}
                for src, pm in preds.items():
                    pp = ol.probabilities(pm, sdres, q[0], q[1], q[2])
                    per[src] = {"mean": encode_mean(model, key, var, pm)}
                    per[src].update({k: bc.pack(100 * pp[k], 1, 0, 0, 100) for k in ("a2", "b3", "n3", "a3")})
                result["maps"][f"{period}|{version}|{var}"] = {"consensus": cons, "sources": per,
                                                                "spread": round(float(np.nanmean(spread)), 3)}
                result["skill"][f"{period}|{version}|{var}"] = model.meta["combos"][key]
                if version == "bsr":
                    reg[var] = (mean, spread)
        if db is not None:
            target = {k: float(np.mean([s[k] for s in sources.values()])) for k in ol.PATTERNS}
            target.update(pre)
            target["bering"] = bering(period)
            try:
                a_out = run_analogs(db, model, period, m_cal, target, reg, result)
            except (KeyError, ValueError) as e:
                log.warning("analogs %s failed: %s", period, e); a_out = None
            if a_out:
                analogs["analogs"][period] = a_out
    result["flags"] = flags(result, pre)
    with open(lpath, "w") as f:
        json.dump(result, f, separators=(",", ":"))
    if db is not None:
        with open(os.path.join(out_dir, "analogs.json"), "w") as f:
            json.dump(analogs, f, separators=(",", ":"))
    arch = {k: result[k] for k in ("version", "issued", "generated", "periods", "runs", "enso", "inputs", "grid", "cells", "fingerprint")}
    arch["maps"] = {k: v["consensus"] for k, v in result["maps"].items()}
    with open(os.path.join(out_dir, "archive", f"{t0:%Y%m%d}.json"), "w") as f:
        json.dump(arch, f, separators=(",", ":"))
    cutoff = t0 - dt.timedelta(days=KEEP_DAYS)
    for p in glob.glob(os.path.join(out_dir, "archive", "*.json")):
        try:
            if dt.datetime.strptime(os.path.basename(p)[:8], "%Y%m%d").date() < cutoff:
                os.remove(p)
        except ValueError:
            pass
    log.info("outlook issued %s: %d maps from %s; flags: %s", t0, len(result["maps"]),
             ", ".join(sorted(runs)) or "observed only", "; ".join(result["flags"]) or "none")
    return result


def encode_mean(model, key, var, mean):
    if var == "t":
        return bc.pack(mean, 5)                                     # F, 0.2 F steps
    zc, pw = model.get(key, "zc"), model.get(key, "pw")
    with np.errstate(invalid="ignore", divide="ignore"):
        pct = np.where(pw > 0.3, 100.0 * np.maximum(zc + mean, 0) ** 3 / pw, np.nan)
    return bc.pack(pct, 0.5, 100, -50, 127)                          # % of normal


def flags(result, pre):
    """Strong signals ("forecasts of opportunity") worth pointing out."""
    out = []
    amp = float(np.hypot(pre["rmm1"], pre["rmm2"]))
    if amp >= 1.5:
        out.append(f"Strong MJO (amplitude {amp:.1f})")
    if abs(pre["oni"]) >= 1.5:
        out.append(f"Strong {'El Niño' if pre['oni'] > 0 else 'La Niña'} (ONI {pre['oni']:+.1f})")
    g = float(np.hypot(pre["gwox"], pre["gwoy"]))
    if g >= 3:
        out.append(f"Strong GWO signal (amplitude {g:.1f})")
    for p in ("d6_10", "d8_14", "wk34"):
        b = result["inputs"].get(p, {}).get("bering")
        if b is not None and abs(b) >= 1.5:
            out.append(f"Strong Bering Sea {'trough' if b < 0 else 'ridge'} for the {ol.PERIOD_LABELS[p]} period ({b:+.1f}σ)")
        src = result["inputs"].get(p, {}).get("patterns", {})
        if src:
            for k in ("nao", "ao", "pna", "epo"):
                v = float(np.mean([s[k] for s in src.values()]))
                if abs(v) >= 1.5:
                    out.append(f"{k.upper()} {v:+.1f} forecast for the {ol.PERIOD_LABELS[p]} period")
    return out


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    from run_ingest import load_config
    cfg = load_config(os.path.join(HERE, "config.json"))
    make(cfg["data_dir"], cfg["state_dir"], list(cfg["models"]), bias_opts=cfg.get("bias_correction", {"enabled": True}))


if __name__ == "__main__":
    main()
