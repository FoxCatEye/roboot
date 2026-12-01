# -*- coding: utf-8 -*-
"""框选组件：在截图上拖拽选出矩形区域，供模版学习复用。"""
from __future__ import annotations

from typing import Optional

import cv2
import numpy as np
from PySide6.QtCore import Qt, QRect, QPoint
from PySide6.QtGui import QImage, QPixmap, QPainter, QPen, QColor
from PySide6.QtWidgets import QLabel


def numpy_to_qpixmap(arr: np.ndarray) -> QPixmap:
    """numpy BGR 数组转 QPixmap（保证 C-contiguous 且颜色正确）。"""
    arr = np.ascontiguousarray(arr)
    arr_rgb = cv2.cvtColor(arr, cv2.COLOR_BGR2RGB)
    h, w = arr_rgb.shape[:2]
    qimg = QImage(arr_rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)


def load_scaled_pixmap(path: str, max_w: int = 980, max_h: int = 520):
    """读取截图并等比缩放到可显示尺寸，返回 (pixmap, img) 或 (None, None)。"""
    img = cv2.imread(path)
    if img is None:
        return None, None
    h, w = img.shape[:2]
    scale = min(max_w / float(w), max_h / float(h), 1.0)
    if scale < 1.0:
        img = cv2.resize(img, (int(w * scale), int(h * scale)),
                         interpolation=cv2.INTER_AREA)
    return numpy_to_qpixmap(img), img


class CropLabel(QLabel):
    """带可拖拽框选的图片标签。

    支持：
        - 空白处拖拽：绘制新框
        - 拖框内部：整体平移
        - 拖框边/角：调整大小（鼠标悬停会变对应方向光标）
    """

    HANDLE_TOL = 6  # 边缘/角命中容差（像素）

    def __init__(self, pixmap: QPixmap, parent=None):
        super().__init__(parent)
        self._pixmap = pixmap
        self.setPixmap(pixmap)
        # 固定为图片尺寸：避免被布局拉伸后，选区坐标与图片像素错位
        self.setFixedSize(pixmap.size())
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self._start: Optional[QPoint] = None
        self._end: Optional[QPoint] = None
        self._scale = 1.0
        # 拖动状态
        self._mode: Optional[str] = None   # new/move/l/r/t/b/tl/tr/bl/br
        self._drag_from: Optional[QPoint] = None
        self._origin_rect = None            # 拖动开始时的选区 (x1,y1,x2,y2) 显示坐标

    # ---------------- 坐标 ----------------

    def set_pixmap(self, pixmap: QPixmap):
        """切换显示的图片（更新 _pixmap 用于缩放计算）。"""
        self._pixmap = pixmap
        self.setPixmap(pixmap)
        self.setFixedSize(pixmap.size())

    def scale_factor(self) -> float:
        if self._pixmap.width() == 0:
            return 1.0
        return self.width() / float(self._pixmap.width())

    def _disp_rect(self):
        """当前选区的显示坐标 (x1,y1,x2,y2)，无选区返回 None。"""
        if self._start is None or self._end is None:
            return None
        x1, x2 = sorted([self._start.x(), self._end.x()])
        y1, y2 = sorted([self._start.y(), self._end.y()])
        return (x1, y1, x2, y2)

    def _apply_rect(self, x1, y1, x2, y2):
        """夹取到图片范围内并写回选区。"""
        w, h = self.width(), self.height()
        x1 = max(0, min(w, int(x1)))
        x2 = max(0, min(w, int(x2)))
        y1 = max(0, min(h, int(y1)))
        y2 = max(0, min(h, int(y2)))
        self._start = QPoint(x1, y1)
        self._end = QPoint(x2, y2)

    # ---------------- 命中检测 ----------------

    def _hit_test(self, pos: QPoint) -> Optional[str]:
        """判断鼠标落在框的哪个部位。"""
        r = self._disp_rect()
        if r is None:
            return None
        x1, y1, x2, y2 = r
        x, y = pos.x(), pos.y()
        t = self.HANDLE_TOL

        near_l = abs(x - x1) <= t
        near_r = abs(x - x2) <= t
        near_t = abs(y - y1) <= t
        near_b = abs(y - y2) <= t
        in_x = (x1 - t) <= x <= (x2 + t)
        in_y = (y1 - t) <= y <= (y2 + t)

        if near_l and near_t:
            return "tl"
        if near_r and near_t:
            return "tr"
        if near_l and near_b:
            return "bl"
        if near_r and near_b:
            return "br"
        if near_l and in_y:
            return "l"
        if near_r and in_y:
            return "r"
        if near_t and in_x:
            return "t"
        if near_b and in_x:
            return "b"
        if x1 < x < x2 and y1 < y < y2:
            return "move"
        return None

    @staticmethod
    def _cursor_for(mode: Optional[str]):
        return {
            "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor,
            "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor,
            "tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor,
            "tr": Qt.SizeBDiagCursor, "bl": Qt.SizeBDiagCursor,
            "move": Qt.SizeAllCursor,
        }.get(mode, Qt.CrossCursor)

    # ---------------- 鼠标事件 ----------------

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        pos = event.pos()
        mode = self._hit_test(pos)
        self._drag_from = pos
        self._origin_rect = self._disp_rect()
        if mode is None:
            # 空白处：开始画新框
            self._mode = "new"
            self._start = pos
            self._end = pos
        else:
            self._mode = mode
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.pos()
        if self._mode is None:
            # 未拖动：根据悬停位置切换光标
            self.setCursor(self._cursor_for(self._hit_test(pos)))
            return

        if self._mode == "new":
            self._end = pos
            self.update()
            return

        if self._origin_rect is None or self._drag_from is None:
            return
        ox1, oy1, ox2, oy2 = self._origin_rect
        dx = pos.x() - self._drag_from.x()
        dy = pos.y() - self._drag_from.y()

        if self._mode == "move":
            self._apply_rect(ox1 + dx, oy1 + dy, ox2 + dx, oy2 + dy)
        else:
            x1, y1, x2, y2 = ox1, oy1, ox2, oy2
            if "l" in self._mode:
                x1 = ox1 + dx
            if "r" in self._mode:
                x2 = ox2 + dx
            if "t" in self._mode:
                y1 = oy1 + dy
            if "b" in self._mode:
                y2 = oy2 + dy
            self._apply_rect(x1, y1, x2, y2)
        self.update()

    def mouseReleaseEvent(self, event):
        if self._mode is not None and self._mode != "new":
            # 调整后保证最小尺寸
            r = self._disp_rect()
            if r is not None:
                x1, y1, x2, y2 = r
                if x2 - x1 < 6 or y2 - y1 < 6:
                    if self._origin_rect:
                        self._apply_rect(*self._origin_rect)
        self._mode = None
        self._drag_from = None
        self._origin_rect = None
        self.setCursor(self._cursor_for(self._hit_test(event.pos())))
        self.update()

    def leaveEvent(self, event):
        if self._mode is None:
            self.setCursor(Qt.CrossCursor)
        super().leaveEvent(event)

    # ---------------- 对外接口 ----------------

    def set_selection(self, x1: int, y1: int, x2: int, y2: int):
        """以图片坐标系设置预选区。"""
        s = self.scale_factor() or 1.0
        self._apply_rect(x1 * s, y1 * s, x2 * s, y2 * s)
        self.update()

    def reset_selection(self):
        self._start = None
        self._end = None
        self._mode = None
        self._drag_from = None
        self._origin_rect = None
        self.update()

    def selection(self):
        """返回原图坐标系下的选区 (x1, y1, x2, y2)；无有效选区返回 None。"""
        r = self._disp_rect()
        if r is None:
            return None
        x1, y1, x2, y2 = r
        if x2 - x1 < 6 or y2 - y1 < 6:
            return None
        s = self.scale_factor() or 1.0
        return (int(x1 / s), int(y1 / s), int(x2 / s), int(y2 / s))

    def paintEvent(self, event):
        super().paintEvent(event)
        r = self._disp_rect()
        if r is None:
            return
        x1, y1, x2, y2 = r
        W, H = self.width(), self.height()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)

        # 1) 选区外压暗：一眼就能看出"只有这块区域参与匹配"
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 115))
        painter.drawRect(0, 0, W, y1)                 # 上
        painter.drawRect(0, y2, W, H - y2)            # 下
        painter.drawRect(0, y1, x1, y2 - y1)          # 左
        painter.drawRect(x2, y1, W - x2, y2 - y1)     # 右

        # 2) 边框：深色描边 + 亮黄色主线（对深绿牌桌对比度足够）
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 170), 4))
        painter.drawRect(QRect(x1, y1, x2 - x1, y2 - y1))
        painter.setPen(QPen(QColor("#FFD400"), 2))
        painter.drawRect(QRect(x1, y1, x2 - x1, y2 - y1))

        # 3) 8 个手柄，提示可拖动调整
        painter.setBrush(QColor("#FFD400"))
        painter.setPen(QPen(QColor(0, 0, 0, 180), 1))
        hs = 4
        pts = [
            (x1, y1), ((x1 + x2) // 2, y1), (x2, y1),
            (x1, (y1 + y2) // 2), (x2, (y1 + y2) // 2),
            (x1, y2), ((x1 + x2) // 2, y2), (x2, y2),
        ]
        for px, py in pts:
            painter.drawRect(QRect(px - hs, py - hs, hs * 2, hs * 2))
