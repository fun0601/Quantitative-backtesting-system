# -*- coding: utf-8 -*-
"""首屏记录选取的单元测试。

主页要回答的是「**主策略**表现如何」，所以 _pick_main_run 必须优先取
主策略的记录。这条规则一旦写错，页面就会显示别的策略的数字，
而且看不出任何异常——这类错误最该用测试锁住。

运行：python -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import app                                     # noqa: E402
from core import strategy_store                # noqa: E402


def run(rid, sid, mtime="2026-12-01", end="2026-12-04", purpose=None):
    return {"run_id": rid, "strategy_id": sid, "mtime": mtime,
            "period": {"start": "2022-01-01", "end": end},
            "purpose": purpose}


class TestPickMainRun(unittest.TestCase):
    def setUp(self):
        # 固定主策略，避免受本地 settings.json 影响
        self._old = strategy_store.get_primary()
        strategy_store.set_primary("g01_multi_trend")

    def tearDown(self):
        strategy_store.set_primary(self._old)

    def test_prefers_primary_over_newer_other(self):
        """别的策略刚跑过、时间更新，也不能抢走首屏。"""
        runs = [
            run("a", "usr_other", mtime="2026-12-05"),
            run("b", "g01_multi_trend", mtime="2026-11-01"),
        ]
        self.assertEqual(app._pick_main_run(runs)["run_id"], "b")

    def test_prefers_primary_even_if_not_max_period(self):
        """别的策略区间更满，也不能抢走。"""
        runs = [
            run("a", "usr_other", end="2026-12-04"),
            run("b", "g01_multi_trend", end="2025-12-31"),
        ]
        self.assertEqual(app._pick_main_run(runs)["run_id"], "b")

    def test_among_primary_picks_fullest_period(self):
        runs = [
            run("a", "g01_multi_trend", mtime="2026-12-05", end="2025-12-31"),
            run("b", "g01_multi_trend", mtime="2026-11-01", end="2026-12-04"),
        ]
        self.assertEqual(app._pick_main_run(runs)["run_id"], "b")

    def test_excludes_experiment_runs(self):
        """成本/阈值/多策略对比这类实验不代表常规表现。"""
        runs = [
            run("g01_multi_trend_x_cost_high", "g01_multi_trend",
                mtime="2026-12-06"),
            run("g01_multi_trend_x_all", "g01_multi_trend",
                mtime="2026-12-06"),
            run("normal", "g01_multi_trend", mtime="2026-11-01"),
        ]
        self.assertEqual(app._pick_main_run(runs)["run_id"], "normal")

    def test_falls_back_when_primary_never_ran(self):
        """主策略一次没跑过时，退回别的策略，别让页面空着。"""
        runs = [run("a", "usr_other")]
        self.assertEqual(app._pick_main_run(runs)["run_id"], "a")

    def test_primary_experiment_beats_other_strategy(self):
        """主策略只有实验记录时，也优先于别的策略的常规记录。"""
        runs = [
            run("a", "usr_other", mtime="2026-12-05"),
            run("g01_multi_trend_cost_x", "g01_multi_trend", mtime="2026-11-01"),
        ]
        self.assertEqual(app._pick_main_run(runs)["run_id"],
                         "g01_multi_trend_cost_x")

    def test_empty_returns_none(self):
        self.assertIsNone(app._pick_main_run([]))

    def test_follows_primary_switch(self):
        """换主策略后，首屏应立刻跟着换。"""
        strategy_store.set_primary("g01_dual_ma")
        runs = [
            run("a", "g01_multi_trend", mtime="2026-12-05"),
            run("b", "g01_dual_ma", mtime="2026-11-01"),
        ]
        self.assertEqual(app._pick_main_run(runs)["run_id"], "b")


if __name__ == "__main__":
    unittest.main()