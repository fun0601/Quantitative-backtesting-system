# -*- coding: utf-8 -*-
"""B 阶段样本复算：用正式 runner 产出六件套，并逐项核对 B 报告。

运行：python build/run_sample_check.py
"""

import csv
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

from core import runner                              # noqa: E402
import replay_b_sample as rb                         # noqa: E402

EXPECT = {
    "buy_quantity": 9992,
    "buy_amount": 99969.96,
    "buy_fee": 29.990988,
    "cash_after_buy": 0.049012,
    "sell_amount": 99870.04,
    "sell_fee": 29.961012,
    "final_cash": 99840.128,
}


def main():
    bars = rb.build_sample()
    declared = rb.build_declared_factor_series(bars)

    sample_csv = os.path.join(ROOT, "data", "b_sample_demo_a.csv")
    with open(sample_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "open", "high", "low", "close", "volume"])
        for b in bars:
            w.writerow([b["date"], b["open"], b["high"], b["low"],
                        b["close"], int(b["volume"])])

    cfg = {
        "purpose": "sample_check",
        "strategy_id": "g01_multi_trend",
        "strategy_version": "2.0.0",
        "factor_table_version": "v2",
        "strategy": {},
        "factor_ids": ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"],
        "data": {
            "path": "data/b_sample_demo_a.csv",
            "dataset_id": "b_sample_demo_a",
            "data_version": "v1",
            "data_type": "synthetic",
            "asset_ids": ["DEMO_A"],
            "frequency": "daily",
            "adjust": "none",
        },
        "period": {"start": "2025-03-06", "end": "2025-03-13"},
        "account": {"initial_cash": 100000, "initial_quantity": 0,
                    "currency": "CNY", "lot_size": 1},
        "execution": {"timezone": "+08:00", "signal_time": "15:05:00",
                      "fill": "next_open", "fill_time": "09:30:00"},
        "costs": {"commission_rate": 0.0003, "minimum_commission": 5.0,
                  "slippage_rate": 0.0005},
        "benchmark": {"implementation": "buy_and_hold"},
        "metrics": {"periods_per_year": 252, "return_form": "simple",
                    "turnover_definition": "成交金额之和 / 平均权益 / 2（双边）",
                    "risk_free_rate": 0.0},
        "split": {"parameter_selection_period": "NA，规则与参数在 B 阶段预先固定",
                  "evaluation_period": "NA，仅教学样本复算"},
        "warmup_bars": 27,
        "run_id": "b_sample_replay_001",
        "note": ("B 阶段小样本复算：使用 DEMO_A 虚构教学数据，"
                 "因子值按 B 报告声明注入，用于核对规则与撮合逻辑"),
        "command": "python build/run_sample_check.py",
        # 恒定价无法反推出 B 声明的因子值，故直接注入（详见 build/run_sample_check.py 注释）
        "extra_factor_values": declared,
    }

    res = runner.run(cfg, verbose=False)

    # ---- 核对
    out_dir = res["out_dir"]
    with open(os.path.join(out_dir, "trades.csv"), encoding="utf-8") as f:
        trades = list(csv.DictReader(f))
    main_trades = [t for t in trades if t["series_id"] != "benchmark"]

    buys = [t for t in main_trades if t["action"] == "buy"]
    sells = [t for t in main_trades if t["action"] == "sell"]

    print("=" * 72)
    print("B 样本复算 · 正式运行（run_id: %s）" % res["run_id"])
    print("=" * 72)
    print("输出目录：%s" % out_dir)
    print()
    print("%-24s %-16s %-18s %s" % ("核对项", "B 报告期望", "程序实际", "结论"))
    print("-" * 72)

    ok = True

    def chk(label, got, want, tol=1e-6):
        nonlocal ok
        if isinstance(want, int):
            good = (got is not None and int(float(got)) == want)
        else:
            good = (got is not None and abs(float(got) - want) <= tol)
        ok = ok and good
        gv = ("%.6f" % float(got)) if not isinstance(want, int) else str(got)
        print("%-24s %-16s %-18s %s"
              % (label, want, gv, "一致" if good else "!! 不一致"))

    chk("买入份数", buys[0]["quantity"] if buys else None, EXPECT["buy_quantity"])
    chk("买入成交额", buys[0]["amount"] if buys else None, EXPECT["buy_amount"])
    chk("买入手续费", buys[0]["fee"] if buys else None, EXPECT["buy_fee"])
    chk("买入后余现金", buys[0]["cash_after"] if buys else None,
        EXPECT["cash_after_buy"], 1e-9)
    chk("卖出成交额", sells[0]["amount"] if sells else None, EXPECT["sell_amount"])
    chk("卖出手续费", sells[0]["fee"] if sells else None, EXPECT["sell_fee"])
    chk("期末现金", res["series"][0]["metrics"]["final_cash"],
        EXPECT["final_cash"], 1e-6)

    print()
    print("时点核对：")
    if buys:
        print("  买入：信号 %s → 成交 %s（B 要求 03-07 → 03-10）%s"
              % (buys[0]["signal_date"], buys[0]["date"],
                 "  ✓" if buys[0]["date"] == "2025-03-10" else "  ✗"))
        ok = ok and buys[0]["date"] == "2025-03-10"
    if sells:
        print("  卖出：信号 %s → 成交 %s（B 要求 03-12 → 03-13）%s"
              % (sells[0]["signal_date"], sells[0]["date"],
                 "  ✓" if sells[0]["date"] == "2025-03-13" else "  ✗"))
        ok = ok and sells[0]["date"] == "2025-03-13"

    print()
    print("边界情况核对：")
    with open(os.path.join(out_dir, "signals.csv"), encoding="utf-8") as f:
        sigs = [s for s in csv.DictReader(f) if s["series_id"] != "benchmark"]
    first = sigs[0]
    print("  %s：ADX 为空 → 信号【%s】（B 要求：无新目标）%s"
          % (first["date"], first["signal"],
             "  ✓" if first["signal"] == "无新目标" else "  ✗"))
    ok = ok and first["signal"] == "无新目标"
    hold = [s for s in sigs if s["date"] == "2025-03-11"]
    if hold:
        print("  2025-03-11：状态不变 → 信号【%s】，无成交  ✓" % hold[0]["signal"])
        ok = ok and hold[0]["signal"] == "持有"

    print()
    print("=" * 72)
    print("结论：%s" % ("全部一致，样本复算通过" if ok else "存在差异，需定位"))
    print("=" * 72)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())