# -*- coding: utf-8 -*-
"""RobotLogPanel / RobotLogArea：每个机器人一块决策日志区域。

设计：
    - RobotLogPanel：单个机器人的日志面板（标题 + 清空按钮 + 只读日志框）
    - RobotLogArea：右侧容器，垂直堆叠多个 RobotLogPanel，可滚动
    - 支持 ensure_panel / remove_panel / append，按 robot_id 路由日志
"""
from __future__ import annotations

import datetime as _dt
import html
from typing import Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTextEdit, QScrollArea, QSizePolicy,
)

_LEVEL_COLORS = {
    "INFO": "#6aa9ff",
    "WARN": "#fdcb6e",
    "ERROR": "#ff7675",
    "DEBUG": "#95a5a6",
}

_TITLE_STYLES = [
    ("#e17055", "#fdece8"),
    ("#0984e3", "#e8f2fd"),
    ("#00b894", "#e6f8f3"),
    ("#8e44ad", "#f5ebfa"),
    ("#d63031", "#fdeaea"),
    ("#fdcb6e", "#fdf6e3"),
]


class RobotLogPanel(QWidget):
    """单个机器人的决策日志面板。"""

    def __init__(self, robot, parent=None, max_lines: int = 400):
        super().__init__(parent)
        self.robot_id = robot.id
        self.robot_name = robot.name
        self.max_lines = max_lines
        self._build_ui(robot)

    def _build_ui(self, robot) -> None:
        # 按机器人序号取一个稳定的配色
        try:
            idx = int(self.robot_id.rsplit("_", 1)[-1]) - 1
        except Exception:
            idx = 0
        accent, bg = _TITLE_STYLES[idx % len(_TITLE_STYLES)]

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # 标题栏
        head = QWidget()
        head.setStyleSheet(
            "background:%s;border-top-left-radius:4px;border-top-right-radius:4px;" % bg
        )
        hl = QHBoxLayout(head)
        hl.setContentsMargins(8, 4, 6, 4)
        hl.setSpacing(6)

        dot = QLabel("●")
        dot.setStyleSheet("color:%s;font-size:11px;" % accent)
        hl.addWidget(dot)

        title = QLabel(robot.name)
        title.setStyleSheet(
            "color:%s;font-weight:bold;font-size:12px;background:transparent;" % accent
        )
        hl.addWidget(title)

        sub = QLabel(robot.project.name)
        sub.setStyleSheet("color:#7f8c8d;font-size:11px;background:transparent;")
        hl.addWidget(sub)
        hl.addStretch(1)

        # **复制按钮**（用户 12-01）：在「清空」左侧，复制最近 20 条
        self.btn_copy = QPushButton("复制")
        self.btn_copy.setFixedHeight(20)
        self.btn_copy.setCursor(Qt.PointingHandCursor)
        self.btn_copy.setToolTip("复制本机器人最近 20 条日志到剪贴板")
        self.btn_copy.setStyleSheet(
            "QPushButton{font-size:11px;padding:0 8px;border:1px solid %s;"
            "border-radius:3px;color:%s;background:#fff;}"
            "QPushButton:hover{background:%s;}" % (accent, accent, bg)
        )
        # **注意**：clicked 会带 bool 参数 → 必须用 lambda 忽略，
        # 否则 n 被覆盖成 False → rows[-False] = 全部行（用户 12-01 实测）
        self.btn_copy.clicked.connect(lambda _=False: self.copy_recent(20))
        hl.addWidget(self.btn_copy)

        self.btn_clear = QPushButton("清空")
        self.btn_clear.setFixedHeight(20)
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.setStyleSheet(
            "QPushButton{font-size:11px;padding:0 8px;border:1px solid %s;"
            "border-radius:3px;color:%s;background:#fff;}"
            "QPushButton:hover{background:%s;}" % (accent, accent, bg)
        )
        self.btn_clear.clicked.connect(self.clear)
        hl.addWidget(self.btn_clear)
        v.addWidget(head)

        # 日志框
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setStyleSheet(
            "QTextEdit{border:1px solid #dfe6e9;border-top:none;"
            "border-bottom-left-radius:4px;border-bottom-right-radius:4px;"
            "background:#fff;font-family:Consolas,monospace;font-size:11px;}"
        )
        self.log_view.setMinimumHeight(90)
        self.log_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        # **滚轮只滚自己**（用户 12-01）：所有机器人日志在同一个
        # QScrollArea 里，滚轮会冒泡到外层 → 全部一起滚。
        # 这里拦截 wheel 事件，只让鼠标所在的那个日志框滚动。
        try:
            self.log_view.viewport().installEventFilter(self)
            self.log_view.installEventFilter(self)
        except Exception:
            pass
        v.addWidget(self.log_view, 1)

    # ------------------------------------------------------------------

    def append(self, level: str, message: str) -> None:
        """追加一条日志（level: INFO / WARN / ERROR / DEBUG）。"""
        now = _dt.datetime.now().strftime("%H:%M:%S")
        color = _LEVEL_COLORS.get((level or "INFO").upper(), "#7f8c8d")
        # QTextEdit 是富文本模式，裸 \n 不会换行（会被吞成空格），
        # 决策详情是多行文本，必须显式转 <br> 才能分行显示。
        safe_msg = html.escape(str(message)).replace("\n", "<br>")
        self.log_view.append(
            '<span style="color:#95a5a6;">%s</span> '
            '<span style="color:%s;font-weight:bold;">[%s]</span> '
            '<span style="color:#2d3436;">%s</span>' % (now, color, level or "INFO", safe_msg)
        )
        # 限制行数，避免无限增长
        doc = self.log_view.document()
        excess = doc.blockCount() - self.max_lines
        if excess > 0:
            cursor = self.log_view.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            for _ in range(excess):
                cursor.select(QTextCursor.SelectionType.LineUnderCursor)
                cursor.removeSelectedText()
                cursor.deleteChar()

    def append_decision(self, decision) -> None:
        """追加一条决策记录。"""
        action = getattr(decision, "action", "?")
        reasoning = getattr(decision, "reasoning", "")
        self.append("INFO", "决策 %s：%s" % (action, reasoning))

    def eventFilter(self, obj, event):
        """拦截滚轮：只滚动**本机器人**的日志框（用户 12-01）。

        背景：决策日志区横向排列所有机器人的日志框，共用一个
        QScrollArea —— 滚轮事件冒泡到外层 → 所有日志一起滚。
        这里吞掉 wheel 事件，改为只滚动鼠标所在的那个日志框。
        """
        try:
            from PySide6.QtCore import QEvent as _QE
            if event.type() == _QE.Wheel:
                _bar = self.log_view.verticalScrollBar()
                _d = event.angleDelta().y()
                if _d:
                    _bar.setValue(_bar.value() - _d)
                return True      # 吞掉，不冒泡到外层
        except Exception:
            pass
        return super().eventFilter(obj, event)

    def copy_recent(self, n: int = 20) -> None:
        """复制本机器人**最近 n 条**日志到剪贴板（用户 12-01）。

        每个机器人的复制按钮**独立**——只复制该机器人自己的日志。
        **排除"已复制…"提示本身**（提示照写，但不进复制内容）。
        """
        try:
            from PySide6.QtWidgets import QApplication
            txt = self.log_view.toPlainText()
            rows = [x for x in txt.splitlines() if x.strip()]
            # 排除复制提示本身（它只是给用户看的反馈）
            rows = [x for x in rows
                    if "已复制最近" not in x or "日志到剪贴板" not in x]
            recent = rows[-n:] if rows else ["（无日志）"]
            QApplication.clipboard().setText("\n".join(recent))
            self.append("INFO",
                        "已复制最近 %d 条日志到剪贴板" % len(recent))
        except Exception:
            pass

    def clear(self) -> None:
        self.log_view.clear()


class RobotLogArea(QWidget):
    """右侧容器：每个机器人一块日志面板，垂直堆叠。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._panels: Dict[str, RobotLogPanel] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)
        v.setSpacing(4)

        title = QLabel("📋 决策日志")
        title.setStyleSheet("font-size:14px;font-weight:bold;padding:4px 0;")
        v.addWidget(title)

        # 空状态提示
        self.empty_hint = QLabel("暂无机器人\n\n新增机器人后，这里会为\n每个机器人显示一块决策日志")
        self.empty_hint.setAlignment(Qt.AlignCenter)
        self.empty_hint.setStyleSheet("color:#b2bec3;font-size:12px;padding:24px;")
        v.addWidget(self.empty_hint, 1)

        # 滚动区 + 面板容器
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll.setStyleSheet("QScrollArea{background:transparent;}")

        self.container = QWidget()
        # **横向排列**（用户 12-01）：决策日志区移到底部后，
        # 各机器人的日志块改为**从左往右**排，新加的往右侧加。
        self.container_layout = QHBoxLayout(self.container)
        # **底部留白**（用户 12-01 修复）：原来 margins 全 0，
        # 容器高度紧贴内容 → 最底部一条日志被裁掉/遮挡。
        self.container_layout.setContentsMargins(0, 0, 0, 6)
        self.container_layout.setSpacing(6)
        # **不加 stretch**（用户 12-01）：面板按 stretchFactor 平分总宽度
        self.scroll.setWidget(self.container)
        # 横向滚动：面板固定宽度，不被拉伸
        self.scroll.setWidgetResizable(False)
        # **垂直滚动条按需显示**（用户 12-01 修复）：
        # 原来 AlwaysOff → 内容超高时底部被裁掉且无法滚动 → 遮挡。
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        # **容器撑满可视区宽度**（用户 12-01：太窄，总宽度参考原执行
        # 日志在底部时的宽度）——viewport 变化时同步 minimumWidth，
        # 末尾的 stretch 把剩余空间吸收掉（不显示空白块）。
        try:
            self.scroll.viewport().installEventFilter(self)
        except Exception:
            pass
        v.addWidget(self.scroll, 1)

        self.scroll.setVisible(False)

    # ------------------------------------------------------------------

    def _sync_container_width(self) -> None:
        """容器最小宽/高 = 可视区宽/高（撑满底部区域，底部不被裁）。

        **高度同步**（用户 12-01 修复）：只同步宽度时，容器高度紧贴
        内容 → 最底部一条日志被裁掉/遮挡。这里同时把高度撑到视口高度
        （面板会随之拉伸，日志框内部滚动）。
        """
        try:
            _w = self.scroll.viewport().width()
            if _w > 0:
                self.container.setMinimumWidth(_w)
            # **容器高度 = 视口高度**（用户 12-01）：
            # 决策日志区不做外层垂直滚动 —— 面板铺满可视高度，
            # 日志多了只在**每个日志框内部**滚动（避免双层滚动导致
            # "最底部日志被遮挡"的错觉）。
            _h = self.scroll.viewport().height()
            if _h > 0:
                self.container.setFixedHeight(_h)
        except Exception:
            pass

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_container_width()

    def eventFilter(self, obj, event):
        """viewport 尺寸变化 → 容器最小宽/高跟着变（用户 12-01）。

        宽高都同步：只同步宽度时容器高度紧贴内容，
        最底部一条日志会被裁掉/遮挡。
        """
        try:
            from PySide6.QtCore import QEvent as _QE
            if obj is self.scroll.viewport() and \
                    event.type() == _QE.Resize:
                self._sync_container_width()
        except Exception:
            pass
        return super().eventFilter(obj, event)

    def ensure_panel(self, robot) -> RobotLogPanel:
        """确保该机器人的日志面板存在，返回面板对象。"""
        panel = self._panels.get(robot.id)
        if panel is not None:
            return panel
        panel = RobotLogPanel(robot, self.container)
        # **横向排列 + 平分宽度**（用户 12-01）：
        #   总宽度不变（撑满底部），各机器人日志块**平分**这块宽度；
        #   新加的往右侧排。
        try:
            from PySide6.QtWidgets import QSizePolicy as _QSP
            panel.setMinimumWidth(180)
            # **面板高度填满容器**（用户 12-01：底部被遮挡）：
            # 原来 Expanding 在 QHBoxLayout 里高度由内容决定（474px），
            # 远超可视区（136px）→ 出现**双层滚动**（外层滚到面板底，
            # 日志框内部还要再滚一次）→ 用户以为"最底部日志被遮挡"。
            # 改为高度跟随布局（不按内容撑高），只在日志框内部滚动。
            panel.setSizePolicy(_QSP.Expanding, _QSP.Ignored)
        except Exception:
            pass
        self.container_layout.addWidget(panel)
        try:
            self.container_layout.setStretchFactor(panel, 1)
        except Exception:
            pass
        self._panels[robot.id] = panel
        self._update_empty_state()
        self._sync_container_width()
        return panel

    def remove_panel(self, robot_id: str) -> None:
        """移除该机器人的日志面板。"""
        panel = self._panels.pop(robot_id, None)
        if panel is not None:
            self.container_layout.removeWidget(panel)
            panel.setParent(None)
            panel.deleteLater()
        self._update_empty_state()

    def get_panel(self, robot_id: str) -> Optional[RobotLogPanel]:
        return self._panels.get(robot_id)

    def append(self, robot_id: str, level: str, message: str) -> None:
        """向指定机器人的日志面板追加一行。"""
        panel = self._panels.get(robot_id)
        if panel is not None:
            panel.append(level, message)

    def append_decision(self, robot_id: str, decision) -> None:
        """向指定机器人的日志面板追加决策。"""
        panel = self._panels.get(robot_id)
        if panel is not None:
            panel.append_decision(decision)

    def clear_all(self) -> None:
        for panel in self._panels.values():
            panel.clear()

    def _update_empty_state(self) -> None:
        has = bool(self._panels)
        self.empty_hint.setVisible(not has)
        self.scroll.setVisible(has)
