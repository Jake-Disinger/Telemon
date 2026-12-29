"""Bias correction used by the outlook (and mirrored on the page's Bias menu)."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import make_outlook as mo  # noqa: E402


def test_bias_shifts(tmp_path):
    sc = {"max_lead": 16, "models": {"gfs": {"aam": {"1": {"n": 40, "bias": -0.2}, "10": {"n": 160, "bias": -1.5},
                                                     "16": {"n": 10, "bias": -2.0}}}}}
    json.dump(sc, open(tmp_path / "scorecard.json", "w"))
    f = mo.bias_shifts(str(tmp_path), {"enabled": True, "shrink_n": 40, "min_n": 20})
    assert abs(f("gfs", "aam", 240) - (-1.5 * 160 / 200)) < 1e-9      # lead day 10
    assert abs(f("gfs", "aam", 6) - (-0.2 * 40 / 80)) < 1e-9          # day 0-1 uses lead day 1
    assert abs(f("gfs", "aam", 384) - (-1.5 * 160 / 200)) < 1e-9      # too few runs at day 16: keep day 10's
    assert f("eps", "aam", 240) == 0.0                                 # no scores
    assert mo.bias_shifts(str(tmp_path), {"enabled": False}) is None
    run = {"run": "2026122700", "steps": [0, 228, 240, 252], "indices": {"aam": {"value": [0.0, 1.0, 1.0, 1.0]}}}
    raw = mo.daily_forecast(run, "aam")
    cor = mo.daily_forecast(run, "aam", f, "gfs")
    d = sorted(raw)[-1]
    assert cor[d] > raw[d]                                             # negative bias removed
