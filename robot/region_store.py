# -*- coding: utf-8 -*-
"""识别区域配置：定义在画面哪个区域内做模版匹配，便于提升精准度并说明用途。"""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# 当前区域上下文（按 serial 区分），支持模拟器与真机同时运行。
# 形如 "127.0_0_0_1_16736" 或 "WDHVB20901007856"（冒号换成了下划线）。
_CTX_SERIAL = ""


def set_context_serial(serial: str) -> None:
    """设置当前操作的设备 serial，决定加载哪份区域配置。

    真机（serial 不以 127.0.0.1: 开头）用 regions_phone.json。
    """
    global _CTX_SERIAL
    _CTX_SERIAL = str(serial or "")


def get_context_serial() -> str:
    return _CTX_SERIAL


def _is_phone_serial(serial: str) -> bool:
    s = str(serial or "")
    if not s:
        return False
    return not (s.startswith("127.0.0.1:") or s.startswith("emulator-"))


def _locate_regions_path() -> str:
    """定位 regions.json（按设备类型选文件）。

    打包后必须优先用 **exe 同级** 的 templates/mahjong/regions.json，
    那才是用户会改、随版本迁移的那份。
    找不到时会回退到内置 DEFAULTS（只有 3 个区域），
    所以路径必须尽量命中真实文件，否则「识别区域设置」列表会变空。

    真机（device_type="phone"）优先用 regions_phone.json：
    折叠屏左边有挖孔区、牌桌布局比例与模拟器不同，
    沿用模拟器区域会导致模板匹配不到（「请出牌」提示就找不到）。
    """
    import sys
    fname = ("regions_phone.json" if _is_phone_serial(_CTX_SERIAL)
             else "regions.json")
    rel = os.path.join("templates", "mahjong", fname)
    candidates = []
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        candidates.append(os.path.join(exe_dir, rel))
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(os.path.join(meipass, rel))
            candidates.append(os.path.join(meipass, "_internal", rel))
    candidates.append(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "templates", "mahjong", fname))
    # 真机专属文件不存在时，回退到通用 regions.json
    if _is_phone_serial(_CTX_SERIAL):
        fallback = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "templates", "mahjong",
            "regions.json")
        candidates.append(fallback)
    # 返回第一个**已存在**的；都不存在时返回首个候选（后续会写入该路径）
    for c in candidates:
        try:
            if os.path.isfile(c):
                return c
        except Exception:
            continue
    return candidates[0]


_DEFAULT_PATH = _locate_regions_path()

def _locate_emulator_regions_path() -> str:
    """**显式**定位模拟器的 regions.json（不受运行时上下文影响）。"""
    import sys
    rel = os.path.join("templates", "mahjong", "regions.json")
    candidates = []
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        candidates.append(os.path.join(exe_dir, rel))
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(os.path.join(meipass, rel))
            candidates.append(os.path.join(meipass, "_internal", rel))
    candidates.append(os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "templates", "mahjong", "regions.json"))
    for c in candidates:
        try:
            if os.path.isfile(c):
                return c
        except Exception:
            continue
    return candidates[0]


def _locate_phone_regions_path() -> str:
    """**显式**定位真机的 regions_phone.json（不存在则退回模拟器那份）。"""
    import sys
    rel = os.path.join("templates", "mahjong", "regions_phone.json")
    candidates = []
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        candidates.append(os.path.join(exe_dir, rel))
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(os.path.join(meipass, rel))
            candidates.append(os.path.join(meipass, "_internal", rel))
    candidates.append(os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "templates", "mahjong", "regions_phone.json"))
    for c in candidates:
        try:
            if os.path.isfile(c):
                return c
        except Exception:
            continue
    # 真机配置不存在 → 退回模拟器的
    return _locate_emulator_regions_path()


# 内置默认区域（相对比例 x1,y1,x2,y2）
DEFAULTS: Dict[str, dict] = {
    "turn_prompt": {
        "name": "请出牌提示区",
        "display_name": "",
        "desc": "判断是否轮到本机器人出牌，只在此区域内查找提示文字",
        "rect": [0.10, 0.58, 0.90, 0.90],
        "purpose": "turn_prompt",
    },
    "hand": {
        "name": "手牌区",
        "display_name": "",
        "desc": "识别 13/14 张手牌的位置",
        "rect": [0.04, 0.80, 0.98, 1.00],
        "purpose": "hand",
    },
    "zhunbeiquyu": {
        "name": "准备区",
        "display_name": "",
        "desc": "大局结算后「准备」按钮所在的区域（所有机器人点准备用）",
        "rect": [0.28, 0.74, 0.78, 0.99],
        "purpose": "ready",
    },
}

# 碰/杠/胡按钮区域：默认不预置（各项目位置不同），
# 由用户在「识别区域设置」里框选后写入 regions.json。
BUTTON_PURPOSES = ("pong", "gang", "hu", "chi")

_lock = threading.RLock()


def region_metrics(img, rect, std_threshold: float = 20.0,
                   edge_threshold: float = 0.085):
    """计算区域内容指标，返回 (std, edge_ratio, has_content) 或 None。

    实测：牌桌空白区域的灰度标准差也可能很高（绿色渐变背景），
    所以主要看边缘密度——按钮/文字出现时边缘显著增多。
        空白桌面 : edge ≈ 0.06 ~ 0.073
        有按钮/字: edge ≈ 0.10 ~ 0.20
    """
    try:
        import cv2
        if img is None:
            return None
        h, w = img.shape[:2]
        px1 = max(0, min(w, int(round(rect[0] * w))))
        py1 = max(0, min(h, int(round(rect[1] * h))))
        px2 = max(0, min(w, int(round(rect[2] * w))))
        py2 = max(0, min(h, int(round(rect[3] * h))))
        x1, x2 = sorted([px1, px2])
        y1, y2 = sorted([py1, py2])
        if x2 - x1 < 4 or y2 - y1 < 4:
            return None
        crop = img[y1:y2, x1:x2]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        std = float(gray.std())
        edges = cv2.Canny(gray, 60, 160)
        edge_ratio = float((edges > 0).mean())
        has = (std >= std_threshold and edge_ratio >= edge_threshold)
        return (std, edge_ratio, has)
    except Exception:
        return None


class RegionStore:
    """识别区域存储（regions.json）。"""

    def __init__(self, path: Optional[str] = None, device_type: str = ""):
        """Args:
            path: 显式指定文件（测试/工具用），优先级最高
            device_type: "emulator" / "phone"。
                **UI 编辑界面必须显式传**，否则会被运行时的
                设备上下文（_CTX_SERIAL）影响，
                导致编辑界面突然显示成另一份配置（实测踩过）。
                留空 = 跟随运行时上下文（机器人截图流程用）。
        """
        if path:
            self.path = path
        elif os.environ.get("ROBOT_REGIONS_PATH"):
            self.path = os.environ["ROBOT_REGIONS_PATH"]
        elif device_type == "phone":
            self.path = _locate_phone_regions_path()
        elif device_type == "emulator":
            self.path = _locate_emulator_regions_path()
        else:
            # 跟随运行时上下文（机器人截图流程）
            self.path = _locate_regions_path()

    # ---------------- IO ----------------

    def _load(self) -> Dict[str, dict]:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {}

    def _save(self, data: Dict[str, dict]) -> None:
        try:
            parent = os.path.dirname(self.path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except Exception as e:
            logger.warning("识别区域保存失败：%s", e)

    # ---------------- 查询 ----------------

    def all(self) -> Dict[str, dict]:
        """返回全部区域：内置默认 + 用户自定义（同名覆盖）。"""
        with _lock:
            merged = {k: dict(v) for k, v in DEFAULTS.items()}
            merged.update(self._load())
            return merged

    def get(self, key: str) -> Optional[dict]:
        return self.all().get(key)

    def find_by_purpose(self, purpose: str) -> List[dict]:
        """按用途查找所有启用中的区域，返回 [{key, name, desc, rect}, ...]。"""
        out = []
        for key, r in self.all().items():
            if r.get("disabled"):
                continue
            if r.get("purpose") != purpose:
                continue
            rect = r.get("rect")
            if isinstance(rect, (list, tuple)) and len(rect) >= 4:
                out.append({
                    "key": key,
                    "name": r.get("name") or key,
                    "desc": r.get("desc", ""),
                    "rect": [float(v) for v in rect[:4]],
                    "edge_threshold": r.get("edge_threshold"),
                })
        return out

    def get_rect(self, key: str) -> Optional[List[float]]:
        r = self.get(key)
        rect = (r or {}).get("rect")
        if isinstance(rect, (list, tuple)) and len(rect) >= 4:
            try:
                return [float(v) for v in rect[:4]]
            except Exception:
                return None
        return None

    # ---------------- 写入 ----------------

    def upsert(self, key: str, rect: List[float], name: str = "",
               desc: str = "", purpose: str = "other",
               display_name: str = "", screenshot_path: str = "") -> bool:
        """新增/更新一个区域。rect 为相对比例 [x1,y1,x2,y2]。"""
        if not key:
            return False
        try:
            x1, y1, x2, y2 = [float(v) for v in rect[:4]]
        except Exception:
            return False
        # 规范化：保证 x1<x2, y1<y2，且落在 0~1
        x1, x2 = sorted([max(0.0, min(1.0, x1)), max(0.0, min(1.0, x2))])
        y1, y2 = sorted([max(0.0, min(1.0, y1)), max(0.0, min(1.0, y2))])
        if x2 - x1 < 0.01 or y2 - y1 < 0.01:
            return False
        with _lock:
            data = self._load()
            data[key] = {
                "name": name or key,
                "display_name": display_name or "",
                "desc": desc or "",
                "rect": [round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)],
                "purpose": purpose or "other",
                "screenshot": screenshot_path or "",
            }
            self._save(data)
        logger.info("识别区域已保存：%s %s", key, data[key]["rect"])
        return True

    def rename(self, old: str, new: str) -> bool:
        """把区域 old 改名为 new（**修：改名后点保存没生效**）。

        以前 `_on_add_region` 直接拿编辑框里改过的名字当 key 去 upsert，
        于是"改名"实际变成"新增一条"，旧的还留在表里 —— 表现为改不动。
        这里先把旧 key 挪走：
          - 旧的是用户自定义区域 → 直接删掉旧 key
          - 旧的是内置默认区域 → 保留但标记 disabled（否则默认值又会冒出来）
        """
        if not old or not new:
            return False
        if old == new:
            return True
        with _lock:
            data = self._load()
            entry = data.pop(old, None)
            if entry is None and old in DEFAULTS:
                d = dict(DEFAULTS[old])
                d["disabled"] = True
                data[old] = d
            self._save(data)
        logger.info("识别区域改名：%s -> %s", old, new)
        return True

    def remove(self, key: str) -> bool:
        with _lock:
            data = self._load()
            if key in data:
                del data[key]
                self._save(data)
                return True
            # 内置项不能真正删除，用覆盖方式标记为禁用
            if key in DEFAULTS:
                data[key] = dict(DEFAULTS[key])
                data[key]["disabled"] = True
                self._save(data)
                return True
            return False

    def reset(self) -> None:
        """恢复默认：清空自定义区域。"""
        with _lock:
            self._save({})
        logger.info("识别区域已重置为默认")
