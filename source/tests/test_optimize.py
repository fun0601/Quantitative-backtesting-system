# -*- coding: utf-8 -*-
"""优化与因子分析的单元测试。"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from core.optimize import (                    # noqa: E402
    _product, fast_backtest, grid_search, monte_carlo, regime_analysis,
    walk_forward,
)
from core.factor_analysis import (             # noqa: E402
    analyze_all, correlation_matrix, layered_backtest, pearson, spearman,
    timeseries_ic,
)
from core.decide_factory import make_decide, GRIDS   # noqa: E402
from core.factors import compute_all                 # noqa: E402


def synth_bars(n=400, seed=7):
    """构造有趋势+波动的合成行情，供算法测试。"""
    import random
    rng = random.Random(seed)
    bars = []
    price = 10.0
    base = 2022 * 10000
    import datetime as dt
    d = dt.date(2022, 1, 3)
    for i in range(n):
        while d.weekday() >= 5:
            d += dt.timedelta(days=1)
        drift = 0.0004 * math.sin(i / 30.0)
        shock = rng.gauss(0, 0.011)
        price *= (1 + drift + shock)
        o = price * (1 + rng.gauss(0, 0.002))
        h = max(o, price) * (1 + abs(rng.gauss(0, 0.003)))
        l = min(o, price) * (1 - abs(rng.gauss(0, 0.003)))
        bars.append({
            "date": d.isoformat(), "open": round(o, 4),
            "high": round(h, 4), "low": round(l, 4),
            "close": round(price, 4), "volume": 1e8 + rng.random() * 1e7,
        })
        d += dt.timedelta(days=1)
    return bars


class TestSpearmanPearson(unittest.TestCase):
    def test_perfect_positive(self):
        xs = [1, 2, 3, 4, 5]
        self.assertAlmostEqual(spearman(xs, xs), 1.0, places=9)
        self.assertAlmostEqual(pearson(xs, xs), 1.0, places=9)

    def test_perfect_negative(self):
        xs = [1, 2, 3, 4, 5]
        ys = [5, 4, 3, 2, 1]
        self.assertAlmostEqual(spearman(xs, ys), -1.0, places=9)
        self.assertAlmostEqual(pearson(xs, ys), -1.0, places=9)

    def test_spearman_handles_ties(self):
        xs = [1, 2, 2, 3]
        ys = [1, 2, 3, 4]
        r = spearman(xs, ys)
        self.assertIsNotNone(r)
        self.assertTrue(-1 <= r <= 1)

    def test_insufficient_data(self):
        self.assertIsNone(spearman([1, 2], [1, 2]))
        self.assertIsNone(pearson([1], [1]))


class TestGridSearch(unittest.TestCase):
    def test_product_order(self):
        res = _product({"a": [1, 2], "b": [3, 4]})
        self.assertEqual(len(res), 4)
        self.assertIn({"a": 1, "b": 3}, res)
        self.assertIn({"a": 2, "b": 4}, res)

    def test_scan_returns_full_grid(self):
        bars = synth_bars(360)
        grid = {"entry_adx": [20.0, 25.0], "exit_adx": [15.0, 20.0]}
        r = grid_search(bars, ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"],
                        grid, lambda p: make_decide("g01_multi_trend", p),
                        bars[60]["date"], bars[-1]["date"])
        self.assertEqual(r["total"], 4)
        self.assertEqual(len(r["cells"]), 4)
        self.assertIsNotNone(r["best"])
        # 每个 cell 都必须有完整 metrics
        for c in r["cells"]:
            self.assertIn("sharpe", c["metrics"])

    def test_rejects_three_params(self):
        bars = synth_bars(120)
        with self.assertRaises(ValueError):
            grid_search(bars, ["G01_ma_ratio"],
                        {"a": [1], "b": [2], "c": [3]},
                        lambda p: make_decide("g01_multi_trend", p),
                        bars[50]["date"], bars[-1]["date"])


class TestFastBacktest(unittest.TestCase):
    def test_matches_engine_rules(self):
        """fast_backtest 与 engine 的撮合规则应一致（同样输入 → 同样结果）。"""
        from core.engine import run_backtest
        from core.strategies import get_strategy
        bars = synth_bars(300)
        fids = ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"]
        fv = compute_all(bars, fids)
        dec = make_decide("g01_multi_trend")

        a = fast_backtest(bars, fv, dec, eval_start=bars[60]["date"],
                          eval_end=bars[-1]["date"])
        b = run_backtest(bars, fids, get_strategy("g01_multi_trend"),
                         eval_start=bars[60]["date"], eval_end=bars[-1]["date"])

        ma = a["metrics"]
        mb = b["metrics"]
        self.assertAlmostEqual(ma["cum_return"], mb["cum_return"], places=9)
        self.assertAlmostEqual(ma["max_drawdown"], mb["max_drawdown"], places=9)
        self.assertEqual(ma["trade_count"], mb["trade_count"])

    def test_no_factor_no_trade(self):
        bars = synth_bars(100)
        fv = {"G01_ma_ratio": [None] * 100, "G01_roc_20": [None] * 100,
              "G01_adx_14": [None] * 100}
        r = fast_backtest(bars, fv, make_decide("g01_multi_trend"),
                          eval_start=bars[0]["date"], eval_end=bars[-1]["date"])
        self.assertEqual(r["trades"], 0)


class TestWalkForward(unittest.TestCase):
    def test_windows_are_out_of_sample(self):
        bars = synth_bars(500)
        wf = walk_forward(
            bars, ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"],
            lambda p: make_decide("g01_multi_trend", p),
            {"entry_adx": [20.0, 25.0], "exit_adx": [15.0, 20.0]},
            bars[60]["date"], bars[-1]["date"],
            train_days=150, test_days=50)
        self.assertGreater(len(wf["windows"]), 0)
        for w in wf["windows"]:
            # 测试期必须严格晚于训练期，不得重叠
            self.assertGreater(w["test"][0], w["train"][1])
        self.assertEqual(len(wf["oos_navs"]), len(wf["oos_dates"]))

    def test_param_stability_counts(self):
        bars = synth_bars(500)
        wf = walk_forward(
            bars, ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"],
            lambda p: make_decide("g01_multi_trend", p),
            {"entry_adx": [20.0, 25.0]},
            bars[60]["date"], bars[-1]["date"],
            train_days=150, test_days=50)
        st = wf["param_stability"]
        self.assertIn("entry_adx", st)
        self.assertEqual(st["entry_adx"]["n"], len(wf["windows"]))


class TestMonteCarlo(unittest.TestCase):
    def test_distribution_varies(self):
        """Bootstrap 必须产生分布（不能所有值相同）。

        这是对早期实现缺陷的回归测试：无放回地打乱块顺序时，
        由于收益连乘的交换律，所有抽样结果会完全相同。
        """
        bars = synth_bars(400)
        fv = compute_all(bars, ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"])
        mc = monte_carlo(bars, fv, make_decide("g01_multi_trend"),
                         bars[60]["date"], bars[-1]["date"],
                         n_sims=60, block_days=15)
        cums = [d["cum"] for d in mc["distribution"]]
        self.assertGreater(len(cums), 0)
        self.assertGreater(len(set(round(c, 8) for c in cums)), 5,
                           "重采样结果过于集中，可能退化为无放回打乱")

    def test_percentiles_ordered(self):
        bars = synth_bars(400)
        fv = compute_all(bars, ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"])
        mc = monte_carlo(bars, fv, make_decide("g01_multi_trend"),
                         bars[60]["date"], bars[-1]["date"],
                         n_sims=80, block_days=15)
        if mc["cum_p05"] is None:
            self.skipTest("样本不足")
        self.assertLessEqual(mc["cum_p05"], mc["cum_p25"])
        self.assertLessEqual(mc["cum_p25"], mc["cum_p50"])
        self.assertLessEqual(mc["cum_p50"], mc["cum_p75"])
        self.assertLessEqual(mc["cum_p75"], mc["cum_p95"])


class TestRegime(unittest.TestCase):
    def test_segments_cover_period(self):
        bars = synth_bars(500)
        fv = compute_all(bars, ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"])
        ra = regime_analysis(bars, fv, make_decide("g01_multi_trend"),
                             bars[60]["date"], bars[-1]["date"], seg_months=6)
        segs = ra["segments"]
        self.assertGreater(len(segs), 0)
        for s in segs:
            self.assertIn("strategy_return", s)
            self.assertIn("benchmark_return", s)
            self.assertIn("excess", s)
        # 分段不应重叠
        for i in range(len(segs) - 1):
            self.assertLess(segs[i]["end"], segs[i + 1]["start"])


class TestFactorAnalysis(unittest.TestCase):
    def test_ic_series_length(self):
        bars = synth_bars(400)
        r = timeseries_ic(bars, "G01_ma_ratio", window=100, forward=5)
        self.assertGreater(r["n"], 0)
        self.assertIsNotNone(r["ic_mean"])
        self.assertTrue(-1 <= r["ic_mean"] <= 1)

    def test_layered_groups_sum(self):
        bars = synth_bars(400)
        r = layered_backtest(bars, "G01_ma_ratio", n_groups=5,
                             window=100, forward=5)
        self.assertEqual(len(r["groups"]), 5)
        # 各组样本数应为正（合成数据足够长）
        total = sum(g["n"] for g in r["groups"])
        self.assertGreater(total, 50)

    def test_correlation_diagonal_is_one(self):
        bars = synth_bars(300)
        ids = ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"]
        cm = correlation_matrix(bars, ids, window=200)
        for fid in ids:
            r = cm["matrix"][fid][fid]
            self.assertIsNotNone(r)
            self.assertAlmostEqual(r, 1.0, places=6)

    def test_correlation_symmetric(self):
        bars = synth_bars(300)
        ids = ["G01_ma_ratio", "G01_roc_20"]
        cm = correlation_matrix(bars, ids, window=200)
        a = cm["matrix"]["G01_ma_ratio"]["G01_roc_20"]
        b = cm["matrix"]["G01_roc_20"]["G01_ma_ratio"]
        self.assertAlmostEqual(a, b, places=12)

    def test_analyze_all_structure(self):
        bars = synth_bars(350)
        ids = ["G01_ma_ratio", "G01_rsi_14"]
        res = analyze_all(bars, ids, window=100, forward=5)
        self.assertEqual(len(res["factors"]), 2)
        for f in res["factors"]:
            for k in ("factor_id", "ic_mean", "icir", "layered", "dist"):
                self.assertIn(k, f)
        self.assertIn("matrix", res["correlation"])


class TestDecideFactory(unittest.TestCase):
    def test_params_isolated(self):
        """make_decide 返回的实例不能互相污染。"""
        d1 = make_decide("g01_multi_trend", {"entry_adx": 30.0})
        d2 = make_decide("g01_multi_trend")
        vals = {"G01_ma_ratio": 0.9, "G01_roc_20": 2.5, "G01_adx_14": 26.0}
        self.assertEqual(d1(vals, 0), 0)     # 26 不 > 30
        self.assertEqual(d2(vals, 0), 1)     # 26 > 25

    def test_rejects_unknown_param(self):
        with self.assertRaises(ValueError):
            make_decide("g01_multi_trend", {"no_such_param": 1})

    def test_all_strategies_have_grid(self):
        """内置策略都必须有参数网格。

        自定义组合策略（usr_*）例外：它的阈值就是规则本身，
        没有「可扫描的数值参数」，参数优化页会明确提示这一点。
        所以这里只要求内置策略有网格。
        """
        from core.strategies import STRATEGIES, is_builtin
        builtin = [sid for sid in STRATEGIES if is_builtin(sid)]
        self.assertTrue(builtin, "策略表里应该有内置策略")
        for sid in builtin:
            self.assertIn(sid, GRIDS, "%s 缺少参数网格" % sid)


if __name__ == "__main__":
    unittest.main(verbosity=2)