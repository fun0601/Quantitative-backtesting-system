# -*- coding: utf-8 -*-
"""采集「同一因子在不同资产上的 IC」对比，用于论证因子有效性依赖资产类别。"""
import csv
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from core import factor_analysis as fa       # noqa: E402
from core.factors import catalog             # noqa: E402
from core.factors import compute_all          # noqa: E402
from core.factor_analysis import analyze_all  # noqa: E402

WINDOW, FORWARD = 120, 5


def load_bars(asset):
    path = os.path.join(ROOT, "data", "etf_universe.csv")
    out = []
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["asset"] != asset:
                continue
            out.append({
                "date": r["date"],
                "open": float(r["open"]), "high": float(r["high"]),
                "low": float(r["low"]), "close": float(r["close"]),
                "volume": float(r["volume"]),
            })
    return out


def main():
    uni = json.load(open(os.path.join(ROOT, "data", "universe.json"), encoding="utf-8"))
    ids = [f["factor_id"] for f in catalog()]

    per_asset = {}
    for a in uni["assets"]:
        bars = load_bars(a["asset_id"])
        res = analyze_all(bars, ids, window=WINDOW, forward=FORWARD)
        per_asset[a["asset_id"]] = {f["factor_id"]: f.get("ic_mean") for f in res["factors"]}
        top = sorted(res["factors"], key=lambda x: -abs(x.get("ic_mean") or 0))[:3]
        print("%-8s 前三: %s" % (a["asset_id"], "  ".join(
            "%s=%+.3f" % (t["factor_id"].replace("G01_", ""), t["ic_mean"] or 0) for t in top)))

    out = os.path.join(ROOT, "results", "factor_analysis", "ic_by_asset.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"window": WINDOW, "forward": FORWARD, "by_asset": per_asset},
                  f, ensure_ascii=False, indent=2)
    print("\n已写入:", os.path.relpath(out, ROOT))


if __name__ == "__main__":
    main()