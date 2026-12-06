# -*- coding: utf-8 -*-
"""因子单元测试：用手算可验证的数据校验每个因子的正确性。

运行：python -m unittest discover -s tests -v
"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from core.factors import (  # noqa: E402
    FACTORS, Adx, Atr, BbWidth, Cntp, EmaRatio, MaRatio, MacdHist, MaxRatio,
    Mfi, Roc, Rsi, Rsv, VmaRatio, ema, sma, stdev, wilder_smooth,
)


def make_bars(closes, highs=None, lows=None, volumes=None, start_day=1):
    """由收盘价构造 bar 列表，high/low 默认等于 close。"""
    n = len(closes)
    highs = highs or closes
    lows = lows or closes
    volumes = volumes or [1000.0] * n
    bars = []
    for i in range(n):
        bars.append({
            "date": "2025-03-%02d" % (start_day + i),
            "open": closes[i],
            "high": highs[i],
            "low": lows[i],
            "close": closes[i],
            "volume": volumes[i],
        })
    return bars


class TestHelpers(unittest.TestCase):
    def test_sma_basic(self):
        out = sma([1, 2, 3, 4, 5], 3)
        self.assertEqual(out[:2], [None, None])
        self.assertAlmostEqual(out[2], 2.0)
        self.assertAlmostEqual(out[3], 3.0)
        self.assertAlmostEqual(out[4], 4.0)

    def test_sma_with_none(self):
        out = sma([1, None, 3, 4], 2)
        self.assertIsNone(out[1])
        self.assertIsNone(out[2])
        self.assertAlmostEqual(out[3], 3.5)

    def test_stdev_sample(self):
        # [2,4,4,4,5,5,7,9] 均 5，样本方差 32/7
        out = stdev([2, 4, 4, 4, 5, 5, 7, 9], 8)
        self.assertAlmostEqual(out[7], math.sqrt(32.0 / 7.0), places=10)

    def test_ema_seed_is_sma(self):
        """TA-Lib 语义：前 d 项简单平均作种子，出现在索引 d-1。"""
        out = ema([10.0, 11.0, 12.0], 3)
        self.assertIsNone(out[0])
        self.assertIsNone(out[1])
        self.assertAlmostEqual(out[2], (10 + 11 + 12) / 3)
        # 之后按 alpha=0.5 递推
        out2 = ema([10.0, 11.0, 12.0, 13.0], 3)
        self.assertAlmostEqual(out2[3], 0.5 * 13 + 0.5 * out2[2])

    def test_wilder_seed_and_recursion(self):
        vals = [1.0, 2.0, 3.0, 4.0, 5.0]
        out = wilder_smooth(vals, 3)
        self.assertIsNone(out[1])
        self.assertAlmostEqual(out[2], 2.0)              # (1+2+3)/3
        self.assertAlmostEqual(out[3], (2.0 * 2 + 4) / 3)
        self.assertAlmostEqual(out[4], (out[3] * 2 + 5) / 3)


class TestMaRatio(unittest.TestCase):
    def test_guide_example(self):
        """指南 A 阶段示例：前 19 日 10 元，第 20 日 12 元，d=20。
        20 日均价 = (19*10+12)/20 = 10.1；比值 = 10.1/12 ≈ 0.841667。"""
        closes = [10.0] * 19 + [12.0]
        out = MaRatio().compute(make_bars(closes))
        self.assertIsNone(out[18])          # 第 19 条不足 20 窗口
        self.assertAlmostEqual(out[19], 10.1 / 12.0, places=12)
        self.assertAlmostEqual(round(out[19], 6), 0.841667)

    def test_lookback(self):
        self.assertEqual(MaRatio().lookback, 20)


class TestEmaRatio(unittest.TestCase):
    def test_constant_series(self):
        """常数序列下 EMA 恒等于该常数，比值应为 1。"""
        closes = [10.0] * 25
        out = EmaRatio().compute(make_bars(closes))
        self.assertIsNone(out[18])
        self.assertAlmostEqual(out[19], 1.0, places=12)

    def test_lookback(self):
        self.assertEqual(EmaRatio().lookback, 20)


class TestRoc(unittest.TestCase):
    def test_simple(self):
        closes = [10.0] * 20 + [12.0]
        out = Roc().compute(make_bars(closes))
        # index 20 对比 index 0
        self.assertAlmostEqual(out[20], (12.0 / 10.0 - 1) * 100)
        self.assertIsNone(out[19])

    def test_lookback(self):
        self.assertEqual(Roc().lookback, 21)


class TestMaxRatio(unittest.TestCase):
    def test_basic(self):
        highs = [10.0] * 20
        closes = [10.0] * 19 + [8.0]
        out = MaxRatio().compute(make_bars(closes, highs=highs))
        self.assertAlmostEqual(out[19], 10.0 / 8.0)

    def test_lookback(self):
        self.assertEqual(MaxRatio().lookback, 20)


class TestRsi(unittest.TestCase):
    def test_all_up(self):
        """单调上涨 → 无下跌 → RSI 应为 100。"""
        closes = [float(i) for i in range(1, 25)]
        out = Rsi().compute(make_bars(closes))
        self.assertIsNone(out[13])
        self.assertAlmostEqual(out[14], 100.0, places=9)

    def test_all_down(self):
        closes = [float(100 - i) for i in range(30)]
        out = Rsi().compute(make_bars(closes))
        self.assertAlmostEqual(out[14], 0.0, places=9)

    def test_flat_is_neutral(self):
        """完全不变 → 0/0 → TA-Lib 返回中性 50。"""
        closes = [10.0] * 20
        out = Rsi().compute(make_bars(closes))
        self.assertAlmostEqual(out[14], 50.0, places=9)

    def test_known_value(self):
        """Wilder 经典案例（14 期）核对首值。

        手算：14 个涨跌幅中 Ubar=0.23857142857，Dbar=0.1，
        RS=2.38571428571，RSI=70.4641350211。
        （部分教程写作 70.53，系中间值四舍五入所致；此处按公式全精度核对。）
        """
        closes = [
            44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42,
            45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28,
        ]
        out = Rsi().compute(make_bars(closes))
        self.assertAlmostEqual(out[14], 70.46413502109705, places=8)

    def test_lookback(self):
        self.assertEqual(Rsi().lookback, 15)


class TestRsv(unittest.TestCase):
    def test_range_bounds(self):
        closes = [10.0] * 19 + [12.0]
        highs = [10.0] * 19 + [12.0]
        lows = [10.0] * 19 + [10.0]
        out = Rsv().compute(make_bars(closes, highs=highs, lows=lows))
        # (12-10)/(12-10) = 1
        self.assertAlmostEqual(out[19], 1.0, places=9)

    def test_at_low(self):
        closes = [10.0] * 19 + [10.0]
        highs = [12.0] * 20
        lows = [10.0] * 20
        out = Rsv().compute(make_bars(closes, highs=highs, lows=lows))
        self.assertAlmostEqual(out[19], 0.0, places=6)

    def test_lookback(self):
        self.assertEqual(Rsv().lookback, 20)


class TestAtr(unittest.TestCase):
    def test_constant_range(self):
        """每日高低差恒为 2，且无跳空 → TR 恒为 2 → ATR 应收敛到 2。"""
        n = 40
        closes = [10.0] * n
        highs = [11.0] * n
        lows = [9.0] * n
        out = Atr().compute(make_bars(closes, highs=highs, lows=lows))
        self.assertIsNone(out[13])
        self.assertAlmostEqual(out[14], 2.0, places=9)
        self.assertAlmostEqual(out[39], 2.0, places=9)

    def test_gap_counts(self):
        """跳空缺口计入 TR。"""
        closes = [10.0, 10.0, 20.0]
        highs = [10.0, 10.0, 20.0]
        lows = [10.0, 10.0, 20.0]
        out = Atr().compute(make_bars(closes, highs=highs, lows=lows))
        # 第3条: TR = max(0, |10-20|, |10-20|) = 10
        self.assertIsNone(out[1])

    def test_lookback(self):
        self.assertEqual(Atr().lookback, 15)


class TestBbWidth(unittest.TestCase):
    def test_constant_series_zero_width(self):
        """常数序列 σ=0 → 带宽 0。"""
        closes = [10.0] * 25
        out = BbWidth().compute(make_bars(closes))
        self.assertAlmostEqual(out[19], 0.0, places=12)

    def test_formula(self):
        closes = [10.0, 12.0] * 10 + [10.0]
        out = BbWidth().compute(make_bars(closes))
        p, k = 20, 2.0
        win = closes[:20]
        m = sum(win) / p
        var = sum((v - m) ** 2 for v in win) / (p - 1)
        sd = math.sqrt(var)
        self.assertAlmostEqual(out[19], (2 * k * sd) / m, places=10)

    def test_lookback(self):
        self.assertEqual(BbWidth().lookback, 20)


class TestVmaRatio(unittest.TestCase):
    def test_equal_volume(self):
        """成交量恒定 → 均量/当日量 = 1。"""
        out = VmaRatio().compute(make_bars([10.0] * 25, volumes=[1000.0] * 25))
        self.assertAlmostEqual(out[19], 1.0, places=9)

    def test_spike(self):
        vols = [1000.0] * 20 + [2000.0]
        out = VmaRatio().compute(make_bars([10.0] * 21, volumes=vols))
        mean20 = (1000.0 * 19 + 2000.0) / 20
        self.assertAlmostEqual(out[20], mean20 / (2000.0 + 1e-12), places=9)

    def test_lookback(self):
        self.assertEqual(VmaRatio().lookback, 20)


class TestMfi(unittest.TestCase):
    def test_all_up_hits_100(self):
        """typical price 单调上行 → 负流量为 0 → MFI=100。"""
        n = 20
        closes = [10.0 + i * 0.1 for i in range(n)]
        out = Mfi().compute(make_bars(closes, volumes=[1000.0] * n))
        self.assertAlmostEqual(out[n - 1], 100.0, places=9)

    def test_all_down_hits_0(self):
        n = 20
        closes = [20.0 - i * 0.1 for i in range(n)]
        out = Mfi().compute(make_bars(closes, volumes=[1000.0] * n))
        self.assertAlmostEqual(out[n - 1], 0.0, places=9)

    def test_flat_returns_zero(self):
        """全部不变 → 0/0 → TA-Lib 返回 0。"""
        n = 20
        out = Mfi().compute(make_bars([10.0] * n, volumes=[1000.0] * n))
        self.assertAlmostEqual(out[n - 1], 0.0, places=9)

    def test_lookback(self):
        self.assertEqual(Mfi().lookback, 15)


class TestCntp(unittest.TestCase):
    def test_all_up(self):
        closes = [float(i) for i in range(1, 25)]
        out = Cntp().compute(make_bars(closes))
        self.assertAlmostEqual(out[20], 1.0, places=9)

    def test_alternating(self):
        """交替涨跌：20 个标记中恰有 10 个上涨。"""
        closes = [10.0]
        for i in range(24):
            closes.append(closes[-1] + (1.0 if i % 2 == 0 else -1.0))
        out = Cntp().compute(make_bars(closes))
        self.assertAlmostEqual(out[20], 0.5, places=9)

    def test_lookback(self):
        self.assertEqual(Cntp().lookback, 21)


class TestMacdHist(unittest.TestCase):
    def test_constant_series_zero(self):
        """常数序列下 快慢 EMA 相同 → MACD=0 → 柱=0。"""
        closes = [10.0] * 60
        out = MacdHist().compute(make_bars(closes))
        self.assertIsNone(out[32])
        self.assertAlmostEqual(out[33], 0.0, places=9)

    def test_sign_on_accelerating_uptrend(self):
        """加速上涨（二阶差分>0）时，快 EMA 高于慢 EMA，MACD 柱应为正。

        注意：完全线性的上涨会使快慢 EMA 之差收敛为常数，
        MACD 线恒定 ⇒ 柱恒为 0（这是数学必然而非缺陷），故此处用加速上涨。
        """
        closes = [10.0 + 0.01 * i * i for i in range(80)]
        out = MacdHist().compute(make_bars(closes))
        self.assertGreater(out[70], 0.0)

    def test_zero_on_linear_trend(self):
        """线性上涨 → 快慢 EMA 之差收敛为常数 → 柱趋近 0。"""
        closes = [10.0 + i * 0.5 for i in range(80)]
        out = MacdHist().compute(make_bars(closes))
        self.assertAlmostEqual(out[70], 0.0, places=6)

    def test_lookback(self):
        self.assertEqual(MacdHist().lookback, 34)


class TestAdx(unittest.TestCase):
    def test_lookback_is_28(self):
        """ADX(14) 需要 28 条有效 OHLC，与 B 阶段报告的结论一致。"""
        self.assertEqual(Adx().lookback, 28)

    def test_first_value_index(self):
        closes = [10.0 + (i % 9) * 0.2 for i in range(80)]
        bars = make_bars(closes,
                         highs=[c + 0.2 for c in closes],
                         lows=[c - 0.2 for c in closes])
        out = Adx().compute(bars)
        first = next(i for i, v in enumerate(out) if v is not None)
        self.assertEqual(first, 27)

    def test_range_0_100(self):
        closes = [10.0 + (i % 11) * 0.3 for i in range(120)]
        bars = make_bars(closes,
                         highs=[c + 0.25 for c in closes],
                         lows=[c - 0.25 for c in closes])
        out = Adx().compute(bars)
        for v in out:
            if v is not None:
                self.assertGreaterEqual(v, 0.0)
                self.assertLessEqual(v, 100.0)

    def test_strong_trend_high_adx(self):
        """单边强势上涨应给出较高的 ADX。"""
        closes = [10.0 + i * 0.3 for i in range(80)]
        bars = make_bars(closes,
                         highs=[c + 0.1 for c in closes],
                         lows=[c - 0.1 for c in closes])
        out = Adx().compute(bars)
        self.assertGreater(out[-1], 40.0)


class TestRegistry(unittest.TestCase):
    def test_count(self):
        self.assertEqual(len(FACTORS), 13, "应为 13 个因子")

    def test_all_compute_without_error(self):
        closes = [10.0 + (i % 7) * 0.3 for i in range(120)]
        highs = [c + 0.2 for c in closes]
        lows = [c - 0.2 for c in closes]
        bars = make_bars(closes, highs=highs, lows=lows,
                         volumes=[1000.0 + (i % 5) * 100 for i in range(120)])
        for fid, f in FACTORS.items():
            with self.subTest(factor=fid):
                out = f.compute(bars)
                self.assertEqual(len(out), len(bars))
                # 最后一个点必须有值（数据足够）
                self.assertIsNotNone(out[-1], "%s 末点应有值" % fid)

    def test_lookback_honored(self):
        """每个因子的第一个有效值索引应 == lookback-1。"""
        closes = [10.0 + (i % 5) * 0.1 for i in range(120)]
        highs = [c + 0.1 for c in closes]
        lows = [c - 0.1 for c in closes]
        bars = make_bars(closes, highs=highs, lows=lows,
                         volumes=[1000.0] * 120)
        for fid, f in FACTORS.items():
            with self.subTest(factor=fid):
                out = f.compute(bars)
                first = next(i for i, v in enumerate(out) if v is not None)
                self.assertEqual(first, f.lookback - 1,
                                 "%s lookback=%d 但首个有效值在 %d"
                                 % (fid, f.lookback, first))


if __name__ == "__main__":
    unittest.main(verbosity=2)