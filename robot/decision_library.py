# -*- coding: utf-8 -*-
"""机器人决策库：记录人工补充决策，并在后续遇到相同局面时优先采用。"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from typing import List, Optional

logger = logging.getLogger(__name__)

_LIB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "decision_library.json")
_lock = threading.RLock()

_SUIT = {"万": 0, "条": 1, "筒": 2}
_CN = "一二三四五六七八九"


def parse_kind_text(text: str) -> Optional[int]:
    """把用户输入的牌名解析成 kind。

    支持："1筒" / "1万" / "9条" / "筒1" / "万1" / "九筒"
    返回 None 表示无法解析。
    """
    if not text:
        return None
    t = str(text).strip()
    # 去掉常见前缀
    for p in ("打出", "打", "出", "牌", "：", ":", " "):
        t = t.replace(p, "")
    if not t:
        return None

    suit = None
    for s in _SUIT:
        if s in t:
            suit = _SUIT[s]
            break
    if suit is None:
        return None

    # 花色后或前的数字/中文数字
    rest = t.replace([k for k in _SUIT if k in t][0], "", 1) if any(k in t for k in _SUIT) else t
    m = re.search(r"[1-9]", rest)
    if m:
        rank = int(m.group(0))
    else:
        rank = None
        for ch in rest:
            if ch in _CN:
                rank = _CN.index(ch) + 1
                break
        if rank is None:
            return None
    if not (1 <= rank <= 9):
        return None
    return suit * 9 + (rank - 1)


def kind_name(kind: int) -> str:
    if kind is None:
        return "?"
    if kind >= 27:
        return "花%d" % (kind - 26)
    return "%s%d" % (("万", "条", "筒")[kind // 9], kind % 9 + 1)


class DecisionLibrary:
    """人工决策库（按项目隔离，手牌局面完全匹配时生效）。"""

    def __init__(self, path: Optional[str] = None):
        self.path = path or _LIB_PATH
        self._data = self._load()

    # ---------------- 存储 ----------------

    def _load(self) -> dict:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                d = json.load(f)
                return d if isinstance(d, dict) else {}
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {}

    def _save(self) -> None:
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except Exception as e:
            logger.warning("决策库写入失败：%s", e)

    # ---------------- 查询 ----------------

    @staticmethod
    def _hand_key(hand: List[int]) -> str:
        return ",".join(str(x) for x in sorted(hand or []))

    def lookup(self, project_id: str, hand: List[int]) -> Optional[int]:
        """查找该局面下用户曾经指定过的出牌；没有则返回 None。"""
        with _lock:
            entries = (self._data.get(project_id) or {})
            rec = entries.get(self._hand_key(hand))
            if not rec:
                return None
            kind = rec.get("manual_kind")
            return kind if isinstance(kind, int) else None

    def entries(self, project_id: str) -> dict:
        with _lock:
            return dict(self._data.get(project_id) or {})

    # ---------------- 写入 ----------------

    def record(self, project_id: str, hand: List[int],
               auto_kind: Optional[int], manual_kind: int,
               note: str = "", auto_action: str = "discard") -> None:
        """记录一次人工补充决策。"""
        with _lock:
            bucket = self._data.setdefault(project_id, {})
            key = self._hand_key(hand)
            rec = bucket.get(key) or {}
            rec.update({
                "hand": sorted(hand or []),
                "hand_text": "".join(kind_name(k) for k in sorted(hand or [])),
                "auto_kind": auto_kind,
                "auto_name": kind_name(auto_kind) if auto_kind is not None else "",
                "auto_action": auto_action,
                "manual_kind": manual_kind,
                "manual_name": kind_name(manual_kind),
                "note": note or "",
            })
            rec["count"] = int(rec.get("count", 0)) + 1
            bucket[key] = rec
            self._save()
            logger.info("决策库已记录：%s -> 人工改为 %s（累计 %d 次）",
                        rec["auto_name"] or auto_action,
                        rec["manual_name"], rec["count"])

    def remove(self, project_id: str, hand: List[int]) -> bool:
        with _lock:
            bucket = self._data.get(project_id) or {}
            key = self._hand_key(hand)
            if key in bucket:
                del bucket[key]
                self._save()
                return True
            return False

    def clear(self, project_id: Optional[str] = None) -> None:
        with _lock:
            if project_id is None:
                self._data = {}
            else:
                self._data.pop(project_id, None)
            self._save()
