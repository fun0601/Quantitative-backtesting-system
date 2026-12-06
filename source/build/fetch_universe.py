# -*- coding: utf-8 -*-
"""取多只 ETF 的前复权日线，构建多标的池。

标的覆盖不同资产类别与风格，便于做跨资产的策略稳健性检验：
  510300 沪深300ETF   大盘宽基
  510500 中证500ETF   中盘
  510050 上证50ETF    大盘蓝筹
  159915 创业板ETF    成长
  512880 证券ETF      行业（高波动）
  518880 黄金ETF      商品（与股票低相关）

数据源：新浪财经 CN_MarketDataService.getKLineData（公开、无需密钥）
"""

import json
import os
import shutil
import socket
import sys
import urllib.request
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from core.data import save_csv                     # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATA = os.path.join(ROOT, "data")

# 系统单标的回测读取的主数据文件（取数后需同步刷新）
PRIMARY_ASSET = "510300"
PRIMARY_FILE = "510300_daily_qfq.csv"

URL = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_x=/"
       "CN_MarketDataService.getKLineData"
       "?symbol={symbol}&scale=240&ma=no&datalen={n}")

UNIVERSE = [
    ("510300", "sh510300", "沪深300ETF", "宽基·大盘"),
    ("510500", "sh510500", "中证500ETF", "宽基·中盘"),
    ("510050", "sh510050", "上证50ETF", "宽基·蓝筹"),
    ("159915", "sz159915", "创业板ETF", "宽基·成长"),
    ("512880", "sh512880", "证券ETF", "行业·高波动"),
    ("518880", "sh518880", "黄金ETF", "商品·低相关"),
]

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"

# 取数条数。这个接口按「最近 N 根 K 线」返回，所以 N 既是总量上限，
# 也决定了历史起点：每更新一次，最新的 1 天进来、最老的 1 天被挤出去。
# 早先固定 1400 条时起点会一路前移，而回测默认从 2022-01-01 开始、
# 需要 60 个交易日预热，余量会被逐次耗尽（1400 条时只剩 155 条余量）。
# 实测该接口约在 1950 条附近返回 null，故取 1900 条留出安全边界：
# 起点落在 2019 年初，预热余量 700 余条，长期更新也不会撞线。
DATALEN = 1900
# 记录一次失败而不是静默截断，便于发现接口上限变化
FALLBACK_DATALEN = 1400


def fetch(symbol, datalen=DATALEN, retries=3):
    socket.setdefaulttimeout(30)
    last = None
    for _ in range(retries):
        try:
            req = urllib.request.Request(
                URL.format(symbol=symbol, n=datalen),
                headers={"User-Agent": UA,
                         "Referer": "https://finance.sina.com.cn/"})
            raw = urllib.request.urlopen(req).read().decode("utf-8", "ignore")
            i, j = raw.find("["), raw.rfind("]")
            if i < 0 or j < 0:
                raise RuntimeError("payload 异常：" + raw[:120])
            rows = json.loads(raw[i:j + 1])
            out = []
            for r in rows:
                out.append({
                    "date": r["day"],
                    "open": float(r["open"]),
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "close": float(r["close"]),
                    "volume": int(r["volume"]),
                })
            out.sort(key=lambda x: x["date"])
            return out
        except Exception as e:
            last = e
    # 大条数被服务端拒绝时（返回 null），退回较小条数再试一次的余地
    if datalen > FALLBACK_DATALEN:
        try:
            return fetch(symbol, datalen=FALLBACK_DATALEN, retries=1)
        except Exception:
            pass
    raise RuntimeError("取数失败 %s：%r" % (symbol, last))


def main():
    os.makedirs(DATA, exist_ok=True)
    manifest = []
    all_rows = []          # 长表：asset,date,open,high,low,close,volume

    for code, sym, name, cat in UNIVERSE:
        print("取数 %s %s ..." % (code, name), end=" ", flush=True)
        try:
            rows = fetch(sym)
        except Exception as e:
            print("失败：%s" % e)
            continue
        # 校验
        bad = [r for r in rows if r["low"] > r["high"] or r["close"] <= 0]
        if bad:
            print("数据异常 %d 条，跳过" % len(bad))
            continue
        path = os.path.join(DATA, "etf_%s.csv" % code)
        save_csv(path, rows)
        for r in rows:
            all_rows.append({
                "asset": code,
                "date": r["date"],
                "open": r["open"], "high": r["high"],
                "low": r["low"], "close": r["close"],
                "volume": r["volume"],
            })
        manifest.append({
            "asset_id": code,
            "name": name,
            "category": cat,
            # role 区分两类标的：
            #   asset_pool        = B 阶段定义的资产池，主策略只在这一只上设计
            #   robustness_check  = C 阶段新增的检验样本，只用来验证规则是否普适
            "role": "asset_pool" if code == PRIMARY_ASSET else "robustness_check",
            "rows": len(rows),
            "first_date": rows[0]["date"],
            "last_date": rows[-1]["date"],
            "first_close": rows[0]["close"],
            "last_close": rows[-1]["close"],
            "file": "etf_%s.csv" % code,
        })
        print("%d 条  %s ~ %s" % (len(rows), rows[0]["date"], rows[-1]["date"]))

    # 长表（便于多标的回测直接读取）
    long_path = os.path.join(DATA, "etf_universe.csv")
    with open(long_path, "w", encoding="utf-8", newline="") as f:
        import csv
        w = csv.writer(f)
        w.writerow(["asset", "date", "open", "high", "low", "close", "volume"])
        for r in all_rows:
            w.writerow([r["asset"], r["date"],
                        "%.4f" % r["open"], "%.4f" % r["high"],
                        "%.4f" % r["low"], "%.4f" % r["close"],
                        int(r["volume"])])

    # 清单
    common_first = max(m["first_date"] for m in manifest) if manifest else None
    common_last = min(m["last_date"] for m in manifest) if manifest else None
    meta = {
        "source": "新浪财经 CN_MarketDataService.getKLineData（日K，前复权）",
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "adjust": "qfq",
        "asset_count": len(manifest),
        "common_range": {"start": common_first, "end": common_last},
        "role_note": (
            "本清单里只有 %s 属于 B 阶段定义的资产池，"
            "主策略的因子、规则、参数与回测结论全部基于它；"
            "其余标的的角色是 robustness_check，"
            "仅用于跨资产稳健性检验，不参与任何参数选择。"
            % PRIMARY_ASSET
        ),
        "assets": manifest,
    }
    with open(os.path.join(DATA, "universe.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    # ---- 同步主数据文件 ----
    # 系统单标的回测 / Web 接口读的是 data/510300_daily_qfq.csv，
    # 取数后必须一并更新，否则界面用的还是旧数据。
    primary = [m for m in manifest if m["asset_id"] == PRIMARY_ASSET]
    if primary:
        src_path = os.path.join(DATA, "etf_%s.csv" % PRIMARY_ASSET)
        dst_path = os.path.join(DATA, PRIMARY_FILE)
        shutil.copyfile(src_path, dst_path)
        # 原始 JSON 也一并刷新，便于核对
        raw_rows = [r for r in all_rows if r["asset"] == PRIMARY_ASSET]
        with open(os.path.join(DATA, PRIMARY_FILE.replace(".csv", "_raw.json")),
                  "w", encoding="utf-8") as f:
            json.dump(raw_rows, f, ensure_ascii=False)
        print("主数据文件已同步：%s（%d 条，至 %s）"
              % (PRIMARY_FILE, primary[0]["rows"], primary[0]["last_date"]))

    print()
    print("=" * 62)
    print("共 %d 只标的，共同区间 %s ~ %s" % (len(manifest), common_first, common_last))
    print("长表：%s" % long_path)
    print("清单：data/universe.json")


if __name__ == "__main__":
    main()