# -*- coding: utf-8 -*-
"""策略模块。

6 个策略，全部实现为"给定当日因子值 → 目标状态（1=持有 / 0=现金 / None=无新目标）"的纯函数。
策略不做交易，只产生目标；交易由回测引擎在下一交易日开盘执行。

设计约定
--------
- 状态只有"持有"与"现金"两种，不做空、不加杠杆。
- 返回 None 表示"数据不足或条件无法判断"，此时保持原持仓、不产生订单。
- 所有阈值在策略实例中固定，便于记录到 config.json。
"""

from __future__ import annotations

from typing import Dict, List, Optional

State = Optional[int]     # 1 持有 / 0 现金 / None 无新目标


class Strategy:
    """策略基类。"""

    strategy_id: str = ""
    name: str = ""
    version: str = "2.0.0"
    description: str = ""
    factor_ids: List[str] = []
    params: Dict[str, object] = {}

    def __init__(self):
        # 关键：每个实例持有独立的 params / factor_ids 副本。
        # 若直接用类属性，一次运行改阈值会污染所有实例（含界面展示）。
        self.params = dict(type(self).params)
        self.factor_ids = list(type(self).factor_ids)

    def decide(self, values: Dict[str, Optional[float]], prev_state: int) -> State:
        """values 为当日各因子值（可能含 None）；prev_state 为当前实际状态。

        返回 1/0 表示目标状态，None 表示无新目标。
        """
        raise NotImplementedError

    def rule_text(self) -> str:
        """人类可读的规则说明。"""
        return self.description

    def explain(self, values: Dict[str, Optional[float]], prev_state: int,
                target: State) -> str:
        """解释本次决策的依据，供界面"过程检查"使用。"""
        raise NotImplementedError

    def spec(self) -> Dict[str, object]:
        return {
            "strategy_id": self.strategy_id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "factor_ids": list(self.factor_ids),
            "params": dict(self.params),
            "rule": self.rule_text(),
        }


def _fmt(v: Optional[float], nd: int = 4) -> str:
    return "NA" if v is None else ("%.*f" % (nd, v))


class TrendResonance(Strategy):
    """B 阶段主策略：三重共振趋势跟随。"""

    strategy_id = "g01_multi_trend"
    name = "多因子趋势共振"
    description = ("均线比值、20 日动量、ADX 三者同时确认趋势才入场；"
                   "跌破均线或趋势衰竭即离场。入场严、出场宽的非对称设计。")
    factor_ids = ["G01_ma_ratio", "G01_roc_20", "G01_adx_14"]
    params = {"ma_d": 20, "roc_d": 20, "adx_n": 14,
              "entry_ma": 1.0, "entry_roc": 0.0, "entry_adx": 25.0,
              "exit_ma": 1.0, "exit_adx": 20.0}

    def decide(self, values, prev_state):
        ma = values.get("G01_ma_ratio")
        roc = values.get("G01_roc_20")
        adx = values.get("G01_adx_14")
        if ma is None or roc is None or adx is None:
            return None
        p = self.params
        if prev_state == 0:
            if ma < p["entry_ma"] and roc > p["entry_roc"] and adx > p["entry_adx"]:
                return 1
            return 0
        # 已持有：任一恶化即退出
        if ma >= p["exit_ma"] or adx < p["exit_adx"]:
            return 0
        return 1

    def explain(self, values, prev_state, target):
        ma = values.get("G01_ma_ratio")
        roc = values.get("G01_roc_20")
        adx = values.get("G01_adx_14")
        if ma is None or roc is None or adx is None:
            miss = [k for k, v in (("均线比值", ma), ("ROC", roc), ("ADX", adx)) if v is None]
            return "因子 %s 为空（历史不足窗口），不产生新目标，保持原持仓。" % "、".join(miss)
        p = self.params
        if target == 1 and prev_state == 0:
            return ("三重确认成立：均线比值 %.4f < %.1f（价在均线之上）、"
                    "ROC %+.2f%% > %.1f（动量为正）、ADX %.2f > %.1f（趋势够强）→ 转入持有。"
                    % (ma, p["entry_ma"], roc, p["entry_roc"], adx, p["entry_adx"]))
        if target == 0 and prev_state == 1:
            reasons = []
            if ma >= p["exit_ma"]:
                reasons.append("均线比值 %.4f ≥ %.1f（跌破均线）" % (ma, p["exit_ma"]))
            if adx < p["exit_adx"]:
                reasons.append("ADX %.2f < %.1f（趋势衰竭）" % (adx, p["exit_adx"]))
            return "触发退出：%s → 转为现金。" % "；".join(reasons)
        if target == 1:
            return ("继续持有：均线比值 %.4f < %.1f、ADX %.2f ≥ %.1f，"
                    "两项退出条件均未触发。" % (ma, p["exit_ma"], adx, p["exit_adx"]))
        return ("保持现金：入场条件未同时满足（均线比值 %.4f、ROC %+.2f%%、ADX %.2f）。"
                % (ma, roc, adx))


class DualMa(Strategy):
    """快慢均线交叉。"""

    strategy_id = "g01_dual_ma"
    name = "双均线交叉"
    description = ("快均线比值与慢均线比值的相对位置判断趋势方向。"
                   "快线在慢线之上且价格在慢均线之上时持有，反之离场。")
    factor_ids = ["G01_ma_ratio", "G01_ema_ratio"]
    params = {"fast_ema_d": 20, "slow_ma_d": 20, "entry_gap": 0.0, "exit_gap": 0.0}

    def decide(self, values, prev_state):
        ema_r = values.get("G01_ema_ratio")
        ma_r = values.get("G01_ma_ratio")
        if ema_r is None or ma_r is None:
            return None
        p = self.params
        # 两个比值都 < 1 表示价在两条均线之上；EMA 比值更小说明快线更贴近价格（趋势更陡）
        spread = ma_r - ema_r
        if prev_state == 0:
            return 1 if (ema_r < 1.0 and ma_r < 1.0 and spread > p["entry_gap"]) else 0
        return 1 if (ema_r < 1.0 and spread > p["exit_gap"]) else 0

    def explain(self, values, prev_state, target):
        ema_r = values.get("G01_ema_ratio")
        ma_r = values.get("G01_ma_ratio")
        if ema_r is None or ma_r is None:
            return "均线比值数据不足，不产生新目标。"
        spread = ma_r - ema_r
        if target == 1 and prev_state == 0:
            return ("快线更贴近价格：EMA 比值 %.4f < 1、MA 比值 %.4f < 1，"
                    "且 spread %.4f > 0 → 转入持有。" % (ema_r, ma_r, spread))
        if target == 0 and prev_state == 1:
            return ("EMA 比值 %.4f 或 spread %.4f 不再满足持有条件 → 转为现金。"
                    % (ema_r, spread))
        if target == 1:
            return "继续持有：EMA 比值 %.4f < 1 且 spread %.4f > 0。" % (ema_r, spread)
        return "保持现金：两条均线比值未同时低于 1（EMA %.4f、MA %.4f）。" % (ema_r, ma_r)


class MacdTrend(Strategy):
    """MACD 柱方向。"""

    strategy_id = "g01_macd_trend"
    name = "MACD 柱趋势"
    description = "MACD 柱由负转正时持有，由正转负时离场。用柱的方向判断动量拐点。"
    factor_ids = ["G01_macd_hist"]
    params = {"fast": 12, "slow": 26, "signal": 9}

    def decide(self, values, prev_state):
        h = values.get("G01_macd_hist")
        if h is None:
            return None
        return 1 if h > 0 else 0

    def explain(self, values, prev_state, target):
        h = values.get("G01_macd_hist")
        if h is None:
            return "MACD 柱为空（不足 34 条历史），不产生新目标。"
        if target == 1:
            return "MACD 柱 %.4f > 0（快线在慢线之上，动量向上）→ 持有。" % h
        return "MACD 柱 %.4f ≤ 0（快线跌破慢线，动量转弱）→ 现金。" % h


class BollingerBreakout(Strategy):
    """布林带突破。"""

    strategy_id = "g01_boll_breakout"
    name = "布林带突破"
    description = ("收盘价突破布林带上轨时持有（趋势启动），跌回中轨下方时离场。"
                   "带宽过窄（挤压）时不做判断，避免震荡市假突破。")
    factor_ids = ["G01_bb_width"]
    params = {"period": 20, "nbdev": 2.0, "min_width": 0.02}

    def decide(self, values, prev_state):
        w = values.get("G01_bb_width")
        close = values.get("close")
        upper = values.get("bb_upper")
        middle = values.get("bb_middle")
        if None in (w, close, upper, middle):
            return None
        if w < self.params["min_width"]:
            return prev_state          # 带宽过窄，维持现状
        if prev_state == 0:
            return 1 if close > upper else 0
        return 1 if close >= middle else 0

    def explain(self, values, prev_state, target):
        w = values.get("G01_bb_width")
        close = values.get("close")
        upper = values.get("bb_upper")
        middle = values.get("bb_middle")
        if None in (w, close, upper, middle):
            return "布林带数据不足，不产生新目标。"
        if w < self.params["min_width"]:
            return ("带宽 %.4f < %.4f，处于挤压状态，不做判断，维持原持仓。"
                    % (w, self.params["min_width"]))
        if target == 1 and prev_state == 0:
            return ("收盘 %.3f 突破上轨 %.3f（带宽 %.4f）→ 转入持有。"
                    % (close, upper, w))
        if target == 0 and prev_state == 1:
            return "收盘 %.3f 跌回中轨 %.3f 下方 → 转为现金。" % (close, middle)
        if target == 1:
            return "继续持有：收盘 %.3f 仍在中轨 %.3f 之上。" % (close, middle)
        return "保持现金：收盘 %.3f 未突破上轨 %.3f。" % (close, upper)


class RsiReversal(Strategy):
    """RSI 超卖反转（逆势）。"""

    strategy_id = "g01_rsi_reversal"
    name = "RSI 超卖反转"
    description = ("与趋势类策略相反：RSI 从超卖区回升时买入，进入超买区时卖出。"
                   "用于验证'逆势'思路在同一标的上的表现差异。")
    factor_ids = ["G01_rsi_14"]
    params = {"n": 14, "oversold": 30.0, "overbought": 70.0}

    def decide(self, values, prev_state):
        rsi = values.get("G01_rsi_14")
        rsi_prev = values.get("rsi_prev")
        if rsi is None or rsi_prev is None:
            return None
        p = self.params
        if prev_state == 0:
            # 从超卖区向上穿过 30
            return 1 if (rsi_prev <= p["oversold"] and rsi > p["oversold"]) else 0
        return 1 if rsi < p["overbought"] else 0

    def explain(self, values, prev_state, target):
        rsi = values.get("G01_rsi_14")
        rsi_prev = values.get("rsi_prev")
        if rsi is None or rsi_prev is None:
            return "RSI 数据不足，不产生新目标。"
        p = self.params
        if target == 1 and prev_state == 0:
            return ("RSI 由 %.2f 回升至 %.2f，向上突破超卖线 %.0f → 转入持有。"
                    % (rsi_prev, rsi, p["oversold"]))
        if target == 0 and prev_state == 1:
            return ("RSI %.2f ≥ 超买线 %.0f → 转为现金。" % (rsi, p["overbought"]))
        if target == 1:
            return "继续持有：RSI %.2f 尚未进入超买区。" % rsi
        return "保持现金：RSI %.2f 未从超卖区回升（前值 %.2f）。" % (rsi, rsi_prev)


class MultiFactorScore(Strategy):
    """多因子打分（合成信号）。"""

    strategy_id = "g01_score_composite"
    name = "多因子打分合成"
    description = ("把 5 个不同维度的因子各自转成 -1/0/+1 的方向分（趋势、动量、"
                   "波动、量能、位置），加权求和。总分超过阈值持有，低于阈值离场。"
                   "与'共振'策略不同，这里允许部分因子反对，只要总分够高。")
    factor_ids = ["G01_ma_ratio", "G01_roc_20", "G01_bb_width",
                  "G01_vma_ratio", "G01_max_ratio"]
    params = {"w_trend": 1.0, "w_momentum": 1.0, "w_vol": 0.5,
              "w_volume": 0.5, "w_position": 0.5,
              "entry_score": 1.5, "exit_score": 0.5}

    def _score(self, values) -> Optional[Dict[str, float]]:
        ma = values.get("G01_ma_ratio")
        roc = values.get("G01_roc_20")
        vma = values.get("G01_vma_ratio")
        mx = values.get("G01_max_ratio")
        bw = values.get("G01_bb_width")
        if None in (ma, roc, vma, mx, bw):
            return None
        p = self.params
        parts = {
            "trend": p["w_trend"] * (1.0 if ma < 1.0 else -1.0),
            "momentum": p["w_momentum"] * (1.0 if roc > 0 else -1.0),
            "vol": p["w_vol"] * (1.0 if bw < 0.10 else -1.0),
            "volume": p["w_volume"] * (1.0 if vma < 1.0 else -1.0),
            "position": p["w_position"] * (1.0 if mx < 1.0 else -1.0),
        }
        return parts

    def decide(self, values, prev_state):
        parts = self._score(values)
        if parts is None:
            return None
        total = sum(parts.values())
        p = self.params
        if prev_state == 0:
            return 1 if total >= p["entry_score"] else 0
        return 1 if total > p["exit_score"] else 0

    def explain(self, values, prev_state, target):
        parts = self._score(values)
        if parts is None:
            return "五因子中至少一项为空，无法打分，不产生新目标。"
        total = sum(parts.values())
        detail = "、".join("%s %+.1f" % (k, v) for k, v in parts.items())
        return ("各维度得分：%s，合计 %+.2f；阈值 入场≥%.1f / 持仓>%.1f → %s。"
                % (detail, total, self.params["entry_score"],
                   self.params["exit_score"],
                   "持有" if target == 1 else "现金"))


class CompositeRule(Strategy):
    """由 JSON 配置生成的组合策略（用户在网页上拼出来的）。

    不写死在代码里，而是运行时把 rule dict 解析成 decide/explain。
    与内置策略完全同权：回测、优化、稳健性、逐日检查都走同一套接口。

    注意：这里刻意**不实现** decide 的复杂分支逻辑，
    只做「评估条件组 → 给目标状态」，保证行为可预测、可解释。
    """

    def __init__(self, rule: Dict):
        from . import custom_strategy as cs
        n = cs.normalized(rule)
        self.rule = n
        self.strategy_id = n["strategy_id"]
        self.name = n["name"]
        self.version = n.get("version") or "1.0.0"
        self.factor_ids = list(n["factor_ids"])
        self.entry = n["entry"]
        self.exit = n["exit"]
        self.entry_logic = n["entry_logic"]
        self.exit_logic = n["exit_logic"]
        self.exit_auto = bool(n.get("exit_auto"))
        # 组合策略没有可调阈值参数：阈值本身就是规则的一部分。
        # 保持空 dict，让参数优化页明确显示「该策略未定义可优化参数」。
        self.params = {}
        self.description = n.get("description") or cs.rule_text(n)

    def rule_text(self) -> str:
        from . import custom_strategy as cs
        return cs.rule_text(self.rule)

    def decide(self, values, prev_state):
        from . import custom_strategy as cs
        if prev_state == 0:
            ok = cs.eval_group(self.entry, self.entry_logic, values)
            # 无法判断 → 不产生新目标（None），保持原状态
            return None if ok is None else (1 if ok else 0)
        ok = cs.eval_group(self.exit, self.exit_logic, values)
        if ok is None:
            return None
        # 出场条件成立 → 转现金；不成立 → 继续持有
        return 0 if ok else 1

    def explain(self, values, prev_state, target):
        from . import custom_strategy as cs
        which = self.entry if prev_state == 0 else self.exit
        logic = self.entry_logic if prev_state == 0 else self.exit_logic
        side = "入场" if prev_state == 0 else "出场"

        # 逐条列出各条件当前是否成立，这是读者最想看的信息
        lines = []
        for c in which:
            v = values.get(c["factor"])
            ok = cs._cond_ok(c, values)
            mark = "✓" if ok is True else ("✗" if ok is False else "?")
            # 保留 4 位有效小数，%g 会把 0.9810 印成 0.981 甚至 0.98，
            # 阈值就卡在这一位时读者会以为「明明没到却触发了」
            vtxt = "NA" if v is None else "%.4f" % float(v)
            lines.append("%s %s（当前 %s）" % (mark, cs.cond_text(c), vtxt))
        detail = "；".join(lines)
        joiner = "全部满足" if logic == "all" else "任一满足"

        if target is None:
            return "%s条件中有因子取不到值，无法判断，保持原状态。%s" % (side, detail)
        if prev_state == 0:
            if target == 1:
                return "入场条件成立（%s）：%s → 转入持有。" % (joiner, detail)
            return "入场条件未成立（需%s）：%s → 保持现金。" % (joiner, detail)
        if target == 0:
            why = "（由入场条件自动反向得出）" if self.exit_auto else ""
            return "出场条件成立（%s）%s：%s → 转为现金。" % (joiner, why, detail)
        return "出场条件未成立：%s → 继续持有。" % detail

    def spec(self) -> Dict[str, object]:
        """在基类 spec 上补充「这是自定义策略」及其规则明细。

        前端要据此显示「自定义」徽标、并提供编辑入口，
        因此必须把原始规则原样带出去（否则编辑时得重新拼）。
        """
        base = super().spec()
        base["custom"] = True
        base["rule"] = self.rule_text()
        base["entry_logic"] = self.entry_logic
        base["exit_logic"] = self.exit_logic
        base["exit_auto"] = self.exit_auto
        base["entry"] = [dict(c) for c in self.entry]
        base["exit"] = [dict(c) for c in self.exit]
        return base


STRATEGY_CLASSES = [
    TrendResonance, DualMa, MacdTrend,
    BollingerBreakout, RsiReversal, MultiFactorScore,
]

BUILTIN_STRATEGIES: Dict[str, Strategy] = {c.strategy_id: c() for c in STRATEGY_CLASSES}

# 内置策略 + 用户自定义策略（由 config/strategies.json 生成）。
# 分开保存是为了：catalog 时能标出「哪条是内置、哪条是自己加的」，
# 删除时也只允许删自定义的。
STRATEGIES: Dict[str, Strategy] = dict(BUILTIN_STRATEGIES)


def get_strategy(strategy_id: str) -> Strategy:
    """返回策略实例的**深拷贝**。

    每次调用都给独立副本，避免一次运行里改参数（如 ADX 阈值）
    污染后续调用或界面展示。
    """
    if strategy_id not in STRATEGIES:
        raise KeyError("未知策略：%s（可选：%s）"
                       % (strategy_id, ", ".join(STRATEGIES)))
    from copy import deepcopy
    return deepcopy(STRATEGIES[strategy_id])


def catalog() -> List[Dict[str, object]]:
    return [s.spec() for s in STRATEGIES.values()]


def is_builtin(strategy_id: str) -> bool:
    return strategy_id in BUILTIN_STRATEGIES


def register(strategy: Strategy) -> None:
    """注册（或覆盖）一个策略实例。"""
    STRATEGIES[strategy.strategy_id] = strategy


def unregister(strategy_id: str) -> bool:
    """注销一个**自定义**策略。内置策略不可注销。"""
    if strategy_id in BUILTIN_STRATEGIES:
        return False
    return STRATEGIES.pop(strategy_id, None) is not None


def load_custom() -> List[str]:
    """把 config/strategies.json 里的自定义策略装进注册表。

    幂等：重复调用不会产生重复项（按 id 覆盖）。
    返回成功装载的 id 列表；单条配置有问题就跳过它并继续，
    不能让一条坏配置导致整个应用起不来。
    """
    from . import strategy_store

    ok: List[str] = []
    for raw in strategy_store.load_all():
        try:
            strat = CompositeRule(raw)
        except Exception:
            continue
        if strat.strategy_id in BUILTIN_STRATEGIES:
            # 不允许自定义策略顶掉内置 id
            continue
        register(strat)
        ok.append(strat.strategy_id)
    return ok


def custom_ids() -> List[str]:
    """当前注册表中的自定义策略 id（按注册顺序）。"""
    return [k for k in STRATEGIES if k not in BUILTIN_STRATEGIES]