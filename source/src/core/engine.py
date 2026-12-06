# -*- coding: utf-8 -*-
"""回测引擎。

核心约定（严格对齐 B 阶段 json 的声明）
------------------------------------
- 时序：T 日 15:05 收盘后出信号；T+1 个样本交易日 09:30 按开盘价成交。
- 滑点：计入成交价，买价 = open×(1+s)，卖价 = open×(1-s)，不重复扣费。
- 手续费：成交金额 × commission_rate，单笔不低于 minimum_commission。
- 买入份数：floor(可用现金 / (含滑点单价 × (1+费率)))，并校验含费总额不超现金。
- 状态：只有现金(0)与持有(1)；只在状态改变时交易，状态不变不调仓。
- 不足窗口：因子为空 → 无新目标 → 不交易。
- 净值：nav = 当日权益 / 评价起点交易前权益；初始 nav=1 参与回撤计算。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import datetime
from typing import Dict, List, Optional, Sequence

from .factors import compute_all, get_factor
from .strategies import Strategy, get_strategy


# ---------------------------------------------------------------- 账户

class Account:
    """现金 + 单标的持仓账户。"""

    def __init__(self, initial_cash: float, initial_quantity: int = 0,
                 commission_rate: float = 0.0003,
                 minimum_commission: float = 5.0,
                 slippage_rate: float = 0.0005):
        self.cash = float(initial_cash)
        self.quantity = int(initial_quantity)
        self.commission_rate = float(commission_rate)
        self.minimum_commission = float(minimum_commission)
        self.slippage_rate = float(slippage_rate)
        self.total_cost = 0.0          # 累计手续费 + 滑点成本
        self.total_commission = 0.0
        self.total_slippage = 0.0
        self.trade_count = 0

    # ---- 费用
    def _commission(self, amount: float) -> float:
        fee = amount * self.commission_rate
        return max(fee, self.minimum_commission)

    def max_affordable(self, price: float) -> int:
        """按扣费后可负担的最大整数份数求解（含滑点与手续费）。"""
        buy_price = price * (1 + self.slippage_rate)
        if buy_price <= 0:
            return 0
        # 先按不含费估算，再逐步校验，避免浮点边界误差
        q = int(self.cash / (buy_price * (1 + self.commission_rate)))
        while q > 0:
            amount = q * buy_price
            if amount + self._commission(amount) <= self.cash:
                break
            q -= 1
        return max(q, 0)

    # ---- 交易
    def buy(self, price: float, quantity: int) -> Optional[Dict[str, object]]:
        if quantity <= 0:
            return None
        fill = price * (1 + self.slippage_rate)
        amount = quantity * fill
        fee = self._commission(amount)
        if amount + fee > self.cash + 1e-9:
            return None
        self.cash -= (amount + fee)
        self.quantity += quantity
        self.total_commission += fee
        self.total_slippage += quantity * (fill - price)
        self.total_cost += fee + quantity * (fill - price)
        self.trade_count += 1
        return {"action": "buy", "quantity": quantity, "fill_price": fill,
                "amount": amount, "fee": fee}

    def sell(self, price: float, quantity: int) -> Optional[Dict[str, object]]:
        if quantity <= 0 or quantity > self.quantity:
            return None
        fill = price * (1 - self.slippage_rate)
        amount = quantity * fill
        fee = self._commission(amount)
        self.cash += (amount - fee)
        self.quantity -= quantity
        self.total_commission += fee
        self.total_slippage += quantity * (price - fill)
        self.total_cost += fee + quantity * (price - fill)
        self.trade_count += 1
        return {"action": "sell", "quantity": quantity, "fill_price": fill,
                "amount": amount, "fee": fee}

    def equity(self, close: float) -> float:
        return self.cash + self.quantity * close


# ---------------------------------------------------------------- 指标

def compute_metrics(equity: List[Optional[float]], trades: List[Dict],
                    total_cost: float, dates: List[str],
                    periods_per_year: int = 252) -> Dict[str, object]:
    """计算共同指标。equity 为每交易日收盘权益（评价区间内）。"""
    vals = [e for e in equity if e is not None]
    if len(vals) < 2:
        return {k: "NA" for k in (
            "cum_return", "annual_return", "annual_vol", "max_drawdown",
            "turnover", "trade_count", "total_cost", "sharpe", "calmar",
            "final_nav", "days", "win_rate")}

    base = vals[0]
    navs = [v / base for v in vals]
    final_nav = navs[-1]
    cum_return = final_nav - 1.0

    n = len(navs)
    years = n / periods_per_year
    if years > 0 and final_nav > 0:
        annual_return = final_nav ** (1.0 / years) - 1.0
    else:
        annual_return = "NA"

    rets = [navs[i] / navs[i - 1] - 1.0 for i in range(1, n)]
    mean = sum(rets) / len(rets) if rets else 0.0
    if len(rets) > 1:
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        sd = math.sqrt(var)
    else:
        sd = 0.0
    annual_vol = sd * math.sqrt(periods_per_year)
    sharpe = (mean * periods_per_year) / annual_vol if annual_vol > 0 else "NA"

    # 最大回撤（含初始 nav=1 作为峰值起点）
    peak = navs[0]
    mdd = 0.0
    for v in navs:
        peak = max(peak, v)
        dd = v / peak - 1.0
        mdd = min(mdd, dd)

    calmar = (annual_return / abs(mdd)) if (mdd < 0 and annual_return != "NA") else "NA"

    # 换手：成交金额之和 / 平均权益 / 2（双边口径）
    avg_equity = sum(vals) / len(vals)
    traded = sum(t.get("amount", 0.0) for t in trades)
    turnover = (traded / avg_equity / 2.0) if avg_equity > 0 else 0.0

    # 胜率：按完整买卖回合
    win_rate = _round_trip_win_rate(trades)

    return {
        "cum_return": cum_return,
        "annual_return": annual_return,
        "annual_vol": annual_vol,
        "max_drawdown": mdd,
        "turnover": turnover,
        "trade_count": len(trades),
        "total_cost": total_cost,
        "sharpe": sharpe,
        "calmar": calmar,
        "final_nav": final_nav,
        "days": n,
        "win_rate": win_rate,
    }


def _round_trip_win_rate(trades: List[Dict]) -> object:
    """按买入-卖出配对的收益率计算胜率。"""
    open_buy = None
    results = []
    for t in trades:
        if t["action"] == "buy":
            open_buy = t
        elif t["action"] == "sell" and open_buy is not None:
            buy_amt = open_buy.get("amount", 0.0) + open_buy.get("fee", 0.0)
            sell_amt = t.get("amount", 0.0) - t.get("fee", 0.0)
            if buy_amt > 0:
                results.append(sell_amt / buy_amt - 1.0)
            open_buy = None
    if not results:
        return "NA"
    return sum(1 for r in results if r > 0) / len(results)


# ---------------------------------------------------------------- 回测主循环

def run_backtest(bars: Sequence[Dict], factor_ids: Sequence[str],
                 strategy: Strategy,
                 initial_cash: float = 100000.0,
                 initial_quantity: int = 0,
                 commission_rate: float = 0.0003,
                 minimum_commission: float = 5.0,
                 slippage_rate: float = 0.0005,
                 eval_start: Optional[str] = None,
                 eval_end: Optional[str] = None,
                 series_id: str = "main",
                 extra_factor_values: Optional[Dict[str, List]] = None,
                 factor_param_overrides: Optional[Dict[str, Dict]] = None
                 ) -> Dict[str, object]:
    """运行单个序列（主策略或基准）。

    返回 dict，含 equity / positions / trades / signals 明细与 metrics。

    说明：bars 应已包含预热期数据；eval_start 为评价起点（首个计入净值的日子）。
    """
    dates = [b["date"] for b in bars]
    close = [float(b["close"]) for b in bars]
    openp = [float(b["open"]) for b in bars]

    # 因子计算（全程计算，含预热）
    # 应用因子参数覆盖：深拷贝因子实例，避免污染全局注册表
    if factor_param_overrides:
        from copy import deepcopy
        fv = {}
        for fid in factor_ids:
            f = deepcopy(get_factor(fid))
            if fid in factor_param_overrides:
                f.params.update(factor_param_overrides[fid])
            fv[fid] = f.compute(bars)
    else:
        fv = compute_all(bars, factor_ids)

    # 派生序列：某些策略需要因子的中间量（如布林带三轨、ADX 的 ±DI）
    from copy import deepcopy
    for fid in factor_ids:
        if fid not in ("G01_bb_width", "G01_adx_14"):
            continue
        f = deepcopy(get_factor(fid))
        if factor_param_overrides and fid in factor_param_overrides:
            f.params.update(factor_param_overrides[fid])
        multi = f.compute_multi(bars)
        if fid == "G01_bb_width":
            fv["bb_upper"] = multi["upper"]
            fv["bb_middle"] = multi["middle"]
            fv["bb_lower"] = multi["lower"]
        else:
            fv["adx_plus_di"] = multi["plus_di"]
            fv["adx_minus_di"] = multi["minus_di"]

    if extra_factor_values:
        for k, v in extra_factor_values.items():
            fv[k] = v

    account = Account(initial_cash, initial_quantity,
                      commission_rate, minimum_commission, slippage_rate)

    pending: Optional[Dict[str, object]] = None   # 待下一开盘执行的订单
    state = 1 if initial_quantity > 0 else 0
    equity_rows: List[Dict[str, object]] = []
    trade_rows: List[Dict[str, object]] = []
    signal_rows: List[Dict[str, object]] = []
    position_rows: List[Dict[str, object]] = []

    # 评价区间起点之前的权益，作为 nav 基准
    base_equity: Optional[float] = None

    for i, d in enumerate(dates):
        # ---------- 1) 开盘：执行昨日遗留订单
        if pending is not None:
            px = openp[i]
            if pending["target"] == 1 and pending["from"] == 0:
                qty = account.max_affordable(px)
                res = account.buy(px, qty)
                if res:
                    state = 1
                    trade_rows.append({
                        "series_id": series_id, "date": d, "time": "09:30:00",
                        "action": "buy", "quantity": res["quantity"],
                        "fill_price": res["fill_price"],
                        "amount": res["amount"], "fee": res["fee"],
                        "cash_after": account.cash,
                        "quantity_after": account.quantity,
                        "signal_date": pending["signal_date"],
                        "decision": pending["explain"],
                    })
                else:
                    trade_rows.append({
                        "series_id": series_id, "date": d, "time": "09:30:00",
                        "action": "unfilled", "quantity": 0, "fill_price": px,
                        "amount": 0.0, "fee": 0.0,
                        "cash_after": account.cash,
                        "quantity_after": account.quantity,
                        "signal_date": pending["signal_date"],
                        "decision": "资金不足以买入 1 份，取消订单",
                    })
            elif pending["target"] == 0 and pending["from"] == 1:
                res = account.sell(px, account.quantity)
                if res:
                    state = 0
                    trade_rows.append({
                        "series_id": series_id, "date": d, "time": "09:30:00",
                        "action": "sell", "quantity": res["quantity"],
                        "fill_price": res["fill_price"],
                        "amount": res["amount"], "fee": res["fee"],
                        "cash_after": account.cash,
                        "quantity_after": account.quantity,
                        "signal_date": pending["signal_date"],
                        "decision": pending["explain"],
                    })
            pending = None

        # ---------- 2) 收盘：记录当日状态
        eq = account.equity(close[i])
        in_eval = True
        if eval_start and d < eval_start:
            in_eval = False
        if eval_end and d > eval_end:
            in_eval = False

        if in_eval and base_equity is None:
            base_equity = eq

        if in_eval:
            equity_rows.append({
                "series_id": series_id, "date": d, "equity": eq,
                "cash": account.cash, "quantity": account.quantity,
                "close": close[i],
                "nav": (eq / base_equity) if base_equity else 1.0,
                "position_value": account.quantity * close[i],
            })
            position_rows.append({
                "series_id": series_id, "date": d,
                "quantity": account.quantity, "cash": account.cash,
                "close": close[i], "market_value": account.quantity * close[i],
                "equity": eq, "state": state,
            })

        # ---------- 3) 收盘后出信号（仅在评价区间内产生订单）
        cur_values = {k: (v[i] if i < len(v) else None) for k, v in fv.items()}
        cur_values["close"] = close[i]
        if i > 0:
            for k in list(fv.keys()):
                prev = fv[k][i - 1] if i - 1 < len(fv[k]) else None
                cur_values[k + "_prev"] = prev
                if k == "G01_rsi_14":
                    cur_values["rsi_prev"] = prev

        target = strategy.decide(cur_values, state)
        explain = strategy.explain(cur_values, state, target if target is not None else state)

        if in_eval:
            signal_rows.append({
                "series_id": series_id, "date": d,
                "factor_value": json.dumps(
                    {k: (round(v, 6) if isinstance(v, (int, float)) else None)
                     for k, v in cur_values.items()
                     if k in factor_ids or k in ("close",)},
                    ensure_ascii=False),
                "state_before": state,
                "target": "NA" if target is None else target,
                "signal": ("无新目标" if target is None
                           else ("持有" if target == 1 else "现金")),
                "reason": explain,
            })

        # 生成订单：仅当目标与现状不同
        if in_eval and target is not None and target != state:
            if i + 1 < len(dates):
                pending = {"target": target, "from": state,
                           "signal_date": d, "explain": explain}

    # 期末估值
    final_eq = account.equity(close[-1])
    equities = [r["equity"] for r in equity_rows]
    metrics = compute_metrics(equities, trade_rows, account.total_cost, dates)
    metrics["series_id"] = series_id
    metrics["final_equity"] = final_eq
    metrics["final_cash"] = account.cash
    metrics["final_quantity"] = account.quantity
    metrics["total_commission"] = account.total_commission
    metrics["total_slippage"] = account.total_slippage

    return {
        "series_id": series_id,
        "equity": equity_rows,
        "positions": position_rows,
        "trades": trade_rows,
        "signals": signal_rows,
        "metrics": metrics,
        "account": account,
    }


def run_buy_and_hold(bars: Sequence[Dict], eval_start: str, eval_end: str,
                     initial_cash: float = 100000.0,
                     commission_rate: float = 0.0003,
                     minimum_commission: float = 5.0,
                     slippage_rate: float = 0.0005,
                     series_id: str = "benchmark") -> Dict[str, object]:
    """买入持有基准：共同起点首个可成交开盘买入，此后一直持有，期末不强制卖出。

    首次资金不足则逐日开盘重试（与 B 的 baseline 声明一致）。
    """
    dates = [b["date"] for b in bars]
    openp = [float(b["open"]) for b in bars]
    close = [float(b["close"]) for b in bars]

    account = Account(initial_cash, 0, commission_rate,
                      minimum_commission, slippage_rate)
    bought = False
    equity_rows, trade_rows, position_rows = [], [], []
    base_equity = None

    for i, d in enumerate(dates):
        if not bought and d >= eval_start:
            qty = account.max_affordable(openp[i])
            res = account.buy(openp[i], qty)
            if res:
                bought = True
                trade_rows.append({
                    "series_id": series_id, "date": d, "time": "09:30:00",
                    "action": "buy", "quantity": res["quantity"],
                    "fill_price": res["fill_price"], "amount": res["amount"],
                    "fee": res["fee"], "cash_after": account.cash,
                    "quantity_after": account.quantity,
                    "signal_date": d,
                    "decision": "基准：首个可成交开盘买入后一直持有",
                })

        in_eval = eval_start <= d <= eval_end
        if not in_eval:
            continue
        eq = account.equity(close[i])
        if base_equity is None:
            base_equity = eq
        equity_rows.append({
            "series_id": series_id, "date": d, "equity": eq,
            "cash": account.cash, "quantity": account.quantity,
            "close": close[i],
            "nav": eq / base_equity if base_equity else 1.0,
            "position_value": account.quantity * close[i],
        })
        position_rows.append({
            "series_id": series_id, "date": d,
            "quantity": account.quantity, "cash": account.cash,
            "close": close[i], "market_value": account.quantity * close[i],
            "equity": eq, "state": 1 if account.quantity > 0 else 0,
        })

    equities = [r["equity"] for r in equity_rows]
    metrics = compute_metrics(equities, trade_rows, account.total_cost, dates)
    metrics["series_id"] = series_id
    metrics["final_equity"] = account.equity(close[-1])
    metrics["final_cash"] = account.cash
    metrics["final_quantity"] = account.quantity
    metrics["total_commission"] = account.total_commission
    metrics["total_slippage"] = account.total_slippage

    return {
        "series_id": series_id,
        "equity": equity_rows,
        "positions": position_rows,
        "trades": trade_rows,
        "signals": [],
        "metrics": metrics,
        "account": account,
    }