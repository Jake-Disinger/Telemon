"""Experimental outlook: training recovers a planted relationship, cross-validated skill is
sensible, and the daily step turns forecasts into consistent probability maps."""
import datetime as dt
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import build_composites as bc                                  # noqa: E402
import build_outlook_model as bom                              # noqa: E402
import make_outlook as mo                                      # noqa: E402
from tele import outlook as ol                                 # noqa: E402

YEARS = list(range(2001, 2009))


def ar1(n, rng, r=0.9):
    x = np.zeros(n)
    for i in range(1, n):
        x[i] = r * x[i - 1] + np.sqrt(1 - r * r) * rng.normal()
    return x


def fake(rng=np.random.default_rng(11)):
    dates = [dt.date(YEARS[0], 1, 1) + dt.timedelta(days=i) for i in range((dt.date(YEARS[-1], 12, 31) - dt.date(YEARS[0], 1, 1)).days + 1)]
    N = len(dates)
    lats = 49.75 - np.arange(26); lons = 234.25 + np.arange(60)
    LA, LO = np.meshgrid(lats, lons, indexing="ij")
    ocean = ((LA < 31) & (LO < 243)) | ((LA < 40) & (LO > 289))
    east = (LO > 270) & ~ocean
    hist = {k: ar1(N, rng) for k in ("nao", "ao", "pna", "epo", "aam", "bering")}
    ang = 2 * np.pi * np.arange(N) / 45
    hist["rmm1"], hist["rmm2"] = 1.3 * np.cos(ang), 1.3 * np.sin(ang)
    hist["gwox"], hist["gwoy"] = bc.gwo_xy(hist["aam"])
    hist["oni"] = np.repeat(np.where(np.arange(len(YEARS)) % 2, 1.2, -0.8), [366 if y % 4 == 0 else 365 for y in YEARS])
    doy = np.array([d.timetuple().tm_yday for d in dates])
    T = 10 - 10 * np.cos(2 * np.pi * (doy - 15) / 365)
    T = np.broadcast_to(T[:, None, None], (N, 26, 60)).copy() + rng.normal(scale=1.5, size=(N, 26, 60))
    T[:, east] += (-2.0 / 1.8) * hist["ao"][:, None]            # cold East when the AO is positive
    T[:, ocean] = np.nan
    P = rng.gamma(0.7, 3.0, size=(N, 26, 60)); P[:, ocean] = np.nan
    us = bc.USData(dates, lats, lons, T.astype(np.float32), P.astype(np.float32))
    return us, hist, east


def test_training_recovers_ao_signal(tmp_path):
    us, hist, east = fake()
    meta = bom.train(us, hist, YEARS, str(tmp_path / "m.npz"), str(tmp_path / "outlook" / "skill.json"), min_rows=200)
    key = "t|d6_10|tele|1"
    info = meta["combos"][key]
    assert info["features"][:2] == ["nao", "ao"] and info["corr"] > 0.2
    m = mo.Model(str(tmp_path / "m.npz"))
    W = m.get(key, "W"); xsd = m.get(key, "xsd")
    ao_w = W[1] / xsd[1]                                       # F per unit AO
    e = east.ravel()[us.cells]
    assert np.mean(ao_w[e]) < -1.5 and abs(np.mean(ao_w[~e])) < 0.4
    sk = json.load(open(tmp_path / "outlook" / "skill.json"))
    corr = bc.unpack(sk["maps"][key]["corr"], 100)
    assert np.nanmean(corr[e]) > 0.6 and abs(np.nanmean(corr[~e])) < 0.2
    # week 3-4 has only lagged predictors here -> little skill, honestly reported
    assert sk["summary"]["t|wk34|tele|1"]["corr"] < info["corr"]
    # both versions trained; Bering adds nothing in this world
    assert "t|d6_10|bsr|1" in meta["combos"]



def test_daily_outlook(tmp_path):
    model_dir = tmp_path / "state"; model_dir.mkdir()
    us, hist, east = fake()
    bom.train(us, hist, YEARS, str(model_dir / "outlook_model.npz"), str(tmp_path / "data" / "outlook" / "skill.json"), min_rows=200)
    data = tmp_path / "data"; (data / "runs" / "gfs").mkdir(parents=True); (data / "runs" / "gefs").mkdir()
    (data / "composites").mkdir()
    t0 = dt.datetime(2026, 1, 20)
    times = [(t0 - dt.timedelta(hours=6 * i)).strftime(mo.TFMT) for i in range(40, -1, -1)]
    an = {"times": times}
    for k in ("nao", "ao", "pna", "epo", "aam"):
        an[k] = [0.1] * len(times)
    an["rmm1"] = [1.0] * len(times); an["rmm2"] = [0.5] * len(times)
    json.dump(an, open(data / "analysis.json", "w"))
    steps = list(range(0, 385, 12))
    for m, ao in (("gfs", 2.5), ("gefs", 1.5)):
        key = "value" if m == "gfs" else "mean"
        ind = {k: {key: [0.0] * len(steps)} for k in ("nao", "pna", "epo", "aam")}
        ind["ao"] = {key: [ao] * len(steps)}
        json.dump({"run": t0.strftime(mo.TFMT), "steps": steps, "indices": ind}, open(data / "runs" / m / f"{t0:%Y%m%d%H}.json", "w"))
    json.dump({"oni": 1.6, "season": "NDJ", "year": 2025, "category": "seln", "label": "Strong El Niño"}, open(data / "enso.json", "w"))
    json.dump({"products": {"bsr": {"box": bc.BERING, "sd": [100.0] * 366}}}, open(data / "composites" / "index.json", "w"))
    res = mo.make(str(data), str(model_dir), ["gfs", "gefs", "hres"])
    assert res and res["issued"] == "2026-01-20" and set(res["runs"]) == {"gfs", "gefs"}
    k = "d6_10|tele|t"
    cons = res["maps"][k]["consensus"]
    e = east.ravel()[us.cells]
    mean = bc.unpack(cons["mean"], 5)
    below = bc.unpack(cons["b3"], 1); near = bc.unpack(cons["n3"], 1); above = bc.unpack(cons["a3"], 1)
    assert np.nanmean(mean[e]) < -2.5                       # AO about +2 -> about 4 F colder
    assert np.nanmean(below[e]) > 60 and np.nanmean(above[e]) < 15
    assert np.all(np.abs(below + near + above - 100) <= 2)  # categories add up
    assert res["maps"][k]["spread"] > 0                      # GFS and GEFS disagree -> spread
    gfs = bc.unpack(res["maps"][k]["sources"]["gfs"]["mean"], 5)
    gefs = bc.unpack(res["maps"][k]["sources"]["gefs"]["mean"], 5)
    assert np.nanmean(gfs[e]) < np.nanmean(gefs[e])         # stronger AO -> colder
    assert "wk34|bsr|p" in res["maps"] and any("Strong El Niño" in f for f in res["flags"])
    assert os.path.exists(data / "outlook" / "archive" / "20260120.json")
    # ---- analogs: third outlook and the ranked list
    assert os.path.exists(model_dir / "analog_db.npz")
    assert "d6_10|analog|t" in res["maps"] and "wk34|analog|p" in res["maps"]
    al = json.load(open(data / "outlook" / "analogs.json"))
    a = al["analogs"]["d6_10"]
    assert a["target"]["ao"] == 2.0 and a["k"] >= 20
    ev = a["events"]
    assert 10 <= len(ev) <= mo.TOP_EVENTS
    assert all(ev[i]["dist"] <= ev[i + 1]["dist"] for i in range(len(ev) - 1))
    ds = sorted(dt.date.fromisoformat(x["date"]) for x in ev)
    assert all((ds[i + 1] - ds[i]).days > mo.EVENT_GAP for i in range(len(ds) - 1))     # separate events
    assert np.mean([x["values"]["ao"] for x in ev[:5]]) > 0.5                           # leans to the strong +AO (11 features matched at once)
    assert all(int(x["date"][5:7]) in (12, 1, 2) for x in ev)                           # same season
    comp = bc.unpack(a["composite"]["t"], 5)
    assert np.nanmean(comp[e]) < -1.5 and abs(np.nanmean(comp[~e])) < 1.0              # analogs see the cold East
    blend = bc.unpack(res["maps"]["d6_10|analog|t"]["consensus"]["mean"], 5)
    assert np.nanmean(blend[e]) < -1.5
    assert 0.0 <= a["blend_weight"]["t"] <= 1.0
    lb, ln_, la = (bc.unpack(res["maps"]["d6_10|analog|t"]["consensus"][c], 1) for c in ("b3", "n3", "a3"))
    assert np.all(np.abs(lb + ln_ + la - 100) <= 2)
    hist_js = json.load(open(data / "analogs" / "history.json"))
    assert len(hist_js["series"]["ao"]) == len(us.dates)
    months = json.load(open(data / "analogs" / "months.json"))
    assert "2003-01" in months["months"] and "t" in months["months"]["2003-01"]
    assert mo.make(str(data), str(model_dir), ["gfs", "gefs"]) is None     # unchanged -> skipped


def test_analog_pick_caps_years():
    D = np.array([[0.1, 0.2, 0.3, 0.4, 0.5, np.inf]])
    yrs = np.array([1, 1, 1, 2, 2, 3])
    idx = bom.analog_pick(D, yrs, k=4, per_year=2)
    assert list(idx[0]) == [0, 1, 3, 4]
    idx = bom.analog_pick(D, yrs, k=6, per_year=2)
    assert list(idx[0]) == [0, 1, 3, 4, -1, -1]           # inf (same year) never picked
