#!/usr/bin/env python3
"""Latest Oceanic Nino Index from CPC -> <data_dir>/enso.json, used by the US composite
panels to show the current ENSO state (and offer it as the ENSO subset). The file is only
rewritten when the value changes. Run by the Ingest workflow; failures are harmless.

  python enso_status.py
"""
import json
import logging
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_composites import ENSO, ONI_URL, parse_oni, season_label   # noqa: E402

log = logging.getLogger("tele")


def category(v):
    if v <= -1.5:
        return "slan"
    if v <= -0.5:
        return "lan"
    if v >= 1.5:
        return "seln"
    if v >= 0.5:
        return "eln"
    return "neu"


def status(text):
    oni = parse_oni(text)
    if not oni:
        return None
    (y, m), v = max(oni.items())
    key = category(v)
    return {"season": season_label(m), "year": y, "month": m, "oni": v, "category": key,
            "label": dict((k, lab) for k, lab, *_ in ENSO)[key]}


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    from run_ingest import load_config
    from tele.gribio import http_get
    cfg = load_config(os.path.join(HERE, "config.json"))
    b = http_get(ONI_URL, timeout=60)
    if not b:
        log.warning("could not download the ONI table"); return
    st = status(b.decode("utf-8", "replace"))
    if not st:
        log.warning("ONI table empty"); return
    path = os.path.join(cfg["data_dir"], "enso.json")
    try:
        with open(path) as f:
            if json.load(f) == st:
                log.info("ENSO status unchanged (%s %d ONI %+.2f)", st["season"], st["year"], st["oni"]); return
    except (OSError, ValueError):
        pass
    with open(path, "w") as f:
        json.dump(st, f)
    log.info("ENSO status: %s %d ONI %+.2f -> %s", st["season"], st["year"], st["oni"], st["label"])


if __name__ == "__main__":
    main()
