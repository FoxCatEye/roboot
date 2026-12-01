# -*- coding: utf-8 -*-
"""Poco 控件树优化对话框：左侧树状（可收缩展开）+ 右侧详情 + 图片位置显示。

需求（用户 11-09）：
1. 左侧列表：显示控件名，按分类树状显示（可收缩/展开）。
2. 右侧：显示左侧选中控件的详细信息，含图片位置显示（在游戏截图上
   用矩形标出控件位置），默认选中第一个控件。

数据来源：Poco `Dump` 返回的控件树（根节点 + children 层级），
截图用当前选中模拟器的截图（screenshot_service.take_screenshot）。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QSplitter, QTreeWidget,
    QTreeWidgetItem, QLabel, QWidget, QScrollArea, QPushButton,
    QMenu, QApplication,
)

try:
    import cv2
except Exception:  # pragma: no cover
    cv2 = None

from robot.poco_client import _cn_word


class ClickableLabel(QLabel):
    """支持鼠标左键点击回调的 QLabel（用于图片位置点击选中控件）。"""
    clicked = Signal(float, float)  # 相对 label 的像素坐标

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(e.position().x(), e.position().y())
        super().mousePressEvent(e)


class PocoTreeDialog(QDialog):
    """Poco 控件树查看对话框。"""

    # **异步截图完成信号**（方案 B，用户 11-16）：
    # 窗口秒开，截图在后台线程取，取完通过该信号回到主线程回填。
    _shot_ready = Signal(str)

    def __init__(self, root: Any, screenshot_path: Optional[str] = None,
                 parent=None, screenshot_provider=None):
        """控件树对话框。

        Args:
            root: Poco 控件树根节点（**必须在后台线程 dump 好再传进来**，
                  这样窗口能立刻显示，不用等 3~4 秒的截图冷启动）。
            screenshot_path: 已就绪的截图路径；None 表示稍后异步加载
            parent: 父窗口
            screenshot_provider: **异步截图回调**（方案 B，用户 11-16）。
                  形如 `callable() -> Optional[str]`，返回截图路径。
                  传了它就不阻塞 UI：窗口先弹出，图片在线程里取，
                  取完通过信号回填。
        """
        super().__init__(parent)
        self.setWindowTitle("Poco 控件树")
        self._root = root
        self._screenshot_path = screenshot_path
        self._screenshot_provider = screenshot_provider
        self._node_rects = []  # [(pos, size, item)] 用于图片点击命中
        self._img = None
        self._last_pixmap = None

        # 需求6：窗口大小调整为主窗口的 95%
        ref = parent.window() if parent is not None else None
        if ref is not None and ref.width() > 0 and ref.height() > 0:
            self.resize(int(ref.width() * 0.95), int(ref.height() * 0.95))
        else:
            self.resize(900, 640)
        self._root = root
        self._screenshot_path = screenshot_path

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(8, 8, 8, 8)

        splitter = QSplitter(Qt.Horizontal)

        # ================= 左侧：控件树（分类树状） =================
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        left_label = QLabel("控件（分类树状，可收缩展开）：")
        left_label.setStyleSheet("font-weight:bold;padding:2px;")
        self.btn_hand = QPushButton("识别手牌码")
        self.btn_hand.setToolTip("通过 Game→Hand→下方→Hands→Hand 控件识别手牌码")
        self.btn_hand.clicked.connect(self._on_recognize_hand)
        header.addWidget(left_label, 1)
        header.addWidget(self.btn_hand)
        left_layout.addLayout(header)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabel("控件名 / 类型")
        self.tree.setColumnCount(1)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        # 减小每级缩进：避免深层分支越往右越被遮挡，
        # 同时缩短收缩标志与控件名的距离
        self.tree.setIndentation(12)
        self.tree.setAnimated(True)
        self.tree.itemSelectionChanged.connect(self._on_select)
        # 需求3：右键菜单复制控件路径
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._on_context_menu)
        left_layout.addWidget(self.tree, 1)

        # 手牌码识别结果区
        self.hand_result = QLabel("")
        self.hand_result.setWordWrap(True)
        self.hand_result.setStyleSheet(
            "background:#fffbe6;border:1px solid #e0c068;padding:6px;"
            "font-size:12px;color:#7a5c00;")
        left_layout.addWidget(self.hand_result)

        # ================= 右侧：详情 + 图片位置 =================
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)

        detail_label = QLabel("详细信息：")
        detail_label.setStyleSheet("font-weight:bold;padding:2px;")
        right_layout.addWidget(detail_label)

        self.detail_label = QLabel("（选中左侧控件查看详情）")
        self.detail_label.setWordWrap(True)
        self.detail_label.setStyleSheet(
            "background:#f8f9fa;border:1px solid #ddd;padding:8px;"
            "font-size:12px;color:#2d3436;")
        self.detail_label.setMinimumHeight(120)
        right_layout.addWidget(self.detail_label)

        img_label = QLabel("图片位置：点击图片可选中左侧对应控件")
        img_label.setStyleSheet("font-weight:bold;padding:2px;margin-top:4px;")
        right_layout.addWidget(img_label)

        # 截图显示区（可滚动、可点击）
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.image_label = ClickableLabel("（截图加载中…）")
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setMinimumSize(400, 260)
        self.image_label.setStyleSheet(
            "border:1px dashed #999;color:#999;padding:8px;")
        self.image_label.clicked.connect(self._on_image_click)
        self.scroll.setWidget(self.image_label)
        right_layout.addWidget(self.scroll, 1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([300, 600])
        main_layout.addWidget(splitter, 1)

        # ================= 构建 =================
        # 只显示「画布」下的控件（需求1）：定位 Canvas 节点作为树根
        canvas_root = self._find_canvas(root)
        self._build_tree(canvas_root if canvas_root is not None else root)
        # 默认选中第一个控件
        if self.tree.topLevelItemCount() > 0:
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        # 自动识别手牌码（若存在 Hand 控件）
        self._on_recognize_hand()
        # **异步加载截图**（方案 B，用户 11-16）：
        # 控件树本身只要 0.05s，截图冷启动却要 3.5s。
        # 窗口先显示（这样用户立刻看到树），图片后台取完再回填。
        self._shot_ready.connect(self._on_shot_ready)
        self._start_async_screenshot()

    def _start_async_screenshot(self) -> None:
        """后台线程取截图，取完通过 `_shot_ready` 信号回主线程回填。"""
        if self._screenshot_path:
            return          # 已有图，无需异步
        provider = self._screenshot_provider
        if not callable(provider):
            return
        import threading as _th
        try:
            self.image_label.setText("（截图加载中…）")
        except Exception:
            pass

        def _worker():
            path = None
            try:
                path = provider()
            except Exception:
                path = None
            try:
                self._shot_ready.emit(path or "")
            except Exception:
                pass

        _th.Thread(target=_worker, daemon=True).start()

    def _on_shot_ready(self, path: str) -> None:
        """主线程：收到异步截图路径 → 更新显示。"""
        if not path:
            try:
                self.image_label.setText("（截图不可用）")
            except Exception:
                pass
            return
        self._screenshot_path = path
        try:
            item = self.tree.currentItem()
        except Exception:
            item = None
        node = item.data(0, Qt.UserRole) if item is not None else None
        if isinstance(node, dict):
            self._show_image(node)      # 正确方法名是 _show_image
        else:
            try:
                self.image_label.setText("（截图已就绪，点选控件查看位置）")
            except Exception:
                pass

    # ---------------- 树构建 ----------------
    @staticmethod
    def _find_canvas(node: Any) -> Optional[Dict[str, Any]]:
        """在控件树中查找 Canvas 节点（只显示画布下的控件）。"""
        if not isinstance(node, dict):
            return None
        payload = node.get("payload") or {}
        if node.get("name") == "Canvas" or payload.get("type") == "Canvas":
            return node
        for ch in node.get("children") or []:
            r = PocoTreeDialog._find_canvas(ch)
            if r is not None:
                return r
        return None
    def _label(self, node: Dict[str, Any]) -> str:
        payload = node.get("payload") or {}
        name = str(node.get("name") or payload.get("name") or "")
        cn = _cn_word(name)
        typ = str(payload.get("type") or "")
        if cn and cn != name:
            return "%s（%s）" % (cn, typ if typ else name)
        return "%s（%s）" % (name, typ if typ else "节点")

    def _build_tree(self, root: Any, parent_item=None, path_cn=None) -> None:
        """递归构建树；path_cn 记录中文名路径（需求3）；只展开根（需求2/4）。"""
        if not isinstance(root, dict):
            return
        if path_cn is None:
            path_cn = []
        payload = root.get("payload") or {}
        name = str(root.get("name") or payload.get("name") or "")
        cn = _cn_word(name)
        item = QTreeWidgetItem([self._label(root)])
        item.setData(0, Qt.UserRole, root)
        # 需求3：中文名路径（画布/面板区/.../桌面）
        item.setData(0, Qt.UserRole + 1, "/".join(path_cn + [cn]))
        if parent_item is None:
            self.tree.addTopLevelItem(item)
        else:
            parent_item.addChild(item)
        pos = payload.get("pos") or []
        size = payload.get("size") or []
        self._node_rects.append((pos, size, item, len(path_cn)))
        for ch in root.get("children") or []:
            if isinstance(ch, dict):
                self._build_tree(ch, item, path_cn + [cn])
        # 需求2/4：只展开根本身（显示直接子级），子级默认折叠
        item.setExpanded(parent_item is None)

    # ---------------- 右键菜单（需求3） ----------------
    def _on_context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        menu = QMenu(self)
        act = menu.addAction("复制控件路径")
        act.triggered.connect(lambda: self._copy_path(item))
        menu.exec_(self.tree.viewport().mapToGlobal(pos))

    def _copy_path(self, item) -> None:
        path = item.data(0, Qt.UserRole + 1)
        if path:
            QApplication.clipboard().setText(path)

    # ---------------- 图片点击选中控件（需求1） ----------------
    def _on_image_click(self, lx: float, ly: float) -> None:
        """点击右侧图片位置 → 命中控件 → 选中左侧树对应项。"""
        if self._img is None or self._last_pixmap is None:
            return
        pw = self._last_pixmap.width()
        ph = self._last_pixmap.height()
        if pw <= 0 or ph <= 0:
            return
        lw = self.image_label.width()
        lh = self.image_label.height()
        ox = (lw - pw) / 2.0
        oy = (lh - ph) / 2.0
        img_h, img_w = self._img.shape[:2]
        if img_w <= 0 or img_h <= 0:
            return
        ix = (lx - ox) / pw * img_w
        iy = (ly - oy) / ph * img_h
        nx, ny = ix / img_w, iy / img_h
        # 命中检测：矩形内选**树深度最深**（最具体）的控件；同深度选面积更小；
        # 无命中则最近中心
        hit = None
        hit_depth = -1
        hit_area = float("inf")
        best = None
        best_d = None
        for (pos, size, item, depth) in self._node_rects:
            if len(pos) < 2 or len(size) < 2:
                continue
            cx, cy = pos[0], pos[1]
            hw, hh = size[0] / 2.0, size[1] / 2.0
            if abs(nx - cx) <= hw and abs(ny - cy) <= hh:
                area = size[0] * size[1]
                if depth > hit_depth or (depth == hit_depth and area < hit_area):
                    hit_depth = depth
                    hit_area = area
                    hit = item
            d = (nx - cx) ** 2 + (ny - cy) ** 2
            if best_d is None or d < best_d:
                best_d = d
                best = item
        target = hit if hit is not None else best
        if target is not None:
            self.tree.setCurrentItem(target)

    # ---------------- 选中 ----------------
    def _on_recognize_hand(self) -> None:
        """通过 Game→Hand→下方→Hands→Hand 控件识别手牌码。"""
        from robot.poco_client import recognize_hand_codes
        try:
            res = recognize_hand_codes(self._root)
        except Exception as e:
            self.hand_result.setText("识别失败：%s" % e)
            return
        if not res:
            self.hand_result.setText("（未找到 Hand 控件）")
            return
        coded = [r["code"] for r in res if r["code"]]
        unknown = [r for r in res if not r["code"]]
        parts = []
        if coded:
            parts.append("手牌码：%s" % "  ".join(coded))
        if unknown:
            parts.append("未识别 %d 张：" % len(unknown))
            for r in unknown[:8]:
                cands = r["candidates"][:2] if r["candidates"] else [r["name"]]
                parts.append("  #%d %s" % (r["index"], " / ".join(cands)))
        self.hand_result.setText("\n".join(parts) if parts else "（未识别到牌码）")

    def _on_select(self) -> None:
        items = self.tree.selectedItems()
        if not items:
            return
        node = items[0].data(0, Qt.UserRole)
        if not isinstance(node, dict):
            return
        self._show_detail(node)
        self._show_image(node)

    def _show_detail(self, node: Dict[str, Any]) -> None:
        payload = node.get("payload") or {}
        name = str(node.get("name") or payload.get("name") or "")
        cn = _cn_word(name)
        pos = payload.get("pos") or []
        size = payload.get("size") or []
        scale = payload.get("scale") or []
        anchor = payload.get("anchorPoint") or []
        comps = payload.get("components") or []

        def _fmt2(v):
            return "%.2f,%.2f" % (v[0], v[1]) if len(v) >= 2 else "-"

        def _fmtpct(v):
            return "%.1f%%,%.1f%%" % (v[0] * 100, v[1] * 100) if len(v) >= 2 else "-"

        lines = [
            "控件名：%s" % name,
            "中文名：%s" % (cn if cn != name else "—"),
            "类型：%s" % (payload.get("type") or "-"),
            "可见：%s    可点击：%s" % (
                "是" if payload.get("visible") else "否",
                "是" if payload.get("clickable") else "否"),
            "位置：%s（百分比）" % _fmtpct(pos),
            "尺寸：%s（百分比）  原始：%s" % (_fmtpct(size), _fmt2(size)),
            "缩放：%s  锚点：%s" % (_fmt2(scale), _fmt2(anchor)),
            "纹理：%s" % (payload.get("texture") or "-"),
            "实例ID：%s" % (payload.get("_instanceId") or "-"),
            "组件：%s" % (", ".join(str(c) for c in comps) if comps else "-"),
        ]
        self.detail_label.setText("\n".join(lines))

    def _show_image(self, node: Dict[str, Any]) -> None:
        """在截图上用矩形标出控件位置并显示。"""
        if cv2 is None:
            self.image_label.setText("（cv2 不可用）")
            return
        if not self._screenshot_path:
            self.image_label.setText("（无截图）")
            return
        img = cv2.imread(self._screenshot_path)
        if img is None:
            self.image_label.setText("（截图读取失败）")
            return
        self._img = img
        h, w = img.shape[:2]
        payload = node.get("payload") or {}
        pos = payload.get("pos") or []
        size = payload.get("size") or []
        if len(pos) >= 2 and len(size) >= 2:
            cx, cy = pos[0] * w, pos[1] * h
            cw, ch = size[0] * w, size[1] * h
            x0, y0 = int(cx - cw / 2), int(cy - ch / 2)
            x1, y1 = int(cx + cw / 2), int(cy + ch / 2)
            # 矩形（红）+ 中心点（蓝）
            cv2.rectangle(img, (x0, y0), (x1, y1), (0, 0, 255), 3)
            cv2.circle(img, (int(cx), int(cy)), 6, (255, 0, 0), -1)
            cv2.putText(img, "pos=%.0f,%.0f" % (cx, cy),
                        (max(0, x0), max(24, y0 - 10)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
        # 转 QPixmap 并等比缩放到显示区
        from robot.ui.crop_widget import numpy_to_qpixmap
        pixmap = numpy_to_qpixmap(img)
        if pixmap is not None and not pixmap.isNull():
            max_w = max(380, self.scroll.viewport().width() - 20)
            max_h = max(240, self.scroll.viewport().height() - 20)
            self._last_pixmap = pixmap.scaled(
                max_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.image_label.setPixmap(self._last_pixmap)
            self.image_label.setStyleSheet("border:1px solid #888;")
        else:
            self.image_label.setText("（图像转换失败）")
