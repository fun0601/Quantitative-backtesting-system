# -*- coding: utf-8 -*-
"""图表实时解读。

设计原则：
  1. **不引入第三方依赖** —— 只用 urllib 调 OpenAI 兼容接口，不装 SDK。
  2. **数据先算准，再交给模型** —— 后端从图表数据里提取客观事实
     （极值、拐点、胜率、相关符号等），模型只负责把这些事实
     组织成通顺的中文解读，不允许它自己编数字。
  3. **无 Key 也能用** —— 没有配置 API Key 时，自动退回本地规则模板，
     保证界面在任何环境下都有解读，不会空白。

配置方式（二选一）：
  · 环境变量：LLM_API_KEY / LLM_BASE_URL / LLM_MODEL
  · 项目根目录 llm_config.json：
        {"api_key": "sk-...", "base_url": "https://api.deepseek.com/v1",
         "model": "deepseek-chat"}
  建议用环境变量，避免密钥进入提交包。
"""

import json
import os
import re
import urllib.error
import urllib.request

# 本文件位于 src/core/，需上溯两级才是项目根目录
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CONFIG_FILE = os.path.join(ROOT, "llm_config.json")

# 缓存：同一组数据不重复调用模型（避免刷新页面就烧钱）
_CACHE = {}
_CACHE_MAX = 200


# ------------------------------------------------------------------ 配置
def load_config():
    """读取配置。环境变量优先于 json 文件。"""
    cfg = {"api_key": "", "base_url": "", "model": "", "timeout": 60}
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                cfg.update({k: v for k, v in json.load(f).items() if v})
        except Exception:
            pass
    for env, key in (("LLM_API_KEY", "api_key"),
                     ("LLM_BASE_URL", "base_url"),
                     ("LLM_MODEL", "model")):
        v = os.environ.get(env)
        if v:
            cfg[key] = v
    return cfg


def status():
    """给前端的状态：是否已配置、用哪个模型。不泄露密钥。"""
    cfg = load_config()
    ok = bool(cfg.get("api_key"))
    return {
        "enabled": ok,
        "model": cfg.get("model") or "",
        "base_url": cfg.get("base_url") or "",
        "mode": "llm" if ok else "local",
        "hint": "" if ok else
                "未配置 API Key，当前使用本地规则解读。"
                "如需大模型解读，设置环境变量 LLM_API_KEY（可选 LLM_BASE_URL、LLM_MODEL），"
                "或在本目录建 llm_config.json。",
    }


# ------------------------------------------------------------------ 调用模型
def _chat(messages, cfg=None, max_tokens=2000):
    """调用 OpenAI 兼容接口。

    注意：deepseek-v4.1-flash 是推理模型，会先产生 reasoning_tokens
    再输出正文。max_tokens 若只给 700，正文常被截断，故默认放宽到 2000。
    """
    cfg = cfg or load_config()
    key = cfg.get("api_key")
    if not key:
        raise RuntimeError("未配置 API Key")

    base = (cfg.get("base_url") or "https://api.deepseek.com/v1").rstrip("/")
    url = base + "/chat/completions"
    payload = json.dumps({
        "model": cfg.get("model") or "deepseek-chat",
        "messages": messages,
        "temperature": 0.3,      # 偏低，减少每次说法不一致
        "max_tokens": max_tokens,
    }).encode("utf-8")

    req = urllib.request.Request(url, data=payload, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + key,
    })
    try:
        with urllib.request.urlopen(req, timeout=cfg.get("timeout", 60)) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "ignore")[:200]
        except Exception:
            pass
        raise RuntimeError("模型接口返回 %s：%s" % (e.code, body))
    except urllib.error.URLError as e:
        raise RuntimeError("无法连接模型接口：%s" % e.reason)

    try:
        return data["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError):
        raise RuntimeError("模型返回格式异常：%s" % str(data)[:200])


# ------------------------------------------------------------------ 事实提取
def _pct(v, d=2):
    if v is None or v == "NA":
        return "NA"
    try:
        return ("%+." + str(d) + "f%%") % (float(v) * 100)
    except (TypeError, ValueError):
        return "NA"


def _num(v, d=2):
    try:
        return ("%." + str(d) + "f") % float(v)
    except (TypeError, ValueError):
        return "NA"


def _pct_abs(v, d=2):
    """取绝对值再格式化成百分比。

    用在已经有「上涨 / 下跌」这类方向词的句子里，
    否则会出现「下跌 -25.00%」这种正负号重复的写法。
    """
    try:
        return ("%." + str(d) + "f%%") % (abs(float(v)) * 100)
    except (TypeError, ValueError):
        return "NA"


def subject_of(ctx):
    """从 ctx 里取出「本次解读针对谁」，拼成可读的指代。

    前端会在 ctx.subject 里带上 {"name":..., "id":...}。
    返回 (事实行, 传给 prompt 的解读对象)。
    """
    s = ctx.get("subject") or {}
    name = (s.get("name") or "").strip()
    sid = (s.get("id") or "").strip()
    asset = (s.get("asset") or "").strip()
    if not name and not sid:
        return "", ""
    # 前端可能把名字已经写成「多因子趋势共振（g01_multi_trend）」，
    # 这时不能再拼一次 ID，否则会出现「…（g01_multi_trend）（g01_multi_trend）」
    if sid and sid in name:
        label = name
    elif sid and sid != name:
        label = "%s（%s）" % (name, sid) if name else sid
    else:
        label = name
    if asset and asset not in label:
        label += "，标的 %s" % asset
    return "本次解读对象：%s。" % label, label


# 参数键名 → 中文，与前端 PARAM_LABEL 保持一致
PARAM_LABEL = {
    "entry_adx": "入场 ADX 阈值", "exit_adx": "离场 ADX 阈值",
    "entry_gap": "入场均线比值门槛", "exit_gap": "离场均线比值门槛",
    "period": "布林带窗口（日）", "nbdev": "布林带标准差倍数",
    "fast": "MACD 快线周期（日）", "slow": "MACD 慢线周期（日）",
    "oversold": "RSI 超卖阈值", "overbought": "RSI 超买阈值",
    "entry_score": "入场分数门槛", "exit_score": "离场分数门槛",
    "entry_ma": "入场均线", "exit_ma": "离场均线",
    "entry_roc": "入场动量", "entry_score_gap": "入场分数差",
}


def _fmt_param(v):
    """参数值：整数就显示整数，避免出现 25.00 这种无意义的两位小数。"""
    try:
        f = float(v)
        return str(int(f)) if f == int(f) else ("%g" % f)
    except (TypeError, ValueError):
        return str(v)

def bench_label(ctx):
    """基准的可读名称：「买入持有（510300）」。

    注意 asset 本身可能已带括号（前端传「沪深300ETF（510300）」），
    直接套娃会变成「买入持有（沪深300ETF（510300））」，故先剥掉外层。
    """
    sb = ctx.get("subject") or {}
    a = (sb.get("asset") or "").strip()
    if not a:
        return "买入持有"
    m = re.match(r"^[^（）]*（([^（）]+)）$", a)
    if m:
        a = m.group(1)
    return "买入持有（%s）" % a


def scope_facts(ctx):
    """把「这张图在讲什么」显式写成事实。

    参数优化/稳健性/因子分析这几张图同时牵扯策略、标的、因子、参数，
    若不说明白，模型只能写「策略跑赢基准」「因子表现分化」这类
    放到任何图上都成立、却看不出对象的空话。

    ctx.scope   ：固定条件与变化对象（每条独立成句）
    ctx.caveat  ：这张图不覆盖的范围，提醒模型不要越界外推
    """
    out = []
    for s in (ctx.get("scope") or []):
        s = (s or "").strip()
        if s:
            out.append(s if s.endswith(("。", "；")) else s + "。")
    for s in (ctx.get("caveat") or []):
        s = (s or "").strip()
        if s:
            out.append("注意：" + (s if s.endswith(("。", "；")) else s + "。"))
    return out


def facts_nav(ctx):
    """净值曲线：指定策略 vs 基准的对比事实。

    策略名从 ctx.subject 取，拼进每一条事实里——
    否则模型只看到「主策略」两个字，只能含糊地说"该策略"。
    """
    m = ctx.get("metrics", {})
    main = m.get("main") or {}
    bench = m.get("bench") or {}
    start = ctx.get("start", "NA")
    end = ctx.get("end", "NA")

    s = ctx.get("subject") or {}
    sname = (s.get("name") or "").strip()
    sid = (s.get("id") or "").strip()
    asset = (s.get("asset") or "").strip()
    # 首次出现用全名+ID，后文用简称，读者能明确知道是哪个策略。
    # 若前端给的 name 已含 ID（如「多因子趋势共振（g01_multi_trend）」），
    # 不再重复拼接，否则会变成「…（id）（id）」。
    full = sname
    if sid and sid not in sname and sid != sname:
        full = "%s（%s）" % (sname, sid) if sname else sid
    # 简称去掉括号里的 ID，正文里反复出现 ID 太啰嗦
    short = re.sub(r"（[^）]*）$", "", sname).strip() or sid or "该策略"
    bench_name = bench_label(ctx)

    out = []
    if full:
        out.append("本次解读的策略是 %s%s。"
                   % (full, "，标的 %s" % asset if asset else ""))
    out += [
        "评价区间 %s 至 %s。" % (start, end),
        "%s 累计收益 %s，%s %s，超额 %s。"
        % (short, _pct(main.get("cum_return")), bench_name,
           _pct(bench.get("cum_return")),
           _pct((main.get("cum_return") or 0) - (bench.get("cum_return") or 0))
           if main.get("cum_return") is not None and bench.get("cum_return") is not None
           else "NA"),
        "%s 年化 %s，%s 年化 %s。"
        % (short, _pct(main.get("annual_return"), 2),
           bench_name, _pct(bench.get("annual_return"), 2)),
        "%s 最大回撤 %s，%s 最大回撤 %s。"
        % (short, _pct(main.get("max_drawdown")),
           bench_name, _pct(bench.get("max_drawdown"))),
        "%s 夏普 %s，卡玛 %s，交易 %s 笔，总成本 %s 元。"
        % (short, _num(main.get("sharpe")), _num(main.get("calmar")),
           main.get("trade_count", "NA"), _num(main.get("total_cost"))),
    ]
    # 曲线形态
    if ctx.get("nav_peak"):
        out.append("净值最高点出现在 %s（%.4f），终点为 %.4f。"
                   % (ctx["nav_peak"].get("date", "NA"),
                      ctx["nav_peak"].get("nav", 0), ctx.get("nav_last", 0)))
    if ctx.get("nav_flat_ratio") is not None:
        out.append("有 %.0f%% 的交易日处于空仓（净值水平不动）。"
                   % (ctx["nav_flat_ratio"] * 100))
    return out


def facts_position(ctx):
    """仓位副图：持仓占比事实。"""
    r = ctx.get("hold_ratio")
    if r is None:
        return ["未统计到持仓占用的比例。"]
    return [
        "整个评价期内，有 %.1f%% 的交易日持有仓位，%.1f%% 的交易日空仓。"
        % (r * 100, (1 - r) * 100),
        "按 %s 笔交易计算，平均每 %.1f 个交易日发生一次调仓。"
        % (ctx.get("trade_count", "NA"),
           (ctx.get("total_days", 0) / max(1, ctx.get("trade_count") or 1))),
    ]


def facts_drawdown(ctx):
    """回撤曲线事实。"""
    out = []
    if ctx.get("dd_max") is not None:
        out.append("最大回撤 %.2f%%，出现在 %s。"
                   % (ctx["dd_max"] * 100, ctx.get("dd_max_date", "NA")))
    if ctx.get("dd_recover_days"):
        out.append("从最深回撤恢复到前高用了约 %d 个交易日。"
                   % int(ctx["dd_recover_days"]))
    if ctx.get("dd_underwater_ratio") is not None:
        out.append("有 %.0f%% 的时间净值处于水下（低于前高）。"
                   % (ctx["dd_underwater_ratio"] * 100))
    if ctx.get("dd_bench_max") is not None:
        out.append("同期基准最大回撤 %.2f%%，策略回撤%s基准。"
                   % (ctx["dd_bench_max"] * 100,
                      "小于" if (ctx.get("dd_max") or 0) > (ctx.get("dd_bench_max") or 0)
                      else "大于"))
    return out or ["未取到回撤数据。"]


def facts_walkforward(ctx):
    """Walk-forward：样本外表现事实。"""
    nm = _subject_short(ctx)
    sb = ctx.get("subject") or {}
    bl = bench_label(ctx)
    pn = ctx.get("wf_param_names") or "参数"
    out = []
    if ctx.get("wf_windows"):
        out.append("%s 共切出 %d 个前后相接的窗口，每个窗口在训练期挑 %s 的最优值，"
                   "再到紧接的测试期验证。" % (nm, ctx["wf_windows"], pn))
    if ctx.get("wf_consistency") is not None:
        out.append("测试期取得正收益的窗口占 %.0f%%（%s）。"
                   % (ctx["wf_consistency"] * 100,
                      "多数窗口有效" if ctx["wf_consistency"] >= 0.6
                      else "过半数窗口失效"))
    if ctx.get("wf_param_stable"):
        out.append("各窗口选出的 %s 并不固定：%s。" % (pn, ctx["wf_param_stable"]))
    if ctx.get("wf_oos_return") is not None:
        out.append("把所有测试期拼起来的样本外净值累计 %s。" % _pct(ctx["wf_oos_return"]))
    # 样本外常常明显低于「同一区间不换参数跑一遍」的结果，这是滚动选参的
    # 乐观偏差被挤掉后的正常现象。不给这个参照，读者会以为策略失效。
    if ctx.get("wf_insample") is not None and ctx.get("wf_oos_return") is not None:
        gap = ctx["wf_insample"] - ctx["wf_oos_return"]
        out.append("参照：同区间用默认参数一次跑完的累计收益为 %s，"
                   "与样本外相差 %s，这部分差距来自「不许用未来信息挑参数」。"
                   % (_pct(ctx["wf_insample"]), _pct(gap)))
    return out or ["未取到 Walk-forward 数据。"]


def facts_montecarlo(ctx):
    """蒙特卡洛：收益分布事实。"""
    nm = _subject_short(ctx)
    out = []
    if ctx.get("mc_sims"):
        out.append("把 %s 的成交记录随机重排 %s 次（每次取 %s 个交易日的区块），"
                   "得到收益分布。"
                   % (nm, ctx.get("mc_sims"), ctx.get("mc_block") or "NA"))
    if ctx.get("mc_actual") is not None:
        out.append("%s 真实交易的累计收益为 %s。" % (nm, _pct(ctx["mc_actual"])))
    if ctx.get("mc_pct"):
        p = ctx["mc_pct"]
        out.append("重排后的收益分位：5%% 为 %s、50%% 为 %s、95%% 为 %s。"
                   % (_pct(p.get("p5")), _pct(p.get("p50")), _pct(p.get("p95"))))
        if ctx.get("mc_rank") is not None:
            out.append("真实结果排在第 %.0f 百分位（%s）。"
                       % (ctx["mc_rank"] * 100,
                          "高于多数重排结果，说明对交易顺序依赖较小"
                          if ctx["mc_rank"] >= 0.7 else
                          "低于多数重排结果，说明收益依赖特定交易顺序"
                          if ctx["mc_rank"] <= 0.3 else
                          "处于中位，收益对交易顺序不敏感"))
    return out or ["未取到蒙特卡洛数据。"]


def facts_regime(ctx):
    """分段表现事实。"""
    segs = ctx.get("segments") or []
    if not segs:
        return ["未取到分段数据。"]
    wins = [s for s in segs if (s.get("excess") or 0) > 0]
    # 分段图本身就是「某个策略 vs 买入持有」，必须点名，否则每条都是「策略」「基准」
    nm = _subject_short(ctx)
    sb = ctx.get("subject") or {}
    bl = bench_label(ctx)
    out = ["共 %d 个半年段，%s 跑赢 %s 的有 %d 段、跑输 %d 段。"
           % (len(segs), nm, bl, len(wins), len(segs) - len(wins))]
    best = max(segs, key=lambda s: s.get("excess") or -9)
    worst = min(segs, key=lambda s: s.get("excess") or 9)
    out.append("超额最高的是 %s 这半年：%s %s、%s %s、超额 %s。"
               % (best.get("range", "NA"), nm, _pct(best.get("strategy")),
                  bl, _pct(best.get("benchmark")), _pct(best.get("excess"))))
    out.append("超额最低的是 %s 这半年：%s %s、%s %s、超额 %s。"
               % (worst.get("range", "NA"), nm, _pct(worst.get("strategy")),
                  bl, _pct(worst.get("benchmark")), _pct(worst.get("excess"))))
    return out


def facts_ic(ctx):
    """因子 IC 事实。

    只报「谁最高、几个显著」信息量很低，读者看完不知道该怎么用。
    这里补三类真正能支撑决策的事实：
      1. 稳不稳   —— ICIR 与 IC 为正的期数占比（命中率）
      2. 有没有梯度 —— 分层是否单调、首尾差多大
      3. 在变强还是变弱 —— IC 序列前后半段均值的变化
    有了这三条，模型才讲得出「哪个因子现在还能用、哪个正在失效」。
    """
    factors = ctx.get("factors") or []
    if not factors:
        return ["未取到因子 IC 数据。"]

    # 同一个页面挂了两个解读框（IC 柱状图 + 下方因子表），
    # 若喂完全相同的事实，模型会写出两段几乎一样的文字，读者觉得重复。
    # 这里按 view 分工：chart 讲「排序与形态」，table 讲「筛选与取舍」。
    if (ctx.get("view") or "") == "table":
        return _ic_screening_facts(ctx, factors)

    sig = [f for f in factors if abs(_f(f.get("t")) or 0) >= 2]
    pos = [f for f in factors if (_f(f.get("ic")) or 0) > 0]
    out = ["%d 个因子中，|t|≥2 的显著因子 %d 个，IC 为正（因子值高则后续易涨）"
           "的 %d 个。" % (len(factors), len(sig), len(pos))]

    # 1) 强弱榜：IC 有方向，负 IC 也是有效信息（反向用），故按绝对值排
    ranked = sorted(factors, key=lambda f: -abs(_f(f.get("ic")) or 0))
    head = ranked[:3]
    out.append("IC 绝对值最高的三个依次是：%s。"
               % "、".join("%s %s（t=%s）"
                          % (h.get("name"), _num(h.get("ic"), 3),
                             _num(h.get("t"), 1)) for h in head))
    # 点明方向，避免读者以为负 IC 就没用
    neg_in_top = [h for h in head if (_f(h.get("ic")) or 0) < 0]
    if neg_in_top:
        out.append("%s 的 IC 为负，说明因子值越高后续收益越低，"
                   "若要使用需反向理解（高位看跌）。"
                   % "、".join(h.get("name") for h in neg_in_top))

    # 2) 稳定性：ICIR 与正 IC 占比，这是「能不能用」的关键
    stable = [f for f in factors
              if _f(f.get("icir")) is not None and (_f(f.get("icir")) or 0) >= 0.5
              and abs(_f(f.get("t")) or 0) >= 2]
    if stable:
        out.append("按 ICIR（IC 均值除以 IC 标准差，衡量稳定性）看，"
                   "ICIR≥0.5 且显著的因子有 %d 个：%s。ICIR 越高说明该因子"
                   "的方向越少反复，实战中比单看 IC 高低更可靠。"
                   % (len(stable),
                      "、".join("%s（ICIR %s）"
                                % (f.get("name"), _num(f.get("icir"), 2))
                                for f in sorted(
                                    stable, key=lambda f: -(_f(f.get("icir")) or 0)))))
    weak = [f for f in factors
            if _f(f.get("icir")) is not None and abs(_f(f.get("t")) or 0) >= 2
            and (_f(f.get("icir")) or 0) < 0.3]
    if weak:
        out.append("%s 虽然 t 值显著，但 ICIR 不足 0.3，说明 IC 在正负之间来回摆，"
                   "单独依赖它风险较大。"
                   % "、".join(f.get("name") for f in weak[:3]))

    # 3) 分层梯度：单调性比 IC 数值更直观
    mono = [f for f in factors if f.get("monotonic") is True]
    if mono:
        m = max(mono, key=lambda f: abs(_f(f.get("spread")) or 0))
        out.append("分层收益呈完全单调的因子有 %d 个，其中梯度最陡的是 %s，"
                   "因子值最低组与最高组的后续收益相差 %s。"
                   % (len(mono), m.get("name"), _pct(m.get("spread"), 3)))
    else:
        out.append("没有任何因子的 5 组分层收益呈现完全单调，"
                   "说明这些因子与后续收益的关系都不是简单线性，"
                   "按单一阈值使用会比按连续打分更难奏效。")

    # 4) 时效性：IC 在变强还是变弱
    # 只在**本身在全样本已显著**的因子里讨论时效，否则会出现
    # 「一个本来就无效的因子正在衰减」这种没意义的结论；
    # 同时要求前后半段的符号一致，符号翻转属于「方向变了」而非「变弱」，
    # 那是另一回事，不该混在一起说成衰减。
    def _drift_ok(f):
        if abs(_f(f.get("t")) or 0) < 2:
            return False
        d = _f(f.get("ic_drift"))
        a, b = _f(f.get("ic_first")), _f(f.get("ic_second"))
        if d is None or a is None or b is None:
            return False
        if abs(d) < 0.05:
            return False
        return (a > 0) == (b > 0)     # 符号必须一致，排除方向翻转

    fading = [f for f in factors if _drift_ok(f) and (_f(f.get("ic_drift")) or 0) < 0]
    rising = [f for f in factors if _drift_ok(f) and (_f(f.get("ic_drift")) or 0) > 0]
    if fading:
        f0 = min(fading, key=lambda f: _f(f.get("ic_drift")))
        out.append("把 IC 序列切成前后两段，%s 的有效性在减弱："
                   "前半段 IC 均值 %s，后半段降到 %s，方向未变但幅度明显收窄。"
                   % (f0.get("name"), _num(f0.get("ic_first"), 3),
                      _num(f0.get("ic_second"), 3)))
    if rising:
        r0 = max(rising, key=lambda f: _f(f.get("ic_drift")))
        out.append("%s 则相反，IC 均值从前半段 %s 升到后半段 %s，近期在增强。"
                   % (r0.get("name"), _num(r0.get("ic_first"), 3),
                      _num(r0.get("ic_second"), 3)))

    # 5) 完全无效的因子，别让读者以为它们还有用
    dead = [f for f in factors if abs(_f(f.get("t")) or 0) < 2]
    if dead:
        out.append("%s 的 |t| 不足 2，在这段样本里与后续收益没有可靠关系，"
                   "可视为无效因子。" % "、".join(f.get("name") for f in dead[:3]))

    if ctx.get("window"):
        cnt = int(_f((factors[0] or {}).get("n")) or 0)
        out.append("以上 IC 用过去 %s 日的因子值与未来 %s 日收益计算%s。"
                   % (ctx["window"], ctx.get("forward", "NA"),
                      "，共 %d 次滚动观测" % cnt if cnt else ""))
    # 因子检验与任何策略无关，明确写一句，避免模型自己脑补出某个策略
    out.append("这一步是纯统计检验（因子值与未来收益的秩相关），"
               "不涉及任何策略的买卖规则或收益表现。")
    return out


def _ic_screening_facts(ctx, factors):
    """因子表专用事实：按「能不能用」的标准做交叉筛选。

    与 IC 柱状图的解读分工不同——那边看排序和柱子形态，
    这边回答「表里哪几行值得留下、每一列该怎么读」。
    """
    out = []
    n = len(factors)

    def ok_t(f):
        return abs(_f(f.get("t")) or 0) >= 2

    def ok_icir(f):
        return (_f(f.get("icir")) is not None
                and (_f(f.get("icir")) or 0) >= 0.5)

    pass_all = [f for f in factors if ok_t(f) and ok_icir(f)
                and f.get("monotonic") is True]
    pass_two = [f for f in factors if ok_t(f) and ok_icir(f)]
    only_sig = [f for f in factors if ok_t(f) and not ok_icir(f)]
    dead = [f for f in factors if not ok_t(f)]

    out.append("按「三项都达标」（|t|≥2、ICIR≥0.5、分层单调）筛，%d 个因子里"
               "只有 %d 个全过：%s。"
               % (n, len(pass_all),
                  "、".join(f.get("name") for f in pass_all) if pass_all else "无"))
    out.append("放宽到「显著且 ICIR≥0.5」有 %d 个：%s，这些是表里可以优先保留的行。"
               % (len(pass_two),
                  "、".join("%s（ICIR %s）" % (f.get("name"), _num(f.get("icir"), 2))
                            for f in pass_two)))
    if only_sig:
        out.append("%s 显著但 ICIR 偏低，意味着 IC 的方向反复，"
                   "表里它们的 t 值有星号却不该据此加重权重。"
                   % "、".join(f.get("name") for f in only_sig))
    if dead:
        out.append("%s 连显著性都没过，表里这几行可以直接排除。"
                   % "、".join(f.get("name") for f in dead))

    # 各列该怎么读，避免读者只看 IC 均值一列
    out.append("读这张表要同时看四列：IC 均值给方向与强度，IC 标准差和 ICIR 一起看"
               "稳定性（ICIR = IC 均值 / IC 标准差），正 IC 占比看方向有多一致，"
               "分层单调与首尾组差看的是能否直接转成交易信号。")

    # 提醒单看某一列的陷阱
    if pass_two:
        top_ic = max(factors, key=lambda f: abs(_f(f.get("ic")) or 0))
        if top_ic not in pass_two:
            out.append("注意 %s 的 IC 绝对值最大，但稳定性或单调性不达标，"
                       "只看 IC 均值这一列会误判。"
                       % top_ic.get("name"))
    out.append("这张表衡量的是因子与后续收益的单调相关性，是纯统计检验，"
               "不涉及任何策略的买卖规则或收益表现。")
    return out


def facts_layer(ctx):
    """分层收益事实。"""
    layers = ctx.get("layers") or []
    if not layers:
        return ["未取到分层数据。"]
    vals = [l.get("ret") or 0 for l in layers]
    mono_up = all(vals[i] <= vals[i + 1] for i in range(len(vals) - 1))
    mono_down = all(vals[i] >= vals[i + 1] for i in range(len(vals) - 1))
    fname = ctx.get("factor_name", "NA")
    fid = ctx.get("factor_id") or ""
    out = ["因子 %s%s 按取值从低到高分 5 组，各组后续 %s 日平均收益依次为：%s。"
           % (fname, "（%s）" % fid if fid else "",
              ctx.get("forward", "NA"),
              "、".join(_pct(v) for v in vals))]
    out.append("第 1 组（因子值最低）%s，第 5 组（最高）%s，首尾差 %s。"
               % (_pct(vals[0]) if vals else "NA",
                  _pct(vals[-1]) if len(vals) >= 2 else "NA",
                  _pct(vals[-1] - vals[0]) if len(vals) >= 2 else "NA"))
    out.append("5 组收益%s单调%s。"
               % ("完全" if (mono_up or mono_down) else "不",
                  "（因子值越高、后续收益越高）" if mono_up else
                  "（因子值越高、后续收益越低，属反向因子）" if mono_down else
                  "，说明该因子与后续收益不是简单的线性关系"))
    out.append("这是单因子的分组统计，不涉及任何策略如何买卖，"
               "也不等于按该因子单独交易就能获得该收益。")
    return out


def facts_corr(ctx):
    """相关性矩阵事实。"""
    pairs = ctx.get("high_pairs") or []
    n = ctx.get("n_factors")
    head = ("共 %d 个因子两两配对，共 %d 组。" % (n, n * (n - 1) // 2)
            if n else "")
    if not pairs:
        return ([head] if head else []) + [
            "没有任何一对因子的 |r| 超过 0.8，说明这些因子各自衡量不同维度的信息，"
            "不存在重复计算。"]
    # 正相关与负相关要分开说：正相关是「同向重叠」，
    # 负相关是「反向重叠」——信息同样冗余（一个完全是另一个取负号），
    # 但说成「讲同一件事」会让读者误以为因子方向一致，故分别表述。
    pos = [p for p in pairs if (_f(p.get("r")) or 0) > 0]
    neg = [p for p in pairs if (_f(p.get("r")) or 0) < 0]
    out = ([head] if head else []) + [
        "有 %d 对因子的 |r| 超过 0.8，信息高度重叠（其中 %d 对正相关、%d 对负相关）。"
        % (len(pairs), len(pos), len(neg))]
    # 按相关强度排序后取前 5，避免恰好前几条都围绕同一个因子打转，
    # 读者会误以为只有那个因子有问题
    strongest = sorted(pairs, key=lambda p: -abs(_f(p.get("r")) or 0))
    for p in strongest[:5]:
        r = _f(p.get("r")) or 0
        if abs(r) > 0.95:
            note = "，几乎是同一个指标"
        elif r > 0:
            note = "，同向重叠"
        else:
            note = "，反向重叠（一个近似是另一个取负号）"
        out.append("%s 与 %s 的相关系数 %s%s。"
                   % (p.get("a"), p.get("b"), _num(r, 2), note))
    if len(pairs) > 5:
        out.append("另有 %d 对未逐一列出。" % (len(pairs) - 5))

    # 卷入次数最多的因子：一次说清「哪个因子最纠缠」，
    # 比逐对罗列更能帮读者判断该砍掉谁
    deg = {}
    for p in pairs:
        for k in ("a", "b"):
            v = p.get(k)
            if v:
                deg[v] = deg.get(v, 0) + 1
    if deg:
        worst = max(deg, key=lambda k: deg[k])
        out.append("%s 卷入 %d 对冗余，是纠缠最严重的因子。"
                   % (worst, deg[worst]))
        heavy = [k for k, v in deg.items() if v >= 3]
        if len(heavy) >= 3:
            # 不能说「这几个几乎两两相关」——它们是通过共同的高相关因子
            # 串起来的，集合内部未必两两相关（例如 A~B 与 A~C 强，B~C 可能弱）
            out.append("%s 这 %d 个因子都卷入至少 3 对冗余，彼此通过共同因子串联，"
                       "合起来实际提供的独立方向明显少于 %d 个。"
                       % ("、".join(heavy), len(heavy), len(heavy)))

    # 明确「不相关 ≠ 有用」，避免读者把低相关误读成好因子
    out.append("相关性低只说明这些因子彼此不重复，不代表每个都有预测力；"
               "本图不涉及收益与策略表现，因子是否有效要看 IC 与分层结果。")
    return out


def facts_multi(ctx):
    """多标的超额事实。

    这里的每个结论都必须由本次数据推出：
    早先把「最差那只一定是单边上涨、反复进出错过主升浪」写死，
    换策略或换区间后必然与表格矛盾（跑输也可能是策略压根没信号）。
    """
    rows = ctx.get("rows") or []
    if not rows:
        return ["未取到多标的数据。"]
    ok = [r for r in rows if r.get("excess") is not None]
    if not ok:
        return ["本次未得到有效结果，" + "；".join(
            "%s：%s" % (r.get("asset"), r.get("error")) for r in rows
            if r.get("error")) or "所有标的均未产生交易。"]

    pool = [r for r in ok if r.get("role") == "asset_pool"]
    checks = [r for r in ok if r.get("role") != "asset_pool"]
    wins = [r for r in checks if r["excess"] > 0]
    losses = [r for r in checks if r["excess"] <= 0]
    nm = _subject_short(ctx)
    per = ctx.get("period") or {}

    head = "本图检验的策略是 %s" % nm
    if per.get("start"):
        head += "，区间 %s 至 %s。" % (per.get("start"), per.get("end"))
    else:
        head += "。"
    out = [head + "同一套规则逐一跑 %d 只标的。" % len(ok)]

    if pool:
        p = pool[0]
        out.append("资产池 %s %s 超额 %s（策略收益 %s，买入持有 %s）。"
                   % (p.get("asset"), p.get("name") or "",
                      _pct(p.get("excess")),
                      _pct(p.get("cum_return")), _pct(p.get("benchmark_return"))))
    else:
        out.append("本次结果里没有资产池标的，只列出了检验样本。")

    if checks:
        out.append("其余 %d 只检验样本中 %d 只跑赢、%d 只跑输。"
                   % (len(checks), len(wins), len(losses)))
        # 逐只点名，避免只说「有的跑赢有的跑输」这种看不出对象的表述
        detail = "；".join(
            "%s（%s）%s" % (r.get("name"), r.get("category"),
                            _pct(r.get("excess")))
            for r in checks)
        out.append("逐只超额：" + detail + "。")

        worst = min(checks, key=lambda r: r["excess"])
        if worst["excess"] <= 0:
            # 跑输的归因分几种，按实际数字判断，不预设结论
            try:
                br = float(worst.get("benchmark_return"))
            except (TypeError, ValueError):
                br = None
            tc = worst.get("trade_count")
            if br is not None and br > 1:
                why = ("它在样本期内单边上涨超过 100%%（买入持有 %s），"
                       "策略反复进出反而错过主升浪。" % _pct(br))
            elif br is not None and br > 0.2:
                why = ("该标的样本期内上涨 %s，策略的离场规则让它空仓错过了部分涨幅。"
                       % _pct_abs(br))
            elif tc is not None and tc <= 3:
                why = ("策略在该标的上只成交 %s 次，说明入场条件几乎没被触发，"
                       "规则并未真正生效。" % tc)
            elif br is not None and br < 0:
                why = ("该标的样本期内下跌 %s，策略虽减少了损失，"
                       "但仍未跑赢一路持有的基准。" % _pct_abs(br))
            else:
                why = "策略在该标的上未能取得正向超额。"
            out.append("最差的是 %s（%s），超额 %s，%s"
                       % (worst.get("name"), worst.get("category"),
                          _pct(worst["excess"]), why))
    return out


def facts_optheat(ctx):
    """参数热力图事实。

    这张图固定策略/标的/区间，只让两个参数变化。事实里必须写清
    「横轴是什么参数、纵轴是什么参数、各扫了哪些值」，
    否则模型只能说「参数敏感」却说不出敏感的是哪个参数。
    """
    b = ctx.get("best") or {}
    xl = ctx.get("x_label") or ctx.get("x_param") or "横轴参数"
    yl = ctx.get("y_label") or ctx.get("y_param") or "纵轴参数"
    xv = ctx.get("x_values") or []
    yv = ctx.get("y_values") or []
    out = []
    # 网格规模已由 ctx.scope 说明，这里不再重复，只补充「最优在哪、差距多大」
    if b.get("params"):
        # 用中文参数名，不要直接把 entry_adx 这种键名抛给读者
        named = ["%s=%s" % (PARAM_LABEL.get(k, k), _fmt_param(v))
                 for k, v in b["params"].items()]
        out.append("夏普最高的组合是 %s。" % "、".join(named))
    if b.get("metrics"):
        out.append("该组合夏普 %s、累计收益 %s、最大回撤 %s、交易 %s 笔。"
                   % (_num(b["metrics"].get("sharpe")),
                      _pct(b["metrics"].get("cum_return")),
                      _pct(b["metrics"].get("max_drawdown")),
                      b["metrics"].get("trade_count", "NA")))
    if ctx.get("sharpe_range"):
        lo, hi = ctx["sharpe_range"]
        out.append("整个网格的夏普从 %s 到 %s，极差 %s。"
                   % (_num(lo), _num(hi), _num(hi - lo)))
    if ctx.get("best_is_edge"):
        out.append("注意：最优点落在网格边缘（%s 或 %s 的边界值），"
                   "真实最优可能在此扫描范围之外，需扩大区间再确认。"
                   % (xl, yl))
    return out or ["未取到参数网格数据。"]


def facts_metrics(ctx):
    """指标对比表：11 项指标的横向对比事实。"""
    m = ctx.get("metrics") or {}
    main = m.get("main") or {}
    bench = m.get("bench") or {}
    keys = [
        ("cum_return", "累计收益"), ("annual_return", "年化收益"),
        ("max_drawdown", "最大回撤"), ("annual_vol", "年化波动"),
        ("sharpe", "夏普"), ("calmar", "卡玛"), ("sortino", "索提诺"),
        ("win_rate", "胜率"), ("turnover", "换手"),
        ("trade_count", "交易笔数"), ("total_cost", "总成本"),
    ]
    out = []
    # 指标表也点名策略：原来每行都写「策略」「基准」，读者不知道说的是谁
    nm = _subject_short(ctx)
    s = ctx.get("subject") or {}
    bench_name = bench_label(ctx)
    for k, label in keys:
        a, b = main.get(k), bench.get(k)
        if a is None and b is None:
            continue
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            # 收益/风险类用百分比，比率类用数值
            if k in ("cum_return", "annual_return", "max_drawdown",
                     "annual_vol", "win_rate", "turnover"):
                out.append("%s：%s %s，%s %s。"
                           % (label, nm, _pct(a), bench_name, _pct(b)))
            else:
                out.append("%s：%s %s，%s %s。"
                           % (label, nm, _num(a), bench_name, _num(b)))
        else:
            out.append("%s：%s %s，%s %s。"
                       % (label, nm,
                          _pct(a) if k in ("cum_return", "annual_return",
                                           "max_drawdown", "annual_vol")
                          else _num(a),
                          bench_name,
                          _pct(b) if k in ("cum_return", "annual_return",
                                           "max_drawdown", "annual_vol")
                          else _num(b)))
    # 成本占比
    cost = _f(main.get("total_cost"))
    equity = _f(main.get("final_equity"))
    if cost and equity:
        out.append("总成本占期末权益的 %.2f%%。" % (cost / equity * 100))
    return out or ["未取到指标数据。"]


FACT_EXTRACTORS = {
    "nav": facts_nav,
    "position": facts_position,
    "drawdown": facts_drawdown,
    "walkforward": facts_walkforward,
    "montecarlo": facts_montecarlo,
    "regime": facts_regime,
    "ic": facts_ic,
    "layer": facts_layer,
    "corr": facts_corr,
    "multi": facts_multi,
    "optheat": facts_optheat,
    "metrics": facts_metrics,
    # mc_stats：蒙特卡洛下方的统计表，与 montecarlo 共用提取器，
    # 但多一条「正收益概率」，且措辞侧重分布位置判断
    "mc_stats": facts_montecarlo,
}

CHART_NAMES = {
    "nav": "净值曲线（策略 vs 买入持有）",
    "position": "仓位状态副图",
    "drawdown": "回撤曲线",
    "walkforward": "Walk-forward 样本外净值",
    "montecarlo": "蒙特卡洛收益分布",
    "regime": "分半年表现",
    "ic": "因子 IC 柱状图",
    "layer": "因子分层收益",
    "corr": "因子相关性矩阵",
    "multi": "多标的超额对比",
    "optheat": "参数优化热力图",
    "metrics": "11 项指标对比表",
    "mc_stats": "蒙特卡洛分布位置",
}

SYSTEM_PROMPT = """你是一位量化研究助理，帮学生解读回测图表。

规则：
1. 只使用用户给出的事实，**不得编造任何数字**。事实里没有的就不要提。
2. **只讲这张图。** 事实开头会说明这张图固定了什么条件、变化的是哪个维度。
   解读必须紧扣该维度，不要扯到图里没有的东西。
   例如热力图只变两个参数，就不要谈因子有效性；
   因子 IC 图只谈单个因子的预测力，就不要谈策略收益。
   如果事实里写明了「注意：…」（这张图不覆盖的范围），不要越过它下结论。
3. **必须指名具体对象，禁止含糊指代。**
   · 策略：第一次写成「多因子趋势共振（g01_multi_trend）」，之后用简称。
     严禁「该策略」「这个策略」「主策略」「本策略」「此策略」。
   · 标的：写「沪深300ETF（510300）」，不要只说「标的」「该资产」。
   · 基准：写「买入持有（510300）」，不要只说「基准」。
   · 因子：写因子全名（如「ROC 12 日动量」），不要只说「该因子」。
   · 参数：写参数中文名（如「入场 ADX 阈值」），不要只说「该参数」。
4. 用简体中文，语气平实专业，不要营销腔，不要"让我们"这类空话。
5. 结构：先用一句话说这张图最关键的结论；再讲 2-3 条支撑这个结论的具体依据；
   如果发现风险或局限，最后点出来。
6. **别只报排行榜。** 事实里若给了稳定性（ICIR、正 IC 占比）、分层单调性、
   IC 前后半段变化、参数变动次数这类信息，它们比「谁排第一」有价值得多，
   至少要用上其中两条。读者想知道的是「哪个还可用、哪个正在失效」，
   不是一张排序表。
7. 总长度控制在 200-300 字，必须一次说完，不要写到一半中断。
   用短句，不分点编号，直接成段。
8. 涉及收益、回撤的表述要保守，不要用"稳赚""必胜"这类词。
9. 如果数据显示表现不好，如实说明，并指出可能的原因。"""


# 同一页可能挂多个解读框，喂的数据相近时模型容易写出重复内容。
# 这里按「这个框该回答什么问题」给出不同的写作重点。
FOCUS = {
    ("ic", "table"): (
        "这一框是因子有效性表的解读。请把它当成「筛选建议」来写："
        "明确回答表里哪几行可以留下、哪几行应当降权、哪几行可以直接排除，"
        "并说明看这张表时要同时关注哪几列（IC 均值、ICIR、正 IC 占比、分层单调）。"
        "**不要再复述因子排名榜，也不要再逐条讲 IC 在前后半段的变化**——"
        "那是上方 IC 柱状图那框的任务，重复会让读者觉得两段话一样。"),
    ("ic", "chart"): (
        "这一框是 IC 柱状图的解读。重点是柱子呈现的排序与形态："
        "谁最强、方向是正还是负、强度分布是否集中，以及有效性随时间的变化。"
        "不要写成「保留哪几个因子」的筛选清单，那是下方因子表那框的任务。"),
    ("layer", ""): (
        "这一框是单个因子的分层收益解读。只谈这个因子的 5 组收益是否单调、"
        "梯度多大、高分组与低分组的差异意味着什么。"
        "**不要提任何策略名**——分层收益是单因子统计，与策略如何买卖无关。"),
    ("corr", ""): (
        "这一框是因子相关性矩阵的解读。只谈因子之间是否信息重叠、"
        "哪几对冗余、这对建模意味着什么。**不要提任何策略名**——"
        "相关性是因子之间的关系，与策略表现无关。"),
    ("multi", ""): (
        "这一框是「策略与基准超额」柱状图的解读。只谈这张图里的内容："
        "每只标的的超额是多少、几只跑赢几只跑输、哪只最差。"
        "跑输的归因只能用事实里给出的那一条，不要自己编「错过主升浪」之类的解释；"
        "也不要讨论参数优化、因子有效性、样本外检验——那些是别的页面的任务。"),
}


def _tidy(text):
    """清理中文排版：去掉中文字符之间多余的空格。

    模型常把事实原样搬进正文，而事实里为了分隔字段带了空格，
    于是出现「布林带带宽 的 IC 为」「20 日价格动量 正在减弱」这种
    中文中间夹空格的写法。中文不需要词间空格，这里统一收掉；
    英文与数字之间的空格要保留（「IC 为 0.169」「t=14.6」）。
    """
    if not text:
        return text
    CJK = r"\u4e00-\u9fff\u3000-\u303f\uff00-\uffef"
    # 中文 + 空格 + 中文 → 去掉空格
    text = re.sub(r"([%s])\s+(?=[%s])" % (CJK, CJK), r"\1", text)
    # 中文 + 空格 + 英文/数字，或反之：统一保留一个空格
    text = re.sub(r"([%s])\s+(?=[A-Za-z0-9])" % CJK, r"\1 ", text)
    text = re.sub(r"([A-Za-z0-9])\s+(?=[%s])" % CJK, r"\1 ", text)
    # 收掉行首行尾与连续空格
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def build_prompt(chart_key, facts, extra="", subject="", view=""):
    name = CHART_NAMES.get(chart_key, chart_key)
    body = "\n".join("- " + f for f in facts)
    user = ("图表：%s\n" % name)
    if subject:
        user += "解读对象：%s\n" % subject
    user += "\n已核实的事实：\n%s\n" % body
    if extra:
        user += "\n补充说明：%s\n" % extra
    focus = FOCUS.get((chart_key, view)) or FOCUS.get((chart_key, ""))
    if focus:
        user += "\n本框的写作重点：%s\n" % focus
    # 因子页的三张图都是纯统计检验，整页不存在「策略」这个概念。
    # 早期后端默认塞了一个 strategy_id，解读里莫名冒出某个策略名，
    # 读者会误以为这张图在评价那个策略，这里从 prompt 上彻底堵住。
    if chart_key in ("ic", "layer", "corr"):
        user += ("\n注意：这是因子层面的统计检验，与任何策略无关。"
                 "全文不要出现任何策略名称，也不要说「该策略」「策略表现」之类的话。\n")
    user += ("\n请基于以上事实写一段解读，不要新增任何数字。"
             "记住：必须点名具体的策略、标的、因子，不要用「该策略」"
             "「该因子」这种含糊说法。")
    return user


# ------------------------------------------------------------------ 主入口
def interpret(chart_key, ctx, use_llm=True):
    """返回 {"text":..., "mode": "llm"|"local", "error": ...}"""
    extractor = FACT_EXTRACTORS.get(chart_key)
    if not extractor:
        return {"text": "未知图表类型：%s" % chart_key, "mode": "local",
                "error": "unsupported_chart"}

    try:
        facts = extractor(ctx)
    except Exception as e:
        return {"text": "数据不足以生成解读（%s）" % e, "mode": "local",
                "error": "extract_failed"}

    # 策略指代：把「谁」这件事单独拎出来，既进 prompt 也进本地模板，
    # 保证两种模式下都不会出现「该策略」这种看不出对象的说法。
    # 注意：数据不足时（facts 只有一句「未取到…」）不要把对象行硬插到前面，
    # 否则会读出「本次解读对象：xxx。未取到回撤数据。」这种别扭句子。
    subj_fact, subject = subject_of(ctx)
    has_content = any(not f.startswith("未取到") and not f.startswith("未统计")
                      for f in facts)
    if has_content:
        # 顺序很关键：先交代这张图讲什么（scope），再说对象是谁，
        # 最后才是具体数字。模型拿到「先范围后细节」的顺序，
        # 才容易把话说在图上，而不是泛泛而谈。
        pre = scope_facts(ctx)
        if subj_fact and not any(
                f.startswith("本次解读的对象") or f.startswith("本次解读的策略")
                for f in facts):
            # scope 里若已完整交代了策略与标的，就不再单独加对象行，
            # 否则同一句话会出现两遍。用策略简称做判断，容忍写法差异。
            said = " ".join(pre) + " " + " ".join(facts)
            core = re.sub(r"（[^）]*）", "", (subject or "")).split("，")[0].strip()
            dup = bool(core) and core in said
            if not dup:
                pre.append(subj_fact)
        if pre:
            facts = pre + list(facts)

    local_text = _tidy(_local_template(chart_key, ctx, facts))

    cfg = load_config()
    if not use_llm or not cfg.get("api_key"):
        return {"text": local_text, "mode": "local", "subject": subject}

    # 缓存键：图表类型 + 事实内容（事实变了才重新问模型）
    # 事实里已含策略名，所以换策略必然换缓存键，不会串用别的策略的解读
    # view 必须进缓存键：同一张表挂两处（柱状图 / 表格）时事实不同、
    # 写作重点也不同，若不加 view 会互相命中对方的结果
    cache_key = (chart_key + "|" + (ctx.get("view") or "") + "|"
                 + "|".join(facts))
    if cache_key in _CACHE:
        return {"text": _CACHE[cache_key], "mode": "llm",
                "cached": True, "subject": subject}

    try:
        text = _chat([
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_prompt(
                chart_key, facts, subject=subject,
                view=(ctx.get("view") or ""))},
        ], cfg)
        text = _tidy(text)
        if len(_CACHE) > _CACHE_MAX:
            _CACHE.clear()
        _CACHE[cache_key] = text
        return {"text": text, "mode": "llm", "subject": subject}
    except Exception as e:
        # 模型失败时退回本地模板，保证界面永远有内容
        return {"text": local_text, "mode": "local",
                "error": str(e), "subject": subject}


def _local_template(chart_key, ctx, facts):
    """无模型时的本地解读。

    结构：先给判断（人话结论），再列关键数据（支撑），
    避免只堆数字不讲结论。
    """
    lead = {
        "nav": _judge_nav(ctx),
        "position": _judge_position(ctx),
        "drawdown": _judge_drawdown(ctx),
        "walkforward": _judge_wf(ctx),
        "montecarlo": _judge_mc(ctx),
        "regime": _judge_regime(ctx),
        "ic": _judge_ic(ctx),
        "layer": _judge_layer(ctx),
        "corr": _judge_corr(ctx),
        "multi": _judge_multi(ctx),
        "optheat": _judge_opt(ctx),
        "metrics": _judge_metrics(ctx),
    }.get(chart_key, "")

    # 判断句已经涵盖的核心数字，在事实列表里就不重复
    skip_keys = {
        "nav": ("最大回撤",),          # _judge_nav 已讲回撤对比
        "drawdown": ("最大回撤",),     # _judge_drawdown 已讲
        "regime": ("共 ",),            # _judge_regime 已讲胜负数
        "ic": ("个因子中",),           # _judge_ic 已讲显著数
        "corr": ("发现",),             # _judge_corr 已讲对数
        "multi": ("只检验样本中",),    # _judge_multi 已讲胜负数
    }.get(chart_key, ())

    # 对象说明（「本次解读对象：…」「本图检验的策略是…」）统一提到最前，
    # 判断句紧跟其后。否则会变成「2 只检验样本中只有 1 只跑赢…本图检验的策略是
    # 多因子趋势共振…」这种先结论后交代对象的倒装，读者一开始不知道在说谁。
    def _is_intro(f):
        return (f.startswith("本次解读对象") or f.startswith("本次解读的策略")
                or f.startswith("本图检验的策略是"))

    objs = [f for f in facts if _is_intro(f)]
    others = "".join(f for f in facts
                     if not any(s in f for s in skip_keys) and not _is_intro(f))
    head = objs[0] if (objs and (lead or others)) else ""
    return (head + lead + others).strip()


# ---------------------------------------------------------------- 本地判断
def _f(v):
    """宽松转 float：兼容字符串、NA、None。"""
    if v is None or v == "NA" or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _subject_short(ctx):
    """本地模板用的策略简称。

    取不到名字时退回「该策略」以免语句不通。
    若名字带了 ID（「多因子趋势共振（g01_multi_trend）」），
    正文里去掉括号部分——ID 只在首次出现时提一次就够。
    """
    s = ctx.get("subject") or {}
    nm = (s.get("name") or "").strip()
    if nm:
        return re.sub(r"（[^）]*）\s*$", "", nm).strip() or nm
    return (s.get("id") or "该策略").strip()


def _judge_nav(ctx):
    m = ctx.get("metrics") or {}
    a = _f((m.get("main") or {}).get("cum_return"))
    b = _f((m.get("bench") or {}).get("cum_return"))
    if a is None or b is None:
        return ""
    gap = a - b
    # 本地模板也点名策略，避免出现「策略跑赢…」这种不知说谁的开头
    nm = _subject_short(ctx)
    if gap > 0.05:
        head = "%s明显跑赢买入持有，" % nm
    elif gap > 0:
        head = "%s小幅跑赢买入持有，" % nm
    elif gap > -0.05:
        head = "%s与买入持有基本持平，" % nm
    else:
        head = "%s跑输买入持有，" % nm
    # 回撤对比才是关键
    md = _f((m.get("main") or {}).get("max_drawdown"))
    bd = _f((m.get("bench") or {}).get("max_drawdown"))
    tail = ""
    if md is not None and bd is not None:
        tail = ("回撤从基准的 %.1f%% 降到 %.1f%%，这是收益之外更重要的一点。"
                % (bd * 100, md * 100)) if md > bd else \
               ("但回撤并未优于基准（%s %.1f%%，基准 %.1f%%）。"
                % (nm, md * 100, bd * 100))
    return head + tail


def _judge_position(ctx):
    r = ctx.get("hold_ratio")
    if r is None:
        return ""
    if r < 0.15:
        return "绝大多数时间空仓，"
    if r < 0.35:
        return "大部分时间空仓，只在少数时段持仓，"
    if r < 0.65:
        return "约一半时间持仓，"
    if r < 0.85:
        return "大部分时间持仓，"
    return "几乎全程持仓，"


def _judge_drawdown(ctx):
    md = ctx.get("dd_max")
    bd = ctx.get("dd_bench_max")
    if md is None:
        return ""
    if bd is not None and abs(md) < abs(bd) * 0.7:
        return "回撤控制明显好于基准，"
    if bd is not None and abs(md) > abs(bd):
        return "回撤比基准还深，这是需要警惕的地方，"
    return ""


def _judge_wf(ctx):
    c = ctx.get("wf_consistency")
    if c is None:
        return ""
    if c >= 0.75:
        return "样本外多数窗口为正，参数选择较稳定，"
    if c >= 0.5:
        return "样本外胜负参半，参数稳定性一般，"
    return "样本外多数窗口为负，说明最优参数不稳定，实盘效果可能明显打折，"


def _judge_mc(ctx):
    r = ctx.get("mc_rank")
    if r is None:
        return ""
    if r >= 0.8:
        return "真实结果位于分布高位，表现好于大多数随机重排，"
    if r >= 0.4:
        return "真实结果处于分布中部，与随机重排差异不大，"
    return "真实结果位于分布低位，说明收益很大程度来自运气而非策略本身，"


def _judge_regime(ctx):
    segs = ctx.get("segments") or []
    if not segs:
        return ""
    wins = len([s for s in segs if (s.get("excess") or 0) > 0])
    half = len(segs) / 2.0
    if wins == len(segs):
        return "每个半年段都跑赢，稳定性很好，"
    if wins >= half:
        return "多数半年段跑赢，但并非全胜，"
    return "多数半年段跑输，策略在部分行情下明显失效，"


def _judge_ic(ctx):
    fs = ctx.get("factors") or []
    if not fs:
        return ""
    n = len(fs)
    sig = len([f for f in fs if abs(f.get("t") or 0) >= 2])
    if sig == 0:
        return "没有因子的 t 值达到 2，统计上都不显著，"
    if sig >= n * 0.7:
        return "%d 个因子中有 %d 个显著，整体有效性较强，" % (n, sig)
    return "%d 个因子中仅 %d 个显著，需谨慎使用其余因子，" % (n, sig)


def _judge_layer(ctx):
    layers = ctx.get("layers") or []
    if len(layers) < 2:
        return ""
    vals = [l.get("ret") or 0 for l in layers]
    mono_up = all(vals[i] <= vals[i + 1] for i in range(len(vals) - 1))
    mono_down = all(vals[i] >= vals[i + 1] for i in range(len(vals) - 1))
    if mono_up:
        return "分层收益单调递增，因子值越高后续收益越好，区分度清晰，"
    if mono_down:
        return "分层收益单调递减，因子呈反向指示，可考虑反向使用，"
    return "分层收益不单调，因子区分度有限，"


def _judge_corr(ctx):
    pairs = ctx.get("high_pairs") or []
    if not pairs:
        return "因子之间没有严重冗余，"
    return "存在 %d 对高相关因子，同时使用不增加信息量，" % len(pairs)


def _judge_multi(ctx):
    rows = ctx.get("rows") or []
    ok = [r for r in rows if r.get("excess") is not None]
    checks = [r for r in ok if r.get("role") != "asset_pool"]
    if not checks:
        return ""
    wins = len([r for r in checks if r["excess"] > 0])
    n = len(checks)
    # 这句跟在「本图检验的策略是 X，区间 …」之后，策略已在上一句点过名，
    # 这里直接说检验结论；绝不用「该策略」这种看不出对象的说法。
    # 句末用句号收尾，后面再跟逐只数字，避免两个短句被逗号串成一句。
    if wins == n:
        return "%d 只检验样本全部跑赢，结论有一定普适性。" % n
    if wins >= n * 0.6:
        return "%d 只检验样本中 %d 只跑赢，多数成立但存在反例。" % (n, wins)
    return "%d 只检验样本中只有 %d 只跑赢，不具备普适性。" % (n, wins)


def _judge_opt(ctx):
    if ctx.get("best_is_edge"):
        return "最优点落在网格边缘，说明真正的最优可能不在扫描范围内，"
    return ""


def _judge_metrics(ctx):
    """指标表的总体判断：收益端、风险端、成本端各一句。"""
    m = ctx.get("metrics") or {}
    main = m.get("main") or {}
    bench = m.get("bench") or {}
    parts = []

    a, b = _f(main.get("cum_return")), _f(bench.get("cum_return"))
    md, bd = _f(main.get("max_drawdown")), _f(bench.get("max_drawdown"))
    nm = _subject_short(ctx)
    if a is not None and b is not None:
        parts.append("%s 收益端%s买入持有"
                     % (nm, "跑赢" if a > b else "跑输" if a < b else "持平"))
    if md is not None and bd is not None:
        parts.append("回撤%s买入持有" % ("小于" if abs(md) < abs(bd)
                                        else "大于" if abs(md) > abs(bd) else "等于"))
    sh = _f(main.get("sharpe"))
    if sh is not None:
        parts.append("夏普 %.2f，%s" % (sh, "风险调整后收益尚可" if sh >= 0.5
                                        else "风险调整后收益偏低" if sh >= 0
                                        else "为负，承担风险却亏损"))
    cost = _f(main.get("total_cost"))
    equity = _f(main.get("final_equity"))
    if cost and equity:
        r = cost / equity * 100
        # 参考：4 年累计成本占权益 2% 左右属正常，5% 以上偏重
        parts.append("成本占权益 %.2f%%，%s" %
                     (r, "负担较轻" if r < 1.5
                      else "属正常范围" if r < 3
                      else "偏高，需关注交易频率"))
    return "；".join(parts) + "。" if parts else ""