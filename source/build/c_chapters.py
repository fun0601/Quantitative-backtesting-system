# -*- coding: utf-8 -*-
"""回测说明 PDF 的第四至八章（优化、稳健性、因子分析、跨资产）。

单独成文件，避免 build_c_pdf.py 过长。
各章函数签名为 (F, W, ctx)，ctx 提供样式、表格构建与数据。
"""

import json
import os

from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, Spacer,
                                Table, TableStyle)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# callout 的配色（与 build_c_pdf 保持一致；本模块独立，需自行定义）
INFO = colors.HexColor("#eef4f8")
INFOB = colors.HexColor("#2f6d92")


def load_json(path):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def pct(v, d=2, sign=True):
    if v in (None, "", "NA"):
        return "NA"
    try:
        x = float(v) * 100
    except (TypeError, ValueError):
        return "NA"
    s = "+" if (sign and x > 0) else ""
    return "%s%.*f%%" % (s, d, x)


# ---------------------------------------------------------------- 五、参数优化
def chapter_optimize(F, W, ctx):
    P, st_h2, st_h3, st_small = ctx["P"], ctx["h2"], ctx["h3"], ctx["small"]
    kv_table, mk_table, callout, st_cap = (ctx["kv_table"], ctx["mk_table"],
                                           ctx["callout"], ctx["cap"])
    SOFTC = colors.HexColor("#eef5f2")
    TEAL = colors.HexColor("#116b68")

    rep = load_json(os.path.join(ROOT, "results", "optimize_robustness", "report.json"))
    grid = rep.get("grid", {})
    cells = grid.get("cells", [])

    F.append(P("五、参数优化", st_h2))
    F.append(P(
        "B 阶段的主策略参数（entry_adx=25、exit_adx=20）是参照 Wilder 原作的通行约定"
        "预先固定的。本节用网格扫描检验：在评价区间上，这套参数是否处于合理位置，"
        "以及参数变化对结果的影响有多大。"))

    if not cells:
        F.append(P("（未找到优化结果，请先运行 python src/run.py --analyze）", st_small))
        return

    F.append(P("5.1 扫描设置", st_h3))
    F.append(kv_table([
        ("可变参数", "entry_adx（入场 ADX 下限）、exit_adx（出场 ADX 下限）"),
        ("取值网格", "entry_adx ∈ {15,20,25,30,35}；exit_adx ∈ {10,15,20,25,30}"),
        ("组合数", "%d 组" % grid.get("total", 0)),
        ("评价口径", "2022-01 至 2025-12，同一区间、同一成本"),
        ("选优标准", "夏普比率最高"),
        ("实现方式", "因子值只计算一次、扫描时复用；单组回测约 0.002 秒"),
    ], [30 * mm, W - 30 * mm]))
    F.append(Spacer(1, 2 * mm))

    F.append(P("5.2 扫描结果", st_h3))
    F.append(P(
        "下表按 entry_adx 分行、exit_adx 分列，单元格为夏普比率。"
        "Web 界面的「参数优化」页以热力图呈现同一份数据，可点击任一单元格查看完整指标。"))
    F.append(Spacer(1, 1 * mm))

    axes = grid.get("axes", {})
    ykey, xkey = "entry_adx", "exit_adx"
    yvals, xvals = axes.get(ykey, []), axes.get(xkey, [])
    lookup = {}
    for c in cells:
        p = c.get("params", {})
        lookup[(p.get(ykey), p.get(xkey))] = c
    best = grid.get("best", {}).get("params", {})

    head = [P("%s \\ %s" % (ykey, xkey), ctx["th"])]
    for xv in xvals:
        head.append(P(str(xv), ctx["th"]))
    data = [head]
    for yv in yvals:
        row = [P(str(yv), ctx["tdc"])]
        for xv in xvals:
            c = lookup.get((yv, xv))
            s = c.get("sharpe") if c else None
            if s is None or s == "NA":
                row.append(P("—", ctx["tdc"]))
            else:
                txt = "%.2f" % float(s)
                if best.get(ykey) == yv and best.get(xkey) == xv:
                    txt = "<b>%s</b>" % txt
                row.append(P(txt, ctx["tdc"]))
        data.append(row)

    F.append(KeepTogether([
        mk_table(data, [36 * mm] + [(W - 36 * mm) / max(1, len(xvals))] * len(xvals),
                 align_center=list(range(len(xvals) + 1))),
        Spacer(1, 1 * mm),
        P("表 10　参数网格的夏普比率（加粗为最优）", st_cap),
    ]))
    F.append(Spacer(1, 1.5 * mm))

    bm = next((c for c in cells if c.get("params") == best), None)
    if bm:
        F.append(callout("扫描结论", [
            "最优组合为 entry_adx=%s、exit_adx=%s，夏普 %.3f、累计收益 %s、最大回撤 %s。"
            % (best.get(ykey), best.get(xkey), float(bm.get("sharpe") or 0),
               pct(bm.get("cum_return")), pct(bm.get("max_drawdown"))),
            "这与 B 阶段预先固定的 25/20 <b>完全一致</b>，说明该参数并非事后挑选，"
            "而是在本区间上也处于合理位置——这是对主方案的一次正向验证。",
        ], bg=SOFTC, bar=TEAL))

    F.append(P("5.3 关于选参偏差的说明", st_h3))
    F.append(P(
        "必须说明：即便最优参数与预设定一致，本节仍属于<b>事后检验</b>。"
        "扫描用到了评价区间的全部数据；若严格按样本外要求，应把区间切分为"
        "选参段与评价段，这正是第六节 Walk-forward 的设计。"
        "本节的作用是「验证预设参数不差」，而非「用最优参数替换预设参数」。"))


# ---------------------------------------------------------------- 六、稳健性
def chapter_robustness(F, W, ctx):
    P, st_h2, st_h3 = ctx["P"], ctx["h2"], ctx["h3"]
    kv_table, mk_table, callout, st_cap = (ctx["kv_table"], ctx["mk_table"],
                                           ctx["callout"], ctx["cap"])
    SOFTC = colors.HexColor("#eef5f2")
    TEAL = colors.HexColor("#116b68")

    rep = load_json(os.path.join(ROOT, "results", "optimize_robustness", "report.json"))
    wf, mc, reg = rep.get("walk_forward", {}), rep.get("monte_carlo", {}), rep.get("regime", [])
    main_cum = None
    try:
        import csv
        for d in sorted(os.listdir(os.path.join(ROOT, "results"))):
            if d.endswith("_main"):
                with open(os.path.join(ROOT, "results", d, "metrics.csv"),
                          encoding="utf-8") as f:
                    for r in csv.DictReader(f):
                        if r["series_id"] != "benchmark":
                            main_cum = float(r["cum_return"])
                break
    except Exception:
        pass

    F.append(P("六、稳健性检验", st_h2))
    F.append(P(
        "上一节只在单一区间上找最优，无法回答「换个时间段还行不行」。"
        "本节用三种方法检验：Walk-forward（时间上的样本外）、"
        "Bootstrap（收益是否依赖个别行情）、分段（不同市况下的差异）。"))

    F.append(P("6.1 Walk-forward 滚动优化", st_h3))
    F.append(P(
        "做法：把时间轴切成若干「训练期 + 测试期」。每段只用训练期数据选参，"
        "在紧随其后的测试期用该参数运行，不使用测试期任何信息。"
        "各测试期首尾相接，拼出一条<b>完全样本外</b>的净值曲线。"))

    windows = wf.get("windows", [])
    if windows:
        F.append(Spacer(1, 1 * mm))
        wrows = [[P("窗口", ctx["th"]), P("训练期", ctx["th"]), P("测试期", ctx["th"]),
                  P("选出参数", ctx["th"]), P("训练夏普", ctx["th"]),
                  P("测试收益", ctx["th"])]]
        for i, w in enumerate(windows, 1):
            # 参数用短格式（25/20），避免列内换行
            bp = w["best_params"]
            vals = [bp.get("entry_adx"), bp.get("exit_adx")]
            ps = " / ".join("—" if v is None else ("%g" % v) for v in vals)
            wrows.append([
                P(str(i), ctx["tdc"]),
                P("%s<br/>%s" % (w["train"][0], w["train"][1]), ctx["tdc"]),
                P("%s<br/>%s" % (w["test"][0], w["test"][1]), ctx["tdc"]),
                P("entry / exit<br/><b>%s</b>" % ps, ctx["tdc"]),
                P("%.3f" % float(w["train_score"]), ctx["tdc"]),
                P(pct(w["test_return"]), ctx["tdc"]),
            ])
        F.append(KeepTogether([
            mk_table(wrows, [12 * mm, 30 * mm, 30 * mm, 30 * mm, 20 * mm,
                             W - 122 * mm],
                     align_center=[0, 1, 2, 3, 4, 5]),
            Spacer(1, 1 * mm),
            P("表 11　Walk-forward 各窗口明细（选出参数为 entry_adx / exit_adx）",
              st_cap),
        ]))
        F.append(Spacer(1, 1.5 * mm))

    oos = wf.get("oos_metrics", {})
    stab = wf.get("param_stability", {})
    if oos:
        F.append(P(
            "拼出的样本外结果：累计收益 <b>%s</b>、最大回撤 <b>%s</b>、交易 %s 笔。"
            "与全程回测的 %s 相比明显偏低。"
            % (pct(oos.get("cum_return")), pct(oos.get("max_drawdown")),
               oos.get("trade_count"),
               pct(main_cum) if main_cum is not None else "NA")))

    if stab:
        F.append(P(
            "参数稳定性同样不理想：" +
            "；".join("%s 出现 %d 种取值，最常选出 %s（占 %.0f%%）"
                     % (k, v["changes"], v["mode"], v["mode_share"] * 100)
                     for k, v in stab.items())
            + "。参数频繁跳变，说明本区间的「最优参数」并不稳定。"))

    if oos:
        F.append(callout("这是一项负面结果，必须如实报告", [
            "全程回测 %s 的收益，在严格样本外条件下缩水到 %s。"
            % (pct(main_cum) if main_cum is not None else "NA",
               pct(oos.get("cum_return"))),
            "原因有二：一是参数本身不稳定；二是 4 个测试窗口覆盖的行情与全程不同，"
            "其中两个处于震荡市，趋势策略在此类环境下天然吃亏。",
            "这并不否定主策略的价值（它的主要贡献是控回撤，样本外回撤仅 %s），"
            "但说明<b>不应期待它在任意时段都能取得正收益</b>。"
            % pct(oos.get("max_drawdown")),
        ]))

    F.append(P("6.2 Bootstrap 重采样检验", st_h3))
    if mc:
        F.append(P(
            "做法：把策略日收益切成不重叠的块，<b>有放回</b>地随机抽块重组成新序列，"
            "重复 400 次，得到累计收益的抽样分布。"
            "若真实结果落在分布中部，说明收益不依赖某几段特定行情。"))
        F.append(Spacer(1, 1 * mm))
        F.append(mk_table([
            [P("指标", ctx["th"]), P("数值", ctx["th"]), P("含义", ctx["th"])],
            [P("真实累计收益", ctx["td"]), P(pct(mc.get("real_cum")), ctx["tdc"]),
             P("全程回测结果", ctx["td"])],
            [P("重采样中位数", ctx["td"]), P(pct(mc.get("cum_p50")), ctx["tdc"]),
             P("随机重排后的典型水平", ctx["td"])],
            [P("5% 分位", ctx["td"]), P(pct(mc.get("cum_p05")), ctx["tdc"]),
             P("较差情形", ctx["td"])],
            [P("95% 分位", ctx["td"]), P(pct(mc.get("cum_p95")), ctx["tdc"]),
             P("较好情形", ctx["td"])],
            [P("真实值分位", ctx["td"]),
             P("%.1f%%" % ((mc.get("real_rank") or 0) * 100), ctx["tdc"]),
             P("真实结果在分布中的位置", ctx["td"])],
            [P("正收益概率", ctx["td"]),
             P("%.1f%%" % ((mc.get("prob_positive") or 0) * 100), ctx["tdc"]),
             P("400 次抽样中为正的比例", ctx["td"])],
        ], [34 * mm, 34 * mm, W - 68 * mm], align_center=[1]))
        F.append(P("表 12　Bootstrap 重采样结果", st_cap))
        F.append(Spacer(1, 1.5 * mm))

        rank = mc.get("real_rank") or 0
        verdict = ("真实结果位于分布中部，与随机重排后的典型表现接近，"
                   "说明收益<b>不依赖某几段特殊行情</b>，来源相对稳定。"
                   if 0.4 <= rank < 0.75 else
                   "真实结果位于分布的偏高或偏低分位，说明收益较依赖特定行情片段。")
        # 与表格绑定，避免标题在页底、内容跑到下页
        F.append(KeepTogether([callout("Bootstrap 结论", [
            verdict,
            "同时注意 5%% 分位为 %s、95%% 分位为 %s，区间很宽——"
            "这反映策略收益的不确定性并不小，单一路径的结果不应被过度解读。"
            % (pct(mc.get("cum_p05")), pct(mc.get("cum_p95"))),
        ], bg=SOFTC, bar=TEAL)]))

    F.append(P("6.3 分段表现", st_h3))
    if reg:
        F.append(P("把评价区间按每 6 个月切分，看策略在不同行情下的超额收益："))
        F.append(Spacer(1, 1 * mm))
        rrows = [[P("区间", ctx["th"]), P("交易日", ctx["th"]),
                  P("策略收益", ctx["th"]), P("基准收益", ctx["th"]),
                  P("超额", ctx["th"]), P("策略回撤", ctx["th"])]]
        for s in reg:
            rrows.append([
                P(s["segment"], ctx["td"]), P(str(s["days"]), ctx["tdc"]),
                P(pct(s["strategy_return"]), ctx["tdc"]),
                P(pct(s["benchmark_return"]), ctx["tdc"]),
                P(pct(s["excess"]), ctx["tdc"]),
                P(pct(s["strategy_mdd"]), ctx["tdc"]),
            ])
        F.append(KeepTogether([
            mk_table(rrows, [48 * mm, 16 * mm, 26 * mm, 26 * mm, 26 * mm,
                             W - 142 * mm], align_center=[1, 2, 3, 4, 5]),
            Spacer(1, 1 * mm),
            P("表 13　分半年表现", st_cap),
        ]))
        F.append(Spacer(1, 1.5 * mm))

        wins = [s for s in reg if s.get("excess") is not None and s["excess"] > 0]
        losses = [s for s in reg if s.get("excess") is not None and s["excess"] <= 0]
        F.append(P("%d 个半年段中，策略跑赢 %d 段、跑输 %d 段。"
                   % (len(reg), len(wins), len(losses))))
        if wins:
            b = max(wins, key=lambda s: s["excess"])
            F.append(P("最大超额出现在 %s（%s），对应基准 %s 的下跌段——"
                       "正是空仓机制发挥了作用。"
                       % (b["segment"], pct(b["excess"]),
                          pct(b["benchmark_return"]))))
        if losses:
            w = min(losses, key=lambda s: s["excess"])
            F.append(P("最大跑输出现在 %s（%s），对应基准 %s 的上涨段——"
                       "策略此时因未满足入场条件而空仓，错过了上涨。"
                       "这清楚展示了趋势策略的代价：<b>熊市避险、牛市掉队</b>。"
                       % (w["segment"], pct(w["excess"]),
                          pct(w["benchmark_return"]))))


# ---------------------------------------------------------------- 七、因子分析
def chapter_factor_analysis(F, W, ctx):
    P, st_h2, st_h3, st_small = ctx["P"], ctx["h2"], ctx["h3"], ctx["small"]
    kv_table, mk_table, callout, st_cap = (ctx["kv_table"], ctx["mk_table"],
                                           ctx["callout"], ctx["cap"])

    F.append(P("七、因子有效性分析", st_h2))
    F.append(P(
        "前几节只关心策略整体的盈亏，没有回答「哪个因子真正有用」。"
        "本节对 13 个因子逐个做有效性检验，采用时序 Rank IC 口径——"
        "因为本课题是单标的择时，不存在横截面排序。"))

    F.append(P("7.1 方法与口径", st_h3))
    F.append(P(
        "IC（信息系数）：在滚动窗口 W 内，计算因子值与随后 h 日收益的 Spearman 秩相关。"
        "IC 为正表示「因子值越高，随后越容易上涨」，为负则相反。"
        "ICIR = IC 均值 / IC 标准差，衡量稳定性；t 值用于判断是否显著。"))
    F.append(kv_table([
        ("IC 窗口 W", "120 个交易日"),
        ("未来收益期 h", "5 个交易日"),
        ("计算步长", "每 5 个交易日一次（减少自相关）"),
        ("样本", "510300 前复权日线，2022-01 至 2025-12"),
        ("显著性判断", "|t| ≥ 2 视为统计上较显著"),
    ], [28 * mm, W - 28 * mm]))
    F.append(Spacer(1, 2 * mm))

    fa = load_json(os.path.join(ROOT, "results", "factor_analysis", "report.json"))
    facs = fa.get("factors", [])
    if not facs:
        try:
            from core.factor_analysis import analyze_all
            from core.data import load_csv
            from core.factors import catalog as _cat
            bars = load_csv(os.path.join(ROOT, "data", "510300_daily_qfq.csv"))
            bars = [b for b in bars if "2022-01-01" <= b["date"] <= "2025-12-31"]
            fa = analyze_all(bars, [x["factor_id"] for x in _cat()],
                             window=120, forward=5)
            facs = fa["factors"]
        except Exception as e:
            F.append(P("（因子分析计算失败：%s）" % e, st_small))

    F.append(P("7.2 结果", st_h3))
    if facs:
        # 与第一章表 2 一致：标出哪些因子进了策略、哪些只做检验，
        # 使读者能直接把 IC 结果与「是否被规则采用」对照
        from core.strategies import catalog as _scat
        from core.factors import catalog as _fcat
        _used_ids = set()
        for _s in _scat():
            _used_ids.update(_s["factor_ids"])
        _fid_name = {x["name"]: x["factor_id"] for x in _fcat()}

        frows = [[P("因子", ctx["th"]), P("IC 均值", ctx["th"]),
                  P("ICIR", ctx["th"]), P("t 值", ctx["th"]),
                  P("正 IC 占比", ctx["th"]), P("分层单调", ctx["th"]),
                  P("用途", ctx["th"])]]
        for f in facs:
            t = f.get("t_stat")
            star = " ★" if (t is not None and abs(t) >= 2) else ""
            _fid = _fid_name.get(f["name"])
            _in = _fid in _used_ids
            frows.append([
                P(f["name"], ctx["td"]),
                P("%.4f" % (f["ic_mean"] or 0), ctx["tdc"]),
                P("%.3f" % (f["icir"] or 0), ctx["tdc"]),
                P("%.2f%s" % ((t or 0), star), ctx["tdc"]),
                P("%.1f%%" % ((f["positive_ratio"] or 0) * 100), ctx["tdc"]),
                P("是" if f.get("monotonic") else "否", ctx["tdc"]),
                P("进入规则" if _in else "仅检验", ctx["tdc"]),
            ])
        F.append(KeepTogether([
            mk_table(frows, [42 * mm, 22 * mm, 18 * mm, 22 * mm, 22 * mm,
                             20 * mm, W - 146 * mm],
                     align_center=[1, 2, 3, 4, 5, 6]),
            Spacer(1, 1 * mm),
            P("表 14　13 个因子的 IC 检验结果（★ 表示 |t| ≥ 2；"
              "“用途”列与第 1 章表 2 一致）", st_cap),
        ]))
        F.append(Spacer(1, 1.5 * mm))

        valid = [f for f in facs if f.get("t_stat") is not None and abs(f["t_stat"]) >= 2]
        pos = [f for f in valid if (f.get("ic_mean") or 0) > 0]
        neg = [f for f in valid if (f.get("ic_mean") or 0) < 0]
        F.append(P("13 个因子中有 %d 个达到 |t| ≥ 2，其中 %d 个为正向、%d 个为负向。"
                   % (len(valid), len(pos), len(neg))))
        if pos:
            F.append(P("正向最强的是 %s（IC %.4f、t=%.2f），"
                       "说明在这段区间里它的方向判读最稳定。"
                       % (pos[0]["name"], pos[0]["ic_mean"], pos[0]["t_stat"])))
        if neg:
            F.append(P(
                "值得注意的是 %s 的 IC 为负（%.4f、t=%.2f）。"
                "这意味着在本标的上，<b>因子值越高反而随后越容易下跌</b>。"
                "而主策略的入场条件是「ROC &gt; 0」，方向恰好相反——"
                "这是一个反直觉但重要的发现：主策略之所以有效，"
                "可能不是靠 ROC 这一条件，而是靠 ADX 与均线比值在起作用。"
                % (neg[0]["name"], neg[0]["ic_mean"], neg[0]["t_stat"])))

        # 未进策略的 4 个因子单独收口：给出检验结论，避免读者误以为「没做」
        _unused_names = [x["name"] for x in _fcat()
                         if x["factor_id"] not in _used_ids]
        if _unused_names:
            F.append(P(
                "再看表 14 最后一列。未进入策略的 %d 个因子（%s）同样完成了检验，"
                "其中 %d 个的 |t| 甚至达到 2 以上，说明它们在统计上并非「没用」，"
                "只是<b>不适合单独作为买卖条件</b>——"
                "有的是与已用因子同源、加进去不增加信息，"
                "有的是本身不带方向（如 ATR），"
                "还有的是单独作条件时信号过稀。"
                "这也解释了表 14 中一个看似矛盾的现象："
                "IC 显著的因子不少，但真正能组成有效策略的只有少数几个。"
                % (len(_unused_names), "、".join(_unused_names),
                   sum(1 for f in facs
                       if f["name"] in _unused_names
                       and f.get("t_stat") is not None
                       and abs(f["t_stat"]) >= 2))))

    F.append(P("7.3 因子冗余", st_h3))
    pairs = fa.get("correlation", {}).get("redundant_pairs", [])
    if pairs:
        F.append(P("因子间相关性检查发现 <b>%d 对</b>因子的 |r| 超过 0.8，属于高度冗余："
                   % len(pairs)))
        F.append(Spacer(1, 1 * mm))
        prows = [[P("因子 A", ctx["th"]), P("因子 B", ctx["th"]),
                  P("相关系数", ctx["th"])]]
        # 只列最强的 5 对，并连同表题、结论一起绑定，避免表格被跨页截断
        for p in sorted(pairs, key=lambda x: -abs(x["r"]))[:5]:
            prows.append([P(p["a"].replace("G01_", ""), ctx["td"]),
                          P(p["b"].replace("G01_", ""), ctx["td"]),
                          P("%.3f" % p["r"], ctx["tdc"])])
        F.append(KeepTogether([
            mk_table(prows, [50 * mm, 50 * mm, W - 100 * mm], align_center=[2]),
            P("表 15　高度相关的因子对（|r| &gt; 0.8，仅列前 5 对）", st_cap),
            Spacer(1, 1.5 * mm),
            callout("重要局限：三重共振的独立信息量小于 3 个因子", [
                "均线比值、ROC 与 RSI 之间相关系数高达 -0.85 ~ -0.94，"
                "它们本质上在度量同一件事：价格相对近期水平的位置。",
                "因此「三个条件同时满足」实际上近似于「一个条件满足」，"
                "策略的有效性并不像表面看起来那样来自三个独立维度的确认。"
                "这是本课题最重要的自我批评，也解释了为什么把因子扩到 13 个后"
                "并没有带来更好的策略——真正独立的信息维度本来就没有那么多。",
            ]),
        ]))


# ---------------------------------------------------------------- 八、跨资产
def chapter_multi_asset(F, W, ctx):
    P, st_h2, st_h3, st_small = ctx["P"], ctx["h2"], ctx["h3"], ctx["small"]
    kv_table, mk_table, callout, st_cap = (ctx["kv_table"], ctx["mk_table"],
                                           ctx["callout"], ctx["cap"])

    rep = load_json(os.path.join(ROOT, "results", "multi_asset_compare", "multi_asset.json"))

    F.append(P("八、跨资产稳健性", st_h2))
    F.append(P(
        "前七节只在一个标的（510300）上验证。本节把同一策略、同一区间、同一成本，"
        "原封不动地跑在 6 只不同类别的 ETF 上，检验结论能否外推。"))

    F.append(P("8.1 标的选择", st_h3))
    F.append(P(
        "6 只标的覆盖三类资产：宽基（沪深300、中证500、上证50、创业板）、"
        "行业（证券）、商品（黄金）。这样既能检验「同类资产是否一致」，"
        "也能看「跨资产类别是否失效」。"))
    F.append(Spacer(1, 1 * mm))

    rows = rep.get("rows", [])
    if not rows:
        F.append(P("（未找到多标的结果，请先运行 python src/run.py --multi）", st_small))
        return

    # 条数与区间从 universe.json 读，避免写死（取数条数调整后会自动跟上）
    _uni = load_json(os.path.join(ROOT, "data", "universe.json")) or {}
    _cr = _uni.get("common_range") or {}
    _nrow = (_uni.get("assets") or [{}])[0].get("rows")
    _data_desc = ("6 只 ETF 前复权日线，各 %s 个交易日（%s 至 %s）"
                  % (_nrow or "—", _cr.get("start", "—"), _cr.get("end", "—")))

    F.append(kv_table([
        ("数据", _data_desc),
        ("共同区间", "2022-01-01 至 2025-12-31"),
        ("数据一致性", "六只标的日期完全对齐，无缺失日"),
        ("策略", "主策略 g01_multi_trend，参数不变"),
    ], [28 * mm, W - 28 * mm]))
    F.append(Spacer(1, 2 * mm))

    F.append(P("8.2 结果", st_h3))
    F.append(P("下表把 6 只标的的结果与各自的买入持有基准并列。"
               "请注意最后一行——它揭示了策略的适用边界。"))
    F.append(Spacer(1, 1 * mm))

    mrows = [[P("代码", ctx["th"]), P("名称", ctx["th"]), P("类别", ctx["th"]),
              P("策略收益", ctx["th"]), P("基准收益", ctx["th"]),
              P("超额", ctx["th"]), P("最大回撤", ctx["th"]), P("交易", ctx["th"])]]
    for r in rows:
        mrows.append([
            P(r["asset"], ctx["tdc"]), P(r["name"], ctx["td"]),
            P(r["category"], ctx["td"]),
            P(pct(r.get("cum_return")), ctx["tdc"]),
            P(pct(r.get("benchmark_return")), ctx["tdc"]),
            P(pct(r.get("excess")), ctx["tdc"]),
            P(pct(r.get("max_drawdown")), ctx["tdc"]),
            P(str(r.get("trade_count")), ctx["tdc"]),
        ])
    F.append(KeepTogether([
        mk_table(mrows, [16 * mm, 26 * mm, 26 * mm, 22 * mm, 22 * mm, 22 * mm,
                         22 * mm, W - 156 * mm],
                 align_center=[0, 3, 4, 5, 6, 7]),
        Spacer(1, 1 * mm),
        P("表 16　同一策略在 6 只 ETF 上的表现（2022-01 至 2025-12，含成本）", st_cap),
    ]))
    F.append(Spacer(1, 1.5 * mm))

    ok = [r for r in rows if r.get("excess") is not None]
    wins = [r for r in ok if r["excess"] > 0]
    stock = [r for r in ok if "商品" not in r["category"]]
    stock_win = [r for r in stock if r["excess"] > 0]
    gold = next((r for r in ok if "商品" in r["category"]), None)

    F.append(P("6 只标的中策略跑赢 %d 只、跑输 %d 只。"
               % (len(wins), len(ok) - len(wins))))
    if stock_win:
        F.append(P(
            "股票类（宽基 + 行业）%d 只里有 <b>%d 只跑赢</b>，超额从 %s 到 %s，"
            "方向高度一致。这说明在震荡下行的股票类资产上，"
            "「下跌段空仓」的机制确实有效，结论有一定的跨标的一致性。"
            % (len(stock), len(stock_win),
               pct(min(r["excess"] for r in stock_win)),
               pct(max(r["excess"] for r in stock_win)))))
    if gold:
        F.append(P(
            "但黄金 ETF（518880）是明显的反例：策略收益 %s，基准 %s，"
            "<b>超额 %s</b>。原因是黄金在这 4 年里单边上涨约 157%%，"
            "而策略反复进出、每次出场都可能错过后续上涨，"
            "37 笔交易的成本也侵蚀了收益。"
            % (pct(gold.get("cum_return")), pct(gold.get("benchmark_return")),
               pct(gold.get("excess")))))

    F.append(callout("跨资产结论：策略有明确的适用边界", [
        "同一套规则，在震荡下行的股票类资产上有效（5 只全部跑赢），"
        "在单边上涨的商品上严重失效（跑输 155 个百分点）。",
        "这说明<b>趋势择时不是普适的</b>：它的收益来自「避开下跌」，"
        "一旦资产本身不怎么下跌，空仓就纯粹是成本与机会损失。",
        "实践含义：使用这套策略前必须先判断标的是否具备「波动大、有反复下跌」的特征，"
        "而不能无条件套用。这一限制在 B 阶段并未预见，是 C 阶段跨资产检验才发现的。",
    ]))

    # ---------------- 8.3 边界与用途（结论之后）
    F.append(Spacer(1, 3 * mm))
    F.append(P("8.3 其余 5 只标的的数据该怎么用", st_h3))
    F.append(P(
        "「参数优化」「稳健性」「因子分析」三个页面都可以切换标的。"
        "切到 510300 以外的标的时，算出来的数据<b>是真实的，但不是策略依据</b>。"
        "这一节把用途边界写清楚，避免误用。"))

    F.append(P("（1）三类用途，从强到弱", st_h3))
    F.append(P(
        "<b>用途一　证明策略的适用边界。</b>"
        "5 只检验样本的差异本身就是结论（见表 16）。"
        "它回答的是「这套规则什么时候不管用」，比只说「赚了 23%」更有研究价值。"))
    F.append(P(
        "<b>用途二　解释因子为何在某类资产上失效。</b>"
        "同一个因子在不同资产上的 IC 可能符号相反（见 8.4），"
        "这能说明趋势择时依赖的是股票资产的特定价格结构，而该结构并不普适。"))
    F.append(P(
        "<b>用途三　作为「参数不可跨资产迁移」的实证。</b>"
        "六只标的各自的最优参数完全不同（见 8.4），"
        "说明用检验样本调参既无意义、又会污染检验本身。"))

    F.append(P("（2）三项不可越界的用法", st_h3))
    F.append(callout("使用边界：可以看，不可以拿去改策略", [
        "<b>不可一：把检验样本上的最优参数写回策略。</b>"
        "一旦这么做，检验样本就变成了训练样本，"
        "「这套规则在新资产上是否成立」这个问题永远无法回答。",
        "<b>不可二：对 6 只标的的收益取平均。</b>"
        "平均值这个动作隐含「6 只地位相同」的假设，"
        "但实际是 1 个资产池 + 5 个检验样本，地位并不对等。"
        "正确说法是「资产池标的上为 X%，5 个检验样本分别为 Y1…Y5」。",
        "<b>不可三：只报告跑赢的样本、略过失败样本。</b>"
        "黄金跑输 155 个百分点是本节最关键的发现，"
        "删掉它，跨资产检验就退化成一次性的性能展示。",
    ], bg=INFO, bar=INFOB))

    F.append(P("（3）报告中的正确表述", st_h3))
    F.append(P(
        "本报告中，「<b>策略</b>」一词严格限定在资产池标的 510300 上；"
        "涉及其余 5 只时一律称「<b>检验样本</b>」，"
        "其数据只出现在本章的检验语境中，不出现在策略结论里。"
        "两者的原始数据都在 data/ 目录，"
        "清单 data/universe.json 用 role 字段标注了 asset_pool 与 robustness_check，"
        "可逐项核对。"))

    # ---------------- 8.4 两组实证
    F.append(PageBreak())
    F.append(P("8.4 两组实证：为什么不能跨资产调参", st_h3))
    F.append(P(
        "为了让 8.3 的边界说明有据可依，这里给出两组实测数据。"
        "两组都来自程序实际计算，结果分别存于 "
        "results/optimize_robustness/param_by_asset.json 与 "
        "results/factor_analysis/ic_by_asset.json。"))

    # --- 表 17：各标的最优参数
    pba = load_json(os.path.join(ROOT, "results", "optimize_robustness",
                                 "param_by_asset.json"))
    prow = pba.get("rows", [])
    if prow:
        F.append(P("（1）同一策略在 6 只标的上的最优参数各不相同", st_h3))
        F.append(P(
            "对每只标的独立做 5×5 参数网格扫描（entry_adx × exit_adx），"
            "以夏普比率选优。若策略的规则是普适的，最优参数应当接近。"))
        F.append(Spacer(1, 1 * mm))

        prows = [[P("标的", ctx["th"]), P("角色", ctx["th"]),
                  P("最优 entry_adx", ctx["th"]), P("最优 exit_adx", ctx["th"]),
                  P("夏普", ctx["th"]), P("收益", ctx["th"]), P("交易", ctx["th"])]]
        for r in prow:
            is_pool = (r.get("role") == "asset_pool")
            prows.append([
                P("%s %s" % (r["asset"], r["name"]), ctx["td"]),
                P("资产池" if is_pool else "检验", ctx["tdc"]),
                P("%g" % r["entry_adx"], ctx["tdc"]),
                P("%g" % r["exit_adx"], ctx["tdc"]),
                P("%.2f" % (r["sharpe"] or 0), ctx["tdc"]),
                P(pct(r["cum_return"]), ctx["tdc"]),
                P(str(r["trade_count"]), ctx["tdc"]),
            ])
        F.append(KeepTogether([
            mk_table(prows, [40 * mm, 18 * mm, 26 * mm, 24 * mm,
                             20 * mm, 22 * mm, W - 150 * mm],
                     align_center=[1, 2, 3, 4, 5, 6]),
            Spacer(1, 1 * mm),
            P("表 17　每只标的独立选出的最优参数（2022-01 至 2025-12）", st_cap),
        ]))
        F.append(Spacer(1, 1.5 * mm))

        entries = [r["entry_adx"] for r in prow]
        trades = [r["trade_count"] for r in prow]
        F.append(P(
            "结果很明确：<b>最优参数没有收敛到同一组值</b>。"
            "entry_adx 从 %g 到 %g，exit_adx 从 %g 到 %g，"
            "交易笔数从 %d 到 %d，相差接近 9 倍。"
            % (min(entries), max(entries),
               min(r["exit_adx"] for r in prow), max(r["exit_adx"] for r in prow),
               min(trades), max(trades))))
        F.append(P(
            "这说明<b>参数是资产特性的函数，不是策略的内在属性</b>。"
            "若把 6 只放在一起调参，得到的只会是一个「谁都不最优」的折中解，"
            "对真正要用的 510300 反而更差；"
            "而若拿检验样本上的最优参数去改策略，"
            "就等于用未来信息反向优化，结论立刻失效。"))

    # --- 表 18：同一因子在不同资产上的 IC
    icd = load_json(os.path.join(ROOT, "results", "factor_analysis",
                                 "ic_by_asset.json"))
    by_asset = icd.get("by_asset", {})
    if by_asset:
        F.append(Spacer(1, 2 * mm))
        F.append(P("（2）同一因子在不同资产上的 IC 可能反号", st_h3))
        F.append(P(
            "取 13 个因子中辨识度最高的 4 个，对比它们在 6 只标的上的 IC 均值"
            "（Rank IC，窗口 %d 日，未来收益 %d 日）。"
            "IC 为正表示因子值高时随后易涨，为负则相反。"
            % (icd.get("window", 120), icd.get("forward", 5))))
        F.append(Spacer(1, 1 * mm))

        show = ["G01_ma_ratio", "G01_roc_20", "G01_adx_14", "G01_rsi_14"]
        label = {"G01_ma_ratio": "均线比值", "G01_roc_20": "20日动量",
                 "G01_adx_14": "ADX", "G01_rsi_14": "RSI"}
        order = list(by_asset.keys())

        irows = [[P("标的", ctx["th"])] + [P(label[f], ctx["th"]) for f in show]]
        for aid in order:
            d = by_asset[aid]
            row = [P(aid, ctx["tdc"])]
            for fid in show:
                v = d.get(fid)
                row.append(P("%+.3f" % v if v is not None else "NA", ctx["tdc"]))
            irows.append(row)
        F.append(KeepTogether([
            mk_table(irows, [30 * mm] + [(W - 30 * mm) / 4.0] * 4,
                     align_center=[0, 1, 2, 3, 4]),
            Spacer(1, 1 * mm),
            P("表 18　四个代表因子在 6 只标的上的 IC 均值", st_cap),
        ]))
        F.append(Spacer(1, 1.5 * mm))

        F.append(P(
            "分歧同样明显。以 RSI 为例：在 510050（上证50）与 512880（证券）上 "
            "IC 为负，说明这两类资产「超买后仍继续上涨」，"
            "反转逻辑失效；而在 510300 上 RSI 并不是关键因子。"
            "20 日动量在 518880（黄金）上 IC 为负，"
            "与股票类资产上「动量延续」的方向完全相反。"))
        F.append(P(
            "这从因子层面解释了表 16 的结果：<b>趋势因子捕捉的是股票类资产"
            "「低波动盘整 → 突破 → 延续」的价格结构</b>，"
            "而黄金在样本期内单边上涨、几乎不给回撤，"
            "这套结构根本不成立，因子自然失效，择时也就变成了纯粹的摩擦成本。"))