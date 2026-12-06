# -*- coding: utf-8 -*-
"""用户自定义策略与「当前主策略」的持久化。

存两个文件（放在 config/ 下，与 results/ 分开，避免被运行记录清理波及）：

    config/strategies.json   {"strategies": [ {...}, {...} ]}
    config/settings.json     {"primary_strategy": "usr_strat1"}

为什么要单独放 settings
----------------------
「主策略」不是一个策略的属性，而是「当前这套分析默认用哪个」的状态。
放进 strategies.json 会让「策略清单」这个纯数据文件带上状态，
备份/分享策略清单时会把别人的默认选择一起带过去。
"""

from __future__ import annotations

import json
import os
import tempfile
from typing import Dict, List, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(_HERE))
CONF_DIR = os.path.join(ROOT, "config")
STRAT_FILE = os.path.join(CONF_DIR, "strategies.json")
SETTINGS_FILE = os.path.join(CONF_DIR, "settings.json")

DEFAULT_PRIMARY = "g01_multi_trend"


def _ensure_dir() -> None:
    os.makedirs(CONF_DIR, exist_ok=True)


def _atomic_write(path: str, data) -> None:
    """先写临时文件再替换，避免写一半断电把配置弄坏。"""
    _ensure_dir()
    fd, tmp = tempfile.mkstemp(dir=CONF_DIR, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read(path: str, fallback):
    if not os.path.exists(path):
        return fallback
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        # 配置损坏时不要让整个应用起不来，退回默认值
        return fallback


# ---------------------------------------------------------------- 策略清单

def load_all() -> List[Dict]:
    data = _read(STRAT_FILE, {})
    items = data.get("strategies") if isinstance(data, dict) else None
    return items if isinstance(items, list) else []


def save_all(items: List[Dict]) -> None:
    _atomic_write(STRAT_FILE, {"strategies": items,
                               "schema_version": 1})


def upsert(rule: Dict) -> Dict:
    """新增或按 strategy_id 覆盖。返回保存后的对象。"""
    items = load_all()
    sid = rule["strategy_id"]
    for i, it in enumerate(items):
        if it.get("strategy_id") == sid:
            items[i] = rule
            break
    else:
        items.append(rule)
    save_all(items)
    return rule


def delete(strategy_id: str) -> bool:
    items = load_all()
    keep = [it for it in items if it.get("strategy_id") != strategy_id]
    if len(keep) == len(items):
        return False
    save_all(keep)
    return True


def find(strategy_id: str) -> Optional[Dict]:
    for it in load_all():
        if it.get("strategy_id") == strategy_id:
            return it
    return None


# ---------------------------------------------------------------- 主策略

def get_primary() -> str:
    data = _read(SETTINGS_FILE, {})
    p = data.get("primary_strategy") if isinstance(data, dict) else None
    return p if isinstance(p, str) and p else DEFAULT_PRIMARY


def set_primary(strategy_id: str) -> None:
    data = _read(SETTINGS_FILE, {})
    if not isinstance(data, dict):
        data = {}
    data["primary_strategy"] = strategy_id
    _atomic_write(SETTINGS_FILE, data)


def reset_primary() -> None:
    set_primary(DEFAULT_PRIMARY)