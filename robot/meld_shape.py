# -*- coding: utf-8 -*-
"""副露（碰牌区）形态识别：按"下面 3 张是正面还是背面"判定杠的类型。

用户给出的权威规则（2026-11-03）：

    ① 暗杠
       杠前：手中有 4 张一样的牌
       杠后：这 4 张一样的牌在手牌区消失，
             碰牌区出现一垒 —— 上面 1 张【正面】，下面 3 张【背面】
             （下面 3 张的中间那张被上面那张挡住）

    ② 直杠（明杠）
       杠前：牌局内上一张打出的牌，本家手中有 3 张
       杠后：碰牌区出现一垒 —— 上面 1 张【正面】，下面 3 张【正面】

    ③ 补杠
       杠前：碰牌区有该碰牌，手牌有第 4 张
       杠后：碰牌区出现一垒 —— 上面 1 张【正面】，下面 3 张【正面】

所以 **暗杠与明杠/补杠的唯一视觉差别就是下面 3 张是背面还是正面**：
    · 背面（暗）  → 暗杠
    · 正面（明）  → 明杠 / 补杠（二者形态相同，再用"之前是否碰过该牌"区分）

判定"正面/背面"的方法：
    麻将牌背面是单一底色（通常深绿/深蓝），几乎没有图案细节；
    正面有牌面图案（数字/花色），边缘密度高、颜色方差大。
    因此对每张小牌区域算「边缘密度 + 灰度标准差」即可区分。

注意：这个模块**只在能从区域配置里拿到副露区时**才生效；
拿不到副露区时一律返回 None，调用方退回原有差集/牌源判定。
"""
from __future__ import annotations

import logging
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

# 副露区在 regions.json 里的候选 key（用户可自行命名）
MELD_REGION_KEYS = ("fuluqu", "fupaiqi", "meld", "pengpaiqu", "fulu")

# 背面判定阈值：背面几乎无图案
#   边缘密度 < 0.055 且 灰度标准差 < 26  → 判为背面
# 正面有数字/花色，实测边缘密度 0.10+、标准差 30+
BACK_EDGE_MAX = 0.055
BACK_STD_MAX = 26.0


def _rect_px(rect, w: int, h: int):
    x1 = int(round(rect[0] * w))
    y1 = int(round(rect[1] * h))
    x2 = int(round(rect[2] * w))
    y2 = int(round(rect[3] * h))
    x1, x2 = sorted([max(0, x1), min(w, x2)])
    y1, y2 = sorted([max(0, y1), min(h, y2)])
    return x1, y1, x2, y2


def _tile_is_back(img) -> bool:
    """判断一小块（单张牌）是背面还是正面。"""
    try:
        import cv2
        if img is None or img.size == 0:
            return False
        h, w = img.shape[:2]
        if w < 6 or h < 6:
            return False
        # 去掉边框 15%，只看牌面本体，避免相邻牌/边框干扰
        mh = int(h * 0.15)
        mw = int(w * 0.15)
        crop = img[mh:h - mh, mw:w - mw]
        if crop.size == 0:
            crop = img
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        std = float(gray.std())
        edges = cv2.Canny(gray, 60, 160)
        edge_ratio = float((edges > 0).mean())
        is_back = (edge_ratio < BACK_EDGE_MAX and std < BACK_STD_MAX)
        logger.debug("[副露形态] 单张：std=%.1f edge=%.3f -> %s",
                     std, edge_ratio, "背面" if is_back else "正面")
        return is_back
    except Exception as e:
        logger.debug("[副露形态] 单张判定异常：%s", e)
        return False


def classify_meld_stack(img, rect) -> Optional[str]:
    """识别一块副露垒的形态。

    Args:
        img: 整幅截图（BGR ndarray）
        rect: 该垒的相对区域 [x1,y1,x2,y2]

    Returns:
        "an"   → 下面 3 张是背面 ⇒ 暗杠
        "ming" → 下面 3 张是正面 ⇒ 明杠 / 补杠
        None   → 区域不可用 / 无法判断（交给调用方退回其它判据）
    """
    try:
        if img is None or rect is None:
            return None
        h, w = img.shape[:2]
        x1, y1, x2, y2 = _rect_px(rect, w, h)
        if x2 - x1 < 12 or y2 - y1 < 12:
            return None
        crop = img[y1:y2, x1:x2]
        ch, cw = crop.shape[:2]

        # 该垒的结构：上面 1 张正面牌 + 下面 3 张（横向排列，中间那张被挡住）
        # 上下大致各占一半；只看下面那一半的左右两张（中间那张被盖住看不清）。
        lower = crop[int(ch * 0.50):ch, :]
        if lower.size == 0:
            return None
        lh, lw = lower.shape[:2]
        # 下面 3 张：左 / 中 / 右，各占 1/3
        left = lower[:, 0:int(lw / 3)]
        right = lower[:, int(lw * 2 / 3):lw]
        # 中间那张被上面那张挡住，不参与判定

        samples = []
        for piece in (left, right):
            if piece.size == 0:
                continue
            samples.append(_tile_is_back(piece))
        if not samples:
            return None
        # 任一张是背面就判暗杠（背面说明这垒里有盖着的牌）
        if any(samples):
            return "an"
        return "ming"
    except Exception as e:
        logger.debug("[副露形态] 判定异常：%s", e)
        return None


def find_meld_rect(regions: dict) -> Optional[list]:
    """从区域配置里找出副露区。

    支持两种写法：
      1. regions.json 里一个含多个垒的大区域（key 见 MELD_REGION_KEYS）
      2. 直接以 key 命名的单垒区域
    """
    if not regions:
        return None
    for key in MELD_REGION_KEYS:
        r = regions.get(key)
        if isinstance(r, dict):
            rect = r.get("rect")
            if isinstance(rect, (list, tuple)) and len(rect) >= 4:
                return [float(v) for v in rect[:4]]
    return None


def split_into_stacks(rect, count: int):
    """把副露大区域横向等分成 count 个垒（每个垒 4 张牌的宽度）。

    Returns: [ [x1,y1,x2,y2], ... ]
    """
    out = []
    try:
        x1, y1, x2, y2 = [float(v) for v in rect[:4]]
        if count <= 0:
            return out
        step = (x2 - x1) / float(count)
        for i in range(count):
            out.append([x1 + step * i, y1, x1 + step * (i + 1), y2])
    except Exception:
        pass
    return out
