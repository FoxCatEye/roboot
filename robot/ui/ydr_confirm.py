# -*- coding: utf-8 -*-
"""幺地人统计确认弹窗（用户 11-18）。

人工确认模式下，点【过】之前弹出，展示本机当前手牌的完整统计，
**必须点击「确认」才能继续**（关窗不算确认，会一直等待）。

展示内容：
  · 手牌（20 张牌名）
  · 拆卯明细（每组的牌型/组成/坨数/卯数）
  · 卯数 / 坨数 / 是否达标
  · 身份（庄家/闲家）、可打、理论番、吐火
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTextEdit, QFrame,
)

from robot.stats import ydr_cards as C
from robot.stats import ydr_analyzer as A


class YdrConfirmDialog(QDialog):
    """幺地人统计确认框。

    exec() 后读 `confirmed` 属性：
        True  = 用户点了「确认并点过」
        False = 用户关窗/取消（调用方应继续等待）
    **X 关闭**（用户 11-20）：`closed_by_x = True`——本轮不点任何
    按钮，且调用方应触发主界面停止。
    """

    def __init__(self, robot_name: str, stat: dict, round_no: int = 1,
                 max_rounds: int = 20, parent=None):
        super().__init__(parent)
        self.robot_name = robot_name
        self.stat = stat or {}
        self.round_no = int(round_no or 1)
        self.max_rounds = int(max_rounds or 20)
        self.confirmed = False
        self.closed_by_x = False          # X 关闭标记（用户 11-20）
        self._build_ui()

    def closeEvent(self, event):
        """X 关闭（用户 11-20）：未点确认按钮时标记 closed_by_x。"""
        if not self.confirmed:
            self.closed_by_x = True
        super().closeEvent(event)

    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        s = self.stat
        self.setWindowTitle("幺地人统计确认 - %s" % self.robot_name)
        self.setModal(True)
        self.resize(680, 620)

        v = QVBoxLayout(self)

        # ---- 标题行 ----
        head = QLabel("机器人：%s    第 %d / %d 局"
                      % (self.robot_name, self.round_no, self.max_rounds))
        head.setStyleSheet("font-size:14px;font-weight:bold;padding:2px;")
        v.addWidget(head)

        # ---- 结论条 ----
        can = int(s.get("can_play", 0) or 0)
        zhuang = bool(s.get("need_tuo", 33) == 34)
        concl = QLabel(
            "身份：%s      卯数 %d（需≥%d）      坨数 %d（需≥%d）      →  %s"
            % ("庄家" if zhuang else "闲家",
               int(s.get("mao", 0) or 0), A.MIN_MAO,
               int(s.get("tuo", 0) or 0), int(s.get("need_tuo", 33) or 33),
               "可打" if can else "不可打"))
        _color = "#1a7f37" if can else "#c0392b"
        concl.setStyleSheet(
            "font-size:13px;font-weight:bold;padding:6px;color:%s;"
            "background:#f5f7fa;border:1px solid #dde3ec;border-radius:4px;" % _color)
        v.addWidget(concl)

        # ---- 明细区 ----
        body = QTextEdit()
        body.setReadOnly(True)
        body.setStyleSheet("font-family:'Consolas','Microsoft YaHei';font-size:12px;")
        body.setPlainText(self._build_detail())
        v.addWidget(body, 1)

        # ---- 番数/吐火 ----
        extra = QLabel(
            "理论番：%s（幺地人番+吐火番，<3 记-）      吐火：%s（软吐 %d 个 / 硬吐 %d 个）"
            % (s.get("fan_text", "-"), s.get("tuhuo_text", "-"),
               int(s.get("soft", 0) or 0), int(s.get("hard", 0) or 0)))
        extra.setStyleSheet("font-size:12px;padding:4px;color:#444;")
        v.addWidget(extra)

        # ---- 按钮 ----
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("color:#ddd;")
        v.addWidget(line)

        row = QHBoxLayout()
        row.addStretch(1)
        btn = QPushButton("确认并点「过」")
        btn.setMinimumWidth(160)
        btn.setMinimumHeight(34)
        btn.setStyleSheet(
            "QPushButton{background:#1a7f37;color:#fff;border:none;"
            "border-radius:4px;font-size:13px;font-weight:bold;}"
            "QPushButton:hover{background:#159130;}")
        btn.clicked.connect(self._on_ok)
        row.addWidget(btn)
        v.addLayout(row)

    # ------------------------------------------------------------------

    def _build_detail(self) -> str:
        """拼装明细文本。"""
        s = self.stat
        lines = []

        # 手牌
        tex = s.get("tex") or []
        if tex:
            lines.append("【手牌】%d 张" % len(tex))
            # 每行 7 张，方便阅读
            for i in range(0, len(tex), 7):
                chunk = tex[i:i + 7]
                lines.append("  " + "  ".join(C.card_name(t) for t in chunk))
        lines.append("")

        # 拆卯明细
        melds = s.get("melds") or []
        if melds:
            lines.append("【拆卯明细】方案=%s"
                         % ("拆开2张组" if s.get("plan") == "split" else "不拆"))
            lines.append("  %-10s %-24s %-6s %-4s" % ("牌型", "组成", "坨", "卯"))
            lines.append("  " + "-" * 52)
            for m in melds:
                names = "+".join(C.card_name(t) for t in m.cards)
                if len(names) > 22:
                    names = names[:21] + "…"
                lines.append("  %-10s %-24s %-6d %-4d"
                             % (m.kind, names, m.tuo, m.mao))
            # 合计
            lines.append("  " + "-" * 52)
            lines.append("  %-10s %-24s %-6d %-4d"
                         % ("合计", "", int(s.get("tuo", 0) or 0),
                            int(s.get("mao", 0) or 0)))
        else:
            lines.append("【拆卯明细】（无）")

        # 散牌
        left = s.get("leftovers") or []
        if left:
            lines.append("")
            lines.append("【散牌】%d 张（不计坨、不计卯）" % len(left))
            for i in range(0, len(left), 7):
                lines.append("  " + "  ".join(
                    C.card_name(t) for t in left[i:i + 7]))

        return "\n".join(lines)

    # ------------------------------------------------------------------

    def _on_ok(self) -> None:
        self.confirmed = True
        self.accept()

    def reject(self) -> None:
        """关窗 = 未确认。"""
        self.confirmed = False
        super().reject()


def ask_ydr_confirm(robot_name: str, stat: dict, round_no: int = 1,
                    max_rounds: int = 20, parent=None) -> bool:
    """弹出幺地人统计确认框。返回是否已确认。"""
    dlg = YdrConfirmDialog(robot_name, stat, round_no, max_rounds, parent)
    dlg.exec()
    if getattr(dlg, "closed_by_x", False) and not dlg.confirmed:
        # **X 关闭**（用户 11-20）：通知主界面停止
        try:
            if parent is not None:
                parent._robot_manager.stop_all()
        except Exception:
            pass
    return bool(dlg.confirmed)
