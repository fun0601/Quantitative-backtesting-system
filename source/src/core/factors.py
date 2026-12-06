# -*- coding: utf-8 -*-
"""因子计算模块。

严格按《因子规格书》实现 12 个因子，公式与 lookback 均已核对 Qlib / TA-Lib 官方定义。

设计原则
--------
1. 输入为按日期升序排列的 bar 列表，每个 bar 是含 date/open/high/low/close/volume 的 dict。
2. 输出为与输入等长的列表，元素为 float 或 None。None 表示"该时点无法计算"
   （窗口不足、输入无效），下游不得填补、不得用更早数据凑窗口。
3. 每个因子自带 lookback 属性，表示算出第一个有效值所需的最少有效日线数。
4. 纯标准库，不依赖 numpy/pandas。
"""

from __future__ import annotations

import math
import sys
from typing import Dict, List, Optional, Sequence

Bar = Dict[str, object]
Series = List[Optional[float]]

EPS = 1e-12


# ---------------------------------------------------------------- 基础工具

def _valid_price(x) -> bool:
    """价格是否有效：必须是有限正数。"""
    if x is None:
        return False
    try:
        v = float(x)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and v > 0


def _valid_volume(x) -> bool:
    """成交量是否有效：必须是非负有限数。"""
    if x is None:
        return False
    try:
        v = float(x)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and v >= 0


def _col(bars: Sequence[Bar], key: str) -> List[Optional[float]]:
    return [(float(b[key]) if b.get(key) is not None else None) for b in bars]


def sma(values: Sequence[Optional[float]], d: int) -> Series:
    """简单移动平均。窗口内任一值无效则返回 None。"""
    out: Series = [None] * len(values)
    if d <= 0:
        return out
    for i in range(len(values)):
        if i + 1 < d:
            continue
        win = values[i - d + 1: i + 1]
        if any(v is None for v in win):
            continue
        out[i] = sum(win) / d
    return out


def stdev(values: Sequence[Optional[float]], d: int) -> Series:
    """样本标准差（n-1 分母，与 TA-Lib STDDEV 默认一致）。"""
    out: Series = [None] * len(values)
    if d < 2:
        return out
    for i in range(len(values)):
        if i + 1 < d:
            continue
        win = values[i - d + 1: i + 1]
        if any(v is None for v in win):
            continue
        m = sum(win) / d
        var = sum((v - m) ** 2 for v in win) / (d - 1)
        out[i] = math.sqrt(var)
    return out


def ema(values: Sequence[Optional[float]], d: int) -> Series:
    """指数移动平均，严格对齐 TA-Lib 语义。

    TA-Lib 的 EMA 以**前 d 项简单平均作为种子**（出现在索引 d-1），
    此后按 alpha = 2/(d+1) 递推。因此 lookback = d，前 d-1 个位置为 None。
    遇到 None 则重置，避免用不连续数据递推。
    """
    out: Series = [None] * len(values)
    if d <= 0:
        return out
    alpha = 2.0 / (d + 1.0)
    prev: Optional[float] = None
    count = 0            # 当前连续有效值计数
    for i, v in enumerate(values):
        if v is None:
            prev = None
            count = 0
            continue
        count += 1
        if prev is None:
            if count < d:
                continue          # 尚未攒够 d 个，还不能出种子
            win = values[i - d + 1: i + 1]
            if any(x is None for x in win):
                continue
            prev = sum(win) / d
            out[i] = prev
        else:
            prev = alpha * v + (1 - alpha) * prev
            out[i] = prev
    return out


def wilder_smooth(values: Sequence[Optional[float]], n: int) -> Series:
    """Wilder 平滑：首个值取前 n 项简单平均，其后 (prev*(n-1)+cur)/n。"""
    out: Series = [None] * len(values)
    prev: Optional[float] = None
    for i in range(len(values)):
        if i + 1 < n:
            continue
        if prev is None:
            win = values[i - n + 1: i + 1]
            if any(v is None for v in win):
                continue
            prev = sum(win) / n
        else:
            cur = values[i]
            if cur is None:
                prev = None
                continue
            prev = (prev * (n - 1) + cur) / n
        out[i] = prev
    return out


def _rolling_max(values: Sequence[Optional[float]], d: int) -> Series:
    out: Series = [None] * len(values)
    for i in range(len(values)):
        if i + 1 < d:
            continue
        win = values[i - d + 1: i + 1]
        if any(v is None for v in win):
            continue
        out[i] = max(win)
    return out


def _rolling_min(values: Sequence[Optional[float]], d: int) -> Series:
    out: Series = [None] * len(values)
    for i in range(len(values)):
        if i + 1 < d:
            continue
        win = values[i - d + 1: i + 1]
        if any(v is None for v in win):
            continue
        out[i] = min(win)
    return out


# ---------------------------------------------------------------- 因子实现

class Factor:
    """因子基类。子类实现 compute()，并声明 lookback。"""

    factor_id: str = ""
    name: str = ""
    category: str = ""
    lookback: int = 0
    params: Dict[str, object] = {}
    unit: str = ""
    source: str = ""

    def __init__(self):
        # 每个实例独立持有 params，避免改一个因子影响全局注册表
        self.params = dict(type(self).params)

    def compute(self, bars: Sequence[Bar]) -> Series:
        raise NotImplementedError

    def compute_multi(self, bars: Sequence[Bar]) -> Dict[str, Series]:
        """多输出因子返回各输出序列；默认退化为单输出。"""
        return {"value": self.compute(bars)}

    def spec(self) -> Dict[str, object]:
        return {
            "factor_id": self.factor_id,
            "name": self.name,
            "category": self.category,
            "lookback": self.lookback,
            "params": dict(self.params),
            "unit": self.unit,
            "source": self.source,
        }


class MaRatio(Factor):
    factor_id = "G01_ma_ratio"
    name = "均线比值"
    category = "趋势与动量"
    params = {"d": 20}
    unit = "无量纲"
    source = "Qlib Alpha158 MA 分支：Mean($close,d)/$close"

    @property
    def lookback(self) -> int:
        return int(self.params["d"])

    def compute(self, bars):
        d = int(self.params["d"])
        close = _col(bars, "close")
        m = sma(close, d)
        out: Series = [None] * len(bars)
        for i, (mv, cv) in enumerate(zip(m, close)):
            if mv is None or not _valid_price(cv):
                continue
            out[i] = mv / cv
        return out


class EmaRatio(Factor):
    factor_id = "G01_ema_ratio"
    name = "指数均线比值"
    category = "趋势与动量"
    params = {"d": 20}
    unit = "无量纲"
    source = "TA-Lib EMA（ta-lib.org/functions/ema）+ Qlib 无量纲化约定"

    @property
    def lookback(self) -> int:
        return int(self.params["d"])

    def compute(self, bars):
        d = int(self.params["d"])
        close = _col(bars, "close")
        e = ema(close, d)
        out: Series = [None] * len(bars)
        for i, (ev, cv) in enumerate(zip(e, close)):
            if ev is None or not _valid_price(cv):
                continue
            out[i] = ev / cv
        return out


class MacdHist(Factor):
    factor_id = "G01_macd_hist"
    name = "MACD 柱"
    category = "趋势与动量"
    params = {"fast": 12, "slow": 26, "signal": 9}
    unit = "元"
    source = "TA-Lib MACD（ta-lib.org/functions/macd），输出项 macdhist"

    @property
    def lookback(self) -> int:
        # MACD 线首个有效值在索引 slow-1；signal 是对 MACD 线的 EMA(sig)，
        # 需 sig 个连续 MACD 值，故首个 macdhist 在 (slow-1)+(sig-1)。
        # 对应 TA-Lib 的 TA_MACD_Lookback = slow+sig-2（返回的是索引），
        # 而"需要的条数" = 索引+1 = slow+sig-1。
        return int(self.params["slow"]) + int(self.params["signal"]) - 1

    def compute(self, bars):
        fast = int(self.params["fast"])
        slow = int(self.params["slow"])
        sig = int(self.params["signal"])
        close = _col(bars, "close")
        ef = ema(close, fast)
        es = ema(close, slow)
        macd: Series = []
        for a, b in zip(ef, es):
            macd.append(None if (a is None or b is None) else a - b)
        signal = ema(macd, sig)
        out: Series = [None] * len(bars)
        for i, (mv, sv) in enumerate(zip(macd, signal)):
            if mv is None or sv is None:
                continue
            out[i] = mv - sv
        return out


class MaxRatio(Factor):
    factor_id = "G01_max_ratio"
    name = "区间高点比值"
    category = "趋势与动量"
    params = {"d": 20}
    unit = "无量纲"
    source = "Qlib Alpha158 MAX 分支：Max($high,d)/$close"

    @property
    def lookback(self) -> int:
        return int(self.params["d"])

    def compute(self, bars):
        d = int(self.params["d"])
        high = _col(bars, "high")
        close = _col(bars, "close")
        mx = _rolling_max(high, d)
        out: Series = [None] * len(bars)
        for i, (mv, cv) in enumerate(zip(mx, close)):
            if mv is None or not _valid_price(cv):
                continue
            out[i] = mv / cv
        return out


class Roc(Factor):
    factor_id = "G01_roc_20"
    name = "20 日价格动量"
    category = "趋势与动量"
    params = {"d": 20}
    unit = "%"
    source = "TA-Lib ROC（ta-lib.org/functions/roc）：((price/prevPrice)-1)*100"

    @property
    def lookback(self) -> int:
        return int(self.params["d"]) + 1

    def compute(self, bars):
        d = int(self.params["d"])
        close = _col(bars, "close")
        out: Series = [None] * len(bars)
        for i in range(len(bars)):
            if i < d:
                continue
            cur, prev = close[i], close[i - d]
            if not _valid_price(cur) or not _valid_price(prev):
                continue
            out[i] = (cur / prev - 1.0) * 100.0
        return out


class Rsi(Factor):
    factor_id = "G01_rsi_14"
    name = "相对强弱指标"
    category = "趋势与动量"
    params = {"n": 14}
    unit = "0—100"
    source = "TA-Lib RSI（ta-lib.org/functions/rsi）"

    @property
    def lookback(self) -> int:
        return int(self.params["n"]) + 1

    def compute(self, bars):
        n = int(self.params["n"])
        close = _col(bars, "close")
        out: Series = [None] * len(bars)

        gains: List[Optional[float]] = [None] * len(bars)
        losses: List[Optional[float]] = [None] * len(bars)
        for i in range(1, len(bars)):
            a, b = close[i], close[i - 1]
            if not _valid_price(a) or not _valid_price(b):
                continue
            diff = a - b
            gains[i] = max(diff, 0.0)
            losses[i] = max(-diff, 0.0)

        # 第一个有效 RSI 出现在第 n+1 条数据（索引 n）
        ub: Optional[float] = None
        db: Optional[float] = None
        for i in range(1, len(bars)):
            if gains[i] is None:
                # 数据断档，重置平滑
                ub = db = None
                continue
            if ub is None:
                # 需要连续 n 个涨跌幅
                if i < n:
                    continue
                win_u = gains[i - n + 1: i + 1]
                win_d = losses[i - n + 1: i + 1]
                if any(v is None for v in win_u) or any(v is None for v in win_d):
                    continue
                ub = sum(win_u) / n
                db = sum(win_d) / n
            else:
                ub = ((n - 1) * ub + gains[i]) / n
                db = ((n - 1) * db + losses[i]) / n

            if ub is None or db is None:
                continue
            if ub == 0 and db == 0:
                out[i] = 50.0            # TA-Lib: 0/0 → 中性 50
            elif db == 0:
                out[i] = 100.0
            elif ub == 0:
                out[i] = 0.0
            else:
                rs = ub / db
                out[i] = 100.0 - 100.0 / (1.0 + rs)
        return out


class Rsv(Factor):
    factor_id = "G01_rsv_20"
    name = "随机指标 RSV"
    category = "趋势与动量"
    params = {"d": 20}
    unit = "0—1"
    source = "Qlib Alpha158 RSV 分支"

    @property
    def lookback(self) -> int:
        return int(self.params["d"])

    def compute(self, bars):
        d = int(self.params["d"])
        high = _col(bars, "high")
        low = _col(bars, "low")
        close = _col(bars, "close")
        hh = _rolling_max(high, d)
        ll = _rolling_min(low, d)
        out: Series = [None] * len(bars)
        for i in range(len(bars)):
            if hh[i] is None or ll[i] is None or not _valid_price(close[i]):
                continue
            denom = hh[i] - ll[i]
            out[i] = (close[i] - ll[i]) / (denom + EPS)
        return out


class Atr(Factor):
    factor_id = "G01_atr_14"
    name = "平均真实波幅"
    category = "波动与相关性"
    params = {"n": 14}
    unit = "元"
    source = "TA-Lib ATR（ta-lib.org/functions/atr）"

    @property
    def lookback(self) -> int:
        return int(self.params["n"]) + 1

    def compute(self, bars):
        n = int(self.params["n"])
        high = _col(bars, "high")
        low = _col(bars, "low")
        close = _col(bars, "close")
        tr: Series = [None] * len(bars)
        for i in range(1, len(bars)):
            h, l, pc = high[i], low[i], close[i - 1]
            if not (_valid_price(h) and _valid_price(l) and _valid_price(pc)):
                continue
            tr[i] = max(h - l, abs(pc - h), abs(pc - l))
        return wilder_smooth(tr, n)


class BbWidth(Factor):
    factor_id = "G01_bb_width"
    name = "布林带带宽"
    category = "波动与相关性"
    params = {"period": 20, "nbdev": 2.0}
    unit = "无量纲"
    source = "TA-Lib BBANDS（ta-lib.org/functions/bbands），带宽由三带派生"

    @property
    def lookback(self) -> int:
        return int(self.params["period"])

    def compute(self, bars):
        p = int(self.params["period"])
        k = float(self.params["nbdev"])
        close = _col(bars, "close")
        mid = sma(close, p)
        sd = stdev(close, p)
        out: Series = [None] * len(bars)
        for i in range(len(bars)):
            if mid[i] is None or sd[i] is None or mid[i] == 0:
                continue
            upper = mid[i] + k * sd[i]
            lower = mid[i] - k * sd[i]
            out[i] = (upper - lower) / mid[i]
        return out

    def compute_multi(self, bars):
        p = int(self.params["period"])
        k = float(self.params["nbdev"])
        close = _col(bars, "close")
        mid = sma(close, p)
        sd = stdev(close, p)
        up: Series = [None] * len(bars)
        lo: Series = [None] * len(bars)
        for i in range(len(bars)):
            if mid[i] is None or sd[i] is None:
                continue
            up[i] = mid[i] + k * sd[i]
            lo[i] = mid[i] - k * sd[i]
        return {"value": self.compute(bars), "upper": up, "middle": mid, "lower": lo}


class VmaRatio(Factor):
    factor_id = "G01_vma_ratio"
    name = "量比"
    category = "流动性"
    params = {"d": 20}
    unit = "无量纲"
    source = "Qlib Alpha158 VMA 分支：Mean($volume,d)/($volume+1e-12)"

    @property
    def lookback(self) -> int:
        return int(self.params["d"])

    def compute(self, bars):
        d = int(self.params["d"])
        vol = _col(bars, "volume")
        m = sma(vol, d)
        out: Series = [None] * len(bars)
        for i in range(len(bars)):
            if m[i] is None or not _valid_volume(vol[i]):
                continue
            out[i] = m[i] / (vol[i] + EPS)
        return out


class Mfi(Factor):
    factor_id = "G01_mfi_14"
    name = "资金流量指标"
    category = "流动性"
    params = {"n": 14}
    unit = "0—100"
    source = "TA-Lib MFI（ta-lib.org/functions/mfi）"

    @property
    def lookback(self) -> int:
        return int(self.params["n"]) + 1

    def compute(self, bars):
        n = int(self.params["n"])
        high = _col(bars, "high")
        low = _col(bars, "low")
        close = _col(bars, "close")
        vol = _col(bars, "volume")

        tp: Series = [None] * len(bars)
        for i in range(len(bars)):
            if _valid_price(high[i]) and _valid_price(low[i]) and _valid_price(close[i]):
                tp[i] = (high[i] + low[i] + close[i]) / 3.0

        pos: Series = [None] * len(bars)
        neg: Series = [None] * len(bars)
        for i in range(1, len(bars)):
            if tp[i] is None or tp[i - 1] is None or not _valid_volume(vol[i]):
                continue
            mf = tp[i] * vol[i]
            if tp[i] > tp[i - 1]:
                pos[i], neg[i] = mf, 0.0
            elif tp[i] < tp[i - 1]:
                pos[i], neg[i] = 0.0, mf
            else:
                pos[i], neg[i] = 0.0, 0.0

        out: Series = [None] * len(bars)
        for i in range(len(bars)):
            if i < n:
                continue
            wp = pos[i - n + 1: i + 1]
            wn = neg[i - n + 1: i + 1]
            if any(v is None for v in wp) or any(v is None for v in wn):
                continue
            sp = sum(wp)
            sn = sum(wn)
            if sp + sn == 0:
                out[i] = 0.0
            else:
                out[i] = 100.0 * sp / (sp + sn)
        return out


class Cntp(Factor):
    factor_id = "G01_cntp_20"
    name = "上涨天数占比"
    category = "趋势与动量"
    params = {"d": 20}
    unit = "0—1"
    source = "Qlib Alpha158 CNTP 分支：Mean($close>Ref($close,1),d)"

    @property
    def lookback(self) -> int:
        return int(self.params["d"]) + 1

    def compute(self, bars):
        d = int(self.params["d"])
        close = _col(bars, "close")
        flag: Series = [None] * len(bars)
        for i in range(1, len(bars)):
            if not _valid_price(close[i]) or not _valid_price(close[i - 1]):
                continue
            flag[i] = 1.0 if close[i] > close[i - 1] else 0.0
        out: Series = [None] * len(bars)
        for i in range(len(bars)):
            if i < d:
                continue
            win = flag[i - d + 1: i + 1]
            if any(v is None for v in win):
                continue
            out[i] = sum(win) / d
        return out


class Adx(Factor):
    """平均趋向指数（趋势强度，不含方向）。B 阶段主策略依赖此因子。"""

    factor_id = "G01_adx_14"
    name = "平均趋向指数 ADX"
    category = "趋势与动量"
    params = {"n": 14}
    unit = "0—100"
    source = "TA-Lib ADX（ta-lib.org/functions/adx）"

    @property
    def lookback(self) -> int:
        # TR 从第 2 条起有效 → 平滑后首个 +DI 在第 n 条（索引 n-1... 实际索引 n）
        # DX 首个在索引 n；ADX 再对 DX 做 n 期 Wilder 平滑 → 首个在索引 2n-1
        # 故需要 2n 条数据
        return 2 * int(self.params["n"])

    def compute(self, bars):
        n = int(self.params["n"])
        high = _col(bars, "high")
        low = _col(bars, "low")
        close = _col(bars, "close")
        L = len(bars)
        out: Series = [None] * L

        tr: Series = [None] * L
        pdm: Series = [None] * L
        ndm: Series = [None] * L

        for i in range(1, L):
            h, l, pc = high[i], low[i], close[i - 1]
            ph, pl = high[i - 1], low[i - 1]
            if not (_valid_price(h) and _valid_price(l) and _valid_price(pc)
                    and _valid_price(ph) and _valid_price(pl)):
                continue
            tr[i] = max(h - l, abs(pc - h), abs(pc - l))
            up_move = h - ph
            down_move = pl - l
            pdm[i] = up_move if (up_move > down_move and up_move > 0) else 0.0
            ndm[i] = down_move if (down_move > up_move and down_move > 0) else 0.0

        str_ = wilder_smooth(tr, n)
        spdm = wilder_smooth(pdm, n)
        sndm = wilder_smooth(ndm, n)

        dx: Series = [None] * L
        for i in range(L):
            if str_[i] is None or spdm[i] is None or sndm[i] is None:
                continue
            if str_[i] == 0:
                continue
            pdi = 100.0 * spdm[i] / str_[i]
            ndi = 100.0 * sndm[i] / str_[i]
            denom = pdi + ndi
            if denom == 0:
                dx[i] = 0.0
            else:
                dx[i] = 100.0 * abs(pdi - ndi) / denom

        # ADX 是对 DX 序列再做 n 期 Wilder 平滑（跳过前导 None）
        valid = [v if v is not None else None for v in dx]
        adx = wilder_smooth(valid, n)
        return adx

    def compute_multi(self, bars):
        """额外给出 +DI / -DI，便于界面展示趋势方向。"""
        n = int(self.params["n"])
        high = _col(bars, "high")
        low = _col(bars, "low")
        close = _col(bars, "close")
        L = len(bars)
        tr: Series = [None] * L
        pdm: Series = [None] * L
        ndm: Series = [None] * L
        for i in range(1, L):
            h, l, pc = high[i], low[i], close[i - 1]
            ph, pl = high[i - 1], low[i - 1]
            if not (_valid_price(h) and _valid_price(l) and _valid_price(pc)
                    and _valid_price(ph) and _valid_price(pl)):
                continue
            tr[i] = max(h - l, abs(pc - h), abs(pc - l))
            up_move = h - ph
            down_move = pl - l
            pdm[i] = up_move if (up_move > down_move and up_move > 0) else 0.0
            ndm[i] = down_move if (down_move > up_move and down_move > 0) else 0.0
        str_ = wilder_smooth(tr, n)
        spdm = wilder_smooth(pdm, n)
        sndm = wilder_smooth(ndm, n)
        pdi_s: Series = [None] * L
        ndi_s: Series = [None] * L
        for i in range(L):
            if str_[i] is None or spdm[i] is None or sndm[i] is None or str_[i] == 0:
                continue
            pdi_s[i] = 100.0 * spdm[i] / str_[i]
            ndi_s[i] = 100.0 * sndm[i] / str_[i]
        return {"value": self.compute(bars), "plus_di": pdi_s, "minus_di": ndi_s}


# ---------------------------------------------------------------- 注册表

FACTOR_CLASSES = [
    MaRatio, EmaRatio, MacdHist, MaxRatio, Roc, Rsi, Rsv,
    Adx, Atr, BbWidth, VmaRatio, Mfi, Cntp,
]

FACTORS: Dict[str, Factor] = {c.factor_id: c() for c in FACTOR_CLASSES}

# 内置因子单独留一份引用，用来判断「这个因子能不能删」
BUILTIN_FACTORS: Dict[str, Factor] = dict(FACTORS)


class FormulaFactor(Factor):
    """由公式配置生成的因子（用户在网页上写的）。

    与内置因子完全同权：compute_all / 因子分析 / 策略条件都能直接用。
    计算委托给 custom_factor，这里只负责把它包成 Factor 的样子。
    """

    def __init__(self, rule: Dict):
        from . import custom_factor as cf
        self.rule = dict(rule)
        self.factor_id = rule["factor_id"]
        self.name = (rule.get("name") or "").strip() or self.factor_id
        self.category = rule.get("category") or "自定义"
        self.formula = rule.get("formula") or ""
        self.unit = rule.get("unit") or "无量纲"
        # source 可能存成 null（前端没填），这时要用默认文案，
        # 否则卡片上会出现「出处：null」
        self.source = (rule.get("source") or "").strip() or "用户自定义公式"
        self._meta = cf.describe(rule)
        self.params = {"formula": self.formula}

    @property
    def lookback(self) -> int:
        return int(self._meta.get("lookback") or 1)

    def compute(self, bars):
        from . import custom_factor as cf
        return cf.compute(bars, self.formula)

    def spec(self) -> Dict[str, object]:
        base = super().spec()
        base["custom"] = True
        base["formula"] = self.formula
        base["fields"] = self._meta.get("fields")
        base["funcs"] = self._meta.get("funcs")
        return base


def get_factor(factor_id: str) -> Factor:
    """返回因子实例的深拷贝，允许调用方安全地覆盖参数。"""
    if factor_id not in FACTORS:
        raise KeyError("未知因子：%s（可选：%s）" % (factor_id, ", ".join(FACTORS)))
    from copy import deepcopy
    return deepcopy(FACTORS[factor_id])


def register_factor(f: Factor) -> None:
    FACTORS[f.factor_id] = f


def unregister_factor(factor_id: str) -> bool:
    """注销一个**自定义**因子。内置因子不可删。"""
    if factor_id in BUILTIN_FACTORS:
        return False
    return FACTORS.pop(factor_id, None) is not None


def is_builtin_factor(factor_id: str) -> bool:
    return factor_id in BUILTIN_FACTORS


def load_custom() -> List[str]:
    """从 config/factors.json 装载自定义因子，返回成功装载的 id。

    单条配置坏了就跳过它继续，不能让一个坏公式导致整个应用起不来。
    但跳过时必须打日志——之前这里 except 后静默 continue，
    把「cf 未导入」这种代码错误也一起吞了，结果是启动正常、
    因子却凭空消失，很难查。
    """
    from . import factor_store
    from . import custom_factor as cf
    ok: List[str] = []
    for raw in factor_store.load_all():
        fid = raw.get("factor_id") or "?"
        try:
            cf.analyze(raw.get("formula") or "")     # 公式必须能解析
            f = FormulaFactor(raw)
        except Exception as e:
            print("[factor] 跳过自定义因子 %s：%s" % (fid, e), file=sys.stderr)
            continue
        if f.factor_id in BUILTIN_FACTORS:
            print("[factor] 跳过 %s：与内置因子重名" % fid, file=sys.stderr)
            continue
        register_factor(f)
        ok.append(f.factor_id)
    return ok


def max_lookback(factor_ids: Sequence[str]) -> int:
    return max((get_factor(f).lookback for f in factor_ids), default=0)


def compute_all(bars: Sequence[Bar], factor_ids: Sequence[str]) -> Dict[str, Series]:
    """批量计算，返回 {factor_id: series}。"""
    return {fid: get_factor(fid).compute(bars) for fid in factor_ids}


def catalog() -> List[Dict[str, object]]:
    """全部因子的规格，供界面展示。"""
    return [f.spec() for f in FACTORS.values()]