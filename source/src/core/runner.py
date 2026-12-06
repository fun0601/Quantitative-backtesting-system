# -*- coding: utf-8 -*-
"""运行器：执行一次回测，产出六个 CSV 与 config.json / run.json。

输出结构（严格按指南 7.6）：
    results/<run_id>/config.json
    results/<run_id>/run.json
    results/<run_id>/metrics.csv
    results/<run_id>/equity.csv
    results/<run_id>/positions.csv
    results/<run_id>/trades.csv
    results/<run_id>/signals.csv
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import platform
import sys
from datetime import datetime
from typing import Dict, List, Optional

from . import data as data_mod
from .engine import run_backtest, run_buy_and_hold
from .factors import get_factor, max_lookback
from .strategies import get_strategy

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
RESULTS_DIR = os.path.join(ROOT, "results")


def _sha256_of_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _write_csv(path: str, rows: List[Dict], fields: List[str]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def _round(x, n=6):
    if isinstance(x, float):
        return round(x, n)
    return x


def build_run_id(strategy_id: str, purpose: str, tag: str = "") -> str:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = "%s_%s_%s" % (strategy_id, purpose, ts)
    if tag:
        base += "_" + tag
    return base


def run(config: Dict, verbose: bool = True) -> Dict:
    """执行一次回测。config 为字典，字段见指南 7.5。"""
    purpose = config.get("purpose", "historical_backtest")
    strategy_id = config["strategy_id"]
    strategy = get_strategy(strategy_id)
    # 应用配置中覆盖的策略参数（如 ADX 阈值、均线窗口）。
    # 只允许覆盖已存在的参数名，避免拼写错误静默生效。
    overrides = config.get("strategy") or {}
    if overrides:
        unknown = [k for k in overrides if k not in strategy.params]
        if unknown:
            raise ValueError("策略 %s 不存在参数 %s（可用：%s）"
                             % (strategy_id, ", ".join(unknown),
                                ", ".join(strategy.params)))
        for k, v in overrides.items():
            strategy.params[k] = v
    # 若覆盖了均线/动量窗口，需同步调整对应因子的参数
    factor_param_overrides = {}
    if "ma_d" in overrides:
        factor_param_overrides["G01_ma_ratio"] = {"d": int(overrides["ma_d"])}
    if "roc_d" in overrides:
        factor_param_overrides["G01_roc_20"] = {"d": int(overrides["roc_d"])}
    if "adx_n" in overrides:
        factor_param_overrides["G01_adx_14"] = {"n": int(overrides["adx_n"])}

    factor_ids = config.get("factor_ids") or strategy.factor_ids
    factor_table_version = config.get("factor_table_version", "v2")

    # ---- 数据
    data_cfg = config["data"]
    data_path = data_cfg["path"]
    if not os.path.isabs(data_path):
        data_path = os.path.abspath(os.path.join(ROOT, data_path))
    rows_all = data_mod.load_csv(data_path)

    period = config["period"]
    eval_start, eval_end = period["start"], period["end"]

    warmup = config.get("warmup_bars")
    if warmup is None:
        warmup = max(max_lookback(factor_ids) + 5, 60)
    bars = data_mod.add_warmup(rows_all, eval_start, int(warmup))
    # 截断到 end，避免把未来数据带入
    bars = [b for b in bars if b["date"] <= eval_end]

    if not bars:
        raise ValueError("评价区间内无数据：%s ~ %s" % (eval_start, eval_end))

    acc = config.get("account", {})
    cost = config.get("costs", {})
    initial_cash = float(acc.get("initial_cash", 100000))
    initial_qty = int(acc.get("initial_quantity", 0))

    # ---- 主策略
    main_res = run_backtest(
        bars, factor_ids, strategy,
        initial_cash=initial_cash,
        initial_quantity=initial_qty,
        commission_rate=float(cost.get("commission_rate", 0.0003)),
        minimum_commission=float(cost.get("minimum_commission", 5.0)),
        slippage_rate=float(cost.get("slippage_rate", 0.0005)),
        eval_start=eval_start,
        eval_end=eval_end,
        series_id=strategy_id,
        factor_param_overrides=factor_param_overrides,
        extra_factor_values=config.get("extra_factor_values"),
    )

    series = [main_res]

    # ---- 基准
    bench_cfg = config.get("benchmark") or {}
    if bench_cfg.get("implementation", "buy_and_hold") == "buy_and_hold":
        bench_res = run_buy_and_hold(
            bars, eval_start, eval_end,
            initial_cash=initial_cash,
            commission_rate=float(cost.get("commission_rate", 0.0003)),
            minimum_commission=float(cost.get("minimum_commission", 5.0)),
            slippage_rate=float(cost.get("slippage_rate", 0.0005)),
            series_id="benchmark",
        )
        series.append(bench_res)

    # ---- run_id
    run_id = config.get("run_id") or build_run_id(
        strategy_id, purpose, config.get("tag", ""))
    out_dir = os.path.join(RESULTS_DIR, run_id)
    os.makedirs(out_dir, exist_ok=True)

    # ---- config.json（实际读取的配置快照）
    # 剔除仅用于样本复算的注入序列，避免把长数组写进配置
    cfg_out = {k: v for k, v in config.items() if k != "extra_factor_values"}
    if config.get("extra_factor_values"):
        cfg_out["factor_value_injection"] = \
            "样本复算：因子值按 B 报告声明直接注入，不由行情推算（见 build/run_sample_check.py）"
    cfg_out["run_id"] = run_id
    cfg_out["factor_ids"] = factor_ids
    cfg_out["factor_table_version"] = factor_table_version
    cfg_out["strategy_version"] = strategy.version
    cfg_out["resolved"] = {
        "warmup_bars": int(warmup),
        "data_rows_used": len(bars),
        "eval_start": eval_start,
        "eval_end": eval_end,
        "data_sha256_16": _sha256_of_file(data_path),
    }
    with open(os.path.join(out_dir, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg_out, f, ensure_ascii=False, indent=2)

    # ---- 六个 CSV
    metric_fields = [
        "series_id", "cum_return", "annual_return", "annual_vol",
        "max_drawdown", "turnover", "trade_count", "total_cost",
        "sharpe", "calmar", "win_rate", "final_nav", "days",
        "final_equity", "final_cash", "final_quantity",
        "total_commission", "total_slippage",
    ]
    metrics_rows = []
    for s in series:
        m = dict(s["metrics"])
        metrics_rows.append({k: _round(m.get(k)) for k in metric_fields})
    _write_csv(os.path.join(out_dir, "metrics.csv"), metrics_rows, metric_fields)

    equity_rows = []
    for s in series:
        equity_rows.extend(s["equity"])
    _write_csv(os.path.join(out_dir, "equity.csv"), equity_rows,
               ["series_id", "date", "nav", "equity", "cash", "quantity",
                "close", "position_value"])

    pos_rows = []
    for s in series:
        pos_rows.extend(s["positions"])
    _write_csv(os.path.join(out_dir, "positions.csv"), pos_rows,
               ["series_id", "date", "quantity", "cash", "close",
                "market_value", "equity", "state"])

    trade_rows = []
    for s in series:
        trade_rows.extend(s["trades"])
    _write_csv(os.path.join(out_dir, "trades.csv"), trade_rows,
               ["series_id", "date", "time", "action", "quantity",
                "fill_price", "amount", "fee", "cash_after",
                "quantity_after", "signal_date", "decision"])

    sig_rows = []
    for s in series:
        sig_rows.extend(s["signals"])
    _write_csv(os.path.join(out_dir, "signals.csv"), sig_rows,
               ["series_id", "date", "factor_value", "state_before",
                "target", "signal", "reason"])

    # ---- run.json
    run_json = {
        "schema_version": "1.0",
        "run_id": run_id,
        "purpose": purpose,
        "data_type": data_cfg.get("data_type", "historical"),
        "strategy_id": strategy_id,
        "strategy_version": strategy.version,
        "config_path": "config.json",
        "dataset_id": data_cfg.get("dataset_id", "cn_etf_510300"),
        "data_version": data_cfg.get("data_version", "v1"),
        "universe_snapshot": data_cfg.get("asset_ids", ["510300"]),
        "period": {"start": eval_start, "end": eval_end},
        "split": config.get("split", {
            "parameter_selection_period": "NA，规则与参数在 B 阶段预先固定",
            "evaluation_period": "%s ~ %s" % (eval_start, eval_end),
        }),
        "benchmark": bench_cfg.get("implementation", "buy_and_hold"),
        "cost_model": ("佣金 %.4f%%（单笔最低 %.1f 元）、滑点 %.4f%% 计入成交价"
                       % (float(cost.get("commission_rate", 0.0003)) * 100,
                          float(cost.get("minimum_commission", 5.0)),
                          float(cost.get("slippage_rate", 0.0005)) * 100)),
        "execution": "T 日 15:05 出信号，T+1 交易日 09:30 按开盘价成交（时区 +08:00）",
        "command": config.get("command", "python src/run.py --config <config.json>"),
        "code_version": config.get("code_version", "g01-backtest-2.0.0"),
        "environment": {
            "python_or_runtime": sys.version.split()[0],
            "dependencies_file": "无第三方依赖（仅标准库）",
            "operating_system": platform.platform(),
        },
        "seed": "NA（策略确定性，无随机数）",
        "status": "success",
        "outputs": {
            "metrics": "metrics.csv",
            "equity": "equity.csv",
            "positions": "positions.csv",
            "trades": "trades.csv",
            "signals": "signals.csv",
        },
        "note": config.get("note", ""),
    }
    with open(os.path.join(out_dir, "run.json"), "w", encoding="utf-8") as f:
        json.dump(run_json, f, ensure_ascii=False, indent=2)

    if verbose:
        print("=" * 70)
        print("run_id: %s" % run_id)
        print("策略: %s v%s   区间: %s ~ %s   数据 %d 条（含预热）"
              % (strategy_id, strategy.version, eval_start, eval_end, len(bars)))
        print("-" * 70)
        print("%-12s %10s %10s %10s %10s %8s %8s"
              % ("series", "累计收益", "年化收益", "最大回撤", "年化波动", "交易", "总成本"))
        for m in metrics_rows:
            def f(k, pct=True):
                v = m.get(k)
                if v in (None, "NA"):
                    return "NA"
                return ("%.2f%%" % (v * 100)) if pct else str(v)
            print("%-12s %10s %10s %10s %10s %8s %10s"
                  % (m["series_id"], f("cum_return"), f("annual_return"),
                     f("max_drawdown"), f("annual_vol"),
                     m["trade_count"], f("total_cost", pct=False)))
        print("-" * 70)
        print("输出目录: %s" % out_dir)

    return {
        "run_id": run_id,
        "out_dir": out_dir,
        "series": series,
        "config": cfg_out,
        "run": run_json,
        "metrics_rows": metrics_rows,
    }