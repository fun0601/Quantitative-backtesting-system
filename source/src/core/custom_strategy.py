# -*- coding: utf-8 -*-
"""自定义组合策略：用 JSON 配置拼出一个可回测的策略。

设计意图
--------
内置策略是硬编码的 Python 类，加一个要改代码、重启。
本模块让用户在网页上「选因子 + 设阈值 + 选组合方式」就得到一个策略，
与内置策略完全同权：能回测、能进过程检查、能进参数优化与稳健性检验。

规则表达（条件组合）
--------------------
一条条件 = 因子 + 算子 + 阈值：

    {"factor": "G01_ma_ratio", "op": "lt", "value": 1.0}

入场 = 若干条件用 all（全部满足）/ any（任一满足）组合。
出场另给一组条件，没给就沿用入场条件的**反向**（趋势类策略的常见做法）。

为什么出场默认取反
------------------
「入场严、出场宽」是非对称设计的核心。若出场与入场完全对称，
持仓会在边界附近反复触发，交易成本吃掉全部收益。
因此出场留空时默认取反，并允许单独配置以支持非对称设计。
"""

from __future__ import annotations

import json
import os
import re
from typing import Dict, List, Optional

State = Optional[int]

# 算子：key → (中文名, 比较函数)
# 用闭包而非 eval，避免配置里塞表达式导致执行任意代码。
OPS: Dict[str, Dict] = {
    "gt": {"label": "大于", "sym": ">", "fn": lambda a, b: a > b},
    "gte": {"label": "大于等于", "sym": "≥", "fn": lambda a, b: a >= b},
    "lt": {"label": "小于", "sym": "<", "fn": lambda a, b: a < b},
    "lte": {"label": "小于等于", "sym": "≤", "fn": lambda a, b: a <= b},
}
# 反向算子：出场条件留空时用它把入场条件取反
INVERSE = {"gt": "lte", "gte": "lt", "lt": "gte", "lte": "gt"}

OP_LABELS = {k: "%s（%s）" % (v["label"], v["sym"]) for k, v in OPS.items()}

# 策略 id 只允许小写字母、数字、下划线，且必须以字母开头。
# 因为它会出现在目录名、URL 参数里。
ID_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")

# 内置策略 id 前缀为 g01_，自定义策略用 usr_ 前缀避免撞车
CUSTOM_PREFIX = "usr_"


def make_id(name: str, existing: List[str]) -> str:
    """由中文名生成一个不冲突的 id（ASCII 化不可靠，改用序号）。"""
    base = CUSTOM_PREFIX + "strat"
    i = 1
    while base + str(i) in existing:
        i += 1
    return base + str(i)


def validate_rule(rule: Dict, factor_ids: List[str],
                  require_id: bool = True) -> List[str]:
    """校验策略配置，返回错误列表（空表示通过）。

    require_id=False 用于「试算」：那时候策略还没保存、没有代号，
    只校验规则本身是否成立即可，不然用户会被一个「代号不合法」挡住，
    而他根本还没填代号。
    """
    errs: List[str] = []
    if not isinstance(rule, dict):
        return ["配置必须是对象"]

    sid = rule.get("strategy_id", "")
    if require_id:
        if not isinstance(sid, str) or not ID_RE.match(sid):
            errs.append("策略代号只能用小写字母、数字、下划线，字母开头，长度 3~41")
    elif sid:
        # 给了就顺手查一下，避免保存时才发现
        if not isinstance(sid, str) or not ID_RE.match(sid):
            errs.append("策略代号只能用小写字母、数字、下划线，字母开头，长度 3~41")
    name = (rule.get("name") or "").strip()
    if not name:
        errs.append("策略名称不能为空")
    elif len(name) > 40:
        errs.append("策略名称不要超过 40 字")

    for key, cn in (("entry", "入场"), ("exit", "出场")):
        conds = rule.get(key) or []
        if key == "entry" and not conds:
            errs.append("入场条件至少要有 1 条")
            continue
        if not isinstance(conds, list):
            errs.append("%s条件必须是数组" % cn)
            continue
        for i, c in enumerate(conds, 1):
            if not isinstance(c, dict):
                errs.append("%s第 %d 条不是有效条件" % (cn, i))
                continue
            f = c.get("factor")
            if f not in factor_ids:
                errs.append("%s第 %d 条引用了不存在的因子：%s" % (cn, i, f))
            op = c.get("op")
            if op not in OPS:
                errs.append("%s第 %d 条的算子无效：%s" % (cn, i, op))
            v = c.get("value")
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                errs.append("%s第 %d 条的阈值必须是数字" % (cn, i))

    logic = rule.get("entry_logic") or "all"
    if logic not in ("all", "any"):
        errs.append("入场组合方式只能是 all（全部满足）或 any（任一满足）")
    exit_logic = rule.get("exit_logic") or "any"
    if exit_logic not in ("all", "any"):
        errs.append("出场组合方式只能是 all 或 any")

    # 入场与出场逻辑不能完全相同且条件相同，否则永远无法离场或永远不进
    ent = rule.get("entry") or []
    ex = rule.get("exit") or []
    if ex and ent and _same_conds(ent, ex) and logic == exit_logic:
        errs.append("出场条件与入场条件完全相同，会导致进场后立刻离场")

    return errs


def _same_conds(a: List[Dict], b: List[Dict]) -> bool:
    def key(c):
        return (c.get("factor"), c.get("op"), float(c.get("value") or 0))
    try:
        return sorted(map(key, a)) == sorted(map(key, b))
    except Exception:
        return False


def _cond_ok(c: Dict, values: Dict[str, Optional[float]]) -> Optional[bool]:
    """单条条件是否成立。因子值缺失返回 None（无法判断）。"""
    v = values.get(c["factor"])
    if v is None:
        return None
    op = OPS.get(c.get("op"))
    if not op:
        return None
    try:
        return bool(op["fn"](float(v), float(c["value"])))
    except (TypeError, ValueError):
        return None


def eval_group(conds: List[Dict], logic: str,
               values: Dict[str, Optional[float]]) -> Optional[bool]:
    """评估一组条件。

    任一因子缺失时：
      · all 模式 → 无法确认全部成立，返回 None（不产生新目标，保持原状态）
      · any 模式 → 只要已评估的条件里有一条成立，就能确定成立
    """
    if not conds:
        return None
    results = [_cond_ok(c, values) for c in conds]
    if logic == "any":
        if any(r is True for r in results):
            return True
        if any(r is None for r in results):
            return None      # 还有没算出来的，不能断言全不成立
        return False
    # all
    if any(r is False for r in results):
        return False
    if any(r is None for r in results):
        return None
    return True


def cond_text(c: Dict) -> str:
    """一条条件的中文描述。"""
    op = OPS.get(c.get("op"), {})
    return "%s %s %s" % (c.get("factor_name") or c.get("factor", "?"),
                         op.get("sym", "?"), _fmtv(c.get("value")))


def _fmtv(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return ("%d" % f) if f == int(f) else ("%g" % f)


def rule_text(rule: Dict) -> str:
    """整条规则的自然语言描述，用于界面展示与 run.json 记录。"""
    def side(key, logic, default_logic):
        conds = rule.get(key) or []
        lg = rule.get(key + "_logic") or default_logic
        if not conds:
            return ""
        joiner = "、且" if lg == "all" else "、或"
        body = joiner.join(cond_text(c) for c in conds)
        return body
    ent = side("entry", "entry_logic", "all")
    ex = side("exit", "exit_logic", "any")
    txt = "入场：%s" % ent if ent else ""
    if ex:
        txt += "；出场：%s" % ex
    else:
        txt += "；出场：上述入场条件任一不再成立"
    return txt


def normalized(rule: Dict) -> Dict:
    """补全默认值，返回可直接存盘的规范配置。

    没有 strategy_id 时（试算场景）给一个临时 id，
    让 CompositeRule 能构造出来跑决策；正式保存前会重新分配。
    """
    out = {
        "strategy_id": rule.get("strategy_id") or (CUSTOM_PREFIX + "draft"),
        "name": (rule.get("name") or "").strip() or "未命名策略",
        "description": (rule.get("description") or "").strip(),
        "entry_logic": rule.get("entry_logic") or "all",
        "exit_logic": rule.get("exit_logic") or "any",
        "entry": [],
        "exit": [],
        "custom": True,
        "version": rule.get("version") or "1.0.0",
    }
    for key in ("entry", "exit"):
        for c in (rule.get(key) or []):
            out[key].append({
                "factor": c.get("factor"),
                "factor_name": c.get("factor_name") or "",
                "op": c.get("op"),
                "value": float(c.get("value")),
            })
    # 出场留空 → 默认取入场条件的反向（非对称设计的默认形态）
    had_exit = bool(out["exit"])
    if not had_exit:
        out["exit"] = [{
            "factor": c["factor"],
            "factor_name": c["factor_name"],
            "op": INVERSE.get(c["op"], "lte"),
            "value": c["value"],
        } for c in out["entry"]]
        out["exit_logic"] = "any"
        out["exit_auto"] = True
    elif rule.get("exit_auto"):
        # 已存盘的配置里 exit 是**展开后**的反向条件，
        # 重新加载时它非空，走不到上面那个分支。
        # 若不显式保留原来的 exit_auto 标记，
        # 界面就会把「自动反向」说成「用户手填的出场条件」，
        # 编辑时也不会跟着入场条件联动。
        out["exit_auto"] = True
    # 因子清单（去重保序），供回测引擎准备数据
    ids: List[str] = []
    for c in out["entry"] + out["exit"]:
        if c["factor"] not in ids:
            ids.append(c["factor"])
    out["factor_ids"] = ids

    # 兜底补因子中文名：规则可能是手工构造的（测试、脚本、老配置文件），
    # 没带 factor_name 时解释文字会显示 G01_ma_ratio 这种代码里的键，
    # 而「过程检查」页是给读者看的，不能出现裸 id。
    try:
        from .factors import FACTORS
        for c in out["entry"] + out["exit"]:
            if not c.get("factor_name"):
                f = FACTORS.get(c["factor"])
                c["factor_name"] = f.name if f else c["factor"]
    except Exception:
        pass
    return out