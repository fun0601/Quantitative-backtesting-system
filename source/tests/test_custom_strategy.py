# -*- coding: utf-8 -*-
"""自定义组合策略的单元测试。

重点验证三件事：
1. 条件评估在各种组合方式下是否符合预期
2. 因子缺失时不会误判（返回 None 而不是猜一个方向）
3. 规则校验能拦住会让人白跑一次回测的配置错误

运行：python -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from core import custom_strategy as cs      # noqa: E402
from core.strategies import CompositeRule  # noqa: E402

MA = "G01_ma_ratio"
ADX = "G01_adx_14"
FIDS = [MA, ADX]


def rule(**kw):
    base = {
        "strategy_id": "usr_test1",
        "name": "测试策略",
        "entry_logic": "all",
        "entry": [{"factor": MA, "op": "lt", "value": 1.0}],
        "exit": [],
    }
    base.update(kw)
    return base


class TestEvalGroup(unittest.TestCase):
    """条件组合的判定结果。"""

    def test_all_mode_all_true(self):
        conds = [{"factor": MA, "op": "lt", "value": 1.0},
                 {"factor": ADX, "op": "gt", "value": 25}]
        self.assertIs(cs.eval_group(conds, "all", {MA: 0.98, ADX: 30}), True)

    def test_all_mode_one_false(self):
        conds = [{"factor": MA, "op": "lt", "value": 1.0},
                 {"factor": ADX, "op": "gt", "value": 25}]
        # MA 满足、ADX 不满足 → all 模式应为 False
        self.assertIs(cs.eval_group(conds, "all", {MA: 0.98, ADX: 20}), False)

    def test_any_mode_one_true(self):
        conds = [{"factor": MA, "op": "lt", "value": 1.0},
                 {"factor": ADX, "op": "gt", "value": 25}]
        self.assertIs(cs.eval_group(conds, "any", {MA: 0.98, ADX: 20}), True)

    def test_any_mode_none_true(self):
        conds = [{"factor": MA, "op": "lt", "value": 1.0},
                 {"factor": ADX, "op": "gt", "value": 25}]
        self.assertIs(cs.eval_group(conds, "any", {MA: 1.02, ADX: 20}), False)

    def test_missing_factor_all_mode_returns_none(self):
        """all 模式下有因子缺失，不能断言"全部成立"，必须返回 None。"""
        conds = [{"factor": MA, "op": "lt", "value": 1.0},
                 {"factor": ADX, "op": "gt", "value": 25}]
        self.assertIsNone(cs.eval_group(conds, "all", {MA: 0.98, ADX: None}))

    def test_missing_factor_any_mode_with_true_still_true(self):
        """any 模式下已有条件成立，缺失的因子不影响结论。"""
        conds = [{"factor": MA, "op": "lt", "value": 1.0},
                 {"factor": ADX, "op": "gt", "value": 25}]
        self.assertIs(cs.eval_group(conds, "any", {MA: 0.98, ADX: None}), True)

    def test_missing_factor_any_mode_all_missing_returns_none(self):
        conds = [{"factor": MA, "op": "lt", "value": 1.0}]
        self.assertIsNone(cs.eval_group(conds, "any", {MA: None}))

    def test_boundary_strict(self):
        """严格小于：等于阈值时不成立。"""
        c = [{"factor": MA, "op": "lt", "value": 1.0}]
        self.assertIs(cs.eval_group(c, "all", {MA: 1.0}), False)
        c2 = [{"factor": MA, "op": "lte", "value": 1.0}]
        self.assertIs(cs.eval_group(c2, "all", {MA: 1.0}), True)

    def test_empty_conditions(self):
        self.assertIsNone(cs.eval_group([], "all", {MA: 0.5}))


class TestNormalize(unittest.TestCase):
    """配置规范化与出场条件自动取反。"""

    def test_exit_auto_inverse(self):
        n = cs.normalized(rule())
        # lt 的反向是 gte
        self.assertEqual(len(n["exit"]), 1)
        self.assertEqual(n["exit"][0]["op"], "gte")
        self.assertEqual(n["exit_logic"], "any")
        self.assertTrue(n.get("exit_auto"))

    def test_exit_inverse_all_ops(self):
        pairs = [("gt", "lte"), ("gte", "lt"), ("lt", "gte"), ("lte", "gt")]
        for a, b in pairs:
            n = cs.normalized(rule(entry=[{"factor": MA, "op": a, "value": 1}]))
            self.assertEqual(n["exit"][0]["op"], b, "%s 的反向应为 %s" % (a, b))

    def test_explicit_exit_kept(self):
        n = cs.normalized(rule(exit=[{"factor": ADX, "op": "lt", "value": 15}]))
        self.assertEqual(n["exit"][0]["op"], "lt")
        self.assertFalse(n.get("exit_auto"))

    def test_exit_auto_survives_reload(self):
        """存盘再读回时 exit_auto 不能丢。

        存盘时 exit 已经展开成反向条件，读回时它非空，
        不会再次进入「留空则反向」的分支。若不显式保留标记，
        界面会把「自动反向」错说成「用户手填的出场」。
        """
        first = cs.normalized(rule())
        self.assertTrue(first.get("exit_auto"))
        # 模拟存盘后再读回
        reloaded = cs.normalized(first)
        self.assertTrue(reloaded.get("exit_auto"),
                        "重新加载后 exit_auto 丢失了")
        self.assertEqual(len(reloaded["exit"]), len(first["exit"]))

    def test_exit_auto_false_when_manual(self):
        n = cs.normalized(rule(exit=[{"factor": ADX, "op": "lt", "value": 15}]))
        self.assertFalse(n.get("exit_auto"))

    def test_factor_ids_dedup(self):
        """入场出场共用同一因子时，factor_ids 不能重复。"""
        n = cs.normalized(rule(
            entry=[{"factor": MA, "op": "lt", "value": 1},
                   {"factor": MA, "op": "gt", "value": 0.5}],
            exit=[{"factor": MA, "op": "gte", "value": 1}]))
        self.assertEqual(n["factor_ids"], [MA])

    def test_draft_id_when_missing(self):
        """试算场景：没给代号也要能构造出来。"""
        r = rule()
        r.pop("strategy_id")
        n = cs.normalized(r)
        self.assertTrue(n["strategy_id"].startswith(cs.CUSTOM_PREFIX))


class TestValidate(unittest.TestCase):
    """规则校验要拦住会白跑一次回测的错误。"""

    def test_valid(self):
        self.assertEqual(cs.validate_rule(rule(), FIDS), [])

    def test_empty_entry(self):
        errs = cs.validate_rule(rule(entry=[]), FIDS)
        self.assertTrue(any("入场条件" in e for e in errs))

    def test_unknown_factor(self):
        errs = cs.validate_rule(
            rule(entry=[{"factor": "G01_nope", "op": "lt", "value": 1}]), FIDS)
        self.assertTrue(any("不存在" in e for e in errs))

    def test_bad_op(self):
        errs = cs.validate_rule(
            rule(entry=[{"factor": MA, "op": "≈", "value": 1}]), FIDS)
        self.assertTrue(any("算子" in e for e in errs))

    def test_non_numeric_value(self):
        errs = cs.validate_rule(
            rule(entry=[{"factor": MA, "op": "lt", "value": "abc"}]), FIDS)
        self.assertTrue(any("阈值" in e for e in errs))

    def test_bad_logic(self):
        errs = cs.validate_rule(rule(entry_logic="xor"), FIDS)
        self.assertTrue(any("组合方式" in e for e in errs))

    def test_same_entry_exit_rejected(self):
        """入场与出场完全相同 → 进场后立刻离场，等于永远不持仓。"""
        same = [{"factor": MA, "op": "lt", "value": 1.0}]
        errs = cs.validate_rule(rule(entry=same, exit=list(same),
                                     entry_logic="all", exit_logic="all"), FIDS)
        self.assertTrue(any("立刻离场" in e for e in errs))

    def test_require_id_false_allows_missing(self):
        """试算时还没代号，不应因为代号缺失被挡住。"""
        r = rule()
        r.pop("strategy_id")
        self.assertEqual(cs.validate_rule(r, FIDS, require_id=False), [])

    def test_require_id_true_rejects_missing(self):
        r = rule()
        r.pop("strategy_id")
        errs = cs.validate_rule(r, FIDS, require_id=True)
        self.assertTrue(any("代号" in e for e in errs))


class TestCompositeRule(unittest.TestCase):
    """策略行为：决定与解释。"""

    def setUp(self):
        self.s = CompositeRule(rule())

    def test_enter_when_condition_met(self):
        self.assertEqual(self.s.decide({MA: 0.98}, 0), 1)

    def test_stay_cash_when_not_met(self):
        self.assertEqual(self.s.decide({MA: 1.02}, 0), 0)

    def test_exit_when_inverse_met(self):
        # 出场条件是 MA >= 1（lt 的反向）
        self.assertEqual(self.s.decide({MA: 1.01}, 1), 0)

    def test_hold_when_inverse_not_met(self):
        self.assertEqual(self.s.decide({MA: 0.98}, 1), 1)

    def test_missing_factor_no_target(self):
        """因子缺失时不产生新目标，保持原状态。"""
        self.assertIsNone(self.s.decide({MA: None}, 0))
        self.assertIsNone(self.s.decide({MA: None}, 1))

    def test_explain_mentions_each_condition(self):
        txt = self.s.explain({MA: 0.98}, 0, 1)
        self.assertIn("均线比值", txt)
        self.assertIn("✓", txt)

    def test_spec_has_custom_flag(self):
        sp = self.s.spec()
        self.assertTrue(sp["custom"])
        self.assertEqual(sp["strategy_id"], "usr_test1")
        self.assertTrue(sp["rule"])

    def test_rule_text_readable(self):
        txt = self.s.rule_text()
        self.assertIn("入场", txt)
        self.assertIn("出场", txt)

    def test_no_params(self):
        """组合策略没有可调数值参数（阈值即规则）。"""
        self.assertEqual(self.s.params, {})


if __name__ == "__main__":
    unittest.main()