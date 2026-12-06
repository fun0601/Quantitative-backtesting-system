# -*- coding: utf-8 -*-
"""自定义因子的单元测试。

用手算可验证的数据校验公式引擎，并重点验证：
1. 各函数的数值是否符合定义
2. 非法/危险公式是否被拒绝（这是安全边界，不能有漏网）
3. 窗口不足时返回 None 而不是猜一个数

运行：python -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from core import custom_factor as cf      # noqa: E402


def make_bars(closes, highs=None, lows=None, volumes=None):
    n = len(closes)
    highs = highs or [c + 1 for c in closes]
    lows = lows or [c - 1 for c in closes]
    volumes = volumes or [1000.0] * n
    return [{
        "date": "2022-01-%02d" % (i + 1),
        "open": c, "high": h, "low": l, "close": c, "volume": v,
    } for i, (c, h, l, v) in enumerate(zip(closes, highs, lows, volumes))]


class TestParse(unittest.TestCase):
    """语法解析。"""

    def test_number(self):
        self.assertEqual(cf.compute(make_bars([1, 2, 3]), "5"), [5.0, 5.0, 5.0])

    def test_arith_precedence(self):
        # 2 + 3 * 4 = 14，不是 20
        self.assertEqual(cf.compute(make_bars([1]), "2 + 3 * 4"), [14.0])

    def test_parens(self):
        self.assertEqual(cf.compute(make_bars([1]), "(2 + 3) * 4"), [20.0])

    def test_unary_minus(self):
        self.assertEqual(cf.compute(make_bars([5]), "-close"), [-5.0])

    def test_field(self):
        self.assertEqual(cf.compute(make_bars([1, 2, 3]), "close"), [1.0, 2.0, 3.0])

    def test_div_by_zero_is_none(self):
        """除以 0 要返回 None，不能把 inf 传出去。"""
        out = cf.compute(make_bars([1, 0, 3]), "10 / close")
        self.assertEqual(out[0], 10.0)
        self.assertIsNone(out[1])
        self.assertIsNotNone(out[2])


class TestFuncs(unittest.TestCase):
    """函数的数值正确性（可手算校验）。"""

    def test_sma(self):
        # [1,2,3,4,5] 的 2 日均值 → 前 1 个 None，之后 1.5/2.5/3.5/4.5
        out = cf.compute(make_bars([1, 2, 3, 4, 5]), "SMA(close, 2)")
        self.assertIsNone(out[0])
        self.assertAlmostEqual(out[1], 1.5)
        self.assertAlmostEqual(out[4], 4.5)

    def test_max_min(self):
        out = cf.compute(make_bars([3, 1, 4, 1, 5]), "MAX(close, 2)")
        self.assertAlmostEqual(out[2], 4.0)
        out2 = cf.compute(make_bars([3, 1, 4, 1, 5]), "MIN(close, 2)")
        self.assertAlmostEqual(out2[3], 1.0)

    def test_ref(self):
        out = cf.compute(make_bars([10, 20, 30]), "REF(close, 1)")
        self.assertIsNone(out[0])
        self.assertEqual(out[1], 10.0)
        self.assertEqual(out[2], 20.0)

    def test_delta(self):
        out = cf.compute(make_bars([10, 20, 30]), "DELTA(close, 1)")
        self.assertIsNone(out[0])
        self.assertAlmostEqual(out[1], 10.0)
        self.assertAlmostEqual(out[2], 10.0)

    def test_roc(self):
        # 从 100 到 110 是 +10%
        out = cf.compute(make_bars([100, 110]), "ROC(close, 1)")
        self.assertIsNone(out[0])
        self.assertAlmostEqual(out[1], 10.0)

    def test_abs(self):
        out = cf.compute(make_bars([-3, 3]), "ABS(close)")
        self.assertEqual(out, [3.0, 3.0])

    def test_sum(self):
        out = cf.compute(make_bars([1, 2, 3, 4]), "SUM(close, 2)")
        self.assertIsNone(out[0])
        self.assertAlmostEqual(out[1], 3.0)
        self.assertAlmostEqual(out[3], 7.0)

    def test_count(self):
        # 差值 [_, 1, 1, -1] 在 2 日窗口内正数个数
        out = cf.compute(make_bars([1, 2, 3, 2]), "COUNT(DELTA(close, 1), 2)")
        self.assertIsNone(out[0])
        self.assertAlmostEqual(out[3], 1.0)

    def test_std_zero_for_constant(self):
        out = cf.compute(make_bars([5, 5, 5]), "STD(close, 3)")
        self.assertAlmostEqual(out[2], 0.0)

    def test_hl2(self):
        bars = make_bars([10], highs=[12], lows=[8])
        self.assertAlmostEqual(cf.compute(bars, "hl2")[0], 10.0)

    def test_hlc3(self):
        bars = make_bars([10], highs=[12], lows=[8])
        # (12 + 8 + 10) / 3 = 10
        self.assertAlmostEqual(cf.compute(bars, "hlc3")[0], 10.0)

    def test_lookback_insufficient_returns_none(self):
        """历史不足以走完窗口时返回 None，不用更早的数据凑。"""
        out = cf.compute(make_bars([1, 2, 3]), "SMA(close, 10)")
        self.assertTrue(all(v is None for v in out))


class TestReject(unittest.TestCase):
    """安全边界：危险或非法公式必须被拒绝。"""

    def check_reject(self, formula):
        with self.assertRaises(cf.FormulaError):
            cf.analyze(formula)

    def test_empty(self):
        self.check_reject("")

    def test_incomplete(self):
        self.check_reject("close +")

    def test_unknown_name(self):
        self.check_reject("nope_field")

    def test_attribute_access(self):
        """属性访问是注入的常见入口，必须拒绝。"""
        self.check_reject("close.__class__")

    def test_string_literal(self):
        self.check_reject("'abc'")

    def test_injection_attempt(self):
        self.check_reject("__import__('os').system('ls')")

    def test_lambda(self):
        self.check_reject("lambda: 1")

    def test_bad_char(self):
        self.check_reject("close @ 2")

    def test_window_must_be_literal(self):
        self.check_reject("SMA(close, close)")

    def test_window_must_be_positive(self):
        self.check_reject("SMA(close, -5)")

    def test_window_too_large(self):
        self.check_reject("SMA(close, 9999)")

    def test_too_few_args(self):
        self.check_reject("SMA(close)")

    def test_too_many_args(self):
        self.check_reject("ABS(close, 2)")


class TestAnalyze(unittest.TestCase):
    """元信息提取。"""

    def test_fields_collected(self):
        info = cf.analyze("close / SMA(high, 5)")
        self.assertEqual(sorted(info["fields"]), ["close", "high"])

    def test_funcs_collected(self):
        info = cf.analyze("SMA(close, 5) + STD(close, 3)")
        self.assertEqual(sorted(info["funcs"]), ["SMA", "STD"])

    def test_lookback_positive(self):
        info = cf.analyze("close / SMA(close, 20)")
        self.assertGreaterEqual(info["lookback"], 20)

    def test_lookback_nested(self):
        """嵌套窗口的回看要累加，不能只算最外层。"""
        a = cf.analyze("SMA(close, 10)")["lookback"]
        b = cf.analyze("SMA(SMA(close, 10), 10)")["lookback"]
        self.assertGreater(b, a)


class TestValidate(unittest.TestCase):
    """配置校验。"""

    def rule(self, **kw):
        base = {
            "factor_id": "usr_f_1", "name": "测试因子",
            "category": "趋势与动量", "formula": "close / SMA(close, 5)",
        }
        base.update(kw)
        return base

    def test_valid(self):
        self.assertEqual(cf.validate_rule(self.rule(), []), [])

    def test_bad_id_format(self):
        errs = cf.validate_rule(self.rule(factor_id="bad"), [])
        self.assertTrue(any("代号" in e for e in errs))

    def test_duplicate_id(self):
        errs = cf.validate_rule(self.rule(), ["usr_f_1"])
        self.assertTrue(any("已存在" in e for e in errs))

    def test_empty_name(self):
        errs = cf.validate_rule(self.rule(name="  "), [])
        self.assertTrue(any("名称" in e for e in errs))

    def test_no_category(self):
        errs = cf.validate_rule(self.rule(category=""), [])
        self.assertTrue(any("类别" in e for e in errs))

    def test_bad_formula(self):
        errs = cf.validate_rule(self.rule(formula="close +"), [])
        self.assertTrue(any("公式有误" in e for e in errs))

    def test_formula_without_fields(self):
        """纯数字公式没有意义（常数列不能当因子）。"""
        errs = cf.validate_rule(self.rule(formula="1 + 2"), [])
        self.assertTrue(any("字段" in e for e in errs))

    def test_id_regex_accepts_auto_generated(self):
        """自动分配的 usr_f_1 必须合法（后缀只有 1 位）。"""
        self.assertTrue(cf.ID_RE.match("usr_f_1"))


if __name__ == "__main__":
    unittest.main()