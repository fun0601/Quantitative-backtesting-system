# -*- coding: utf-8 -*-
"""引擎与撮合单元测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from core.engine import Account, compute_metrics, run_backtest  # noqa: E402
from core.strategies import get_strategy                        # noqa: E402


class TestAccount(unittest.TestCase):
    def test_commission_minimum(self):
        """小额成交应按最低 5 元收取。"""
        a = Account(100000, 0, commission_rate=0.01, minimum_commission=5.0)
        # 100 元成交，按 1% 只有 1 元，低于 5 元下限
        self.assertAlmostEqual(a._commission(100.0), 5.0)

    def test_commission_rate_applies_above_min(self):
        a = Account(100000, 0, commission_rate=0.0003, minimum_commission=5.0)
        self.assertAlmostEqual(a._commission(100000.0), 30.0)

    def test_max_affordable_matches_b_case(self):
        """B 案例：10 元开盘、0.05% 滑点、万三、最低 5 元 → 9992 份。"""
        a = Account(100000, 0, 0.0003, 5.0, 0.0005)
        self.assertEqual(a.max_affordable(10.0), 9992)

    def test_buy_cash_exact(self):
        a = Account(100000, 0, 0.0003, 5.0, 0.0005)
        q = a.max_affordable(10.0)
        res = a.buy(10.0, q)
        self.assertEqual(res["quantity"], 9992)
        self.assertAlmostEqual(res["amount"], 99969.96, places=6)
        self.assertAlmostEqual(res["fee"], 29.990988, places=6)
        self.assertAlmostEqual(a.cash, 0.049012, places=9)

    def test_sell_cash_exact(self):
        a = Account(100000, 0, 0.0003, 5.0, 0.0005)
        a.buy(10.0, a.max_affordable(10.0))
        res = a.sell(10.0, a.quantity)
        self.assertAlmostEqual(res["amount"], 99870.04, places=6)
        self.assertAlmostEqual(res["fee"], 29.961012, places=6)
        self.assertAlmostEqual(a.cash, 99840.128, places=6)

    def test_cannot_overspend(self):
        a = Account(1000, 0, 0.0003, 5.0, 0.0005)
        self.assertIsNone(a.buy(10.0, 100000))

    def test_cannot_sell_more_than_held(self):
        a = Account(100000, 100, 0.0003, 5.0, 0.0005)
        self.assertIsNone(a.sell(10.0, 101))

    def test_equity(self):
        a = Account(1000, 100, 0.0, 0.0, 0.0)
        self.assertAlmostEqual(a.equity(10.0), 2000.0)


class TestMetrics(unittest.TestCase):
    def test_flat_nav(self):
        eq = [100.0] * 10
        m = compute_metrics(eq, [], 0.0, [])
        self.assertAlmostEqual(m["cum_return"], 0.0)
        self.assertAlmostEqual(m["max_drawdown"], 0.0)

    def test_simple_gain(self):
        eq = [100.0, 110.0]
        m = compute_metrics(eq, [], 0.0, [])
        self.assertAlmostEqual(m["cum_return"], 0.1)
        self.assertAlmostEqual(m["final_nav"], 1.1)

    def test_max_drawdown(self):
        eq = [100.0, 120.0, 90.0, 110.0]
        m = compute_metrics(eq, [], 0.0, [])
        # 峰值 120，谷 90 → -25%
        self.assertAlmostEqual(m["max_drawdown"], -0.25)

    def test_initial_nav_counts_for_drawdown(self):
        """初始 nav=1 必须参与峰值计算，首个下跌不能漏掉。"""
        eq = [100.0, 90.0, 95.0]
        m = compute_metrics(eq, [], 0.0, [])
        self.assertAlmostEqual(m["max_drawdown"], -0.10)

    def test_insufficient_data_returns_na(self):
        m = compute_metrics([100.0], [], 0.0, [])
        self.assertEqual(m["cum_return"], "NA")


class TestEngineTiming(unittest.TestCase):
    """验证 T 日出信号、T+1 开盘成交。"""

    def _bars(self):
        prices = [10.0] * 30 + [12.0] * 5
        bars = []
        for i, p in enumerate(prices):
            bars.append({
                "date": "2025-01-%02d" % (i + 1),
                "open": p, "high": p, "low": p, "close": p, "volume": 1000.0,
            })
        return bars

    def test_signal_then_next_open(self):
        bars = self._bars()
        strat = get_strategy("g01_multi_trend")
        # 注入因子：第 30 天满足入场
        n = len(bars)
        ma = [0.9] * n
        roc = [2.5] * n
        adx = [26.0] * n
        adx[0:29] = [None] * 29          # 前 29 天 ADX 不足
        ma[0:29] = [None] * 29
        roc[0:29] = [None] * 29
        res = run_backtest(
            bars, ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"], strat,
            eval_start=bars[29]["date"], eval_end=bars[-1]["date"],
            extra_factor_values={"G01_ma_ratio": ma, "G01_roc_20": roc,
                                 "G01_adx_14": adx},
        )
        buys = [t for t in res["trades"] if t["action"] == "buy"]
        self.assertTrue(buys, "应产生买入")
        # 信号日 = 第 30 条（索引 29），成交日 = 第 31 条（索引 30）
        self.assertEqual(buys[0]["signal_date"], bars[29]["date"])
        self.assertEqual(buys[0]["date"], bars[30]["date"])

    def test_no_trade_when_factor_missing(self):
        """因子全为空时不应产生任何交易。"""
        bars = self._bars()
        strat = get_strategy("g01_multi_trend")
        n = len(bars)
        res = run_backtest(
            bars, ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"], strat,
            eval_start=bars[0]["date"], eval_end=bars[-1]["date"],
            extra_factor_values={
                "G01_ma_ratio": [None] * n,
                "G01_roc_20": [None] * n,
                "G01_adx_14": [None] * n,
            },
        )
        self.assertEqual(len(res["trades"]), 0)

    def test_state_unchanged_no_trade(self):
        """已持有且目标仍为持有 → 不追加交易。"""
        bars = self._bars()
        strat = get_strategy("g01_multi_trend")
        n = len(bars)
        ma = [0.5] * n
        roc = [5.0] * n
        adx = [50.0] * n
        res = run_backtest(
            bars, ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"], strat,
            eval_start=bars[0]["date"], eval_end=bars[-1]["date"],
            extra_factor_values={"G01_ma_ratio": ma, "G01_roc_20": roc,
                                 "G01_adx_14": adx},
        )
        buys = [t for t in res["trades"] if t["action"] == "buy"]
        self.assertEqual(len(buys), 1, "全程持有应只买入一次")


class TestStrategyParamsOverride(unittest.TestCase):
    def test_adx_threshold_changes_behavior(self):
        """不同 ADX 阈值应产生不同决策。"""
        s25 = get_strategy("g01_multi_trend")
        import copy
        s30 = copy.deepcopy(s25)
        s30.params["entry_adx"] = 30.0
        vals = {"G01_ma_ratio": 0.9, "G01_roc_20": 2.5, "G01_adx_14": 26.0}
        # ADX=26：>25 成立，>30 不成立
        self.assertEqual(s25.decide(vals, 0), 1)
        self.assertEqual(s30.decide(vals, 0), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)