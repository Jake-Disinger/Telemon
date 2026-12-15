"""fit_display_scale: chart geometry, digitizing and the linear fit, on a synthetic chart
drawn in the weathermodels.com layout (frame, dotted grid, thick zero line, black hollow
observed circles, red filled GFS circles)."""
import datetime as dt
import json
import os
import sys

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import fit_display_scale as fds  # noqa: E402

L, R, T, B = 53, 1178, 53, 545
PXU, PXD, ZERO = 49.0, 43.0, 299.0
X_INIT = 382.0


def draw_chart(path, obs, gfs):
    img = np.full((600, 1200, 3), 255, np.uint8)
    for v in range(-4, 5):                                   # dotted grid every unit
        y = int(round(ZERO - v * PXU))
        img[y, L + 4:R - 3:4] = (180, 180, 180)
    for k in range(-8, 18, 2):                               # dotted grid every 2 days
        x = int(round(X_INIT + k * PXD))
        if L + 4 < x < R - 3:
            img[T + 4:B - 3:4, x] = (180, 180, 180)
    cv2.rectangle(img, (L, T), (R, B), (0, 0, 0), 2)
    cv2.line(img, (L, int(ZERO)), (R, int(ZERO)), (0, 0, 0), 3)
    for d, v in obs:
        cv2.circle(img, (int(round(X_INIT + d * PXD)), int(round(ZERO - v * PXU))), 6, (0, 0, 0), 2)
    for d, v in gfs:
        cv2.circle(img, (int(round(X_INIT + d * PXD)), int(round(ZERO - v * PXU))), 6, (60, 60, 240), -1)
    cv2.imwrite(path, img)


def test_geometry_and_fit(tmp_path):
    run = "2026121500"
    t0 = dt.datetime(2026, 12, 15)
    ours_obs = {(-k / 4): 0.3 * np.sin(k / 3) for k in range(0, 30)}
    ours_fc = {k / 2: 0.8 * np.cos(k / 5) for k in range(0, 33)}
    gain, off = 2.5, -0.1
    draw_chart(str(tmp_path / f"{run}_nao.png"),
               [(d, gain * v + off) for d, v in ours_obs.items()],
               [(d, gain * v + off) for d, v in ours_fc.items() if d > 0])
    G = fds.geometry(cv2.imread(str(tmp_path / f"{run}_nao.png")))
    assert abs(G["zero"] - ZERO) < 1.5 and abs(G["px_unit"] - PXU) < 1 and abs(G["px_day"] - PXD) < 1

    data = tmp_path / "data"
    (data / "runs" / "gfs").mkdir(parents=True)
    times = sorted(ours_obs)
    json.dump({"times": [(t0 + dt.timedelta(days=d)).strftime("%Y%m%d%H") for d in times],
               "nao": [ours_obs[d] for d in times]}, open(data / "analysis.json", "w"))
    steps = sorted(ours_fc)
    json.dump({"run": run, "steps": [int(d * 24) for d in steps],
               "indices": {"nao": {"value": [ours_fc[d] for d in steps]}}}, open(data / "runs" / "gfs" / f"{run}.json", "w"))
    cfg = tmp_path / "cfg.json"
    json.dump({"data_dir": str(data), "state_dir": str(tmp_path), "climatology": "x", "models": {}}, open(cfg, "w"))
    out = fds.main(["--config", str(cfg), "--ref", str(tmp_path)])
    f = out["indices"]["nao"]
    assert f["corr"] > 0.98 and abs(f["gain"] - gain) < 0.15 and abs(f["offset"] - off) < 0.1
    assert f["by_source"]["obs"] >= 25 and f["by_source"]["gfs"] >= 25
