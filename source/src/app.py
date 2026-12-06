# -*- coding: utf-8 -*-
"""Web 服务：纯标准库 http.server，无需 Flask/Django。

启动：python src/app.py  然后浏览器打开 http://127.0.0.1:8000
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import traceback
import urllib.parse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from core import runner                                    # noqa: E402
from core import data as data_mod                          # noqa: E402
from core.factors import catalog as factor_catalog         # noqa: E402
from core.factors import get_factor, compute_all           # noqa: E402
from core.factors import load_custom as load_custom_factors  # noqa: E402
from core.factors import is_builtin_factor                 # noqa: E402
from core.factors import register_factor, unregister_factor  # noqa: E402
from core.factors import FormulaFactor                     # noqa: E402
from core import custom_factor as cfx                      # noqa: E402
from core import factor_store as fstore                    # noqa: E402
from core.strategies import catalog as strategy_catalog     # noqa: E402
from core.strategies import get_strategy                    # noqa: E402
from core.strategies import load_custom as load_custom_strategies  # noqa: E402
from core.strategies import is_builtin as strategy_is_builtin      # noqa: E402
from core.strategies import register as register_strategy          # noqa: E402
from core.strategies import unregister as unregister_strategy      # noqa: E402
from core.strategies import CompositeRule                          # noqa: E402
from core import custom_strategy as cs                             # noqa: E402
from core import strategy_store as store                           # noqa: E402
from core import optimize as opt                            # noqa: E402
from core import factor_analysis as fa                      # noqa: E402
from core.decide_factory import (                            # noqa: E402
    GRIDS, ONE_D_GRIDS, default_grid, default_one_d, make_decide,
)
from core import interpret as interp                        # noqa: E402
from core import plain_lang as plain                        # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, ".."))
STATIC_DIR = os.path.join(HERE, "web", "static")
RESULTS_DIR = os.path.join(ROOT, "results")

# 启动即装载用户自定义策略。
# 放在模块级（不是 main 里），这样测试直接 import 本模块时也有一致的策略表，
# 不会出现「跑测试时自定义策略消失」的情况。
try:
    load_custom_strategies()
except Exception:           # 配置文件坏了也不该让服务起不来
    pass

# 自定义因子同样在导入时装载（理由同上）
try:
    load_custom_factors()
except Exception:
    pass
DATA_FILE = os.path.join(ROOT, "data", "510300_daily_qfq.csv")

PORT = int(os.environ.get("PORT", "8000"))

# 运行状态（供前端轮询）
RUN_STATE = {
    "running": False,
    "progress": 0,
    "message": "",
    "last_run_id": None,
    "error": None,
}
RUN_LOCK = threading.Lock()

# 用户关闭「随数据自动刷新首屏」后写这个标记文件。
# 放 results/ 下而不放内存：服务重启后仍记得用户的选择，
# 否则每次重启都会重新开始自动跑，属于替用户做主。
AUTO_OFF_FILE = os.path.join(RESULTS_DIR, ".auto_refresh_off")


def _auto_refresh_disabled() -> bool:
    return os.path.exists(AUTO_OFF_FILE)


def _set_auto_refresh(off: bool):
    if off:
        try:
            with open(AUTO_OFF_FILE, "w", encoding="utf-8") as f:
                f.write("1\n")
        except OSError:
            pass
    else:
        try:
            os.remove(AUTO_OFF_FILE)
        except OSError:
            pass


# ---------------------------------------------------------------- 工具

def _json_bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")


def _list_runs():
    """列出 results/ 下所有运行（不含回收站与分析归档）。"""
    if not os.path.isdir(RESULTS_DIR):
        return []
    # 分析归档目录不是「一次回测」，回收站里的也不该出现在列表
    SKIP = {"_trash", "optimize_robustness", "multi_asset_compare",
            "factor_analysis"}
    out = []
    for name in sorted(os.listdir(RESULTS_DIR), reverse=True):
        if name in SKIP or name.startswith("_"):
            continue
        d = os.path.join(RESULTS_DIR, name)
        if not os.path.isdir(d):
            continue
        rj = os.path.join(d, "run.json")
        if not os.path.exists(rj):
            continue
        try:
            with open(rj, encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            continue
        mtime = os.path.getmtime(rj)
        out.append({
            "run_id": meta.get("run_id", name),
            "strategy_id": meta.get("strategy_id"),
            "purpose": meta.get("purpose"),
            "period": meta.get("period"),
            "status": meta.get("status"),
            "data_type": meta.get("data_type"),
            "note": meta.get("note", ""),
            "mtime": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "_mtime_ts": mtime,
        })
    # 排序依据必须稳：优先用 run_id 里的时间戳，其次文件 mtime。
    # 只用 mtime 不够——解压/拷贝后所有文件同一时刻，顺序就乱了；
    # run_id 带 14 位时间戳（YYYYMMDD_HHMMSS），是记录自身的生成时间。
    def _key(r):
        m = re.search(r"(20\d{6}_\d{6})", r["run_id"] or "")
        stamp = m.group(1) if m else "00000000_000000"
        return (stamp, r.get("_mtime_ts") or 0)

    out.sort(key=_key, reverse=True)
    for r in out:
        r.pop("_mtime_ts", None)
    return out


def _read_csv_rows(path):
    import csv
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


_CSV_CACHE: dict = {}
_CSV_CACHE_LOCK = threading.Lock()
# 缓存条目上限：一次会话里通常只会翻一两条记录，
# 给 40 条足够，超出后按「最久没用」淘汰，避免长时间运行吃内存。
_CSV_CACHE_MAX = 40


def _read_csv_rows_cached(path):
    """带缓存的 CSV 读取，按文件 mtime + size 判断是否失效。

    为什么需要：过程检查页要逐日翻看（上一日/下一日/下笔交易），
    每翻一天都会请求 /api/detail，而它要读 signals.csv（1187 行）、
    positions.csv、trades.csv。实测单次约 29ms，翻 100 天就要 3 秒，
    且耗时随记录变长线性增长。

    为什么用 mtime 而不是「读一次就永久缓存」：
    用户可能重跑同名记录、或用回收站恢复覆盖文件，
    那时内容变了但路径没变。带上 mtime+size 就能自动失效。
    """
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
    except OSError:
        return []
    with _CSV_CACHE_LOCK:
        hit = _CSV_CACHE.get(key)
        if hit is not None:
            # 命中时把 key 移到末尾（近似 LRU）
            _CSV_CACHE.pop(key)
            _CSV_CACHE[key] = hit
            return hit
    rows = _read_csv_rows(path)
    with _CSV_CACHE_LOCK:
        _CSV_CACHE[key] = rows
        if len(_CSV_CACHE) > _CSV_CACHE_MAX:
            # 淘汰最久未使用的（dict 保序，第一个就是最旧的）
            for k in list(_CSV_CACHE.keys())[:len(_CSV_CACHE) - _CSV_CACHE_MAX]:
                _CSV_CACHE.pop(k, None)
    return rows


def _invalidate_csv_cache(path=None):
    """清缓存。删除/移动记录后调用，避免读到已删记录的内容。"""
    with _CSV_CACHE_LOCK:
        if path is None:
            _CSV_CACHE.clear()
        else:
            for k in [k for k in _CSV_CACHE if k[0] == path]:
                _CSV_CACHE.pop(k, None)


def _run_files(run_id: str):
    """一次取出某次运行需要的三张表（带缓存），供 /api/detail 使用。"""
    d = _run_dir(run_id)
    return (
        d,
        _read_csv_rows_cached(os.path.join(d, "signals.csv")),
        _read_csv_rows_cached(os.path.join(d, "positions.csv")),
        _read_csv_rows_cached(os.path.join(d, "trades.csv")),
    )


def _strategy_name(sid):
    """策略 id → 中文名。取不到就退回 id，不允许返回空。"""
    for s in strategy_catalog():
        if s["strategy_id"] == sid:
            return s["name"]
    return sid or "未知策略"


def _asset_name(uni, aid):
    """标的代码 → 中文名（取不到退回代码）。"""
    for a in (uni or {}).get("assets", []):
        if a.get("asset_id") == aid:
            return a.get("name") or aid
    return aid


def _asset_cat(uni, aid):
    """标的代码 → 类别（取不到返回空串，前端会跳过该列内容）。"""
    for a in (uni or {}).get("assets", []):
        if a.get("asset_id") == aid:
            return a.get("category") or ""
    return ""


# 参数键 → 中文名（与前端 PARAM_LABEL 保持一致）
PARAM_CN = {
    "entry_adx": "入场ADX", "exit_adx": "离场ADX",
    "entry_ma": "入场均线", "exit_ma": "离场均线",
    "entry_roc": "入场动量", "entry_gap": "入场门槛", "exit_gap": "离场门槛",
    "oversold": "超卖线", "overbought": "超买线",
    "entry_score": "入场分", "exit_score": "离场分",
    "period": "窗口", "nbdev": "倍数", "fast": "快线", "slow": "慢线",
}


def _pn(v):
    """参数值：整数显示整数，避免 25.00 这种无意义小数。"""
    try:
        f = float(v)
        return str(int(f)) if f == int(f) else ("%g" % f)
    except (TypeError, ValueError):
        return str(v)


def _param_summary(run_id, limit=3):
    """只列出「与策略默认值不同」的参数，如「入场ADX=30」。

    必须和默认值比对：config.json 里会把所有参数都写全，
    早期不比对就全列出来，于是出现「入场均线=1，入场动量=0，入场ADX=25…」
    这种把一堆等于默认值的项也堆在名字里的情况，又长又没信息量。
    真正改变默认值的通常只有一两个，这才是需要看到的信息。

    没有任何改动时返回空串——调用方据此决定不展示参数段。
    """
    p = os.path.join(RESULTS_DIR, run_id, "config.json")
    if not os.path.exists(p):
        return ""
    try:
        with open(p, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        return ""
    st = cfg.get("strategy") or {}
    if not isinstance(st, dict) or not st:
        return ""

    # 取该策略的默认参数做对照；取不到就退化为「全部列出」
    defaults = {}
    try:
        defaults = dict(get_strategy(cfg.get("strategy_id")
                                     or (cfg.get("strategy") or {}).get("id")
                                     or _primary_sid()).params)
    except Exception:
        defaults = {}

    parts = []
    for k, v in st.items():
        if k not in PARAM_CN:
            continue
        dv = defaults.get(k)
        try:
            if dv is not None and abs(float(v) - float(dv)) < 1e-12:
                continue      # 与默认值相同，不必写进名字
        except (TypeError, ValueError):
            pass
        parts.append("%s=%s" % (PARAM_CN[k], _pn(v)))
    if not parts:
        return ""
    tail = "…" if len(parts) > limit else ""
    return "，".join(parts[:limit]) + tail


def _cost_summary(run_id):
    """成本场景差异（佣金/滑点非默认时给出）。"""
    p = os.path.join(RESULTS_DIR, run_id, "config.json")
    if not os.path.exists(p):
        return ""
    try:
        with open(p, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        return ""
    c = cfg.get("costs") or {}
    if not isinstance(c, dict):
        return ""
    cm, sl = c.get("commission_rate"), c.get("slippage_rate")
    if not isinstance(cm, (int, float)) or not isinstance(sl, (int, float)):
        return ""
    if cm == 0 and sl == 0:
        return "零成本"
    if abs(cm - 0.0003) < 1e-12 and abs(sl - 0.0005) < 1e-12:
        return ""      # 等于默认成本，不是区分要素，不写进名字
    return "佣金%.2f‰滑点%.2f%%" % (cm * 1000, sl * 100)


def _short_date(d):
    """2022-01-01 → 22.01.01，用于紧凑显示。"""
    if not d or len(str(d)) < 10:
        return str(d or "?")
    d = str(d)
    return d[2:4] + "." + d[5:7] + "." + d[8:10]


def _run_label(meta, run_id):
    """一条记录的完整可读名：策略名 · 区间 · 参数差异。

    设计目标：**只看名字就知道这是哪次运行**，不需要点进去。
    因此名字必须包含三个要素：
      1. 哪个策略（不同策略同名记录混淆是最常见的困扰）
      2. 哪段区间（同一策略不同区间结果完全不同）
      3. 参数/成本与默认有何不同（同策略同区间的多次运行靠这个区分）

    早期用「主方案」「网页单次运行」这类名字，既看不出策略也看不出区间，
    「网页单次运行」更是完全没有信息量。现在统一为上述三段式。
    """
    sid = meta.get("strategy_id") or ""
    name = _strategy_name(sid)
    per = meta.get("period") or {}
    start, end = per.get("start"), per.get("end")
    seg = "%s~%s" % (_short_date(start), _short_date(end)) if start and end else "区间未知"

    bits = [name, seg]
    ps = _param_summary(run_id)
    cs = _cost_summary(run_id)
    if ps:
        bits.append(ps)
    if cs:
        bits.append(cs)
    # 成本敏感性批次里三档并列，若某一档不标成本就会与其它档混淆，
    # 此时给默认成本也补上标签
    bk, _, _ = _batch_of(meta, run_id)
    if not cs and str(bk).startswith("cost_"):
        bits.append("基准成本")
    return " · ".join(bits)


def _batch_of(meta, run_id):
    """判断一条记录属于哪一批实验。

    一次命令会产出多条记录（--all 出 6 条策略、--extra 出 6 条成本/阈值），
    它们共享同一个时间戳前缀，应当折叠成一组，否则总览页会被碎片记录淹没。

    注意：这里**只做「同类归组」**，不再区分「主方案 / 网页单次运行」这类
    与报告绑定的身份。本系统是通用回测工具，任何一次运行都同等地位。

    返回值：(批次键, 批次中文名, 批次内角色)
    """
    note = meta.get("note") or ""
    m = re.search(r"(20\d{6}_\d{6})(?:_([a-z0-9_]+))?$", run_id)
    stamp = m.group(1) if m else run_id
    suffix = (m.group(2) if m else "") or ""

    if meta.get("purpose") == "sample_check":
        return ("sample_check", "基准样本核对", "唯一")
    if "全部策略横向对比" in note or suffix == "all":
        return ("all_%s" % stamp, "多策略横向对比", "策略之一")
    if "成本场景" in note or suffix.startswith("cost_"):
        return ("cost_%s" % stamp, "成本敏感性", suffix.replace("cost_", ""))
    if "ADX 入场阈值" in note or re.match(r"^adx\d+$", suffix):
        return ("adx_%s" % stamp, "ADX 阈值敏感性", suffix)
    if "参数敏感性" in note:
        return ("sens_%s" % stamp, "参数敏感性", suffix or run_id[-6:])
    # 其余一律是普通回测（含命令行 --main 与网页发起的单次运行），
    # 同一次命令产出的多条共享时间戳，因此按时间戳归组
    return ("run_%s" % stamp, "单次回测", "唯一")


def _params_brief(run_id):
    """兼容旧字段：与 _param_summary 同义，仅保留参数差异部分。"""
    return _param_summary(run_id)


def _expected_last_trading_day(last_date=None):
    """推算「今天最应该拿到哪一天的日线」，并说明原因。

    用途：区分「数据真的缺了」和「今天本来就没有新行情」。
    周末看数据时，「距今 1 天」会让读者以为漏取了一天，
    实际上周五收盘后就是最新状态。

    只按周末推算，不含法定节假日——硬编码节假日会过期，
    农历春节、国庆每年都不一样，写死反而会长期报错。
    遇到长假会显示「落后」，这属于可接受的保守提示。

    返回 (expect_date, reason)，reason 用于前端文案与提示。
    """
    now = datetime.now()
    today = now.date()
    wd = today.weekday()   # 0=周一 … 6=周日

    if wd == 5:            # 周六
        return ((today - timedelta(days=1)).isoformat(),
                "今天周六，最近一个交易日是周五，数据已是最新")
    if wd == 6:            # 周日
        return ((today - timedelta(days=2)).isoformat(),
                "今天周日，最近一个交易日是周五，数据已是最新")
    # 工作日：当天收盘后（15:00 之后）理论上应有当天数据
    if now.hour >= 15:
        return today.isoformat(), "今天已收盘，应可取得当日数据"
    # 盘中或盘前：上一交易日才是完整数据
    return ((today - timedelta(days=1 if wd > 0 else 3)).isoformat(),
            "今天尚未收盘，最新完整数据为上一交易日")


def _sample_check_brief():
    rid = "b_sample_replay_001"
    d = os.path.join(RESULTS_DIR, rid)
    if not os.path.isdir(d):
        return None
    try:
        rows = _read_csv_rows(os.path.join(d, "metrics.csv"))
    except Exception:
        return None
    bench = next((r for r in rows if r.get("series_id") == "benchmark"), None)
    if not bench:
        return None
    return {
        "run_id": rid,
        "quantity": _num(bench.get("final_quantity")),
        "commission": _num(bench.get("total_commission")),
    }


def _run_summary(run_id):
    """只读 metrics.csv 的第一行（策略本身），供总览页 KPI 使用。

    比 api_result 轻得多：不读 equity/trades/signals，避免首页拉几千行。
    """
    d = _run_dir(run_id)
    rows = _read_csv_rows(os.path.join(d, "metrics.csv"))
    out = {}
    for r in rows:
        sid = r.get("series_id")
        out[sid] = {k: _num(v) for k, v in r.items() if k != "series_id"}
    return out


def _pick_main_run(runs):
    """挑出「首屏展示」的那次运行。

    首屏要回答的是「**主策略**表现如何」，所以必须优先取主策略的记录。
    之前只看「区间是否用满 + 时间最新」，导致随手跑一次别的策略
    （尤其是新建的自定义策略），首屏就换成了那个策略的数字——
    与「主页展示主策略」的预期不符。

    规则按优先级：
      1. 必须是主策略（settings.primary_strategy）的记录
      2. 排除实验类记录（成本/阈值/多策略对比/基准核对）——
         这些是特定条件下的检验，不代表常规表现
      3. 优先「数据区间用满」的那次（end 最接近数据最新日）
      4. 同条件下取最新

    主策略一次都没跑过时，才退回「任意策略的最近一次」，
    并在返回值之外由调用方标注这是兜底（避免页面空着）。
    """
    def is_experiment(r):
        return (str(r["run_id"]).endswith("_all")
                or "_cost_" in r["run_id"] or "_adx" in r["run_id"]
                or r.get("purpose") == "sample_check")

    primary = _primary_sid()

    def pick(pool):
        if not pool:
            return None
        # 数据最新日，用于判断哪次「用满了区间」
        try:
            rows = data_mod.load_csv(DATA_FILE)
            data_last = rows[-1]["date"] if rows else ""
        except Exception:
            data_last = ""

        def score(r):
            per = r.get("period") or {}
            end = str(per.get("end") or "")
            used_max = 1 if (data_last and end == data_last) else 0
            return (used_max, str(r.get("mtime") or ""))

        return max(pool, key=score)

    # ① 主策略的常规记录
    own = [r for r in runs
           if r.get("strategy_id") == primary and not is_experiment(r)]
    if own:
        return pick(own)
    # ② 主策略的实验类记录（总比展示别的策略强）
    own_all = [r for r in runs if r.get("strategy_id") == primary]
    if own_all:
        return pick(own_all)
    # ③ 主策略没跑过：退回任意策略的常规记录
    others = [r for r in runs if not is_experiment(r)] or list(runs)
    return pick(others)


def _run_dir(run_id: str) -> str:
    """解析运行目录，并挡住路径穿越。

    原来这里直接 os.path.join(RESULTS_DIR, run_id) 就返回了，
    于是 run_id="../../" 会指到 results 之外（甚至整个盘），
    报错信息里还会把服务器绝对路径打印出来。
    _safe_run_id 原来只用在删除接口，读取接口漏了——这里补上。
    """
    rid = _safe_run_id(run_id)
    d = os.path.join(RESULTS_DIR, rid)
    # realpath 后再校验一次：防符号链接把结果指到外面
    real = os.path.realpath(d)
    base = os.path.realpath(RESULTS_DIR)
    if not (real == base or real.startswith(base + os.sep)):
        raise ValueError("非法的 run_id")
    if not os.path.isdir(real):
        raise FileNotFoundError("运行不存在：%s" % rid)
    return real


# ---------------------------------------------------------------- 记录删除
TRASH_DIR = os.path.join(RESULTS_DIR, "_trash")


def _safe_run_id(run_id) -> str:
    """校验 run_id 只指向 results/ 下的直接子目录。

    必须挡住 ../、绝对路径、盘符等写法，否则一个 DELETE 请求就能删到
    results 之外（数据文件、源码）。这是删除类接口的第一道闸门。
    """
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("缺少 run_id")
    rid = run_id.strip()
    if rid in (".", "..", "_trash"):
        raise ValueError("非法的 run_id")
    if os.path.isabs(rid) or "/" in rid or "\\" in rid or ":" in rid:
        raise ValueError("非法的 run_id")
    if rid.startswith(".") or rid.startswith("_"):
        raise ValueError("非法的 run_id")
    target = os.path.realpath(os.path.join(RESULTS_DIR, rid))
    base = os.path.realpath(RESULTS_DIR)
    if os.path.dirname(target) != base:
        raise ValueError("非法的 run_id")
    return rid


def _latest_all_batch():
    """报告 3.3 节六策略表实际取用的 _all 批次（时间戳）。

    报告按 run_id 时间戳分批、选最新且 6 个策略齐全的一批。
    这里用同样的规则算出批次号，供「是否被引用」判断共用，
    避免界面标记与报告实际取数不一致。
    """
    import glob
    from core.strategies import catalog as _scat
    want = len(_scat())
    batches = {}
    for d in glob.glob(os.path.join(RESULTS_DIR, "*_all")):
        m = re.search(r"_(\d{8}_\d{6})_all$", os.path.basename(d))
        if not m:
            continue
        try:
            rows = _read_csv_rows(os.path.join(d, "metrics.csv"))
            n = sum(1 for r in rows if r.get("series_id") != "benchmark")
        except (OSError, KeyError):
            continue
        batches.setdefault(m.group(1), 0)
        batches[m.group(1)] = max(batches[m.group(1)], n)
    if not batches:
        return None
    full = [b for b, n in batches.items() if n >= want]
    return max(full) if full else max(batches)


def _latest_main_run():
    """报告实际取用的主方案记录：*_main 里排序最后一条。

    与 build_c_pdf.py 的 load_run("*_main") 保持一致，
    否则界面会把早期重复跑也标成「被引用」。
    """
    import glob
    ds = sorted(glob.glob(os.path.join(RESULTS_DIR, "*_main")))
    return os.path.basename(ds[-1]) if ds else None


def _is_protected(run_id) -> bool:
    """该记录是否直接支撑报告里的某个数字。

    只标真正被取用的：B 样本复算（第2章）、主方案（第3章）、
    成本与 ADX 阈值场景（第4章）、六策略对比（3.3节，仅最新那批）。
    「历史主方案」「网页单次运行」「参数敏感性」「旧批 _all」不对应
    报告数字，标上会让提醒失去意义——标得太多等于没标。
    """
    rid = str(run_id)
    if rid == "b_sample_replay_001":
        return True
    # 成本三场景：报告表 7 逐条取用
    if "_cost_" in rid:
        return True
    # ADX 阈值场景：报告只取 adx20 与 adx30 两条
    if rid.endswith("_adx20") or rid.endswith("_adx30"):
        return True
    # README「七、结果怎么看」引用了 ADX=32 的 -4.08%，唯一来源是这条
    if rid.endswith("_220002"):
        return True
    # 主方案：报告只取排序最后那条，早期重复跑可删
    if rid.endswith("_main"):
        return rid == _latest_main_run()
    if rid.endswith("_all"):
        # 只有报告实际取用的那一批才算被引用，旧批可删
        m = re.search(r"_(\d{8}_\d{6})_all$", rid)
        return bool(m and m.group(1) == _latest_all_batch())
    return False


def _delete_run(run_id, to_trash=True):
    """删除一次运行。默认移入 results/_trash/ 而非彻底删除。

    回测目录一旦删掉无法重建（除非重跑，而重跑未必落在同一区间），
    所以走软删除：列表里不再显示，文件仍在 _trash 下可找回。
    """
    rid = _safe_run_id(run_id)
    src = os.path.join(RESULTS_DIR, rid)
    if not os.path.isdir(src):
        raise FileNotFoundError("运行不存在：%s" % rid)

    if not to_trash:
        shutil.rmtree(src)
        # 目录没了，缓存里可能还留着它的 CSV 内容 → 清掉
        _invalidate_csv_cache()
        return {"deleted": rid, "mode": "purge"}

    os.makedirs(TRASH_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = os.path.join(TRASH_DIR, "%s__%s" % (rid, stamp))
    shutil.move(src, dst)
    _invalidate_csv_cache()
    return {"deleted": rid, "mode": "trash",
            "trash_name": os.path.basename(dst)}


def _list_trash():
    if not os.path.isdir(TRASH_DIR):
        return []
    out = []
    for name in sorted(os.listdir(TRASH_DIR), reverse=True):
        p = os.path.join(TRASH_DIR, name)
        if not os.path.isdir(p):
            continue
        try:
            size = sum(os.path.getsize(os.path.join(r, f))
                       for r, _, fs in os.walk(p) for f in fs)
        except OSError:
            size = 0
        out.append({"trash_name": name, "size": size,
                    "mtime": datetime.fromtimestamp(
                        os.path.getmtime(p)).strftime("%Y-%m-%d %H:%M:%S")})
    return out


def _num(x):
    if x in (None, "", "NA"):
        return x
    try:
        return float(x)
    except (TypeError, ValueError):
        return x


# ---------------------------------------------------------------- 分析辅助

UNIVERSE_FILE = os.path.join(ROOT, "data", "universe.json")


def _load_universe():
    if not os.path.exists(UNIVERSE_FILE):
        return {"assets": [], "common_range": None}
    with open(UNIVERSE_FILE, encoding="utf-8") as f:
        uni = json.load(f)
    # 逐只核对实际文件，避免清单与磁盘不一致（例如只更新了部分标的）
    for a in uni.get("assets", []):
        p = os.path.join(ROOT, "data", "etf_%s.csv" % a["asset_id"])
        if not os.path.exists(p):
            a["file_ok"] = False
            continue
        try:
            rows = data_mod.load_csv(p)
            a["file_ok"] = True
            a["actual_rows"] = len(rows)
            a["actual_last"] = rows[-1]["date"] if rows else None
        except Exception:
            a["file_ok"] = False
    last_dates = {a.get("actual_last") for a in uni.get("assets", []) if a.get("file_ok")}
    uni["aligned"] = (len(last_dates) == 1)
    uni["actual_last"] = (last_dates.pop() if len(last_dates) == 1 else None)
    return uni


def _bars_for(asset_id: str, start: str, end: str, warmup: int = 60):
    """读取某标的的数据，并补齐预热期。"""
    path = os.path.join(ROOT, "data", "etf_%s.csv" % asset_id)
    if not os.path.exists(path):
        path = DATA_FILE
    rows = data_mod.load_csv(path)
    bars = data_mod.add_warmup(rows, start, warmup)
    return [b for b in bars if b["date"] <= end]


# 运行产物的展示顺序与用途说明。
# 顺序刻意不按字母：先看 config/run（这次跑的什么），再看 metrics（结果），
# 然后是逐日明细，最后是原始记录。字母序会把 config 和 equity 交错排，
# 读者得自己在脑子里重新归类。
_FILE_INFO = [
    ("config.json", "本次回测的完整配置快照：策略、参数、区间、成本、账户",
     "json"),
    ("run.json", "运行元数据：数据版本、执行规则、环境、产出清单", "json"),
    ("metrics.csv", "汇总指标：累计/年化收益、回撤、夏普、卡玛、成本（每行一条曲线）",
     "csv"),
    # 注意：equity.csv 里策略与基准两条序列是**交叉存放**的，
    # 所以行数约等于「交易日 × 2」。不写清楚，读者看到 2384 行
    # 会以为区间有 2384 个交易日（实际 1192 天），或者以为文件重复了。
    ("equity.csv", "逐日净值与权益：每一天的净值、现金、持仓、市值"
                   "（策略与基准两条序列交叉存放，行数约为交易日数的 2 倍）", "csv"),
    ("positions.csv", "逐日持仓状态：是否持仓、份数、现金、权益", "csv"),
    ("signals.csv", "逐日信号：当日因子值、决策前状态、目标状态、决策理由", "csv"),
    ("trades.csv", "逐笔成交：信号日、成交日、动作、数量、价格、费用", "csv"),
]
_FILE_DESC = {n: (d, k) for n, d, k in _FILE_INFO}
_FILE_ORDER = {n: i for i, (n, _, _) in enumerate(_FILE_INFO)}


def _file_meta(run_dir: str):
    """运行产物的清单：名称、用途、大小、行数，按固定逻辑顺序返回。"""
    try:
        names = [n for n in os.listdir(run_dir)
                 if os.path.isfile(os.path.join(run_dir, n))]
    except OSError:
        return []
    out = []
    for n in names:
        p = os.path.join(run_dir, n)
        try:
            size = os.path.getsize(p)
        except OSError:
            size = None
        desc, kind = _FILE_DESC.get(n, ("", "other"))
        # CSV 的行数（含表头）给读者一个「数据量」的概念
        rows = None
        if kind == "csv":
            try:
                with open(p, encoding="utf-8") as f:
                    rows = max(0, sum(1 for _ in f) - 1)
            except OSError:
                rows = None
        out.append({
            "name": n,
            "desc": desc,
            "kind": kind,
            "size": size,
            "rows": rows,
            "known": n in _FILE_DESC,
        })
    # 已知文件按预设顺序在前，未知文件（用户自己放进去的）按名排在后面
    out.sort(key=lambda x: (0 if x["known"] else 1,
                            _FILE_ORDER.get(x["name"], 99), x["name"]))
    return out


def _primary_sid() -> str:
    """当前主策略的 id。

    原来 6 处代码各自写死 'g01_multi_trend'，用户换了主策略也不生效。
    统一从这里取：settings.json 里存的选择，若指向的策略已不存在
    （比如自定义策略被删了），自动退回内置默认值，避免整页报错。
    """
    try:
        sid = store.get_primary()
    except Exception:
        return store.DEFAULT_PRIMARY
    try:
        get_strategy(sid)          # 确认它还在注册表里
        return sid
    except Exception:
        return store.DEFAULT_PRIMARY


def _sid_or_primary(v) -> str:
    """参数里给了就用，没给就用主策略。

    给了但不存在时抛 ValueError（→ 400），而不是让 KeyError 冒到
    兜底分支变成 500。原来 `strategy_id=bogus` 会回
    "KeyError: '未知策略：bogus（可选：g01_multi_trend, ...）'"——
    既把内部异常类型和全部可选 id 泄露给前端，措辞也像程序崩了。
    自定义策略被删后，浏览器缓存的旧页面仍会用旧 id 请求，这条路径很常见。
    """
    sid = (v or "").strip() or _primary_sid()
    try:
        get_strategy(sid)
    except KeyError:
        raise ValueError("没有这个策略：%s（可能已被删除，请重新选择）" % sid)
    return sid


def _asset_last_date(asset_id: str):
    """某标的本地数据的最后一个交易日。取不到返回 None。

    与主数据 DATA_FILE 不同，检验样本各有自己的 csv，
    区间默认值要按「这个标的自己的末日」算，不能用 510300 的日子。
    """
    for p in (os.path.join(ROOT, "data", "etf_%s.csv" % asset_id), DATA_FILE):
        if not os.path.exists(p):
            continue
        try:
            rows = data_mod.load_csv(p)
            return rows[-1]["date"] if rows else None
        except Exception:
            continue
    return None


def _check_date(v, label):
    """校验并返回 YYYY-MM-DD 日期字符串，非法值抛 ValueError。

    分析页（稳健性 / 因子分析）原来完全没校验日期：
    `end=abc` 会被原样塞进 `d <= end` 的字符串比较里——
    'abc' 大于任何 '2026-xx-xx'，于是区间被当成「到今天」，
    而页面状态行照样回显「区间 2022-01-01 ~ abc」。
    既算错了又说了假话，所以统一在这里拦下来。
    """
    s = str(v or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        raise ValueError("%s日期格式应为 YYYY-MM-DD，实际是「%s」" % (label, s))
    try:
        datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        raise ValueError("%s日期不存在：%s" % (label, s))
    return s


def _check_asset(asset_id: str) -> str:
    """校验标的存在，返回标准 asset_id。

    `_bars_for` 在找不到 data/etf_<id>.csv 时会**静默退回 510300**，
    于是 `asset=999999` 能跑出一份完整结果，页面上却写着 999999——
    数字全部来自沪深300ETF 却贴着别的代码，比报错危险得多。
    多标的页自己会做校验，稳健性与因子分析这两页原来漏了。
    """
    a = str(asset_id or "").strip()
    if not a:
        return "510300"
    if not re.match(r"^[0-9A-Za-z_]{1,16}$", a):
        raise ValueError("标的代码不合法：「%s」" % a)
    if os.path.exists(os.path.join(ROOT, "data", "etf_%s.csv" % a)):
        return a
    # 允许 510300 用主数据文件（历史上两者内容相同）
    if a == "510300" and os.path.exists(DATA_FILE):
        return a
    raise ValueError("没有这个标的的本地数据：%s（可用标的见 data/etf_*.csv）" % a)


def _clamp_int(raw, lo, hi, default, label):
    """把查询参数转成 [lo, hi] 内的整数。

    前端 number 输入框的 min/max 只是提示，用户可以直接改地址栏。
    原来 `n_sims=-5` 能让接口跑完并回显「共重采样 -5 次」，
    `window=0` 会 ZeroDivisionError、`forward=-1` 会 IndexError（都成 500）。
    越界值一律夹到边界，非数字由 int() 抛 ValueError（回 400）。
    """
    try:
        n = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError("%s 必须是整数，实际是「%s」" % (label, raw))
    return max(lo, min(hi, n))


def _clean(obj):
    """把 NaN/Inf/字符串 'NA' 统一转成 None，保证 JSON 合法且前端好判断。

    指标计算在样本不足或零波动时会返回字符串 'NA'（如夏普），
    若原样透传，前端 Number('NA') 会得到 NaN 并显示成 "NaN"。
    """
    import math
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, str) and obj.strip().upper() in ("NA", "NAN", "INF", "-INF"):
        return None
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    return obj


# ---------------------------------------------------------------- 后台运行

def _do_run(config: dict):
    with RUN_LOCK:
        RUN_STATE.update({"running": True, "progress": 5,
                          "message": "读取数据…", "error": None})
    try:
        with RUN_LOCK:
            RUN_STATE.update({"progress": 25, "message": "计算因子…"})
        res = runner.run(config, verbose=False)
        with RUN_LOCK:
            RUN_STATE.update({
                "running": False, "progress": 100,
                "message": "完成", "last_run_id": res["run_id"],
            })
    except Exception as e:
        with RUN_LOCK:
            RUN_STATE.update({
                "running": False, "progress": 0,
                "message": "失败", "error": "%s: %s" % (type(e).__name__, e),
            })
        traceback.print_exc()


# ---------------------------------------------------------------- 路由

class Handler(BaseHTTPRequestHandler):
    server_version = "G01Backtest/2.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (datetime.now().strftime("%H:%M:%S"),
                                        fmt % args))

    # ---- 响应helper
    def _client_gone(self, e):
        """浏览器在响应发出前就断开（关页面 / 刷新 / 截图后立即退出）。

        这不是程序错误：AI 解读是耗时请求，用户中途关页很常见。
        单独处理可避免控制台刷出一大段 traceback，答辩演示时更干净。
        """
        return isinstance(e, (ConnectionAbortedError, ConnectionResetError,
                              BrokenPipeError))

    def send_json(self, obj, status=200):
        body = _json_bytes(obj)
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except OSError as e:
            if self._client_gone(e):
                return
            raise

    def send_text(self, text, status=200, ctype="text/plain; charset=utf-8"):
        body = text.encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError as e:
            if self._client_gone(e):
                return
            raise

    def send_file(self, path):
        if not os.path.exists(path):
            self.send_text("404 Not Found", 404)
            return
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",
                                                  "application/json"):
            ctype += "; charset=utf-8"
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        try:
            if path in ("/", "/index.html"):
                self.send_file(os.path.join(STATIC_DIR, "index.html"))
                return
            if path.startswith("/static/"):
                rel = path[len("/static/"):]
                safe = os.path.normpath(rel).replace("\\", "/")
                if safe.startswith(".."):
                    self.send_text("403", 403)
                    return
                self.send_file(os.path.join(STATIC_DIR, safe))
                return

            # ---- API
            if path == "/api/meta":
                self.send_json(self.api_meta())
                return
            if path == "/api/factors":
                # 合并通俗说明，供非专业读者理解
                # used_by 由策略定义反查，前端据此标注「未进策略」，
                # 避免在文案里写死数量而与代码脱节
                usage = {}
                for s in strategy_catalog():
                    for fid in s.get("factor_ids") or []:
                        usage.setdefault(fid, []).append(s["strategy_id"])
                fs = []
                for f in factor_catalog():
                    d = dict(f)
                    d["plain"] = plain.factor_plain(f["factor_id"])
                    d["cat_plain"] = plain.category_plain(f["category"])
                    d["used_by"] = usage.get(f["factor_id"], [])
                    # builtin 决定前端是否显示「删除」；
                    # 自定义因子没有通俗说明，前端要退回显示公式
                    d["builtin"] = is_builtin_factor(f["factor_id"])
                    fs.append(d)
                used_n = sum(1 for x in fs if x["used_by"])
                self.send_json({"factors": fs,
                                "categories": plain.CATEGORY_PLAIN,
                                "coverage": {"total": len(fs),
                                             "used": used_n,
                                             "unused": len(fs) - used_n}})
                return
            if path == "/api/factor_ops":
                # 公式 DSL 的可用字段与函数，前端据此给出可点的速查表
                self.send_json({
                    "fields": [{"key": k, "label": v}
                               for k, v in cfx.FIELDS.items()],
                    "funcs": [{"key": k, "min_args": lo, "max_args": hi, "desc": d}
                              for k, (lo, hi, d) in cfx.FUNCS.items()],
                    "max_window": cfx.MAX_WINDOW,
                    "prefix": cfx.CUSTOM_PREFIX,
                    "categories": sorted(set(
                        f["category"] for f in factor_catalog())),
                })
                return
            if path == "/api/strategies":
                ss = []
                for s in strategy_catalog():
                    d = dict(s)
                    d["plain"] = plain.strategy_plain(s["strategy_id"])
                    # builtin 决定前端是否显示「删除」按钮；
                    # 自定义策略的 rule/entry/exit 由 CompositeRule.spec() 带出，供编辑回填
                    d["builtin"] = strategy_is_builtin(s["strategy_id"])
                    ss.append(d)
                self.send_json({"strategies": ss,
                                "primary": _primary_sid()})
                return
            if path == "/api/strategy_ops":
                # 算子与逻辑的可用选项，前端下拉直接取，避免两边各写一份中文
                self.send_json({
                    "ops": [{"key": k, "label": v["label"], "sym": v["sym"]}
                            for k, v in cs.OPS.items()],
                    "logic": [{"key": "all", "label": "全部满足"},
                              {"key": "any", "label": "任一满足"}],
                    "custom_prefix": cs.CUSTOM_PREFIX,
                })
                return
            if path == "/api/runs":
                runs = _list_runs()
                main = _pick_main_run(runs)
                for r in runs:
                    bk, bn, role = _batch_of(r, r["run_id"])
                    r["batch_key"] = bk
                    r["batch_name"] = bn
                    r["batch_role"] = role
                    # 选择器要显示「哪次、改了什么」，故一并给出参数与保护标记
                    r["label"] = _run_label(r, r["run_id"])
                    r["params_brief"] = _params_brief(r["run_id"])
                    # 报告绑定概念已移除：不再区分「报告引用」「报告口径」
                    r["protected"] = False
                    r["is_report_main"] = False
                self.send_json({"runs": runs})
                return
            if path == "/api/overview":
                self.send_json(self.api_overview())
                return
            if path == "/api/trash":
                self.send_json({"trash": _list_trash()})
                return
            if path == "/api/status":
                with RUN_LOCK:
                    self.send_json(dict(RUN_STATE))
                return
            if path == "/api/result":
                self.send_json(self.api_result(qs.get("run_id", [None])[0]))
                return
            if path == "/api/export":
                # 结果导出页只用到「运行身份 + 配置 + 文件清单」，
                # 不需要 equity/trades/signals 几千行。
                # 原来它复用 /api/result，单次响应 868 KB，其中 99% 被丢弃。
                self.send_json(self.api_export(qs.get("run_id", [None])[0]))
                return
            if path == "/api/detail":
                self.send_json(self.api_detail(qs.get("run_id", [None])[0],
                                               qs.get("date", [None])[0]))
                return
            if path == "/api/data_preview":
                self.send_json(self.api_data_preview())
                return
            if path == "/api/universe":
                self.send_json(_load_universe())
                return
            if path == "/api/param_by_asset":
                # 六只标的各自独立选出的最优参数，用于说明「参数不可跨资产迁移」
                p = os.path.join(ROOT, "results", "optimize_robustness",
                                 "param_by_asset.json")
                if not os.path.exists(p):
                    self.send_json({"rows": [], "missing": True})
                    return
                with open(p, encoding="utf-8") as f:
                    self.send_json(json.load(f))
                return
            if path == "/api/interpret/status":
                self.send_json(interp.status())
                return
            if path == "/api/grids":
                self.send_json({"grids": GRIDS, "one_d": ONE_D_GRIDS})
                return
            if path == "/api/optimize":
                self.send_json(self.api_optimize(qs))
                return
            if path == "/api/robustness":
                self.send_json(self.api_robustness(qs))
                return
            if path == "/api/factor_analysis":
                self.send_json(self.api_factor_analysis(qs))
                return
            if path == "/api/multi_asset":
                self.send_json(self.api_multi_asset(qs))
                return
            if path == "/api/run_multi":
                self.send_json(self.api_run_multi(qs))
                return
            if path == "/api/download":
                self.send_download(qs.get("run_id", [None])[0],
                                   qs.get("file", [None])[0])
                return

            self.send_text("404 Not Found", 404)
        except ValueError as e:
            # GET 侧原来只有 FileNotFoundError 与兜底 Exception，
            # 参数/校验类的 ValueError 全被当成 500「服务器内部错误」，
            # 还会把 traceback 打到日志里。do_POST 一直是对的，GET 漏了。
            # ValueError 表示「请求本身有问题」，应回 400。
            self.send_json({"error": str(e)}, 400)
        except FileNotFoundError as e:
            self.send_json({"error": str(e)}, 404)
        except Exception as e:
            traceback.print_exc()
            self.send_json({"error": "%s: %s" % (type(e).__name__, e)}, 500)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            self.send_json({"error": "请求体不是合法 JSON"}, 400)
            return

        try:
            if parsed.path == "/api/run":
                with RUN_LOCK:
                    if RUN_STATE["running"]:
                        self.send_json({"error": "已有运行在进行中"}, 409)
                        return
                cfg = self._build_config(payload)
                t = threading.Thread(target=_do_run, args=(cfg,), daemon=True)
                t.start()
                self.send_json({"started": True, "config": cfg})
                return
            if parsed.path == "/api/refresh_headline":
                # 用首屏那次回测的原配置 + 最新结束日重跑，让总览跟着数据走
                out, code = self.api_refresh_headline()
                self.send_json(out, code)
                return
            if parsed.path == "/api/auto_refresh":
                # 开关「随数据自动刷新首屏」
                _set_auto_refresh(bool(payload.get("off")))
                self.send_json({"ok": True, "auto_off": _auto_refresh_disabled()})
                return
            if parsed.path == "/api/refresh_data":
                self.api_refresh_data()
                return
            if parsed.path == "/api/interpret":
                self.send_json(self.api_interpret(payload))
                return
            if parsed.path == "/api/factor_save":
                self.send_json(self.api_factor_save(payload))
                return
            if parsed.path == "/api/factor_delete":
                self.send_json(self.api_factor_delete(payload))
                return
            if parsed.path == "/api/factor_preview":
                self.send_json(self.api_factor_preview(payload))
                return
            if parsed.path == "/api/strategy_save":
                self.send_json(self.api_strategy_save(payload))
                return
            if parsed.path == "/api/strategy_delete":
                self.send_json(self.api_strategy_delete(payload))
                return
            if parsed.path == "/api/strategy_primary":
                self.send_json(self.api_strategy_primary(payload))
                return
            if parsed.path == "/api/strategy_preview":
                self.send_json(self.api_strategy_preview(payload))
                return
            if parsed.path == "/api/trash_restore":
                self.send_json(self.api_trash_restore(payload))
                return
            if parsed.path == "/api/trash_purge":
                self.send_json(self.api_trash_purge(payload))
                return
            self.send_text("404 Not Found", 404)
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
        except FileNotFoundError as e:
            self.send_json({"error": str(e)}, 404)
        except Exception as e:
            traceback.print_exc()
            self.send_json({"error": "%s: %s" % (type(e).__name__, e)}, 400)

    def do_DELETE(self):
        """删除一次运行。query: ?run_id=xxx&purge=1

        默认软删除（移入 results/_trash/），purge=1 才彻底删除。
        删除属于不可逆操作，前端必须二次确认；后端仍做严格校验，
        防止构造请求删到 results 之外。
        """
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            if parsed.path != "/api/run":
                self.send_text("404 Not Found", 404)
                return
            rid = (qs.get("run_id") or [""])[0]
            purge = (qs.get("purge") or ["0"])[0] in ("1", "true", "yes")
            if RUN_STATE.get("running"):
                self.send_json({"error": "回测运行中，暂不能删除记录"}, 409)
                return
            with RUN_LOCK:
                info = _delete_run(rid, to_trash=not purge)
            self.send_json(info)
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
        except FileNotFoundError as e:
            self.send_json({"error": str(e)}, 404)
        except Exception as e:
            traceback.print_exc()
            self.send_json({"error": "%s: %s" % (type(e).__name__, e)}, 500)

    def api_trash_restore(self, payload):
        """从回收站恢复一条记录。"""
        name = (payload.get("trash_name") or "").strip()
        if not name or "/" in name or "\\" in name or ".." in name:
            raise ValueError("非法的 trash_name")
        src = os.path.join(TRASH_DIR, name)
        if not os.path.isdir(src):
            raise FileNotFoundError("回收站中没有该记录：%s" % name)
        # 原名在 "__" 之前；若已存在同名目录则加后缀避免覆盖
        rid = name.split("__")[0]
        dst = os.path.join(RESULTS_DIR, rid)
        if os.path.exists(dst):
            dst = os.path.join(RESULTS_DIR, "%s_restored_%s"
                               % (rid, datetime.now().strftime("%H%M%S")))
        shutil.move(src, dst)
        _invalidate_csv_cache()
        return {"restored": os.path.basename(dst)}

    def api_trash_purge(self, payload):
        """彻底删除回收站中的记录（不可恢复）。"""
        name = (payload.get("trash_name") or "").strip()
        if not name:
            # 空表示清空整个回收站。
            # Windows 下 rmtree 可能因文件句柄未释放抛 PermissionError；
            # 直接抛会让连接被重置（前端表现为请求失败但进程还活着）。
            # 这里逐个删目录并容忍个别失败，最后如实报告剩余数量。
            if os.path.isdir(TRASH_DIR):
                for item in os.listdir(TRASH_DIR):
                    p = os.path.join(TRASH_DIR, item)
                    try:
                        if os.path.isdir(p):
                            shutil.rmtree(p, ignore_errors=True)
                        else:
                            os.remove(p)
                    except OSError:
                        pass
                # 若已清空则连目录一起收掉，保持 results/ 干净
                try:
                    if not os.listdir(TRASH_DIR):
                        os.rmdir(TRASH_DIR)
                except OSError:
                    pass
            _invalidate_csv_cache()
            left = len(_list_trash())
            return {"purged": "all", "remaining": left}
        if "/" in name or "\\" in name or ".." in name:
            raise ValueError("非法的 trash_name")
        src = os.path.join(TRASH_DIR, name)
        if not os.path.isdir(src):
            raise FileNotFoundError("回收站中没有该记录：%s" % name)
        # 同清空逻辑：Windows 下可能因句柄未释放失败，容忍并如实回报
        shutil.rmtree(src, ignore_errors=True)
        if os.path.isdir(src):
            raise OSError("删除未完成，可能有文件被占用，请稍后重试")
        _invalidate_csv_cache()
        return {"purged": name}

    def api_interpret(self, payload):
        """图表实时解读。

        payload: {"chart": "nav", "ctx": {...}, "use_llm": true}
        ctx 由前端从**当前图表数据**里提取后传来；后端只做事实整理，
        并把事实交给模型。模型不允许新增数字，只负责组织语言。
        """
        chart = (payload.get("chart") or "").strip()
        ctx = payload.get("ctx") or {}
        use_llm = payload.get("use_llm", True)
        if not chart:
            return {"error": "缺少 chart 参数"}
        if not isinstance(ctx, dict):
            return {"error": "ctx 必须是对象"}
        r = interp.interpret(chart, ctx, use_llm=bool(use_llm))
        r["chart"] = chart
        r["chart_name"] = interp.CHART_NAMES.get(chart, chart)
        return r

    def api_refresh_data(self):
        """从公开行情接口拉取最新日线，覆盖 data/ 下的数据文件。

        说明：这是本系统唯一会联网的入口，只在用户点击时触发。
        取数失败不影响已有数据，只返回错误信息。
        """
        script = os.path.join(ROOT, "build", "fetch_universe.py")
        if not os.path.exists(script):
            self.send_json({"error": "未找到取数脚本 build/fetch_universe.py"}, 404)
            return
        try:
            proc = subprocess.run(
                [sys.executable, script],
                cwd=ROOT, timeout=180,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
            out = (proc.stdout or b"").decode("utf-8", "ignore")
        except subprocess.TimeoutExpired:
            self.send_json({"error": "取数超时（180 秒），可能是网络问题"}, 504)
            return
        except Exception as e:
            self.send_json({"error": "取数失败：%s" % e}, 500)
            return

        if proc.returncode != 0:
            self.send_json({"error": "取数脚本返回错误", "log": out[-1200:]}, 500)
            return

        meta = self.api_meta()["data"]
        self.send_json({
            "ok": True,
            "data": meta,
            "log": out[-600:],
        })

    # ---- 构造配置
    def _build_config(self, p: dict) -> dict:
        sid = _sid_or_primary(p.get("strategy_id"))
        try:
            strat = get_strategy(sid)
        except KeyError:
            # 原样抛出会让前端看到 "KeyError: '未知策略：xxx'"，
            # 把 key 名泄露给用户且措辞像程序崩溃。这里换成一句人话。
            raise ValueError("没有这个策略：%s（可能已被删除，请重新选择）" % sid)

        start = p.get("start") or "2022-01-01"
        # 结束日期为空/为 latest 时取数据最新交易日。
        # 早期写死 2025-12-31 是为了对齐某份文档，本系统不绑定文档，
        # 默认应该用满手上已有的数据，否则新数据进来也永远不会被用到。
        end = p.get("end") or ""
        if end in ("", "latest", "NA"):
            try:
                rows = data_mod.load_csv(DATA_FILE)
                end = rows[-1]["date"] if rows else "2025-12-31"
            except Exception:
                end = "2025-12-31"

        # 日期必须是 YYYY-MM-DD。原来只比较字符串大小，
        # 「abc」这种值会静默排到最前，"2022-13-45" 也能通过，
        # 后面才在取数时莫名失败。
        for label, val in (("起始", start), ("结束", end)):
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(val)):
                raise ValueError("%s日期格式应为 YYYY-MM-DD，实际是「%s」"
                                 % (label, val))
            try:
                datetime.strptime(val, "%Y-%m-%d")
            except ValueError:
                raise ValueError("%s日期不存在：%s" % (label, val))
        if start > end:
            raise ValueError("起始日期不能晚于结束日期")

        # ---- 成本与账户参数：必须校验范围
        # 原来这些值原样传进回测。实测 initial_cash=-5000、commission_rate=-1、
        # slippage_rate=-0.1 都能"成功"启动，跑出一堆负数净值，
        # 而页面只在结果里显示一堆看不懂的负数——比报错更糟。
        initial_cash = float(p.get("initial_cash", 100000))
        if not (initial_cash > 0):
            raise ValueError("初始资金必须大于 0，当前是 %s" % initial_cash)
        if initial_cash > 1e10:
            raise ValueError("初始资金过大（上限 100 亿），当前是 %s" % initial_cash)

        commission_rate = float(p.get("commission_rate", 0.0003))
        if not (0 <= commission_rate <= 0.1):
            # 注意：字符串里有「0% ~ 10%」这种百分号，用 % 格式化必须写成 %%。
            # 这里改用 f-string，避免漏写 % 导致 "unsupported format character"。
            raise ValueError(
                f"佣金率应在 0 ~ 0.1（即 0% ~ 10%）之间，当前是 {commission_rate}")
        minimum_commission = float(p.get("minimum_commission", 5.0))
        if minimum_commission < 0:
            raise ValueError("最低佣金不能为负数，当前是 %s" % minimum_commission)
        slippage_rate = float(p.get("slippage_rate", 0.0005))
        if not (0 <= slippage_rate <= 0.1):
            raise ValueError(
                f"滑点应在 0 ~ 0.1（即 0% ~ 10%）之间，当前是 {slippage_rate}")

        costs = {
            "commission_rate": commission_rate,
            "minimum_commission": minimum_commission,
            "slippage_rate": slippage_rate,
        }
        overrides = {}
        for k, v in (p.get("strategy_params") or {}).items():
            if k in strat.params and v not in (None, ""):
                overrides[k] = float(v)

        cfg = {
            "purpose": p.get("purpose") or "historical_backtest",
            "strategy_id": sid,
            "strategy_version": strat.version,
            "factor_table_version": "v2",
            "strategy": overrides,
            "data": {
                "path": "data/510300_daily_qfq.csv",
                "dataset_id": "cn_etf_510300_qfq",
                "data_version": "v1",
                "data_type": "historical",
                "asset_ids": ["510300"],
                "frequency": "daily",
                "adjust": "qfq",
            },
            "period": {"start": start, "end": end},
            "account": {
                # 用上面已校验过的值，不重复读取（否则校验与使用可能对不上）
                "initial_cash": initial_cash,
                "initial_quantity": int(p.get("initial_quantity", 0)),
                "currency": "CNY", "lot_size": 1,
            },
            "execution": {
                "timezone": "+08:00", "signal_time": "15:05:00",
                "fill": "next_open", "fill_time": "09:30:00",
            },
            "costs": costs,
            "benchmark": {"implementation": "buy_and_hold"},
            "metrics": {
                "periods_per_year": 252,
                "return_form": "simple",
                "turnover_definition": "成交金额之和 / 平均权益 / 2（双边）",
                "risk_free_rate": 0.0,
            },
            "note": "由 Web 界面发起",
        }
        return cfg

    # ---- 各类 API 实现
    def api_meta(self):
        rows = data_mod.load_csv(DATA_FILE)
        # 数据新鲜度：文件修改时间 + 最新交易日距今多少个自然日
        try:
            mtime = datetime.fromtimestamp(
                os.path.getmtime(DATA_FILE)).strftime("%Y-%m-%d %H:%M")
        except OSError:
            mtime = "NA"
        last_date = rows[-1]["date"] if rows else None
        try:
            lag = (datetime.now().date()
                   - datetime.strptime(last_date, "%Y-%m-%d").date()).days
        except (ValueError, KeyError, TypeError):
            lag = None

        # 「距今天数」在周末会误导：周六看数据说「距今 1 天」，
        # 读者会以为少取了一天。这里算出「最近应有的交易日」来判断是否真的落后：
        # 只按周末推算（不含法定节假日，避免硬编码一份会过期的日历）。
        expect, why = _expected_last_trading_day(last_date)

        # 预热余量：取数接口按「最近 N 根」返回，起源会随更新逐步前移。
        # 回测默认区间起点是 WARMUP_START，引擎再往前要 60 条做因子预热；
        # 若余量耗尽，回测会静默少算前几十天，结果偏掉却不报错，故在此显式监控。
        warmup_start = "2022-01-01"
        warmup_need = 60
        before = sum(1 for r in rows if r["date"] < warmup_start)
        warmup_spare = before - warmup_need

        return {
            "data": {
                "path": os.path.relpath(DATA_FILE, ROOT).replace("\\", "/"),
                "rows": len(rows),
                "first_date": rows[0]["date"],
                "last_date": last_date,
                "fields": data_mod.FIELDS,
                "asset": "510300 沪深300ETF",
                "adjust": "前复权（qfq）",
                "file_mtime": mtime,
                "stale_days": lag,
                # 判断「是不是真的缺数据」用这三个字段：
                #   expect_last       最近应有的交易日
                #   up_to_date        last_date 是否已达到它
                #   expect_reason     说明为什么预期是这一天（周末/已收盘等）
                "expect_last": expect,
                "up_to_date": (last_date == expect) if (last_date and expect) else None,
                "expect_reason": why,
                "warmup_start": warmup_start,
                "warmup_need": warmup_need,
                "warmup_before": before,
                "warmup_spare": warmup_spare,
                # 年化 / 夏普口径。前端原先写死「252 交易日」，与引擎实际值脱钩，
                # 这里一并给出，改口径时页面自动跟着变。
                "trading_days": 252,
            },
            # 成本默认参数同样交给前端展示，避免页面上出现与引擎不一致的说明
            "cost": {
                "commission_rate": 0.0003,
                "minimum_commission": 5.0,
                "slippage_rate": 0.0005,
                # 执行时点：设置与运行页的说明文字要用它，不写死「15:05 / 09:30」
                "signal_time": "15:05:00",
                "fill_time": "09:30:00",
            },
            # 一次运行写出的文件数（config.json + run.json + 5 个 CSV）
            "output_file_count": 7,
            "factor_count": len(factor_catalog()),
            "strategy_count": len(strategy_catalog()),
            # 当前主策略：各页的默认选中项都跟它走
            "primary_strategy": _primary_sid(),
            # 作业身份：前端原本用 `m.submitter || '默认值'` 兜底，
            # 等于把内容写在前端。这里显式给出，改归属时只改一处。
            "submitter": "G01（何德标，单人）",
            "topic": "T02 择时 / T02.01 趋势跟随",
            "custom_strategy_count": len(
                [s for s in strategy_catalog() if s.get("custom")]),
            "runs": len(_list_runs()),
            "version": "2.0.0",
            # 基准样本复算的关键数字。总览页原来把「成交 9992 份、
            # 手续费 29.990988 元」写死在 HTML 里，重跑复算后会与文件不符。
            "sample_check": _sample_check_brief(),
            # 首屏那次回测的完整配置与运行状态，供前端判断「是否需要自动刷新」
            "headline": self._headline_info(),
        }

    # ---- 自动刷新：让首屏结果始终用满最新数据
    def _headline_info(self):
        """首屏那次回测的相对信息 + 是否落后于最新数据 + 当前能否刷新。

        前端据此决定「要不要自动重跑一次」。返回的 config_rel 是原始
        config.json 的快照（去掉 resolved/run_id），重跑时原样套用，
        这样自动刷新出来的结果与用户手动跑的口径完全一致。
        """
        try:
            runs = _list_runs()
            main = _pick_main_run(runs)
        except Exception:
            return {"needed": False, "can_refresh": False}

        data_last = None
        try:
            rows = data_mod.load_csv(DATA_FILE)
            data_last = rows[-1]["date"] if rows else None
        except Exception:
            pass

        if not main:
            return {"needed": False, "can_refresh": False, "data_last": data_last}

        per = main.get("period") or {}
        run_end = per.get("end")
        needed = bool(data_last and run_end and data_last > run_end)

        # 读原始配置：自动重跑必须沿用当时的参数与成本，
        # 不能用默认值重建（否则数值会变，看起来像"刷新把结果改坏了"）
        cfg_rel = None
        try:
            p = os.path.join(_run_dir(main["run_id"]), "config.json")
            with open(p, encoding="utf-8") as f:
                c = json.load(f)
            for k in ("run_id", "resolved"):
                c.pop(k, None)
            cfg_rel = c
        except Exception:
            cfg_rel = None

        return {
            "run_id": main["run_id"],
            "run_end": run_end,
            "strategy_id": main.get("strategy_id"),
            "data_last": data_last,
            "needed": needed,
            "can_refresh": bool(needed and cfg_rel),
            "running": bool(RUN_STATE.get("running")),
            # 用户关掉自动刷新后记在这里，避免服务重启后又开始刷
            "auto_off": _auto_refresh_disabled(),
            "config_rel": cfg_rel,
        }

    def api_refresh_headline(self):
        """用「首屏那次回测的原始配置 + 最新结束日」重跑一次。

        为什么必须沿用原始 config：用户可能改过成本、资金或策略参数，
        自动刷新若按默认值重建，数字会莫名其妙地变，比不刷新更糟。
        这里只把 period.end 推到最新交易日，其余全部照搬。

        同步执行（实测单策略约 0.2 秒），前端 await 完即可拿到新结果。

        重要：自动刷新**不新增记录**，而是覆盖首屏那条。
        否则每次更新数据都会多出一条几乎相同的记录，列表很快就被刷屏，
        用户也就分不清「哪条是当前结论」。手动回测仍然每次都新增记录。
        """
        with RUN_LOCK:
            if RUN_STATE.get("running"):
                return {"error": "已有运行在进行中"}, 409

        info = self._headline_info()
        if not info.get("needed"):
            return {"skipped": "首屏结果已是最新，无需重跑"}, 200
        cfg = info.get("config_rel")
        if not cfg:
            return {"error": "找不到首屏那次回测的配置，无法自动重跑"}, 422

        data_last = info.get("data_last")
        old_id = info.get("run_id")
        # 只动结束日；起始日与其他一切保持不变
        cfg.setdefault("period", {})["end"] = data_last
        cfg["purpose"] = cfg.get("purpose") or "historical_backtest"
        cfg["note"] = "自动刷新：随数据更新重跑（沿用上次同款配置，仅把结束日推到 %s）" % data_last

        # 沿用原 run_id → runner 会写进同一个目录，实现「覆盖而非新增」。
        # 只在「策略与起止日都一致」时复用，避免把不同实验的结果写串。
        reuse = old_id
        if reuse:
            old_dir = os.path.join(RESULTS_DIR, reuse)
            try:
                with open(os.path.join(old_dir, "config.json"), encoding="utf-8") as f:
                    old_cfg = json.load(f)
                same = (old_cfg.get("strategy_id") == cfg.get("strategy_id")
                        and (old_cfg.get("period") or {}).get("start")
                        == cfg["period"].get("start")
                        and (old_cfg.get("strategy") or {}) == (cfg.get("strategy") or {})
                        and (old_cfg.get("costs") or {}) == (cfg.get("costs") or {}))
                if not same:
                    reuse = None
            except Exception:
                reuse = None
        if reuse:
            cfg["run_id"] = reuse

        with RUN_LOCK:
            RUN_STATE.update({"running": True, "progress": 10,
                              "message": "按最新数据重跑首屏回测…",
                              "error": None, "auto": True})
        try:
            res = runner.run(cfg, verbose=False)
            with RUN_LOCK:
                RUN_STATE.update({"running": False, "progress": 100,
                                  "message": "完成", "last_run_id": res["run_id"],
                                  "auto": False})
            return {
                "ok": True,
                "run_id": res["run_id"],
                "reused": bool(reuse),
                "period": cfg.get("period"),
                "data_last": data_last,
            }, 200
        except Exception as e:
            with RUN_LOCK:
                RUN_STATE.update({"running": False, "progress": 0,
                                  "message": "自动刷新失败", "auto": False,
                                  "error": "%s: %s" % (type(e).__name__, e)})
            traceback.print_exc()
            return {"error": "自动重跑失败：%s" % e}, 500

    def api_overview(self):
        """总览页：首屏业绩 + 按批次折叠的运行记录。

        这里**不再有「报告口径」的概念**。本系统是通用回测工具，
        任何一次运行都同等地位；首屏展示的是「默认区间的最近一次完整回测」，
        用户换区间重跑后自然就会看到新结果。

        报告的结论是固定的历史事实，需要验证时按对应区间与策略重跑即可，
        系统不需要为报告背书，也不该把某条记录标成「报告引用」。
        """
        runs = _list_runs()
        for r in runs:
            bk, bn, role = _batch_of(r, r["run_id"])
            r["batch_key"] = bk
            r["batch_name"] = bn
            r["batch_role"] = role
            # 每条记录都带可读名与参数摘要：名字要能独立说明「哪次运行」
            r["label"] = _run_label(r, r["run_id"])
            r["params_brief"] = _params_brief(r["run_id"])
            r["protected"] = False   # 保留字段以兼容旧前端，恒为 False

        main = _pick_main_run(runs)
        perf = None
        # 首屏业绩来自 main 那一条，但不再称其为「报告口径」，
        # 只标记「这条是首屏展示用的」，语义上不涉及任何外部文档
        for r in runs:
            r["is_headline"] = bool(main and r["run_id"] == main["run_id"])
        if main:
            try:
                s = _run_summary(main["run_id"])
                a = s.get(main.get("strategy_id") or _primary_sid()) or {}
                b = s.get("benchmark") or {}
                if a:
                    sid_main = main.get("strategy_id") or _primary_sid()
                    try:
                        sname = get_strategy(sid_main).name
                    except Exception:
                        sname = sid_main
                    perf = {
                        "run_id": main["run_id"],
                        # 首屏这次用的是哪个策略：KPI 标签要显示它的名字。
                        # 正常情况下就等于主策略（_pick_main_run 已优先取主策略）；
                        # 主策略一次都没跑过时会退回别的策略，此时 is_primary=False，
                        # 前端据此标注「这不是主策略」，避免误读。
                        "strategy_id": sid_main,
                        "strategy_name": sname,
                        "is_primary": (sid_main == _primary_sid()),
                        "period": main.get("period") or {},
                        "strategy": {
                            "cum_return": a.get("cum_return"),
                            "annual_return": a.get("annual_return"),
                            "max_drawdown": a.get("max_drawdown"),
                            "sharpe": a.get("sharpe"),
                            "trade_count": a.get("trade_count"),
                            "total_cost": a.get("total_cost"),
                            "win_rate": a.get("win_rate"),
                        },
                        "benchmark": {
                            "cum_return": b.get("cum_return"),
                            "max_drawdown": b.get("max_drawdown"),
                            "sharpe": b.get("sharpe"),
                        } if b else None,
                    }
                    if b and a.get("cum_return") is not None \
                            and b.get("cum_return") is not None:
                        perf["excess"] = a["cum_return"] - b["cum_return"]
            except Exception:
                perf = None

        # 批次折叠：同一批实验只出现一行，内部条目可展开
        groups = {}
        for r in runs:
            g = groups.setdefault(r["batch_key"], {
                "batch_key": r["batch_key"],
                "batch_name": r["batch_name"],
                "mtime": r["mtime"],
                "runs": [],
            })
            g["runs"].append(r)
            if r["mtime"] > g["mtime"]:
                g["mtime"] = r["mtime"]
        for g in groups.values():
            g["count"] = len(g["runs"])
            # 默认 1：该批次由几次运行合并而来，前端据此区分「几条」与「几次」
            g["merged_batches"] = 1
            # 组内代表条目：主方案优先，其余取第一条
            pick = next((x for x in g["runs"] if x["batch_key"].startswith("main")),
                        g["runs"][0])
            g["lead_run_id"] = pick["run_id"]
            g["lead_strategy_id"] = pick.get("strategy_id")
            g["note"] = pick.get("note", "")
            g["period"] = pick.get("period")
            # 参数摘要：批次名已说明「做了什么」，但若策略相同，
            # 读者仍分不清「主方案 / 历史主方案 / 网页单次运行」，
            # 补一行非默认参数即可区分（无自定义参数时留空）。
            g["params_brief"] = _params_brief(pick["run_id"])

        # 排序：当前主方案固定置顶（首页最该看到的就是它），其余按时间倒序。
        # 单纯按时间排会让「B 样本复算」这类后跑的小实验把主方案挤下去。
        all_g = list(groups.values())
        mains = [g for g in all_g if g["batch_key"].startswith("main_")]
        mains.sort(key=lambda x: x["mtime"], reverse=True)

        cur_main = mains[0] if mains else None
        rest = [g for g in all_g if g is not cur_main]

        # 旧版主方案合并成一组「历史主方案」，避免列表里出现两条都叫「主方案」
        # 的记录（它们是不同时间各跑一次，但读者不需要看到两条同名行）。
        olds = [g for g in rest if g["batch_key"].startswith("main_")]
        if olds:
            rest = [g for g in rest if not g["batch_key"].startswith("main_")]
            olds.sort(key=lambda x: x["mtime"], reverse=True)
            merged_runs = []
            for g in olds:
                merged_runs.extend(g["runs"])
            rest.append({
                "batch_key": "main_history",
                "batch_name": "历史主方案",
                "mtime": olds[0]["mtime"],
                "runs": merged_runs,
                "count": len(merged_runs),
                "merged_batches": len(olds),
                "is_history": True,
                "lead_run_id": olds[0]["lead_run_id"],
                "lead_strategy_id": olds[0].get("lead_strategy_id"),
                "note": "早期版本的主方案运行，结论以置顶那条为准",
                "period": olds[0].get("period"),
            })

        rest.sort(key=lambda x: x["mtime"], reverse=True)

        # 同名批次合并：多次跑 `--all` 会产出多组「六策略横向对比」，
        # 指标完全相同，逐组列出只会让读者以为跑了很多不同实验。
        def _merge_same_name(items):
            by = {}
            order = []
            for g in items:
                k = g["batch_name"]
                if k not in by:
                    by[k] = dict(g, runs=list(g["runs"]), count=g["count"])
                    order.append(k)
                else:
                    by[k]["runs"].extend(g["runs"])
                    by[k]["count"] += g["count"]
                    if g["mtime"] > by[k]["mtime"]:
                        by[k]["mtime"] = g["mtime"]
                        by[k]["lead_run_id"] = g["lead_run_id"]
                        by[k]["lead_strategy_id"] = g.get("lead_strategy_id")
            # 数量没变的保持原样，变了才标出「合并了多次」
            out = []
            for k in order:
                g = by[k]
                same = sum(1 for x in items if x["batch_name"] == k)
                # 有些批次构造时已自行声明 merged_batches（如「历史主方案」），
                # 取其与同名计数中的较大者，避免被覆盖成 1
                g["merged_batches"] = max(same, g.get("merged_batches", 1))
                out.append(g)
            out.sort(key=lambda x: x["mtime"], reverse=True)
            return out

        rest = _merge_same_name(rest)
        ordered = ([cur_main] if cur_main else []) + rest
        if cur_main:
            cur_main["is_current_main"] = True

        # ---- 再按策略聚合一层
        # 回测是分策略跑的，用户关心的是「这个策略都跑过什么」。
        # 关键：按**每条记录自己的 strategy_id** 归类，而不是批次的 lead——
        # 「六策略横向对比」一批含 6 个策略，按 lead 分会让它全挂在一个策略下。
        # 因此这里改用「记录级」二级结构：策略 → 记录（不再按批次折叠）。
        by_strategy = {}
        for r in runs:
            sid = r.get("strategy_id") or "na"
            s = by_strategy.setdefault(sid, {
                "strategy_id": sid,
                "runs": [],
                "mtime": r["mtime"],
            })
            s["runs"].append(r)
            if r["mtime"] > s["mtime"]:
                s["mtime"] = r["mtime"]

        # 「资产池策略」指的是**跑在资产池标的上的那个策略**，即当前主策略。
        # 早期取「策略目录第一条」，但目录现在会随自定义策略增删变化，
        # 顺序不再稳定——第一条可能是个新建的组合策略，
        # 那它就会被错标成「资产池」。改为取主策略，语义才对。
        pool_sid = _primary_sid()

        strat_list = []
        for sid, s in by_strategy.items():
            # 组内：按运行时间倒序，最新的在最上面（用户刚跑的立刻能看到）
            s["runs"].sort(key=lambda x: x["mtime"], reverse=True)
            s["run_count"] = len(s["runs"])
            s["is_pool"] = (sid == pool_sid)
            strat_list.append(s)

        # 资产池策略置顶；同档内按最近活动时间倒序
        strat_list.sort(key=lambda x: str(x["mtime"]), reverse=True)
        strat_list.sort(key=lambda x: 0 if x["is_pool"] else 1)

        # 数据边界：前端要用它判断「首屏这次回测是不是已经落后于最新行情」。
        # 数据更新后若没有重跑，首屏数字会停在旧区间，页面必须显式说明，
        # 否则用户会以为页面没跟着数据更新（实测就是这样：数据到 11-27，
        # 首屏还停在 11-26，页面上却没有任何提示）。
        try:
            d_rows = data_mod.load_csv(DATA_FILE)
            data_last = d_rows[-1]["date"] if d_rows else None
        except Exception:
            data_last = None

        return {
            "perf": perf,
            "main_strategy_id": (main or {}).get("strategy_id"),
            "run_total": len(runs),
            "batch_total": len(ordered),
            "batches": ordered,
            "by_strategy": strat_list,
            "trash_count": len(_list_trash()),
            "data_last": data_last,
        }

    def api_data_preview(self, n=8):
        rows = data_mod.load_csv(DATA_FILE)
        head = rows[:n]
        tail = rows[-n:]
        return {"head": head, "tail": tail, "total": len(rows)}

    def api_result(self, run_id):
        if not run_id:
            runs = _list_runs()
            if not runs:
                raise ValueError("尚无运行记录，请先在「设置与运行」发起一次回测")
            run_id = runs[0]["run_id"]
        d = _run_dir(run_id)
        # 缺文件时不能直接把 FileNotFoundError 抛给前端：
        # 它的 message 里带着**服务器绝对路径**
        # （D:\T02.01 趋势跟随 —— …\results\<run_id>\run.json），
        # 既泄露本机目录结构，措辞也像程序崩了。
        # 这里统一换成「记录不完整」并点名缺哪个文件。
        def _read_required(name):
            p = os.path.join(d, name)
            if not os.path.exists(p):
                raise ValueError(
                    "这条记录不完整：缺少 %s（可能只从回收站恢复了部分文件，"
                    "或产出时被中断）。可在「结果导出」页下载其余文件。" % name)
            with open(p, encoding="utf-8") as f:
                return json.load(f)

        run_meta = _read_required("run.json")
        config = _read_required("config.json")

        metrics = []
        for r in _read_csv_rows(os.path.join(d, "metrics.csv")):
            metrics.append({k: _num(v) for k, v in r.items()})
        equity = []
        for r in _read_csv_rows(os.path.join(d, "equity.csv")):
            equity.append({
                "series_id": r["series_id"],
                "date": r["date"],
                "nav": _num(r["nav"]),
                "equity": _num(r["equity"]),
                "cash": _num(r["cash"]),
                "quantity": _num(r["quantity"]),
                "close": _num(r["close"]),
            })
        trades = _read_csv_rows(os.path.join(d, "trades.csv"))
        for t in trades:
            for k in ("quantity", "fill_price", "amount", "fee",
                      "cash_after", "quantity_after"):
                t[k] = _num(t.get(k))
        signals = _read_csv_rows(os.path.join(d, "signals.csv"))
        return {
            "run": run_meta,
            "config": config,
            "metrics": metrics,
            "equity": equity,
            "trades": trades,
            "signals": signals,
            "files": sorted(os.listdir(d)),
            # 文件清单：文件名 + 用途 + 大小 + 行数，供「结果导出」页展示。
            # 原来前端只拿到一串文件名（还是字母序），读者不知道导出的东西是什么、
            # 有多大、能不能直接用 Excel 打开。
            "file_meta": _file_meta(d),
        }

    def api_export(self, run_id):
        """结果导出页专用的轻量接口。

        只返回「这次运行是谁 / 配置长什么样 / 有哪些文件」，
        不读 equity.csv、trades.csv、signals.csv。

        为什么单独开一个：导出页原来复用 /api/result，实测单次响应
        868 KB（约占 5000 行 CSV），而页面真正用到的只有 run/config/
        file_meta 三个字段，其余全部在浏览器里被丢掉。
        切一次「运行」下拉就要传一次全量数据。
        """
        if not run_id:
            runs = _list_runs()
            if not runs:
                raise ValueError("尚无运行记录，请先在「设置与运行」发起一次回测")
            run_id = runs[0]["run_id"]
        d = _run_dir(run_id)
        pw = os.path.join(d, "run.json")
        pc = os.path.join(d, "config.json")
        # run.json / config.json 缺失时不能直接 500：
        # 用回收站恢复的记录可能只留下了 CSV，导出页应当照常可下载。
        run_meta = {}
        if os.path.exists(pw):
            try:
                with open(pw, encoding="utf-8") as f:
                    run_meta = json.load(f)
            except Exception:
                run_meta = {}
        config = {}
        if os.path.exists(pc):
            try:
                with open(pc, encoding="utf-8") as f:
                    config = json.load(f)
            except Exception:
                config = {}
        run_meta.setdefault("run_id", run_id)
        return {
            "run": run_meta,
            "config": config,
            "config_text": (json.dumps(config, ensure_ascii=False, indent=2)
                            if config else ""),
            "file_meta": _file_meta(d),
        }

    def api_detail(self, run_id, date):
        """某一交易日的因子值、信号、持仓与决策解释。

        这个接口会被「过程检查」页逐日频繁调用（上一日/下一日/下笔交易），
        所以三张表走带缓存的读取，避免每天重解析上千行 CSV。
        """
        if not run_id or not date:
            raise ValueError("需要 run_id 与 date")
        d, sig_rows, pos_rows, trade_rows = _run_files(run_id)
        with open(os.path.join(d, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)

        sig = next((r for r in sig_rows if r["date"] == date), None)
        if sig is None:
            raise ValueError("该日无信号记录：%s" % date)

        pos = next((r for r in pos_rows
                    if r["date"] == date and r["series_id"] == sig["series_id"]),
                   None)
        # 只取"该日信号产生的、次日执行的"交易。注意 trades.csv 里 date 是成交日、
        # signal_date 才是决策日；必须按 signal_date 精确匹配，并限定非基准序列。
        trades = [r for r in trade_rows
                  if r.get("signal_date") == date
                  and r.get("series_id") == sig["series_id"]]

        try:
            fvals = json.loads(sig.get("factor_value") or "{}")
        except Exception:
            fvals = {}

        # 因子中文名。close 不是因子，是当日的收盘价，
        # 但它和因子一起存在 factor_value 里，需要单独给个名字，
        # 否则页面上会出现一个叫「close」的小卡片。
        names = {"close": "当日收盘价"}
        for spec in factor_catalog():
            names[spec["factor_id"]] = spec["name"]

        decorated = []
        for k, v in fvals.items():
            decorated.append({
                "key": k,
                "name": names.get(k, k),
                "value": v,
            })
        # 排序：因子按名字排，收盘价固定放最后（它不属于因子，混在中间会误导）
        decorated.sort(key=lambda x: (x["key"] == "close", x["key"]))

        return {
            "date": date,
            "signal": sig,
            "position": pos,
            "trades": trades,
            "factors": decorated,
            "strategy_id": cfg.get("strategy_id"),
        }

    # ---- 自定义因子
    def api_factor_save(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("请求体必须是对象")
        fid = (payload.get("factor_id") or "").strip()
        if fid and is_builtin_factor(fid):
            raise ValueError("内置因子不能修改；请「另存为新因子」")

        rule = {k: payload.get(k) for k in
                ("factor_id", "name", "category", "formula", "unit", "source")}
        rule["name"] = (rule.get("name") or "").strip()
        # 空值统一成空串，避免存盘后出现 null（前端会显示成「出处：null」）
        for k in ("unit", "source"):
            rule[k] = (rule.get(k) or "").strip()
        # 新因子：分配一个不冲突的代号
        if not fid:
            exist = [f["factor_id"] for f in factor_catalog()]
            i = 1
            while ("%s%d" % (cfx.CUSTOM_PREFIX, i)) in exist:
                i += 1
            fid = "%s%d" % (cfx.CUSTOM_PREFIX, i)
        # 注意：rule 是在上面从 payload 拷出来的，独立于局部变量 fid，
        # 必须显式写回，否则校验和构造拿到的还是空代号
        rule["factor_id"] = fid

        # 编辑已有因子时，代号已在 existing 里，不算重复
        exist_other = [f["factor_id"] for f in factor_catalog() if f["factor_id"] != fid]
        errs = cfx.validate_rule(rule, exist_other, require_id=True)
        if errs:
            return {"ok": False, "errors": errs}

        meta = cfx.describe(rule)
        f = FormulaFactor(rule)
        register_factor(f)
        fstore.upsert(dict(rule, **{
            "lookback": meta["lookback"],
            "fields": meta["fields"], "funcs": meta["funcs"],
        }))
        return {"ok": True, "factor": f.spec(),
                "factor_count": len(factor_catalog())}

    def api_factor_delete(self, payload):
        fid = (payload or {}).get("factor_id")
        if not fid:
            raise ValueError("缺少 factor_id")
        if is_builtin_factor(fid):
            raise ValueError("内置因子不能删除")

        # 被策略引用时不能删：删了策略就跑不起来，而且报错信息会很难懂
        users = [s["strategy_id"] for s in strategy_catalog()
                 if fid in (s.get("factor_ids") or [])]
        if users:
            names = []
            for s in strategy_catalog():
                if s["strategy_id"] in users:
                    names.append(s["name"])
            return {"ok": False,
                    "errors": ["因子「%s」正被 %d 个策略使用（%s），"
                               "删除后这些策略将无法回测。请先修改或删除相关策略。"
                               % (fid, len(users), "、".join(names))]}

        ok = unregister_factor(fid)
        fstore.delete(fid)
        return {"ok": ok, "factor_count": len(factor_catalog())}

    def api_factor_preview(self, payload):
        """用真实行情试算一个公式，返回最近若干天的值。

        新建因子最容易犯的错是「公式能算但量纲不对」
        （比如忘乘 100、漏了除法），光看公式看不出来，必须看数值。
        """
        formula = (payload or {}).get("formula") or ""
        asset = (payload or {}).get("asset") or "510300"
        n = int((payload or {}).get("days") or 8)
        n = max(1, min(30, n))

        try:
            info = cfx.analyze(formula)
        except cfx.FormulaError as e:
            return {"ok": False, "errors": ["公式有误：%s" % e]}

        last = _asset_last_date(asset) or "2026-12-04"
        bars = _bars_for(asset, "2022-01-01", last)
        try:
            series = cfx.compute(bars, formula)
        except Exception as e:
            return {"ok": False, "errors": ["计算失败：%s" % e]}

        rows = []
        for i in range(max(0, len(bars) - n), len(bars)):
            v = series[i]
            rows.append({
                "date": bars[i]["date"],
                "close": bars[i].get("close"),
                "value": (None if v is None else float(v)),
            })
        vals = [r["value"] for r in rows if r["value"] is not None]
        stat = {}
        if vals:
            stat = {"min": min(vals), "max": max(vals),
                    "last": vals[-1], "n_valid": len(vals)}
        return {"ok": True, "rows": rows, "stat": stat,
                "lookback": info["lookback"],
                "fields": info["fields"], "funcs": info["funcs"],
                "asset": asset, "end": last}

    # ---- 策略管理（自定义组合策略 / 主策略切换）
    def _factor_names(self):
        return {f["factor_id"]: f["name"] for f in factor_catalog()}

    def _clean_rule(self, payload):
        """把前端提交的规则整理成可校验的形态，并补上因子中文名。

        因子中文名不信任前端传的（可能被改），统一从因子目录重新取，
        这样规则文件里存的名字永远和代码一致。
        """
        names = self._factor_names()
        rule = dict(payload or {})
        rule.pop("plain", None)
        rule.pop("custom", None)
        for key in ("entry", "exit"):
            out = []
            for c in (rule.get(key) or []):
                if not isinstance(c, dict):
                    continue
                fid = c.get("factor")
                out.append({
                    "factor": fid,
                    "factor_name": names.get(fid, ""),
                    "op": c.get("op"),
                    "value": c.get("value"),
                })
            rule[key] = out
        return rule

    def _register_and_save(self, rule):
        """校验 → 注册进内存 → 落盘。任一步失败都不留下半成品。"""
        errs = cs.validate_rule(rule, list(self._factor_names().keys()))
        if errs:
            return {"ok": False, "errors": errs}
        norm = cs.normalized(rule)
        strat = CompositeRule(norm)
        register_strategy(strat)
        store.upsert(norm)
        return {"ok": True, "strategy": strat.spec(),
                "primary": _primary_sid()}

    def api_strategy_save(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("请求体必须是对象")
        sid = payload.get("strategy_id")
        if sid and strategy_is_builtin(sid):
            raise ValueError("内置策略不能修改；请「另存为新策略」")
        rule = self._clean_rule(payload)
        if not sid:
            exist = [s["strategy_id"] for s in strategy_catalog()]
            rule["strategy_id"] = cs.make_id(rule.get("name") or "", exist)
        return self._register_and_save(rule)

    def api_strategy_delete(self, payload):
        sid = (payload or {}).get("strategy_id")
        if not sid:
            raise ValueError("缺少 strategy_id")
        if strategy_is_builtin(sid):
            raise ValueError("内置策略不能删除")
        ok = unregister_strategy(sid)
        store.delete(sid)
        # 删掉的正好是主策略 → 主策略退回内置默认，否则各页默认值会指向空
        if store.get_primary() == sid:
            store.reset_primary()
        return {"ok": ok, "primary": _primary_sid()}

    def api_strategy_primary(self, payload):
        sid = ((payload or {}).get("strategy_id") or "").strip()
        try:
            get_strategy(sid)
        except Exception:
            raise ValueError("策略不存在：%s" % sid)
        store.set_primary(sid)
        return {"ok": True, "primary": sid}

    def api_strategy_preview(self, payload):
        """用最近一段真实行情试算，返回几条样例决策。

        新建策略时最怕「规则写反了但不知道」——
        保存后要跑完整回测才能发现。这里先在几天的数据上跑一遍，
        把每天的判定过程摊开给人看。
        """
        asset = (payload or {}).get("asset") or "510300"
        n = int((payload or {}).get("days") or 6)
        n = max(1, min(20, n))
        rule = self._clean_rule(payload)
        errs = cs.validate_rule(rule, list(self._factor_names().keys()),
                                require_id=False)
        if errs:
            return {"ok": False, "errors": errs}

        strat = CompositeRule(cs.normalized(rule))
        last = _asset_last_date(asset) or "2026-11-27"
        # 取足够长的历史：因子窗口最长 34，再加试算天数
        start = "2022-01-01"
        bars = _bars_for(asset, start, last)
        fvs = opt.enrich_factor_values(bars, strat.factor_ids)
        rows = []
        state = 0
        for i in range(max(0, len(bars) - n), len(bars)):
            vals = {fid: (fvs.get(fid) or [None] * len(bars))[i]
                    for fid in strat.factor_ids}
            prev = state                     # 决策前的状态，解释要用它
            tgt = strat.decide(vals, prev)
            if tgt is not None:
                state = tgt
            rows.append({
                "date": bars[i]["date"],
                "close": bars[i].get("close"),
                "values": {k: (None if v is None else float(v))
                           for k, v in vals.items()},
                "prev_state": prev,
                "target": tgt,
                "state": state,
                "reason": strat.explain(vals, prev, tgt),
            })
        return {"ok": True, "rows": rows, "rule": strat.rule_text(),
                "factor_names": self._factor_names(),
                "asset": asset, "end": last}

    # ---- 参数优化
    def api_optimize(self, qs):
        sid = _sid_or_primary(qs.get("strategy_id", [""])[0])
        asset = _check_asset(qs.get("asset", ["510300"])[0])
        start = _check_date(qs.get("start", ["2022-01-01"])[0], "起始")
        # 结束日为空/latest 时取该标的的数据末日，不写死 2025-12-31
        end = qs.get("end", [""])[0]
        if not end or end in ("latest", "NA"):
            end = _asset_last_date(asset) or "2025-12-31"
        else:
            end = _check_date(end, "结束")
        if start > end:
            raise ValueError("起始日期不能晚于结束日期（%s > %s）" % (start, end))

        try:
            strat = get_strategy(sid)
        except KeyError:
            # 原来抛 KeyError → HTTP 500 + "KeyError: '未知策略…'"，
            # 页面显示像程序崩溃，且泄露内部 key 名。改为 400 + 人话。
            raise ValueError("没有这个策略：%s（可能已被删除，请重新选择）" % sid)

        # 先判断有没有可扫描的参数，再读数据。
        # 原来顺序反了：自定义组合策略没有参数网格，却先把整段行情
        # 读进来算了一遍，才回「未定义可优化参数」——白做几十毫秒的活。
        grid = default_grid(sid)
        if not grid:
            return {"error": "该策略未定义可优化参数"}

        factor_ids = strat.factor_ids
        bars = _bars_for(asset, start, end)

        # 区间内有效交易日太少时，网格里每组回测都只有 0~1 天净值，
        # 夏普恒为 NA，热力图会整片空白、best 全 null，
        # 页面上看不出「是区间选错了」还是「策略真没信号」。
        # 这里提前拦一次，给可读原因。
        n_eval = sum(1 for b in bars if start <= b["date"] <= end)
        if n_eval < 20:
            raise ValueError(
                "评价区间内只有 %d 个交易日（%s ~ %s），不足以做参数扫描"
                "（至少需要 20 天）；请把起始日期提前或把结束日期后移"
                % (n_eval, start, end))

        res = opt.grid_search(
            bars, factor_ids, grid,
            lambda p: make_decide(sid, p),
            start, end)

        # 转成热力图矩阵：行=y轴参数（第一个），列=x轴参数（第二个）
        names = list(res["axes"].keys())
        if len(names) >= 2:
            ykey, xkey = names[0], names[1]
        else:
            ykey, xkey = names[0], None

        xvals = res["axes"][xkey] if xkey else [None]
        yvals = res["axes"][ykey]
        lookup = {}
        for c in res["cells"]:
            k = (c["params"].get(ykey), c["params"].get(xkey) if xkey else None)
            lookup[k] = c

        matrix, detail = [], []
        for yv in yvals:
            row, drow = [], []
            for xv in xvals:
                c = lookup.get((yv, xv))
                m = c["metrics"] if c else {}
                v = m.get("sharpe")
                row.append(v if v not in ("NA", None) else None)
                drow.append({
                    "x": xv, "y": yv,
                    "sharpe": v,
                    "cum_return": m.get("cum_return"),
                    "max_drawdown": m.get("max_drawdown"),
                    "trade_count": m.get("trade_count"),
                    "annual_return": m.get("annual_return"),
                })
            matrix.append(row)
            detail.append(drow)

        # ---- 单参数敏感性曲线（真正的独立扫描，非二维网格的边际）
        # 前端原本靠二维网格取边际，导致点数只有 5 个、且取值与 1D 配置不一致。
        # 这里按 ONE_D_GRIDS 逐个取值单独回测：其余参数固定为策略默认值。
        one_d = {}
        base_params = dict(strat.params)
        # 因子值与参数无关，循环外只算一次（否则每个取值都重算一遍，很慢）
        fv_1d = opt.enrich_factor_values(bars, factor_ids)
        for pname, pvals in default_one_d(sid).items():
            pts = []
            for pv in pvals:
                params = dict(base_params)
                params[pname] = pv
                try:
                    r1 = opt.fast_backtest(
                        bars, fv_1d,
                        make_decide(sid, dict(params)),
                        eval_start=start, eval_end=end)
                    m1 = r1["metrics"]
                except Exception:
                    m1 = {}
                sh = m1.get("sharpe")
                pts.append({
                    "x": pv,
                    "sharpe": sh if sh not in ("NA", None) else None,
                    "cum_return": m1.get("cum_return")
                    if m1.get("cum_return") not in ("NA", None) else None,
                    "trade_count": m1.get("trade_count"),
                })
            one_d[pname] = pts

        # ---- 默认参数的表现：让「最优」有参照物
        # 页面上只报「最优夏普 0.396」时读者无法判断这算好还是不好，
        # 必须与策略默认参数在同一区间的结果对比才有意义。
        base_metrics = {}
        try:
            rb = opt.fast_backtest(
                bars, fv_1d, make_decide(sid, dict(base_params)),
                eval_start=start, eval_end=end)
            bm = rb["metrics"]
            base_metrics = {
                k: bm.get(k) for k in
                ("cum_return", "annual_return", "max_drawdown",
                 "sharpe", "trade_count")
            }
        except Exception:
            base_metrics = {}

        return _clean({
            "strategy_id": sid,
            "asset": asset,
            "period": {"start": start, "end": end},
            "x_param": xkey,
            "y_param": ykey,
            "x_values": xvals,
            "y_values": yvals,
            "matrix": matrix,
            "one_d": one_d,
            "detail": detail,
            "best": res["best"],
            "total": res["total"],
            "metric": "sharpe",
            # 策略默认参数与该参数下的表现：前端据此说明
            # 「最优相对默认改了什么、值不值得改」
            "base_params": base_params,
            "base_metrics": base_metrics,
        })

    # ---- 稳健性检验
    def api_robustness(self, qs):
        sid = _sid_or_primary(qs.get("strategy_id", [""])[0])
        asset = _check_asset(qs.get("asset", ["510300"])[0])
        start = _check_date(qs.get("start", ["2022-01-01"])[0], "起始")
        # 结束日不再默认 2025-12-31：那样会静默把最新行情排除在检验之外，
        # 而且页面上完全看不出来。空值/ latest 一律取该标的数据的最后一个交易日。
        end = qs.get("end", [""])[0]
        if not end or end in ("latest", "NA"):
            end = _asset_last_date(asset) or "2025-12-31"
        else:
            end = _check_date(end, "结束")
        if start > end:
            raise ValueError("起始日期不能晚于结束日期（%s > %s）" % (start, end))
        # 前端 number 框的 min/max 只是提示，地址栏可以绕过；
        # n_sims=-5 原来能跑完并显示「共重采样 -5 次」。
        n_sims = _clamp_int(qs.get("n_sims", ["400"])[0], 50, 1000, 400, "蒙特卡洛次数")

        strat = get_strategy(sid)
        factor_ids = strat.factor_ids
        bars = _bars_for(asset, start, end)
        # 用 enrich 版本：布林带/RSI 等策略需要派生序列，否则恒零交易
        fv = opt.enrich_factor_values(bars, factor_ids)
        decide = make_decide(sid)

        wf = opt.walk_forward(
            bars, factor_ids, lambda p: make_decide(sid, p),
            default_grid(sid) or {}, start, end,
            train_days=189, test_days=63)

        mc = opt.monte_carlo(bars, fv, decide, start, end, n_sims=n_sims)

        ra = opt.regime_analysis(bars, fv, decide, start, end, seg_months=6)

        # 全区间一次性回测（默认参数），作为样本外的参照。
        #
        # 为什么需要它：Walk-forward 拼出的样本外收益通常明显低于
        # 参数优化页那个数字，读者看到「样本外 -3%」会以为策略很糟，
        # 却不知道差距有多少来自「不许看未来」。给出同一区间、同一套
        # 默认参数的一次性回测结果，才能把「策略本身」与「参数选择的
        # 乐观偏差」分开看。注意这里**不做参数寻优**，所以它不是
        # 「样本内最优」，只是「不换参数的一条基线」。
        full = opt.fast_backtest(bars, fv, decide, eval_start=start, eval_end=end)

        # 基准净值（对比用）
        dates = [b["date"] for b in bars]
        i0 = next((i for i, d in enumerate(dates) if d >= start), 0)
        base_close = float(bars[i0]["close"])
        bench_navs = []
        bdates = []
        for b in bars[i0:]:
            if b["date"] > end:
                break
            bench_navs.append(float(b["close"]) / base_close)
            bdates.append(b["date"])

        # 基准按样本外曲线的**日期**对齐，而不是「取前 N 个点」。
        # 原来前端写 navs.slice(0, oos.length)：样本外曲线从第一个测试期
        # （2022-10-19）开始，而基准从评价起点（2022-01-04）开始，
        # 于是「样本外净值」与「买入持有」被画在同一批 X 索引上，
        # 图看起来是同期对比，实际差了整整一个训练期（约 9 个月）。
        # 这里直接给出与 oos_dates 逐个对应的基准净值，口径不会错。
        #
        # 另外必须以**第一个样本外日期**为 1.00 重新归一：
        # 样本外净值序列起于 1.00（每个测试窗口内部都从 1 起算），
        # 若基准沿用「评价起点 = 1」的口径，两条线的起点就不在同一个刻度上，
        # 读者看到「策略 1.00、买入持有 0.95」会以为策略一开始就赢，
        # 实际只是归一化基准不同。同一起点才可比。
        bidx = {d: i for i, d in enumerate(bdates)}
        bench_at_oos = []
        base0 = None
        for d in wf["oos_dates"]:
            j = bidx.get(d)
            if j is None:
                bench_at_oos.append(None)
                continue
            if base0 is None:
                base0 = bench_navs[j]
            bench_at_oos.append((bench_navs[j] / base0) if base0 else None)

        return _clean({
            "strategy_id": sid,
            "asset": asset,
            "walk_forward": {
                "windows": wf["windows"],
                "oos_navs": wf["oos_navs"],
                "oos_dates": wf["oos_dates"],
                "oos_metrics": wf["oos_metrics"],
                "param_stability": wf["param_stability"],
                # 与 oos_dates 一一对应的同期基准（同一交易日、同一起点 1.00）
                "bench_navs_aligned": bench_at_oos,
                # 样本外实际覆盖到哪一天、尾部还剩多少天没被检验。
                #
                # 这不是可有可无的元数据：walk_forward 是「训练 189 日 +
                # 测试 63 日」滚动推进，剩余不足一轮就自然停下。
                # 在 2022-01-01~2026-12-04 上只切出 5 个窗口，
                # 样本外净值的最后一天是 2026-03-06 —— 后面还有 184 个
                # 交易日（约 9 个月）根本没进样本外检验。
                # 原来页面状态行回显的是「请求区间」，读者会以为
                # 2026 全年都验过了，属于最难发现的一类失真。
                "oos_span": {
                    "first": (wf["oos_dates"][0] if wf["oos_dates"] else None),
                    "last": (wf["oos_dates"][-1] if wf["oos_dates"] else None),
                    "uncovered_days": max(
                        0, sum(1 for d in dates
                               if wf["oos_dates"] and d > wf["oos_dates"][-1]
                               and start <= d <= end)),
                    "train_days": 189,
                    "test_days": 63,
                },
            },
            "monte_carlo": {
                "real_cum": mc.get("real_cum"),
                "real_mdd": mc.get("real_mdd"),
                "cum_p05": mc.get("cum_p05"),
                "cum_p25": mc.get("cum_p25"),
                "cum_p50": mc.get("cum_p50"),
                "cum_p75": mc.get("cum_p75"),
                "cum_p95": mc.get("cum_p95"),
                "cum_min": mc.get("cum_min"),
                "cum_max": mc.get("cum_max"),
                "mdd_p50": mc.get("mdd_p50"),
                "mdd_p05": mc.get("mdd_p05"),
                "real_rank": mc.get("real_rank"),
                "prob_positive": mc.get("prob_positive"),
                "prob_beat_real": mc.get("prob_beat_real"),
                "n_sims": mc.get("n_sims"),
                "block_days": mc.get("block_days"),
                "distribution": mc.get("distribution", [])[:600],
            },
            "regime": ra["segments"],
            # 不换参数、全区间跑一遍的参照值（前端用来对比「样本外 vs 一次性」）
            "in_sample_return": full["metrics"].get("cum_return"),
            "in_sample_mdd": full["metrics"].get("max_drawdown"),
            # 实际使用的区间：前端状态行要报出来，避免区间被默认值截断却看不出来
            "period": {"start": start, "end": end},
            "benchmark": {"dates": bdates, "navs": bench_navs},
        })

    # ---- 因子分析
    def api_factor_analysis(self, qs):
        """因子 IC / 分层 / 相关性分析。

        注意：这里**不需要也不该有 strategy_id**。因子检验是纯统计过程
        （因子值与未来收益的秩相关），与任何策略的买卖规则无关。
        早期为了「凑齐参数」默认塞了一个 g01_multi_trend，导致解读里
        莫名出现「多因子趋势共振」，读者会误以为这张图在评价该策略。
        """
        asset = _check_asset(qs.get("asset", ["510300"])[0])
        start = _check_date(qs.get("start", ["2022-01-01"])[0], "起始")
        # 结束日为空/latest 取该标的数据末日，不写死 2025-12-31
        end = qs.get("end", [""])[0]
        if not end or end in ("latest", "NA"):
            end = _asset_last_date(asset) or "2025-12-31"
        else:
            end = _check_date(end, "结束")
        if start > end:
            raise ValueError("起始日期不能晚于结束日期（%s > %s）" % (start, end))
        # 窗口与未来收益期必须有下界：
        #   window=0/-5 → layered_backtest 里 window // 2 为 0、切片空，
        #                 进而 ZeroDivisionError（500）
        #   forward=-1  → close[i + forward] 反向索引，IndexError（500）
        window = _clamp_int(qs.get("window", ["120"])[0], 20, 250, 120, "IC 窗口")
        forward = _clamp_int(qs.get("forward", ["5"])[0], 1, 60, 5, "未来收益期")

        # 默认分析全部因子（不写死 13 个：因子表增删后要跟着变）
        all_ids = [f["factor_id"] for f in factor_catalog()]
        bars = _bars_for(asset, start, end)
        res = fa.analyze_all(bars, all_ids, window=window, forward=forward)
        res["asset"] = asset
        res["period"] = {"start": start, "end": end}
        return _clean(res)

    # ---- 多标的对比
    def api_multi_asset(self, qs):
        sid = _sid_or_primary(qs.get("strategy_id", [""])[0])
        start = _check_date(qs.get("start", ["2022-01-01"])[0], "起始")
        # 默认结束日不能写死 2025-12-31：
        # 数据已到 2026-12-04，写死会让 2026 全年静默缺席，
        # 而页面状态行只显示「完成 N 只」，看不出少算了近一年。
        raw_end = qs.get("end", [""])[0]

        uni = _load_universe()
        assets = [a["asset_id"] for a in uni.get("assets", [])]
        if not assets:
            return {"error": "未找到多标的清单，请先运行 build/fetch_universe.py"}

        # 数据实际边界：前端用它把「结束日期」默认设成最新交易日，
        # 否则页面会一直按写死的旧日期算，看起来像静态数据。
        data_last = uni.get("actual_last")
        if not data_last:
            lasts = [a.get("actual_last") for a in uni.get("assets", [])
                     if a.get("file_ok") and a.get("actual_last")]
            data_last = max(lasts) if lasts else None
        data_first = None
        try:
            p0 = os.path.join(ROOT, "data", "etf_%s.csv" % assets[0])
            r0 = data_mod.load_csv(p0)
            data_first = r0[0]["date"] if r0 else None
        except Exception:
            pass

        # end 传 latest 或为空时，自动取数据最新日
        if not raw_end or raw_end in ("latest", "NA"):
            end = data_last or "2025-12-31"
        else:
            end = _check_date(raw_end, "结束")
        if start > end:
            raise ValueError("起始日期不能晚于结束日期（%s > %s）" % (start, end))

        strat = get_strategy(sid)
        rows = []
        curves = []
        for aid in assets:
            try:
                bars = _bars_for(aid, start, end)
                # 必须用 enrich：否则布林带/RSI 拿不到 bb_upper/rsi_prev，
                # decide 恒返回 None，6 只标的全部零交易、净值是一条横线
                fv = opt.enrich_factor_values(bars, strat.factor_ids)
                decide = make_decide(sid)
                r = opt.fast_backtest(bars, fv, decide,
                                      eval_start=start, eval_end=end)
                m = r["metrics"]

                # 基准：只取评价区间内的日期。
                # 原来 `max(i for i,d in enumerate(dates) if d <= end)` 在
                # 区间整体落在数据之外时（例如 start=2030）会抛
                # 「max() iterable argument is empty」，而这句错误原文
                # 被 except 捕获后直接塞进表格单元格给用户看——
                # 既看不懂又像程序崩了。这里改成显式的可读判断。
                dates = [b["date"] for b in bars]
                idx_in = [i for i, d in enumerate(dates) if start <= d <= end]
                if len(idx_in) < 2:
                    # 区分「一天都没有」与「只有一天」：
                    # 只有一天也算不出收益（需要首尾两个收盘价），
                    # 说成「没有行情数据」会让人以为标的缺数据。
                    if not idx_in:
                        why = "该区间内没有 %s 的行情数据（本地数据可用区间 %s ~ %s）" \
                              % (aid, data_first or "?", data_last or "?")
                    else:
                        why = "该区间内 %s 只有 %d 个交易日，不足 2 天无法计算收益" \
                              % (aid, len(idx_in))
                    rows.append({
                        "asset": aid, "name": _asset_name(uni, aid),
                        "category": _asset_cat(uni, aid),
                        "error": why,
                    })
                    continue
                i0, ie = idx_in[0], idx_in[-1]
                b0 = float(bars[i0]["close"])
                b1 = float(bars[ie]["close"])
                bench = (b1 / b0 - 1) if b0 > 0 else None

                rows.append({
                    "asset": aid,
                    "name": _asset_name(uni, aid),
                    "category": _asset_cat(uni, aid),
                    "cum_return": m.get("cum_return"),
                    "annual_return": m.get("annual_return"),
                    "max_drawdown": m.get("max_drawdown"),
                    "sharpe": m.get("sharpe"),
                    "trade_count": m.get("trade_count"),
                    "total_cost": m.get("total_cost"),
                    "benchmark_return": bench,
                    "excess": (m.get("cum_return") - bench
                               if (m.get("cum_return") != "NA" and bench is not None)
                               else None),
                })
                curves.append({
                    "asset": aid,
                    "name": _asset_name(uni, aid),
                    "dates": r["dates"],
                    "navs": r["navs"],
                })
            except Exception as e:
                rows.append({"asset": aid, "name": _asset_name(uni, aid),
                             "error": "回测失败：%s" % e})

        ok_rows = [r for r in rows if not r.get("error")]
        return _clean({
            "strategy_id": sid,
            "strategy_name": _strategy_name(sid),
            "period": {"start": start, "end": end},
            "rows": rows,
            "curves": curves,
            # 数据边界：前端据此把结束日默认设为最新交易日，
            # 并在页面上写明「数据截止 X，距今 N 天」
            "data_bounds": {
                "first": data_first,
                "last": data_last,
                "aligned": uni.get("aligned"),
            },
            # 「跑了几只、成几只」由后端给出，前端不再自己数：
            # 原来的 okN = rows.length - failed 在「区间无数据」时
            # 会报「完成 5 只」，而那 5 只其实一行结果都没有。
            "summary": {
                "total": len(rows),
                "ok": len(ok_rows),
                "failed": len(rows) - len(ok_rows),
                "traded": sum(1 for r in ok_rows if (r.get("trade_count") or 0) > 0),
            },
            "computed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })

    # ---- 一次跑全部标的（生成正式运行记录）
    def api_run_multi(self, qs):
        return {"note": "请用命令行 python src/run.py --multi 生成多标的运行记录"}

    def send_download(self, run_id, filename):
        if not run_id or not filename:
            self.send_text("需要 run_id 与 file 参数", 400)
            return
        d = _run_dir(run_id)
        safe = os.path.basename(filename)
        path = os.path.join(d, safe)
        if not os.path.exists(path):
            self.send_text("文件不存在：%s" % safe, 404)
            return
        ctype = "application/json" if safe.endswith(".json") else "text/csv"
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Disposition",
                         'attachment; filename="%s"' % safe)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    os.makedirs(RESULTS_DIR, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print("=" * 62)
    print("  因子策略回测系统 v2.0")
    print("  地址： http://127.0.0.1:%d" % PORT)
    print("  数据： %s" % os.path.relpath(DATA_FILE, ROOT))
    print("  因子 %d 个 / 策略 %d 个" % (len(factor_catalog()),
                                        len(strategy_catalog())))
    print("  按 Ctrl+C 停止")
    print("=" * 62)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        server.shutdown()


if __name__ == "__main__":
    main()