# -*- coding: utf-8 -*-
"""策略参数化适配层。

优化引擎需要「给定一组参数 → 一个 decide 函数」的工厂，
而 Strategy 类的参数存在实例属性里。本模块提供统一的工厂函数，
把「参数 dict → decide 闭包」这层转换集中在一处。
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional

from .strategies import get_strategy

Decide = Callable[[Dict[str, Optional[float]], int], Optional[int]]


def make_decide(strategy_id: str, params: Optional[Dict] = None) -> Decide:
    """返回一个绑定到指定参数的 decide 闭包。

    参数只覆盖策略已声明的字段，其余保持默认。
    """
    strat = get_strategy(strategy_id)
    if params:
        unknown = [k for k in params if k not in strat.params]
        if unknown:
            raise ValueError("策略 %s 无参数 %s" % (strategy_id, ", ".join(unknown)))
        for k, v in params.items():
            strat.params[k] = v

    def decide(values: Dict[str, Optional[float]], state: int):
        return strat.decide(values, state)

    decide.params = dict(strat.params)      # 便于追溯
    decide.strategy_id = strategy_id
    return decide


# 各策略可用于网格扫描的参数（名称 → 候选值）
# 只挑对信号影响直接、且有经济含义的参数。
GRIDS: Dict[str, Dict[str, List]] = {
    "g01_multi_trend": {
        "entry_adx": [15.0, 20.0, 25.0, 30.0, 35.0],
        "exit_adx": [10.0, 15.0, 20.0, 25.0, 30.0],
    },
    "g01_dual_ma": {
        "entry_gap": [-0.02, -0.01, 0.0, 0.01, 0.02],
        "exit_gap": [-0.02, -0.01, 0.0, 0.01, 0.02],
    },
    "g01_macd_trend": {
        "fast": [8, 10, 12, 16],
        "slow": [20, 26, 32, 40],
    },
    "g01_boll_breakout": {
        "period": [10, 15, 20, 30],
        "nbdev": [1.5, 2.0, 2.5, 3.0],
    },
    "g01_rsi_reversal": {
        "oversold": [20.0, 25.0, 30.0, 35.0],
        "overbought": [65.0, 70.0, 75.0, 80.0],
    },
    "g01_score_composite": {
        "entry_score": [0.5, 1.0, 1.5, 2.0, 2.5],
        "exit_score": [-0.5, 0.0, 0.5, 1.0, 1.5],
    },
}

# 单参数扫描（用于折线图展示"参数敏感性曲线"）
# 覆盖全部 6 个策略，否则切到未配置的策略时曲线区会是空白
ONE_D_GRIDS: Dict[str, Dict[str, List]] = {
    "g01_multi_trend": {
        "entry_adx": [10, 15, 20, 22, 24, 26, 28, 30, 35, 40],
    },
    "g01_dual_ma": {
        # 入场门槛：均线比值需高于该值才买入
        "entry_gap": [-0.04, -0.03, -0.02, -0.01, 0.0, 0.01, 0.02],
    },
    "g01_macd_trend": {
        # 快线周期：直接影响 MACD 柱的敏感度
        "fast": [6, 8, 10, 12, 14, 16, 20],
    },
    "g01_rsi_reversal": {
        "oversold": [15, 20, 25, 28, 30, 32, 35, 40],
    },
    "g01_boll_breakout": {
        "period": [5, 10, 15, 20, 25, 30, 40, 60],
    },
    "g01_score_composite": {
        # 入场分数门槛：越高越严格，交易越少
        "entry_score": [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0],
    },
}


def default_grid(strategy_id: str) -> Dict[str, List]:
    return GRIDS.get(strategy_id, {})


def default_one_d(strategy_id: str) -> Dict[str, List]:
    return ONE_D_GRIDS.get(strategy_id, {})


def default_base_params(strategy_id: str) -> Dict:
    """策略的默认参数（不含因子窗口，因子窗口在因子侧）。"""
    return dict(get_strategy(strategy_id).params)