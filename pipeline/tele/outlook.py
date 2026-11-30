"""Shared definitions for the experimental teleconnection outlook (training in
build_outlook_model.py, daily maps in make_outlook.py), so both build predictors and
probabilities the same way.

Perfect-prognosis regression: for an issue day t0 and a period of days a..b after it,
  * pattern indices (NAO, AO, PNA, EPO, AAM) are averaged over the target period itself
    (from model forecasts in real time) for 6-10 and 8-14 days; for weeks 3-4, beyond the
    index forecasts, their 5-day mean ending at t0 is used instead;
  * precursors (MJO RMM1/RMM2, GWO x/y, ONI) are taken at t0;
  * the Bering Sea index is averaged over the period shifted back 18 days (version "bsr").
Optional interaction terms (ENSO x MJO/GWO and a few pattern pairs) are kept only where
cross-validation says they help.
"""
import math

import numpy as np

PERIODS = {"d6_10": (6, 10), "d8_14": (8, 14), "wk34": (15, 28)}
PERIOD_LABELS = {"d6_10": "6-10 day", "d8_14": "8-14 day", "wk34": "Week 3-4"}
BERING_LAG = 18
PATTERNS = ["nao", "ao", "pna", "epo", "aam"]
PRECURSORS = ["rmm1", "rmm2", "gwox", "gwoy", "oni"]
INTERACTIONS = [("oni", "rmm1"), ("oni", "rmm2"), ("oni", "gwox"), ("oni", "gwoy"),
                ("ao", "pna"), ("nao", "pna"), ("epo", "pna")]
VERSIONS = {"tele": "Teleconnections", "bsr": "Teleconnections + Bering Sea Rule"}


def pattern_window(period):
    a, b = PERIODS[period]
    return (a, b) if period != "wk34" else (-4, 0)


def bering_window(period):
    a, b = PERIODS[period]
    return a - BERING_LAG, b - BERING_LAG


def feature_names(version, full):
    names = PATTERNS + PRECURSORS + (["bering"] if version == "bsr" else [])
    if full:
        names += [f"{p}*{q}" for p, q in INTERACTIONS]
    return names


def features(vals, version, full):
    """vals: name -> array (or scalar) of predictor values. Returns (n, k) matrix."""
    cols = []
    for name in feature_names(version, full):
        if "*" in name:
            p, q = name.split("*")
            cols.append(np.asarray(vals[p], float) * np.asarray(vals[q], float))
        else:
            cols.append(np.asarray(vals[name], float))
    return np.column_stack([np.atleast_1d(c) for c in cols])


def _phi(z):
    z = np.asarray(z, float)
    return 0.5 * (1.0 + np.vectorize(math.erf)(z / math.sqrt(2.0)))


def probabilities(mean, sd, q33, q50, q67):
    """Normal forecast distribution vs climatological category bounds ->
    dict of P(above median), P(below lower tercile), P(near), P(above upper tercile)."""
    sd = np.maximum(np.asarray(sd, float), 1e-6)
    p_above2 = 1.0 - _phi((q50 - mean) / sd)
    p_below3 = _phi((q33 - mean) / sd)
    p_above3 = 1.0 - _phi((q67 - mean) / sd)
    p_near3 = np.clip(1.0 - p_below3 - p_above3, 0.0, 1.0)
    return {"a2": p_above2, "b3": p_below3, "n3": p_near3, "a3": p_above3}
