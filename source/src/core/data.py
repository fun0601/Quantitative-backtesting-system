# -*- coding: utf-8 -*-
"""数据加载与校验。

数据文件格式（data/*.csv）：
    date,open,high,low,close,volume
    2021-02-09,5.575,5.694,5.55,5.692,418299845
"""

from __future__ import annotations

import csv
import json
import os
from typing import Dict, List, Sequence

FIELDS = ["date", "open", "high", "low", "close", "volume"]


class DataError(Exception):
    pass


def load_csv(path: str) -> List[Dict[str, object]]:
    """读取并校验日线 CSV。返回按日期升序的 bar 列表。"""
    if not os.path.exists(path):
        raise DataError("数据文件不存在：%s" % path)

    rows: List[Dict[str, object]] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in FIELDS if c not in (reader.fieldnames or [])]
        if missing:
            raise DataError("缺少字段：%s（文件：%s）" % (", ".join(missing), path))
        for ln, r in enumerate(reader, start=2):
            try:
                bar = {
                    "date": r["date"].strip(),
                    "open": float(r["open"]),
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "close": float(r["close"]),
                    "volume": float(r["volume"]),
                }
            except (TypeError, ValueError) as e:
                raise DataError("第 %d 行数值无效：%s" % (ln, e))
            if bar["low"] > bar["high"]:
                raise DataError("第 %d 行 最低价 > 最高价（%s）" % (ln, bar["date"]))
            if bar["close"] <= 0:
                raise DataError("第 %d 行 收盘价非正（%s）" % (ln, bar["date"]))
            rows.append(bar)

    if not rows:
        raise DataError("数据文件为空：%s" % path)

    rows.sort(key=lambda x: x["date"])
    # 检查日期唯一
    dates = [r["date"] for r in rows]
    if len(set(dates)) != len(dates):
        raise DataError("数据存在重复日期")
    return rows


def save_csv(path: str, rows: Sequence[Dict[str, object]]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({
                "date": r["date"],
                "open": "%.4f" % float(r["open"]),
                "high": "%.4f" % float(r["high"]),
                "low": "%.4f" % float(r["low"]),
                "close": "%.4f" % float(r["close"]),
                "volume": "%d" % int(float(r["volume"])),
            })


def load_json_raw(path: str) -> List[Dict[str, object]]:
    """加载原始 JSON（date/open/high/low/close/volume）。"""
    with open(path, "r", encoding="utf-8") as f:
        rows = json.load(f)
    rows.sort(key=lambda x: x["date"])
    return rows


def describe(rows: Sequence[Dict[str, object]]) -> Dict[str, object]:
    """数据概况，供界面与文档使用。"""
    return {
        "rows": len(rows),
        "first_date": rows[0]["date"],
        "last_date": rows[-1]["date"],
        "price_min": min(min(r["low"] for r in rows), 0),
        "price_max": max(r["high"] for r in rows),
    }


def slice_range(rows: Sequence[Dict[str, object]], start: str, end: str
                ) -> List[Dict[str, object]]:
    return [r for r in rows if start <= r["date"] <= end]


def add_warmup(rows: Sequence[Dict[str, object]], eval_start: str, bars: int
               ) -> List[Dict[str, object]]:
    """在评价起点之前额外取 bars 条，用于因子预热。"""
    idx = next((i for i, r in enumerate(rows) if r["date"] >= eval_start), len(rows))
    lo = max(0, idx - bars)
    return list(rows[lo:])