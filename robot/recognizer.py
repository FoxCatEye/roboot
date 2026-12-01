# -*- coding: utf-8 -*-
"""MahjongRecognizer：从模拟器截图中识别麻将牌面，返回 GameSnapshot。

识别流程：
    1. 根据项目 ui_regions 定义的区域（手牌区、牌河区），裁剪出各区域 ROI。
    2. 对每个 ROI 逐张模板匹配（自动缩放模板匹配尺寸），找到所有可见牌。
    3. 将匹配结果组装为 GameSnapshot。

模板目录：
    robot/templates/mahjong/pai_zhang/{wan,tiao,tong}/*.png

依赖：
    - CVMatcher：OpenCV 模板匹配
"""
from __future__ import annotations

import logging
import os
import json
from typing import Dict, List, Optional, Tuple

from robot.paths import locate_template_dir

import cv2
import numpy as np

from robot.engine.state import GameSnapshot

logger = logging.getLogger(__name__)

# 模板文件名 → kind 映射
# kind = suit * 9 + (rank - 1)
# suit: 0=万, 1=条, 2=筒
_TEMPLATE_MAP = {
    "1wan": 0, "2wan": 1, "3wan": 2, "4wan": 3, "5wan": 4,
    "6wan": 5, "7wan": 6, "8wan": 7, "9wan": 8,
    "1tiao": 9, "2tiao": 10, "3tiao": 11, "4tiao": 12, "5tiao": 13,
    "6tiao": 14, "7tiao": 15, "8tiao": 16, "9tiao": 17,
    "1tong": 18, "2tong": 19, "3tong": 20, "4tong": 21, "5tong": 22,
    "6tong": 23, "7tong": 24, "8tong": 25, "9tong": 26,
}


def _kind_from_filename(filename: str) -> Optional[int]:
    """根据文件名解析 kind（0-26）。"""
    basename = os.path.splitext(os.path.basename(filename).lower())[0]
    for key, kind in _TEMPLATE_MAP.items():
        if key in basename:
            return kind
    return None


class MahjongRecognizer:
    """麻将牌面识别器。

    模板目录默认在 robot/templates/mahjong/pai_zhang/，
    包含 wan/、tiao/、tong/ 三个子目录，每个目录下 1-9 的牌模板。

    识别时自动尝试多个缩放比例，以匹配不同分辨率/游戏界面的牌尺寸。
    """

    def __init__(self, cv_matcher, template_dir: Optional[str] = None,
                 threshold: float = 0.5,
                 scales: Optional[List[float]] = None):
        """
        Args:
            cv_matcher: CVMatcher 实例
            template_dir: 模板根目录，默认 robot/templates/mahjong/pai_zhang/
            threshold: 模板匹配阈值（默认 0.5，较低以匹配不同风格的牌）
            scales: 模板缩放比例列表
        """
        self.cv = cv_matcher
        self.threshold = threshold
        self.scales = scales or [0.4, 0.5, 0.6, 0.7, 0.8]
        # 出牌提示（"请出牌"）检测参数：
        #   提示模板通常很小，相关系数容易在背景上虚高，所以用独立的高阈值，
        #   并要求模板本身有明显纹理（灰度标准差），否则判为无效模板直接忽略。
        # 提示类模版通常很小，且不同模拟器缩放比例不同，故用多尺度匹配。
        # 阈值取 0.70：有提示时实测 0.77~0.88，无提示时 < 0.55。
        self.prompt_threshold = 0.70
        self.prompt_scales = (0.70, 0.80, 0.90, 1.00, 1.10, 1.20, 1.30, 1.40)
        self.prompt_min_std = 8.0
        self._warned_prompts = set()  # 已告警过的无效提示模板，避免每轮刷屏

        # 模板目录（打包后优先用 exe 同级的 templates/）
        if template_dir is None:
            template_dir = locate_template_dir()

        self.template_dir = template_dir
        self.last_image_size: Tuple[int, int] = (0, 0)  # 最近一次截图 (w, h)
        self._templates: Dict[int, str] = {}  # kind -> path
        self._templates_cache: Dict[int, cv2.Mat] = {}  # kind -> 原始模板
        self._kind_threshold: Dict[int, float] = {}  # kind -> 自定义阈值（pai_zhang.json）
        self._load_templates()

    def _load_templates(self) -> None:
        """从模板目录加载所有麻将牌模板。"""
        if not os.path.exists(self.template_dir):
            logger.warning("模板目录不存在: %s", self.template_dir)
            return

        for suit_dir in ["wan", "tiao", "tong"]:
            sub_dir = os.path.join(self.template_dir, suit_dir)
            if not os.path.exists(sub_dir):
                continue
            for fname in os.listdir(sub_dir):
                if not fname.endswith(".png"):
                    continue
                kind = _kind_from_filename(fname)
                if kind is not None:
                    path = os.path.join(sub_dir, fname)
                    if kind not in self._templates:
                        self._templates[kind] = path
                        # 预加载模板图片
                        tmpl = cv2.imread(path)
                        if tmpl is not None:
                            self._templates_cache[kind] = tmpl

        logger.info("已加载 %d 张麻将牌模板 (目录: %s)",
                    len(self._templates), self.template_dir)

        # 加载每张牌的自定义阈值（pai_zhang.json，用户在「牌张模版」页签可调）。
        # 未设置时回退到全局 self.threshold，因此默认行为不变。
        self._kind_threshold = {}
        try:
            meta_path = os.path.join(self.template_dir, "pai_zhang.json")
            if os.path.isfile(meta_path):
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f) or {}
                for fn, info in meta.items():
                    kind = _kind_from_filename(fn)
                    if kind is None:
                        continue
                    try:
                        thr = float((info or {}).get("threshold"))
                    except Exception:
                        continue
                    if 0.0 < thr <= 1.0:
                        self._kind_threshold[kind] = thr
        except Exception:
            self._kind_threshold = {}

    def recognize(self, screenshot_path: str,
                  ui_regions: Optional[dict] = None,
                  n_melds: int = 0) -> Optional[GameSnapshot]:
        """从截图中识别牌局，返回 GameSnapshot。

        Args:
            n_melds: 本局自家已有副露（碰/杠）数量。
                副露显示在手牌区**最左侧**、尺寸比手牌小一圈，
                模板匹配可能认得出、也可能认不出。用期望张数兜底两种情形：
                  - 副露没被识别 → 张数正好，无需处理
                  - 副露被识别进来 → 多出来的张数就是副露，从最左边切掉
        """
        if not os.path.exists(screenshot_path):
            logger.error("截图不存在: %s", screenshot_path)
            return None

        if ui_regions is None:
            ui_regions = {}

        img = cv2.imread(screenshot_path)
        if img is None:
            logger.error("无法读取截图: %s", screenshot_path)
            return None
        img_h, img_w = img.shape[:2]
        self.last_image_size = (img_w, img_h)

        hand_roi = self._parse_roi(ui_regions.get("hand_area"), img_w, img_h)
        discard_rois = []
        for area in ui_regions.get("discard_areas", []):
            roi = self._parse_roi(area, img_w, img_h)
            if roi:
                discard_rois.append(roi)

        hand_tiles = []
        if hand_roi:
            hand_tiles = self._find_tiles_in_roi(img, hand_roi)

        # 副露（碰/杠）剔除：副露在手牌区最左侧，尺寸比手牌小一圈。
        # 期望手牌数 = 14 - 3n（最少 2）。识别数多出来的部分就是副露，
        # 从最左边切掉；识别数正好（副露没被认出来）则不动。
        n_melds_i = int(n_melds or 0)
        expect_n = max(2, 14 - 3 * n_melds_i)
        # 识别张数不足（最右一张"刚摸的牌"常因摸牌动画/边缘使模板分低于阈值，
        # 实测最右二筒分数仅 0.37 < 0.5 被漏掉），降阈值重试一次补上。
        if hand_tiles and len(hand_tiles) < expect_n:
            try:
                old_thr = self.threshold
                self.threshold = 0.38
                low = self._find_tiles_in_roi(img, hand_roi)
                self.threshold = old_thr
                if len(low) > len(hand_tiles):
                    logger.info("手牌识别张数不足（%d<期望%d），降阈值重试识别到 %d 张",
                                len(hand_tiles), expect_n, len(low))
                    hand_tiles = low
            except Exception:
                self.threshold = old_thr
        if n_melds_i > 0 and len(hand_tiles) > expect_n:
            extra = len(hand_tiles) - expect_n
            logger.info("手牌区识别到 %d 张，期望 %d 张（%d 个副露）："
                        "左侧 %d 张判为副露已剔除",
                        len(hand_tiles), expect_n, n_melds_i, extra)
            hand_tiles = hand_tiles[extra:]

        discard_tiles = []
        for roi in discard_rois:
            tiles = self._find_tiles_in_roi(img, roi)
            discard_tiles.extend(tiles)

        if not hand_tiles:
            logger.warning("未识别到手牌")
            return None

        # 手牌保持从左到右的物理顺序（便于定位点击坐标）
        hand_kinds = [t["kind"] for t in hand_tiles]
        hand_boxes = [tuple(t["box"]) for t in hand_tiles]
        # 花色（由图案结构特征判定，不依赖模板）
        hand_suits = [t.get("suit") for t in hand_tiles]
        hand_suit_conf = [bool(t.get("suit_confident", False)) for t in hand_tiles]
        discard_kinds = sorted(t["kind"] for t in discard_tiles)

        # 满张（含刚摸的那张）时，最右边一张视为刚摸到的牌。
        # 有副露时满张是 14-3n（11/8/5/2），同样满足 %3==2。
        drawn = hand_kinds[-1] if len(hand_kinds) == expect_n else None

        snapshot = GameSnapshot(
            hand_suits=hand_suits,
            hand_suit_confident=hand_suit_conf,
            hand=hand_kinds,
            hand_boxes=hand_boxes,
            drawn=drawn,
            discards={0: discard_kinds},
            wall_remain=0,
            seat=0,
            round_index=1,
        )
        return snapshot

    # ------------------------------------------------------------------
    # 出牌提示（"请出牌"）检测
    # ------------------------------------------------------------------

    PROMPT_DIRNAME = os.path.join("mahjong", "prompt")
    OTHERS_DIRNAME = os.path.join("mahjong", "others")

    def _others_dir(self) -> str:
        """其他模版目录：robot/templates/mahjong/others。"""
        return os.path.join(os.path.dirname(self.template_dir), "others")

    def load_others_meta(self) -> Dict[str, dict]:
        """读取其他模版元数据 {文件名: {desc, created, size, std}}。"""
        meta_path = os.path.join(self._others_dir(), "others.json")
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                return json.load(f) or {}
        except Exception:
            return {}

    def _prompt_templates(self) -> List[str]:
        """列出所有"提示类"模版。

        来源：
            1. 旧的 robot/templates/mahjong/prompt/*.png（兼容）
            2. robot/templates/mahjong/others/*.png 中，描述含"出牌"的模版
        """
        out: List[str] = []

        old_dir = os.path.join(os.path.dirname(self.template_dir), "prompt")
        if os.path.isdir(old_dir):
            for fn in sorted(os.listdir(old_dir)):
                if fn.lower().endswith(".png"):
                    out.append(os.path.join(old_dir, fn))

        others_dir = self._others_dir()
        if os.path.isdir(others_dir):
            meta = self.load_others_meta()
            for fn in sorted(os.listdir(others_dir)):
                if not fn.lower().endswith(".png"):
                    continue
                desc = str((meta.get(fn) or {}).get("desc", ""))
                if "出牌" in desc or "轮到我" in desc:
                    out.append(os.path.join(others_dir, fn))
        return out

    def _rect_to_roi(self, screenshot_path: str, rect) -> Optional[list]:
        """把相对比例区域 [x1,y1,x2,y2] 换成本次截图的像素 ROI [x1,y1,x2,y2]。

        注意 RegionStore 存的 rect 是 **(x1,y1,x2,y2)**，不是 (x,y,w,h)。
        早期 find_turn_prompt 把它当 (x,y,w,h) 用，算出来的 ROI 底部/右侧会超出
        图片边界（靠 min() 截断才没崩），实际框选范围是错的。这里统一修正。
        """
        if not rect or len(rect) < 4:
            return None
        try:
            img = cv2.imread(screenshot_path)
            if img is None:
                return None
            ih, iw = img.shape[:2]
            x1 = int(float(rect[0]) * iw); y1 = int(float(rect[1]) * ih)
            x2 = int(float(rect[2]) * iw); y2 = int(float(rect[3]) * ih)
            x1, x2 = sorted([max(0, x1), min(iw, x2)])
            y1, y2 = sorted([max(0, y1), min(ih, y2)])
            if x2 - x1 < 4 or y2 - y1 < 4:
                return None
            return [x1, y1, x2, y2]
        except Exception:
            return None

    def other_templates(self) -> Dict[str, dict]:
        """「其他模版」清单：{名字(不含扩展名): 元数据}。"""
        out = {}
        for fn, meta in (self.load_others_meta() or {}).items():
            base = os.path.splitext(fn)[0]
            out[base] = meta or {}
        return out

    def other_template_region(self, name: str) -> str:
        """某个「其他模版」绑定的识别区域 key（空串表示不限定区域）。"""
        base = os.path.splitext(os.path.basename(str(name)))[0]
        meta = self.other_templates().get(base) or {}
        return (meta.get("region") or "").strip()

    def match_other_template(self, screenshot_path: str, name: str,
                             region_rect=None, threshold: float = 0.7
                             ) -> Optional[dict]:
        """按名字匹配「其他模版」目录里的模版。

        用途：结算兜底流程用的 jiesuan / zailiayiju / tongyi / zhunbei 等，
        它们都在「其他模版」里，靠名字直接取用。

        Args:
            name: 模版名（jiesuan / zhunbei …，带不带 .png 都行）
            region_rect: 相对比例 [x1,y1,x2,y2]；None 时使用模版**绑定的识别区域**
            threshold: 匹配阈值

        Returns: {"template", "x", "y", "conf"} 或 None
        """
        if not screenshot_path or not os.path.exists(screenshot_path):
            return None
        base = os.path.splitext(os.path.basename(str(name)))[0]
        path = os.path.join(self._others_dir(), base + ".png")
        if not os.path.exists(path):
            return None
        if not self._is_template_meaningful(path):
            return None

        if region_rect is None:
            key = self.other_template_region(base)
            if key:
                try:
                    from robot.region_store import RegionStore
                    region_rect = RegionStore().get_rect(key)
                except Exception:
                    region_rect = None
        roi = self._rect_to_roi(screenshot_path, region_rect)

        m = self._match_multiscale(screenshot_path, path, roi)
        if not m:
            return None
        if float(m.get("conf", 0.0)) < float(threshold):
            return None
        out = dict(m)
        out["template"] = base + ".png"
        return out

    def find_turn_prompt(self, screenshot_path: str,
                         area: Optional[list] = None) -> Optional[dict]:
        """在截图中查找"请出牌"等提示模板。

        Args:
            area: 相对比例 [x1,y1,x2,y2]（RegionStore 的 rect 格式）

        Returns: {"template": 文件名, "x":.., "y":.., "conf":..} 或 None
        """
        if not screenshot_path or not os.path.exists(screenshot_path):
            return None
        roi = self._rect_to_roi(screenshot_path, area)
        templates = self._prompt_templates()
        if not templates:
            # 用户要求：只使用用户学习的提示模版，不用内置黄色文字检测。
            # 未学习任何提示模版时无法检测，直接返回 None（不误报）。
            logger.info("未学习任何「请出牌」提示模版，无法检测（已禁用内置黄色检测）")
            return None
        best = None
        for tpl in templates:
            # 模板质量校验：几乎纯色的模板（如误框到背景）必然误报，直接跳过
            if not self._is_template_meaningful(tpl):
                continue
            m = self._match_multiscale(screenshot_path, tpl, roi)
            if m and (best is None or m["conf"] > best["conf"]):
                m = dict(m)
                m["template"] = os.path.basename(tpl)
                best = m
        # 用户要求：模版不匹配时直接返回 None，不退回内置黄色文字检测。
        return best

    def detect_prompt_text(self, screenshot_path: str,
                           area: Optional[list] = None) -> Optional[dict]:
        """内置检测：画面中下部的绿色发光提示文字（如「请出牌」）。

        依据游戏 UI 特征而非模版，因此不受模拟器缩放比例影响。
        """
        if not screenshot_path or not os.path.exists(screenshot_path):
            return None
        img = cv2.imread(screenshot_path)
        if img is None:
            return None
        found = self.locate_prompt_text(img, area)
        if not found:
            return None
        x, y, w, h = found
        ratio = w / float(h)
        conf = 0.9 if 4.0 <= ratio <= 7.0 else 0.75
        return {
            "template": "<yellow_text>",
            "conf": conf,
            "x": int(x + w // 2),
            "y": int(y + h // 2),
            "box": (x, y, x + w, y + h),
        }

    @staticmethod
    def locate_prompt_text(img: "np.ndarray",
                           area: Optional[list] = None):
        """定位画面中的黄色/金色提示文字（如「请出牌」），返回 (x, y, w, h) 或 None。

        实测该文字色相约 56°（OpenCV H≈28），饱和度不高（中位 57~62），
        亮度很高（中位 183~221），所以阈值取 H 15~45 / S>=35 / V>=150。
        """
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        # 主区：黄色/金色
        m1 = cv2.inRange(hsv, (15, 35, 150), (45, 255, 255))
        # 宽容区：偏黄绿或偏橙的边缘像素
        m2 = cv2.inRange(hsv, (10, 25, 170), (55, 255, 255))
        mask = cv2.bitwise_or(m1, m2)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 15), np.uint8))
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        H, W = img.shape[:2]
        area_roi = None
        if area and len(area) >= 4:
            try:
                area_roi = (int(area[0] * W), int(area[1] * H),
                            int(area[2] * W), int(area[3] * H))
            except Exception:
                area_roi = None

        best = None
        for c in cnts:
            x, y, w, h = cv2.boundingRect(c)
            if w < 30 or h < 8:
                continue
            ratio = w / float(h)
            if not (3.0 <= ratio <= 9.0):
                continue
            rel_h = h / float(H)
            if not (0.010 <= rel_h <= 0.032):
                continue
            rel_y = (y + h / 2.0) / float(H)
            if not (0.55 <= rel_y <= 0.85):
                continue
            if area_roi:
                cx, cy = x + w / 2.0, y + h / 2.0
                if not (area_roi[0] <= cx <= area_roi[2] and area_roi[1] <= cy <= area_roi[3]):
                    continue
            score = w * h
            if best is None or score > best[0]:
                best = (score, x, y, w, h)
        if best is None:
            return None
        _s, x, y, w, h = best
        return (x, y, w, h)

    def _match_multiscale(self, screenshot_path: str, tpl_path: str,
                          roi: Optional[list] = None) -> Optional[dict]:
        """多尺度模版匹配。

        不同模拟器的截图比例不同（1920x888 / 1920x1080），同一 UI 元素
        在画面里的像素尺寸也不同，所以要按多个缩放比例各匹配一次取最优。
        """
        try:
            img = cv2.imread(screenshot_path)
            tpl = cv2.imread(tpl_path)
        except Exception:
            return None
        if img is None or tpl is None:
            return None

        if roi and len(roi) >= 4:
            x1, y1, x2, y2 = [int(v) for v in roi[:4]]
            x1 = max(0, x1); y1 = max(0, y1)
            x2 = min(img.shape[1], x2); y2 = min(img.shape[0], y2)
            crop = img[y1:y2, x1:x2]
            ox, oy = x1, y1
        else:
            crop = img
            ox, oy = 0, 0
        if crop.size == 0:
            return None

        th, tw = tpl.shape[:2]
        best = None
        for scale in self.prompt_scales:
            nw, nh = int(round(tw * scale)), int(round(th * scale))
            if nw < 8 or nh < 5:
                continue
            if crop.shape[1] < nw or crop.shape[0] < nh:
                continue
            t2 = cv2.resize(tpl, (nw, nh), interpolation=cv2.INTER_AREA)
            try:
                res = cv2.matchTemplate(crop, t2, cv2.TM_CCOEFF_NORMED)
            except Exception:
                continue
            _minv, maxv, _minl, maxl = cv2.minMaxLoc(res)
            if best is None or maxv > best["conf"]:
                best = {
                    "conf": float(maxv),
                    "x": int(ox + maxl[0] + nw // 2),
                    "y": int(oy + maxl[1] + nh // 2),
                    "scale": scale,
                    "w": nw,
                    "h": nh,
                }
        if best is None or best["conf"] < self.prompt_threshold:
            return None
        return best

    def _is_template_meaningful(self, tpl_path: str) -> bool:
        """判断提示模板是否有足够纹理（避免纯色块导致误匹配）。"""
        try:
            img = cv2.imread(tpl_path)
            if img is None:
                return False
            g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            std = float(g.std())
            if std < self.prompt_min_std:
                key = tpl_path
                if key not in self._warned_prompts:
                    self._warned_prompts.add(key)
                    logger.warning(
                        "提示模板纹理过弱（std=%.1f < %.1f），已忽略: %s "
                        "（请用「学习提示」重新框选，确保框住「请出牌」文字）",
                        std, self.prompt_min_std, os.path.basename(tpl_path))
                return False
            return True
        except Exception:
            return False

    def _parse_roi(self, area: Optional[list],
                   img_w: int, img_h: int) -> Optional[Tuple[int, int, int, int]]:
        """将相对坐标区域转为绝对像素坐标。"""
        if not area or len(area) < 4:
            return None
        try:
            x = int(area[0] * img_w)
            y = int(area[1] * img_h)
            w = int(area[2] * img_w)
            h = int(area[3] * img_h)
            return (max(0, x), max(0, y), x + w, y + h)
        except Exception:
            return None

    def diff_hand_region(self, shot_a: str, shot_b: str,
                          ui_regions: dict = None,
                          col_thresh: float = 0.03):
        """粗比两张截图的手牌区，找出"哪些横向片段发生了变化"。

        思路（用户方案：先找不同，再只识别不同处）：
          1. 裁出手牌区，缩放到固定高度后做逐列差分
          2. 把"变化量超过阈值"的连续列聚成若干"变化片段"
          3. 只返回这些片段的横向范围，由调用方决定要不要对这些位置做精确识别

        好处：出牌/碰杠只改动手牌区的一部分，没必要每次重认全部 14 张。

        Returns: dict {
            "changed": bool,          # 手牌区是否有变化
            "ratio": float,           # 变化列占比（0~1）
            "spans": [(x1,x2), ...],  # 变化片段的原图横向范围
            "roi": (x1,y1,x2,y2),     # 手牌区范围
        } 或 None（读图失败）
        """
        try:
            import cv2
            a = cv2.imread(shot_a)
            b = cv2.imread(shot_b)
            if a is None or b is None:
                return None
            ui_regions = ui_regions or {}
            ih, iw = a.shape[:2]
            roi = self._parse_roi(ui_regions.get("hand_area"), iw, ih)
            if not roi:
                # 没有配手牌区：退回整图下半部分
                roi = (0, int(ih * 0.72), iw, ih)
            x1, y1, x2, y2 = roi
            ca = a[y1:y2, x1:x2]
            cb = b[y1:y2, x1:x2]
            if ca.size == 0 or cb.size == 0 or ca.shape != cb.shape:
                return {"changed": True, "ratio": 1.0, "spans": [],
                        "roi": roi}
            ga = cv2.cvtColor(ca, cv2.COLOR_BGR2GRAY).astype("int16")
            gb = cv2.cvtColor(cb, cv2.COLOR_BGR2GRAY).astype("int16")
            # 逐列平均绝对差 → 每列一个变化强度
            col_diff = (abs(ga - gb).mean(axis=0)) / 255.0
            if col_diff.size == 0:
                return {"changed": False, "ratio": 0.0, "spans": [], "roi": roi}
            hot = col_diff > col_thresh
            ratio = float(hot.sum()) / float(hot.size)
            # 把连续的 hot 列聚成片段
            spans = []
            start = None
            for i, v in enumerate(hot):
                if v and start is None:
                    start = i
                elif not v and start is not None:
                    spans.append((x1 + start, x1 + i))
                    start = None
            if start is not None:
                spans.append((x1 + start, x1 + len(hot)))
            # 合并间隔很小的片段（避免一张牌被拆成多段）
            merged = []
            for s, e in spans:
                if merged and s - merged[-1][1] <= 6:
                    merged[-1] = (merged[-1][0], e)
                else:
                    merged.append((s, e))
            return {
                "changed": bool(merged),
                "ratio": ratio,
                "spans": merged,
                "roi": roi,
            }
        except Exception as ex:
            logger.debug("[差异比对] 失败：%s", ex)
            return None

    def _find_tiles_in_roi(self, img: np.ndarray,
                           roi: Tuple[int, int, int, int]) -> List[dict]:
        """在指定 ROI 内查找所有麻将牌。

        两阶段：
            1) 投影定位手牌：按列统计"亮色像素"（牌面是米白色，桌面是深色），
               把连续列聚成一张张牌，得到每张牌的横向位置
            2) 逐位比对：对每个位置，与全部牌种模板做归一化相关，取最高分

        这样比"全图滑窗 + 逐牌种去重"快一个数量级，也避免了
        分数略高的错牌挤掉正牌的问题。
        """
        x1, y1, x2, y2 = roi
        crop = img[y1:y2, x1:x2]
        crop_h, crop_w = crop.shape[:2]
        if crop_h < 10 or crop_w < 10:
            return []

        # 优先用模板峰值定位（亚像素最准，直接给出点数）
        located = self._locate_by_templates(crop)
        if located:
            out = []
            for conf, kind, px, py, nw, nh, suit, feat in located:
                out.append({
                    "kind": kind, "conf": conf, "suit": suit,
                    "cx": x1 + px + nw // 2, "cy": y1 + py + nh // 2,
                    "box": (x1 + px, y1 + py, x1 + px + nw, y1 + py + nh),
                })
            out.sort(key=lambda t: t["cx"])
            return out

        segments = self._locate_hand_segments(crop)
        if len(segments) < 6:
            # 定位失败：退回全图滑窗（慢但覆盖全）
            return self._match_tiles_global(crop, (x1, y1, x2, y2))
        # 只保留"完整牌"：宽度接近中位数的段，太窄的是被切碎的碎片
        widths = [b - a for a, b in segments]
        med_w = sorted(widths)[len(widths) // 2]
        segments = [(a, b) for a, b in segments if (b - a) >= med_w * 0.62]

        results = []
        for sx1, sx2 in segments:
            seg = crop[:, sx1:sx2]
            if seg.shape[0] < 10 or seg.shape[1] < 8:
                continue
            hit = self._best_kind_for_patch(seg)
            if hit is None:
                continue
            kind, conf = hit[0][0], hit[0][1]
            suit = hit[1] if len(hit) > 1 else None
            feat = hit[2] if len(hit) > 2 and hit[2] else {}
            item = {
                "kind": kind,
                "conf": conf,
                "suit": suit,
                "cx": x1 + (sx1 + sx2) // 2,
                "cy": y1 + seg.shape[0] // 2,
                "box": (x1 + sx1, y1, x1 + sx2, y1 + seg.shape[0]),
            }
            if feat:
                item["green_ratio"] = feat.get("green_ratio", 0.0)
                item["suit_name"] = feat.get("suit_name", "")
                item["suit_confident"] = bool(
                    feat.get("green_ratio", 0) < 0.012
                    or feat.get("tall_blocks_13", 0) >= 2
                    or feat.get("green_ratio", 0) >= 0.17)
            results.append(item)

        results.sort(key=lambda t: t["cx"])
        return results

    def _locate_by_templates(self, crop: np.ndarray):
        """用模板在条带图里定位每一张牌（亚像素精确，同时给出点数）。"""
        if not self._templates:
            return []
        try:
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        except Exception:
            return []
        h, w = gray.shape[:2]
        if h < 20 or w < 20:
            return []

        est_h = max(20, int(h * 0.92))
        cands = []
        for kind in sorted(self._templates):
            g = self._gray_template(kind)
            if g is None:
                continue
            th, tw = g.shape[:2]
            base = est_h / float(th)
            for fac in (0.92, 1.0, 1.08):
                sc = base * fac
                nh, nw = int(round(th * sc)), int(round(tw * sc))
                if nh < 16 or nw < 10 or nh > h or nw > w:
                    continue
                t2 = cv2.resize(g, (nw, nh), interpolation=cv2.INTER_AREA)
                try:
                    res = cv2.matchTemplate(gray, t2, cv2.TM_CCOEFF_NORMED)
                except Exception:
                    continue
                dil = cv2.dilate(res, np.ones((11, 11), np.uint8))
                _kind_thr = self._kind_threshold.get(kind, self.threshold)
                ys, xs = np.nonzero((res >= dil) & (res >= _kind_thr))
                for py, px in zip(ys, xs):
                    # 牌面有效性：亮像素占比过低说明落在桌面/间隙背景，
                    # 是模板误匹配（如「六万[间隙]2筒」间隙处误识别出牌面）。
                    # 实测真实牌面占比 >= 0.66，间隙虚假候选 ~0.37，取 0.50 安全。
                    patch = crop[py:py + nh, px:px + nw]
                    if patch.size == 0:
                        continue
                    pg = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
                    if float((pg > 140).mean()) < 0.50:
                        continue
                    cands.append((float(res[py, px]), kind, int(px), int(py), nw, nh))

        cands.sort(key=lambda t: -t[0])
        # 花色修正前置：在去重前先算修正分。
        # 若图案花色与模板花色明确冲突（如 2筒 处匹配到 2条），
        # 大幅降权，使同位置下正确花色的候选能胜出，而不是被原始分
        # 略高的错配模板挤掉（六万[间隙]2筒 误判为 2条 的根因）。
        corrected = []
        for conf, kind, px, py, nw, nh in cands:
            suit = None
            feat = {}
            try:
                from robot.suit_classifier import classify_suit
                patch = crop[py:py + nh, px:px + nw]
                suit, feat = classify_suit(patch)
            except Exception:
                pass
            tmpl_suit = kind // 9
            suit_conf = False
            if suit is not None:
                green = feat.get("green_ratio", 0.0)
                tall13 = feat.get("tall_blocks_13", 0)
                suit_conf = bool(
                    green < 0.012 and tall13 == 0 and feat.get("med_ratio", 1) < 0.85
                ) or bool(tall13 >= 2) or bool(
                    green >= 0.17 and feat.get("med_ratio", 1) >= 0.75)
            if suit_conf and suit != tmpl_suit:
                conf *= 0.35
            corrected.append((conf, kind, px, py, nw, nh, suit, feat))

        # 按修正分降序去重：同位置只保留修正分最高的候选。
        # 同位置出现不同 kind 时，修正分高者替换低者（如 2筒 顶掉 2条）。
        picked = []
        for conf, kind, px, py, nw, nh, suit, feat in sorted(corrected, key=lambda t: -t[0]):
            if len(picked) >= 14:
                break
            ccx, ccy = px + nw // 2, py + nh // 2
            replaced = False
            for i, (_c, _k, _px, _py, _nw, _nh, _s, _f) in enumerate(picked):
                if (abs(ccx - (_px + _nw // 2)) < nw * 0.6 and
                        abs(ccy - (_py + _nh // 2)) < nh * 0.5):
                    if conf > _c:
                        picked[i] = (conf, kind, px, py, nw, nh, suit, feat)
                    replaced = True
                    break
            if not replaced:
                picked.append((conf, kind, px, py, nw, nh, suit, feat))

        picked.sort(key=lambda t: t[2])
        return picked

    def _locate_hand_segments(self, crop: np.ndarray, n_tiles: int = 14):
        """在条带图中定位每一张牌的横向范围，返回 [(x1, x2), ...]。

        用「牌面之间的暗缝」切分：牌面是米白色（很亮），牌与牌之间有细窄的
        深色缝隙。把连续的低亮度列聚成缝隙，以缝隙中点为界切分。

        不用「均分」是因为手牌可能不是 13/14 张（13 张 + 右侧已出牌区），
        均分会导致整排错位。
        """
        try:
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        except Exception:
            return []
        h, w = gray.shape[:2]
        if h < 10 or w < 10:
            return []

        col_mean = gray.mean(axis=0)
        lo, hi = float(col_mean.min()), float(col_mean.max())
        if hi - lo < 20:
            return []
        thr = lo + (hi - lo) * 0.42
        dark = col_mean <= thr

        gaps = []
        st = None
        for i, d in enumerate(dark):
            if d and st is None:
                st = i
            elif not d and st is not None:
                gaps.append((st, i))
                st = None
        if st is not None:
            gaps.append((st, w))

        cuts = [(a + b) // 2 for a, b in gaps if b - a >= 1]
        merged = []
        for cp in cuts:
            if merged and cp - merged[-1] < 12:
                merged[-1] = (merged[-1] + cp) // 2
            else:
                merged.append(cp)

        bounds = [0] + merged + [w]
        segs = []
        for i in range(len(bounds) - 1):
            a, b = bounds[i], bounds[i + 1]
            if b - a >= 8:
                segs.append((a, b))
        return segs

    def _gray_template(self, kind: int):
        """取（并缓存）牌种模板的灰度图。"""
        cache = getattr(self, "_gray_cache", None)
        if cache is None:
            cache = {}
            self._gray_cache = cache
        if kind in cache:
            return cache[kind]
        tmpl = self._templates_cache.get(kind)
        if tmpl is None:
            return None
        try:
            g = cv2.cvtColor(tmpl, cv2.COLOR_BGR2GRAY)
        except Exception:
            return None
        cache[kind] = g
        return g

    def _scaled_gray_template(self, kind: int, target_h: int):
        """取按目标高度缩放后的灰度模板（按 (kind, 高度) 缓存，避免重复缩放）。"""
        cache = getattr(self, "_scaled_cache", None)
        if cache is None:
            cache = {}
            self._scaled_cache = cache
        key = (kind, target_h)
        if key in cache:
            return cache[key]
        g = self._gray_template(kind)
        if g is None:
            return None
        th, tw = g.shape[:2]
        nh = max(12, int(target_h))
        nw = max(10, int(round(tw * nh / float(th))))
        t2 = cv2.resize(g, (nw, nh), interpolation=cv2.INTER_AREA)
        cache[key] = t2
        return t2

    def _best_kind_for_patch(self, patch: np.ndarray):
        """识别一张牌：先按图案结构定花色，再在该花色的模板里比点数。

        花色用结构特征判定（不依赖模板），点数再用模板匹配。
        这样即使某个花色的模板与当前画面不符，花色也不会认错；
        同时把点数比较范围从 27 张缩到 9 张，误判概率大幅下降。
        """
        if not self._templates:
            return None
        ph, pw = patch.shape[:2]
        if ph < 12 or pw < 8:
            return None
        try:
            pg = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
        except Exception:
            pg = patch

        # 1) 花色：图案结构特征
        suit = None
        feat = {}
        try:
            from robot.suit_classifier import classify_suit
            suit, feat = classify_suit(patch)
        except Exception:
            suit = None

        # 2) 点数：只在该花色的模板里比
        candidates = [k for k in sorted(self._templates)
                      if suit is None or (k // 9) == suit]
        if not candidates:
            candidates = sorted(self._templates)

        # 每个 kind 取它自己的最佳分数，最后在同花色内选最高
        scores = {}
        for kind in candidates:
            g = self._gray_template(kind)
            if g is None:
                continue
            bv = 0.0
            for f in (0.88, 0.94, 1.0, 1.06, 1.12):
                target_h = int(round(ph * f))
                t2 = self._scaled_gray_template(kind, target_h)
                if t2 is None:
                    continue
                if t2.shape[0] > ph or t2.shape[1] > pw:
                    continue
                try:
                    res = cv2.matchTemplate(pg, t2, cv2.TM_CCOEFF_NORMED)
                except Exception:
                    continue
                v = float(res.max())
                if v > bv:
                    bv = v
            if bv > 0:
                scores[kind] = bv

        if not scores:
            return None
        best_kind = max(scores, key=lambda k: scores[k])
        best_conf = scores[best_kind]

        # 花色已知时放宽阈值：同花色内"最像"的那个就是答案
        if best_conf < self.threshold and suit is None:
            return None
        return (best_kind, best_conf), suit, feat

    def _match_tiles_global(self, crop: np.ndarray, roi) -> List[dict]:
        """兜底：全图滑窗匹配 + 全局贪心去重。"""
        x1, y1, x2, y2 = roi
        crop_h, crop_w = crop.shape[:2]
        est_tile_h = max(1.0, crop_h * 0.92)
        candidates = []
        for kind in sorted(self._templates):
            tmpl_orig = self._templates_cache.get(kind)
            if tmpl_orig is None:
                continue
            th_, tw_ = tmpl_orig.shape[:2]
            base_scale = est_tile_h / float(th_)
            for factor in (0.92, 1.0, 1.08):
                scale = base_scale * factor
                new_w, new_h = int(tw_ * scale), int(th_ * scale)
                if new_w < 12 or new_h < 16:
                    continue
                if crop_w < new_w or crop_h < new_h:
                    continue
                t2 = cv2.resize(tmpl_orig, (new_w, new_h), interpolation=cv2.INTER_AREA)
                try:
                    res = cv2.matchTemplate(crop, t2, cv2.TM_CCOEFF_NORMED)
                except Exception:
                    continue
                dil = cv2.dilate(res, np.ones((9, 9), np.uint8))
                peaks = (res >= dil) & (res >= self.threshold)
                ys, xs = np.nonzero(peaks)
                for py, px in zip(ys, xs):
                    conf = float(res[py, px])
                    if conf < self.threshold:
                        continue
                    bx, by = x1 + int(px), y1 + int(py)
                    candidates.append({
                        "kind": kind, "conf": conf,
                        "cx": bx + new_w // 2, "cy": by + new_h // 2,
                        "box": (bx, by, bx + new_w, by + new_h),
                    })

        candidates.sort(key=lambda t: -t["conf"])
        picked = []
        for cand in candidates:
            if len(picked) >= 14:
                break
            overlap = False
            for p in picked:
                if abs(cand["cx"] - p["cx"]) < 30 and abs(cand["cy"] - p["cy"]) < 30:
                    overlap = True
                    break
                pb = p["box"]
                ix = max(0, min(cand["box"][2], pb[2]) - max(cand["box"][0], pb[0]))
                iy = max(0, min(cand["box"][3], pb[3]) - max(cand["box"][1], pb[1]))
                if ix > 0 and iy > 0:
                    inter = float(ix * iy)
                    smaller = float(min((cand["box"][2]-cand["box"][0]) *
                                        (cand["box"][3]-cand["box"][1]),
                                        (pb[2]-pb[0]) * (pb[3]-pb[1])))
                    if smaller > 0 and inter / smaller > 0.45:
                        overlap = True
                        break
            if not overlap:
                picked.append(cand)
        picked.sort(key=lambda t: t["cx"])
        return [{"kind": t["kind"], "conf": t["conf"], "cx": t["cx"],
                 "cy": t["cy"], "box": t["box"]} for t in picked]
