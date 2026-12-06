# -*- coding: utf-8 -*-
"""采集 6 只标的最优参数对比，用于报告中的「参数不可跨资产迁移」论证。"""
import csv
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from core.factors import compute_all          # noqa: E402
from core.optimize import grid_search         # noqa: E402
from core.decide_factory import make_decide, default_grid   # noqa: E402

START, END = "2022-01-01", "2025-12-31"
FACTORS = ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"]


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
    grid = default_grid("g01_multi_trend")
    # make_decide 是工厂：给定参数返回决策函数
    factory = lambda p: make_decide("g01_multi_trend", p)   # noqa: E731

    result = []
    for a in uni["assets"]:
        aid = a["asset_id"]
        bars = load_bars(aid)
        r = grid_search(bars, FACTORS, grid, factory, START, END)
        b = r["best"]
        rec = {
            "asset": aid,
            "name": a["name"],
            "role": a.get("role"),
            "entry_adx": b["params"].get("entry_adx"),
            "exit_adx": b["params"].get("exit_adx"),
            "sharpe": b["metrics"].get("sharpe"),
            "cum_return": b["metrics"].get("cum_return"),
            "trade_count": b["metrics"].get("trade_count"),
        }
        result.append(rec)
        print("%-8s %-12s entry=%-5s exit=%-5s 夏普=%.3f 收益=%.2f%% 交易=%d" % (
            aid, a["name"], rec["entry_adx"], rec["exit_adx"],
            rec["sharpe"] or 0, (rec["cum_return"] or 0) * 100, rec["trade_count"] or 0))

    out = os.path.join(ROOT, "results", "optimize_robustness", "param_by_asset.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"start": START, "end": END, "rows": result},
                  f, ensure_ascii=False, indent=2)
    print("\n已写入:", os.path.relpath(out, ROOT))


if __name__ == "__main__":
    main()