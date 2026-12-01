# -*- coding: utf-8 -*-
"""TemplateLabeler：从截图提取牌面并手动标注，生成新模板。"""
from __future__ import annotations

import logging
import os
import json
from typing import Dict, List, Optional

import cv2
import numpy as np
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QComboBox, QMessageBox, QScrollArea, QWidget, QInputDialog
)
from PySide6.QtGui import QPixmap, QImage
from PySide6.QtCore import Qt, QSize

logger = logging.getLogger(__name__)

KIND_NAMES = {
    0: "1万", 1: "2万", 2: "3万", 3: "4万", 4: "5万",
    5: "6万", 6: "7万", 7: "8万", 8: "9万",
    9: "1条", 10: "2条", 11: "3条", 12: "4条", 13: "5条",
    14: "6条", 15: "7条", 16: "8条", 17: "9条",
    18: "1筒", 19: "2筒", 20: "3筒", 21: "4筒", 22: "5筒",
    23: "6筒", 24: "7筒", 25: "8筒", 26: "9筒",
}

KIND_TO_PATH = {
    0: ("wan", "1wan.png"), 1: ("wan", "2wan.png"), 2: ("wan", "3wan.png"),
    3: ("wan", "4wan.png"), 4: ("wan", "5wan.png"), 5: ("wan", "6wan.png"),
    6: ("wan", "7wan.png"), 7: ("wan", "8wan.png"), 8: ("wan", "9wan.png"),
    9: ("tiao", "1tiao.png"), 10: ("tiao", "2tiao.png"), 11: ("tiao", "3tiao.png"),
    12: ("tiao", "4tiao.png"), 13: ("tiao", "5tiao.png"), 14: ("tiao", "6tiao.png"),
    15: ("tiao", "7tiao.png"), 16: ("tiao", "8tiao.png"), 17: ("tiao", "9tiao.png"),
    18: ("tong", "1tong.png"), 19: ("tong", "2tong.png"), 20: ("tong", "3tong.png"),
    21: ("tong", "4tong.png"), 22: ("tong", "5tong.png"), 23: ("tong", "6tong.png"),
    24: ("tong", "7tong.png"), 25: ("tong", "8tong.png"), 26: ("tong", "9tong.png"),
}

def _numpy_to_qpixmap(arr: np.ndarray) -> QPixmap:
    """numpy BGR 数组转 QPixmap，确保 C-contiguous 且颜色正确。"""
    arr = np.ascontiguousarray(arr)
    arr_rgb = cv2.cvtColor(arr, cv2.COLOR_BGR2RGB)
    h, w = arr_rgb.shape[:2]
    bytes_per_line = 3 * w
    qimg = QImage(arr_rgb.data, w, h, bytes_per_line, QImage.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)

class TileLabelWidget(QWidget):
    """单张牌的标注组件。"""

    def __init__(self, tile_id: int, tile_img: np.ndarray, parent=None,
                 screenshot_service=None, serial=None, preselected_kind: Optional[int] = None):
        super().__init__(parent)
        self.tile_id = tile_id
        self.tile_img = tile_img
        self.screenshot_service = screenshot_service
        self.serial = serial
        self.kind: Optional[int] = preselected_kind
        self._build_ui()


    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # 牌面图片
        self.lbl_img = QLabel()
        self.lbl_img.setPixmap(_numpy_to_qpixmap(self.tile_img))
        self.lbl_img.setAlignment(Qt.AlignCenter)
        self.lbl_img.setMinimumSize(80, 60)
        self.lbl_img.setStyleSheet("border: 2px solid #888;")
        layout.addWidget(self.lbl_img)

        # 标签
        self.lbl_name = QLabel(f"#{self.tile_id}")
        self.lbl_name.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.lbl_name)

        # kind 选择
        self.combo = QComboBox()
        for k, name in KIND_NAMES.items():
            self.combo.addItem(f"{name}", k)
        self.combo.addItem("跳过", -1)
        self.combo.currentIndexChanged.connect(self._on_change)
        layout.addWidget(self.combo)

        # 如果预选择了 kind，设置 combo
        if self.kind is not None and self.kind >= 0:
            idx = self.combo.findData(self.kind)
            if idx >= 0:
                self.combo.setCurrentIndex(idx)
                self._highlight()

    def _on_change(self, idx: int):
        self.kind = self.combo.itemData(idx)
        self._highlight()

    def _highlight(self):
        if self.kind is not None and self.kind >= 0:
            self.lbl_img.setStyleSheet("border: 3px solid #27ae60;")
        else:
            self.lbl_img.setStyleSheet("border: 2px solid #888;")

class TemplateLabelerDialog(QDialog):
    """模板标注对话框。"""
    
    CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config', 'app_config.json')
    
    def __init__(self, screenshot_path: str, template_dir: str, parent=None,
                 screenshot_service=None, serial=None, params=None,
                 emulator_instances=None):
        super().__init__(parent)
        self.screenshot_path = screenshot_path
        self.template_dir = template_dir
        # 缓存原始截图，防止截图文件被清理后无法做模板匹配
        self._original_img = None
        try:
            import cv2 as _cv2
            self._original_img = _cv2.imread(screenshot_path)
        except Exception:
            self._original_img = None
        self.screenshot_service = screenshot_service
        self.serial = serial
        self.emulator_index = None  # 已选择的模拟器索引（来自 serial）
        # [(idx, serial, 显示名), ...]：由调用方（robot_panel）从 emulator_manager 传入
        self._emulator_instances = list(emulator_instances or [])
        self._emu_ready = False
        self.tiles: List[np.ndarray] = []
        self._existing_templates = self._load_existing_templates()
        # 加载参数：优先用传入的（重新截图时沿用上次调整值），否则读配置
        p = params or self._load_params()
        self.y1_ratio = p.get('y1_ratio', p.get('y1', 0.80))
        self.y2_ratio = p.get('y2_ratio', p.get('y2', 0.97))
        self.x1_ratio = p.get('x1_ratio', p.get('x1', 0.04))
        self.x2_ratio = p.get('x2_ratio', p.get('x2', 0.96))
        self.keep_ratio = p.get('keep_ratio', 0.8)
        # trim_ratio：牌面居中裁剪后保留的比例（1.0 = 不裁剪；0.95 = 四周各裁掉 2.5%）
        self.trim_ratio = p.get('trim_ratio', 1.0)
        # 牌数量自动识别，不保存
        self.num_tiles = 14  # 默认值，会被自动识别覆盖
        # 期望牌张数（由副露识别区决定；None=按检测结果自动）
        self.expected_tiles: Optional[int] = None
        self.widget_map: Dict[int, TileLabelWidget] = {}
        self._extract_tiles()  # 提取失败也继续：还有「其他模版」页签可用
        self._build_ui()
        self._populate_emulator_combo()

    def _populate_emulator_combo(self) -> None:
        """填充右上角模拟器下拉框，并选中当前 serial。"""
        try:
            items = list(getattr(self, "_emulator_instances", None) or [])
            self.cmb_emulator.blockSignals(True)
            self.cmb_emulator.clear()
            for it in items:
                # 支持 (idx, serial, name) 与 (idx, name)
                if isinstance(it, (tuple, list)):
                    if len(it) >= 3:
                        idx, serial, name = it[0], it[1], it[2]
                    elif len(it) == 2:
                        idx, name = it[0], it[1]
                        serial = idx
                    else:
                        idx = serial = name = it[0]
                else:
                    idx = serial = name = it
                self.cmb_emulator.addItem("[%s] %s" % (idx, name), serial)
            # 选中当前 serial
            if self.serial is not None:
                pos = self.cmb_emulator.findData(self.serial)
                if pos >= 0:
                    self.cmb_emulator.setCurrentIndex(pos)
                    self.emulator_index = self.serial
            self.cmb_emulator.blockSignals(False)
            self._emu_ready = True
            logger.info("[提取模版] 模拟器下拉框已填充 %d 项，当前=%s",
                        self.cmb_emulator.count(), self.serial)
        except Exception as ex:
            logger.warning("[提取模版] 填充模拟器下拉框失败：%s", ex)

    def _log_info(self, msg: str) -> None:
        """输出日志，同时刷新状态栏文本。"""
        try:
            logger.info("[提取模版] %s", msg)
        except Exception:
            pass
        try:
            if hasattr(self, "region_status") and self.region_status is not None:
                self.region_status.setText(msg)
        except Exception:
            pass

    def _load_params(self) -> dict:
        """牌张提取参数。

        手牌区域统一取自「识别区域设置」里的 hand 区域，保证两个页签一致；
        keep_ratio（最后一张保留比例）是牌张专属参数，仍存在 app_config。
        """
        p: dict = {}
        # 1) 手牌区域：RegionStore 的 hand
        try:
            from robot.region_store import RegionStore
            rect = RegionStore().get_rect("hand")
            if rect and len(rect) >= 4:
                p["x1_ratio"], p["y1_ratio"], p["x2_ratio"], p["y2_ratio"] = rect[:4]
        except Exception as e:
            logger.warning("读取 hand 区域失败：%s", e)

        # 2) keep_ratio + 旧配置兜底
        try:
            with open(self.CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = (json.load(f) or {}).get("ui", {}).get("template_labeler", {})
            if isinstance(cfg, dict):
                p.setdefault("keep_ratio", cfg.get("keep_ratio", 0.8))
                p.setdefault("trim_ratio", cfg.get("trim_ratio", 1.0))
                for k in ("y1_ratio", "y2_ratio", "x1_ratio", "x2_ratio"):
                    if k not in p and k in cfg:
                        p[k] = cfg[k]
        except Exception:
            p.setdefault("keep_ratio", 0.8)
        p.setdefault("trim_ratio", 1.0)
        return p

    def _save_params(self):
        """保存参数：手牌区域写回 RegionStore 的 hand，keep_ratio 写 app_config。"""
        # 1) 手牌区域 -> RegionStore（保留用户自定义的名称/描述）
        try:
            from robot.region_store import RegionStore
            # 修复（用户 11-09）：此处必须保留 display_name（中文名），
            # 否则用户改过的中文名会被覆盖成空，重启后中文名消失。
            # 同时显式传 device_type，避免跟随运行时 _CTX_SERIAL 读到
            # 另一份配置（真机/模拟器串文件）。
            try:
                _dtp = self._current_device_type()
            except Exception:
                _dtp = "emulator"
            store = RegionStore(device_type=_dtp)
            cur = store.get("hand") or {}
            store.upsert(
                "hand",
                [self.x1_ratio, self.y1_ratio, self.x2_ratio, self.y2_ratio],
                name=cur.get("name") or "手牌区",
                desc=cur.get("desc") or "识别 13/14 张手牌的位置（牌张模版学习也用它）",
                purpose="hand",
                display_name=cur.get("display_name") or "",
            )
            logger.info("手牌区域已同步到识别区域：x=%.3f~%.3f y=%.3f~%.3f",
                        self.x1_ratio, self.x2_ratio, self.y1_ratio, self.y2_ratio)
        except Exception as e:
            logger.warning("同步 hand 区域失败：%s", e)

        # 2) keep_ratio -> app_config
        try:
            with open(self.CONFIG_PATH, "r", encoding="utf-8") as f:
                config = json.load(f)
        except Exception:
            config = {}
        try:
            config.setdefault("ui", {})["template_labeler"] = {
                "keep_ratio": self.keep_ratio,
                "trim_ratio": self.trim_ratio,
            }
            with open(self.CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(config, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning("保存 keep_ratio 失败：%s", e)

    def _missing_kinds(self):
        """列出还没有模版的牌种（1筒..9筒 等）。"""
        try:
            from robot.paths import load_tiles
            T = load_tiles()
        except Exception:
            return []
        out = []
        for suit_dir, suffix in (("wan", "万"), ("tiao", "条"), ("tong", "筒")):
            for rank in range(1, 10):
                p = os.path.join(self.template_dir, suit_dir, "%d%s.png" % (rank, suffix))
                if not os.path.exists(p):
                    out.append("%d%s" % (rank, suffix))
        return out

    def _load_existing_templates(self) -> Dict[int, np.ndarray]:
        """加载已有的模板图片。"""
        templates = {}
        for kind, (suit_dir, filename) in KIND_TO_PATH.items():
            path = os.path.join(self.template_dir, suit_dir, filename)
            if os.path.exists(path):
                img = cv2.imread(path)
                if img is not None:
                    templates[kind] = img
        return templates

    def _match_tile(self, tile: np.ndarray) -> Optional[int]:
        """尝试匹配已有的模板，返回 best match 的 kind。"""
        if not self._existing_templates:
            return None
        
        best_kind = None
        best_score = 0.0
        
        tile_h, tile_w = tile.shape[:2]
        
        for kind, tmpl in self._existing_templates.items():
            # 缩放到相同大小比较
            tmpl_resized = cv2.resize(tmpl, (tile_w, tile_h))
            
            # 使用归一化互相关
            tile_gray = cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY).astype(float)
            tmpl_gray = cv2.cvtColor(tmpl_resized, cv2.COLOR_BGR2GRAY).astype(float)
            
            # 计算归一化互相关
            # 减均值
            tile_centered = tile_gray - tile_gray.mean()
            tmpl_centered = tmpl_gray - tmpl_gray.mean()
            
            # 计算相关系数
            numerator = np.sum(tile_centered * tmpl_centered)
            denominator = np.sqrt(np.sum(tile_centered ** 2) * np.sum(tmpl_centered ** 2))
            
            if denominator > 0:
                score = (numerator / denominator) * 100  # 归一化到0-100
            else:
                score = 0
            
            if score > best_score:
                best_score = score
                best_kind = kind
        
        if best_score > 80:  # 阈值80%
            return best_kind
        return None

    def _extract_tiles(self):
        """从截图提取手牌。使用列投影检测边界。"""
        img = cv2.imread(self.screenshot_path)
        if img is None:
            return

        h, w = img.shape[:2]
        # 手牌区域（可调）
        y1 = int(self.y1_ratio * h)
        y2 = int(self.y2_ratio * h)
        x1 = int(self.x1_ratio * w)
        x2 = int(self.x2_ratio * w)
        hand = img[y1:y2, x1:x2]
        
        if hand.shape[0] < 50 or hand.shape[1] < 100:
            return
        
        print(f'Hand region: {hand.shape[0]}x{hand.shape[1]} (y1={y1}, y2={y2}, x1={x1}, x2={x2})')
        
        # 转灰度并二值化
        gray = cv2.cvtColor(hand, cv2.COLOR_BGR2GRAY)
        _, mask = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY)
        
        # 使用列投影检测牌边界
        col_sum = mask.sum(axis=0)
        
        # 找局部最小值（牌间隙）
        window = 20
        minima = []
        for i in range(window, len(col_sum) - window):
            window_avg = col_sum[i-window:i+window].mean()
            if col_sum[i] < window_avg * 0.3:
                minima.append(i)
        
        # 合并相近的间隙
        merged_minima = []
        for m in minima:
            if not merged_minima or m - merged_minima[-1] > 15:
                merged_minima.append(m)
        
        # 根据间隙划分牌
        tile_ranges = []
        prev = 0
        for m in merged_minima:
            if m - prev > 30:  # 最小牌宽
                tile_ranges.append((prev, m))
            prev = m
        if len(col_sum) - prev > 30:
            tile_ranges.append((prev, len(col_sum)))
        
        detected = len(tile_ranges)
        expect = self.expected_tiles
        logger.info("[提取模版] 检测到 %s 张，期望 %s 张，手牌宽 %s", detected, expect, hand.shape[1])
        if expect and expect > 0:
            # 有明确的期望张数（来自副露识别区）：以此为准
            if detected == expect:
                final_ranges = list(tile_ranges)
            elif detected == expect - 1 and expect >= 13:
                # 少切出一张：通常是相邻同牌间隙太小被合并。
                # 在该段内部再找一次间隙，把最宽的一段对半切开。
                widths = [(b - a, i, (a, b)) for i, (a, b) in enumerate(tile_ranges)]
                widths.sort(key=lambda x: x[0], reverse=True)
                _w, _i, (a, b) = widths[0]
                mid = (a + b) // 2
                seg = tile_ranges[:_i] + [(a, mid), (mid, b)] + tile_ranges[_i + 1:]
                final_ranges = seg
            elif detected > expect:
                # 检测到太多（把间隙误当牌）：取最宽的 expect 段
                widths = [(b - a, (a, b)) for a, b in tile_ranges]
                widths.sort(key=lambda x: x[0], reverse=True)
                chosen = sorted([seg for _w, seg in widths[:expect]], key=lambda x: x[0])
                final_ranges = chosen
            else:
                # 检测不足：在整幅手牌宽度上等分 expect 份
                tile_w = hand.shape[1] // expect
                final_ranges = [(i * tile_w, (i + 1) * tile_w) for i in range(expect)]
        elif 12 <= detected <= 15:
            final_ranges = list(tile_ranges)  # 复制，避免修改原列表
            # 最后一张牌稍后特殊处理（只取右侧 keep_ratio 宽度）
        else:
            # 检测失败，等分 num_tiles 张
            tile_w = hand.shape[1] // self.num_tiles
            final_ranges = [(i * tile_w, (i + 1) * tile_w) for i in range(self.num_tiles)]
        
        # 提取每张牌
        self.tiles = []
        for i, (x_start, x_end) in enumerate(final_ranges):
            # 在牌区域内找亮像素的 y 范围
            tile_region = mask[:, x_start:x_end]
            row_sum = tile_region.sum(axis=1)
            if row_sum.max() == 0:
                # 该段没有亮像素：仍按整段高度取，避免漏牌
                tile = hand[:, x_start:x_end]
                if tile.shape[0] > 10 and tile.shape[1] > 10:
                    self.tiles.append(tile)
                continue

            # 找亮像素的起始和结束，扩大范围以捕获完整牌面
            threshold = row_sum.max() * 0.3
            ys = np.where(row_sum > threshold)[0]
            if len(ys) == 0:
                tile = hand[:, x_start:x_end]
                if tile.shape[0] > 10 and tile.shape[1] > 10:
                    self.tiles.append(tile)
                continue

            # 扩大范围，让牌面更完整（上不多，下多35%）
            y_start = max(0, ys[0])
            y_end = min(hand.shape[0], ys[-1] + int((ys[-1] - ys[0]) * 0.35))

            tile = hand[y_start:y_end, x_start:x_end]
            if tile.shape[0] > 10 and tile.shape[1] > 10:
                # 最后一张（摸到的牌）：只取右侧部分，宽度在统一尺寸阶段按 keep_ratio 计算
                if i == len(final_ranges) - 1 and self.keep_ratio < 0.999:
                    _w0 = tile.shape[1]
                    crop_start = int(_w0 * (1 - self.keep_ratio))
                    if crop_start > 0:
                        tile = tile[:, crop_start:]
                self.tiles.append(tile)
        
        # 统一所有牌的尺寸（取中位数宽高）
        # 注意：最后一张若已按 keep_ratio 裁剪，宽度本就不同，需保持其比例不被抹平，
        #       因此只用「除最后一张外」的中位数作基准，末张按同比例缩放。
        if self.tiles:
            body = self.tiles[:-1] if len(self.tiles) > 1 else self.tiles
            heights = [t.shape[0] for t in body]
            widths = [t.shape[1] for t in body]
            target_h = int(np.median(heights))
            target_w = int(np.median(widths))
            logger.info("[提取模版] 统一尺寸 %sx%s (h %s-%s, w %s-%s)",
                        target_w, target_h, min(heights), max(heights),
                        min(widths), max(widths))
            scaled = []
            last_i = len(self.tiles) - 1
            for idx, t in enumerate(self.tiles):
                if idx == last_i and self.keep_ratio < 0.999:
                    # 末张（摸到的牌）：宽度 = 基准宽 * keep_ratio
                    nw_ = max(8, int(round(target_w * float(self.keep_ratio))))
                    scaled.append(cv2.resize(t, (nw_, target_h)))
                else:
                    scaled.append(cv2.resize(t, (target_w, target_h)))
            self.tiles = scaled
            if self.keep_ratio < 0.999:
                logger.info("[提取模版] 末张宽度 %s（基准 %s，keep_ratio=%s）",
                            self.tiles[-1].shape[1], target_w, self.keep_ratio)

        # 居中裁剪：只保留中心 trim_ratio 的区域，去掉牌面边缘的边框/圆角
        self.tiles = [self._trim_center(t) for t in self.tiles]

    def _trim_center(self, tile):
        """居中裁剪，只保留中心 trim_ratio（0.95 = 四周各裁掉 2.5%）。

        牌面四周有边框和圆角，这些像素与模板匹配时是噪声；
        裁掉后模板更"干净"，对不同分辨率下的同一张牌更鲁棒。
        """
        ratio = float(self.trim_ratio or 1.0)
        if ratio >= 0.999 or ratio <= 0:
            return tile
        h, w = tile.shape[:2]
        new_h = int(round(h * ratio))
        new_w = int(round(w * ratio))
        if new_h < 8 or new_w < 8:
            return tile
        y0 = (h - new_h) // 2
        x0 = (w - new_w) // 2
        return tile[y0:y0 + new_h, x0:x0 + new_w].copy()

    def _build_ui(self):
        self.setWindowTitle("提取模版")
        self.resize(1060, 700)

        layout = QVBoxLayout(self)

        # 模拟器选择行（右上角）
        emu_row = QHBoxLayout()
        emu_row.setSpacing(4)
        emu_row.addStretch()  # 左侧占位，把下拉框推到右上角
        from PySide6.QtWidgets import QLabel, QComboBox as _QC
        lbl_emu = QLabel("模拟器:")
        lbl_emu.setStyleSheet("padding-right: 4px; font-weight: bold;")
        emu_row.addWidget(lbl_emu)
        self.cmb_emulator = _QC()
        self.cmb_emulator.setObjectName('cmb_emulator')
        self.cmb_emulator.setMinimumWidth(160)
        emu_row.addWidget(self.cmb_emulator)
        # 记录当前选择的模拟器索引
        self.cmb_emulator.currentIndexChanged.connect(self._on_emulator_changed)
        layout.addLayout(emu_row)  # 关键：把模拟器行加入主布局

        from PySide6.QtWidgets import QTabWidget
        self.tabs = QTabWidget()
        # 区域存储提前初始化，让「其他模版」页签也能读到区域列表。
        #
        # **必须显式传 device_type**：RegionStore() 默认会跟随运行时的
        # 设备上下文（_CTX_SERIAL），一旦某个机器人刚用真机截过图，
        # UI 就会读到 regions_phone.json —— 表现为区域列表"突然变了"
        # （实测：出现 5 个「手牌区」、描述均为"真机实测"）。
        from robot.region_store import RegionStore
        self._region_store = RegionStore(device_type=self._current_device_type())
        self._region_origin = None
        self._region_reset = False
        self.tabs.addTab(self._build_tile_tab(), "牌张提取")
        self.tabs.addTab(self._build_zhang_template_tab(), "牌张模版")
        self.tabs.addTab(self._build_other_tab(), "模版设置")
        self.tabs.addTab(self._build_region_tab(), "识别区域设置")
        # 切换页签时取消选中效果
        self.tabs.currentChanged.connect(self._on_tab_changed)
        layout.addWidget(self.tabs, 1)


    def _on_tab_changed(self, index: int) -> None:
        """切换页签时取消选中效果。"""
        try:
            # 牌张模版页签（index 1）：取消列表选中
            if index == 1 and hasattr(self, "zhang_list"):
                self.zhang_list.clearSelection()
                self.zhang_list.setCurrentRow(-1)
            # 模版设置页签（index 2）：取消列表选中
            if index == 2 and hasattr(self, "other_list"):
                self.other_list.clearSelection()
                self.other_list.setCurrentRow(-1)
            # 识别区域设置页签（index 3）：取消表格选中并恢复原始截图
            if index == 3 and hasattr(self, "region_table"):
                self.region_table.clearSelection()
                self.region_table.setCurrentCell(-1, -1)
                # 恢复原始截图
                if getattr(self, "_region_full_pixmap", None):
                    self.region_crop.set_pixmap(self._region_full_pixmap)
                self._region_origin = None
        except Exception as e:
            logger.debug("[页签切换] 取消选中异常：%s", e)
    def _build_tile_tab(self) -> QWidget:
        """「牌张提取」页签：标注 13/14 张手牌。"""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 6, 0, 0)

        # 标题
        title = QLabel("从截图提取的牌面 - 请标注每张牌的种类（已自动匹配）")
        title.setStyleSheet("font-size: 14px; font-weight: bold; padding: 8px;")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)

        # 缺少哪些牌种模版的提示
        missing = self._missing_kinds()
        if missing:
            _nl = chr(10)
            warn = QLabel(
                "以下牌种还没有模版，识别时会认不出它们（花色仍可正确识别）：" + _nl
                + "、".join(missing) + _nl
                + "请在当前游戏画面里各拍到一次，逐一标注学习。")
            warn.setWordWrap(True)
            warn.setStyleSheet("color:#b8860b;padding:6px;")
            layout.addWidget(warn)

        # 参数显示 + 副露选择（同一行）
        info_row = QHBoxLayout()
        info_row.setSpacing(12)
        info = QLabel(f"当前参数: Y1={self.y1_ratio:.2f} Y2={self.y2_ratio:.2f} X1={self.x1_ratio:.2f} X2={self.x2_ratio:.2f}")
        info.setStyleSheet("padding: 4px; color: #666;")
        info_row.addWidget(info)
        info_row.addStretch()
        lbl_meld = QLabel("副露:")
        lbl_meld.setStyleSheet("font-weight: bold;")
        info_row.addWidget(lbl_meld)
        self.cmb_meld = QComboBox()
        self.cmb_meld.setMinimumWidth(220)
        info_row.addWidget(self.cmb_meld)
        layout.addLayout(info_row)
        # 填充副露选项（来自识别区域设置里 purpose=hand 的区域）
        self._populate_meld_combo()
        self.cmb_meld.currentIndexChanged.connect(self._on_meld_changed)

        # 滚动区域
        container = QWidget()
        grid = QGridLayout(container)
        grid.setSpacing(8)
        grid.setContentsMargins(10, 10, 10, 10)

        self.widget_map = {}
        for i, tile in enumerate(self.tiles):
            # 尝试自动匹配
            preselected = self._match_tile(tile)
            w = TileLabelWidget(i, tile, screenshot_service=self.screenshot_service, preselected_kind=preselected)
            grid.addWidget(w, i // 7, i % 7)
            self.widget_map[i] = w

        if not self.tiles:
            _hint_nl = chr(10)
            hint = QLabel("未能从当前截图提取到牌面。" + _hint_nl + "可点「调整参数」修改手牌区域后重试，或切到「其他模版」页签。")
            hint.setAlignment(Qt.AlignCenter)
            hint.setStyleSheet("color:#b2bec3;padding:40px;")
            grid.addWidget(hint, 0, 0)

        grid.setRowStretch(grid.rowCount(), 1)
        grid.setColumnStretch(grid.columnCount(), 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(container)
        layout.addWidget(scroll, 1)
        self._tile_scroll = scroll   # 供"重新提取"替换容器时使用

        # 底部按钮
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_adjust = QPushButton("调整参数")
        btn_adjust.clicked.connect(self._show_adjust_dialog)
        btn_row.addWidget(btn_adjust)
        btn_reload = QPushButton("重新截图")
        btn_reload.clicked.connect(self._on_re_screenshot)
        btn_row.addWidget(btn_reload)
        btn_skip = QPushButton("保存已标注")
        btn_skip.clicked.connect(self._save_all)
        btn_row.addWidget(btn_skip)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self._on_cancel)
        btn_row.addWidget(btn_cancel)
        layout.addLayout(btn_row)
        return page

    # ------------------------------------------------------------------
    # \u300c\u64cd\u4f5c\u63d0\u53d6\u300d\u9875\u7b7e\uff1a\u4ece\u64cd\u4f5c\u533a/\u7ed3\u7b97\u533a\u81ea\u52a8\u63d0\u53d6\u6309\u94ae\u5e76\u6807\u6ce8
    # ------------------------------------------------------------------

    def _buttons_dir(self) -> str:
        base = os.path.dirname(self.template_dir)
        return os.path.join(base, "buttons")

    def _build_action_tab(self):
        from PySide6.QtWidgets import (QLineEdit, QScrollArea,
                                       QComboBox as _QC)
        from robot.ui.crop_widget import CropLabel, load_scaled_pixmap, numpy_to_qpixmap

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 6, 0, 0)

        _nl = chr(10)
        tip = QLabel(
            "\u9009\u62e9\u63d0\u53d6\u8303\u56f4\u540e\u70b9\u300c\u81ea\u52a8\u63d0\u53d6\u300d\uff0c\u7a0b\u5e8f\u5728\u6307\u5b9a\u533a\u57df\u5185\u627e\u51fa\u6309\u94ae\u8272\u5757\uff0c" + _nl +
            "\u6bcf\u4e2a\u8272\u5757\u6807\u6ce8\u540d\u79f0\uff08\u80e1/\u78b0/\u6760/\u8fc7/\u7ee7\u7eed\u6e38\u620f\u7b49\uff09\u540e\u4fdd\u5b58\u3002")
        tip.setWordWrap(True)
        tip.setStyleSheet("font-size:13px;padding:6px;color:#2d3436;")
        layout.addWidget(tip)

        form = QHBoxLayout()
        form.addWidget(QLabel("\u63d0\u53d6\u8303\u56f4:"))
        self.action_area_combo = _QC()
        self.action_area_combo.setMinimumWidth(200)
        try:
            from robot.region_store import RegionStore
            st = RegionStore()
            for key, r in st.all().items():
                if r.get("disabled"):
                    continue
                nm = r.get("display_name") or r.get("name") or key
                self.action_area_combo.addItem("%s (%s)" % (nm, key), key)
        except Exception:
            pass
        self.action_area_combo.addItem("\u6574\u5f20\u622a\u56fe", "__full__")
        form.addWidget(self.action_area_combo)
        form.addStretch(1)
        layout.addLayout(form)

        pixmap, _img = load_scaled_pixmap(self.screenshot_path, max_w=1000, max_h=300)
        if pixmap is None:
            err = QLabel("\u65e0\u6cd5\u8bfb\u53d6\u622a\u56fe")
            err.setAlignment(Qt.AlignCenter)
            err.setStyleSheet("color:#c0392b;padding:30px;")
            layout.addWidget(err, 1)
            self.action_crop = None
            self._action_img = None
        else:
            self.action_crop = CropLabel(pixmap)
            self.action_crop.setAlignment(Qt.AlignCenter)
            sc = QScrollArea()
            sc.setWidgetResizable(False)
            sc.setWidget(self.action_crop)
            sc.setMinimumHeight(200)
            sc.setMaximumHeight(340)
            layout.addWidget(sc, 1)
            self._action_img = _img

        btn_row = QHBoxLayout()
        self.action_status = QLabel("")
        self.action_status.setStyleSheet("color:#666;")
        btn_row.addWidget(self.action_status)
        btn_row.addStretch(1)
        btn_extract = QPushButton("\u81ea\u52a8\u63d0\u53d6")
        btn_extract.clicked.connect(self._on_extract_buttons)
        btn_row.addWidget(btn_extract)
        btn_save = QPushButton("\u4fdd\u5b58\u5168\u90e8")
        btn_save.clicked.connect(self._on_save_buttons)
        btn_row.addWidget(btn_save)
        layout.addLayout(btn_row)

        self.action_scroll = QScrollArea()
        self.action_scroll.setWidgetResizable(True)
        self.action_grid_widget = QWidget()
        self.action_grid = QGridLayout(self.action_grid_widget)
        self.action_grid.setSpacing(6)
        self.action_scroll.setWidget(self.action_grid_widget)
        self.action_scroll.setMinimumHeight(120)
        self.action_scroll.setMaximumHeight(200)
        layout.addWidget(self.action_scroll, 1)

        self._extracted_buttons = []
        return page

    def _on_extract_buttons(self):
        from robot.suit_classifier import find_all_buttons, find_colored_button
        import cv2
        if self._action_img is None:
            QMessageBox.warning(self, "\u65e0\u6cd5\u63d0\u53d6", "\u622a\u56fe\u4e0d\u53ef\u7528")
            return
        area_key = self.action_area_combo.currentData()

        # 【关键】用磁盘上的原图做检测和裁剪，不要用 UI 预览图。
        # self._action_img 是 load_scaled_pixmap(max_w=1000, max_h=300) 的缩略图，
        # 2340×1080 会被缩到约 650×300，按钮从 180px 变成 ~50px。
        # 用它裁出来的模板是"缩略图尺度"的，而机器人运行时用原图，
        # 尺度差 3 倍多，匹配得分只有 0.5 左右，永远过不了 0.7 阈值。
        img = None
        try:
            if getattr(self, "screenshot_path", None):
                img = cv2.imread(self.screenshot_path)
        except Exception:
            img = None
        from_preview = False
        if img is None or img.size == 0:
            # 使用缓存的原始截图（防止截图文件被清理后无法做模板匹配）
            if getattr(self, "_original_img", None) is not None:
                img = self._original_img
            else:
                img = self._action_img
                from_preview = True

        H, W = img.shape[:2]
        if area_key and area_key != "__full__":
            try:
                from robot.region_store import RegionStore
                rect = RegionStore().get_rect(area_key)
            except Exception:
                rect = None
            if rect and len(rect) >= 4:
                x1, y1 = int(rect[0] * W), int(rect[1] * H)
                x2, y2 = int(rect[2] * W), int(rect[3] * H)
            else:
                x1, y1, x2, y2 = 0, 0, W, H
        else:
            x1, y1, x2, y2 = 0, 0, W, H

        # 用 find_all_buttons 而不是 find_action_buttons：
        # 后者同一个名字只保留面积最大的一个（杠/碰同色会被合成 1 个），
        # 而提取页签必须把屏幕上每个按钮都列出来，让用户逐个标注名字。
        # 优先提取范围内已有模板（match_button_templates）
        from robot.suit_classifier import match_button_templates, find_button_row
        logger.info("[操作提取] 提取范围: area_key=%s img=%sx%s rect=(%s,%s,%s,%s)" % (area_key, W, H, x1, y1, x2, y2))
        matched = match_button_templates(img, (x1, y1, x2, y2))
        logger.info("[操作提取] match_button_templates 结果: %s" % matched)
        if matched:
            cands = []
            # 用 find_button_row 获取按钮实际尺寸（按钮是扁长的，模板是正方形）
            row_buttons = find_button_row(img, (x1, y1, x2, y2))
            for name, (cx, cy, conf) in matched.items():
                w, h = 0, 0
                if row_buttons:
                    nearest = min(row_buttons, key=lambda b: abs(b.get("cx", 0) - cx))
                    w = int(nearest.get("w", 0))
                    h = int(nearest.get("h", 0))
                    # 使用按钮实际中心作为裁剪中心（模板匹配位置可能偏左）
                    cx = int(nearest.get("cx", cx))
                    cy = int(nearest.get("cy", cy))
                cands.append({"name": name, "cx": cx, "cy": cy,
                              "w": w, "h": h, "conf": conf})
            self.action_status.setText("匹配到 %d 个已有模板" % len(cands))
        else:
            cands = find_all_buttons(img, (x1, y1, x2, y2))
            if not cands:
                cb = find_colored_button(img, (x1, y1, x2, y2))
                if cb:
                    cands = [{"name": "continue", "cx": cb[0], "cy": cb[1], "area": cb[2],
                              "w": 0, "h": 0}]
        if not cands:
            self.action_status.setText("\u672a\u627e\u5230\u6309\u94ae\uff0c\u8bf7\u786e\u8ba4\u533a\u57df\u8bbe\u7f6e\u6b63\u786e")
            return
        total_buttons = len(cands)

        self._extracted_buttons = []
        while self.action_grid.count():
            item = self.action_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        from PySide6.QtWidgets import QComboBox as _QC
        from robot.ui.crop_widget import numpy_to_qpixmap
        from PySide6.QtCore import Qt as _Qt
        btn_names = [("hu", "\u80e1"), ("gang", "\u6760"), ("pong", "\u78b0"),
                     ("guo", "\u8fc7"), ("continue", "\u7ee7\u7eed\u6e38\u620f"), ("chi", "\u5403")]
        col = 0
        for _cand in sorted(cands, key=lambda c: c["cx"]):
            key = _cand["name"]
            cx, cy = _cand["cx"], _cand["cy"]
            # 按检测到的真实按钮尺寸裁剪（扁长按钮：宽 > 高），
            # 这样模板与运行时画面同尺度，实测同帧得分 1.0、跨帧 0.9+。
            bw = int(_cand.get("w") or 0)
            bh = int(_cand.get("h") or 0)
            if bw < 24 or bh < 24:
                # 兜底（如 find_colored_button 没给尺寸）：正方形
                side = max(24, int(H * 0.15))
                bw = bh = side
            # 裁剪区域（以按钮中心为基准，宽 bw 高 bh）
            bx1 = max(0, cx - bw // 2)
            by1 = max(0, cy - bh // 2)
            bx2 = min(W, bx1 + bw)
            by2 = min(H, by1 + bh)
            crop_img = img[by1:by2, bx1:bx2]
            pm = numpy_to_qpixmap(crop_img)
            lbl = QLabel()
            lbl.setPixmap(pm.scaled(60, 60, _Qt.KeepAspectRatio, _Qt.SmoothTransformation))
            lbl.setFixedSize(60, 60)
            lbl.setStyleSheet("border:1px solid #888;")
            self.action_grid.addWidget(lbl, 0, col)
            combo = _QC()
            for k, nm in btn_names:
                combo.addItem(nm, k)
            for k, nm in btn_names:
                if k == key:
                    combo.setCurrentText(nm)
                    break
            self.action_grid.addWidget(combo, 1, col)
            btn_del = QPushButton("x")
            btn_del.setFixedSize(28, 28)
            btn_del.clicked.connect(lambda _=False, w=lbl, c=combo, b=btn_del: self._del_extracted(w, c, b))
            self.action_grid.addWidget(btn_del, 2, col)
            self._extracted_buttons.append((crop_img, combo))
            col += 1
        self.action_status.setText("\u63d0\u53d6\u5230 %d \u4e2a\u6309\u94ae" % total_buttons)

    def _del_extracted(self, *widgets):
        for w in widgets:
            self.action_grid.removeWidget(w)
            w.deleteLater()
        self._extracted_buttons = [(c, cb) for c, cb in self._extracted_buttons
                                   if cb not in widgets]

    def _on_save_buttons(self):
        import cv2, json
        if not self._extracted_buttons:
            QMessageBox.warning(self, "\u65e0\u5185\u5bb9", "\u8bf7\u5148\u70b9\u300c\u81ea\u52a8\u63d0\u53d6\u300d")
            return
        out_dir = self._buttons_dir()
        os.makedirs(out_dir, exist_ok=True)
        meta_path = os.path.join(out_dir, "buttons.json")
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            meta = {}
        saved = 0
        for crop_img, combo in self._extracted_buttons:
            if combo is None:
                continue
            key = combo.currentData()
            name = combo.currentText()
            if not key or not name:
                continue
            fname = "%s.png" % key
            cv2.imwrite(os.path.join(out_dir, fname), crop_img)
            meta[fname] = {"name": name, "key": key}
            saved += 1
        try:
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning("button meta save fail: %s", e)
        self.action_status.setText("saved %d buttons" % saved)
        QMessageBox.information(self, "OK", "saved %d button templates" % saved)

    # ------------------------------------------------------------------
    # 「其他模版」页签：通用模版学习（框选 + 描述）
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 「其他模版」页签：通用模版学习（框选 + 描述）
    # ------------------------------------------------------------------

    def _others_dir(self) -> str:
        """其他模版目录：<templates>/mahjong/others。"""
        base = os.path.dirname(self.template_dir)  # .../mahjong
        return os.path.join(base, "others")

    def _build_other_tab(self) -> QWidget:
        """「模版设置」页签：提取/框选模版 + 已有模版列表。"""
        from PySide6.QtWidgets import QLineEdit
        from robot.ui.crop_widget import CropLabel, load_scaled_pixmap

        page = QWidget()
        main_layout = QVBoxLayout(page)
        main_layout.setContentsMargins(0, 6, 0, 0)

        _nl = chr(10)
        tip = QLabel(
            "在截图上拖拽框选要学习的画面区域（如「请出牌」提示、按钮、图标等），"
            "点「提取」自动识别或截取框选模版，填写描述后保存。" + _nl
            + "机器人会依据描述判断该模版的用途。描述中带「出牌」或「轮到我」的模版，"
            "会参与出牌时机判断。")
        tip.setWordWrap(True)
        tip.setStyleSheet("font-size:13px;padding:6px;color:#2d3436;")
        main_layout.addWidget(tip)

        # 内容行：左侧列表 + 中间识别区域 + 右侧模版区域
        content_row = QHBoxLayout()
        content_row.setSpacing(8)

        # 左侧：已有模版列表
        from PySide6.QtWidgets import QListWidget
        left_panel = QWidget()
        left_panel.setFixedWidth(150)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        _left_label = QLabel("已有模版:")
        _left_label.setWordWrap(True)
        left_layout.addWidget(_left_label)
        self.other_list = QListWidget()
        self.other_list.setMinimumWidth(140)
        self.other_list.setSelectionMode(QListWidget.SingleSelection)
        # 不显示省略号"..."，文本过长时换行显示
        self.other_list.setTextElideMode(Qt.ElideNone)
        self.other_list.itemClicked.connect(self._on_other_template_selected)
        left_layout.addWidget(self.other_list)
        content_row.addWidget(left_panel, 0)

        # 右侧：VBox（识别区域 + 模版区域 + 表单）
        right_side = QWidget()
        right_side_layout = QVBoxLayout(right_side)
        right_side_layout.setContentsMargins(0, 0, 0, 0)
        right_side_layout.setSpacing(6)

        # 中间：识别区域（最新截图，可框选）
        middle_panel = QWidget()
        middle_layout = QVBoxLayout(middle_panel)
        middle_layout.setContentsMargins(0, 0, 0, 0)
        middle_layout.addWidget(QLabel("识别区域:"))

        pixmap, _img = load_scaled_pixmap(self.screenshot_path, max_w=980, max_h=320)
        if pixmap is None and getattr(self, "_original_img", None) is not None:
            # 截图文件被清理，使用缓存的原始截图
            import cv2 as _cv2
            _img_orig = self._original_img
            _h, _w = _img_orig.shape[:2]
            _scale = min(980 / float(_w), 320 / float(_h), 1.0)
            if _scale < 1.0:
                _img_orig = _cv2.resize(_img_orig, (int(_w * _scale), int(_h * _scale)),
                                        interpolation=_cv2.INTER_AREA)
            from robot.ui.crop_widget import numpy_to_qpixmap
            pixmap = numpy_to_qpixmap(_img_orig)
            _img = _img_orig
        self._other_full_pixmap = pixmap  # 保存初始截图，用于重置
        self._other_full_img = _img
        if pixmap is None:
            err = QLabel("无法读取截图")
            err.setAlignment(Qt.AlignCenter)
            err.setStyleSheet("color:#c0392b;padding:40px;")
            middle_layout.addWidget(err, 1)
            self.crop_label = None
        else:
            self.crop_label = CropLabel(pixmap)
            self.crop_label.setAlignment(Qt.AlignCenter)
            # 放进滚动区
            scroll_crop = QScrollArea()
            scroll_crop.setWidgetResizable(False)
            scroll_crop.setWidget(self.crop_label)
            scroll_crop.setMinimumHeight(240)
            scroll_crop.setMaximumHeight(360)
            scroll_crop.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            middle_layout.addWidget(scroll_crop, 1)

        right_side_layout.addWidget(middle_panel, 1)

        # 模版区域（提取的模版图案，无模版时不显示）
        right_panel = QWidget()
        right_panel.setMaximumWidth(220)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(QLabel("模版:"))
        self.template_preview = QLabel("（未提取）")
        self.template_preview.setAlignment(Qt.AlignCenter)
        self.template_preview.setStyleSheet("border:1px dashed #999;color:#999;padding:20px;")
        right_layout.addWidget(self.template_preview, 1)
        right_side_layout.addWidget(right_panel)

        form = QGridLayout()
        form.addWidget(QLabel("中文名:"), 0, 0)
        self.other_cn_edit = QLineEdit()
        self.other_cn_edit.setPlaceholderText("中文名（仅用于界面显示）")
        form.addWidget(self.other_cn_edit, 0, 1)

        form.addWidget(QLabel("模版名:"), 1, 0)
        self.other_name_edit = QLineEdit("qingchupai")
        self.other_name_edit.setPlaceholderText("英文/拼音，作为文件名")
        form.addWidget(self.other_name_edit, 1, 1)

        # 阈值：模版匹配置信度下限（用户 11-09：模版名下方显示阈值，可调整）
        form.addWidget(QLabel("阈值:"), 2, 0)
        from PySide6.QtWidgets import QDoubleSpinBox as _QDSB
        self.other_threshold_edit = _QDSB()
        self.other_threshold_edit.setRange(0.10, 1.00)
        self.other_threshold_edit.setSingleStep(0.05)
        self.other_threshold_edit.setValue(0.50)
        self.other_threshold_edit.setDecimals(2)
        self.other_threshold_edit.setToolTip("模版匹配置信度下限（0.1~1.0），越高越严格")
        form.addWidget(self.other_threshold_edit, 2, 1)

        form.addWidget(QLabel("描述:"), 3, 0)
        self.other_desc_edit = QLineEdit()
        self.other_desc_edit.setPlaceholderText("例如：请出牌提示（机器人据此判断用途）")
        form.addWidget(self.other_desc_edit, 3, 1)

        # 识别区域：将模版绑定到一个识别区域，匹配时只在区域内搜索
        form.addWidget(QLabel("识别区域:"), 4, 0)
        from PySide6.QtWidgets import QComboBox
        self.other_region_combo = QComboBox()
        self.other_region_combo.addItem("不限定（整屏搜索）", "")
        try:
            for rk, rr in sorted(self._region_store.all().items()):
                if rr.get("disabled"):
                    continue
                rn = rr.get("display_name") or rr.get("name") or rk
                self.other_region_combo.addItem("%s（%s）" % (rn, rk), rk)
        except Exception:
            pass
        form.addWidget(self.other_region_combo, 4, 1)
        right_side_layout.addLayout(form)

        # 底部：状态栏 + 提取、重置、保存信息、保存模版按钮（在列表右侧、表单下方）
        row = QHBoxLayout()
        self.other_status = QLabel("")
        self.other_status.setStyleSheet("color:#666;")
        row.addWidget(self.other_status)
        row.addStretch(1)
        btn_extract = QPushButton("提取")
        btn_extract.clicked.connect(self._on_extract_other_template)
        row.addWidget(btn_extract)
        btn_reset = QPushButton("重置")
        btn_reset.clicked.connect(self._on_reset_other_template)
        row.addWidget(btn_reset)
        btn_save_info = QPushButton("保存信息")
        btn_save_info.clicked.connect(self._on_save_other_info)
        row.addWidget(btn_save_info)
        btn_save_other = QPushButton("保存模版")
        btn_save_other.clicked.connect(self._save_other_template)
        row.addWidget(btn_save_other)
        # 新增：截图（重新截取当前模拟器画面并载入识别区域）
        btn_shot = QPushButton("截图")
        btn_shot.setToolTip("截取当前模拟器画面并载入下方识别区域，便于重新框选")
        btn_shot.clicked.connect(self._on_take_screenshot_here)
        row.addWidget(btn_shot)
        # 新增：删除（删除左侧列表里选中的模版）
        btn_del = QPushButton("删除")
        btn_del.setToolTip("删除左侧列表中选中的模版（图片与元数据一并移除）")
        btn_del.clicked.connect(self._on_delete_other_template)
        row.addWidget(btn_del)
        right_side_layout.addLayout(row)

        content_row.addWidget(right_side, 1)
        main_layout.addLayout(content_row, 1)

        self._refresh_other_list()
        return page

    def _on_extract_other_template(self):
        """提取：识别区域内未框选时自动识别截取；有框选时截取框选模版。"""
        import cv2
        from robot.ui.crop_widget import load_scaled_pixmap
        if getattr(self, "crop_label", None) is None:
            QMessageBox.warning(self, "无法提取", "截图不可用")
            return

        # 获取原始截图（用于裁剪）
        img = getattr(self, "_original_img", None)
        if img is None:
            try:
                img = cv2.imread(self.screenshot_path)
            except Exception:
                img = None
        if img is None or getattr(img, "size", 0) == 0:
            QMessageBox.warning(self, "无法提取", "无法读取截图")
            return

        sel = self.crop_label.selection()
        if sel is not None:
            # 有框选：截取框选模版
            self._extract_selection_template(sel, img)
        else:
            # 未框选：自动识别截取
            self._auto_extract_other_template(img)

    def _extract_selection_template(self, sel, img):
        """截取框选区域作为模版，显示在右侧。"""
        from robot.ui.crop_widget import load_scaled_pixmap
        pm, disp_img = load_scaled_pixmap(self.screenshot_path, max_w=980, max_h=320)
        if disp_img is None:
            disp_img = getattr(self, "_other_full_img", None)
        if disp_img is None:
            self.other_status.setText("无法换算选区坐标")
            return
        ih, iw = img.shape[:2]
        dh, dw = disp_img.shape[:2]
        sx = iw / float(dw) if dw else 1.0
        sy = ih / float(dh) if dh else 1.0
        x1, y1, x2, y2 = sel
        X1, Y1 = int(x1 * sx), int(y1 * sy)
        X2, Y2 = int(x2 * sx), int(y2 * sy)
        X1, Y1 = max(0, X1), max(0, Y1)
        X2, Y2 = min(iw, X2), min(ih, Y2)
        if X2 - X1 < 6 or Y2 - Y1 < 6:
            self.other_status.setText("选区太小，请重新框选")
            return
        crop = img[Y1:Y2, X1:X2]
        self._show_template_preview(crop)
        self.other_status.setText("已截取框选区域（%dx%d）" % (crop.shape[1], crop.shape[0]))

    def _auto_extract_other_template(self, img):
        """自动识别：优先匹配已有模板，否则用色块检测。"""
        from robot.suit_classifier import match_button_templates, find_all_buttons, find_button_row
        H, W = img.shape[:2]
        region_key = ""
        try:
            region_key = self.other_region_combo.currentData() or ""
        except Exception:
            region_key = ""
        if region_key:
            try:
                from robot.region_store import RegionStore
                rect = RegionStore().get_rect(region_key)
            except Exception:
                rect = None
            if rect and len(rect) >= 4:
                x1, y1 = int(rect[0] * W), int(rect[1] * H)
                x2, y2 = int(rect[2] * W), int(rect[3] * H)
            else:
                x1, y1, x2, y2 = 0, 0, W, H
        else:
            x1, y1, x2, y2 = 0, 0, W, H

        # 优先匹配已有模板
        matched = match_button_templates(img, (x1, y1, x2, y2))
        if matched:
            name, (cx, cy, conf) = list(matched.items())[0]
            row_buttons = find_button_row(img, (x1, y1, x2, y2))
            w, h = 0, 0
            if row_buttons:
                nearest = min(row_buttons, key=lambda b: abs(b.get("cx", 0) - cx))
                w = int(nearest.get("w", 0))
                h = int(nearest.get("h", 0))
                cx = int(nearest.get("cx", cx))
                cy = int(nearest.get("cy", cy))
            if w < 24 or h < 24:
                side = max(24, int(H * 0.15))
                w = h = side
            bx1 = max(0, cx - w // 2)
            by1 = max(0, cy - h // 2)
            bx2 = min(W, bx1 + w)
            by2 = min(H, by1 + h)
            crop = img[by1:by2, bx1:bx2]
            self._show_template_preview(crop)
            self.other_status.setText("自动识别到模版：%s（conf=%.2f）" % (name, conf))
            return

        # 色块检测
        cands = find_all_buttons(img, (x1, y1, x2, y2))
        if cands:
            cand = sorted(cands, key=lambda c: c["cx"])[0]
            cx, cy = cand["cx"], cand["cy"]
            w = int(cand.get("w", 0))
            h = int(cand.get("h", 0))
            if w < 24 or h < 24:
                side = max(24, int(H * 0.15))
                w = h = side
            bx1 = max(0, cx - w // 2)
            by1 = max(0, cy - h // 2)
            bx2 = min(W, bx1 + w)
            by2 = min(H, by1 + h)
            crop = img[by1:by2, bx1:bx2]
            self._show_template_preview(crop)
            self.other_status.setText("色块检测到 %d 个按钮，已截取第一个" % len(cands))
            return

        self.other_status.setText("未找到按钮，请确认区域设置正确或框选区域")

    def _show_template_preview(self, crop_img):
        """在右侧模版区域显示提取的模版图案。"""
        from robot.ui.crop_widget import numpy_to_qpixmap
        pm = numpy_to_qpixmap(crop_img)
        self.template_preview.setPixmap(pm.scaled(200, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.template_preview.setStyleSheet("border:1px solid #888;")

    def _on_reset_other_template(self):
        """重置：回到刚打开界面的样子。"""
        # 清除框选
        if getattr(self, "crop_label", None) is not None:
            self.crop_label.reset_selection()
        # 恢复初始截图
        if getattr(self, "_other_full_pixmap", None) is not None and getattr(self, "crop_label", None) is not None:
            self.crop_label.set_pixmap(self._other_full_pixmap)
        # 清除模版预览
        if hasattr(self, "template_preview"):
            self.template_preview.clear()
            self.template_preview.setText("（未提取）")
            self.template_preview.setStyleSheet("border:1px dashed #999;color:#999;padding:20px;")
        # 恢复默认表单
        self.other_cn_edit.setText("")
        self.other_name_edit.setText("qingchupai")
        self.other_desc_edit.setText("")
        self.other_region_combo.setCurrentIndex(0)
        # 清除列表选中
        if hasattr(self, "other_list"):
            self.other_list.clearSelection()
            self.other_list.setCurrentRow(-1)
        self.other_status.setText("已重置")
    # ------------------------------------------------------------------
    # 「识别区域设置」页签：限定模版匹配区域 + 用途说明
    # ------------------------------------------------------------------


    # ---------------- 牌张模版页签（用户 11-09 需求） ----------------
    def _zhang_meta_path(self) -> str:
        """牌张模版元数据文件：<pai_zhang>/pai_zhang.json。"""
        return os.path.join(self.template_dir, "pai_zhang.json")

    def _load_zhang_meta(self) -> dict:
        """读取牌张模版元数据 {文件名: {threshold, ...}}。"""
        try:
            with open(self._zhang_meta_path(), "r", encoding="utf-8") as f:
                return json.load(f) or {}
        except Exception:
            return {}

    def _save_zhang_meta(self, meta: dict) -> None:
        """写回牌张模版元数据。"""
        try:
            with open(self._zhang_meta_path(), "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))

    def _build_zhang_template_tab(self) -> QWidget:
        """「牌张模版」页签：管理已保存的牌张（万/条/筒）模板，可调整阈值。

        布局与「模版设置」一致：左侧已有模版列表 + 右侧预览与表单。
        已保存的牌张模版来自 pai_zhang/{wan,tiao,tong}/*.png（需求2）。
        """
        from PySide6.QtWidgets import (QListWidget, QDoubleSpinBox,
                                       QLineEdit, QPushButton as _QPB)

        page = QWidget()
        main_layout = QVBoxLayout(page)
        main_layout.setContentsMargins(0, 6, 0, 0)

        _nl = chr(10)
        tip = QLabel(
            "已保存的牌张模版（万/条/筒 各 1-9）。" + _nl
            + "选中一张牌可查看预览，并在「模版名」下方调整该牌的匹配阈值。" + _nl
            + "阈值越高匹配越严格；某张牌识别不稳时可适当降低。")
        tip.setWordWrap(True)
        tip.setStyleSheet("font-size:13px;padding:6px;color:#2d3436;")
        main_layout.addWidget(tip)

        content_row = QHBoxLayout()
        content_row.setSpacing(8)

        # 左侧：已有牌张模版列表
        left_panel = QWidget()
        left_panel.setFixedWidth(170)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        _left_label = QLabel("已有模版:")
        _left_label.setWordWrap(True)
        left_layout.addWidget(_left_label)
        self.zhang_list = QListWidget()
        self.zhang_list.setMinimumWidth(160)
        self.zhang_list.setSelectionMode(QListWidget.SingleSelection)
        self.zhang_list.setTextElideMode(Qt.ElideNone)
        self.zhang_list.itemClicked.connect(self._on_zhang_selected)
        left_layout.addWidget(self.zhang_list)
        content_row.addWidget(left_panel, 0)

        # 右侧：预览 + 表单 + 按钮
        right_side = QWidget()
        right_side_layout = QVBoxLayout(right_side)
        right_side_layout.setContentsMargins(0, 0, 0, 0)
        right_side_layout.setSpacing(6)

        preview_label = QLabel("模版预览:")
        preview_label.setStyleSheet("font-size:12px;color:#666;padding:2px 4px;")
        right_side_layout.addWidget(preview_label)
        self.zhang_preview = QLabel("（未选择）")
        self.zhang_preview.setAlignment(Qt.AlignCenter)
        self.zhang_preview.setStyleSheet("border:1px dashed #999;color:#999;padding:20px;")
        self.zhang_preview.setMinimumHeight(140)
        right_side_layout.addWidget(self.zhang_preview, 1)

        form = QGridLayout()
        form.addWidget(QLabel("牌种:"), 0, 0)
        self.zhang_kind_label = QLabel("-")
        self.zhang_kind_label.setStyleSheet("font-weight:bold;")
        form.addWidget(self.zhang_kind_label, 0, 1)

        form.addWidget(QLabel("模版名:"), 1, 0)
        self.zhang_name_edit = QLineEdit()
        self.zhang_name_edit.setReadOnly(True)
        form.addWidget(self.zhang_name_edit, 1, 1)

        # 阈值：模版名下方，可调整（需求3）
        form.addWidget(QLabel("阈值:"), 2, 0)
        self.zhang_threshold_edit = QDoubleSpinBox()
        self.zhang_threshold_edit.setRange(0.10, 1.00)
        self.zhang_threshold_edit.setSingleStep(0.05)
        self.zhang_threshold_edit.setValue(0.50)
        self.zhang_threshold_edit.setDecimals(2)
        self.zhang_threshold_edit.setToolTip("该牌匹配的置信度下限（0.1~1.0），越高越严格")
        form.addWidget(self.zhang_threshold_edit, 2, 1)
        right_side_layout.addLayout(form)

        row = QHBoxLayout()
        self.zhang_status = QLabel("")
        self.zhang_status.setStyleSheet("color:#666;")
        row.addWidget(self.zhang_status)
        row.addStretch(1)
        btn_refresh = _QPB("刷新")
        btn_refresh.clicked.connect(self._refresh_zhang_list)
        row.addWidget(btn_refresh)
        btn_save = _QPB("保存阈值")
        btn_save.clicked.connect(self._save_zhang_threshold)
        row.addWidget(btn_save)
        right_side_layout.addLayout(row)

        content_row.addWidget(right_side, 1)
        main_layout.addLayout(content_row, 1)

        self._refresh_zhang_list()
        return page

    def _refresh_zhang_list(self) -> None:
        """刷新「牌张模版」已有模版列表（扫描 wan/tiao/tong 子目录）。"""
        if not hasattr(self, "zhang_list"):
            return
        try:
            from PySide6.QtWidgets import QListWidgetItem
            from PySide6.QtCore import Qt as _Qt
            from robot.decision_library import kind_name
            from robot.recognizer import _kind_from_filename
            self.zhang_list.clear()
            for suit in ("wan", "tiao", "tong"):
                sub = os.path.join(self.template_dir, suit)
                if not os.path.isdir(sub):
                    continue
                for fn in sorted(os.listdir(sub)):
                    if not fn.endswith(".png"):
                        continue
                    kind = _kind_from_filename(fn)
                    if kind is None:
                        continue
                    cn = kind_name(kind)
                    item = QListWidgetItem("%s（%s）" % (cn, fn[:-4]))
                    item.setSizeHint(QSize(0, 32))
                    item.setData(_Qt.UserRole, fn)
                    item.setToolTip("牌种: %s\n文件: %s" % (cn, fn))
                    self.zhang_list.addItem(item)
        except Exception as e:
            import traceback
            traceback.print_exc()

    def _on_zhang_selected(self, item) -> None:
        """选中牌张模版 → 加载阈值到编辑框 + 显示预览。"""
        from PySide6.QtCore import Qt as _Qt
        fn = item.data(_Qt.UserRole) if item is not None else None
        if not fn:
            return
        self._zhang_current_fn = fn
        try:
            from robot.decision_library import kind_name
            from robot.recognizer import _kind_from_filename
            kind = _kind_from_filename(fn)
            self.zhang_kind_label.setText(kind_name(kind) if kind is not None else "-")
            self.zhang_name_edit.setText(fn)
            meta = self._load_zhang_meta()
            info = meta.get(fn) or {}
            try:
                _thr = float(info.get("threshold", 0.50) or 0.50)
            except Exception:
                _thr = 0.50
            self.zhang_threshold_edit.setValue(max(0.10, min(1.00, _thr)))
            # 预览：按 kind 定位到花色子目录
            suit_dir, filename = KIND_TO_PATH.get(kind, (None, None))
            if suit_dir:
                path = os.path.join(self.template_dir, suit_dir, filename)
                if os.path.isfile(path):
                    from robot.ui.crop_widget import load_scaled_pixmap
                    pixmap, _img = load_scaled_pixmap(path)
                    if pixmap is not None:
                        self.zhang_preview.setPixmap(
                            pixmap.scaled(220, 220, Qt.KeepAspectRatio,
                                          Qt.SmoothTransformation))
                        self.zhang_preview.setStyleSheet("border:1px solid #888;")
        except Exception as e:
            import traceback
            traceback.print_exc()

    def _save_zhang_threshold(self) -> None:
        """保存选中牌张模版的阈值到 pai_zhang.json。"""
        from PySide6.QtCore import Qt as _Qt
        fn = getattr(self, "_zhang_current_fn", None)
        if not fn:
            item = self.zhang_list.currentItem() if hasattr(self, "zhang_list") else None
            if item is not None:
                fn = item.data(_Qt.UserRole)
        if not fn:
            QMessageBox.warning(self, "未选择", "请先选择一张牌张模版")
            return
        try:
            thr = float(self.zhang_threshold_edit.value())
        except Exception:
            thr = 0.50
        meta = self._load_zhang_meta()
        info = dict(meta.get(fn) or {})
        info["threshold"] = round(thr, 2)
        meta[fn] = info
        self._save_zhang_meta(meta)
        self.zhang_status.setText("已保存阈值：%s = %.2f" % (fn, thr))

    def _build_region_tab(self) -> QWidget:
        """识别区域设置：框选画面区域并说明用途，供模版匹配限定范围。"""
        from PySide6.QtWidgets import (QLineEdit, QTableWidget, QTableWidgetItem,
                                       QHeaderView, QComboBox as _QC)
        from robot.ui.crop_widget import CropLabel, load_scaled_pixmap

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 6, 0, 0)

        _nl = chr(10)
        tip = QLabel(
            "在截图上框选一块区域，填好名称与描述后保存。" + _nl
            + "• 请出牌提示区：出现提示即代表轮到本机器人出牌（核心判据）" + _nl
            + "• 碰/杠/胡/吃按钮：没有请出牌提示时，若这些按钮出现则触发相应决策" + _nl
            + "• 其他：仅作为模版匹配的限定范围，减少误判")
        tip.setWordWrap(True)
        tip.setStyleSheet("font-size:13px;padding:6px;color:#2d3436;")
        layout.addWidget(tip)

        # 内容行：左侧表格 + 右侧（截图 + 表单 + 按钮）
        content_row = QHBoxLayout()
        content_row.setSpacing(8)

        # 左侧：已有识别区域表格（只显示中文名）
        left_panel = QWidget()
        left_panel.setFixedWidth(150)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        _left_label = QLabel("已有区域:")
        _left_label.setWordWrap(True)
        left_layout.addWidget(_left_label)
        self.region_table = QTableWidget(0, 1)
        self.region_table.setHorizontalHeaderLabels(["区域名"])
        self.region_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.region_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.region_table.itemSelectionChanged.connect(self._on_region_row_selected)
        self.region_table.cellClicked.connect(
            lambda _r, _c: self._on_region_row_selected())
        left_layout.addWidget(self.region_table)
        content_row.addWidget(left_panel, 0)

        # 右侧：VBox（截图 + 表单 + 按钮）
        right_side = QWidget()
        right_side_layout = QVBoxLayout(right_side)
        right_side_layout.setContentsMargins(0, 0, 0, 0)
        right_side_layout.setSpacing(6)

        # 预览图标签
        preview_label = QLabel("预览图:")
        preview_label.setStyleSheet("font-size:12px;color:#666;padding:2px 4px;")
        right_side_layout.addWidget(preview_label)

        pixmap, _img = load_scaled_pixmap(self.screenshot_path, max_w=980, max_h=320)
        if pixmap is None:
            err = QLabel("无法读取截图")
            err.setAlignment(Qt.AlignCenter)
            err.setStyleSheet("color:#c0392b;padding:30px;")
            right_side_layout.addWidget(err, 1)
            self.region_crop = None
            self._region_img = None
        else:
            self.region_crop = CropLabel(pixmap)
            self.region_crop.setAlignment(Qt.AlignCenter)
            # 放进滚动区：截图过大时不会挤掉下方的表格
            scroll_crop = QScrollArea()
            scroll_crop.setWidgetResizable(False)
            scroll_crop.setWidget(self.region_crop)
            scroll_crop.setMinimumHeight(240)
            scroll_crop.setMaximumHeight(360)
            scroll_crop.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            right_side_layout.addWidget(scroll_crop, 1)
            self._region_scroll = scroll_crop
            self._region_img = _img
            # 保存原始截图（用于恢复）
            self._region_full_pixmap = pixmap
            self._region_full_img = _img

        form = QGridLayout()
        # 中文名：仅用于显示，不影响功能（如「胡牌按钮」显示为「胡按钮区」）
        form.addWidget(QLabel("中文名:"), 0, 0)
        self.region_display_name_edit = QLineEdit()
        self.region_display_name_edit.setPlaceholderText("仅用于显示，如「胡牌按钮区」（可选）")
        form.addWidget(self.region_display_name_edit, 0, 1)

        form.addWidget(QLabel("用途:"), 0, 2)
        self.region_purpose_combo = _QC()
        self.region_purpose_combo.addItem("请出牌提示区（判断回合）", "turn_prompt")
        self.region_purpose_combo.addItem("碰 按钮", "pong")
        self.region_purpose_combo.addItem("杠 按钮", "gang")
        self.region_purpose_combo.addItem("胡 按钮", "hu")
        self.region_purpose_combo.addItem("吃 按钮", "chi")
        self.region_purpose_combo.addItem("继续游戏 按钮", "continue")
        self.region_purpose_combo.addItem("手牌区", "hand")
        self.region_purpose_combo.addItem("其他（模版匹配限定范围）", "other")
        form.addWidget(self.region_purpose_combo, 0, 3)

        form.addWidget(QLabel("区域名:"), 1, 0)
        self.region_name_edit = QLineEdit()
        self.region_name_edit.setPlaceholderText("英文/拼音，如 turn_prompt")
        form.addWidget(self.region_name_edit, 1, 1)

        form.addWidget(QLabel("描述:"), 2, 0)
        self.region_desc_edit = QLineEdit()
        self.region_desc_edit.setPlaceholderText("这块区域是干什么用的")
        form.addWidget(self.region_desc_edit, 2, 1, 1, 3)
        right_side_layout.addLayout(form)

        btn_row = QHBoxLayout()
        self.region_status = QLabel("")
        self.region_status.setStyleSheet("color:#666;")
        btn_row.addWidget(self.region_status)
        btn_row.addStretch(1)
        btn_test = QPushButton("测试检测")
        btn_test.setToolTip("用当前截图测试该区域是否能识别到内容")
        btn_test.clicked.connect(self._on_test_region)
        btn_row.addWidget(btn_test)
        btn_add = QPushButton("添加/更新区域")
        btn_add.clicked.connect(self._on_add_region)
        btn_row.addWidget(btn_add)
        right_side_layout.addLayout(btn_row)

        row2 = QHBoxLayout()
        row2.addStretch(1)
        btn_del = QPushButton("删除选中")
        btn_del.clicked.connect(self._on_delete_region)
        row2.addWidget(btn_del)
        btn_reset = QPushButton("重置框选")
        btn_reset.setToolTip("恢复截图上的框选：新区域→清除框选；已选区域→回到原始框选")
        btn_reset.clicked.connect(self._on_reset_regions)
        row2.addWidget(btn_reset)
        right_side_layout.addLayout(row2)

        content_row.addWidget(right_side, 1)
        layout.addLayout(content_row, 1)

        self._refresh_region_table()
        return page

    def _refresh_region_table(self) -> None:
        from PySide6.QtWidgets import QTableWidgetItem
        from robot.region_store import DEFAULTS
        data = self._region_store.all()
        self.region_table.setRowCount(0)
        for key, r in sorted(data.items()):
            if r.get("disabled"):
                continue
            row = self.region_table.rowCount()
            self.region_table.insertRow(row)
            # 只显示中文名：优先显示名，其次区域名（英文/拼音）
            display = r.get("display_name") or r.get("name") or key
            name_item = QTableWidgetItem(display)
            name_item.setData(Qt.UserRole, key)
            # tooltip 保留完整信息（用途/描述/坐标）
            rect = r.get("rect") or []
            rect_txt = ", ".join("%.3f" % v for v in rect) if len(rect) >= 4 else "-"
            name_item.setToolTip("区域名: %s\n用途: %s\n描述: %s\n坐标: %s" % (
                key, r.get("purpose", ""), r.get("desc", ""), rect_txt))
            self.region_table.setItem(row, 0, name_item)

    def _on_region_row_selected(self) -> None:
        """选中表格行时，把该区域的坐标画到截图上，便于核对。"""
        try:
            self._do_region_row_selected()
        except Exception as e:
            import traceback
            logger.error("[区域页签] _on_region_row_selected 异常: %s\n%s", e, traceback.format_exc())

    def _do_region_row_selected(self) -> None:
        logger.info("[区域页签] _on_region_row_selected 被调用")
        if not getattr(self, "region_crop", None):
            return
        rows = self.region_table.selectionModel().selectedRows()
        if not rows:
            logger.info("[区域页签] rows 为空，没有选中任何区域")
            # 没有选中任何区域：恢复原始截图，清掉残留的原始状态
            if getattr(self, "_region_full_pixmap", None):
                self.region_crop.set_pixmap(self._region_full_pixmap)
            self._region_origin = None
            logger.debug("[区域页签] 没有选中行，已清空 origin，恢复原始截图")
            return
        item = self.region_table.item(rows[0].row(), 0)
        if item is None:
            logger.info("[区域页签] item 为 None")
            return
        key = item.data(Qt.UserRole)
        rect = self._region_store.get_rect(key)
        logger.info("[区域页签] 选中 key=%s rect=%s", key, rect)
        if not rect:
            logger.info("[区域页签] rect 为空")
            return
        # 优先加载区域关联的截图（保存区域时的原截图）
        from robot.ui.crop_widget import load_scaled_pixmap, numpy_to_qpixmap
        region_data = self._region_store.get(key) or {}
        linked_shot = region_data.get("screenshot", "") or ""
        logger.info("[区域页签] linked_shot=%s exists=%s", linked_shot, os.path.exists(linked_shot) if linked_shot else False)
        if linked_shot and os.path.exists(linked_shot):
            linked_pixmap, linked_img = load_scaled_pixmap(linked_shot, max_w=980, max_h=320)
            if linked_pixmap is not None and linked_img is not None:
                self.region_crop.set_pixmap(linked_pixmap)
                # 在关联截图上设置框选（区域坐标为相对比例，映射到该截图）
                lh, lw = linked_img.shape[:2]
                x1, y1, x2, y2 = rect
                sx1, sy1 = int(x1 * lw), int(y1 * lh)
                sx2, sy2 = int(x2 * lw), int(y2 * lh)
                self.region_crop.set_selection(sx1, sy1, sx2, sy2)
                self._scroll_region_into_view(sx1, sy1, sx2, sy2)
                logger.debug("[区域页签] 已加载关联截图 key=%s", key)
                self._region_reset = False
                # 保存原始状态
                self._region_origin = {
                    "key": key,
                    "rect": (sx1, sy1, sx2, sy2),
                    "name": key,
                    "desc": region_data.get("desc", ""),
                    "purpose": region_data.get("purpose", "other"),
                    "display_name": region_data.get("display_name", ""),
                    "screenshot": linked_shot,
                }
                self.region_name_edit.setText(key)
                self.region_desc_edit.setText(region_data.get("desc", ""))
                dn = region_data.get("display_name", "")
                if hasattr(self, "region_display_name_edit"):
                    self.region_display_name_edit.setText(dn)
                try:
                    pos = self.region_purpose_combo.findData(region_data.get("purpose", "other"))
                    if pos >= 0:
                        self.region_purpose_combo.setCurrentIndex(pos)
                except Exception:
                    pass
                return
        # 没有关联截图：在「完整截图」上显示该区域位置
        # 注意：不能再把截图裁剪成该区域来显示。裁剪后整张图都是该区域，
        #       保存时会把满幅 0~1 当成区域比例，导致区域位置严重偏移。
        logger.info("[区域页签] 无关联截图，使用完整截图定位")
        img = getattr(self, "_region_full_img", None)
        if img is None:
            img = self._region_img
        if img is None:
            return
        h, w = img.shape[:2]
        x1, y1, x2, y2 = rect
        px1, py1 = int(x1 * w), int(y1 * h)
        px2, py2 = int(x2 * w), int(y2 * h)
        # 始终使用完整截图作为显示底图，保证框选坐标与区域比例同一基准
        full_pm = getattr(self, "_region_full_pixmap", None)
        if full_pm is not None:
            self.region_crop.set_pixmap(full_pm)
            self._region_img = img
            _dh, _dw = full_pm.height(), full_pm.width()
            _sx, _sy = _dw / float(w), _dh / float(h)
            sx1, sy1 = int(px1 * _sx), int(py1 * _sy)
            sx2, sy2 = int(px2 * _sx), int(py2 * _sy)
            self.region_crop.set_selection(sx1, sy1, sx2, sy2)
            self._scroll_region_into_view(sx1, sy1, sx2, sy2)
            logger.debug("[区域页签] 在完整截图上定位区域 key=%s", key)
        # 记住原始状态：重置时回到这里
        self._region_origin = {
            "key": key,
            "rect": (px1, py1, px2, py2),
            "name": key,
            "desc": (self._region_store.get(key) or {}).get("desc", ""),
            "purpose": (self._region_store.get(key) or {}).get("purpose", "other"),
            "display_name": (self._region_store.get(key) or {}).get("display_name", ""),
            "screenshot": "",
        }
        self.region_name_edit.setText(key)
        self.region_desc_edit.setText(
            (self._region_store.get(key) or {}).get("desc", ""))
        # 中文名同步
        dn = (self._region_store.get(key) or {}).get("display_name", "")
        if hasattr(self, "region_display_name_edit"):
            self.region_display_name_edit.setText(dn)
        # 用途下拉也同步
        try:
            pos = self.region_purpose_combo.findData(
                (self._region_store.get(key) or {}).get("purpose", "other"))
            if pos >= 0:
                self.region_purpose_combo.setCurrentIndex(pos)
        except Exception:
            pass
        logger.info("[区域页签] 表单已更新 key=%s desc=%s display_name=%s", key, self.region_desc_edit.text(), dn)

    def _scroll_region_into_view(self, x1, y1, x2, y2) -> None:
        """把框选区域滚动到可视范围内（截图比滚动区大时很有必要）。"""
        scroll = getattr(self, "_region_scroll", None)
        crop = getattr(self, "region_crop", None)
        if scroll is None or crop is None:
            return
        try:
            # 先确保左上角可见，再把右下角也带进来
            scroll.ensureVisible(x1, y1, 40, 40)
            scroll.ensureVisible(x2, y2, 40, 40)
        except Exception:
            pass

    def _on_add_region(self) -> None:
        if not getattr(self, "region_crop", None) or self._region_img is None:
            QMessageBox.warning(self, "无法保存", "截图不可用")
            return
        sel = self.region_crop.selection()
        if sel is None:
            QMessageBox.warning(self, "未选择", "请先在截图上拖拽框选区域")
            return
        key = (self.region_name_edit.text() or "").strip()
        if not key:
            QMessageBox.warning(self, "缺少名称", "请填写区域名（如 turn_prompt）")
            return
        desc = (self.region_desc_edit.text() or "").strip()
        if not desc:
            QMessageBox.warning(self, "缺少描述", "请填写描述，说明这块区域用来干什么")
            return
        # 中文名：仅用于显示，不影响功能
        display_name = (getattr(self, "region_display_name_edit", None) and
                        self.region_display_name_edit.text() or "").strip()

        # 选区坐标来自「当前显示的图片」。选中已有区域时，显示的是该区域裁剪图，
        # 此时若仍用 _region_img（整张截图）的尺寸换算，比例会偏小、黄框偏左。
        # 因此基准尺寸必须取 CropLabel 当前 pixmap 的尺寸。
        _pm = self.region_crop.pixmap()
        if _pm is not None and _pm.width() > 0 and _pm.height() > 0:
            w, h = _pm.width(), _pm.height()
        else:
            h, w = self._region_img.shape[:2]
        if w <= 0 or h <= 0:
            return
        x1, y1, x2, y2 = sel
        rect = [x1 / float(w), y1 / float(h), x2 / float(w), y2 / float(h)]
        purpose = self.region_purpose_combo.currentData() or "other"

        # 如果正在编辑一个已有区域且改了名，先把旧 key 挪走，
        # 否则 upsert 只会新增一条、旧的还留着 —— 表现为"改不动"。
        old_key = None
        origin = getattr(self, "_region_origin", None)
        if isinstance(origin, dict):
            old_key = origin.get("key")
        if old_key and old_key != key:
            try:
                self._region_store.rename(old_key, key)
            except Exception as e:
                logger.debug("区域改名失败：%s", e)

        # 保存截图副本（用于选中区域时预览原截图）
        # 仅当用户重置过框选（重新框选）或这是新区域时才更新关联截图；
        # 若只是修改描述/名称/用途等非截图内容，保留原有关联截图。
        shot_copy = ""
        origin = getattr(self, "_region_origin", None)
        # 注意：若刚改过名，origin 里存的仍是旧 key，需把 old_key 也算作同一区域，
        # 否则「只改名」会被误判为新区域，从而覆盖掉原有关联截图。
        _origin_key = origin.get("key") if isinstance(origin, dict) else None
        _same_region = (_origin_key is not None
                        and (_origin_key == key or _origin_key == old_key))
        keep_old_shot = (isinstance(origin, dict)
                         and _same_region
                         and not getattr(self, "_region_reset", False)
                         and origin.get("screenshot")
                         and os.path.exists(origin["screenshot"]))
        if keep_old_shot:
            shot_copy = origin["screenshot"]
            logger.info("[区域页签] 保留原有关联截图 key=%s shot=%s", key, shot_copy)
        else:
            try:
                import shutil, time as _time
                base = os.path.dirname(self.template_dir)  # .../templates/mahjong
                shot_dir = os.path.join(base, "region_screenshots")
                os.makedirs(shot_dir, exist_ok=True)
                base_name = os.path.basename(self.screenshot_path or "")
                shot_copy = os.path.join(shot_dir, "%s_%s" % (key, base_name))
                if self.screenshot_path and os.path.exists(self.screenshot_path):
                    shutil.copy2(self.screenshot_path, shot_copy)
            except Exception as e:
                logger.debug("保存区域截图副本失败：%s", e)
                shot_copy = ""
        # 保存完成后重置标记
        self._region_reset = False

        ok = self._region_store.upsert(key, rect, name=key, desc=desc, purpose=purpose,
                                       display_name=display_name, screenshot_path=shot_copy)
        if not ok:
            QMessageBox.warning(self, "保存失败", "区域太小或坐标无效")
            return
        self._refresh_region_table()
        self._refresh_other_region_combo()  # 同步刷新「其他模版」页签的区域下拉框
        self.region_status.setText("已保存区域：%s" % key)

        # 手牌区改动 -> 立即同步到「牌张模版」的提取参数并重新提取
        if purpose == "hand":
            self.x1_ratio, self.y1_ratio, self.x2_ratio, self.y2_ratio = (
                rect[0], rect[1], rect[2], rect[3])
            self.region_status.setText("已保存手牌区，牌张模版已按新区域重新提取")
            self._on_reload()

    def _on_test_region(self) -> None:
        """对当前截图测试选中区域（或当前框选区域）的识别效果。"""
        from robot.region_store import region_metrics
        if self._region_img is None:
            QMessageBox.warning(self, "无法测试", "截图不可用")
            return

        rect = None
        label = ""
        rows = self.region_table.selectionModel().selectedRows()
        if rows:
            item = self.region_table.item(rows[0].row(), 0)
            if item is not None:
                key = item.data(Qt.UserRole)
                rect = self._region_store.get_rect(key)
                label = "已选区域 %s" % key
        if rect is None and getattr(self, "region_crop", None):
            sel = self.region_crop.selection()
            if sel:
                h, w = self._region_img.shape[:2]
                x1, y1, x2, y2 = sel
                rect = [x1 / float(w), y1 / float(h), x2 / float(w), y2 / float(h)]
                label = "当前框选区域"
        if rect is None:
            QMessageBox.warning(self, "无可测试区域",
                                "请先在表格选中一个区域，或在截图上框选一块区域")
            return

        m = region_metrics(self._region_img, rect)
        if m is None:
            QMessageBox.warning(self, "测试失败", "区域无效（太小或坐标异常）")
            return
        std, edge, has = m
        self.region_status.setText(
            "%s: std=%.1f edge=%.4f -> %s" % (label, std, edge,
                                              "有内容" if has else "无内容"))
        _nl = chr(10)
        QMessageBox.information(
            self, "区域检测结果",
            _nl.join([
                label,
                "坐标(相对): " + ", ".join("%.3f" % v for v in rect),
                "",
                "灰度标准差: %.1f  (阈值 >= 20)" % std,
                "边缘密度:   %.4f  (阈值 >= 0.085)" % edge,
                "",
                "判定: %s" % ("有内容 ✓" if has else "无内容 ✗"),
                "",
                "说明：按钮/文字出现时边缘密度会明显升高；",
                "空白牌桌区域通常在 0.06 ~ 0.073。",
            ]))

    def _on_delete_region(self) -> None:
        rows = self.region_table.selectionModel().selectedRows()
        if not rows:
            QMessageBox.warning(self, "未选择", "请先在下方表格选中要删除的区域")
            return
        item = self.region_table.item(rows[0].row(), 0)
        if item is None:
            return
        key = item.data(Qt.UserRole)
        if QMessageBox.question(self, "确认", "删除区域「%s」？" % key,
                                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self._region_store.remove(key)
        self._refresh_region_table()
        self.region_status.setText("已删除区域：%s" % key)

    def _on_reset_regions(self) -> None:
        """把截图上的框选恢复到最初状态。

        - 选中了已创建区域：恢复到该区域保存时的框选
        - 没有选中（新画但未保存）：清除框选
        """
        self._region_reset = True
        if not getattr(self, "region_crop", None):
            return

        # 恢复原始截图（如果截图被裁剪了）
        if getattr(self, "_region_full_pixmap", None):
            self.region_crop.set_pixmap(self._region_full_pixmap)

        origin = getattr(self, "_region_origin", None)
        if origin and origin.get("rect"):
            x1, y1, x2, y2 = origin["rect"]
            self.region_crop.set_selection(x1, y1, x2, y2)
            self.region_name_edit.setText(origin.get("name", ""))
            self.region_desc_edit.setText(origin.get("desc", ""))
            try:
                pos = self.region_purpose_combo.findData(origin.get("purpose", "other"))
                if pos >= 0:
                    self.region_purpose_combo.setCurrentIndex(pos)
            except Exception:
                pass
            self.region_status.setText(
                "已恢复到区域「%s」的原始框选" % origin.get("key", ""))
        else:
            self.region_crop.reset_selection()
            self.region_name_edit.clear()
            self.region_desc_edit.clear()
            if hasattr(self, "region_display_name_edit"):
                self.region_display_name_edit.clear()
            self.region_status.setText("已清除框选（新区域）")

    @staticmethod
    def _auto_locate_prompt(img: "np.ndarray"):
        """定位画面中的黄色提示文字（复用识别器的统一实现）。"""
        from robot.recognizer import MahjongRecognizer
        found = MahjongRecognizer.locate_prompt_text(img)
        if not found:
            return None
        x, y, w, h = found
        return (x, y, x + w, y + h)

    def _save_other_template(self) -> None:
        """保存「其他模版」：图片 + 描述元数据。"""
        from robot.ui.crop_widget import load_scaled_pixmap
        import datetime as _dt

        if getattr(self, "crop_label", None) is None:
            QMessageBox.warning(self, "无法保存", "截图不可用")
            return
        sel = self.crop_label.selection()
        if sel is None:
            QMessageBox.warning(self, "未选择", "请先在截图上拖拽框选区域")
            return

        desc = (self.other_desc_edit.text() or "").strip()
        if not desc:
            QMessageBox.warning(self, "缺少描述", "请填写描述，机器人靠它判断模版用途")
            return

        name = (self.other_name_edit.text() or "").strip() or "others"
        bad = set('\/:*?"<>|')
        name = "".join(ch for ch in name if ch not in bad).strip()
        if not name:
            QMessageBox.warning(self, "名称无效", "模版名不能为空或全为非法字符")
            return
        if not name.lower().endswith(".png"):
            name += ".png"

        img = cv2.imread(self.screenshot_path)
        if img is None:
            QMessageBox.warning(self, "失败", "无法读取截图")
            return
        # 选区是按"缩放后显示图"的坐标，需要换算回原图
        # 与识别区域的缩放尺寸一致（max_w=980, max_h=320）
        _pm, disp_img = load_scaled_pixmap(self.screenshot_path, max_w=980, max_h=320)
        ih, iw = img.shape[:2]
        dh, dw = disp_img.shape[:2]
        sx = iw / float(dw) if dw else 1.0
        sy = ih / float(dh) if dh else 1.0
        x1, y1, x2, y2 = sel
        X1, Y1 = int(x1 * sx), int(y1 * sy)
        X2, Y2 = int(x2 * sx), int(y2 * sy)
        X1, Y1 = max(0, X1), max(0, Y1)
        X2, Y2 = min(iw, X2), min(ih, Y2)
        if X2 - X1 < 6 or Y2 - Y1 < 6:
            QMessageBox.warning(self, "选区太小", "请重新框选更大一些的区域")
            return

        crop = img[Y1:Y2, X1:X2]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        std = float(gray.std())
        cw, chh = crop.shape[1], crop.shape[0]
        if std < 5.0:
            QMessageBox.warning(
                self, "选区纹理不足",
                "选区灰度标准差仅 %.1f（< 5.0），几乎是一片纯色，"
                "这种模版匹配时极易误判。请重新框选有内容的区域。" % std)
            return
        if std < 8.0:
            ok = QMessageBox.question(
                self, "纹理偏弱",
                "选区纹理偏弱（std=%.1f）。这类模版可能误判，是否仍然保存？" % std,
                QMessageBox.Yes | QMessageBox.No)
            if ok != QMessageBox.Yes:
                return

        out_dir = self._others_dir()
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, name)

        # 「保存模版」只用于**新增**：若已存在同名模版，提示改用「保存信息」覆盖，
        # 或用不同名字新增，避免误覆盖既有模版（尤其内置模版如 zhunbei/baojiao）。
        if os.path.exists(out_path):
            try:
                from robot.recognizer import MahjongRecognizer as _MR
                _meta = _MR(self.template_dir).load_others_meta() or {}
            except Exception:
                _meta = {}
            exists_in_meta = name in _meta or os.path.splitext(name)[0] in _meta
            if exists_in_meta:
                ok = QMessageBox.question(
                    self, "模版已存在",
                    "已存在同名模版「%s」。\n\n"
                    "· 想**修改**它 → 请在左侧列表选中后点「保存信息」\n"
                    "· 想**新增**别的 → 请换一个模版名\n\n"
                    "仍要继续将**直接覆盖**该模版的图片，是否继续？" % name,
                    QMessageBox.Yes | QMessageBox.No)
                if ok != QMessageBox.Yes:
                    return

        cv2.imwrite(out_path, crop)

        # 写描述元数据
        meta_path = os.path.join(out_dir, "others.json")
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            meta = {}
        region_key = ""
        try:
            region_key = self.other_region_combo.currentData() or ""
        except Exception:
            region_key = ""
        cn_name = (self.other_cn_edit.text() or "").strip()
        meta[name] = {
            "name": cn_name,
            "desc": desc,
            "created": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "size": [cw, chh],
            "std": round(std, 2),
            "region": region_key,
            "threshold": float(getattr(self, "other_threshold_edit", None) and
                              self.other_threshold_edit.value() or 0.50),
        }
        try:
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
        except Exception as e:
            QMessageBox.warning(self, "元数据写入失败", str(e))

        self.other_status.setText("已保存（新增）：%s（%dx%d，std=%.1f）" % (name, cw, chh, std))
        # 新增完成后，当前编辑对象切到这张新模版，方便继续用「保存信息」微调
        self._editing_template_fn = name
        self._refresh_other_list()
        self._select_other_template(name)
        _nl = chr(10)
        QMessageBox.information(
            self, "完成",
            "已保存其他模版：" + _nl + out_path + _nl
            + "描述：" + desc + _nl + _nl
            + "选区 %dx%d，纹理强度 %.1f" % (cw, chh, std))

    # ------------------------------------------------------------------
    # 「其他模版」页：截图 / 删除
    # ------------------------------------------------------------------

    # 内置关键模版名单：机器人主流程依赖，删除会导致功能失效。
    # 名单之外的再按源码扫描判断（双重判定，减少误报）。
    _BUILTIN_TEMPLATES = {
        "baojiao": "报听（荣昌麻将）",
        "zhunbei": "准备",
        "jixuyouxi": "继续游戏",
        "jiesuan": "结算",
        "zailiayiju": "再来一局",
        "tongyi": "同意",
        "qingchupai": "请出牌",
        "dingquezhong": "定缺状态判断",
        "dingque_wan": "定缺-万",
        "dingque_tiao": "定缺-条",
        "dingque_tong": "定缺-筒",
        "huansanzhang": "换三张",
    }

    def _on_take_screenshot_here(self) -> None:
        """截取当前模拟器画面，载入下方识别区域（不关闭对话框）。

        与「重新截图」不同：这里不重置页签、不关闭对话框，
        只把最新画面换进 crop 区域，方便对着新界面重新框选模版。
        """
        import cv2
        try:
            svc = getattr(self, "screenshot_service", None)
            serial = getattr(self, "serial", None)
            if not svc or not serial:
                QMessageBox.warning(self, "无法截图",
                                    "没有可用的截图服务，或当前没有选中模拟器")
                return
            path = svc.take_screenshot(serial)
            if not path:
                QMessageBox.warning(self, "截图失败", "无法截取当前模拟器画面")
                return
            img = cv2.imread(path)
            if img is None:
                QMessageBox.warning(self, "截图失败", "截图文件无法读取")
                return

            # 更新后续「提取」「保存模版」所依据的截图
            self.screenshot_path = path
            self._original_img = img

            # 刷新下方 crop 区域（保留区域下拉框选择，仅清掉旧框选）
            try:
                from robot.ui.crop_widget import load_scaled_pixmap
                pixmap, dimg = load_scaled_pixmap(path, max_w=980, max_h=320)
                if pixmap is not None:
                    self._other_full_pixmap = pixmap
                    self._other_full_img = dimg
                    if getattr(self, "crop_label", None) is not None:
                        self.crop_label.set_pixmap(pixmap)
                        self.crop_label.reset_selection()
                    if getattr(self, "template_preview", None) is not None:
                        self.template_preview.setText("（未提取）")
            except Exception as e:
                self._log_info("刷新识别区域失败：%s" % e)

            try:
                self.other_status.setText("已截取最新画面，可重新框选")
            except Exception:
                pass
            self._log_info("已截取当前模拟器画面，可重新框选模版")
        except Exception as e:
            QMessageBox.warning(self, "截图异常", str(e))

    def _template_in_use(self, fn: str) -> str:
        """判断模版是否正被主程序使用，返回使用处描述（空串表示未被使用）。

        双重判定：
          1) 是否为内置关键模版（查固定名单，最准）
          2) 否则扫描 robot_main.py，看模版名是否以字符串字面量出现
        """
        try:
            stem = os.path.splitext(fn)[0]
            if stem in self._BUILTIN_TEMPLATES:
                return self._BUILTIN_TEMPLATES[stem]
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            robot_py = os.path.join(base, "robot_main.py")
            if os.path.exists(robot_py):
                with open(robot_py, "r", encoding="utf-8", errors="ignore") as f:
                    src = f.read()
                if (chr(34) + stem + chr(34)) in src or (chr(39) + stem + chr(39)) in src:
                    return "机器人主流程（robot_main.py）"
            return ""
        except Exception:
            return ""

    def _on_delete_other_template(self) -> None:
        """删除左侧列表中选中的模版：图片文件 + others.json 元数据。"""
        import json
        try:
            item = None
            if hasattr(self, "other_list"):
                item = self.other_list.currentItem()
            if item is None:
                QMessageBox.information(self, "未选择",
                                        "请先在左侧列表中选择要删除的模版")
                return
            from PySide6.QtCore import Qt as _Qt
            fn = item.data(_Qt.UserRole)
            if not fn:
                return
            display = item.text()

            _nl = chr(10)
            used_by = self._template_in_use(fn)
            tip = ""
            if used_by:
                tip = (_nl + _nl + "⚠ 该模版正被【%s】使用，"
                       "删除后对应功能将失效（如报听、准备、继续游戏等）。" % used_by)

            ok = QMessageBox.question(
                self, "确认删除",
                "确定删除模版「%s」（%s）？%s%s"
                "图片文件与元数据都会被移除，此操作不可恢复。%s"
                % (display, fn, _nl, _nl, tip),
                QMessageBox.Yes | QMessageBox.No)
            if ok != QMessageBox.Yes:
                return

            out_dir = self._others_dir()
            img_path = os.path.join(out_dir, fn)
            removed_img = False
            if os.path.exists(img_path):
                try:
                    os.remove(img_path)
                    removed_img = True
                except Exception as e:
                    QMessageBox.warning(self, "删除失败", "图片文件删除失败：%s" % e)
                    return

            meta_path = os.path.join(out_dir, "others.json")
            removed_meta = False
            if os.path.exists(meta_path):
                try:
                    with open(meta_path, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                    for key in (fn, os.path.splitext(fn)[0]):
                        if key in meta:
                            meta.pop(key, None)
                            removed_meta = True
                    if removed_meta:
                        with open(meta_path, "w", encoding="utf-8") as f:
                            json.dump(meta, f, ensure_ascii=False, indent=2)
                except Exception as e:
                    self._log_info("元数据更新失败：%s" % e)

            self._refresh_other_list()
            try:
                self.other_status.setText("已删除模版 %s" % display)
            except Exception:
                pass
            self._log_info("已删除模版 %s（图片=%s 元数据=%s）"
                           % (fn, removed_img, removed_meta))
        except Exception as e:
            QMessageBox.warning(self, "删除异常", str(e))

    def _refresh_other_list(self):
        """刷新已有「其他模版」列表。"""
        if not hasattr(self, "other_list"):
            return
        try:
            from robot.recognizer import MahjongRecognizer
            from PySide6.QtWidgets import QListWidgetItem
            from PySide6.QtCore import Qt
            rec = MahjongRecognizer(self.template_dir)
            meta = rec.load_others_meta() or {}
            # 获取识别区域名称映射（key -> display_name）
            region_names = {}
            try:
                from robot.region_store import RegionStore
                for rk, rr in (RegionStore().all() or {}).items():
                    region_names[rk] = rr.get("display_name") or rr.get("name") or rk
            except Exception:
                pass
            self.other_list.clear()
            for fn in sorted(meta.keys()):
                info = meta.get(fn) or {}
                cn_name = (info.get("name") or "").strip()  # 中文名（仅界面显示）
                desc = info.get("desc", "")
                region = info.get("region", "")
                # 只显示模版名：优先中文名，其次英文名（文件名）
                display = cn_name if cn_name else fn
                item = QListWidgetItem(display)
                item.setSizeHint(QSize(0, 36))
                # 完整信息作为 tooltip，悬停查看
                item.setToolTip("模版: %s（%s）\n描述: %s\n区域: %s" % (
                    display, fn, desc, region_names.get(region, region) if region else "不限定"))
                item.setData(Qt.UserRole, fn)
                self.other_list.addItem(item)
        except Exception as e:
            import traceback
            traceback.print_exc()

    def _refresh_other_region_combo(self):
        """刷新「其他模版」页签的区域下拉框（区域信息变更后调用）。"""
        if not hasattr(self, "other_region_combo"):
            return
        try:
            current = self.other_region_combo.currentData() or ""
            self.other_region_combo.clear()
            self.other_region_combo.addItem("不限定（整屏搜索）", "")
            for rk, rr in sorted(self._region_store.all().items()):
                if rr.get("disabled"):
                    continue
                rn = rr.get("display_name") or rr.get("name") or rk
                self.other_region_combo.addItem("%s（%s）" % (rn, rk), rk)
            # 恢复之前的选择
            if current:
                idx = self.other_region_combo.findData(current)
                if idx >= 0:
                    self.other_region_combo.setCurrentIndex(idx)
        except Exception as e:
            logger.debug("刷新区域下拉框失败：%s", e)

    def _on_other_template_selected(self, item):
        """选中已有模版 → 加载名称/描述/区域到编辑框，并显示模版图片。"""
        from PySide6.QtCore import Qt
        fn = item.data(Qt.UserRole)
        if not fn:
            fn = item.text().split("—")[0].strip().split(" ")[0]
            if fn and not fn.endswith(".png"):
                fn += ".png"
        if not fn:
            return
        # 记住当前编辑对象：「保存信息」会覆盖这个模版
        self._editing_template_fn = fn
        try:
            from robot.recognizer import MahjongRecognizer
            rec = MahjongRecognizer(self.template_dir)
            meta = rec.load_others_meta() or {}
            info = meta.get(fn) or {}
            # 名称：去掉 .png 后缀
            name = fn[:-4] if fn.endswith(".png") else fn
            self.other_cn_edit.setText((info.get("name") or "").strip())
            self.other_name_edit.setText(name)
            self.other_desc_edit.setText(info.get("desc", ""))
            # 阈值：加载该模版的匹配置信度下限（默认 0.50）
            try:
                _thr = float(info.get("threshold", 0.50) or 0.50)
            except Exception:
                _thr = 0.50
            if hasattr(self, "other_threshold_edit"):
                self.other_threshold_edit.setValue(max(0.10, min(1.00, _thr)))
            region = info.get("region", "")
            idx = self.other_region_combo.findData(region)
            if idx >= 0:
                self.other_region_combo.setCurrentIndex(idx)

            # 模版区域显示模版图片
            tpl_path = os.path.join(self._others_dir(), fn)
            if os.path.isfile(tpl_path):
                from robot.ui.crop_widget import load_scaled_pixmap
                pixmap, _img = load_scaled_pixmap(tpl_path)
                if pixmap is not None and hasattr(self, "template_preview"):
                    self.template_preview.setPixmap(pixmap.scaled(200, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                    self.template_preview.setStyleSheet("border:1px solid #888;")

            # 识别区域显示模版绑定的识别区域截图（若存在），否则显示初始截图
            if getattr(self, "crop_label", None) is not None:
                region_shot = ""
                if region:
                    try:
                        region_data = self._region_store.get(region) or {}
                        region_shot = region_data.get("screenshot", "") or ""
                    except Exception:
                        region_shot = ""
                if region_shot and os.path.isfile(region_shot):
                    from robot.ui.crop_widget import load_scaled_pixmap
                    region_pm, region_img = load_scaled_pixmap(region_shot, max_w=980, max_h=320)
                    if region_pm is not None:
                        self.crop_label.set_pixmap(region_pm)
                        # 设置框选区域（模版绑定的识别区域的矩形）
                        if region and region_img is not None and getattr(region_img, "size", 0) > 0:
                            rrect = self._region_store.get_rect(region)
                            if rrect and len(rrect) >= 4:
                                h, w = region_img.shape[:2]
                                sx1 = int(rrect[0] * w); sy1 = int(rrect[1] * h)
                                sx2 = int(rrect[2] * w); sy2 = int(rrect[3] * h)
                                if sx2 > sx1 and sy2 > sy1:
                                    self.crop_label.set_selection(sx1, sy1, sx2, sy2)
                                else:
                                    self.crop_label.reset_selection()
                            else:
                                self.crop_label.reset_selection()
                        else:
                            self.crop_label.reset_selection()
                        self.other_status.setText("已加载：%s（识别区域截图：%s）" % (fn, region))
                    else:
                        self.crop_label.set_pixmap(self._other_full_pixmap)
                        self.crop_label.reset_selection()
                else:
                    if getattr(self, "_other_full_pixmap", None) is not None:
                        self.crop_label.set_pixmap(self._other_full_pixmap)
                        self.crop_label.reset_selection()

            self.other_status.setText("已加载：%s（可编辑描述/区域后点「保存信息」）" % fn)
        except Exception as e:
            logger.debug("加载模版失败：%s", e)

    def _select_other_template(self, fn: str) -> None:
        """按文件名在左侧列表中选中并高亮某项。"""
        try:
            from PySide6.QtCore import Qt as _Qt
            if not hasattr(self, "other_list"):
                return
            for i in range(self.other_list.count()):
                it = self.other_list.item(i)
                if it and it.data(_Qt.UserRole) == fn:
                    self.other_list.setCurrentItem(it)
                    self._editing_template_fn = fn
                    return
        except Exception:
            pass

    def _on_save_other_info(self):
        """修改并保存**已有模版**：覆盖原有模版，不新增。

        可修改：模版图片（在截图上重新框选时）、中文名、模版名、描述、识别区域。
        - 若在截图上重新框选了区域 → 用新选区覆盖原模版图片
        - 若没框选 → 只更新信息，图片保持不变
        - 若改了「模版名」→ 原文件改名为新文件名（原模版被接管，不产生副本）
        """
        import json
        from robot.ui.crop_widget import load_scaled_pixmap
        import datetime as _dt

        # 必须先在左侧列表选中一个已有模版
        old_fn = getattr(self, "_editing_template_fn", None)
        if not old_fn:
            try:
                from PySide6.QtCore import Qt as _Qt
                item = self.other_list.currentItem() if hasattr(self, "other_list") else None
                if item is not None:
                    old_fn = item.data(_Qt.UserRole)
            except Exception:
                old_fn = None
        if not old_fn:
            QMessageBox.warning(
                self, "未选中模版",
                "请先在左侧列表中选择要修改的模版。\n\n"
                "（新增模版请用「保存模版」）")
            return

        name = (self.other_name_edit.text() or "").strip()
        if not name:
            QMessageBox.warning(self, "缺少名称", "请填写模版名")
            return
        bad = set('\\/:*?"<>|')
        name = "".join(ch for ch in name if ch not in bad).strip()
        if not name:
            QMessageBox.warning(self, "名称无效", "模版名不能为空或全为非法字符")
            return
        if not name.lower().endswith(".png"):
            name += ".png"

        out_dir = self._others_dir()
        meta_path = os.path.join(out_dir, "others.json")
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            meta = {}

        # 原模版必须存在（元数据或图片文件任一存在即可）
        old_img = os.path.join(out_dir, old_fn)
        old_meta = meta.get(old_fn) or meta.get(os.path.splitext(old_fn)[0])
        if not os.path.isfile(old_img) and old_meta is None:
            QMessageBox.warning(self, "模版不存在", "找不到原模版 %s" % old_fn)
            return

        # ---- 1) 若重新框选了区域，则用新选区覆盖模版图片 ----
        replaced_img = False
        new_size = None
        new_std = None
        sel = None
        if getattr(self, "crop_label", None) is not None:
            try:
                sel = self.crop_label.selection()
            except Exception:
                sel = None
        if sel is not None:
            import cv2
            img = cv2.imread(self.screenshot_path)
            if img is None:
                QMessageBox.warning(self, "失败", "无法读取截图")
                return
            _pm, disp_img = load_scaled_pixmap(self.screenshot_path, max_w=980, max_h=320)
            ih, iw = img.shape[:2]
            dh, dw = disp_img.shape[:2]
            sx = iw / float(dw) if dw else 1.0
            sy = ih / float(dh) if dh else 1.0
            x1, y1, x2, y2 = sel
            X1, Y1 = int(x1 * sx), int(y1 * sy)
            X2, Y2 = int(x2 * sx), int(y2 * sy)
            X1, Y1 = max(0, X1), max(0, Y1)
            X2, Y2 = min(iw, X2), min(ih, Y2)
            if X2 - X1 < 6 or Y2 - Y1 < 6:
                QMessageBox.warning(self, "选区太小", "请重新框选更大一些的区域")
                return
            crop = img[Y1:Y2, X1:X2]
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            new_std = float(gray.std())
            if new_std < 5.0:
                QMessageBox.warning(
                    self, "选区纹理不足",
                    "选区灰度标准差仅 %.1f（< 5.0），几乎是一片纯色，"
                    "这种模版匹配时极易误判。请重新框选有内容的区域。" % new_std)
                return
            new_size = [crop.shape[1], crop.shape[0]]
            # 先写到临时名，处理完改名一起落盘
            tmp_path = os.path.join(out_dir, "__editing_tmp.png")
            cv2.imwrite(tmp_path, crop)
            replaced_img = True

        # ---- 2) 处理改名：原文件改名，不产生副本 ----
        renamed = False
        if name != old_fn:
            if os.path.exists(os.path.join(out_dir, name)):
                ok = QMessageBox.question(
                    self, "目标已存在",
                    "已存在同名模版「%s」。\n\n继续将覆盖它（原模版 %s 被改名接管）。"
                    % (name, old_fn),
                    QMessageBox.Yes | QMessageBox.No)
                if ok != QMessageBox.Yes:
                    # 清掉临时文件
                    try:
                        os.remove(os.path.join(out_dir, "__editing_tmp.png"))
                    except Exception:
                        pass
                    return
                try:
                    os.remove(os.path.join(out_dir, name))
                except Exception:
                    pass
                meta.pop(name, None)
            try:
                if os.path.isfile(old_img):
                    os.rename(old_img, os.path.join(out_dir, name))
                    renamed = True
            except Exception as e:
                QMessageBox.warning(self, "改名失败", str(e))
                try:
                    os.remove(os.path.join(out_dir, "__editing_tmp.png"))
                except Exception:
                    pass
                return
            # 元数据迁到新键
            meta.pop(os.path.splitext(old_fn)[0], None)
            meta[name] = old_meta or {}

        # 若替换了图片，把临时文件落到最终文件名
        if replaced_img:
            tmp_path = os.path.join(out_dir, "__editing_tmp.png")
            try:
                os.replace(tmp_path, os.path.join(out_dir, name))
            except Exception as e:
                QMessageBox.warning(self, "写入失败", str(e))
                return

        # ---- 3) 更新元数据 ----
        entry = meta.get(name)
        if not isinstance(entry, dict):
            entry = {}
        entry["name"] = (self.other_cn_edit.text() or "").strip()
        entry["desc"] = (self.other_desc_edit.text() or "").strip()
        entry["region"] = self.other_region_combo.currentData() or ""
        # 阈值：更新该模版的匹配置信度下限
        try:
            entry["threshold"] = float(self.other_threshold_edit.value())
        except Exception:
            entry["threshold"] = 0.50
        entry.setdefault("created", _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        if new_size is not None:
            entry["size"] = new_size
        if new_std is not None:
            entry["std"] = round(new_std, 2)
        meta[name] = entry
        # 清理旧键（改名时可能残留）
        if renamed:
            meta.pop(old_fn, None)
            meta.pop(os.path.splitext(old_fn)[0], None)

        try:
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))
            return

        # 记录当前编辑对象
        self._editing_template_fn = name

        parts = ["已保存"]
        if renamed:
            parts.append("已改名 %s → %s" % (old_fn, name))
        if replaced_img:
            parts.append("图片已替换（%dx%d，std=%.1f）"
                         % (new_size[0], new_size[1], new_std))
        self.other_status.setText("；".join(parts) + "：%s" % name)
        self._refresh_other_list()
        # 列表刷新后重新选中该项
        self._select_other_template(name)

    def _on_cancel(self):
        """取消并保存参数。"""
        self._save_params()
        self.reject()

    def _show_adjust_dialog(self):
        """显示调整参数对话框 - 包含 y1, y2, x1, x2, 偏移量输入。"""
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QGridLayout, QDoubleSpinBox, QLabel, QDialogButtonBox
        
        dlg = QDialog(self)
        dlg.setWindowTitle("调整参数")
        dlg.resize(320, 300)
        
        layout = QVBoxLayout(dlg)
        grid = QGridLayout()
        
        # Y1
        grid.addWidget(QLabel("Y1 (上边界):"), 1, 0)
        y1_spin = QDoubleSpinBox()
        y1_spin.setRange(0.0, 1.0)
        y1_spin.setDecimals(2)
        y1_spin.setSingleStep(0.01)
        y1_spin.setValue(self.y1_ratio)
        grid.addWidget(y1_spin, 1, 1)
        
        # Y2
        grid.addWidget(QLabel("Y2 (下边界):"), 2, 0)
        y2_spin = QDoubleSpinBox()
        y2_spin.setRange(0.0, 1.0)
        y2_spin.setDecimals(2)
        y2_spin.setSingleStep(0.01)
        y2_spin.setValue(self.y2_ratio)
        grid.addWidget(y2_spin, 2, 1)
        
        # X1
        grid.addWidget(QLabel("X1 (左边界):"), 3, 0)
        x1_spin = QDoubleSpinBox()
        x1_spin.setRange(0.0, 1.0)
        x1_spin.setDecimals(2)
        x1_spin.setSingleStep(0.01)
        x1_spin.setValue(self.x1_ratio)
        grid.addWidget(x1_spin, 3, 1)
        
        # X2
        grid.addWidget(QLabel("X2 (右边界):"), 4, 0)
        x2_spin = QDoubleSpinBox()
        x2_spin.setRange(0.0, 1.0)
        x2_spin.setDecimals(2)
        x2_spin.setSingleStep(0.01)
        x2_spin.setValue(self.x2_ratio)
        grid.addWidget(x2_spin, 4, 1)
        
        # 偏移量
        grid.addWidget(QLabel("最后一张保留:"), 5, 0)
        keep_spin = QDoubleSpinBox()
        keep_spin.setRange(0.5, 1.0)
        keep_spin.setDecimals(2)
        keep_spin.setSingleStep(0.01)
        keep_spin.setValue(self.keep_ratio)
        grid.addWidget(keep_spin, 5, 1)

        # 牌面居中裁剪保留比例
        grid.addWidget(QLabel("牌面保留:"), 6, 0)
        trim_spin = QDoubleSpinBox()
        trim_spin.setRange(0.50, 1.0)
        trim_spin.setDecimals(2)
        trim_spin.setSingleStep(0.01)
        trim_spin.setValue(self.trim_ratio)
        trim_spin.setToolTip("提取牌面后居中裁剪，保留的比例。0.95 = 四周各裁掉 2.5%")
        grid.addWidget(trim_spin, 6, 1)

        _nl = chr(10)
        tip = QLabel("牌面保留：裁掉牌面四周边框只留中心部分。" + _nl
                     + "1.00 = 不裁剪；0.95 = 四周各裁 2.5%。" + _nl
                     + "相近牌（4筒/6筒）裁剪过多会降低区分度。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#666;font-size:11px;")
        grid.addWidget(tip, 7, 0, 1, 2)

        layout.addLayout(grid)
        
        # 按钮
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        layout.addWidget(btns)
        
        if dlg.exec() == QDialog.Accepted:
            self.y1_ratio = y1_spin.value()
            self.y2_ratio = y2_spin.value()
            self.x1_ratio = x1_spin.value()
            self.x2_ratio = x2_spin.value()
            self.keep_ratio = keep_spin.value()
            self.trim_ratio = trim_spin.value()

            # 保存参数
            self._save_params()
            
            # 重新提取
            self._on_reload()

    def _current_device_type(self) -> str:
        """根据当前选中设备判断类型："emulator" / "phone"。

        真机 serial 形如 WDHVB20901007856（不带端口），
        模拟器是 127.0.0.1:xxxxx。
        """
        serial = ""
        try:
            serial = self.cmb_emulator.currentData() or ""
        except Exception:
            serial = ""
        if not serial:
            try:
                serial = self.serial or ""
            except Exception:
                serial = ""
        if not serial:
            return "emulator"
        s = str(serial)
        if s.startswith("127.0.0.1:") or s.startswith("emulator-"):
            return "emulator"
        return "phone"

    def _rebuild_region_store(self) -> None:
        """按当前选中设备重建 region_store（切换设备时调用）。"""
        try:
            from robot.region_store import RegionStore
            self._region_store = RegionStore(
                device_type=self._current_device_type())
            self._log_info("识别区域配置切换到：%s（%s）"
                           % (os.path.basename(self._region_store.path),
                              self._current_device_type()))
        except Exception as e:
            logger.debug("重建 region_store 失败：%s", e)

    def _on_emulator_changed(self) -> None:
        """模拟器切换：重新截图，重置所有页签内容，保留当前副露识别区。"""
        if not getattr(self, "screenshot_service", None):
            return
        new_serial = self.cmb_emulator.currentData()
        if not new_serial:
            return
        if new_serial == self.serial and getattr(self, "_emu_ready", False):
            return
        try:
            screenshot_path = self.screenshot_service.take_screenshot(new_serial)
            if not screenshot_path:
                QMessageBox.warning(self, "截图失败", "无法截取新模拟器画面")
                self._restore_emulator_selection()
                return
            self._log_info("模拟器切换，重新截图: " + str(new_serial))
            # 更新截图来源
            self.screenshot_path = screenshot_path
            self.serial = new_serial
            self.emulator_index = new_serial
            # 设备变了 → 区域配置可能不同（真机/模拟器），重建 RegionStore
            self._rebuild_region_store()
            try:
                self._original_img = cv2.imread(screenshot_path)
            except Exception:
                self._original_img = None
            # 重置页签内容到初始状态
            self._reset_for_new_screenshot()
            # 套用当前副露识别区坐标（若已选）
            self._apply_current_meld_region()
            # 重新提取并重建牌张网格
            self._extract_tiles()
            self._rebuild_tile_grid()
            # 刷新两个页签的预览图与选中状态
            self._refresh_screenshot_previews()
            if self.tiles:
                self._log_info("已切换模拟器并重新截图（%d 张牌）" % len(self.tiles))
            else:
                self._log_info("已切换模拟器并重新截图，但未提取到牌面")
        except Exception as ex:
            logger.error("模拟器切换处理异常: " + str(ex))
            QMessageBox.warning(self, "异常", str(ex))

    def _restore_emulator_selection(self) -> None:
        """截图失败时，把下拉框还原到之前的模拟器。"""
        try:
            self.cmb_emulator.blockSignals(True)
            pos = self.cmb_emulator.findData(self.serial)
            if pos >= 0:
                self.cmb_emulator.setCurrentIndex(pos)
            self.cmb_emulator.blockSignals(False)
        except Exception:
            pass

    def _apply_current_meld_region(self) -> None:
        """把当前副露下拉框所选区域的坐标套用到提取参数上。"""
        try:
            key = self.cmb_meld.currentData()
            region = getattr(self, "_meld_regions", {}).get(key)
            if not region:
                return
            x1, y1, x2, y2 = region["rect"]
            self.x1_ratio, self.y1_ratio = float(x1), float(y1)
            self.x2_ratio, self.y2_ratio = float(x2), float(y2)
            self.expected_tiles = region.get("_tiles")
        except Exception:
            pass

    def _refresh_screenshot_previews(self) -> None:
        """切换模拟器后，把两个页签的预览图刷新为新截图并清空选中。"""
        from robot.ui.crop_widget import load_scaled_pixmap
        # ---------- 模版设置页签 ----------
        try:
            if getattr(self, "crop_label", None) is not None:
                pm, img = load_scaled_pixmap(self.screenshot_path, max_w=980, max_h=320)
                if pm is not None:
                    self._other_full_pixmap = pm
                    self._other_full_img = img
                    self.crop_label.set_pixmap(pm)
                    try:
                        self.crop_label.reset_selection()
                    except Exception:
                        pass
            if hasattr(self, "other_list"):
                self.other_list.clearSelection()
                self.other_list.setCurrentRow(-1)
        except Exception as ex:
            logger.warning("[提取模版] 刷新模版设置预览失败：%s", ex)

        # ---------- 识别区域设置页签 ----------
        try:
            if getattr(self, "region_crop", None) is not None:
                pm, img = load_scaled_pixmap(self.screenshot_path, max_w=980, max_h=320)
                if pm is not None:
                    self._region_full_pixmap = pm
                    self._region_full_img = img
                    self._region_img = img
                    self.region_crop.set_pixmap(pm)
                    try:
                        self.region_crop.reset_selection()
                    except Exception:
                        pass
            if hasattr(self, "region_table") and self.region_table is not None:
                self.region_table.clearSelection()
                self.region_table.setCurrentCell(-1, -1)
            self._region_origin = None
        except Exception as ex:
            logger.warning("[提取模版] 刷新识别区域预览失败：%s", ex)

        # ---------- 两个页签的列表/表格都重建 ----------
        try:
            self._refresh_other_list()
        except Exception:
            pass
        try:
            self._refresh_region_table()
        except Exception:
            pass

    def _populate_meld_combo(self) -> None:
        """填充副露下拉框：列出「识别区域设置」中 purpose=hand 的手牌识别区。"""
        try:
            from robot.region_store import RegionStore
            store = RegionStore()
            regions = store.find_by_purpose("hand") or []
        except Exception as ex:
            logger.warning("[提取模版] 读取手牌识别区失败：%s", ex)
            regions = []
        self._meld_regions = {}
        # 按副露数量排序：从 desc 里解析「N副露」，解析不到排最后
        import re as _re
        def _meld_num(item):
            m = _re.search(r"(\d+)\s*副露", (item.get("desc") or ""))
            return int(m.group(1)) if m else 99
        regions = sorted(regions, key=_meld_num)
        self.cmb_meld.blockSignals(True)
        self.cmb_meld.clear()
        for r in regions:
            key = r.get("key")
            desc = (r.get("desc") or "").strip()
            disp = (r.get("display_name") or "").strip() or r.get("name") or key
            label = desc if desc else disp
            self.cmb_meld.addItem(label, key)
            # 从描述里解析期望牌张数：
            #   「1副露，11张手牌识别区」→ 11（优先「N张」）
            #   「3副露，5手牌识别区」  → 5（次选「N手牌」）
            m = _re.search(r"(\d+)\s*张", desc) or _re.search(r"(\d+)\s*手牌", desc)
            r["_tiles"] = int(m.group(1)) if m else None
            self._meld_regions[key] = r
        if not regions:
            self.cmb_meld.addItem("(未配置手牌识别区)", None)
        self.cmb_meld.blockSignals(False)
        # 选中与当前参数最接近的区域
        self._sync_meld_selection()
        logger.info("[提取模版] 副露下拉框已填充 %d 项", self.cmb_meld.count())

    def _sync_meld_selection(self) -> None:
        """根据当前 x/y 比例，选中匹配的手牌识别区。"""
        try:
            best_i, best_d = -1, None
            for i in range(self.cmb_meld.count()):
                key = self.cmb_meld.itemData(i)
                r = getattr(self, "_meld_regions", {}).get(key)
                if not r:
                    continue
                x1, y1, x2, y2 = r["rect"]
                d = (abs(x1 - self.x1_ratio) + abs(y1 - self.y1_ratio)
                     + abs(x2 - self.x2_ratio) + abs(y2 - self.y2_ratio))
                if best_d is None or d < best_d:
                    best_i, best_d = i, d
            if best_i >= 0 and best_d is not None and best_d < 0.5:
                self.cmb_meld.blockSignals(True)
                self.cmb_meld.setCurrentIndex(best_i)
                self.cmb_meld.blockSignals(False)
                # 同步期望张数
                _k = self.cmb_meld.itemData(best_i)
                _r = getattr(self, "_meld_regions", {}).get(_k) or {}
                self.expected_tiles = _r.get("_tiles")
        except Exception as ex:
            logger.debug("[提取模版] 同步副露选择失败：%s", ex)

    def _on_meld_changed(self) -> None:
        """副露/手牌识别区切换：套用该区域的坐标并重新提取牌面。"""
        key = self.cmb_meld.currentData()
        if not key:
            return
        region = getattr(self, "_meld_regions", {}).get(key)
        if not region:
            return
        try:
            x1, y1, x2, y2 = region["rect"]
        except Exception:
            return
        self.x1_ratio, self.y1_ratio = float(x1), float(y1)
        self.x2_ratio, self.y2_ratio = float(x2), float(y2)
        # 该识别区期望的牌张数（None=自动）
        self.expected_tiles = region.get("_tiles")
        # 刷新参数显示
        try:
            for lbl in self.findChildren(QLabel):
                t = lbl.text() or ""
                if t.startswith("当前参数:"):
                    lbl.setText("当前参数: Y1=%.2f Y2=%.2f X1=%.2f X2=%.2f"
                                % (self.y1_ratio, self.y2_ratio,
                                   self.x1_ratio, self.x2_ratio))
                    break
        except Exception:
            pass
        # 重新提取并重建牌张网格
        self._extract_tiles()
        self._rebuild_tile_grid()
        desc = (region.get("desc") or region.get("display_name") or key)
        if self.tiles:
            self._log_info("已切换手牌识别区：%s（%d 张）" % (desc, len(self.tiles)))
        else:
            self._log_info("已切换手牌识别区：%s，但未提取到牌面" % desc)

    def _rebuild_tile_grid(self) -> None:
        """按当前 self.tiles 重建牌张网格（供副露/模拟器切换复用）。"""
        try:
            for w in self.widget_map.values():
                w.setParent(None)
                w.deleteLater()
            self.widget_map.clear()
            container = QWidget()
            grid = QGridLayout(container)
            grid.setSpacing(8)
            grid.setContentsMargins(10, 10, 10, 10)
            for i, tile in enumerate(self.tiles):
                preselected = self._match_tile(tile)
                w = TileLabelWidget(i, tile, preselected_kind=preselected)
                grid.addWidget(w, i // 7, i % 7)
                self.widget_map[i] = w
            if not self.tiles:
                hint = QLabel("未能从当前截图提取到牌面。" + chr(10)
                              + "可切换副露/调整参数后重试。")
                hint.setAlignment(Qt.AlignCenter)
                hint.setStyleSheet("color:#b2bec3;padding:40px;")
                grid.addWidget(hint, 0, 0)
            grid.setRowStretch(grid.rowCount(), 1)
            grid.setColumnStretch(grid.columnCount(), 1)
            scroll = getattr(self, "_tile_scroll", None)
            if scroll is not None:
                scroll.setWidget(container)
            else:
                self._tile_scroll = None
        except Exception as ex:
            logger.error("[提取模版] 重建牌张网格失败：%s", ex)

    def _reset_for_new_screenshot(self) -> None:
        """重置所有内容到初始状态，准备新截图处理。"""
        # 清除现有 widgets
        for w in self.widget_map.values():
            w.setParent(None)
            w.deleteLater()
        self.widget_map.clear()
        self.tiles.clear()
        # 重置参数到默认配置
        self.y1_ratio = 0.80
        self.y2_ratio = 0.97
        self.x1_ratio = 0.04
        self.x2_ratio = 0.96
        self.keep_ratio = 0.8
        self.trim_ratio = 1.0
        # 重置区域相关状态
        self._region_origin = None
        self._region_reset = False
        # 重置识别区域表格选择
        if hasattr(self, "region_table") and self.region_table is not None:
            self.region_table.clearSelection()
            self.region_table.setCurrentCell(-1, -1)
            if getattr(self, "_region_full_pixmap", None):
                from robot.ui.crop_widget import load_scaled_pixmap
                self.region_crop.set_pixmap(self._region_full_pixmap)
    def _on_re_screenshot(self):
        """重新截图并提取 - 关闭当前对话框，重新打开。"""
        if self.screenshot_service and self.serial:
            try:
                screenshot_path = self.screenshot_service.take_screenshot(self.serial)
                if screenshot_path:
                    # 保存当前参数
                    params = {
                        'y1': self.y1_ratio,
                        'y2': self.y2_ratio,
                        'x1': self.x1_ratio,
                        'x2': self.x2_ratio,
                        'keep_ratio': self.keep_ratio,
                        'trim_ratio': self.trim_ratio,
                    }
                    # 关闭当前对话框，重新打开
                    self.reject()
                    # 延迟打开新对话框
                    from PySide6.QtCore import QTimer
                    QTimer.singleShot(100, lambda: self._reopen_dialog(screenshot_path, params))
                else:
                    QMessageBox.warning(self, "截图失败", "无法截图，请使用现有截图")
            except Exception as e:
                QMessageBox.warning(self, "截图异常", str(e))
        else:
            QMessageBox.warning(self, "提示", "没有截图服务，请使用现有截图")

    def _reopen_dialog(self, screenshot_path, params):
        """用新截图重新打开对话框。

        注意：TemplateLabelerDialog.__init__ 里已经完成 _extract_tiles + _build_ui，
        这里**不能**再调一次，否则界面上是第一次构建的控件，
        而成员变量指向第二次构建的控件，导致点击表格/拖动框全部失效。
        """
        dlg = TemplateLabelerDialog(
            screenshot_path, self.template_dir, self.parent(),
            screenshot_service=self.screenshot_service, serial=self.serial,
            params=params,
            # 必须把模拟器列表带过去，否则重新打开后右上角下拉框是空的
            emulator_instances=getattr(self, "_emulator_instances", None),
        )
        dlg.exec()

    def _on_reload(self):
        """重新提取牌面。"""
        # 清除现有 widgets
        for w in self.widget_map.values():
            w.setParent(None)
            w.deleteLater()
        self.widget_map.clear()
        self.tiles.clear()
        
        # 重新提取
        self._extract_tiles()
        if not self.tiles:
            QMessageBox.warning(self, "提取失败", "无法提取牌面，请调整区域参数")
            return
        
        # 重新构建 UI
        grid = QGridLayout()
        grid.setSpacing(8)
        grid.setContentsMargins(10, 10, 10, 10)
        
        for i, tile in enumerate(self.tiles):
            preselected = self._match_tile(tile)
            w = TileLabelWidget(i, tile, screenshot_service=self.screenshot_service, preselected_kind=preselected)
            grid.addWidget(w, i // 7, i % 7)
            self.widget_map[i] = w
        
        # 替换 grid - 用牌张页签自己的滚动区（对话框里现在有多个 QScrollArea，
        # 不能用 findChild 猜）
        scroll = getattr(self, "_tile_scroll", None)
        if scroll:
            new_container = QWidget()
            new_container.setLayout(grid)
            # 注意：setWidget() 会由 QScrollArea 接管并销毁旧容器，
            # 之后不能再访问 old_container（否则 RuntimeError: already deleted）
            scroll.setWidget(new_container)

    def _save_all(self):
        """保存标注的模板。"""
        count = 0
        for tile_id, widget in self.widget_map.items():
            if widget.kind is None or widget.kind < 0:
                continue
            suit_dir, filename = KIND_TO_PATH.get(widget.kind, (None, None))
            if suit_dir is None:
                continue
            dest_dir = os.path.join(self.template_dir, suit_dir)
            os.makedirs(dest_dir, exist_ok=True)
            dest_path = os.path.join(dest_dir, filename)
            cv2.imwrite(dest_path, self.tiles[tile_id])
            count += 1

        if count == 0:
            QMessageBox.warning(self, "无标注", "没有标注任何牌，请为每张牌选择种类")
            return

        QMessageBox.information(self, "完成", f"已保存 {count} 张模板")
        self.accept()

    def get_labels(self) -> Dict[int, int]:
        return {tid: w.kind for tid, w in self.widget_map.items() if w.kind is not None and w.kind >= 0}

def open_template_labeler(screenshot_path: str, template_dir: str, parent=None,
                          screenshot_service=None, serial=None,
                          emulator_instances=None):
    """打开模板标注对话框。

    修复：以前 `if dlg.tiles:` 导致牌张提取失败时对话框根本不弹出。
    但用户选模拟器截图的目的可能是用「其他模版」或「识别区域设置」页签，
    牌张提取失败不应阻止对话框打开。
    """
    dlg = TemplateLabelerDialog(screenshot_path, template_dir, parent,
                                screenshot_service=screenshot_service, serial=serial,
                                emulator_instances=emulator_instances)
    dlg.exec()