# -*- coding: utf-8 -*-
"""自定义因子：用 JSON 公式拼出一个可计算的因子。

为什么不做「让用户写 Python」
--------------------------
写 Python 类意味着执行任意代码。这在本机跑没问题，但配置要能存盘、
能互相分享，一旦分享就等于让对方执行你的代码。所以做成**受限公式 DSL**：
只允许算术、几个函数、几个行情字段，没有循环、没有导入、没有属性访问。

公式语言
--------
字段：open / high / low / close / volume / hl2 / hlc3（后两个是派生价）
数值常量：3.5、20
运算：+ - * / 与括号
函数：SMA(x,n) EMA(x,n) STD(x,n) MAX(x,n) MIN(x,n) ABS(x) REF(x,n) DELTA(x,n)
     ROC(x,n)（百分比变化）SUM(x,n) COUNT(x,n)（n 日内满足>0 的天数）

示例
----
"close / SMA(close, 20)"                 均线比值
"(close - MIN(low, 20)) / (MAX(high, 20) - MIN(low, 20))"   20 日位置
"ROC(close, 10) - ROC(close, 60)"        长短动量差

实现方式
--------
先把公式解析成 AST（白名单校验），再逐日求值。
不生成代码、不用 eval——省得担心注入。
"""

from __future__ import annotations

import math
import re
from typing import Dict, List, Optional, Sequence, Tuple

Bar = Dict[str, object]
Series = List[Optional[float]]

# 可用的行情字段（含两个派生价）
FIELDS = {
    "open": "开盘价",
    "high": "最高价",
    "low": "最低价",
    "close": "收盘价",
    "volume": "成交量",
    "hl2": "(最高+最低)/2",
    "hlc3": "(最高+最低+收盘)/3",
}

# 函数签名：名字 → (最少参数, 最多参数, 说明)
FUNCS = {
    "SMA": (2, 2, "N 日简单平均"),
    "EMA": (2, 2, "N 日指数平均"),
    "STD": (2, 2, "N 日标准差"),
    "MAX": (2, 2, "N 日最高"),
    "MIN": (2, 2, "N 日最低"),
    "ABS": (1, 1, "绝对值"),
    "REF": (2, 2, "N 日前的值"),
    "DELTA": (2, 2, "与 N 日前的差"),
    "ROC": (2, 2, "N 日变化率（%）"),
    "SUM": (2, 2, "N 日求和"),
    "COUNT": (2, 2, "N 日内大于 0 的天数"),
}

# 窗口上限：太长的窗口在 2000 多条日线上毫无意义，还容易写错
MAX_WINDOW = 250

# 代号格式：usr_f_ 前缀 + 至少 1 位后缀。
# 注意后缀只需 1 位（usr_f_1 是合法自动分配值），
# 所以这里是 {1,34} 而不是照着策略那边的 {2,40} 抄。
ID_RE = re.compile(r"^usr_f_[a-z0-9_]{1,34}$")
CUSTOM_PREFIX = "usr_f_"


# ---------------------------------------------------------------- 词法

TOKEN_RE = re.compile(r"""
    (?P<num>\d+(?:\.\d+)?)
  | (?P<name>[A-Za-z_][A-Za-z_0-9]*)
  | (?P<op>[+\-*/(),])
  | (?P<ws>\s+)
""", re.VERBOSE)


class FormulaError(ValueError):
    """公式有语法或不支持的结构。"""


def tokenize(s: str) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    i = 0
    while i < len(s):
        m = TOKEN_RE.match(s, i)
        if not m:
            raise FormulaError("第 %d 个字符处有无法识别的内容：%r" % (i + 1, s[i]))
        i = m.end()
        kind = m.lastgroup
        if kind == "ws":
            continue
        out.append((kind, m.group()))
    return out


# ---------------------------------------------------------------- 语法（递归下降）
# 表达式 := 项 (('+'|'-') 项)*
# 项     := 因子 (('*'|'/') 因子)*
# 因子   := ('-'|'+')? 原子
# 原子   := 数字 | 函数 '(' 参数,... ')' | 字段 | '(' 表达式 ')'

class Parser:
    def __init__(self, tokens):
        self.t = tokens
        self.i = 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def eat(self, sym=None):
        kind, val = self.peek()
        if sym is not None and val != sym:
            raise FormulaError("期望 %r，实际是 %r" % (sym, val))
        self.i += 1
        return kind, val

    def parse(self):
        node = self.expr()
        if self.i != len(self.t):
            raise FormulaError("公式末尾有多余内容：%r" % (self.peek()[1],))
        return node

    def expr(self):
        node = self.term()
        while self.peek()[1] in ("+", "-"):
            op = self.eat()[1]
            node = ("bin", op, node, self.term())
        return node

    def term(self):
        node = self.unary()
        while self.peek()[1] in ("*", "/"):
            op = self.eat()[1]
            node = ("bin", op, node, self.unary())
        return node

    def unary(self):
        if self.peek()[1] in ("+", "-"):
            op = self.eat()[1]
            child = self.unary()
            return child if op == "+" else ("neg", child)
        return self.atom()

    def atom(self):
        kind, val = self.peek()
        if kind == "num":
            self.eat()
            return ("num", float(val))
        if val == "(":
            self.eat("(")
            node = self.expr()
            self.eat(")")
            return node
        if kind == "name":
            self.eat()
            up = val.upper()
            if up in FUNCS:
                self.eat("(")
                args = []
                if self.peek()[1] != ")":
                    args.append(self.expr())
                    while self.peek()[1] == ",":
                        self.eat(",")
                        args.append(self.expr())
                self.eat(")")
                lo, hi, _ = FUNCS[up]
                if not (lo <= len(args) <= hi):
                    raise FormulaError("%s 需要 %d~%d 个参数，实际 %d 个"
                                       % (up, lo, hi, len(args)))
                return ("call", up, args)
            if val in FIELDS:
                return ("field", val)
            raise FormulaError("不认识的名称：%s（可用字段：%s；可用函数：%s）"
                               % (val, "、".join(FIELDS), "、".join(FUNCS)))
        raise FormulaError("意外的符号：%r" % (val,))


def parse(formula: str):
    if not formula or not formula.strip():
        raise FormulaError("公式不能为空")
    return Parser(tokenize(formula)).parse()


# ---------------------------------------------------------------- 静态检查

def collect(node, out: Dict[str, set], windows: List[int]):
    """遍历 AST，收集用到的字段、函数、最大窗口，顺便做数值检查。"""
    tag = node[0]
    if tag == "num":
        return
    if tag == "field":
        out.setdefault("fields", set()).add(node[1])
        return
    if tag == "neg":
        collect(node[1], out, windows)
        return
    if tag == "bin":
        collect(node[2], out, windows)
        collect(node[3], out, windows)
        return
    if tag == "call":
        name, args = node[1], node[2]
        out.setdefault("funcs", set()).add(name)
        for a in args:
            collect(a, out, windows)
        # 第二个参数必须是正整数字面量（窗口）。允许写成表达式会让人写出
        # SMA(close, 某因子值) 这种既难懂又难排查的东西。
        if len(args) == 2:
            w = args[1]
            if w[0] != "num":
                raise FormulaError("%s 的窗口必须是数字常量" % name)
            win = int(w[1])
            if win != w[1] or win < 1:
                raise FormulaError("%s 的窗口必须是正整数，实际 %s" % (name, w[1]))
            if win > MAX_WINDOW:
                raise FormulaError("%s 的窗口最多 %d 日，实际 %d"
                                   % (name, MAX_WINDOW, win))
            windows.append(win)
        return


def analyze(formula: str) -> Dict:
    """解析并返回元信息：用到的字段、函数、所需回看长度。"""
    ast = parse(formula)
    info: Dict[str, set] = {}
    windows: List[int] = []
    collect(ast, info, windows)
    # 回看长度：最长窗口 + 嵌套带来的额外滞后（保守取窗口之和）
    lookback = sum(windows) if windows else 1
    return {
        "ast": ast,
        "fields": sorted(info.get("fields", [])),
        "funcs": sorted(info.get("funcs", [])),
        "lookback": max(1, lookback),
    }


# ---------------------------------------------------------------- 求值

def _num(x) -> Optional[float]:
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _sma(vals: Series, d: int) -> Series:
    out: Series = [None] * len(vals)
    for i in range(len(vals)):
        if i + 1 < d:
            continue
        win = vals[i - d + 1: i + 1]
        if any(v is None for v in win):
            continue
        out[i] = sum(win) / d
    return out


def _ema(vals: Series, d: int) -> Series:
    out: Series = [None] * len(vals)
    k = 2.0 / (d + 1.0)
    prev = None
    for i, v in enumerate(vals):
        if v is None:
            continue
        prev = v if prev is None else (v * k + prev * (1 - k))
        # 与内置 EMA 一致：累积满 d 个有效值后才输出
        if i + 1 >= d:
            out[i] = prev
    return out


def _std(vals: Series, d: int) -> Series:
    out: Series = [None] * len(vals)
    for i in range(len(vals)):
        if i + 1 < d:
            continue
        win = vals[i - d + 1: i + 1]
        if any(v is None for v in win):
            continue
        m = sum(win) / d
        out[i] = math.sqrt(sum((v - m) ** 2 for v in win) / d)
    return out


def _roll_extreme(vals: Series, d: int, fn) -> Series:
    out: Series = [None] * len(vals)
    for i in range(len(vals)):
        if i + 1 < d:
            continue
        win = vals[i - d + 1: i + 1]
        if any(v is None for v in win):
            continue
        out[i] = fn(win)
    return out


def _ref(vals: Series, n: int) -> Series:
    out: Series = [None] * len(vals)
    for i in range(len(vals)):
        j = i - n
        if j < 0:
            continue
        out[i] = vals[j]
    return out


def _sum(vals: Series, d: int) -> Series:
    out: Series = [None] * len(vals)
    for i in range(len(vals)):
        if i + 1 < d:
            continue
        win = vals[i - d + 1: i + 1]
        if any(v is None for v in win):
            continue
        out[i] = float(sum(win))
    return out


def _count_pos(vals: Series, d: int) -> Series:
    out: Series = [None] * len(vals)
    for i in range(len(vals)):
        if i + 1 < d:
            continue
        win = vals[i - d + 1: i + 1]
        if any(v is None for v in win):
            continue
        out[i] = float(sum(1 for v in win if v > 0))
    return out


def _field_series(bars: Sequence[Bar], name: str) -> Series:
    out: Series = []
    for b in bars:
        if name == "hl2":
            h, l = _num(b.get("high")), _num(b.get("low"))
            out.append(None if (h is None or l is None) else (h + l) / 2.0)
        elif name == "hlc3":
            h, l, c = _num(b.get("high")), _num(b.get("low")), _num(b.get("close"))
            out.append(None if None in (h, l, c) else (h + l + c) / 3.0)
        else:
            out.append(_num(b.get(name)))
    return out


def _eval(node, bars: Sequence[Bar]) -> Series:
    tag = node[0]
    n = len(bars)

    if tag == "num":
        return [node[1]] * n

    if tag == "field":
        return _field_series(bars, node[1])

    if tag == "neg":
        src = _eval(node[1], bars)
        return [None if v is None else -v for v in src]

    if tag == "bin":
        a = _eval(node[2], bars)
        b = _eval(node[3], bars)
        op = node[1]
        out: Series = []
        for x, y in zip(a, b):
            if x is None or y is None:
                out.append(None)
                continue
            if op == "+":
                out.append(x + y)
            elif op == "-":
                out.append(x - y)
            elif op == "*":
                out.append(x * y)
            else:
                # 除以 0（或极接近 0）视为无效，不要把 inf 传出去
                out.append(None if abs(y) < 1e-12 else x / y)
        return out

    if tag == "call":
        name = node[1]
        args = node[2]
        if name == "ABS":
            src = _eval(args[0], bars)
            return [None if v is None else abs(v) for v in src]
        if name == "REF":
            return _ref(_eval(args[0], bars), int(args[1][1]))
        src = _eval(args[0], bars)
        if len(args) < 2:
            raise FormulaError("%s 需要窗口参数" % name)
        d = int(args[1][1])
        if name == "SMA":
            return _sma(src, d)
        if name == "EMA":
            return _ema(src, d)
        if name == "STD":
            return _std(src, d)
        if name == "MAX":
            return _roll_extreme(src, d, max)
        if name == "MIN":
            return _roll_extreme(src, d, min)
        if name == "SUM":
            return _sum(src, d)
        if name == "COUNT":
            return _count_pos(src, d)
        if name == "DELTA":
            shifted = _ref(src, d)
            return [None if (a is None or b is None) else a - b
                    for a, b in zip(src, shifted)]
        if name == "ROC":
            shifted = _ref(src, d)
            out2: Series = []
            for a, b in zip(src, shifted):
                if a is None or b is None or abs(b) < 1e-12:
                    out2.append(None)
                else:
                    out2.append((a / b - 1.0) * 100.0)
            return out2

    raise FormulaError("无法求值的节点：%s" % (tag,))


def compute(bars: Sequence[Bar], formula: str, digits: int = 6) -> Series:
    """按公式计算整个序列。无效位置返回 None（不做任何填充）。"""
    out = _eval(parse(formula), bars)
    res: Series = []
    for v in out:
        if v is None or not math.isfinite(v):
            res.append(None)
        else:
            res.append(round(v, digits))
    return res


# ---------------------------------------------------------------- 校验

def validate_rule(rule: Dict, existing_ids: Sequence[str] = (),
                  require_id: bool = True) -> List[str]:
    """校验因子定义，返回错误列表。"""
    errs: List[str] = []
    if not isinstance(rule, dict):
        return ["配置必须是对象"]

    fid = rule.get("factor_id") or ""
    if require_id:
        if not ID_RE.match(fid):
            errs.append("因子代号须为 usr_f_ 开头的小写字母数字下划线（如 usr_f_mom3）")
        elif fid in existing_ids:
            errs.append("因子代号 %s 已存在，请换一个" % fid)

    name = (rule.get("name") or "").strip()
    if not name:
        errs.append("因子名称不能为空")
    elif len(name) > 30:
        errs.append("因子名称不要超过 30 字")

    cat = rule.get("category") or ""
    if not cat:
        errs.append("请选择一个类别")

    formula = rule.get("formula") or ""
    try:
        info = analyze(formula)
    except FormulaError as e:
        errs.append("公式有误：%s" % e)
        return errs
    if not info["fields"]:
        errs.append("公式里至少要用到一个行情字段（如 close）")
    return errs


def describe(rule: Dict) -> Dict:
    """回填元信息：类别、回看长度、用到的字段/函数。"""
    info = analyze(rule.get("formula") or "")
    return {
        "fields": info["fields"],
        "funcs": info["funcs"],
        "lookback": info["lookback"],
    }