# -*- coding: utf-8 -*-
"""回测参数校验的单元测试。

这些校验防的是「填错了但系统照跑」的情况：初始资金 -5000、
佣金 -1、滑点 -0.1 这类值原来能一路通过并跑出一堆负数净值，
页面只显示看不懂的数字而不报错——比直接报错更糟。

运行：python -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import app                                     # noqa: E402
from core import strategy_store                # noqa: E402


class BuildConfigBase(unittest.TestCase):
    """用一个最小的 Server 实例调用 _build_config（它不碰网络/文件落盘）。"""

    def setUp(self):
        # _build_config 只用 self 上的方法，不需要真的绑定 socket
        self.h = app.Handler.__new__(app.Handler)
        self._old = strategy_store.get_primary()
        strategy_store.set_primary("g01_multi_trend")

    def tearDown(self):
        strategy_store.set_primary(self._old)

    def base(self, **kw):
        d = {
            "strategy_id": "g01_multi_trend",
            "start": "2022-01-01",
            "end": "2022-06-01",
            "initial_cash": 100000,
            "commission_rate": 0.0003,
            "minimum_commission": 5,
            "slippage_rate": 0.0005,
        }
        d.update(kw)
        return d


class TestConfigValidation(BuildConfigBase):
    def test_valid_config_passes(self):
        cfg = self.h._build_config(self.base())
        self.assertEqual(cfg["strategy_id"], "g01_multi_trend")
        self.assertEqual(cfg["account"]["initial_cash"], 100000)

    def test_initial_cash_must_be_positive(self):
        for bad in (0, -1, -5000):
            with self.assertRaises(ValueError) as cm:
                self.h._build_config(self.base(initial_cash=bad))
            self.assertIn("初始资金", str(cm.exception))

    def test_initial_cash_upper_bound(self):
        with self.assertRaises(ValueError) as cm:
            self.h._build_config(self.base(initial_cash=1e11))
        self.assertIn("初始资金过大", str(cm.exception))

    def test_commission_range(self):
        for bad in (-1, -0.001, 0.5, 1):
            with self.assertRaises(ValueError) as cm:
                self.h._build_config(self.base(commission_rate=bad))
            self.assertIn("佣金率", str(cm.exception))

    def test_commission_boundaries_allowed(self):
        # 0 与 0.1 是合法边界
        for ok in (0, 0.1):
            cfg = self.h._build_config(self.base(commission_rate=ok))
            self.assertEqual(cfg["costs"]["commission_rate"], ok)

    def test_minimum_commission_non_negative(self):
        with self.assertRaises(ValueError) as cm:
            self.h._build_config(self.base(minimum_commission=-5))
        self.assertIn("最低佣金", str(cm.exception))

    def test_slippage_range(self):
        for bad in (-0.1, 0.5):
            with self.assertRaises(ValueError) as cm:
                self.h._build_config(self.base(slippage_rate=bad))
            self.assertIn("滑点", str(cm.exception))

    def test_date_format_rejected(self):
        """'abc' 这种值原来能通过（只比字符串大小），现在必须拒绝。"""
        with self.assertRaises(ValueError) as cm:
            self.h._build_config(self.base(start="abc"))
        self.assertIn("格式", str(cm.exception))

    def test_impossible_date_rejected(self):
        with self.assertRaises(ValueError) as cm:
            self.h._build_config(self.base(start="2022-13-45"))
        self.assertIn("不存在", str(cm.exception))

    def test_start_after_end_rejected(self):
        with self.assertRaises(ValueError) as cm:
            self.h._build_config(self.base(start="2026-01-01", end="2022-01-01"))
        self.assertIn("不能晚于", str(cm.exception))

    def test_unknown_strategy_gives_readable_error(self):
        """原来抛 KeyError，前端会显示 "KeyError: '未知策略…'"。"""
        with self.assertRaises(ValueError) as cm:
            self.h._build_config(self.base(strategy_id="no_such"))
        msg = str(cm.exception)
        self.assertIn("没有这个策略", msg)
        self.assertNotIn("KeyError", msg)

    def test_validated_value_is_used(self):
        """校验后的值要真的用进配置，不能校验一套、使用另一套。"""
        cfg = self.h._build_config(self.base(initial_cash=50000))
        self.assertEqual(cfg["account"]["initial_cash"], 50000)


if __name__ == "__main__":
    unittest.main()