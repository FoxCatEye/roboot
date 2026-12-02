# -*- coding: utf-8 -*-
"""跑得快出牌确认弹窗：列出所有合法牌型供人工选择（用户 12-02）。

与麻将 `decision_prompt.DecisionConfirmDialog` 同思路，但跑得快的
"牌"是 (suit, rank)，且候选是**牌型组合**（单张/对子/三张/顺子/连对/
三带一/三带二/飞机/炸弹），所以直接列出 `enumerate_moves` 的结果。

返回值：
    None        → 按机器人推荐出牌（点「确认推荐」）
    list        → 用户选中的牌 [(suit, rank), ...]
    "x"         → X 关闭（本轮不出牌 + 触发停止）
"""
from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QListWidget, QListWidgetItem, QWidget,
)


def card_text(suit: str, rank: int) -> str:
    """(suit, rank) → "Q♠"。"""
    _S = {"S": "♠", "H": "♥", "D": "♦", "C": "♣"}
    _R = {11: "J", 12: "Q", 13: "K", 14: "A", 15: "2"}
    return "%s%s" % (_R.get(rank, str(rank)), _S.get(suit, suit))


def play_text(play) -> str:
    """一手牌的可读文本。"""
    try:
        from robot.engine import pdk_cards as _C
        _d = _C.describe(play)
    except Exception:
        _d = str(getattr(play, "kind", ""))
    _cards = " ".join(
        card_text(c["suit"], c["rank"]) for c in getattr(play, "cards", [])
    )
    return "%s  [%s]" % (_cards, _d)


class PdkPlayDialog(QDialog):
    """跑得快出牌确认：列出全部合法牌型，可人工改选。"""

    def __init__(self, robot_name: str, hand: List[tuple],
                 moves: List, best_index: int = 0,
                 reason: str = "", last_desc: str = "",
                 explain: Optional[dict] = None,
                 parent=None):
        """
        Args:
            hand:       当前手牌 [(suit, rank), ...]
            moves:      所有合法出牌（pdk_moves.enumerate_moves 结果）
            best_index: 机器人推荐在 moves 里的下标（默认第一个）
            reason:     推荐理由
            last_desc:  上家牌型描述（接牌时显示）
        """
        self.closed_by_x = False
        self.chosen: Optional[list] = None
        super().__init__(parent)
        self.robot_name = robot_name
        self.hand = list(hand or [])
        self.moves = list(moves or [])
        self.best_index = max(0, min(best_index, len(self.moves) - 1))
        self.reason = reason
        self.last_desc = last_desc
        # **决策明细**（用户 12-02）：{"best":{...},"second":{...},"why":"..."}
        self.explain = explain or {}
        self._build_ui()

    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        self.setWindowTitle("出牌确认 - %s" % self.robot_name)
        self.setModal(True)
        self.resize(620, 560)

        v = QVBoxLayout(self)

        # ① 手牌
        head = QLabel("机器人：%s    手牌 %d 张"
                      % (self.robot_name, len(self.hand)))
        head.setStyleSheet("font-size:14px;font-weight:600;")
        v.addWidget(head)

        hand_txt = QLabel(" ".join(card_text(s, r) for s, r in self.hand))
        hand_txt.setWordWrap(True)
        hand_txt.setStyleSheet(
            "font-family:Consolas,monospace;font-size:13px;"
            "background:#f5f5f5;padding:6px;border-radius:4px;")
        v.addWidget(hand_txt)

        # ② 上家牌型（接牌时）
        if self.last_desc:
            v.addWidget(QLabel("上家出牌：%s" % self.last_desc))

        # ③ 推荐理由
        if self.reason:
            _r = QLabel("推荐理由：%s" % self.reason)
            _r.setWordWrap(True)
            _r.setStyleSheet("color:#444;")
            v.addWidget(_r)

        # ③-b **决策依据明细**（用户 12-02：显示在弹窗内）
        _ex = self.explain or {}
        _b = _ex.get("best")
        if _b:
            _txt = ("推荐：%s    出后剩 %d 张（扣 %d 分）    "
                    "还需 %d 手走完    评分 %.1f"
                    % (_b.get("kind", ""), _b.get("rest_n", 0),
                       max(0, _b.get("rest_n", 0) - 1)
                       if _b.get("rest_n", 0) > 1
                       else 0,
                       _b.get("hands", 0), _b.get("score", 0.0)))
            _why = _ex.get("why") or ""
            if _why:
                _txt += "\n依据：%s" % _why
            _lb = QLabel(_txt)
            _lb.setWordWrap(True)
            _lb.setStyleSheet(
                "background:#eef6ff;color:#123;padding:6px;"
                "border-radius:4px;border:1px solid #cde;")
            v.addWidget(_lb)

        # ④ 候选列表（★ = 推荐）
        v.addWidget(QLabel("可选牌型（★ = 机器人推荐，选中后点「出选中的牌」）："))
        self.list = QListWidget()
        self.list.setStyleSheet(
            "font-family:Consolas,monospace;font-size:13px;")
        for i, m in enumerate(self.moves):
            mark = "★" if i == self.best_index else " "
            it = QListWidgetItem("%s %s" % (mark, play_text(m)))
            it.setData(Qt.UserRole, i)
            self.list.addItem(it)
        if self.moves:
            self.list.setCurrentRow(self.best_index)
        self.list.itemDoubleClicked.connect(lambda _it: self._on_pick())
        v.addWidget(self.list, 1)

        # ⑤ 按钮
        row = QHBoxLayout()
        self.lbl_hint = QLabel("")
        self.lbl_hint.setStyleSheet("color:#c00;")
        row.addWidget(self.lbl_hint, 1)

        btn_pick = QPushButton("出选中的牌")
        btn_pick.setDefault(True)
        btn_pick.clicked.connect(self._on_pick)
        row.addWidget(btn_pick)

        btn_ok = QPushButton("确认推荐")
        btn_ok.clicked.connect(self._on_recommend)
        row.addWidget(btn_ok)

        btn_x = QPushButton("X 关闭")
        btn_x.clicked.connect(self._on_close_x)
        row.addWidget(btn_x)

        v.addLayout(row)

    # ------------------------------------------------------------------

    def _on_recommend(self) -> None:
        """按机器人推荐出牌（返回 None 让调用方用推荐）。"""
        self.chosen = None
        self.accept()

    def _on_pick(self) -> None:
        """按用户选中的牌型出牌。"""
        it = self.list.currentItem()
        if it is None:
            self.lbl_hint.setText("请先在列表里选择一种牌型")
            return
        idx = it.data(Qt.UserRole)
        if idx is None or idx < 0 or idx >= len(self.moves):
            self.lbl_hint.setText("选项无效，请重新选择")
            return
        m = self.moves[idx]
        self.chosen = [(c["suit"], c["rank"]) for c in m.cards]
        self.accept()

    def _on_close_x(self) -> None:
        """X 关闭：本轮不出牌 + 触发停止。"""
        self.closed_by_x = True
        self.chosen = None
        self.reject()

    def closeEvent(self, ev) -> None:
        # 点右上角 X 等同「X 关闭」
        self.closed_by_x = True
        self.chosen = None
        super().closeEvent(ev)


def ask_pdk_play(robot_name: str, hand, moves, best_index: int = 0,
                 reason: str = "", last_desc: str = "",
                 explain=None, parent=None):
    """弹出跑得快出牌确认框。

    Returns:
        None        → 用推荐
        list        → 用户选的牌 [(suit, rank), ...]
        "x"         → X 关闭
    """
    dlg = PdkPlayDialog(robot_name, hand, moves, best_index,
                        reason, last_desc, explain, parent)
    dlg.exec()
    if dlg.closed_by_x:
        return "x"
    return dlg.chosen
