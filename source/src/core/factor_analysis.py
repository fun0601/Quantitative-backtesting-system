# -*- coding: utf-8 -*-
"""因子有效性分析。

本课题是单标的时序择时，与多标的横截面选股不同，
因此 IC 采用「时序 IC（Time-Series IC / Rank IC）」口径：

    IC_t = Spearman( factor_value[t-N+1..t], forward_return[t-N+1..t] )

即在滚动窗口 N 内，因子值与未来 h 日收益的秩相关系数。
这衡量「当因子处于高位时，随后是否倾向上涨」，是单标的择时的标准做法。

同时提供：
- 分层检验（按因子值分 5 组，看各组后续收益是否单调）
- 因子相关性矩阵（判断因子是否高度冗余）
- 因子分布统计
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

from .factors import compute_all, get_factor


# ---------------------------------------------------------------- 基础统计

def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _stdev(xs: Sequence[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _rank(xs: Sequence[float]) -> List[float]:
    """平均秩（处理并列）。"""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    """Spearman 秩相关系数。"""
    n = len(xs)
    if n < 3 or n != len(ys):
        return None
    rx, ry = _rank(xs), _rank(ys)
    mx, my = _mean(rx), _mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    dx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    dy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if dx == 0 or dy == 0:
        return None
    return num / (dx * dy)


def pearson(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    n = len(xs)
    if n < 3 or n != len(ys):
        return None
    mx, my = _mean(xs), _mean(ys)
    num = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    dx = math.sqrt(sum((a - mx) ** 2 for a in xs))
    dy = math.sqrt(sum((b - my) ** 2 for b in ys))
    if dx == 0 or dy == 0:
        return None
    return num / (dx * dy)


# ---------------------------------------------------------------- 时序 IC

def timeseries_ic(bars: Sequence[Dict], factor_id: str,
                  window: int = 120, forward: int = 5,
                  step: int = 5) -> Dict[str, object]:
    """时序 Rank IC：滚动窗口内，因子值与未来 forward 日收益的秩相关。

    window: 每个 IC 计算所用的样本长度
    forward: 未来收益的持有期（日）
    step: 每隔多少个交易日算一个 IC（减少自相关）

    参数在这里再兜底一次（不只是接口层）：
    forward <= 0 会让 `range(window, n - forward)` 的 end 越过序列末尾触发
    IndexError；window <= 0 会让 `range(end - window, end)` 变成反向切片，
    xs 恒空、`max(30, window // 3)` 恒为 30，最后因 ics 为空而静默返回全 NA
    （看起来像「因子无效」，其实是参数错了）。核心函数被 run.py 与测试
    直接调用，不能只依赖 Web 层校验。
    """
    window = max(10, int(window))
    forward = max(1, int(forward))
    step = max(1, int(step))
    f = get_factor(factor_id)
    vals = f.compute(bars)
    close = [float(b["close"]) for b in bars]
    n = len(bars)

    # 未来 forward 日收益
    fwd: List[Optional[float]] = [None] * n
    for i in range(n - forward):
        c0, c1 = close[i], close[i + forward]
        if c0 > 0 and c1 > 0:
            fwd[i] = c1 / c0 - 1

    ics: List[Dict[str, object]] = []
    for end in range(window, n - forward, step):
        xs, ys = [], []
        for i in range(end - window, end):
            if vals[i] is None or fwd[i] is None:
                continue
            xs.append(vals[i])
            ys.append(fwd[i])
        if len(xs) < max(30, window // 3):
            continue
        ic = spearman(xs, ys)
        if ic is not None:
            ics.append({"date": bars[end]["date"], "ic": ic, "n": len(xs)})

    if not ics:
        return {"factor_id": factor_id, "window": window, "forward": forward,
                "ic_series": [], "ic_mean": None, "ic_std": None,
                "icir": None, "t_stat": None, "positive_ratio": None, "n": 0}

    ic_vals = [x["ic"] for x in ics]
    m = _mean(ic_vals)
    sd = _stdev(ic_vals)
    icir = (m / sd) if sd > 0 else None
    t = (m / (sd / math.sqrt(len(ic_vals)))) if sd > 0 else None

    return {
        "factor_id": factor_id,
        "name": f.name,
        "window": window,
        "forward": forward,
        "ic_series": ics,
        "ic_mean": m,
        "ic_std": sd,
        "icir": icir,
        "t_stat": t,
        "positive_ratio": sum(1 for v in ic_vals if v > 0) / len(ic_vals),
        "abs_mean": _mean([abs(v) for v in ic_vals]),
        "n": len(ic_vals),
    }


# ---------------------------------------------------------------- 分层检验

def layered_backtest(bars: Sequence[Dict], factor_id: str,
                     n_groups: int = 5, window: int = 120,
                     forward: int = 5) -> Dict[str, object]:
    """按因子值分组的后续收益检验。

    做法：把因子值在其历史分布中的分位映射到 1..n_groups 组，
    统计每组「随后 forward 日的平均收益」。
    若因子有效，各组的平均收益应呈现单调性。

    forward <= 0 时 `close[i + forward]` 会落到负索引（Python 不报错，
    但取到的是序列末尾的价格），group_rets 里混进「未来价格 / 过去价格」
    的反向收益，看起来有数、实际是错的。这里统一兜底。
    """
    forward = max(1, int(forward))
    window = max(10, int(window))
    n_groups = max(2, int(n_groups))
    f = get_factor(factor_id)
    vals = f.compute(bars)
    close = [float(b["close"]) for b in bars]
    n = len(bars)

    # 每个时点的分位（用过去 window 天做参照，避免未来信息）
    group_rets: Dict[int, List[float]] = {g: [] for g in range(1, n_groups + 1)}
    counts = {g: 0 for g in range(1, n_groups + 1)}

    for i in range(window, n - forward):
        v = vals[i]
        if v is None:
            continue
        past = [x for x in vals[i - window:i] if x is not None]
        if len(past) < window // 2:
            continue
        sp = sorted(past)
        # 分位
        lo = 0
        while lo < len(sp) and sp[lo] < v:
            lo += 1
        q = lo / len(sp)
        g = min(n_groups, max(1, int(q * n_groups) + 1))
        counts[g] += 1
        c0, c1 = close[i], close[i + forward]
        if c0 > 0 and c1 > 0:
            group_rets[g].append(c1 / c0 - 1)

    groups = []
    for g in range(1, n_groups + 1):
        rs = group_rets[g]
        groups.append({
            "group": g,
            "n": len(rs),
            "mean_return": _mean(rs) if rs else None,
            "hit_rate": (sum(1 for r in rs if r > 0) / len(rs)) if rs else None,
            "vol": _stdev(rs) if len(rs) > 1 else None,
        })

    means = [x["mean_return"] for x in groups if x["mean_return"] is not None]
    monotonic = None
    if len(means) >= 3:
        diffs = [means[i + 1] - means[i] for i in range(len(means) - 1)]
        monotonic = all(d >= 0 for d in diffs) or all(d <= 0 for d in diffs)
    spread = (means[-1] - means[0]) if len(means) >= 2 else None

    return {
        "factor_id": factor_id,
        "name": f.name,
        "n_groups": n_groups,
        "window": window,
        "forward": forward,
        "groups": groups,
        "monotonic": monotonic,
        "spread": spread,
    }


# ---------------------------------------------------------------- 相关性

def correlation_matrix(bars: Sequence[Dict],
                       factor_ids: Sequence[str],
                       window: int = 250) -> Dict[str, object]:
    """因子之间的 Pearson 相关矩阵（用最后 window 天的因子值）。

    除了「至少 20 个有效样本才给 r」，还要求整体样本量达到一个下界：
    25 个交易日算出来的 r=0.98 与 250 天算出来的 r=0.98 不是一回事，
    前者几乎必然接近 1（短样本里两个平滑序列都还没走完一个周期）。
    界面会据此标「因子高度冗余、建议合并」，样本太短时这个结论站不住，
    所以宁可显示「—」也不给一个会误导的数字。
    """
    series = {}
    for fid in factor_ids:
        vals = get_factor(fid).compute(bars)
        series[fid] = vals[-window:] if len(vals) > window else vals

    n = min(len(v) for v in series.values()) if series else 0
    MIN_N = 60          # 低于这个样本量不给相关系数
    mat = {}
    n_valid = 0         # 实际参与计算的最大有效样本数（供界面说明用）
    for a in factor_ids:
        row = {}
        for b in factor_ids:
            xs, ys = [], []
            for i in range(n):
                va = series[a][i]
                vb = series[b][i]
                if va is None or vb is None:
                    continue
                xs.append(va)
                ys.append(vb)
            # n 是天数，但因子有预热期（最长 lookback = 34 天），
            # 所以真正参与相关计算的有效样本比 n 少一截。
            # 界面提示要报「有效样本」而不是天数，否则会出现
            # 「只有 71 个交易日、至少需要 60 个」却仍然算不出来的怪话。
            n_valid = max(n_valid, len(xs))
            r = pearson(xs, ys) if len(xs) >= MIN_N else None
            row[b] = r
        mat[a] = row

    # 高相关因子对（|r| > 0.8 视为冗余）
    redundant = []
    ids = list(factor_ids)
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            r = mat[ids[i]][ids[j]]
            if r is not None and abs(r) >= 0.8:
                redundant.append({"a": ids[i], "b": ids[j], "r": r})

    return {"factor_ids": ids, "matrix": mat, "window": window,
            "n_obs": n, "n_valid": n_valid, "min_obs": MIN_N,
            "redundant_pairs": redundant}


# ---------------------------------------------------------------- 汇总

def analyze_all(bars: Sequence[Dict], factor_ids: Sequence[str],
                window: int = 120, forward: int = 5) -> Dict[str, object]:
    """对一组因子做完整分析，返回可直接供界面使用的结构。"""
    out = []
    for fid in factor_ids:
        ic = timeseries_ic(bars, fid, window=window, forward=forward)
        lay = layered_backtest(bars, fid, n_groups=5,
                               window=window, forward=forward)
        vals = get_factor(fid).compute(bars)
        clean = [v for v in vals if v is not None]
        out.append({
            "factor_id": fid,
            "name": ic.get("name", fid),
            "ic_mean": ic["ic_mean"],
            "ic_std": ic["ic_std"],
            "icir": ic["icir"],
            "t_stat": ic["t_stat"],
            "positive_ratio": ic["positive_ratio"],
            "ic_n": ic["n"],
            "ic_series": ic["ic_series"][-160:],     # 控制传输体积
            "layered": lay["groups"],
            "monotonic": lay["monotonic"],
            "spread": lay["spread"],
            "dist": {
                "n": len(clean),
                "mean": _mean(clean) if clean else None,
                "std": _stdev(clean) if clean else None,
                "min": min(clean) if clean else None,
                "max": max(clean) if clean else None,
            },
        })

    # 按 |ICIR| 排序，便于界面直接展示"哪个因子最有效"
    out.sort(key=lambda x: abs(x["icir"]) if x["icir"] is not None else -1,
             reverse=True)

    return {
        "window": window,
        "forward": forward,
        "factors": out,
        "correlation": correlation_matrix(bars, factor_ids),
        # IC 的真实覆盖范围。
        #
        # 算 IC 要「window 天历史 + forward 天未来」，第一个 IC 出现在
        # 第 window+forward 个交易日之后；再加上因子预热期与 step 采样，
        # 实际起点比评价起点晚得多（2022-01-01 起算，首个 IC 落在 2023-08）。
        # 原来页面只回显请求区间，读者会以为 2022 全年都参与了检验。
        # 这里把各因子 ic_series 的起止日期汇总成一个共同区间。
        "ic_span": _ic_span(out),
        "bars": {"n": len(bars),
                 "first": (bars[0]["date"] if bars else None),
                 "last": (bars[-1]["date"] if bars else None)},
    }


def _ic_span(factors: Sequence[Dict]) -> Dict[str, object]:
    """各因子 IC 序列的公共起止日期。

    取「最晚的开始」与「最早的结束」——只有落在这个交集里的 IC
    才是所有因子都算得出的，图上的对比才成立。
    """
    starts, ends = [], []
    for f in factors:
        s = f.get("ic_series") or []
        if s:
            starts.append(s[0]["date"])
            ends.append(s[-1]["date"])
    if not starts:
        return {"first": None, "last": None, "n_max": 0}
    return {
        "first": max(starts),
        "last": min(ends),
        "n_max": max((f.get("ic_n") or 0) for f in factors),
    }