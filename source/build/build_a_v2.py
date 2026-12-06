# -*- coding: utf-8 -*-
"""生成 A_因子搜集.xlsx（v2，13 个因子）。

修复项：
1. 删除三张表首行的 Column1/Column2... 占位行，表头回到第 1 行
2. 补回「选题说明」缺失的「选题区别」项（恢复指南要求的 10 项）
3. 因子清单从 3 个扩到 13 个，22 列全填
4. ADX 最少历史数据修正为 28 条
"""

import os
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "A_因子搜集.xlsx")

NAVY = "123E50"
TEAL = "116B68"
SOFT = "EEF5F2"
LINE = "D9E3DF"

FACTOR_HEADERS = [
    "因子编号", "因子名称", "因子类别", "适用对象与计算范围", "因子含义",
    "计算公式或步骤", "所需数据", "输入数据频率", "因子计算频率", "计算参数",
    "最少历史数据要求", "输出名称、形式与单位", "方向假设", "数据口径",
    "缺失值处理", "异常值处理", "标准化处理", "中性化处理",
    "数据可用时间与滞后要求", "定义来源", "候选数据来源", "使用限制",
]

# 13 个因子的完整定义（22 列）
FACTORS = [
    {
        "id": "G01_ma_ratio", "name": "均线比值（Qlib MA 特征）", "cat": "趋势与动量",
        "meaning": "最近 d 个交易日平均收盘价除以当日收盘价。小于 1 表示当日收盘价高于窗口均价，大于 1 表示低于窗口均价，用于观察价格相对近期均价的位置。",
        "formula": "Mean(close,d)/close。Mean 为最近 d 个交易日收盘价的简单平均，close 为当日收盘价，d 为窗口长度且包含计算当日。",
        "data": "资产代码、交易日期、收盘价 close；价格单位元。",
        "param": "d｜窗口长度（含计算当日）｜20｜20｜交易日",
        "minhist": "完整窗口约定：包括计算当日在内最近 20 个交易日均有有效正收盘价，共 20 条。",
        "output": "均线比值：每只资产每个计算时点一个数值，无单位。",
        "missing": "最近 20 个交易日有缺失或不足窗口时不计算，不用更早日期补足，不填补。",
        "outlier": "收盘价非数字、无穷值或不大于 0 时视为无效，该窗口不计算。",
        "source": "Qlib 官方 loader.py，Alpha158DL.get_feature_config 的 MA 分支：Mean($close,d)/$close；https://github.com/microsoft/qlib/blob/main/qlib/contrib/data/loader.py；核对日期 2026-11-24。",
        "limit": "窗口长度与复权口径影响数值；停牌或缺失可能导致无法计算；尚未验证收益效果。",
    },
    {
        "id": "G01_ema_ratio", "name": "指数均线比值（TA-Lib EMA）", "cat": "趋势与动量",
        "meaning": "最近 d 个交易日的指数加权平均收盘价除以当日收盘价。与简单均线比值含义相同，但对近期价格赋予更高权重，响应更快，用于观察短期价格相对趋势重心的位置。",
        "formula": "EMA(close,d)/close。EMA 递推：EMA_t = α·close_t + (1−α)·EMA_{t−1}，α = 2/(d+1)；首个 EMA 取前 d 项简单平均作种子（TA-Lib 实现），其后逐条递推。",
        "data": "资产代码、交易日期、收盘价 close；价格单位元。",
        "param": "d｜指数平滑窗口（含计算当日）｜20｜20｜交易日",
        "minhist": "需前 d 项数据确定种子，故至少 20 条有效收盘价才出现首个 EMA，第 20 条起输出比值。",
        "output": "指数均线比值：每只资产每个计算时点一个数值，无单位。",
        "missing": "若前 20 条中存在缺失，则该点不计算；不用更早日期补足，不填补。",
        "outlier": "收盘价非数字、无穷值或不大于 0 时视为无效，该窗口不计算。",
        "source": "TA-Lib 官方 EMA 文档 https://ta-lib.org/functions/ema；比值形式沿用 Qlib MA 的无量纲化约定（除以当日收盘价）；核对日期 2026-11-24。",
        "limit": "EMA 初值依赖种子区间，前若干值存在不稳定期；与简单均线的差异随窗口减小而放大。",
    },
    {
        "id": "G01_macd_hist", "name": "MACD 柱（TA-Lib MACD）", "cat": "趋势与动量",
        "meaning": "快慢指数均线之差再减去其信号线，衡量动量加速度的方向与强度。柱由负转正表示动量转强，由正转负表示动量转弱。",
        "formula": "MACD = EMA(close,12) − EMA(close,26)；Signal = EMA(MACD,9)；Hist = MACD − Signal。本课题采用输出项 macdhist。",
        "data": "资产代码、交易日期、收盘价 close；价格单位元。",
        "param": "fast｜快线周期｜12｜12｜交易日；slow｜慢线周期｜26｜26｜交易日；signal｜信号线周期｜9｜9｜交易日",
        "minhist": "需 slow+signal−1 = 34 条有效收盘价。前 26 条形成首个 MACD 值，再需 9 个 MACD 值形成信号线，故第 34 条起输出首个柱值。",
        "output": "MACD 柱（macdhist）：每只资产每个计算时点一个数值，单位元，带量纲。",
        "missing": "窗口内存在缺失导致 EMA 中断时，该点不计算，不填补。",
        "outlier": "收盘价非数字、无穷值或不大于 0 时视为无效，该点不计算。",
        "source": "TA-Lib 官方 MACD 文档 https://ta-lib.org/functions/macd，输出项 outMACDHist；lookback 依据 TA_MACD_Lookback = slow+signal−2（索引），对应 34 条数据；核对日期 2026-11-24。",
        "limit": "多输出指标，须明确采用 macdhist 而非 macd／macdsignal；柱值带价格量纲，不同价位资产间不可直接比较。",
    },
    {
        "id": "G01_max_ratio", "name": "区间高点比值（Qlib MAX）", "cat": "趋势与动量",
        "meaning": "过去 d 日最高价的最大值除以当日收盘价，刻画当前价距离区间高点的位置。比值越小说明越接近区间高点；显著大于 1 说明离前高较远。",
        "formula": "Max(high,d)/close。Max 为最近 d 个交易日最高价的最大值，close 为当日收盘价。",
        "data": "资产代码、交易日期、最高价 high、收盘价 close；价格单位元。",
        "param": "d｜回溯窗口（含计算当日）｜20｜20｜交易日",
        "minhist": "需最近 20 个交易日的最高价与当日收盘价，共 20 条有效 OHLC。",
        "output": "区间高点比值：每只资产每个计算时点一个数值，无单位。",
        "missing": "窗口内最高价或收盘价缺失时不计算，不填补。",
        "outlier": "最高价非正、high 小于 low、非数字或无穷值时视为无效，该窗口不计算。",
        "source": "Qlib 官方 loader.py，Alpha158DL.get_feature_config 的 MAX 分支：Max($high,d)/$close；核对日期 2026-11-24。",
        "limit": "使用最高价而非收盘价，对日内冲高回落敏感；复权口径影响区间高点数值。",
    },
    {
        "id": "G01_roc_20", "name": "20 日价格动量（TA-Lib ROC）", "cat": "趋势与动量",
        "meaning": "当前收盘价相对 d 个交易日前收盘价的变化百分比。正值表示上涨、负值表示下跌，绝对值越大表示动量越强。",
        "formula": "ROC=(close_t/close_{t−d}−1)×100。close_t 为当日收盘价，close_{t−d} 为 d 个交易日前收盘价。",
        "data": "资产代码、交易日期、收盘价 close；价格单位元。",
        "param": "timeperiod｜回溯周期｜20｜20｜交易日",
        "minhist": "需当日及 20 个交易日前的收盘价，共 21 条有效观测。",
        "output": "ROC20：每只资产每个计算时点一个百分比数值，单位 %。",
        "missing": "当前或 20 日前收盘价缺失、窗口不足时不计算，不填补。",
        "outlier": "非数字、无穷值或价格不大于 0 时无效，该点不计算。",
        "source": "TA-Lib 官方 ROC 文档 https://ta-lib.org/functions/roc，公式 ((price/prevPrice)−1)*100；核对日期 2026-11-24。注意 Qlib 的 ROC 为 Ref($close,d)/$close 的倒数形式，方向相反，本表明确采用 TA-Lib 定义。",
        "limit": "对除权除息与复权口径敏感；短窗口噪声较大。",
    },
    {
        "id": "G01_rsi_14", "name": "相对强弱指标（TA-Lib RSI）", "cat": "趋势与动量",
        "meaning": "以平均涨幅与平均跌幅之比衡量买卖力量强弱，取值 0—100。高于 70 通常视为超买，低于 30 视为超卖。",
        "formula": "U_t = max(X_t−X_{t−1}, 0)，D_t = max(X_{t−1}−X_t, 0)。首个值（t=n）取 U、D 的 n 期简单平均；其后按 Wilder 递推 Ubar_t = ((n−1)·Ubar_{t−1}+U_t)/n。RS = Ubar/Dbar，RSI = 100 − 100/(1+RS)。",
        "data": "资产代码、交易日期、收盘价 close。",
        "param": "n｜平滑周期｜14｜14｜交易日",
        "minhist": "计算 14 个涨跌幅需要 15 条收盘价，故首个 RSI 出现在第 15 条。",
        "output": "RSI14：每只资产每个计算时点一个数值，范围 0—100，无单位。",
        "missing": "涨跌幅序列中断或窗口不足时不计算；不填补。",
        "outlier": "非数字、无穷值或价格不大于 0 时无效。全部不变时按 TA-Lib 约定返回中性值 50；只涨返回 100，只跌返回 0。",
        "source": "TA-Lib 官方 RSI 文档 https://ta-lib.org/functions/rsi；核对日期 2026-11-24。",
        "limit": "存在不稳定初值；持续单边行情下易长期钝化于 0 或 100，阈值信号失效。",
    },
    {
        "id": "G01_rsv_20", "name": "随机指标未成熟值（Qlib RSV）", "cat": "趋势与动量",
        "meaning": "收盘价在最近 d 日最高价与最低价所构成区间中的相对位置，取值约 0—1。接近 1 表示收在区间上沿，接近 0 表示收在下沿。",
        "formula": "(close − Min(low,d)) / (Max(high,d) − Min(low,d) + 1e−12)。分母加极小值防止一字板造成零区间。",
        "data": "资产代码、交易日期、最高价 high、最低价 low、收盘价 close。",
        "param": "d｜回溯窗口（含计算当日）｜20｜20｜交易日",
        "minhist": "需最近 20 个交易日的最高价、最低价与当日收盘价，共 20 条有效 OHLC。",
        "output": "RSV20：每只资产每个计算时点一个数值，范围 0—1，无单位。",
        "missing": "任一必要字段缺失或窗口不足时不计算，不填补。",
        "outlier": "非数字、无穷值、价格不大于 0 或 high 小于 low 时无效，该窗口不计算。",
        "source": "Qlib 官方 loader.py，Alpha158DL.get_feature_config 的 RSV 分支；核对日期 2026-11-24。",
        "limit": "该分支不除以收盘价，但公式本身已比值化；区间为零（一字板）时依赖极小值保护，数值不稳定。",
    },
    {
        "id": "G01_adx_14", "name": "平均趋向指数 ADX（TA-Lib ADX）", "cat": "趋势与动量",
        "meaning": "衡量趋势强度而非方向。ADX 越高通常表示趋势越强，低值表示趋势较弱或震荡；不直接给出涨跌方向。",
        "formula": "计算 TR、+DM、−DM 并做 Wilder 平滑得到 +DI 与 −DI；DX = 100×|+DI−(−DI)|/(+DI+(−DI))；ADX 为 DX 的 n 期 Wilder 平滑。具体按 TA-Lib 实现。",
        "data": "资产代码、交易日期、最高价 high、最低价 low、收盘价 close。",
        "param": "n｜平滑周期｜14｜14｜交易日",
        "minhist": "需 2n = 28 条有效 OHLC。TR 从第 2 条起有效，经 n 期平滑得首个 +DI，再经 n 期平滑 DX 得首个 ADX，故第 28 条起输出。",
        "output": "ADX14：每只资产每个计算时点一个数值，范围 0—100，无单位。",
        "missing": "任一必要 OHLC 缺失或不足窗口时不计算，不填补。",
        "outlier": "非数字、无穷值、价格不大于 0 或 high 小于 low 时无效，该点不计算。",
        "source": "TA-Lib 官方 ADX 文档 https://ta-lib.org/functions/adx；lookback = 2×period−1（索引 27），对应需 28 条数据；核对日期 2026-11-24。",
        "limit": "存在滞后与平滑初值问题；不同库对初值处理不同，前若干值可能差异较大。",
    },
    {
        "id": "G01_atr_14", "name": "平均真实波幅（TA-Lib ATR）", "cat": "波动与相关性",
        "meaning": "真实波幅的 Wilder 平滑均值，衡量价格波动幅度而不含方向。数值越大表示波动越剧烈，可用于设定止损距离或过滤低波动区间。",
        "formula": "TR_t = max(high−low, |prevClose−high|, |prevClose−low|)；首个 ATR 取前 n 个 TR 的简单平均；其后 ATR_t = (ATR_{t−1}·(n−1)+TR_t)/n。",
        "data": "资产代码、交易日期、最高价 high、最低价 low、收盘价 close。",
        "param": "n｜平滑周期｜14｜14｜交易日",
        "minhist": "首个 TR 需前一日收盘价，故 TR 自第 2 条起；再取 14 个 TR 的均值，首个 ATR 出现在第 15 条。",
        "output": "ATR14：每只资产每个计算时点一个数值，单位元，带量纲。",
        "missing": "所需 OHLC 缺失时该点不计算，不填补。",
        "outlier": "非数字、无穷值、价格不大于 0 或 high 小于 low 时无效。",
        "source": "TA-Lib 官方 ATR 文档 https://ta-lib.org/functions/atr；核对日期 2026-11-24。",
        "limit": "带价格量纲，跨资产不可直接比较，需除以价格做归一化；跳空缺口会显著放大 TR。",
    },
    {
        "id": "G01_bb_width", "name": "布林带带宽（TA-Lib BBANDS 派生）", "cat": "波动与相关性",
        "meaning": "布林带上轨与下轨之差除以中轨，衡量波动率的相对水平。带宽收窄称为挤压，常预示波动率将放大；带宽过宽说明波动剧烈。",
        "formula": "middle = SMA(close,20)；σ = STDDEV(close,20)；upper = middle + 2σ；lower = middle − 2σ；BBW = (upper − lower)/middle。STDDEV 采用样本标准差（n−1 分母）。",
        "data": "资产代码、交易日期、收盘价 close。",
        "param": "period｜均线与标准差窗口｜20｜20｜交易日；nbdevup｜上轨倍数｜2.0｜2.0｜倍；nbdevdn｜下轨倍数｜2.0｜2.0｜倍；matype｜均线类型｜SMA｜SMA｜—",
        "minhist": "需 20 条有效收盘价，且标准差至少需 2 个样本，故第 20 条起输出。",
        "output": "布林带带宽（BBW）：每只资产每个计算时点一个数值，无单位。",
        "missing": "窗口内存在缺失时不计算，不填补。",
        "outlier": "收盘价非数字、无穷值或不大于 0 时无效；中轨为 0 时不计算。",
        "source": "TA-Lib 官方 BBANDS 文档 https://ta-lib.org/functions/bbands；带宽由三个输出 upper/middle/lower 派生，属本课题自行组合定义；核对日期 2026-11-24。",
        "limit": "为三输出指标的派生量，需说明派生方式；带宽对价格水平不敏感，但对窗口长度敏感。",
    },
    {
        "id": "G01_vma_ratio", "name": "量比（Qlib VMA）", "cat": "流动性",
        "meaning": "最近 d 日平均成交量除以当日成交量。小于 1 表示当日量能高于近期均量，大于 1 表示缩量。",
        "formula": "Mean(volume,d)/(volume+1e−12)。Mean 为最近 d 个交易日成交量的简单平均，分母加极小值防止除零。",
        "data": "资产代码、交易日期、成交量 volume；单位股。",
        "param": "d｜窗口长度（含计算当日）｜20｜20｜交易日",
        "minhist": "需最近 20 个交易日的成交量，共 20 条有效记录。",
        "output": "量比：每只资产每个计算时点一个数值，无单位。",
        "missing": "窗口内成交量缺失或不足时不计算，不填补。",
        "outlier": "成交量为负、非数字或无穷值时无效；成交量为 0 时依赖极小值保护。",
        "source": "Qlib 官方 loader.py，Alpha158DL.get_feature_config 的 VMA 分支：Mean($volume,d)/($volume+1e-12)；核对日期 2026-11-24。",
        "limit": "ETF 成交量受申赎与做市影响，量比含义与个股不同；停牌日成交量异常会扭曲均量。",
    },
    {
        "id": "G01_mfi_14", "name": "资金流量指标（TA-Lib MFI）", "cat": "流动性",
        "meaning": "带成交量加权的动量振荡指标，取值 0—100，可视为 RSI 的量能版本。高于 80 视为超买，低于 20 视为超卖。",
        "formula": "TP = (high+low+close)/3；MF = TP×volume。TP 高于前一日记为正流量，低于记为负流量，相等则不计。MFI = 100×正流量之和/(正流量之和+负流量之和)，窗口 n。",
        "data": "资产代码、交易日期、最高价 high、最低价 low、收盘价 close、成交量 volume。",
        "param": "n｜求和窗口｜14｜14｜交易日",
        "minhist": "需 14 个 TP 比较，故共需 15 条有效 OHLCV，首个 MFI 出现在第 15 条。",
        "output": "MFI14：每只资产每个计算时点一个数值，范围 0—100，无单位。",
        "missing": "任一必要字段缺失时不计算，不填补。",
        "outlier": "非数字、无穷值、价格不大于 0 或成交量为负时无效；窗口内无任何资金流（0/0）时按 TA-Lib 约定返回 0。",
        "source": "TA-Lib 官方 MFI 文档 https://ta-lib.org/functions/mfi；核对日期 2026-11-24。",
        "limit": "结果与成交量单位无关但依赖量价同步；ETF 申赎造成的异常放量可能误导。",
    },
    {
        "id": "G01_cntp_20", "name": "上涨天数占比（Qlib CNTP）", "cat": "趋势与动量",
        "meaning": "过去 d 个交易日中收盘价高于前一日的天数占比，取值 0—1。反映上涨的持续性，越高说明上涨日越密集。",
        "formula": "Mean(close_t > close_{t−1}, d)。布尔序列按 1/0 参与平均，即上涨日计数除以 d。",
        "data": "资产代码、交易日期、收盘价 close。",
        "param": "d｜统计窗口｜20｜20｜交易日",
        "minhist": "需 d 个涨跌标记，每个标记又依赖前一日收盘价，故共需 21 条有效收盘价，比多数因子多 1 条。",
        "output": "上涨天数占比：每只资产每个计算时点一个数值，范围 0—1，无单位。",
        "missing": "窗口内存在缺失时不计算，不填补。",
        "outlier": "收盘价非数字、无穷值或不大于 0 时无效。",
        "source": "Qlib 官方 loader.py，Alpha158DL.get_feature_config 的 CNTP 分支：Mean($close>Ref($close,1),d)；核对日期 2026-11-24。",
        "limit": "只统计涨跌方向、不含幅度，暴涨暴跌与微涨微跌被同等计入；窗口小则噪声大。",
    },
]

COMMON = {
    "scope": "对每只资产分别计算；候选对象为沪深300 ETF 510300；本课题为单标的择时，不做横截面排名。",
    "in_freq": "日频",
    "calc_freq": "每个交易日收盘数据发布后计算一次（本次约定）",
    "direction": "本课题不预设未来收益方向；仅按题目在择时规则中约定因子数值与持有状态的对应关系。",
    "caliber": "采用前复权价格，消除分红、拆分造成的价格跳变；因子计算与信号判断使用前复权价，模拟成交使用下一交易日开盘价。",
    "std": "本课题为单标的时序择时，不做横截面标准化，留空。",
    "neutral": "单标的、单资产，无横截面中性化需求，留空。",
    "timing": "当日收盘且数据源发布完整日线后（15:05）可用；T 日出信号，T+1 交易日 09:30 开盘成交，不使用当日收盘价当日成交。",
    "datasrc": "拟尝试 AKShare 官方 fund_etf_hist_em 接口；本课题已用公开日K接口实际取得 510300 前复权日线 1400 条（2021-02-09 至 2026-11-23）。",
}

TOPIC_ROWS = [
    ("提交单元编号", "G01"),
    ("成员姓名", "何德标（单人）"),
    ("因子表版本", "v2"),
    ("主题大类", "T02 择时"),
    ("主题小类", "T02.01 趋势跟随"),
    ("研究问题",
     "在沪深300 ETF（510300）上，用趋势、动量、波动、量能、位置五类共 13 个公开因子构造多种择时规则，"
     "比较它们相对买入并持有的收益、回撤与交易成本差异；重点回答"
     "“多因子确认能否在控制成本的前提下降低回撤”，并识别哪一类因子对趋势判断贡献最大。"),
    ("研究对象",
     "候选真实对象为沪深300 ETF 510300。A 阶段用虚构资产 DEMO_A 演示公式；"
     "B、C 阶段使用 510300 的真实前复权日线，覆盖 2021-02-09 至 2026-11-23 共 1400 个交易日。"),
    ("对照方案",
     "与同一资产买入并持有比较：相同初始资金、相同评价区间、相同手续费与滑点、"
     "相同期末按收盘价估值且不强制卖出。"),
    ("数据计划",
     "日频 OHLCV（开、高、低、收、量），前复权口径。评价区间 2022-01 至 2025-12，"
     "并在评价起点前额外预留 60 个交易日用于因子预热（最长 lookback 为 MACD 的 34 条）。"),
    ("选题区别",
     "与单一均线趋势策略不同：本课题横向比较 13 个因子在 6 套规则下的表现，"
     "既包含顺势（共振、双均线、MACD、突破）也包含逆势（RSI 反转）与合成打分，"
     "并系统比较交易成本与参数敏感性；仅更换同一规则的窗口参数不视为选题区别。"),
]

EXAMPLE_ROWS = [
    {
        "id": "G01_ma_ratio",
        "sample": "DEMO_A，第 20 个交易日",
        "nature": "虚构教学数据",
        "input": "第 1—19 个交易日收盘价均为 10 元，第 20 个交易日收盘价为 12 元；d=20，包含计算当日。",
        "process": "20 日均价 = (19×10+12)/20 = 202/20 = 10.1 元；均线比值 = 10.1/12 ≈ 0.841667。",
        "result": "0.841667，无单位。",
        "explain": "当日收盘价 12 元高于 20 日均价 10.1 元，比值小于 1；只说明价格相对均价的位置，不构成买卖结论。",
        "note": "价格为虚构教学数据，仅用于演示公式；未使用真实 ETF 行情。",
    },
    {
        "id": "G01_rsi_14",
        "sample": "DEMO_B，第 15 个交易日",
        "nature": "虚构教学数据",
        "input": "连续 14 个交易日收盘价为 10.0, 10.5, 10.2, 10.8, 11.0, 10.7, 11.2, 11.5, 11.1, 11.8, 12.0, 11.6, 12.2, 12.5, 12.8（共 15 条）。n=14。",
        "process": "逐日涨跌：+0.5, −0.3, +0.6, +0.2, −0.3, +0.5, +0.3, −0.4, +0.7, +0.2, −0.4, +0.6, +0.3, +0.3（共 14 个）。上涨日 10 天、合计 4.20；下跌日 4 天、合计 1.40。首值取 14 期简单平均：Ubar=4.20/14=0.30，Dbar=1.40/14=0.10；RS=0.30/0.10=3.0；RSI=100−100/(1+3.0)=75.00。",
        "result": "75.00，范围 0—100，无单位。",
        "explain": "上涨力量为下跌力量的 3 倍，RSI=75 已进入超买区（>70），按本课题规则应视为过热信号。",
        "note": "虚构数据，仅演示 Wilder 首值算法；后续值需按递推公式逐日计算。",
    },
]


def style_header(ws, ncol, row=1):
    for c in range(1, ncol + 1):
        cell = ws.cell(row=row, column=c)
        cell.font = Font(name="微软雅黑", size=9, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(*[Side(style="thin", color=LINE)] * 4)
    ws.row_dimensions[row].height = 32


def style_body(ws, nrow, ncol, start=2):
    thin = Side(style="thin", color=LINE)
    for r in range(start, nrow + 1):
        for c in range(1, ncol + 1):
            cell = ws.cell(row=r, column=c)
            cell.font = Font(name="微软雅黑", size=9)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)


def main():
    wb = Workbook()

    # ---------- 选题说明
    ws = wb.active
    ws.title = "选题说明"
    ws.append(["项目", "内容"])
    for k, v in TOPIC_ROWS:
        ws.append([k, v])
    style_header(ws, 2)
    style_body(ws, ws.max_row, 2)
    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 96
    for r in range(2, ws.max_row + 1):
        ws.cell(row=r, column=1).font = Font(name="微软雅黑", size=9, bold=True, color=NAVY)
        ws.cell(row=r, column=1).fill = PatternFill("solid", fgColor=SOFT)

    # ---------- 因子清单
    ws2 = wb.create_sheet("因子清单")
    ws2.append(FACTOR_HEADERS)
    for f in FACTORS:
        ws2.append([
            f["id"], f["name"], f["cat"], COMMON["scope"], f["meaning"],
            f["formula"], f["data"], COMMON["in_freq"], COMMON["calc_freq"],
            f["param"], f["minhist"], f["output"], COMMON["direction"],
            COMMON["caliber"], f["missing"], f["outlier"],
            COMMON["std"], COMMON["neutral"], COMMON["timing"],
            f["source"], COMMON["datasrc"], f["limit"],
        ])
    style_header(ws2, len(FACTOR_HEADERS))
    style_body(ws2, ws2.max_row, len(FACTOR_HEADERS))
    widths = [17, 22, 13, 30, 38, 42, 26, 10, 20, 30, 32, 26, 26, 30,
              28, 26, 14, 14, 26, 44, 34, 30]
    for i, w in enumerate(widths, start=1):
        ws2.column_dimensions[get_column_letter(i)].width = w
    # 因子编号设为文本
    for r in range(2, ws2.max_row + 1):
        ws2.cell(row=r, column=1).number_format = "@"
        ws2.cell(row=r, column=1).font = Font(name="Consolas", size=9, bold=True)
    ws2.freeze_panes = "B2"

    # ---------- 计算示例
    ws3 = wb.create_sheet("计算示例")
    ws3.append(["因子编号", "样本说明", "数据性质", "输入数据",
                "计算过程", "计算结果", "结果解释", "注意事项"])
    for e in EXAMPLE_ROWS:
        ws3.append([e["id"], e["sample"], e["nature"], e["input"],
                    e["process"], e["result"], e["explain"], e["note"]])
    style_header(ws3, 8)
    style_body(ws3, ws3.max_row, 8)
    for i, w in enumerate([17, 22, 13, 44, 62, 26, 44, 34], start=1):
        ws3.column_dimensions[get_column_letter(i)].width = w
    for r in range(2, ws3.max_row + 1):
        ws3.cell(row=r, column=1).number_format = "@"
        ws3.cell(row=r, column=1).font = Font(name="Consolas", size=9, bold=True)

    wb.save(OUT)
    print("已生成 %s" % os.path.abspath(OUT))
    print("工作表：%s" % wb.sheetnames)
    print("选题说明 %d 项 / 因子清单 %d 个因子 x %d 列 / 计算示例 %d 行"
          % (len(TOPIC_ROWS), len(FACTORS), len(FACTOR_HEADERS), len(EXAMPLE_ROWS)))


if __name__ == "__main__":
    main()