# -*- coding: utf-8 -*-
"""参数优化与稳健性检验。

包含四类分析：
1. 网格扫描（Grid Search）——遍历参数组合，产出二维热力图数据
2. Walk-forward 滚动优化——训练期选参、测试期验证，拼接完全样本外净值
3. 蒙特卡洛重采样——打乱交易序列顺序，检验结果是否依赖特定顺序
4. 市场状态分段——按区间切分，看策略在不同行情下的表现

设计原则
--------
- 所有函数只依赖 engine 与 factors，不碰文件系统，便于被 Web 与脚本共用。
- 因子值只算一次并在参数扫描中复用（因子计算与策略阈值解耦），
  这是扫描能做到 400 组 / 8 秒的关键。
"""

from __future__ import annotations

import math
import random
from typing import Dict, List, Optional, Sequence, Tuple

from .engine import Account, compute_metrics
from .factors import compute_all, get_factor, max_lookback


# ---------------------------------------------------------------- 派生序列
def enrich_factor_values(bars: Sequence[Dict],
                         factor_ids: Sequence[str]) -> Dict[str, List]:
    """计算因子值，并补齐策略 decide() 需要的派生序列。

    为什么需要这一步：
      有些策略的 decide() 不只读因子值本身，还要读因子的中间量——
      布林带要三轨（upper/middle/lower），ADX 要 ±DI，RSI 要前一日值。
      主引擎 engine.run_backtest 里有这段补齐逻辑，
      而优化用的 fast_backtest 只接收纯因子值，导致这些策略在参数
      扫描时永远拿不到必需字段、decide 恒返回 None、全场零交易。
      表现为：热力图 16 个格子全空、最优夏普为 'NA'。

    本函数把 engine 的补齐逻辑抽出来复用，保证两条路径行为一致。
    """
    from copy import deepcopy

    fv = compute_all(bars, factor_ids)
    for fid in factor_ids:
        if fid not in ("G01_bb_width", "G01_adx_14"):
            continue
        f = deepcopy(get_factor(fid))
        multi = f.compute_multi(bars)
        if fid == "G01_bb_width":
            fv["bb_upper"] = multi["upper"]
            fv["bb_middle"] = multi["middle"]
            fv["bb_lower"] = multi["lower"]
        else:
            fv["adx_plus_di"] = multi["plus_di"]
            fv["adx_minus_di"] = multi["minus_di"]
    return fv


# ---------------------------------------------------------------- 快速回测

def fast_backtest(bars: Sequence[Dict], factor_values: Dict[str, List],
                  decide, initial_cash: float = 100000.0,
                  commission_rate: float = 0.0003,
                  minimum_commission: float = 5.0,
                  slippage_rate: float = 0.0005,
                  eval_start: Optional[str] = None,
                  eval_end: Optional[str] = None) -> Dict[str, object]:
    """极简回测内核，专为参数扫描优化。

    与 engine.run_backtest 的成交规则完全一致，但：
    - 不复用 Account 的完整记录，只累计权益
    - 不生成明细行，只返回 metrics 与净值序列
    - 因子值由外部传入，避免重复计算
    """
    dates = [b["date"] for b in bars]
    close = [float(b["close"]) for b in bars]
    openp = [float(b["open"]) for b in bars]

    cash = float(initial_cash)
    qty = 0
    state = 0
    total_cost = 0.0
    trades = 0
    pending: Optional[int] = None

    navs: List[float] = []
    eqs: List[float] = []
    base: Optional[float] = None
    traded_amt = 0.0

    fee_of = lambda amt: max(amt * commission_rate, minimum_commission)

    for i, d in enumerate(dates):
        # 执行昨日订单
        if pending is not None:
            px = openp[i]
            if pending == 1 and state == 0:
                bp = px * (1 + slippage_rate)
                q = int(cash / (bp * (1 + commission_rate)))
                while q > 0:
                    amt = q * bp
                    if amt + fee_of(amt) <= cash:
                        break
                    q -= 1
                if q > 0:
                    amt = q * bp
                    fee = fee_of(amt)
                    cash -= (amt + fee)
                    qty += q
                    state = 1
                    total_cost += fee + q * (bp - px)
                    traded_amt += amt
                    trades += 1
            elif pending == 0 and state == 1:
                sp = px * (1 - slippage_rate)
                amt = qty * sp
                fee = fee_of(amt)
                cash += (amt - fee)
                total_cost += fee + qty * (px - sp)
                traded_amt += amt
                trades += 1
                qty = 0
                state = 0
            pending = None

        eq = cash + qty * close[i]

        in_eval = True
        if eval_start and d < eval_start:
            in_eval = False
        if eval_end and d > eval_end:
            in_eval = False

        if in_eval:
            if base is None:
                base = eq
            navs.append(eq / base if base else 1.0)
            eqs.append(eq)

        # 出信号
        vals = {k: (v[i] if i < len(v) else None) for k, v in factor_values.items()}
        vals["close"] = close[i]
        # 补齐前一日值：RSI 反转等逆势策略需要判断"穿越"，
        # 仅有当日值无法判断方向。与 engine.run_backtest 保持一致。
        if i > 0:
            for k, series in factor_values.items():
                vals[k + "_prev"] = series[i - 1] if i - 1 < len(series) else None
            if "G01_rsi_14" in factor_values:
                vals["rsi_prev"] = factor_values["G01_rsi_14"][i - 1] \
                    if i - 1 < len(factor_values["G01_rsi_14"]) else None
        target = decide(vals, state)
        if in_eval and target is not None and target != state and i + 1 < len(dates):
            pending = target

    metrics = _metrics_from_navs(navs, eqs, total_cost, traded_amt, trades)
    return {"metrics": metrics, "navs": navs, "dates": dates[-len(navs):] if navs else [],
            "total_cost": total_cost, "trades": trades}


def _metrics_from_navs(navs: List[float], eqs: List[float],
                       total_cost: float, traded_amt: float,
                       trades: int, periods_per_year: int = 252) -> Dict[str, object]:
    n = len(navs)
    if n < 2:
        return {"cum_return": "NA", "annual_return": "NA", "annual_vol": "NA",
                "max_drawdown": "NA", "sharpe": "NA", "calmar": "NA",
                "trade_count": trades, "total_cost": total_cost,
                "final_nav": "NA", "turnover": "NA", "days": n}

    final_nav = navs[-1]
    cum = final_nav - 1.0
    years = n / periods_per_year
    annual = final_nav ** (1 / years) - 1 if (years > 0 and final_nav > 0) else "NA"

    rets = [navs[i] / navs[i - 1] - 1 for i in range(1, n)]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1) if len(rets) > 1 else 0
    sd = math.sqrt(var)
    vol = sd * math.sqrt(periods_per_year)
    sharpe = (mean * periods_per_year) / vol if vol > 0 else "NA"

    peak = navs[0]
    mdd = 0.0
    for v in navs:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)

    calmar = (annual / abs(mdd)) if (mdd < 0 and annual != "NA") else "NA"
    avg_eq = sum(eqs) / len(eqs) if eqs else 0
    turnover = (traded_amt / avg_eq / 2) if avg_eq > 0 else 0

    return {
        "cum_return": cum, "annual_return": annual, "annual_vol": vol,
        "max_drawdown": mdd, "sharpe": sharpe, "calmar": calmar,
        "trade_count": trades, "total_cost": total_cost,
        "final_nav": final_nav, "turnover": turnover, "days": n,
    }


# ---------------------------------------------------------------- 网格扫描

def grid_search(bars: Sequence[Dict], factor_ids: Sequence[str],
                param_grid: Dict[str, List], make_decide,
                eval_start: str, eval_end: str,
                base_params: Optional[Dict] = None,
                initial_cash: float = 100000.0,
                costs: Optional[Dict] = None,
                progress=None) -> Dict[str, object]:
    """二维/多维参数网格扫描。

    param_grid: {"entry_adx": [20,25,30], "exit_adx": [15,20,25]}
    make_decide(params) -> callable(values, state) -> target

    返回：
      {"axes": {name: [值...]}, "cells": [{params, metrics}...], "best": {...}}
    """
    costs = costs or {}
    base = dict(base_params or {})

    # 因子值只算一次（策略阈值改变不影响因子）
    # 用 enrich 版本：补齐布林三轨/ADX ±DI，否则相关策略在扫描时零交易
    fv = enrich_factor_values(bars, factor_ids)

    names = list(param_grid.keys())
    if len(names) > 2:
        raise ValueError("网格扫描目前支持最多两个可变参数（便于二维热力图展示）")

    axes = {k: list(v) for k, v in param_grid.items()}
    cells = []

    total = 1
    for v in axes.values():
        total *= len(v)

    done = 0
    for combo in _product(axes):
        params = dict(base)
        params.update(combo)
        decide = make_decide(params)
        res = fast_backtest(
            bars, fv, decide,
            initial_cash=initial_cash,
            commission_rate=costs.get("commission_rate", 0.0003),
            minimum_commission=costs.get("minimum_commission", 5.0),
            slippage_rate=costs.get("slippage_rate", 0.0005),
            eval_start=eval_start, eval_end=eval_end)
        cells.append({"params": combo, "metrics": res["metrics"]})
        done += 1
        if progress and (done % max(1, total // 20) == 0 or done == total):
            progress(done, total)

    # 选优：按夏普，夏普缺失时按累计收益
    def score(c):
        m = c["metrics"]
        s = m.get("sharpe")
        if s == "NA" or s is None:
            return -1e9
        return float(s)

    best = max(cells, key=score) if cells else None
    return {"axes": axes, "cells": cells, "best": best, "total": total,
            "factor_ids": list(factor_ids)}


def _product(axes: Dict[str, List]) -> List[Dict]:
    names = list(axes.keys())
    out = [{}]
    for n in names:
        nxt = []
        for base in out:
            for v in axes[n]:
                d = dict(base)
                d[n] = v
                nxt.append(d)
        out = nxt
    return out


# ---------------------------------------------------------------- Walk-forward

def walk_forward(bars: Sequence[Dict], factor_ids: Sequence[str],
                 make_decide, param_grid: Dict[str, List],
                 eval_start: str, eval_end: str,
                 train_days: int = 252, test_days: int = 126,
                 base_params: Optional[Dict] = None,
                 initial_cash: float = 100000.0,
                 costs: Optional[Dict] = None,
                 criterion: str = "sharpe") -> Dict[str, object]:
    """滚动优化：每段用训练期选参，在紧随其后的测试期用该参数运行。

    拼出的净值曲线是**完全样本外**的（每段参数都只见过自己的训练期）。
    """
    dates = [b["date"] for b in bars]
    # 评价区间内的索引范围
    try:
        i0 = next(i for i, d in enumerate(dates) if d >= eval_start)
        i1 = max(i for i, d in enumerate(dates) if d <= eval_end)
    except StopIteration:
        raise ValueError("评价区间内无数据")

    fv = enrich_factor_values(bars, factor_ids)
    costs = costs or {}
    base = dict(base_params or {})

    windows = []
    start = i0
    prev_nav_end = 1.0
    oos_navs: List[float] = []
    oos_dates: List[str] = []
    total_trades = 0
    total_cost = 0.0

    while start + train_days + test_days <= i1 + 1:
        tr_s = start
        tr_e = start + train_days - 1
        te_s = tr_e + 1
        te_e = min(te_s + test_days - 1, i1)

        tr_start_date = dates[tr_s]
        tr_end_date = dates[tr_e]
        te_start_date = dates[te_s]
        te_end_date = dates[te_e]

        # 训练期：扫参选优
        best_params, best_score = None, -1e18
        for combo in _product(param_grid):
            params = dict(base)
            params.update(combo)
            decide = make_decide(params)
            r = fast_backtest(bars, fv, decide,
                              initial_cash=initial_cash,
                              commission_rate=costs.get("commission_rate", 0.0003),
                              minimum_commission=costs.get("minimum_commission", 5.0),
                              slippage_rate=costs.get("slippage_rate", 0.0005),
                              eval_start=tr_start_date, eval_end=tr_end_date)
            m = r["metrics"]
            v = m.get(criterion)
            if v in ("NA", None):
                continue
            v = float(v)
            if v > best_score:
                best_score, best_params = v, params

        if best_params is None:
            break

        # 测试期：用选出的参数，资金接力
        decide = make_decide(best_params)
        r = fast_backtest(bars, fv, decide,
                          initial_cash=initial_cash,
                          commission_rate=costs.get("commission_rate", 0.0003),
                          minimum_commission=costs.get("minimum_commission", 5.0),
                          slippage_rate=costs.get("slippage_rate", 0.0005),
                          eval_start=te_start_date, eval_end=te_end_date)
        navs = r["navs"]
        seg_dates = [d for d in dates if te_start_date <= d <= te_end_date]
        for k, nv in enumerate(navs):
            oos_navs.append(prev_nav_end * nv)
            oos_dates.append(seg_dates[k] if k < len(seg_dates) else "")
        if navs:
            prev_nav_end = prev_nav_end * navs[-1]
        total_trades += r["trades"]
        total_cost += r["total_cost"]

        windows.append({
            "train": [tr_start_date, tr_end_date],
            "test": [te_start_date, te_end_date],
            "best_params": {k: v for k, v in best_params.items()
                            if k in param_grid},
            "train_score": round(best_score, 4),
            "test_return": (round(navs[-1] - 1, 4) if navs else None),
            "test_days": len(navs),
        })

        start = te_s          # 滚动前进（非重叠）

    # 拼出的样本外指标
    if len(oos_navs) >= 2:
        eqs = [n * initial_cash for n in oos_navs]
        oos_metrics = _metrics_from_navs(oos_navs, eqs, total_cost,
                                         0.0, total_trades)
    else:
        oos_metrics = {"cum_return": "NA"}

    return {
        "windows": windows,
        "oos_navs": oos_navs,
        "oos_dates": oos_dates,
        "oos_metrics": oos_metrics,
        "param_stability": _param_stability(windows, list(param_grid.keys())),
    }


def _param_stability(windows: List[Dict], keys: List[str]) -> Dict[str, object]:
    """参数稳定性：各窗口选出的参数出现过几次。"""
    out = {}
    for k in keys:
        vals = [w["best_params"].get(k) for w in windows if w["best_params"].get(k) is not None]
        if not vals:
            continue
        freq: Dict[str, int] = {}
        for v in vals:
            freq[str(v)] = freq.get(str(v), 0) + 1
        mode = max(freq.items(), key=lambda x: x[1])
        out[k] = {"values": freq, "mode": mode[0], "mode_share": round(mode[1] / len(vals), 3),
                  "changes": len(set(vals)), "n": len(vals)}
    return out


# ---------------------------------------------------------------- 蒙特卡洛

def monte_carlo(bars: Sequence[Dict], factor_values: Dict[str, List],
                decide, eval_start: str, eval_end: str,
                n_sims: int = 400, block_days: int = 20,
                initial_cash: float = 100000.0,
                costs: Optional[Dict] = None,
                seed: int = 42) -> Dict[str, object]:
    """Bootstrap 重采样检验。

    方法：把策略的日收益序列切成若干不重叠的块，**有放回地**随机抽块重组成新序列，
    重复 n_sims 次，得到收益与回撤的抽样分布。

    为什么必须「有放回」：若只是打乱块顺序（无放回），由于收益是连乘，
    总收益恒等于原序列（乘法交换律），分布会退化为一个点，检验失去意义。
    有放回抽样改变了块的构成，才能得到真正的分布。

    用途：判断策略的收益是否严重依赖特定几段行情。
    若真实收益落在分布的常见区间内（如 p25~p75），说明结果不稳健。
    """
    costs = costs or {}
    r0 = fast_backtest(bars, factor_values, decide,
                       initial_cash=initial_cash,
                       commission_rate=costs.get("commission_rate", 0.0003),
                       minimum_commission=costs.get("minimum_commission", 5.0),
                       slippage_rate=costs.get("slippage_rate", 0.0005),
                       eval_start=eval_start, eval_end=eval_end)
    navs = r0["navs"]
    if len(navs) < block_days * 3:
        return {"real": r0["metrics"], "distribution": [], "n_sims": 0,
                "note": "样本过短，无法做分块重采样"}

    rets = [navs[i] / navs[i - 1] - 1 for i in range(1, len(navs))]
    n_blocks = len(rets) // block_days
    blocks = [rets[i * block_days:(i + 1) * block_days] for i in range(n_blocks)]
    rng = random.Random(seed)

    dist = []
    for _ in range(n_sims):
        # 有放回抽 n_blocks 个块
        picked = [blocks[rng.randrange(n_blocks)] for _ in range(n_blocks)]
        nv = 1.0
        peak = 1.0
        mdd = 0.0
        for b in picked:
            for r in b:
                nv *= (1 + r)
                if nv > peak:
                    peak = nv
                dd = nv / peak - 1
                if dd < mdd:
                    mdd = dd
        dist.append({"cum": nv - 1, "mdd": mdd})

    cums = sorted(d["cum"] for d in dist)
    mdds = sorted(d["mdd"] for d in dist)
    real_cum = navs[-1] - 1

    def pct_at(arr, p):
        if not arr:
            return None
        k = int(round((len(arr) - 1) * p))
        return arr[max(0, min(k, len(arr) - 1))]

    rank = sum(1 for c in cums if c < real_cum) / len(cums) if cums else None

    return {
        "real": r0["metrics"],
        "real_cum": real_cum,
        "real_mdd": r0["metrics"].get("max_drawdown"),
        "distribution": dist,
        "n_sims": n_sims,
        "block_days": block_days,
        "n_blocks": n_blocks,
        "cum_p05": pct_at(cums, 0.05),
        "cum_p25": pct_at(cums, 0.25),
        "cum_p50": pct_at(cums, 0.50),
        "cum_p75": pct_at(cums, 0.75),
        "cum_p95": pct_at(cums, 0.95),
        "cum_min": cums[0] if cums else None,
        "cum_max": cums[-1] if cums else None,
        "mdd_p50": pct_at(mdds, 0.50),
        "mdd_p05": pct_at(mdds, 0.05),
        "real_rank": rank,
        "prob_positive": (sum(1 for c in cums if c > 0) / len(cums)) if cums else None,
        "prob_beat_real": (sum(1 for c in cums if c >= real_cum) / len(cums)) if cums else None,
    }


# ---------------------------------------------------------------- 分段表现

def regime_analysis(bars: Sequence[Dict], factor_values: Dict[str, List],
                    decide, eval_start: str, eval_end: str,
                    seg_months: int = 6,
                    initial_cash: float = 100000.0,
                    costs: Optional[Dict] = None) -> Dict[str, object]:
    """按固定月份分段，看策略与基准在各段的表现差异。"""
    costs = costs or {}
    dates = [b["date"] for b in bars]

    def seg_of(d):
        y, m = int(d[:4]), int(d[5:7])
        idx = (y * 12 + m - 1) // seg_months
        return idx

    segs: Dict[int, List[str]] = {}
    for d in dates:
        if eval_start <= d <= eval_end:
            segs.setdefault(seg_of(d), []).append(d)

    out = []
    for k in sorted(segs):
        ds = segs[k]
        if len(ds) < 20:
            continue
        s, e = ds[0], ds[-1]
        r = fast_backtest(bars, factor_values, decide,
                          initial_cash=initial_cash,
                          commission_rate=costs.get("commission_rate", 0.0003),
                          minimum_commission=costs.get("minimum_commission", 5.0),
                          slippage_rate=costs.get("slippage_rate", 0.0005),
                          eval_start=s, eval_end=e)
        # 基准（买入持有）同期
        i_s = dates.index(s)
        i_e = dates.index(e)
        b_start = float(bars[i_s]["close"])
        b_end = float(bars[i_e]["close"])
        bench = b_end / b_start - 1
        out.append({
            "segment": "%s ~ %s" % (s, e),
            "start": s, "end": e, "days": len(ds),
            "strategy_return": r["metrics"].get("cum_return"),
            "strategy_mdd": r["metrics"].get("max_drawdown"),
            "trades": r["trades"],
            "benchmark_return": bench,
            "excess": (r["metrics"].get("cum_return") - bench
                       if r["metrics"].get("cum_return") != "NA" else None),
        })
    return {"segments": out, "seg_months": seg_months}