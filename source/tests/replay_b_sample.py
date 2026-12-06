# -*- coding: utf-8 -*-
"""B 阶段小样本复算。

用 B 报告第三部分完全相同的数据与规则，检验引擎能否逐笔复现：
- 27 条日线时 ADX 不足 28 条，不产生信号
- 第 28 条三因子共振，次日开盘买入 9992 份
- 第 2 次决策状态不变，不交易
- ADX 跌破 20，次日开盘卖出全部

预期值（来自 B_策略说明.pdf 与 B_小样本执行.csv）：
  买入成交额 99969.96   手续费 29.990988   余现金 0.049012
  卖出成交额 99870.04   手续费 29.961012   期末现金 99840.128
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from core.engine import run_backtest                      # noqa: E402
from core.factors import get_factor                       # noqa: E402
from core.strategies import get_strategy                  # noqa: E402


# B 的 4 次决策对应 4 个日期。为使 ADX 恰好在第 28 条出现，
# 构造 27 条前置数据 + 4 个决策日 = 31 条。
# 决策日分别为 2025-03-06 / 03-07 / 03-11 / 03-12，
# 数据从 2025-01-22 起排到 03-12（跳过非交易日无妨，引擎按样本序号推进）。
DECISION_DATES = ["2025-03-06", "2025-03-07", "2025-03-11", "2025-03-12"]

# 三个决策日的因子期望值（来自 B_小样本执行.csv）
EXPECT_FACTORS = {
    "2025-03-07": {"G01_ma_ratio": 0.9, "G01_roc_20": 2.5, "G01_adx_14": 26.0},
    "2025-03-11": {"G01_ma_ratio": 0.95, "G01_roc_20": 1.5, "G01_adx_14": 25.0},
    "2025-03-12": {"G01_ma_ratio": 0.8, "G01_roc_20": -1.0, "G01_adx_14": 18.0},
}

EXPECT = {
    "buy_quantity": 9992,
    "buy_amount": 99969.96,
    "buy_fee": 29.990988,
    "cash_after_buy": 0.049012,
    "sell_amount": 99870.04,
    "sell_fee": 29.961012,
    "final_cash": 99840.128,
}


def build_sample():
    """构造 B 复算用的 bar 序列（按工作日完整排布）。

    B 的时序要求：
      2025-03-06 收盘后，账户前只有 27 条日线 → ADX(14) 需 28 条 → 不足，无信号
      2025-03-07 是第 28 条 → ADX 首次可算
      信号 03-07 收盘 → 03-10 开盘成交（03-10 必须是样本日，否则会被顺延）
      决策 03-11、03-12 → 03-13 开盘卖出

    因此日历必须包含 03-10，且 03-06 恰为第 27 个样本日。
    """
    import datetime as dt

    # 生成 2025-01-01 至 2025-03-13 的全部工作日
    days = []
    cur = dt.date(2025, 1, 1)
    end = dt.date(2025, 3, 13)
    while cur <= end:
        if cur.weekday() < 5:
            days.append(cur)
        cur += dt.timedelta(days=1)

    target = dt.date(2025, 3, 6)
    idx = days.index(target)
    # 需 03-06 之前恰有 26 条，使 03-06 成为第 27 条
    if idx != 26:
        start_i = idx - 26
        days = days[start_i:]
        idx = 26
    assert days[26] == target, "构造失败：03-06 不是第 27 个样本日"

    bars = []
    for d in days:
        bars.append({
            "date": d.isoformat(),
            "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0,
            "volume": 1_000_000.0,
        })
    return bars


def build_declared_factor_series(bars):
    """按 B 声明给出因子值序列（恒定价无法算出这些值，故直接注入）。"""
    dates = [b["date"] for b in bars]
    n = len(dates)
    ma = [None] * n
    roc = [None] * n
    adx = [None] * n
    # 前 27 条（索引 0..26）ADX 为空
    for i in range(n):
        d = dates[i]
        if d in EXPECT_FACTORS:
            ma[i] = EXPECT_FACTORS[d]["G01_ma_ratio"]
            roc[i] = EXPECT_FACTORS[d]["G01_roc_20"]
            adx[i] = EXPECT_FACTORS[d]["G01_adx_14"]
    return {"G01_ma_ratio": ma, "G01_roc_20": roc, "G01_adx_14": adx}


def main():
    bars = build_sample()
    dates = [b["date"] for b in bars]
    declared = build_declared_factor_series(bars)

    strategy = get_strategy("g01_multi_trend")
    res = run_backtest(
        bars,
        factor_ids=["G01_ma_ratio", "G01_roc_20", "G01_adx_14"],
        strategy=strategy,
        initial_cash=100000.0,
        initial_quantity=0,
        commission_rate=0.0003,
        minimum_commission=5.0,
        slippage_rate=0.0005,
        eval_start=DECISION_DATES[0],
        eval_end=DECISION_DATES[-1],
        series_id="b_replay",
        extra_factor_values=declared,
    )

    print("=" * 66)
    print("B 小样本复算")
    print("=" * 66)
    print("样本日数：%d（前置 27 + 决策 4）" % len(dates))

    print("\n--- 决策与信号 ---")
    for s in res["signals"]:
        print("  %s  状态%d→目标%s  %s"
              % (s["date"], s["state_before"], s["target"], s["signal"]))

    print("\n--- 交易记录 ---")
    for t in res["trades"]:
        print("  %s %s %-8s 数量=%-6s 成交价=%.4f 金额=%12.6f 手续费=%10.6f 余现金=%.6f"
              % (t["date"], t["time"], t["action"], t["quantity"],
                 t["fill_price"], t["amount"], t["fee"], t["cash_after"]))

    print("\n--- 与 B 报告逐项核对 ---")
    ok = True
    trades = res["trades"]
    buys = [t for t in trades if t["action"] == "buy"]
    sells = [t for t in trades if t["action"] == "sell"]

    def check(label, got, want, tol=1e-6):
        nonlocal ok
        if isinstance(want, int):
            good = (got == want)
        else:
            good = (got is not None and abs(got - want) <= tol)
        ok = ok and good
        print("  %-22s 期望 %-16s 实际 %-18s %s"
              % (label, want, ("%.6f" % got) if isinstance(got, float) else got,
                 "OK" if good else "<<< 不一致"))
        return good

    if not buys:
        print("  !! 未产生买入，复算失败")
        return 1
    check("买入份数", buys[0]["quantity"], EXPECT["buy_quantity"])
    check("买入成交额", buys[0]["amount"], EXPECT["buy_amount"], 1e-6)
    check("买入手续费", buys[0]["fee"], EXPECT["buy_fee"], 1e-6)
    check("买入后余现金", buys[0]["cash_after"], EXPECT["cash_after_buy"], 1e-9)

    if sells:
        check("卖出成交额", sells[0]["amount"], EXPECT["sell_amount"], 1e-6)
        check("卖出手续费", sells[0]["fee"], EXPECT["sell_fee"], 1e-6)
        check("期末现金", res["metrics"]["final_cash"], EXPECT["final_cash"], 1e-6)
    else:
        print("  !! 未产生卖出，复算失败")
        ok = False

    print("\n--- 时点核对 ---")
    if buys:
        print("  买入信号日 2025-03-07 → 实际成交日 %s %s"
              % (buys[0]["signal_date"], buys[0]["date"]))
        ok = ok and (buys[0]["date"] == "2025-03-10")
    if sells:
        print("  卖出信号日 2025-03-12 → 实际成交日 %s %s"
              % (sells[0]["signal_date"], sells[0]["date"]))
        ok = ok and (sells[0]["date"] == "2025-03-13")

    print("\n--- 边界情况核对 ---")
    first = res["signals"][0]
    print("  首日 %s：ADX 为空 → 信号【%s】（B 要求：无新目标）"
          % (first["date"], first["signal"]))
    ok = ok and first["signal"] == "无新目标"

    hold_row = [s for s in res["signals"] if s["date"] == "2025-03-11"]
    if hold_row:
        print("  2025-03-11 状态不变 → 信号【%s】，无成交"
              % hold_row[0]["signal"])
        ok = ok and hold_row[0]["signal"] == "持有"

    print("\n结论：%s" % ("全部一致，复算通过" if ok else "存在差异，需定位"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())