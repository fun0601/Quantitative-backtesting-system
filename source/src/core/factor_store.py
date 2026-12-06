# -*- coding: utf-8 -*-
"""自定义因子的持久化。

与 strategy_store 分开存两个文件，互不干扰：
    config/factors.json   {"factors": [ {...} ]}

之所以不复用同一个文件：因子和策略是两类东西，
用户可能想单独备份/分享其中一份。
"""

from __future__ import annotations

import json
import os
import tempfile
from typing import Dict, List, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(_HERE))
CONF_DIR = os.path.join(ROOT, "config")
FACTOR_FILE = os.path.join(CONF_DIR, "factors.json")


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
        return fallback


def load_all() -> List[Dict]:
    data = _read(FACTOR_FILE, {})
    items = data.get("factors") if isinstance(data, dict) else None
    return items if isinstance(items, list) else []


def save_all(items: List[Dict]) -> None:
    _atomic_write(FACTOR_FILE, {"factors": items, "schema_version": 1})


def upsert(rule: Dict) -> Dict:
    items = load_all()
    fid = rule["factor_id"]
    for i, it in enumerate(items):
        if it.get("factor_id") == fid:
            items[i] = rule
            break
    else:
        items.append(rule)
    save_all(items)
    return rule


def delete(factor_id: str) -> bool:
    items = load_all()
    keep = [it for it in items if it.get("factor_id") != factor_id]
    if len(keep) == len(items):
        return False
    save_all(keep)
    return True


def find(factor_id: str) -> Optional[Dict]:
    for it in load_all():
        if it.get("factor_id") == factor_id:
            return it
    return None