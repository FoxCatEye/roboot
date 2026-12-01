# -*- coding: utf-8 -*-
"""决策确认弹窗：显示机器人决策与原因，允许人工补充决策。"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QTextEdit, QMessageBox, QWidget,
)

from robot.decision_library import parse_kind_text, kind_name


class DecisionConfirmDialog(QDialog):
    """机器人出牌前的确认弹窗。

    返回值：
        confirm_kind = None  -> 按机器人原决策执行
        confirm_kind = int   -> 按人工补充的牌执行
    """

    def __init__(self, robot_name: str, decision, parent=None):
        # **X 关闭标志**（用户 11-20，与幺地人一致）：
        # X 关闭 → 本轮不执行任何出牌 + 触发停止
        self.closed_by_x = False
        super().__init__(parent)
        self.decision = decision
        self.confirm_kind: Optional[int] = None
        self._build_ui(robot_name)

    # ------------------------------------------------------------------

    def _build_ui(self, robot_name: str) -> None:
        self.setWindowTitle("决策确认 - %s" % robot_name)
        self.setModal(True)
        self.resize(560, 460)

        v = QVBoxLayout(self)

        head = QLabel("机器人：%s" % robot_name)
        head.setStyleSheet("font-size:14px;font-weight:bold;padding:2px;")
        v.addWidget(head)

        d = self.decision
        action_text = self._action_text(d)
        lbl_dec = QLabel("决策：%s" % action_text)
        lbl_dec.setStyleSheet(
            "font-size:15px;font-weight:bold;color:#0a8a5a;padding:6px 2px;")
        v.addWidget(lbl_dec)

        if getattr(d, "reasoning", ""):
            reason = QLabel("原因：%s" % d.reasoning)
            reason.setWordWrap(True)
            reason.setStyleSheet("color:#2d3436;padding:2px 2px 8px 2px;")
            v.addWidget(reason)

        # 手牌展示（高亮机器人推荐的牌）
        hand = list((getattr(d, "metadata", {}) or {}).get("hand") or [])
        if hand:
            _rec = getattr(d, "recommended", None)
            _tokens = []
            for _k in sorted(hand):
                _nm = kind_name(_k)
                if _k == _rec:
                    _tokens.append("<b style='color:#0a8a5a'>[%s]</b>" % _nm)
                else:
                    _tokens.append("<span style='color:#444'>%s</span>" % _nm)
            _lbl_hand = QLabel("手牌（%d 张）：%s" % (len(hand), " ".join(_tokens)))
            _lbl_hand.setWordWrap(True)
            _lbl_hand.setStyleSheet("padding:4px 2px;")
            v.addWidget(_lbl_hand)

        alts = list(getattr(d, "alternatives", None) or [])
        if alts:
            title = QLabel("候选对比（★ = 机器人选择，双击某行可填入输入框）")
            title.setStyleSheet("color:#666;padding-top:4px;")
            v.addWidget(title)
            from PySide6.QtWidgets import QListWidget, QListWidgetItem
            self.alt_list = QListWidget()
            self.alt_list.setMaximumHeight(150)
            self.alt_list.setStyleSheet("font-family:Consolas,monospace;font-size:12px;")
            for a in alts[:10]:
                mark = "★" if a.kind == getattr(d, "recommended", None) else " "
                # **已听牌（向听0）时第三列是"胡牌张数"**（用户 11-20）；
                # 未听牌时是原"进张"（有效进张张数）。
                _col3 = "胡牌张数" if a.shanten <= 0 and \
                    getattr(a, "win_total", 0) else "进张"
                text = "%s %-5s 向听%-2d %s%-3d 已见%-2d 评分%.1f" % (
                    mark, getattr(a, "name", "?"), a.shanten, _col3,
                    a.draw_total, a.safety, a.score)
                item = QListWidgetItem(text)
                item.setData(Qt.UserRole, a.kind)
                self.alt_list.addItem(item)
            self.alt_list.itemDoubleClicked.connect(self._on_alt_picked)
            v.addWidget(self.alt_list)

        v.addSpacing(8)
        tip = QLabel("补充决策（留空则按机器人决策执行）：")
        tip.setStyleSheet("font-weight:bold;padding-top:4px;")
        v.addWidget(tip)

        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText(
            "输入要打出的牌，如：1筒 / 1万 / 9条  （回车确认）")
        self.input_edit.returnPressed.connect(self._on_confirm)
        v.addWidget(self.input_edit)

        self.hint = QLabel("")
        self.hint.setStyleSheet("color:#c0392b;font-size:11px;")
        v.addWidget(self.hint)

        v.addStretch(1)

        row = QHBoxLayout()
        row.addStretch(1)
        btn_ok = QPushButton("确认执行")
        btn_ok.setDefault(True)
        btn_ok.setMinimumWidth(110)
        btn_ok.clicked.connect(self._on_confirm)
        row.addWidget(btn_ok)

        btn_skip = QPushButton("按机器人决策")
        btn_skip.setMinimumWidth(110)
        btn_skip.clicked.connect(self._on_use_auto)
        row.addWidget(btn_skip)
        v.addLayout(row)

    # ------------------------------------------------------------------

    @staticmethod
    def _action_text(d) -> str:
        if getattr(d, "action", "") == "discard" and getattr(d, "recommended", None) is not None:
            return "打出 %s" % kind_name(d.recommended)
        return str(getattr(d, "action", "?"))

    def _on_confirm(self) -> None:
        """确认：解析补充决策；有内容则用之，否则按机器人决策。"""
        text = (self.input_edit.text() or "").strip()
        if not text:
            self.confirm_kind = None
            self.accept()
            return

        kind = parse_kind_text(text)
        if kind is None:
            self.hint.setText("无法识别「%s」，请输入如 1筒 / 1万 / 9条" % text)
            return

        hand = getattr(self.decision, "metadata", {}).get("hand") or []
        if hand and kind not in hand:
            ok = QMessageBox.question(
                self, "确认",
                "手牌里没有 %s，仍要按此执行吗？" % kind_name(kind),
                QMessageBox.Yes | QMessageBox.No)
            if ok != QMessageBox.Yes:
                return

        if kind == getattr(self.decision, "recommended", None):
            self.confirm_kind = None   # 与机器人一致，按原决策
            self.accept()
            return

        self.confirm_kind = kind
        self.accept()

    def _on_alt_picked(self, item) -> None:
        """双击候选行：把该牌填入输入框（用户再点确认即按此执行）。"""
        kind = item.data(Qt.UserRole)
        if kind is None:
            return
        self.input_edit.setText(kind_name(kind))
        self.input_edit.setFocus()

    def closeEvent(self, event):
        """**X 关闭**（用户 11-20）：与幺地人人工确认弹窗一致——
        本轮不点任何按钮 + 自动停止（机器人区停止按钮）。"""
        self.closed_by_x = True
        super().closeEvent(event)

    def _on_use_auto(self) -> None:
        self.confirm_kind = None
        self.accept()


def ask_decision(robot_name: str, decision, parent=None) -> Optional[int]:
    """弹出确认框。返回人工指定的 kind；None 表示按机器人决策。

    **X 关闭**（用户 11-20，与幺地人一致）：返回特殊值 "x"，
    调用方需：本轮不执行 + 触发停止。
    """
    dlg = DecisionConfirmDialog(robot_name, decision, parent)
    dlg.exec()
    if getattr(dlg, "closed_by_x", False):
        return "x"
    return dlg.confirm_kind
