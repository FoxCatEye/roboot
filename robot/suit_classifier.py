# -*- coding: utf-8 -*-
"""牌面花色识别：不依赖整张牌的模板匹配，改用图案结构特征判断花色。

三类牌面的结构差异非常明显（实测 27 张标准牌）：

    花色  平均高宽比   竖条块数   霍夫圆数   绿色像素占比
    万    0.48 ~ 0.77     0        3 ~ 7        0.000
    条    1.20 ~ 2.72     2 ~ 6     4 ~ 18       0.17 ~ 0.33
    筒    0.87 ~ 1.06     0        5 ~ 19       0.07 ~ 0.17

判定顺序：
    1. 绿色像素几乎为 0      -> 万（汉字全是墨色，没有绿色）
    2. 存在明显竖条块        -> 条（竹节，细长且竖直）
    3. 其余                  -> 筒（同心圆，近方形分布）
"""
from __future__ import annotations

import logging
from typing import Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# 花色编码：0=万 1=条 2=筒
SUIT_WAN, SUIT_TIAO, SUIT_TONG = 0, 1, 2
SUIT_NAME = {SUIT_WAN: "万", SUIT_TIAO: "条", SUIT_TONG: "筒"}


def _core(im: np.ndarray, margin: float = 0.08) -> np.ndarray:
    """去掉牌面四周边框，只留中央图案区。"""
    h, w = im.shape[:2]
    m = int(min(h, w) * margin)
    if h - 2 * m < 10 or w - 2 * m < 10:
        return im
    return im[m:h - m, m:w - m]


def extract_features(im: np.ndarray) -> dict:
    """提取牌面结构特征。"""
    core = _core(im)
    ch, cw = core.shape[:2]
    hsv = cv2.cvtColor(core, cv2.COLOR_BGR2HSV)
    h_ch, s_ch, v_ch = (hsv[:, :, 0].astype(int), hsv[:, :, 1].astype(int),
                        hsv[:, :, 2].astype(int))
    red_mask = (((h_ch < 12) | (h_ch > 160)) & (s_ch > 60) & (v_ch > 80))
    green_mask = ((h_ch >= 35) & (h_ch <= 85) & (s_ch > 50) & (v_ch > 80))
    red_ratio = float(red_mask.mean())
    green_ratio = float(green_mask.mean())

    gray = cv2.cvtColor(core, cv2.COLOR_BGR2GRAY)
    ink = (gray < 150).astype(np.uint8)
    n, _labels, stats, _cent = cv2.connectedComponentsWithStats(ink, 8)
    blocks = []
    for i in range(1, n):
        a = stats[i, cv2.CC_STAT_AREA]
        bw = stats[i, cv2.CC_STAT_WIDTH]
        bh = stats[i, cv2.CC_STAT_HEIGHT]
        if a > ch * cw * 0.004 and bw > 0:
            blocks.append((a, bw, bh))
    if blocks:
        ratios = sorted(bh / float(bw) for _a, bw, bh in blocks)
        avg_ratio = float(np.mean(ratios))
        med_ratio = float(np.median(ratios))
        tall = sum(1 for r in ratios if r > 1.8)
        tall_13 = sum(1 for r in ratios if r > 1.3)
        max_tall = max(ratios)
    else:
        avg_ratio, med_ratio = 1.0, 1.0
        tall, tall_13, max_tall = 0, 0, 1.0

    # 霍夫圆：筒牌的同心圆
    try:
        circles = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, dp=1, minDist=8,
                                   param1=100, param2=22,
                                   minRadius=4, maxRadius=int(min(ch, cw) * 0.28))
        n_circles = len(circles[0]) if circles is not None else 0
    except Exception:
        n_circles = 0

    return {
        "red_ratio": red_ratio,
        "green_ratio": green_ratio,
        "avg_ratio": avg_ratio,
        "med_ratio": med_ratio,
        "tall_blocks": tall,
        "tall_blocks_13": tall_13,
        "max_tall_ratio": max_tall,
        "n_circles": n_circles,
        "n_blocks": len(blocks),
        "ink_ratio": float(ink.mean()),
    }


def classify_suit(im: np.ndarray) -> Tuple[Optional[int], dict]:
    """判断一张牌的花色。

    Returns: (花色代码, 特征字典)；无法判断时返回 (None, 特征)
    """
    if im is None or im.size == 0:
        return None, {}
    try:
        f = extract_features(im)
    except Exception as e:
        logger.debug("提取牌面特征失败：%s", e)
        return None, {}

    green = f["green_ratio"]
    tall = f["tall_blocks"]
    max_tall = f["max_tall_ratio"]

    n_circles = f.get("n_circles", 0)
    avg_ratio = f.get("avg_ratio", 1.0)
    med_ratio = f.get("med_ratio", 1.0)
    tall_13 = f.get("tall_blocks_13", 0)

    # 1) 万：几乎没有绿色（汉字是纯墨色）、没有竖条、整体轮廓偏扁
    if green < 0.012 and tall_13 == 0 and med_ratio < 0.85:
        suit = SUIT_WAN
    # 2) 条：墨迹里有多根明显竖条（竹节）；或绿色明显且轮廓偏竖
    elif tall_13 >= 2 or (green >= 0.17 and med_ratio >= 0.75):
        suit = SUIT_TIAO
    # 3) 筒：同心圆，轮廓近方形
    else:
        suit = SUIT_TONG

    f["suit"] = suit
    f["suit_name"] = SUIT_NAME.get(suit, "?")
    return suit, f


def classify_suit_batch(images) -> list:
    """批量判断花色。"""
    out = []
    for im in images:
        s, f = classify_suit(im)
        out.append((s, f))
    return out

# ---------------------------------------------------------------------------
# 点数识别：统计图案个数
# ---------------------------------------------------------------------------

def count_rank(im: np.ndarray, suit: Optional[int] = None):
    """统计牌面图案的个数来推断点数（1~9）。

    筒牌是若干个同心圆，条牌是若干根竹节，万牌是笔画（不适用）。
    通过墨迹连通块的"独立小块数"来计数，比整张牌做像素相关更稳。

    Returns: (rank, info)；rank 为 None 表示无法判断
    """
    if im is None or im.size == 0:
        return None, {}
    core = _core(im)
    ch, cw = core.shape[:2]
    if ch < 10 or cw < 10:
        return None, {}
    try:
        gray = cv2.cvtColor(core, cv2.COLOR_BGR2GRAY)
    except Exception:
        return None, {}
    ink = (gray < 150).astype(np.uint8)
    n, _labels, stats, _cent = cv2.connectedComponentsWithStats(ink, 8)
    blocks = []
    for i in range(1, n):
        a = stats[i, cv2.CC_STAT_AREA]
        bw = stats[i, cv2.CC_STAT_WIDTH]
        bh = stats[i, cv2.CC_STAT_HEIGHT]
        if a > ch * cw * 0.004 and bw > 0 and bh > 0:
            blocks.append((a, bw, bh))
    if not blocks:
        return None, {"n_blocks": 0}

    # 过滤掉明显偏大的"整块"（可能是边框残留）
    areas = sorted([b[0] for b in blocks], reverse=True)
    max_area = areas[0]
    small = [b for b in blocks if b[0] <= max_area * 0.6] or blocks

    n_small = len(small)
    dims = [(b[1], b[2]) for b in small]

    # 竹节：细长竖条 -> 每个块 = 1 根
    # 圆圈：接近方形 -> 每个块 = 1 个圈
    tall_like = sum(1 for bw, bh in dims if bh > bw * 1.4)
    round_like = sum(1 for bw, bh in dims if bw > 0 and bh <= bw * 1.4)

    if tall_like >= round_like:
        rank = n_small
        style = "bamboo"
    else:
        rank = n_small
        style = "dot"

    # 1筒是单个大圈；1条是整只鸟（一个大块）-> 这两种块数不是点数
    if rank == 1 and max_area > ch * cw * 0.12:
        rank = 1
        style = "single"

    info = {
        "n_blocks": len(blocks),
        "n_small": n_small,
        "tall_like": tall_like,
        "round_like": round_like,
        "max_area_ratio": max_area / float(ch * cw),
        "style": style,
    }
    if rank is not None and 1 <= rank <= 9:
        return rank, info
    return None, info

# ---------------------------------------------------------------------------
# 操作按钮识别（胡/杠/碰/吃/过）
# ---------------------------------------------------------------------------
# 注：早期的 BUTTON_COLOR_RANGES（按颜色直接给按钮命名）已删除。
# 它无法区分同色的杠/碰，也没有「过」的灰色分支，是"只找到 1 个按钮"的根因之一。
# 见 HANDOVER.md 第七节。

# 按钮色相槽位（HSV H 口径 0~179），实测荣昌麻将画面：
#   胡   = 红橙 H≈10   S≈88
#   杠   = 金   H≈20   S≈88   ← 与「碰」色相完全相同
#   碰   = 金   H≈20   S≈86   ← 只能靠左右位置区分（左杠、右碰）
#   过   = 青灰 H≈116  S≈16   ← 低饱和，靠"亮"而不是"艳"找出来
# 因此不再用颜色给每个按钮命名，颜色只用来分「组」，组内按左右顺序落名字。
BUTTON_HUE_GROUPS = (
    ("hu",   ((0, 15), (165, 180))),   # 红（扩展范围：0-15 或 165-180，覆盖完整红色光谱）
    ("gold", ((16, 32),)),             # 金/橙（从 16 开始，避免和红色重叠）
    ("gang", ((95, 140),)),            # 蓝（部分项目杠是蓝的）
    ("chi",  ((33, 60),)),             # 绿/黄绿
)
# 金色按钮按画面左右顺序取名字：【确定规则】左边的是「杠」，右边的是「碰」。
# （杠、碰的 HSV 色相完全相同，位置是唯一可靠的区分依据）
BUTTON_GOLD_ORDER = ("gang", "pong")
# 只检测到 1 个金色按钮时无法判断是杠还是碰，用保守默认名。
# 注意：此时点击坐标仍然是正确的，只是日志里的按钮名可能是猜的。
BUTTON_GOLD_SINGLE = "pong"
# 低饱和（银灰）按钮的名字
BUTTON_GRAY_NAME = "guo"
# 低饱和判据：实测「过」S≈16，发光按钮 S≈85~103
BUTTON_GRAY_MAX_S = 60


def _runs_of(profile, thresh, min_len=1):
    """把一维投影数组切成连续区间，返回 [(start, end_inclusive), ...]。"""
    runs = []
    start = None
    for i, v in enumerate(profile):
        if v > thresh:
            if start is None:
                start = i
        elif start is not None:
            if i - start >= min_len:
                runs.append((start, i - 1))
            start = None
    if start is not None and len(profile) - start >= min_len:
        runs.append((start, len(profile) - 1))
    return runs


def _bright_mask(region):
    """按亮度切出所有「亮块」，返回 (mask, hsv)。

    不用饱和度做主判据：发光按钮本体接近白色（S 可低到 85），
    「过」这类银灰按钮 S≈16，用 S 会整体漏掉；而桌面背景 V≤110、
    按钮 V≈197~253，用亮度一刀切最稳。
    Otsu 自适应，再夹在合理区间内防止整屏过曝时阈值失控。
    """
    import cv2
    import numpy as np
    hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
    V = hsv[:, :, 2]
    if V.size == 0:
        return np.zeros(V.shape, np.uint8), hsv
    thr, _ = cv2.threshold(V, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    thr = int(min(max(int(thr), 135), 215))
    mask = (V > thr).astype(np.uint8)
    if mask.sum() >= 20:
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    return mask, hsv


def _classify_button_hue(hue, sat):
    """按钮主色 → 组名。返回 (group_name, kind)，kind 为 "fixed"/"gold"/"gray"/None。"""
    if sat < BUTTON_GRAY_MAX_S:
        return "gray", "gray"
    for group, ranges in BUTTON_HUE_GROUPS:
        for lo, hi in ranges:
            if lo <= hue <= hi:
                return group, ("gold" if group == "gold" else "fixed")
    return "other", None


def find_button_candidates(im, area=None):
    """找出区域内所有「按钮状」色块，不猜名字。

    把按钮当成"排成一行（或几行）的亮块"，用亮度 mask 的投影切分，
    而不是连通域——实测三个发光按钮的光晕会连成一整块，
    连通域方案下它们会被当成一个 3:1 的长条整体丢掉。

    Returns: list of dict，按 (y, x) 排序：
        {cx, cy, x1, y1, x2, y2, w, h, area, hue, sat, group, kind}
    """
    import cv2
    import numpy as np
    if im is None or im.size == 0:
        return []
    if area is not None:
        x1, y1, x2, y2 = [int(v) for v in area]
        x1 = max(0, x1); y1 = max(0, y1)
        x2 = min(im.shape[1], x2); y2 = min(im.shape[0], y2)
        if x2 - x1 < 8 or y2 - y1 < 8:
            return []
        region = im[y1:y2, x1:x2]
    else:
        region = im
        x1 = y1 = 0
    rh, rw = region.shape[:2]
    mask, hsv = _bright_mask(region)
    cover = float(mask.mean())
    # 没有按钮时整片暗（覆盖率≈0）。
    # 注意这里不设覆盖率上限：用户按 purpose 给每个按钮单独框小区域时，
    # 按钮会填满整个区域（覆盖率接近 1），那是正常情况；
    # 大区域误把整屏当按钮时，会被下面的宽高比/尺寸约束挡掉。
    if cover < 0.012:
        return []
    Hh = hsv[:, :, 0].astype(int)
    S = hsv[:, :, 1].astype(int)

    # ① 先按行分层（不同项目可能有第二排按钮）
    row_prof = mask.sum(axis=1)
    row_runs = _runs_of(row_prof, max(4, row_prof.max() * 0.12),
                        min_len=max(8, int(rh * 0.20)))
    cands = []
    for (ry1, ry2) in row_runs:
        band = mask[ry1:ry2 + 1, :]
        col_prof = band.sum(axis=0)
        if col_prof.max() <= 0:
            continue
        # ② 行内按列投影切出每个按钮（光晕交界处会形成凹谷）
        col_runs = _runs_of(col_prof, max(6, col_prof.max() * 0.28),
                            min_len=max(16, int(rh * 0.18)))
        for (cx1, cx2) in col_runs:
            if cx2 - cx1 + 1 < max(16, int(rh * 0.18)):
                continue
            # ③ 列区间内再收窄 y，得到真实 bbox
            sub = band[:, cx1:cx2 + 1]
            sub_rows = sub.sum(axis=1)
            yy = _runs_of(sub_rows, max(2, sub_rows.max() * 0.15), min_len=6)
            if not yy:
                continue
            yy.sort(key=lambda t: t[1] - t[0], reverse=True)
            by1, by2 = ry1 + yy[0][0], ry1 + yy[0][1]
            bw = cx2 - cx1 + 1
            bh = by2 - by1 + 1
            if bw < 16 or bh < 16:
                continue
            # 按钮本体有下限尺寸：实测真按钮 min(w,h) ≥ 114（区域高 256），
            # 而牌面/桌面亮斑的误检块只有 ~60，据此挡掉
            min_dim = max(20, int(rh * 0.28))
            if min(bw, bh) < min_dim:
                continue
            ratio = bw / float(bh)
            # 按钮接近圆形/方形；放宽到能容纳略扁的矩形按钮
            if not (0.45 <= ratio <= 2.4):
                continue
            sel = mask[by1:by2 + 1, cx1:cx2 + 1] > 0
            if sel.sum() < 40:
                continue
            # 实心度：按钮本体是实心块，文字镂空也不会太低
            fill = float(sel.mean())
            if fill < 0.45:
                continue
            hue = int(np.median(Hh[by1:by2 + 1, cx1:cx2 + 1][sel]))
            sat = int(np.median(S[by1:by2 + 1, cx1:cx2 + 1][sel]))
            group, kind = _classify_button_hue(hue, sat)
            cands.append({
                "cx": x1 + (cx1 + cx2) // 2,
                "cy": y1 + (by1 + by2) // 2,
                "x1": x1 + cx1, "y1": y1 + by1,
                "x2": x1 + cx2, "y2": y1 + by2,
                "w": bw, "h": bh,
                "area": int(sel.sum()),
                "hue": hue, "sat": sat,
                "group": group, "kind": kind,
            })
    cands.sort(key=lambda c: (c["cy"] // max(1, int(rh * 0.3)), c["cx"]))
    return cands


def find_all_buttons(im, area=None):
    """同 find_button_candidates，但给出可读名字（同色多个时按 x 顺序命名）。

    用于「提取模版 → 操作提取」页签：要把屏幕上所有按钮列出来让用户逐个标注，
    不能像 find_action_buttons 那样每种颜色只留一个。

    Returns: list of dict，额外带 "name" 键
    """
    cands = find_button_candidates(im, area)
    # 金色组（杠/碰同色）按画面左右顺序分配名字：
    #   【确定规则】左边的是「杠」，右边的是「碰」。
    # 用纯 cx 排序而不是 (cy, cx)，保证即使两排按钮也遵循"左→右"。
    gold = [c for c in cands if c["kind"] == "gold"]
    gold.sort(key=lambda c: c["cx"])
    if len(gold) == 1:
        gold[0]["name"] = BUTTON_GOLD_SINGLE
    else:
        for i, c in enumerate(gold):
            c["name"] = BUTTON_GOLD_ORDER[i] if i < len(BUTTON_GOLD_ORDER) else "gold_%d" % (i + 1)
    for c in cands:
        if "name" in c:
            continue
        if c["group"] == "gray":
            c["name"] = BUTTON_GRAY_NAME
        elif c["kind"] == "fixed":
            c["name"] = c["group"]
        else:
            c["name"] = "btn_%d" % (c["cx"] // 10)
    return cands


def find_action_buttons(im: "np.ndarray", area: "np.ndarray" = None):
    """在指定区域里找出麻将操作按钮（胡/杠/碰/吃/过）。

    做法：亮度 mask → 行/列投影切出每个按钮 → 按主色分组命名。
    「杠」「碰」色相完全一样，靠行内 x 顺序区分（该游戏固定左→右：
    胡、杠、碰、过）。

    Returns: {按钮名: (cx, cy, 面积像素数)}
    """
    found = {}
    for c in find_all_buttons(im, area):
        name = c["name"]
        # 同色多个候选时保留面积最大的那个，避免小噪点覆盖
        if name in found and found[name][2] >= c["area"]:
            continue
        found[name] = (c["cx"], c["cy"], c["area"])
    return found

def find_colored_button(im: "np.ndarray", area: "np.ndarray" = None):
    """在指定区域里找出最显眼的"彩色按钮"（不要求圆形）。

    用于「继续游戏」这类矩形按钮：取区域内面积最大的高饱和大色块，
    返回其中心坐标。找不到返回 None。
    """
    import cv2
    import numpy as np
    if im is None or im.size == 0:
        return None
    if area is not None:
        x1, y1, x2, y2 = [int(v) for v in area]
        x1 = max(0, x1); y1 = max(0, y1)
        x2 = min(im.shape[1], x2); y2 = min(im.shape[0], y2)
        if x2 - x1 < 8 or y2 - y1 < 8:
            return None
        region = im[y1:y2, x1:x2]
    else:
        region = im
        x1 = y1 = 0
    hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
    S = hsv[:, :, 1].astype(int)
    V = hsv[:, :, 2].astype(int)
    vivid = ((S > 90) & (V > 110)).astype(np.uint8)
    if vivid.sum() < 80:
        return None
    vivid = cv2.morphologyEx(vivid, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    n, _labels, stats, cent = cv2.connectedComponentsWithStats(vivid, 8)
    total = float(region.shape[0] * region.shape[1])
    best = None
    for i in range(1, n):
        a = stats[i, cv2.CC_STAT_AREA]
        bw = stats[i, cv2.CC_STAT_WIDTH]
        bh = stats[i, cv2.CC_STAT_HEIGHT]
        if a < total * 0.02 or bw < 16 or bh < 10:
            continue
        ratio = bw / float(bh)
        if not (0.4 <= ratio <= 3.0):
            continue
        if best is None or a > best[2]:
            best = (x1 + int(cent[i][0]), y1 + int(cent[i][1]), a)
    return best


def find_vivid_blocks(im, area=None, min_area_frac=0.0015):
    """列出区域内**所有**高饱和色块（按钮候选），不像 find_colored_button 那样只留最大。

    Returns: list of dict(cx, cy, x, y, w, h, area)，坐标为原图坐标。
    """
    import cv2
    import numpy as np
    if im is None or im.size == 0:
        return []
    if area is not None:
        x1, y1, x2, y2 = [int(v) for v in area]
        x1 = max(0, x1); y1 = max(0, y1)
        x2 = min(im.shape[1], x2); y2 = min(im.shape[0], y2)
        if x2 - x1 < 8 or y2 - y1 < 8:
            return []
        region = im[y1:y2, x1:x2]
    else:
        region = im
        x1 = y1 = 0

    hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
    S = hsv[:, :, 1].astype(int)
    V = hsv[:, :, 2].astype(int)
    # 结算界面有 4 个按钮：申请解散(红)/查看牌桌(蓝灰)/分享一下(绿)/继续游戏(金)
    # "查看牌桌"是蓝灰色，饱和度较低（约 60-80），用 S>90 会漏掉它
    # 放宽到 S>60，配合 V>110 和宽高比过滤，仍能准确识别按钮
    vivid = ((S > 60) & (V > 110)).astype(np.uint8)
    if vivid.sum() < 80:
        return []
    vivid = cv2.morphologyEx(vivid, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    n, _labels, stats, cent = cv2.connectedComponentsWithStats(vivid, 8)
    total = float(region.shape[0] * region.shape[1])
    out = []
    for i in range(1, n):
        a = int(stats[i, cv2.CC_STAT_AREA])
        bw = int(stats[i, cv2.CC_STAT_WIDTH])
        bh = int(stats[i, cv2.CC_STAT_HEIGHT])
        if a < total * min_area_frac or bw < 16 or bh < 10:
            continue
        ratio = bw / float(bh)
        # 上限要放宽：真实结算界面按钮是 ~396x90（ratio 4.4），
        # 卡在 4.0 会把按钮本身滤掉。麻将牌约 80x110（ratio 0.7）由
        # find_button_row 的 min_aspect 负责排除。
        if not (0.3 <= ratio <= 8.0):
            continue
        out.append({
            "cx": x1 + int(cent[i][0]),
            "cy": y1 + int(cent[i][1]),
            "x": x1 + int(stats[i, cv2.CC_STAT_LEFT]),
            "y": y1 + int(stats[i, cv2.CC_STAT_TOP]),
            "w": bw, "h": bh, "area": a,
        })
    return out


def find_button_row(im, area=None, min_aspect=1.8, max_aspect=8.0):
    """找出屏幕上"同一排"的按钮，返回按 cx 升序的那一排（按钮数最多的行）。

    胡牌后的小局结算界面固定 4 个按钮，左→右依次是：
        申请解散 / 查看牌桌 / 分享一下 / 继续游戏

    **必须先按"扁宽长条"筛选**：结算界面上半部分是牌河，那一排麻将牌有
    十几张同行的高饱和小方块，数量比按钮多得多，不筛的话"取按钮最多的行"
    会锁到牌河上（实测：13 张牌 vs 4 个按钮，点在牌上）。
    按钮约 396x90（宽高比 4.4），麻将牌约 80x110（宽高比 0.73），
    用 min_aspect=1.8 就能干净切开。

    Returns: list of dict（按 cx 升序，最右 = 最后一个）；找不到返回 []。
    """
    blocks = find_vivid_blocks(im, area)
    if not blocks:
        return []

    # 只留"横向长条"：按钮是扁的，牌/头像/徽章接近方形或竖长
    blocks = [b for b in blocks
              if min_aspect <= (b["w"] / float(max(1, b["h"]))) <= max_aspect]
    if not blocks:
        return []

    # 按 cy 分行：与当前行 cy 均值相差小于"行高的一半"就算同一行
    blocks.sort(key=lambda b: b["cy"])
    rows = [[blocks[0]]]
    for b in blocks[1:]:
        cur = rows[-1]
        ref = sum(x["cy"] for x in cur) / float(len(cur))
        tol = max(10.0, 0.5 * max(x["h"] for x in cur))
        if abs(b["cy"] - ref) <= tol:
            cur.append(b)
        else:
            rows.append([b])

    # 取按钮数最多的行；并列时取总面积大的（按钮行通常更"重"）
    rows.sort(key=lambda r: (len(r), sum(b["area"] for b in r)), reverse=True)
    best = rows[0]
    best.sort(key=lambda b: b["cx"])
    return best


def find_continue_button(im, area=None):
    """结算界面的「继续游戏」：同一排按钮里**最右边**那个。

    之前用的是 find_colored_button（只取面积最大的色块），实测会点成
    「查看牌桌」—— 因为四个按钮里谁的色块最大就点谁，跟位置无关。

    Returns: (cx, cy, 该行按钮数) 或 None
    """
    row = find_button_row(im, area)
    if not row:
        return None
    right = row[-1]
    return (right["cx"], right["cy"], len(row))

# ---------------------------------------------------------------------------
# 按钮模版匹配（用用户提取的按钮图案精确匹配）
# ---------------------------------------------------------------------------

def load_button_templates():
    """加载用户提取的按钮模版。

    Returns: {key: gray_template} 如 {"hu": ndarray, "pong": ndarray}
    """
    import os
    import cv2
    import json
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "templates", "mahjong", "buttons")
    out = {}
    meta_path = os.path.join(base, "buttons.json")
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
    except Exception:
        meta = {}
    for fname in os.listdir(base) if os.path.isdir(base) else []:
        if not fname.lower().endswith(".png"):
            continue
        key = meta.get(fname, {}).get("key") or fname[:-4]
        path = os.path.join(base, fname)
        img = cv2.imread(path)
        if img is not None:
            out[key] = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return out


def _match_templates_at_scales(gray, x1, y1, templates, threshold, scales):
    """在若干尺度上匹配模板，返回 {key: (cx, cy, conf)}。

    **每个模板独立取最佳**（不是找到一个就停）：
        否则「碰」模板先命中就会挡住「杠」的检测，
        导致明明有模板能区分碰/杠，却退化成用手牌反证（实测 15:12）。
    """
    import cv2
    out = {}
    if gray is None or gray.size == 0:
        return out
    gh, gw = gray.shape[:2]
    for key, tpl in (templates or {}).items():
        if tpl is None:
            continue
        best_conf = -1.0
        best_pos = None
        for scale in scales:
            nw = int(round(tpl.shape[1] * scale))
            nh = int(round(tpl.shape[0] * scale))
            if nw < 8 or nh < 5:
                continue
            if nh >= gh or nw >= gw:
                continue
            try:
                if abs(scale - 1.0) < 1e-6:
                    t2 = tpl
                else:
                    t2 = cv2.resize(tpl, (nw, nh),
                                    interpolation=cv2.INTER_AREA)
                res = cv2.matchTemplate(gray, t2, cv2.TM_CCOEFF_NORMED)
            except Exception:
                continue
            _mn, mx, _ml, ml = cv2.minMaxLoc(res)
            if mx > best_conf:
                best_conf = float(mx)
                best_pos = (x1 + ml[0] + nw // 2, y1 + ml[1] + nh // 2)
        if best_conf >= threshold and best_pos is not None:
            out[key] = (best_pos[0], best_pos[1], best_conf)
    return out


def match_button_templates(img, area=None, templates=None, threshold=0.7, scales=None):
    """用按钮模版在指定区域做匹配（两阶段：先原尺度，落空再扫多尺度）。

    **为什么需要多尺度**：模板是按某张截图的按钮实际像素裁的。
    若运行时的截图分辨率不同（例如提取用 2340×1080 原图、
    机器人跑 scrcpy 1920×888），按钮像素尺寸会差约 1.2 倍，
    单尺度匹配直接对不上（实测得分从 0.95 掉到 0.5 以下）。

    **为什么要两阶段**：多尺度全扫实测约 310 ms/次，而机器人探测周期只有 2 秒，
    太重。绝大多数情况下模板与画面同分辨率，只扫 1.0 即可（约 29 ms）；
    只有当全部模板都没命中时，才怀疑是分辨率不一致，再付出多尺度的代价。

    Returns: {key: (cx, cy, conf)}
    """
    import cv2
    if templates is None:
        templates = load_button_templates()
    if not templates:
        return {}
    if img is None or img.size == 0:
        return {}
    if area is not None:
        x1, y1, x2, y2 = [int(v) for v in area]
        x1 = max(0, x1); y1 = max(0, y1)
        x2 = min(img.shape[1], x2); y2 = min(img.shape[0], y2)
        if x2 - x1 < 8 or y2 - y1 < 8:
            return {}
        region = img[y1:y2, x1:x2]
    else:
        region = img
        x1 = y1 = 0
    try:
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
    except Exception:
        gray = region

    # 阶段 1：原尺度快扫（阈值严格，避免误报）
    found = _match_templates_at_scales(gray, x1, y1, templates, threshold, (1.0,))

    # 阶段 2：多尺度重扫，**与阶段 1 合并**。
    #
    # 关键（用户 15:12 反馈）：碰/杠**有模板能区分**，
    # 不能因为「碰」先命中就挡掉「杠」的检测 ——
    # 那样会退化成用手牌反证，而反证在补杠场景会判错。
    #
    # 实测多尺度最佳：pong conf=0.728 @0.80、gang conf=0.611 @0.70
    # 所以多尺度阶段用**更宽松的阈值**（0.58），两个模板都能被检出，
    # 再由后续逻辑比较 conf 决定用哪个。
    if scales is None:
        scales = (0.55, 0.62, 0.68, 0.72, 0.78, 0.85, 0.92, 1.0, 1.12)
    relaxed = min(threshold, 0.58)
    found2 = _match_templates_at_scales(gray, x1, y1, templates, relaxed, scales)
    for k, v in found2.items():
        # 单尺度命中的优先级更高（同尺度时更可信）
        if k not in found or v[2] > found[k][2]:
            found[k] = v
    return found
