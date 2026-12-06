# -*- coding: utf-8 -*-
"""配置模板与批量运行入口。

用法：
    python src/run.py                    # 跑主方案（默认）
    python src/run.py --all              # 跑全部 6 个策略
    python src/run.py --extra            # 跑附加比较（成本 / 参数敏感性）
    python src/run.py --config cfg.json  # 跑指定配置
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import runner                              # noqa: E402
from core.strategies import STRATEGIES               # noqa: E402

DATA_PATH = "data/510300_daily_qfq.csv"
DEFAULT_START = "2022-01-01"
DEFAULT_END = "2025-12-31"

MAIN_STRATEGY = "g01_multi_trend"


def base_config(strategy_id=MAIN_STRATEGY, start=DEFAULT_START, end=DEFAULT_END,
                **over) -> dict:
    """构造一份完整配置。"""
    cfg = {
        "purpose": "historical_backtest",
        "strategy_id": strategy_id,
        "strategy_version": "2.0.0",
        "factor_table_version": "v2",
        "strategy": {},
        "data": {
            "path": DATA_PATH,
            "dataset_id": "cn_etf_510300_qfq",
            "data_version": "v1",
            "data_type": "historical",
            "asset_ids": ["510300"],
            "frequency": "daily",
            "adjust": "qfq",
        },
        "period": {"start": start, "end": end},
        "account": {"initial_cash": 100000, "initial_quantity": 0,
                    "currency": "CNY", "lot_size": 1},
        "execution": {"timezone": "+08:00", "signal_time": "15:05:00",
                      "fill": "next_open", "fill_time": "09:30:00"},
        "costs": {"commission_rate": 0.0003, "minimum_commission": 5.0,
                  "slippage_rate": 0.0005},
        "benchmark": {"implementation": "buy_and_hold"},
        "metrics": {
            "periods_per_year": 252,
            "return_form": "simple",
            "turnover_definition": "成交金额之和 / 平均权益 / 2（双边）",
            "risk_free_rate": 0.0,
        },
    }
    cfg.update(over)
    return cfg


def run_main():
    cfg = base_config(tag="main")
    cfg["note"] = "主方案：A v2 因子表 + B v2 策略，评价区间 2022-01 至 2025-12"
    return runner.run(cfg)


def run_all_strategies():
    results = []
    for sid in STRATEGIES:
        cfg = base_config(strategy_id=sid, tag="all")
        cfg["note"] = "全部策略横向对比"
        results.append(runner.run(cfg, verbose=False))
    print("=" * 78)
    print("全部策略横向对比（评价区间 %s ~ %s）" % (DEFAULT_START, DEFAULT_END))
    print("-" * 78)
    hdr = ("%-22s %9s %9s %9s %9s %7s %10s"
           % ("策略", "累计收益", "年化收益", "最大回撤", "年化波动", "交易", "总成本"))
    print(hdr)
    rows = []
    for r in results:
        m = r["metrics_rows"][0]
        rows.append((m["series_id"], m))
        print("%-22s %8.2f%% %8.2f%% %8.2f%% %8.2f%% %7s %10.2f"
              % (m["series_id"],
                 (m["cum_return"] or 0) * 100,
                 (m["annual_return"] or 0) * 100 if m["annual_return"] != "NA" else 0,
                 (m["max_drawdown"] or 0) * 100,
                 (m["annual_vol"] or 0) * 100,
                 m["trade_count"], m["total_cost"] or 0))
    return results


def run_extra():
    """附加比较：成本敏感性与 ADX 阈值敏感性。"""
    out = []

    print("=" * 78)
    print("附加比较 1：交易成本敏感性（主策略）")
    print("-" * 78)
    cost_scenarios = [
        ("zero", {"commission_rate": 0.0, "minimum_commission": 0.0,
                  "slippage_rate": 0.0}, "零成本对照"),
        ("base", {"commission_rate": 0.0003, "minimum_commission": 5.0,
                  "slippage_rate": 0.0005}, "基准：万三 + 0.05% 滑点"),
        ("high", {"commission_rate": 0.001, "minimum_commission": 5.0,
                  "slippage_rate": 0.001}, "高成本：千一 + 0.1% 滑点"),
    ]
    base_metrics = None
    for tag, costs, desc in cost_scenarios:
        cfg = base_config(tag="cost_" + tag)
        cfg["costs"] = costs
        cfg["note"] = "附加比较·成本场景：%s" % desc
        r = runner.run(cfg, verbose=False)
        m = r["metrics_rows"][0]
        out.append((tag, desc, r["run_id"], m))
        print("%-8s %-26s 累计收益 %8.2f%%  总成本 %9.2f  交易 %s"
              % (tag, desc, (m["cum_return"] or 0) * 100,
                 m["total_cost"] or 0, m["trade_count"]))
        if tag == "base":
            base_metrics = m

    print()
    print("=" * 78)
    print("附加比较 2：ADX 入场阈值敏感性（主策略）")
    print("-" * 78)
    base_cfg = base_config()
    for th in (20.0, 25.0, 30.0):
        cfg = copy.deepcopy(base_cfg)
        cfg["strategy"] = {"entry_adx": th}
        cfg["tag"] = "adx%d" % int(th)
        cfg["note"] = "附加比较·ADX 入场阈值 = %.0f" % th
        r = runner.run(cfg, verbose=False)
        m = r["metrics_rows"][0]
        out.append(("adx%d" % int(th), "ADX 入场阈值 %.0f" % th, r["run_id"], m))
        print("ADX>%-4.0f 累计收益 %8.2f%%  最大回撤 %7.2f%%  交易 %s"
              % (th, (m["cum_return"] or 0) * 100,
                 (m["max_drawdown"] or 0) * 100, m["trade_count"]))
    return out


def run_multi_asset():
    """在 6 只 ETF 上跑同一策略，检验跨资产稳健性。"""
    import json as _json
    from core import optimize as opt
    from core.decide_factory import make_decide
    from core.data import load_csv, add_warmup

    uni_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", "data", "universe.json")
    with open(uni_path, encoding="utf-8") as f:
        uni = _json.load(f)

    strat = STRATEGIES[MAIN_STRATEGY]
    print("=" * 86)
    print("跨资产稳健性：%s  区间 %s ~ %s" % (strat.name, DEFAULT_START, DEFAULT_END))
    print("-" * 86)
    print("%-8s %-14s %-12s %10s %10s %10s %8s %6s"
          % ("代码", "名称", "类别", "策略收益", "基准收益", "超额", "回撤", "交易"))

    rows = []
    for a in uni["assets"]:
        aid = a["asset_id"]
        path = os.path.join(os.path.dirname(uni_path), "etf_%s.csv" % aid)
        if not os.path.exists(path):
            continue
        bars = add_warmup(load_csv(path), DEFAULT_START, 60)
        bars = [b for b in bars if b["date"] <= DEFAULT_END]
        fv = opt.enrich_factor_values(bars, strat.factor_ids)
        r = opt.fast_backtest(bars, fv, make_decide(MAIN_STRATEGY),
                              eval_start=DEFAULT_START, eval_end=DEFAULT_END)
        m = r["metrics"]

        dates = [b["date"] for b in bars]
        i0 = next((i for i, d in enumerate(dates) if d >= DEFAULT_START), 0)
        ie = max(i for i, d in enumerate(dates) if d <= DEFAULT_END)
        bench = float(bars[ie]["close"]) / float(bars[i0]["close"]) - 1

        rows.append({
            "asset": aid, "name": a["name"], "category": a["category"],
            "cum_return": m.get("cum_return"),
            "benchmark_return": bench,
            "excess": (m.get("cum_return") - bench
                       if m.get("cum_return") not in ("NA", None) else None),
            "max_drawdown": m.get("max_drawdown"),
            "sharpe": m.get("sharpe"),
            "trade_count": m.get("trade_count"),
        })
        print("%-8s %-14s %-12s %9.2f%% %9.2f%% %9.2f%% %7.2f%% %6s"
              % (aid, a["name"], a["category"],
                 (m.get("cum_return") or 0) * 100, bench * 100,
                 ((m.get("cum_return") or 0) - bench) * 100,
                 (m.get("max_drawdown") or 0) * 100, m.get("trade_count")))

    # 归档
    out_dir = os.path.join(runner.RESULTS_DIR, "multi_asset_compare")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "multi_asset.json"), "w", encoding="utf-8") as f:
        _json.dump({"strategy_id": MAIN_STRATEGY,
                    "period": {"start": DEFAULT_START, "end": DEFAULT_END},
                    "rows": rows}, f, ensure_ascii=False, indent=2, default=str)
    print()
    print("已归档：results/multi_asset_compare/multi_asset.json")
    return rows


def run_opt_and_robust():
    """跑主策略的参数优化与稳健性检验，并归档 JSON。"""
    import json as _json
    from core import optimize as opt
    from core.decide_factory import make_decide, default_grid
    from core.data import load_csv, add_warmup

    strat = STRATEGIES[MAIN_STRATEGY]
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "..", DATA_PATH)
    bars = add_warmup(load_csv(path), DEFAULT_START, 60)
    bars = [b for b in bars if b["date"] <= DEFAULT_END]
    fids = strat.factor_ids

    out_dir = os.path.join(runner.RESULTS_DIR, "optimize_robustness")
    os.makedirs(out_dir, exist_ok=True)

    # 1) 网格
    print("=" * 78)
    print("参数网格扫描：%s" % strat.name)
    print("-" * 78)
    g = opt.grid_search(bars, fids, default_grid(MAIN_STRATEGY),
                        lambda p: make_decide(MAIN_STRATEGY, p),
                        DEFAULT_START, DEFAULT_END)
    print("扫描 %d 组，最优：%s，夏普 %.3f"
          % (g["total"], g["best"]["params"], g["best"]["metrics"]["sharpe"]))

    # 2) Walk-forward
    print()
    print("Walk-forward 滚动优化")
    print("-" * 78)
    wf = opt.walk_forward(bars, fids,
                          lambda p: make_decide(MAIN_STRATEGY, p),
                          default_grid(MAIN_STRATEGY),
                          DEFAULT_START, DEFAULT_END,
                          train_days=189, test_days=63)
    oos = wf["oos_metrics"]
    print("窗口 %d 个，样本外收益 %.2f%%，回撤 %.2f%%"
          % (len(wf["windows"]), (oos.get("cum_return") or 0) * 100,
             (oos.get("max_drawdown") or 0) * 100))
    for i, w in enumerate(wf["windows"], 1):
        print("  窗%d 训练 %s~%s → 测试 %s~%s  选参 %s  测试收益 %.2f%%"
              % (i, w["train"][0], w["train"][1], w["test"][0], w["test"][1],
                 w["best_params"], (w["test_return"] or 0) * 100))

    # 3) 蒙特卡洛
    print()
    print("蒙特卡洛 Bootstrap 检验")
    print("-" * 78)
    fv = opt.enrich_factor_values(bars, fids)
    mc = opt.monte_carlo(bars, fv, make_decide(MAIN_STRATEGY),
                         DEFAULT_START, DEFAULT_END, n_sims=400)
    print("真实 %.2f%%  中位 %.2f%%  p5 %.2f%%  p95 %.2f%%  分位 %.1f%%"
          % (mc["real_cum"] * 100, mc["cum_p50"] * 100,
             mc["cum_p05"] * 100, mc["cum_p95"] * 100,
             mc["real_rank"] * 100))

    # 4) 分段
    print()
    print("分段表现（每 6 个月）")
    print("-" * 78)
    ra = opt.regime_analysis(bars, fv, make_decide(MAIN_STRATEGY),
                             DEFAULT_START, DEFAULT_END, seg_months=6)
    for s in ra["segments"]:
        print("  %s  策略 %+.2f%%  基准 %+.2f%%  超额 %+.2f%%"
              % (s["segment"], (s["strategy_return"] or 0) * 100,
                 s["benchmark_return"] * 100, (s["excess"] or 0) * 100))

    # 归档（去掉 distribution 以免过大）
    payload = {
        "strategy_id": MAIN_STRATEGY,
        "period": {"start": DEFAULT_START, "end": DEFAULT_END},
        "grid": {"axes": g["axes"], "best": g["best"], "total": g["total"],
                 "cells": [{"params": c["params"],
                            "sharpe": c["metrics"].get("sharpe"),
                            "cum_return": c["metrics"].get("cum_return"),
                            "max_drawdown": c["metrics"].get("max_drawdown")}
                           for c in g["cells"]]},
        "walk_forward": {"windows": wf["windows"],
                         "oos_metrics": oos,
                         "param_stability": wf["param_stability"]},
        "monte_carlo": {k: v for k, v in mc.items() if k != "distribution"},
        "regime": ra["segments"],
    }
    with open(os.path.join(out_dir, "report.json"), "w", encoding="utf-8") as f:
        _json.dump(payload, f, ensure_ascii=False, indent=2, default=str)
    print()
    print("已归档：results/optimize_robustness/report.json")


def main():
    ap = argparse.ArgumentParser(description="因子策略回测系统")
    ap.add_argument("--all", action="store_true", help="运行全部策略")
    ap.add_argument("--extra", action="store_true", help="运行附加比较")
    ap.add_argument("--multi", action="store_true", help="多标的跨资产检验")
    ap.add_argument("--analyze", action="store_true",
                    help="参数优化 + Walk-forward + 蒙特卡洛 + 分段")
    ap.add_argument("--config", help="指定 config.json 路径")
    args = ap.parse_args()

    if args.config:
        with open(args.config, encoding="utf-8") as f:
            cfg = json.load(f)
        runner.run(cfg)
    elif args.all:
        run_all_strategies()
    elif args.extra:
        run_extra()
    elif args.multi:
        run_multi_asset()
    elif args.analyze:
        run_opt_and_robust()
    else:
        run_main()


if __name__ == "__main__":
    main()