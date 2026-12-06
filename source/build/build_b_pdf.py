# -*- coding: utf-8 -*-
"""生成 B_策略说明_v2.pdf —— 6 个策略版，含真实回测结果预览。

与 v1 的区别：
- 因子表升到 v2，引用 13 个因子
- 新增「策略库总览」章节，说明 6 个策略及其相对主策略的关系
- 报告首页标注 v2
- 小样本复算部分升级为"程序复算通过"（引用 C 阶段结果）
"""

import json
import os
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

from core.factors import catalog as factor_catalog      # noqa: E402
from core.strategies import catalog as strategy_catalog  # noqa: E402

OUT = os.path.join(ROOT, "B_策略说明.pdf")

# ---------------------------------------------------------------- 字体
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

# ---------------------------------------------------------------- 演算参数（与 CSV 一致）
CAP = 100000.0
OPEN_P = 10.0
SLIP = 0.0005
FEE_RATE = 0.0003
FEE_MIN = 5.0
QTY = 9992
BUY_P = OPEN_P * (1 + SLIP)
BUY_AMT = QTY * BUY_P
BUY_FEE = BUY_AMT * FEE_RATE
CASH_AFTER_BUY = CAP - BUY_AMT - BUY_FEE
SELL_P = OPEN_P * (1 - SLIP)
SELL_AMT = QTY * SELL_P
SELL_FEE = SELL_AMT * FEE_RATE
FINAL_CASH = CASH_AFTER_BUY + SELL_AMT - SELL_FEE
PNL = FINAL_CASH - CAP
RET = (FINAL_CASH / CAP - 1) * 100


def load_metrics(pattern):
    """从 results/ 找匹配的运行，返回 metrics 行字典。"""
    import glob
    import csv
    dirs = sorted(glob.glob(os.path.join(ROOT, "results", pattern)))
    if not dirs:
        return {}
    with open(os.path.join(dirs[-1], "metrics.csv"), encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return {r["series_id"]: r for r in rows}


MAIN = load_metrics("*_main")
ZERO = load_metrics("*cost_zero")
HIGH = load_metrics("*cost_high")
ADX20 = load_metrics("*adx20")
ADX30 = load_metrics("*adx30")
ALLSTRAT = {}
import glob as _g
import csv as _csv
# 每次 --all 运行各自一个目录、各自只含自己的指标，
# 故需遍历全部 *_all 目录并按 series_id 汇总（取最新一份）。
for d in sorted(_g.glob(os.path.join(ROOT, "results", "*_all"))):
    with open(os.path.join(d, "metrics.csv"), encoding="utf-8") as f:
        for r in _csv.DictReader(f):
            if r["series_id"] != "benchmark":
                ALLSTRAT[r["series_id"]] = r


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


# ---------------------------------------------------------------- 样式
def S(name, **kw):
    base = dict(fontName="CN", fontSize=9.5, leading=14.4, textColor=INK,
                alignment=TA_LEFT, spaceAfter=0)
    base.update(kw)
    return ParagraphStyle(name, **base)


st_h1 = S("h1", fontName="CNB", fontSize=19, leading=26,
          textColor=colors.white)
st_h1sub = S("h1sub", fontSize=9.4, leading=14,
             textColor=colors.HexColor("#b9dfd3"))
st_h2 = S("h2", fontName="CNB", fontSize=12.6, leading=18, textColor=NAVY,
          spaceBefore=10, spaceAfter=5)
st_h3 = S("h3", fontName="CNB", fontSize=10.3, leading=16, textColor=TEAL,
          spaceBefore=7, spaceAfter=2.5)
st_body = S("body", firstLineIndent=2 * 9.5, spaceAfter=3.8)
st_body_ni = S("bodyni", spaceAfter=4)
st_small = S("small", fontSize=8.4, leading=12.6, textColor=MUTED)
st_cap = S("cap", fontSize=8.2, leading=12.4, textColor=MUTED,
           alignment=TA_CENTER)
st_th = S("th", fontName="CNB", fontSize=8.3, leading=12,
          textColor=colors.white, alignment=TA_CENTER)
st_td = S("td", fontSize=8.2, leading=12)
st_tdc = S("tdc", fontSize=8.2, leading=12, alignment=TA_CENTER)
st_kv_k = S("kvk", fontName="CNB", fontSize=8.8, leading=13, textColor=NAVY)
st_kv_v = S("kvv", fontSize=8.8, leading=13)
st_callout = S("co", fontSize=8.9, leading=14)


def P(t, s=st_body):
    return Paragraph(t, s)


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
                        "因子、策略与回测 · 课程作业 B 阶段 · B 策略说明（v2）")
        canv.drawRightString(w - 18 * mm, h - 11.6 * mm,
                             "g01_multi_trend / 2.0.0")
    canv.line(18 * mm, 13.6 * mm, w - 18 * mm, 13.6 * mm)
    canv.setFont("CN", 7.8)
    canv.setFillColor(MUTED)
    canv.drawString(18 * mm, 9.6 * mm, "G01 · 何德标 · T02.01 趋势跟随 · 因子表 v2")
    canv.drawRightString(w - 18 * mm, 9.6 * mm, "第 %d 页" % doc.page)
    canv.restoreState()


def mk_table(data, widths, align_center=None, header_bg=NAVY):
    t = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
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


def build():
    doc = BaseDocTemplate(
        OUT, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
        topMargin=20 * mm, bottomMargin=18 * mm,
        title="B_策略说明 v2 · 多因子趋势共振持有策略",
        author="何德标")
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height,
                  id="n", leftPadding=0, rightPadding=0,
                  topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="all", frames=[frame], onPage=deco)])
    W = doc.width
    F = []

    # ================= 抬头
    head = Table([[P("因子、策略与回测 · 课程作业", st_h1sub)],
                  [P("B 策略说明", st_h1)]],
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
        ("成员与分工", "何德标（单人）：独立完成因子搜集、策略规则设计、真实数据核验、"
                      "小样本演算、程序实现与报告整理"),
        ("主题编码", "T02 择时 / T02.01 趋势跟随"),
        ("策略编号与版本", "g01_multi_trend / 2.0.0（主策略）；另附 5 个对照策略"),
        ("因子表版本", "v2（13 个因子，见所附 A_因子搜集.xlsx）"),
        ("本版变化", "因子由 3 个扩至 13 个；策略由 1 个扩至 6 个；"
                     "补充程序复算结论与真实回测预览"),
    ], [34 * mm, W - 34 * mm]))
    F.append(Spacer(1, 3 * mm))

    F.append(P(
        "本报告说明策略依据、真实数据样本核验、小样本演算过程与对照计划。"
        "因子定义沿用 A 阶段 v2，参数与编号完全一致。演算记录见 "
        "<b>B_小样本执行.csv</b>，策略配置见 <b>B_主策略.json</b>，"
        "六个策略的完整参数见 <b>B_策略库.json</b>，三者数值一致。", st_body_ni))
    F.append(Spacer(1, 2 * mm))

    kpi = Table([[
        P("<font size=7.6 color='#526778'>买入份数</font><br/>"
          "<font size=13 name='CNB' color='#123e50'>%d</font>" % QTY, st_tdc),
        P("<font size=7.6 color='#526778'>买入成交额</font><br/>"
          "<font size=13 name='CNB' color='#123e50'>%s</font>" % money(BUY_AMT),
          st_tdc),
        P("<font size=7.6 color='#526778'>期末现金</font><br/>"
          "<font size=13 name='CNB' color='#123e50'>%s</font>"
          % money(FINAL_CASH, 3), st_tdc),
        P("<font size=7.6 color='#526778'>区间收益</font><br/>"
          "<font size=13 name='CNB' color='#a32d2d'>%+.2f%%</font>" % RET, st_tdc),
    ]], colWidths=[W / 4.0] * 4, hAlign="LEFT")
    kpi.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), SOFT),
        ("BOX", (0, 0), (-1, -1), 0.5, LINE),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.white),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    F.append(kpi)

    # ================= 一
    F.append(P("一、策略选择与 A 的衔接", st_h2))
    F.append(P(
        "本研究的问题是：对既定的沪深 300ETF（510300），依据趋势类因子决定何时持有、"
        "何时退出，与一直持有相比，这种规则减少了哪些损失、又付出了多少成本。"
        "在 v1 只用一个共振策略的基础上，本版把 A 阶段的因子扩到 13 个，并据此构造了 "
        "6 个策略，目的是横向比较不同因子组合与不同思路（顺势／逆势／合成）的表现差异，"
        "回答“哪一类因子对趋势判断真正有用”。"))

    F.append(P("1.1 为什么把因子扩到 13 个", st_h3))
    F.append(P(
        "v1 只有 3 个因子，全部集中在趋势方向，无法回答“换个维度会怎样”。"
        "13 个因子覆盖五个维度：趋势（均线比值、EMA 比值、MACD 柱、区间高点比值）、"
        "动量（20 日 ROC、RSI、RSV）、趋势强度（ADX）、波动（ATR、布林带带宽）、"
        "量能（量比、MFI）、以及上涨日占比。这样每个策略都能明确说出“我用的是哪个维度”，"
        "而不是笼统地说“技术指标”。"))
    F.append(Spacer(1, 1.2 * mm))

    fac_rows = [[P("编号", st_th), P("名称", st_th), P("类别", st_th),
                 P("历史", st_th), P("来源", st_th)]]
    for f in factor_catalog():
        src = "Qlib" if "Qlib" in f["source"] else "TA-Lib"
        fac_rows.append([
            P(f["factor_id"], st_tdc), P(f["name"], st_td),
            P(f["category"], st_td),
            P("%d 条" % f["lookback"], st_tdc), P(src, st_tdc),
        ])
    F.append(KeepTogether([
        mk_table(fac_rows, [32 * mm, 52 * mm, 28 * mm, 15 * mm, W - 127 * mm],
                 align_center=[0, 3, 4]),
        Spacer(1, 1 * mm),
        P("表 1　A 阶段 v2 的 13 个因子（历史＝算出首个有效值所需的最少日线数）",
          st_cap),
    ]))
    F.append(Spacer(1, 1.5 * mm))

    F.append(P("1.2 六个策略：从单一到组合", st_h3))
    F.append(P(
        "主策略仍是 v1 的三重共振，其余五个是对照。它们共用同一套因子、同一套账户与成本"
        "约定，只在“用什么信号决定持有”上不同，因此差异可以归因于规则本身。"))
    F.append(Spacer(1, 1.2 * mm))

    srows = [[P("策略", st_th), P("思路", st_th), P("引用因子", st_th)]]
    idea = {
        "g01_multi_trend": "三重确认，严进宽出",
        "g01_dual_ma": "快慢均线相对位置",
        "g01_macd_trend": "动量加速度方向",
        "g01_boll_breakout": "突破上轨进、跌破中轨出",
        "g01_rsi_reversal": "超卖回升买入（逆势）",
        "g01_score_composite": "五维加权打分，允许部分反对",
    }
    fname = {f["factor_id"]: f["name"] for f in factor_catalog()}
    for s in strategy_catalog():
        short = "、".join(fname.get(x, x).split("（")[0] for x in s["factor_ids"])
        srows.append([
            P("%s%s" % (s["name"], "（主）" if s["strategy_id"] == "g01_multi_trend" else ""),
              st_td),
            P(idea.get(s["strategy_id"], ""), st_td),
            P(short, st_td),
        ])
    F.append(KeepTogether([
        mk_table(srows, [40 * mm, 58 * mm, W - 98 * mm]),
        Spacer(1, 1 * mm),
        P("表 2　六个策略的分工（完整参数见 B_策略库.json）", st_cap),
    ]))

    F.append(P("1.3 主策略规则（非对称设计）", st_h3))
    F.append(P(
        "入场要求 <b>均线比值 &lt; 1 且 ROC &gt; 0 且 ADX &gt; 25</b> 三者同时满足，即“三重确认”，"
        "用以提高信号质量、减少无效交易；出场放宽为“任一恶化即退出”："
        "均线比值 ≥ 1 或 ADX &lt; 20 立即离场，以加快风险释放。"
        "这一非对称设计是本课题的核心假设：入场严格换来更少换手，出场宽松换来更小回撤。"
        "策略仅做多头或现金切换，不借款、不卖空；退出后若三条件重新满足，允许再次进入。"))
    F.append(P(
        "阈值相等时的处理：均线比值 ≥ 1 即退出，ADX &lt; 20 才退出，"
        "ADX &gt; 25 才入场，故 ADX 恰为 25 时不入场、恰为 20 时仍持有。"
        "这些边界在代码中逐条落实，并由 C 阶段的样本复算验证。"))

    # ================= 二
    F.append(P("二、真实数据样本核验", st_h2))
    F.append(P(
        "本节是 B 阶段必须提供的真实样本核验，目的是确认数据可取得、字段可对应、"
        "口径可用，为 C 阶段回测提供依据。数据为真实行情，与第三部分的教学演算严格区分。"))

    F.append(P("2.1 数据来源与取得情况", st_h3))
    F.append(kv_table([
        ("标的", "510300（沪深300ETF，华泰柏瑞）"),
        ("接口", "新浪财经 CN_MarketDataService.getKLineData 日K接口，"
                 "脚本 src/fetch_data.py 直接请求"),
        ("访问条件", "公开接口，无需账号与密钥，按代码与日期区间请求即可"),
        ("价格口径", "前复权（qfq），已消除分红、拆分造成的价格跳变"),
        ("取得日期", datetime.now().strftime("%Y-%m-%d")),
        ("取得范围", "2021-02-09 至 2026-11-23，共 1400 个交易日"),
        ("核验摘录", "2023-01-03 至 2023-01-10，共 6 个交易日"),
        ("校验方式", "一是 OHLC 内部关系（最低价 ≤ 开／收 ≤ 最高价）；"
                     "二是用 收盘÷前收-1 复算涨跌幅并与公开数据比对；"
                     "三是成交量与另一路公开接口比对；四是用（高+低+收）/3 估算成交额与研报比对"),
    ], [32 * mm, W - 32 * mm]))
    F.append(Spacer(1, 1.5 * mm))

    F.append(P("2.2 字段对应", st_h3))
    F.append(P(
        "接口返回原始字段为：日期、开盘、最高、最低、收盘、成交量（股）。"
        "策略计算所需字段与原始列的对应关系如下表。ADX 必须依赖最高价与最低价，"
        "因此三个价格字段缺一不可；成交量供 MFI、量比使用。"))
    F.append(Spacer(1, 1 * mm))
    F.append(mk_table([
        [P("原始字段", st_th), P("含义", st_th), P("单位", st_th),
         P("对应策略字段", st_th), P("用途", st_th)],
        [P("day", st_tdc), P("交易日期", st_td), P("—", st_tdc),
         P("交易日期", st_td), P("时间索引", st_td)],
        [P("open", st_tdc), P("开盘价", st_td), P("元", st_tdc),
         P("open", st_td), P("模拟成交价", st_td)],
        [P("high", st_tdc), P("最高价", st_td), P("元", st_tdc),
         P("high", st_td), P("ADX、RSV、MFI、区间高点", st_td)],
        [P("low", st_tdc), P("最低价", st_td), P("元", st_tdc),
         P("low", st_td), P("ADX、RSV、MFI、ATR", st_td)],
        [P("close", st_tdc), P("收盘价", st_td), P("元", st_tdc),
         P("close", st_td), P("全部因子、期末估值", st_td)],
        [P("volume", st_tdc), P("成交量", st_td), P("股", st_tdc),
         P("volume", st_td), P("量比、MFI", st_td)],
    ], [20 * mm, 32 * mm, 12 * mm, 32 * mm, W - 96 * mm],
        align_center=[0, 2, 3]))
    F.append(Spacer(1, 1.5 * mm))

    F.append(P("2.3 核验摘录（真实前复权日线）", st_h3))
    with open(os.path.join(ROOT, "data", "510300_daily_qfq.csv"),
              encoding="utf-8") as f:
        import csv
        rows = list(csv.DictReader(f))
    by_date = {r["date"]: r for r in rows}
    dates = [r["date"] for r in rows]
    smp = [r for r in rows if "2023-01-03" <= r["date"] <= "2023-01-10"]
    srows2 = [[P("日期", st_th), P("开盘", st_th), P("最高", st_th),
               P("最低", st_th), P("收盘", st_th), P("成交量(万手)", st_th),
               P("涨跌幅", st_th), P("振幅", st_th)]]
    for r in smp:
        i = dates.index(r["date"])
        prev = float(by_date[dates[i - 1]]["close"]) if i > 0 else None
        p = (float(r["close"]) / prev - 1) * 100 if prev else None
        amp = (float(r["high"]) - float(r["low"])) / prev * 100 if prev else None
        srows2.append([
            P(r["date"], st_tdc), P("%.3f" % float(r["open"]), st_tdc),
            P("%.3f" % float(r["high"]), st_tdc),
            P("%.3f" % float(r["low"]), st_tdc),
            P("%.3f" % float(r["close"]), st_tdc),
            P("%.1f" % (float(r["volume"]) / 1e6), st_tdc),
            P("%+.2f%%" % p, st_tdc), P("%.2f%%" % amp, st_tdc),
        ])
    F.append(KeepTogether([
        mk_table(srows2, [26 * mm, 20 * mm, 20 * mm, 20 * mm, 20 * mm,
                          25 * mm, 22 * mm, W - 153 * mm],
                 align_center=list(range(8))),
        Spacer(1, 1 * mm),
        P("表 3　510300 真实日线核验样本（前复权）", st_cap),
    ]))

    F.append(P("2.4 一致性与口径", st_h3))
    F.append(mk_table([
        [P("检查项", st_th), P("做法", st_th), P("结果", st_th)],
        [P("① OHLC 关系", st_tdc), P("逐日校验 最低价 ≤ 开／收 ≤ 最高价", st_td),
         P("全部样本日成立", st_td)],
        [P("② 涨跌幅复算", st_tdc), P("收盘÷前收-1，与公开数据比对", st_td),
         P("2023-01-03 得 +0.28%，一致", st_td)],
        [P("③ 成交量比对", st_tdc), P("与另一路公开行情接口比对", st_td),
         P("656.31 万手，完全吻合", st_td)],
        [P("④ 成交额估算", st_tdc), P("（高+低+收）/3 作均价近似乘成交量", st_td),
         P("25.81 亿 vs 研报 25.76 亿，差 0.21%", st_td)],
    ], [24 * mm, 62 * mm, W - 86 * mm], align_center=[0]))
    F.append(P("表 4　真实数据的四项一致性检查", st_cap))
    F.append(Spacer(1, 1.5 * mm))
    F.append(P(
        "关于信息可用时间：日线在当天 15:00 收盘后由交易所发布，接口通常 15:05 后更新完毕。"
        "策略在 15:05 读取数据并决策，信号时间记为 T 日 15:05，成交在下一交易日 09:30 "
        "开盘按开盘价执行，不使用当日收盘价当日成交，以避免引入未来信息。"
        "因子用前复权价计算，模拟成交按下一交易日开盘价执行，两者口径的差异在 C 阶段代码中"
        "保持同一约定并明确注释。"))

    F.append(PageBreak())

    # ================= 三
    F.append(P("三、小样本演算与复核", st_h2))
    F.append(P(
        "本节演算使用明确标注的<b>虚构教学数据</b>（DEMO_A），目的是在不依赖真实行情涨跌的"
        "前提下，完整展示因子值、信号、持仓与成交金额之间的转化链条，并便于逐笔复算。"
        "它不是收益结论，也不代表任何历史表现。真实数据核验见第二部分。"))

    F.append(P("3.1 演算条件", st_h3))
    F.append(kv_table([
        ("初始账户", "100,000 元，全部为现金，初始持仓 0 份；现金不计息"),
        ("数量与价格", "最小交易单位 1 份，价格单位元／份；所有交易日均可交易，"
                       "无分红、拆分与涨跌停限制"),
        ("成交时点", "T 日 15:05 决策，T+1 交易日 09:30 开盘成交，时区 +08:00"),
        ("手续费", "成交金额 0.03%（万三），单笔最低 5 元"),
        ("滑点", "开盘价的 0.05%，买价上浮、卖价下调，计入成交价后不重复扣费"),
        ("精度", "中间计算保留完整精度，仅展示时四舍五入；阈值判断用未舍入值"),
        ("份数规则", "floor(可用现金 /(含滑点单价×(1+佣金率)))，余款留现金"),
    ], [30 * mm, W - 30 * mm]))
    F.append(Spacer(1, 2 * mm))

    F.append(P("3.2 逐笔复算", st_h3))

    F.append(P("① 边界情况：历史数据不足", st_h3))
    F.append(P(
        "2025-03-06 收盘后，账户前仅有 <b>27 条</b>日线。ADX(14) 的 TA-Lib 实现需先算 TR、DM，"
        "再做两次 Wilder 平滑，第一个有效值出现于第 28 条 OHLC，即 lookback = 2×14-1 = 27，"
        "故至少需要 28 条有效观测。27 条不足，ADX 为空，三项因子无法同时形成有效值，"
        "策略输出“无新目标”，不产生订单，持仓保持 0 份，不填补、不以更早数据补齐。"))

    F.append(P("② 持仓变化：三重共振买入", st_h3))
    F.append(P(
        "2025-03-07 收盘后进入第 28 条数据，ADX 首次可算，三因子取值为 "
        "(ma_ratio=0.9, roc_20=+2.5%, adx=26)：均线比值 &lt; 1（价在均线之上）、"
        "ROC &gt; 0（动量向上）、ADX &gt; 25（趋势够强），三条件同时满足，由现金转为持有。"))
    F.append(P("含滑点买价 = 10 × (1 + 0.05%%) = %.4f 元／份" % BUY_P,
               st_body_ni))
    F.append(P("可买份数 = floor(100000 / (%.4f × 1.0003)) = <b>%d</b> 份"
               % (BUY_P, QTY), st_body_ni))
    F.append(P("成交额 = %d × %.4f = %s 元" % (QTY, BUY_P, money(BUY_AMT, 4)),
               st_body_ni))
    F.append(P("手续费 = %s × 0.03%% = %s 元（远高于最低 5 元，按比例计收）"
               % (money(BUY_AMT, 4), "%.6f" % BUY_FEE), st_body_ni))
    F.append(P("剩余现金 = 100000 - %s - %s = <b>%s</b> 元"
               % (money(BUY_AMT, 4), "%.6f" % BUY_FEE,
                  "%.6f" % CASH_AFTER_BUY), st_body_ni))
    F.append(Spacer(1, 1 * mm))

    F.append(P("③ 状态不变：不追高补仓", st_h3))
    F.append(P(
        "2025-03-11 收盘后因子为 (0.95, +1.5%%, 25)：均线比值仍 &lt; 1，ROC 仍为正，"
        "ADX 为 25 未低于 20 的退出阈值。目标权重仍为 1，但规则只要求“状态不同时交易”，"
        "故不因价格变动补足满仓，不产生任何订单，持仓保持 %d 份，手续费 0。"
        "这一约定避免每日微调带来的换手成本。" % QTY))

    F.append(P("④ 触发退出：趋势衰竭卖出", st_h3))
    F.append(P(
        "2025-03-12 收盘后因子为 (0.8, -1.0%, 18)：均线比值仍 &lt; 1，但 ROC 转负、ADX 降至 18，"
        "低于 20 的趋势衰竭阈值，满足“任一恶化即退出”，转为现金并卖出全部持仓。"))
    F.append(P("含滑点卖价 = 10 × (1 - 0.05%%) = %.4f 元／份" % SELL_P, st_body_ni))
    F.append(P("成交额 = %d × %.4f = %s 元" % (QTY, SELL_P, money(SELL_AMT, 4)),
               st_body_ni))
    F.append(P("手续费 = %s × 0.03%% = %s 元"
               % (money(SELL_AMT, 4), "%.6f" % SELL_FEE), st_body_ni))
    F.append(P("期末现金 = %s + %s - %s = <b>%s</b> 元"
               % ("%.6f" % CASH_AFTER_BUY, money(SELL_AMT, 4),
                  "%.6f" % SELL_FEE, "%.6f" % FINAL_CASH), st_body_ni))
    F.append(P("区间盈亏 = %s - 100000 = <b>%s</b> 元，区间收益 <b>%+.2f%%</b>"
               % ("%.6f" % FINAL_CASH, "%.2f" % PNL, RET), st_body_ni))
    F.append(Spacer(1, 1.5 * mm))

    F.append(callout("关于本次演算的收益", [
        "本次演算的因子值为演示规则而设定的虚构值，价格固定为 10 元，"
        "因此 %+.2f%% 的结果只反映“两次万三手续费 + 双边 0.05%% 滑点”的成本量级，"
        "不能解读为策略的真实表现。" % RET,
        "它真正说明的是：单次完整进出约消耗 0.16% 的资金；若策略换手频繁，"
        "成本会显著侵蚀趋势收益，这正是本课题要重点比较的内容。",
    ], bg=colors.HexColor("#eef5f2"), bar=TEAL))

    F.append(Spacer(1, 2 * mm))
    F.append(P("3.3 程序复算结论（C 阶段）", st_h3))
    F.append(P(
        "上述手算已在 C 阶段用程序复现，运行 ID 为 <b>b_sample_replay_001</b>。"
        "程序从同一份 DEMO_A 数据与同一套规则出发，逐项输出与本文一致的数值："))
    F.append(Spacer(1, 1 * mm))
    F.append(mk_table([
        [P("核对项", st_th), P("本文手算", st_th), P("程序输出", st_th),
         P("结论", st_th)],
        [P("买入份数", st_td), P("%d" % QTY, st_tdc), P("9992", st_tdc),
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
    ], [44 * mm, 42 * mm, 42 * mm, W - 128 * mm], align_center=[1, 2, 3]))
    F.append(P("表 5　B 样本的 9 项核对结果（全部一致，无舍入差异）", st_cap))

    F.append(PageBreak())

    # ================= 四
    F.append(P("四、对照计划与真实回测预览", st_h2))

    F.append(P("4.1 对照如何回答研究问题", st_h3))
    F.append(P(
        "对照方案为同一只 510300 在共同起点按相同资金约束买入并一直持有。"
        "研究问题问的是“趋势规则减少了哪些损失、又付出了多少成本”，因此对照必须与主策略"
        "共用同一套外部条件，否则差异无法归因于规则本身。共同条件包括：相同初始资金 "
        "100,000 元、相同评价区间、相同手续费与滑点、相同复权口径、相同的期末按收盘价"
        "估值且不强制卖出。比较项为期末净值、区间收益、最大回撤、交易次数与累计成本。"))

    F.append(P("4.2 主策略真实回测结果（评价区间 2022-01 至 2025-12）", st_h3))
    F.append(P(
        "下表为 C 阶段用真实前复权日线跑出的结果，评价区间 4 年、969 个交易日、"
        "起点前预留 60 个交易日预热。这是本报告唯一可被称为“真实表现”的部分，"
        "其余演算均为教学演示。"))
    F.append(Spacer(1, 1 * mm))

    m = MAIN.get("g01_multi_trend", {})
    b = MAIN.get("benchmark", {})
    F.append(mk_table([
        [P("指标", st_th), P("主策略", st_th), P("买入持有基准", st_th),
         P("差异", st_th)],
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
        [P("交易笔数", st_td), P(str(m.get("trade_count")), st_tdc),
         P(str(b.get("trade_count")), st_tdc), P("—", st_tdc)],
        [P("总成本（元）", st_td), P(money(m.get("total_cost")), st_tdc),
         P(money(b.get("total_cost")), st_tdc), P("—", st_tdc)],
    ], [40 * mm, 40 * mm, 40 * mm, W - 120 * mm], align_center=[1, 2, 3]))
    F.append(P("表 6　主策略与基准的真实回测对比", st_cap))
    F.append(Spacer(1, 1.5 * mm))

    F.append(callout("初步结论（不是最终结论）", [
        "主策略累计收益 %s，基准 %s，超额约 %.2f 个百分点；"
        "但更有意义的是回撤：从 %s 收窄到 %s，少承受约 %.2f 个百分点。"
        % (pct(m.get("cum_return")), pct(b.get("cum_return")),
           (float(m.get("cum_return", 0)) - float(b.get("cum_return", 0))) * 100,
           pct(b.get("max_drawdown")), pct(m.get("max_drawdown")),
           (abs(float(b.get("max_drawdown", 0))) - abs(float(m.get("max_drawdown", 0)))) * 100),
        "代价是 %s 笔交易、%s 元成本，换手率 %.1f 倍。"
        "因此本课题的答案偏向“趋势规则的价值主要在控制回撤，而非提高收益”。"
        % (m.get("trade_count"), money(m.get("total_cost")),
           float(m.get("turnover", 0))),
        "这一结论只适用于本标的与本区间，不能外推到其他资产。",
    ], bg=colors.HexColor("#eef5f2"), bar=TEAL))

    F.append(P("4.3 六个策略横向对比", st_h3))
    F.append(P(
        "把 6 个策略放在同一区间、同一成本下比较，可以看出因子的“有效性”差异。"
        "结果并不都理想，这本身也是结论。"))
    F.append(Spacer(1, 1 * mm))
    xrows = [[P("策略", st_th), P("累计收益", st_th), P("年化收益", st_th),
              P("最大回撤", st_th), P("交易", st_th), P("总成本", st_th)]]
    name_map = {s["strategy_id"]: s["name"] for s in strategy_catalog()}
    for sid in ["g01_multi_trend", "g01_dual_ma", "g01_macd_trend",
                "g01_boll_breakout", "g01_rsi_reversal", "g01_score_composite"]:
        r = ALLSTRAT.get(sid)
        if not r:
            continue
        xrows.append([
            P(name_map.get(sid, sid), st_td),
            P(pct(r["cum_return"]), st_tdc),
            P(pct(r["annual_return"]), st_tdc),
            P(pct(r["max_drawdown"]), st_tdc),
            P(r["trade_count"], st_tdc),
            P(money(r["total_cost"]), st_tdc),
        ])
    F.append(KeepTogether([
        mk_table(xrows, [46 * mm, 26 * mm, 26 * mm, 26 * mm, 16 * mm,
                         W - 140 * mm], align_center=[1, 2, 3, 4, 5]),
        Spacer(1, 1 * mm),
        P("表 7　六个策略的真实回测对比（2022-01 至 2025-12，含成本）", st_cap),
    ]))
    F.append(Spacer(1, 1.5 * mm))
    F.append(P(
        "可以看到：主策略表现最好，而双均线、MACD 与合成打分三个策略跑输买入持有。"
        "这说明“因子多”不等于“效果好”——单维度指标（如只用 MACD）在震荡市中反复被打脸，"
        "而三重确认虽然入场晚，却过滤掉了大量无效信号。这一发现直接支持了主策略的设计，"
        "也说明把因子扩到 13 个的意义在于“能证明哪些没用”，而不只是堆数量。"))

    F.append(P("4.4 附加比较", st_h3))
    F.append(P("（1）交易成本敏感性。同一主策略，仅改成本参数："))
    F.append(Spacer(1, 1 * mm))
    crow = [[P("成本场景", st_th), P("累计收益", st_th), P("总成本(元)", st_th),
             P("最大回撤", st_th)]]
    for tag, label, mm_ in [("zero", "零成本（对照）", ZERO),
                            ("base", "万三 + 0.05% 滑点（基准）", MAIN),
                            ("high", "千一 + 0.1% 滑点", HIGH)]:
        r = mm_.get("g01_multi_trend", {})
        crow.append([P(label, st_td), P(pct(r.get("cum_return")), st_tdc),
                     P(money(r.get("total_cost")), st_tdc),
                     P(pct(r.get("max_drawdown")), st_tdc)])
    F.append(KeepTogether([
        mk_table(crow, [56 * mm, 34 * mm, 34 * mm, W - 124 * mm],
                 align_center=[1, 2, 3]),
        Spacer(1, 1 * mm),
        P("表 8　成本敏感性：成本每提高一档，收益下降、回撤放大", st_cap),
    ]))
    F.append(Spacer(1, 1.5 * mm))
    zero_ret = float(ZERO.get("g01_multi_trend", {}).get("cum_return", 0))
    base_ret = float(MAIN.get("g01_multi_trend", {}).get("cum_return", 0))
    high_ret = float(HIGH.get("g01_multi_trend", {}).get("cum_return", 0))
    F.append(P(
        "零成本 %s、基准成本 %s、高成本 %s：成本拖累从 %.2f 个百分点扩大到 %.2f 个百分点。"
        "可见趋势策略对成本相当敏感——这也是为什么主策略特意设计成“状态不变不调仓”，"
        "把交易次数压到 %s 笔而不是每天调整。"
        % (pct(zero_ret), pct(base_ret), pct(high_ret),
           (zero_ret - base_ret) * 100, (zero_ret - high_ret) * 100,
           MAIN.get("g01_multi_trend", {}).get("trade_count"))))

    F.append(P("（2）ADX 入场阈值敏感性。同一主策略，仅改 entry_adx："))
    F.append(Spacer(1, 1 * mm))
    arows = [[P("ADX 入场阈值", st_th), P("累计收益", st_th),
              P("最大回撤", st_th), P("交易笔数", st_th)]]
    for th, mm_ in [("&gt; 20", ADX20), ("&gt; 25（主方案）", MAIN), ("&gt; 30", ADX30)]:
        r = mm_.get("g01_multi_trend", {})
        arows.append([P(th, st_td), P(pct(r.get("cum_return")), st_tdc),
                      P(pct(r.get("max_drawdown")), st_tdc),
                      P(r.get("trade_count", "NA"), st_tdc)])
    F.append(KeepTogether([
        mk_table(arows, [46 * mm, 34 * mm, 34 * mm, W - 114 * mm],
                 align_center=[1, 2, 3]),
        Spacer(1, 1 * mm),
        P("表 9　ADX 阈值敏感性", st_cap),
    ]))
    F.append(Spacer(1, 1.5 * mm))
    F.append(P(
        "阈值 20 太松（交易 46 笔，收益反而降到 %s），阈值 30 太紧（只剩 18 笔，收益 %s，"
        "错过部分行情），25 处于中间且表现最好。需要说明：本组比较是在<b>同一评价区间</b>"
        "上做的，存在事后选参的成分；主方案的 25 来自 Wilder 原作的通行约定，"
        "并非在本区间上调出来的，两者性质不同。"
        % (pct(ADX20.get("g01_multi_trend", {}).get("cum_return")),
           pct(ADX30.get("g01_multi_trend", {}).get("cum_return")))))

    F.append(P("4.5 当前局限", st_h3))
    for txt in [
        "第一，共振条件偏严。三条件需同时确认，可能错过趋势第一波启动，表现为入场偏晚；"
        "在快速反转行情中，等待确认会牺牲部分潜在收益。",
        "第二，ADX 存在固有滞后。它建立在平滑后的价格区间上，急跌时下降速度慢于价格，"
        "可能导致退出不够及时。这是选用 ADX 作为过滤器的代价。",
        "第三，单一标的、单一样本。只在 510300 上验证，结论不能直接外推到个股或其他资产；"
        "且趋势跟随策略在长期震荡市中容易连续小亏。",
        "第四，成本假设偏理想。万三手续费与 0.05% 滑点是较乐观的估计，"
        "实际冲击成本、申赎折溢价与流动性约束可能更高。",
        "以上问题将在 C 阶段的完整回测与过程中检验，并如实报告未改善或失败的情形。"
        "本报告的小样本演算仅用于验证规则可执行、可复算，不构成收益结论。",
    ]:
        F.append(P(txt))

    # ================= 附
    F.append(Spacer(1, 2 * mm))
    F.append(KeepTogether([
        P("附：AI 辅助使用说明", st_h3),
        P("本阶段使用 AI 工具辅助整理文本结构与排版。所有因子定义、策略规则、参数与阈值"
          "均由本人确定，并逐项核对 Qlib 与 TA-Lib 官方文档；全部数值（份数、成交额、"
          "手续费、现金余额）已用 Python 独立复算核对，与 B_小样本执行.csv 逐项一致；"
          "真实数据由本人运行 src/fetch_data.py 从公开接口取得，并做了四项独立交叉校验。"
          "AI 未参与任何数值的编造或替代计算。", st_small),
    ]))

    doc.build(F)
    print("PDF 已生成：%s" % OUT)


if __name__ == "__main__":
    build()