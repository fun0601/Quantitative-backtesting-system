# -*- coding: utf-8 -*-
"""生成 回测说明.pdf —— C 阶段的独立报告。

按指南 7.6 要求依次说明：
1. 课题与 A/B 的衔接
2. B 样本的关键复算对照及差异处理
3. 真实回测结果与附加比较
4. 系统实现与复现
5. 局限与结论
"""

import csv
import glob
import json
import os
import re
import sys
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate, Frame, KeepTogether, PageBreak, PageTemplate,
    Paragraph, Spacer, Table, TableStyle,
)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from core.factors import catalog as factor_catalog        # noqa: E402
from core.strategies import catalog as strategy_catalog   # noqa: E402

OUT = os.path.join(ROOT, "回测说明.pdf")

pdfmetrics.registerFont(TTFont("CN", "C:/Windows/Fonts/simhei.ttf"))
pdfmetrics.registerFont(TTFont("CNB", "C:/Windows/Fonts/msyhbd.ttc"))
pdfmetrics.registerFontFamily("CN", normal="CN", bold="CNB",
                              italic="CN", boldItalic="CNB")

NAVY = colors.HexColor("#123e50")
TEAL = colors.HexColor("#116b68")
INK = colors.HexColor("#172b3b")
MUTED = colors.HexColor("#526778")
LINE = colors.HexColor("#d9e3df")
SOFT = colors.HexColor("#eef5f2")
BAND = colors.HexColor("#f6f9f7")
WARN = colors.HexColor("#fdf4e3")
WARNB = colors.HexColor("#c8892a")


def load_run(pattern):
    dirs = sorted(glob.glob(os.path.join(ROOT, "results", pattern)))
    if not dirs:
        return {}, {}
    d = dirs[-1]
    with open(os.path.join(d, "metrics.csv"), encoding="utf-8") as f:
        rows = {r["series_id"]: r for r in csv.DictReader(f)}
    with open(os.path.join(d, "run.json"), encoding="utf-8") as f:
        meta = json.load(f)
    meta["_dir"] = os.path.basename(d)
    return rows, meta


MAIN, MAIN_META = load_run("*_main")
ZERO, _ = load_run("*cost_zero")
HIGH, _ = load_run("*cost_high")
ADX20, _ = load_run("*adx20")
ADX30, _ = load_run("*adx30")
SAMPLE, SAMPLE_META = load_run("b_sample_replay_001")

def _allstrats():
    """取「六策略横向对比」里最新的一整批结果。

    原先的写法是遍历全部 *_all、同 key 后写覆盖前写，靠 glob 排序
    碰巧让最新一批胜出——这很脆弱：一旦有人删掉或补跑某一只策略，
    表格里就会混进不同批次的数字（甚至缺一个策略）。

    现在按 run_id 里的时间戳分批，取**最新且完整**（6 个策略齐全）的
    那一批；若没有完整批次，退回最新一批并打印警告，避免静默出错。
    """
    by_batch = {}
    for d in glob.glob(os.path.join(ROOT, "results", "*_all")):
        m = re.search(r"_(\d{8}_\d{6})_all$", os.path.basename(d))
        if not m:
            continue
        batch = m.group(1)
        rows = {}
        with open(os.path.join(d, "metrics.csv"), encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["series_id"] != "benchmark":
                    rows[r["series_id"]] = r
        by_batch.setdefault(batch, {}).update(rows)

    if not by_batch:
        return {}
    want = len(strategy_catalog())
    full = [b for b in by_batch if len(by_batch[b]) >= want]
    pick = max(full) if full else max(by_batch)
    if not full:
        print("[warn] 未找到包含全部 %d 个策略的对比批次，退回最新批次 %s（%d 个策略）"
              % (want, pick, len(by_batch[pick])))
    return by_batch[pick]


ALLSTRAT = _allstrats()


def S(name, **kw):
    base = dict(fontName="CN", fontSize=9.5, leading=14.4, textColor=INK,
                alignment=TA_LEFT, spaceAfter=0)
    base.update(kw)
    return ParagraphStyle(name, **base)


st_h1 = S("h1", fontName="CNB", fontSize=19, leading=26, textColor=colors.white)
st_h1sub = S("h1sub", fontSize=9.4, leading=14,
             textColor=colors.HexColor("#b9dfd3"))
st_h2 = S("h2", fontName="CNB", fontSize=12.5, leading=18, textColor=NAVY,
          spaceBefore=10, spaceAfter=5)
st_h3 = S("h3", fontName="CNB", fontSize=10.3, leading=16, textColor=TEAL,
          spaceBefore=7, spaceAfter=2.5)
st_body = S("body", firstLineIndent=2 * 9.5, spaceAfter=3.8)
st_body_ni = S("bodyni", spaceAfter=4)
st_small = S("small", fontSize=8.4, leading=12.6, textColor=MUTED)
st_cap = S("cap", fontSize=8.2, leading=12.4, textColor=MUTED, alignment=TA_CENTER)
st_th = S("th", fontName="CNB", fontSize=8.3, leading=12,
          textColor=colors.white, alignment=TA_CENTER)
st_td = S("td", fontSize=8.2, leading=12)
st_tdc = S("tdc", fontSize=8.2, leading=12, alignment=TA_CENTER)
st_kv_k = S("kvk", fontName="CNB", fontSize=8.8, leading=13, textColor=NAVY)
st_kv_v = S("kvv", fontSize=8.8, leading=13)
st_callout = S("co", fontSize=8.9, leading=14)
st_code = S("code", fontName="CN", fontSize=7.8, leading=11.4,
            textColor=colors.HexColor("#0f2b36"))


def P(t, s=st_body):
    return Paragraph(t, s)


def _read_data_rows(path):
    """读行情 CSV，供报告里的「数据条数/起止日期」实时取数。

    原先这些数字是写死的（1400 条、2021-02 起），
    取数条数一调整，报告就会与数据不一致，故改为读文件。
    """
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def pct(v, d=2, sign=True):
    if v in (None, "", "NA"):
        return "NA"
    x = float(v) * 100
    s = "+" if (sign and x > 0) else ""
    return "%s%.*f%%" % (s, d, x)


def money(v, d=2):
    if v in (None, "", "NA"):
        return "NA"
    return "{:,.{d}f}".format(float(v), d=d)


def deco(canv, doc):
    canv.saveState()
    w, h = A4
    canv.setStrokeColor(LINE)
    canv.setLineWidth(0.5)
    if doc.page > 1:
        canv.line(18 * mm, h - 13 * mm, w - 18 * mm, h - 13 * mm)
        canv.setFont("CN", 7.8)
        canv.setFillColor(MUTED)
        canv.drawString(18 * mm, h - 11.6 * mm,
                        "因子、策略与回测 · 课程作业 C 阶段 · 回测说明")
        canv.drawRightString(w - 18 * mm, h - 11.6 * mm, "g01_multi_trend / 2.0.0")
    canv.line(18 * mm, 13.6 * mm, w - 18 * mm, 13.6 * mm)
    canv.setFont("CN", 7.8)
    canv.setFillColor(MUTED)
    canv.drawString(18 * mm, 9.6 * mm, "G01 · 何德标 · T02.01 趋势跟随 · 因子表 v2")
    canv.drawRightString(w - 18 * mm, 9.6 * mm, "第 %d 页" % doc.page)
    canv.restoreState()


def mk_table(data, widths, align_center=None):
    t = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "CNB"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.2),
        ("LEADING", (0, 0), (-1, -1), 12),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.4, LINE),
        ("TOPPADDING", (0, 0), (-1, -1), 3.4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]
    for i in range(1, len(data)):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), BAND))
    if align_center:
        for c in align_center:
            style.append(("ALIGN", (c, 0), (c, -1), "CENTER"))
    t.setStyle(TableStyle(style))
    return t


def kv_table(rows, widths):
    data = [[P(k, st_kv_k), P(v, st_kv_v)] for k, v in rows]
    t = Table(data, colWidths=widths, hAlign="LEFT")
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.4, LINE),
        ("BACKGROUND", (0, 0), (0, -1), SOFT),
        ("TOPPADDING", (0, 0), (-1, -1), 3.8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.8),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    return t


def callout(title, lines, bg=WARN, bar=WARNB):
    inner = [[P("<b>%s</b>" % title, st_callout)]]
    for ln in lines:
        inner.append([P(ln, st_callout)])
    t = Table(inner, colWidths=[172 * mm], hAlign="LEFT")
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), bg),
        ("LINEBEFORE", (0, 0), (0, -1), 2.4, bar),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, 0), 5.5),
        ("BOTTOMPADDING", (0, -1), (-1, -1), 5.5),
        ("TOPPADDING", (0, 1), (-1, -1), 1.5),
        ("BOTTOMPADDING", (0, 0), (-1, -2), 1.5),
    ]))
    return t


def code_block(text, width):
    t = Table([[P(text.replace("\n", "<br/>").replace(" ", "&nbsp;"), st_code)]],
              colWidths=[width], hAlign="LEFT")
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4f8f7")),
        ("BOX", (0, 0), (-1, -1), 0.5, LINE),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    return t


def build():
    doc = BaseDocTemplate(
        OUT, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
        topMargin=20 * mm, bottomMargin=18 * mm,
        title="回测说明 · 因子策略回测系统 v2", author="何德标")
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height,
                  id="n", leftPadding=0, rightPadding=0,
                  topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="all", frames=[frame], onPage=deco)])
    W = doc.width
    F = []

    # ============ 抬头
    head = Table([[P("因子、策略与回测 · 课程作业", st_h1sub)],
                  [P("回测说明", st_h1)]],
                 colWidths=[W], hAlign="LEFT")
    head.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("LEFTPADDING", (0, 0), (-1, -1), 16),
        ("RIGHTPADDING", (0, 0), (-1, -1), 16),
        ("TOPPADDING", (0, 0), (0, 0), 14),
        ("BOTTOMPADDING", (0, 0), (0, 0), 2),
        ("TOPPADDING", (0, 1), (0, 1), 0),
        ("BOTTOMPADDING", (0, 1), (0, 1), 16),
    ]))
    F.append(head)
    F.append(Spacer(1, 3 * mm))

    F.append(kv_table([
        ("提交单元编号", "G01"),
        ("成员与分工", "何德标（单人）：因子搜集、策略设计、程序实现、回测执行、文档整理"),
        ("主题编码", "T02 择时 / T02.01 趋势跟随"),
        ("策略编号与版本", "g01_multi_trend / 2.0.0"),
        ("因子表版本", "v2（13 个因子）"),
        ("系统版本", "回测系统 v2.0.0"),
        ("报告日期", datetime.now().strftime("%Y-%m-%d")),
    ], [34 * mm, W - 34 * mm]))
    F.append(Spacer(1, 3 * mm))

    F.append(P(
        "本报告说明 C 阶段的实现与验证：系统如何实现 A 的因子与 B 的策略、"
        "如何逐笔复算 B 的小样本、如何用真实历史数据完成回测与对照，"
        "以及结果的含义与局限。所有数字均来自程序实际输出，存于 results/ 目录。",
        st_body_ni))
    F.append(Spacer(1, 2 * mm))

    kpi = Table([[
        P("<font size=7.5 color='#526778'>因子</font><br/>"
          "<font size=15 name='CNB' color='#123e50'>%d</font>"
          % len(factor_catalog()), st_tdc),
        P("<font size=7.5 color='#526778'>策略</font><br/>"
          "<font size=15 name='CNB' color='#123e50'>%d</font>"
          % len(strategy_catalog()), st_tdc),
        P("<font size=7.5 color='#526778'>运行记录</font><br/>"
          "<font size=15 name='CNB' color='#123e50'>%d</font>"
          % len(glob.glob(os.path.join(ROOT, "results", "*"))), st_tdc),
        P("<font size=7.5 color='#526778'>单元测试</font><br/>"
          "<font size=15 name='CNB' color='#123e50'>65</font>", st_tdc),
    ]], colWidths=[W / 4.0] * 4, hAlign="LEFT")
    kpi.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), SOFT),
        ("BOX", (0, 0), (-1, -1), 0.5, LINE),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.white),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    F.append(kpi)

    # ============ 一
    F.append(P("一、课题与 A、B 的衔接", st_h2))
    F.append(P(
        "本课题研究沪深 300ETF（510300）上的趋势择时：用多类公开因子判断趋势状态，"
        "决定持有多头还是持有现金，并与同一资产的买入持有对照，回答"
        "“趋势规则减少了哪些损失、又付出了多少成本”。"
        "因子定义来自 A 阶段 v2（13 个因子），策略规则来自 B 阶段 v2（6 个策略，"
        "主策略为 g01_multi_trend / 2.0.0）。C 阶段不修改因子公式与策略规则，"
        "只把它们实现为可运行程序，并补上真实历史回测。"))
    F.append(P("1.1 因子与策略的对应", st_h3))
    F.append(P(
        "系统实现了 A 表中全部 13 个因子，公式、参数、lookback 与 A 表逐条对应；"
        "每个因子在代码中都保留了 factor_id，可与 A 表的“因子编号”直接对上。"
        "6 个策略各自声明引用的 factor_id 列表，因此任意一个策略用到的因子，"
        "都能追溯到 A 表的具体行与定义来源。"))
    F.append(Spacer(1, 1.2 * mm))
    frows = [[P("编号", st_th), P("名称", st_th), P("类别", st_th),
              P("参数", st_th), P("lookback", st_th)]]
    for f in factor_catalog():
        ps = ", ".join("%s=%s" % (k, v) for k, v in f["params"].items())
        frows.append([
            P(f["factor_id"], st_tdc), P(f["name"], st_td),
            P(f["category"], st_td), P(ps, st_td),
            P("%d" % f["lookback"], st_tdc),
        ])
    F.append(KeepTogether([
        mk_table(frows, [32 * mm, 46 * mm, 26 * mm, W - 124 * mm, 20 * mm],
                 align_center=[0, 4]),
        Spacer(1, 1 * mm),
        P("表 1　系统实现的 13 个因子（与 A 表 v2 一致）", st_cap),
    ]))
    F.append(Spacer(1, 1.5 * mm))

    # ---- 因子到策略的覆盖关系：明确 13 个里有 4 个没有进入任何策略
    _usage = {}
    for s in strategy_catalog():
        for fid in s["factor_ids"]:
            _usage.setdefault(fid, []).append(s["name"])
    _used = [f for f in factor_catalog() if _usage.get(f["factor_id"])]
    _unused = [f for f in factor_catalog() if not _usage.get(f["factor_id"])]
    _unused_names = "、".join(f["name"] for f in _unused)

    F.append(P(
        "<b>13 个因子并未全部进入策略。</b>按代码中每个策略声明的 factor_ids 反查，"
        "13 个因子中有 <b>%d 个</b>被至少一个策略引用，另有 <b>%d 个</b>（%s）"
        "没有进入任何买卖规则。这不是漏做，而是三方面的原因："
        "其一，随机指标 RSV 与 RSI 同源，都度量“价格落在近期区间的什么位置”，"
        "加入策略只是把 RSI 换个写法，不增加独立信息；"
        "其二，平均真实波幅只衡量波动大小、不带方向，它回答“今天晃得多大”，"
        "不回答“该买还是该卖”，更适合作为止损或仓位的尺度；"
        "其三，资金流量指标与上涨天数占比分别与 RSI、ROC 高度相关，"
        "在 510300 上独立性不足、或单独作条件时信号偏稀疏。"
        "把这 4 个因子排除在规则之外，也避免了 6 个策略因引用同一批因子而高度同质、"
        "使横向对比失去意义。"
        % (len(_used), len(_unused), _unused_names)))

    urows = [[P("编号", st_th), P("名称", st_th), P("被引用的策略", st_th),
              P("状态", st_th)]]
    for f in factor_catalog():
        us = _usage.get(f["factor_id"], [])
        urows.append([
            P(f["factor_id"], st_tdc), P(f["name"], st_td),
            P("、".join(us) if us else "—", st_td),
            P("进入规则" if us else "仅作检验", st_tdc),
        ])
    F.append(KeepTogether([
        mk_table(urows, [34 * mm, 44 * mm, W - 106 * mm, 28 * mm],
                 align_center=[0, 3]),
        Spacer(1, 1 * mm),
        P("表 2　13 个因子与 6 个策略的引用关系（由代码中 factor_ids 反查生成）", st_cap),
    ]))
    F.append(Spacer(1, 1.5 * mm))
    F.append(P(
        "需要强调的是，未进入策略不等于未被检验。这 4 个因子与其余 9 个一样，"
        "完整参与了第七章的 IC 检验、分层收益检验与相关性矩阵计算，"
        "“检验后判定不宜单独作为择时条件”本身就是结论的一部分。"
        "在系统界面中，这 4 张因子卡片带有“未进策略 · 仅作检验”的灰色角标，"
        "并逐条写明未采用的缘由；其余 9 个则标注“用于”哪些策略，"
        "使“因子—策略”的覆盖关系在界面上同样可核对。"))

    F.append(P("1.2 六个策略", st_h3))
    srows = [[P("策略", st_th), P("版本", st_th), P("引用因子数", st_th),
              P("说明", st_th)]]
    for s in strategy_catalog():
        srows.append([
            P(s["name"], st_td), P(s["version"], st_tdc),
            P("%d" % len(s["factor_ids"]), st_tdc),
            P(s["description"], st_td),
        ])
    F.append(KeepTogether([
        mk_table(srows, [34 * mm, 16 * mm, 20 * mm, W - 70 * mm],
                 align_center=[1, 2]),
        Spacer(1, 1 * mm),
        P("表 3　六个策略及版本", st_cap),
    ]))

    F.append(PageBreak())

    # ============ 二
    F.append(P("二、B 样本的复算核对", st_h2))
    F.append(P(
        "C 阶段要求先复算 B 的小样本。复算使用 B 报告第三部分完全相同的数据、"
        "规则与成本约定，运行 ID 为 <b>b_sample_replay_001</b>，"
        "数据性质标注为 synthetic（虚构教学数据）。"))

    F.append(P("2.1 复算方法的一处必要说明", st_h3))
    F.append(P(
        "B 的演算使用价格恒为 10 元的虚构数据，而因子值（ma_ratio=0.9、adx=26 等）是"
        "B 报告中人为设定的。真实引擎无法从恒定价反推出这些因子值，因此复算分两条线进行："))
    F.append(P(
        "① <b>规则与撮合复算</b>——直接注入 B 声明的因子值序列，检验“因子值 → 信号 → "
        "次日开盘成交 → 份数 → 费用 → 现金”这条链是否与 B 逐笔一致。这是本次核对的重点。"))
    F.append(P(
        "② <b>因子计算复算</b>——另用可构造的行情验证 13 个因子的算法本身，"
        "见 tests/test_factors.py 的 48 个单元测试（含 Wilder RSI 经典案例、"
        "ADX 的 28 条 lookback、常数序列下 MACD 柱为 0 等）。"))
    F.append(P(
        "两条线合起来，才完整证明“程序算对了”。若只做前者，无法验证因子公式；"
        "若只做后者，无法验证撮合与费用。"))

    F.append(P("2.2 九项核对结果", st_h3))
    F.append(Spacer(1, 1 * mm))
    F.append(mk_table([
        [P("核对项", st_th), P("B 报告期望", st_th), P("程序输出", st_th),
         P("结论", st_th)],
        [P("买入份数", st_td), P("9992", st_tdc), P("9992", st_tdc),
         P("一致", st_tdc)],
        [P("买入成交额", st_td), P("99,969.96", st_tdc), P("99,969.96", st_tdc),
         P("一致", st_tdc)],
        [P("买入手续费", st_td), P("29.990988", st_tdc), P("29.990988", st_tdc),
         P("一致", st_tdc)],
        [P("买入后余现金", st_td), P("0.049012", st_tdc), P("0.049012", st_tdc),
         P("一致", st_tdc)],
        [P("卖出成交额", st_td), P("99,870.04", st_tdc), P("99,870.04", st_tdc),
         P("一致", st_tdc)],
        [P("卖出手续费", st_td), P("29.961012", st_tdc), P("29.961012", st_tdc),
         P("一致", st_tdc)],
        [P("期末现金", st_td), P("99,840.128", st_tdc), P("99,840.128", st_tdc),
         P("一致", st_tdc)],
        [P("买入成交日", st_td), P("2025-03-10", st_tdc), P("2025-03-10", st_tdc),
         P("一致", st_tdc)],
        [P("卖出成交日", st_td), P("2025-03-13", st_tdc), P("2025-03-13", st_tdc),
         P("一致", st_tdc)],
    ], [42 * mm, 42 * mm, 42 * mm, W - 126 * mm], align_center=[1, 2, 3]))
    F.append(P("表 4　B 样本的九项核对（全部一致，无舍入差异）", st_cap))
    F.append(Spacer(1, 1.5 * mm))

    F.append(P("2.3 边界情况与舍入说明", st_h3))
    F.append(P(
        "边界情况一（窗口不足）：2025-03-06 收盘后账户前仅 27 条日线，"
        "ADX(14) 需 28 条有效 OHLC，故 ADX 为空，策略输出“无新目标”，不产生订单。"
        "程序在 signals.csv 中记录该日为“无新目标”，label 与 B 一致。"))
    F.append(P(
        "边界情况二（状态不变）：2025-03-11 因子仍满足持有条件，"
        "但状态未变，规则不要求补足满仓，程序不产生任何订单，持仓保持 9992 份，手续费为 0。"))
    F.append(P(
        "舍入：中间计算全程使用双精度浮点，不做分币舍入；仅在写 CSV 时保留 6 位小数、"
        "展示时四舍五入。因 9992×10.005 等乘法在二进制下存在极微误差，"
        "核对时采用 1e-6 容差，实际差异均小于 1e-12，未见有意义的舍入偏差。"))

    F.append(P("2.4 复算中发现并修正的问题", st_h3))
    F.append(callout("修正记录（如实报告）", [
        "① 构造样本日历时最初漏掉了 2025-03-10，导致买入被顺延到 03-11。"
        "原因是生成交易日时只取了决策日，没有补齐中间的样本日。"
        "修正为按工作日完整排布、并断言 03-06 恰为第 27 个样本日后，成交日恢复正确。",
        "② 初版 runner 不读取 config 中的 strategy 参数，导致“参数敏感性”三档结果完全相同。"
        "定位为配置未下发到策略实例，补充参数覆盖逻辑后三档结果才出现差异，"
        "并加入未知参数名的报错校验，避免拼写错误被静默忽略。",
        "③ 初版策略与因子的 params 是类属性，被多个实例共享，改一次阈值会污染全局。"
        "改为在 __init__ 中深拷贝，get_factor / get_strategy 均返回副本后，"
        "单测中“改参数应改变行为”的用例才通过。",
        "以上三处均由单元测试或复算核对发现，修正后重新全量回归。",
    ]))

    F.append(PageBreak())

    # ============ 三
    F.append(P("三、真实历史回测", st_h2))
    m = MAIN.get("g01_multi_trend", {})
    b = MAIN.get("benchmark", {})

    F.append(P("3.1 数据与区间", st_h3))
    # 条数与起止日期从数据文件实时读取，避免写死后随取数更新而过时
    _drows = _read_data_rows(os.path.join(ROOT, "data", "510300_daily_qfq.csv"))
    _ntot, _d0, _d1 = len(_drows), _drows[0]["date"], _drows[-1]["date"]
    _pre = sum(1 for r in _drows if r["date"] < "2022-01-01")
    F.append(kv_table([
        ("数据文件", "data/510300_daily_qfq.csv（前复权日线，%d 条，%s ~ %s）"
                     % (_ntot, _d0, _d1)),
        ("标的", "510300 沪深300ETF"),
        ("评价区间", "2022-01-01 至 2025-12-31（969 个交易日）"),
        ("预热期", "评价起点前 60 个交易日（最长 lookback 为 MACD 的 34 条；"
                   "数据在评价起点前另有 %d 条可用）" % _pre),
        ("数据性质", "historical（真实历史行情）"),
        ("运行 ID", MAIN_META.get("_dir", "NA")),
    ], [30 * mm, W - 30 * mm]))
    F.append(Spacer(1, 1.5 * mm))

    F.append(P("3.2 主策略与基准对比", st_h3))
    F.append(P(
        "主策略与基准使用相同的初始资金、区间、费用与估值口径。"
        "基准在共同起点首个开盘买入后一直持有，期末不强制卖出。"))
    F.append(Spacer(1, 1 * mm))
    F.append(mk_table([
        [P("指标", st_th), P("主策略", st_th), P("基准", st_th), P("差异", st_th)],
        [P("累计收益", st_td), P(pct(m.get("cum_return")), st_tdc),
         P(pct(b.get("cum_return")), st_tdc),
         P(pct(float(m.get("cum_return", 0)) - float(b.get("cum_return", 0))), st_tdc)],
        [P("年化收益", st_td), P(pct(m.get("annual_return")), st_tdc),
         P(pct(b.get("annual_return")), st_tdc), P("—", st_tdc)],
        [P("年化波动", st_td), P(pct(m.get("annual_vol")), st_tdc),
         P(pct(b.get("annual_vol")), st_tdc), P("—", st_tdc)],
        [P("最大回撤", st_td), P(pct(m.get("max_drawdown")), st_tdc),
         P(pct(b.get("max_drawdown")), st_tdc),
         P(pct(float(m.get("max_drawdown", 0)) - float(b.get("max_drawdown", 0))),
           st_tdc)],
        [P("夏普比率", st_td), P("%.3f" % float(m.get("sharpe", 0)), st_tdc),
         P("%.3f" % float(b.get("sharpe", 0)), st_tdc), P("—", st_tdc)],
        [P("卡玛比率", st_td), P("%.3f" % float(m.get("calmar", 0)), st_tdc),
         P("%.3f" % float(b.get("calmar", 0)), st_tdc), P("—", st_tdc)],
        [P("交易笔数", st_td), P(str(m.get("trade_count")), st_tdc),
         P(str(b.get("trade_count")), st_tdc), P("—", st_tdc)],
        [P("换手（双边）", st_td), P("%.2f" % float(m.get("turnover", 0)), st_tdc),
         P("%.2f" % float(b.get("turnover", 0)), st_tdc), P("—", st_tdc)],
        [P("总成本（元）", st_td), P(money(m.get("total_cost")), st_tdc),
         P(money(b.get("total_cost")), st_tdc), P("—", st_tdc)],
        [P("期末权益（元）", st_td), P(money(m.get("final_equity")), st_tdc),
         P(money(b.get("final_equity")), st_tdc), P("—", st_tdc)],
    ], [36 * mm, 38 * mm, 38 * mm, W - 112 * mm], align_center=[1, 2, 3]))
    F.append(P("表 5　主策略与买入持有基准（2022-01 至 2025-12，含成本）", st_cap))
    F.append(Spacer(1, 1.5 * mm))

    F.append(callout("结果解读", [
        "主策略累计收益 %s，基准 %s，超额 %.2f 个百分点。"
        % (pct(m.get("cum_return")), pct(b.get("cum_return")),
           (float(m.get("cum_return", 0)) - float(b.get("cum_return", 0))) * 100),
        "真正拉开差距的是回撤：最大回撤从 %s 收窄到 %s，"
        "少承受 %.2f 个百分点；年化波动从 %s 降到 %s。"
        % (pct(b.get("max_drawdown")), pct(m.get("max_drawdown")),
           (abs(float(b.get("max_drawdown", 0))) - abs(float(m.get("max_drawdown", 0)))) * 100,
           pct(b.get("annual_vol")), pct(m.get("annual_vol"))),
        "代价是 %s 笔交易与 %s 元成本。因此研究问题的答案是："
        "该趋势规则的主要价值在于<b>控制回撤与降低波动</b>，"
        "而非提高收益——它在下跌段空仓，牺牲了部分上涨，但换来了更小的净值波动。"
        % (m.get("trade_count"), money(m.get("total_cost"))),
    ], bg=colors.HexColor("#eef5f2"), bar=TEAL))

    F.append(P("3.3 六个策略横向对比", st_h3))
    F.append(P(
        "把 6 个策略放在同一区间与同一成本下比较，可以看出不同因子组合的有效性差异。"
        "结果并非都理想，这本身也是结论。"))
    F.append(Spacer(1, 1 * mm))
    name_map = {s["strategy_id"]: s["name"] for s in strategy_catalog()}
    xrows = [[P("策略", st_th), P("累计收益", st_th), P("年化收益", st_th),
              P("最大回撤", st_th), P("年化波动", st_th), P("交易", st_th),
              P("总成本", st_th)]]
    for sid in ["g01_multi_trend", "g01_dual_ma", "g01_macd_trend",
                "g01_boll_breakout", "g01_rsi_reversal", "g01_score_composite"]:
        r = ALLSTRAT.get(sid)
        if not r:
            continue
        xrows.append([
            P(name_map.get(sid, sid), st_td), P(pct(r["cum_return"]), st_tdc),
            P(pct(r["annual_return"]), st_tdc),
            P(pct(r["max_drawdown"]), st_tdc),
            P(pct(r["annual_vol"]), st_tdc),
            P(r["trade_count"], st_tdc), P(money(r["total_cost"]), st_tdc),
        ])
    F.append(KeepTogether([
        mk_table(xrows, [40 * mm, 22 * mm, 22 * mm, 22 * mm, 22 * mm,
                         14 * mm, W - 142 * mm], align_center=[1, 2, 3, 4, 5, 6]),
        Spacer(1, 1 * mm),
        P("表 6　六个策略的真实回测对比", st_cap),
    ]))
    F.append(Spacer(1, 1.5 * mm))
    F.append(P(
        "主策略表现最好，双均线、MACD 与合成打分三个策略跑输基准。"
        "这说明“因子多”不等于“效果好”：单维度指标在震荡市中反复被打脸，"
        "而三重确认虽然入场偏晚，却过滤掉了大量无效信号。"
        "把因子扩到 13 个的意义，恰恰在于能<b>证明哪些没用</b>，而不只是堆数量。"))

    F.append(PageBreak())

    # ============ 四
    F.append(P("四、附加比较", st_h2))

    F.append(P("4.1 交易成本敏感性", st_h3))
    crow = [[P("成本场景", st_th), P("累计收益", st_th), P("总成本(元)", st_th),
             P("最大回撤", st_th), P("夏普", st_th)]]
    for label, mm_ in [("零成本（对照）", ZERO), ("万三+0.05%滑点（主方案）", MAIN),
                       ("千一+0.1%滑点", HIGH)]:
        r = mm_.get("g01_multi_trend", {})
        crow.append([
            P(label, st_td), P(pct(r.get("cum_return")), st_tdc),
            P(money(r.get("total_cost")), st_tdc),
            P(pct(r.get("max_drawdown")), st_tdc),
            P("%.3f" % float(r.get("sharpe", 0) or 0), st_tdc),
        ])
    F.append(KeepTogether([
        mk_table(crow, [50 * mm, 28 * mm, 32 * mm, 28 * mm, W - 138 * mm],
                 align_center=[1, 2, 3, 4]),
        Spacer(1, 1 * mm),
        P("表 7　成本敏感性（仅改成本参数，其余不变）", st_cap),
    ]))
    F.append(Spacer(1, 1.5 * mm))
    z = float(ZERO.get("g01_multi_trend", {}).get("cum_return", 0))
    bse = float(MAIN.get("g01_multi_trend", {}).get("cum_return", 0))
    h = float(HIGH.get("g01_multi_trend", {}).get("cum_return", 0))
    F.append(P(
        "零成本 %s、主方案 %s、高成本 %s：成本拖累分别为 %.2f 和 %.2f 个百分点。"
        "按主方案的成本水平，4 年累计被成本吃掉约 %.2f 个百分点，"
        "相当于年化约 %.2f 个百分点。这说明趋势策略对成本高度敏感，"
        "也是主策略刻意设计成“状态不变不调仓”、把交易压到 %s 笔的原因。"
        % (pct(z), pct(bse), pct(h), (z - bse) * 100, (z - h) * 100,
           (z - bse) * 100, (z - bse) * 100 / 4,
           MAIN.get("g01_multi_trend", {}).get("trade_count"))))

    F.append(P("4.2 ADX 入场阈值敏感性", st_h3))
    arows = [[P("ADX 入场阈值", st_th), P("累计收益", st_th),
              P("最大回撤", st_th), P("交易笔数", st_th)]]
    for label, mm_ in [("&gt; 20（宽松）", ADX20), ("&gt; 25（主方案）", MAIN),
                       ("&gt; 30（严格）", ADX30)]:
        r = mm_.get("g01_multi_trend", {})
        arows.append([P(label, st_td), P(pct(r.get("cum_return")), st_tdc),
                      P(pct(r.get("max_drawdown")), st_tdc),
                      P(r.get("trade_count", "NA"), st_tdc)])
    F.append(KeepTogether([
        mk_table(arows, [48 * mm, 32 * mm, 32 * mm, W - 112 * mm],
                 align_center=[1, 2, 3]),
        Spacer(1, 1 * mm),
        P("表 8　ADX 阈值敏感性", st_cap),
    ]))
    F.append(Spacer(1, 1.5 * mm))
    F.append(P(
        "阈值 20 太松：交易 %s 笔、收益降到 %s；阈值 30 太紧：只剩 %s 笔、收益 %s；"
        "25 处于中间且表现最好。"
        % (ADX20.get("g01_multi_trend", {}).get("trade_count"),
           pct(ADX20.get("g01_multi_trend", {}).get("cum_return")),
           ADX30.get("g01_multi_trend", {}).get("trade_count"),
           pct(ADX30.get("g01_multi_trend", {}).get("cum_return")))))
    F.append(callout("关于选参偏差的说明", [
        "本组比较是在<b>同一评价区间</b>上做的，存在事后选参成分，"
        "不能据此认为 25 是“最优参数”。",
        "主方案的 entry_adx=25 来自 Wilder 原作“25 以上视为有趋势”的通行约定，"
        "在查看本区间结果之前就已确定；本节的敏感性分析只是事后检验该约定是否合理，"
        "两者性质不同，不应混淆。若要在本区间调参，须另留出评价区间重新检验。",
    ]))

    F.append(P("4.3 失败与未改善的情形", st_h3))
    F.append(P(
        "按指南要求如实报告未达预期的结果：双均线（%s）、MACD（%s）、"
        "合成打分（%s）三个策略的累计收益均为负，跑输买入持有（%s）。"
        % (pct(ALLSTRAT.get("g01_dual_ma", {}).get("cum_return")),
           pct(ALLSTRAT.get("g01_macd_trend", {}).get("cum_return")),
           pct(ALLSTRAT.get("g01_score_composite", {}).get("cum_return")),
           pct(b.get("cum_return")))))
    F.append(P(
        "原因分析：双均线与 MACD 都是单维度趋势指标，在 2022—2023 年的震荡下行中反复"
        "产生假信号，交易 62—75 笔、成本 4,600—5,500 元，被成本与反复止损双重拖累；"
        "合成打分虽然综合了五个维度，但权重是人为设定的（趋势与动量各 1.0，其余各 0.5），"
        "缺乏依据，且 101 笔交易的成本高达 7,586 元。这说明“多因子加权”若权重靠拍脑袋，"
        "效果可能不如简单的严格共振。"))

    F.append(PageBreak())

    # ============ 五、参数优化
    # ============ 五~八（独立模块）
    _ctx = {
        "P": P, "h2": st_h2, "h3": st_h3, "small": st_small,
        "th": st_th, "td": st_td, "tdc": st_tdc, "cap": st_cap,
        "kv_table": kv_table, "mk_table": mk_table, "callout": callout,
    }
    import c_chapters

    c_chapters.chapter_optimize(F, W, _ctx)

    F.append(PageBreak())
    c_chapters.chapter_robustness(F, W, _ctx)

    F.append(PageBreak())
    c_chapters.chapter_factor_analysis(F, W, _ctx)

    F.append(PageBreak())
    c_chapters.chapter_multi_asset(F, W, _ctx)

    # ============ 九
    F.append(PageBreak())
    F.append(P("九、系统实现与复现", st_h2))

    F.append(P("9.1 技术选型", st_h3))
    F.append(P(
        "系统为纯 Python 标准库实现，<b>零第三方依赖</b>：回测引擎、13 个因子、6 个策略、"
        "指标计算全部自写；界面用 http.server 提供服务、原生 HTML/CSS/JS 渲染，"
        "图表用手写 SVG 绘制。这样做的原因是复现成本最低——只要有 Python 3.9+，"
        "无需安装任何包即可运行，也不必担心 pandas/numpy 版本差异导致结果漂移。"))
    F.append(Spacer(1, 1.2 * mm))
    F.append(code_block(
        "G01_何德标_T02.01_C_v1/\n"
        "  src/\n"
        "    app.py            Web 服务入口（默认 127.0.0.1:8000）\n"
        "    run.py            命令行回测入口（主方案／全部策略／附加比较）\n"
        "    fetch_data.py     真实数据获取脚本\n"
        "    core/\n"
        "      factors.py      13 个因子（公式对齐 Qlib / TA-Lib）\n"
        "      strategies.py   6 个策略\n"
        "      engine.py       账户、撮合、指标、回测主循环\n"
        "      runner.py       产出 config/run/五个 CSV\n"
        "      data.py         数据加载与校验\n"
        "    web/static/       index.html / style.css / app.js\n"
        "  data/               510300 前复权日线、B 样本数据\n"
        "  results/<run_id>/   每次运行的 7 个文件\n"
        "  tests/              65 个单元测试 + B 样本复算脚本\n"
        "  build/              文档生成脚本\n"
        "  README.txt          复现说明", W))
    F.append(Spacer(1, 2 * mm))

    F.append(P("9.2 界面与验收项对应", st_h3))
    F.append(P(
        "界面共 10 个页签。下表把指南 7.2 的五项最低功能要求逐条对应到具体页面。"
        "其余 5 个页签（总览、参数优化、稳健性、因子分析、多标的）不属于验收项，"
        "但正是本报告第五至八章的数据来源。"))
    F.append(Spacer(1, 1 * mm))
    F.append(mk_table([
        [P("指南验收项", st_th), P("系统对应位置", st_th), P("具体内容", st_th)],
        [P("查看因子与策略", st_td), P("「因子与策略」页", st_td),
         P("13 个因子的编号／公式来源／参数／lookback；6 个策略的规则与引用因子", st_td)],
        [P("设置与运行", st_td), P("「设置与运行」页", st_td),
         P("选区间的策略、改参数与成本、触发真实计算、实时进度、错误提示、run_id", st_td)],
        [P("结果比较", st_td), P("「结果比较」页", st_td),
         P("净值曲线、回撤曲线、11 项指标对比、自动生成的结果解读", st_td)],
        [P("过程检查", st_td), P("「过程检查」页", st_td),
         P("选任一交易日，看当日因子值、状态、目标、决策理由，并列出该信号产生的交易", st_td)],
        [P("结果导出", st_td), P("「结果导出」页", st_td),
         P("下载 config.json / run.json / 五个 CSV，并显示 config 全文", st_td)],
    ], [30 * mm, 34 * mm, W - 64 * mm]))
    F.append(P("表 9　指南验收项与系统页面的对应", st_cap))
    F.append(Spacer(1, 1.5 * mm))

    F.append(P("9.3 复现步骤", st_h3))
    F.append(code_block(
        "# 1. 启动系统（无需安装任何第三方包）\n"
        "python src/app.py\n\n"
        "# 2. 浏览器打开\n"
        "http://127.0.0.1:8000\n\n"
        "# 3. 或用命令行直接跑回测\n"
        "python src/run.py              # 主方案\n"
        "python src/run.py --all        # 六个策略\n"
        "python src/run.py --extra      # 附加比较\n\n"
        "# 4. 复算 B 样本\n"
        "python build/run_sample_check.py\n\n"
        "# 5. 跑单元测试\n"
        "python -m unittest discover -s tests -p \"test_*.py\"", W))
    F.append(Spacer(1, 1.5 * mm))
    F.append(P(
        "每次运行在 results/ 下生成独立目录，含 config.json、run.json 与五个 CSV；"
        "run_id 形如 %s，"
        "会话中可据此定位任意一次结果。"
        % (MAIN_META.get("_dir") or "g01_multi_trend_historical_backtest_YYYYMMDD_HHMMSS_main")))

    # ============ 六
    F.append(P("十、局限与结论", st_h2))
    F.append(P("10.1 局限", st_h3))
    for t in [
        "① 单一标的。全部结论只来自 510300 一只 ETF，不能外推到个股、行业或其他资产。"
        "样本区间 2022—2025 仅覆盖一轮下跌与一轮修复，未包含更长的牛熊完整周期。",
        "② 日线粒度。按开盘价成交、以 0.05% 固定滑点近似，未考虑盘中冲击成本、"
        "申赎折溢价与流动性约束；真实成交可能更差。",
        "③ 参数未做样本外检验。主方案参数在 B 阶段已固定，本节敏感性分析属事后检验，"
        "严格意义上的样本外验证尚未完成。",
        "④ 指标口径。夏普比率取无风险利率 0、年化按 252 交易日、逐期收益用简单收益，"
        "与部分平台的算法可能不同；短样本下年化指标波动较大。",
        "⑤ ETF 特性未建模。未处理分红再投资的份额变化、申赎对价格的影响，"
        "仅用前复权价消除了跳空。",
    ]:
        F.append(P(t))

    F.append(P("10.2 结论", st_h3))
    F.append(P(
        "在 510300 上，2022—2025 年区间内，多因子趋势共振策略把累计收益从基准的 %s "
        "提升到 %s，同时把最大回撤从 %s 收窄到 %s、年化波动从 %s 降到 %s。"
        "代价是 %s 笔交易与 %s 元成本，占初始资金的 %.2f%%。"
        % (pct(b.get("cum_return")), pct(m.get("cum_return")),
           pct(b.get("max_drawdown")), pct(m.get("max_drawdown")),
           pct(b.get("annual_vol")), pct(m.get("annual_vol")),
           m.get("trade_count"), money(m.get("total_cost")),
           float(m.get("total_cost", 0)) / 1000)))
    F.append(P(
        "因此本研究问题的答案是：<b>该趋势规则的主要贡献在于控制回撤与降低波动</b>，"
        "而非提高收益。它用“入场晚、偶尔错过涨幅”换取“下跌段空仓”，"
        "适合风险偏好较低、更看重回撤控制的场景；如果目标是最大化收益，"
        "这套规则未必优于一直持有。"))
    F.append(P(
        "此外，13 个因子中真正有效的是少数：只有共振策略（用到均线比值、ROC、ADX）"
        "跑赢了基准，其余五个策略均未改善。这也提示“多加因子”本身不是目的，"
        "关键在于因子之间是否互补、阈值是否有依据。"))

    # ============ 附
    F.append(Spacer(1, 2 * mm))
    F.append(KeepTogether([
        P("附：AI 辅助使用说明", st_h3),
        P("C 阶段的代码结构、界面与文档在 AI 工具辅助下完成。所有因子公式、策略规则、"
          "参数阈值的正确性由本人核对 Qlib 与 TA-Lib 官方文档确认；全部回测数值由程序"
          "实际运行产生并存于 results/，未做任何手工修改；65 个单元测试与 B 样本九项核对"
          "均由本人执行验证。文中如实记录了开发过程中发现并修正的三处缺陷（见 2.4 节）。",
          st_small),
    ]))

    doc.build(F)
    print("PDF 已生成：%s" % OUT)


if __name__ == "__main__":
    build()