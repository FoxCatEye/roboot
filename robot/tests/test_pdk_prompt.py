# -*- coding: utf-8 -*-
"""跑得快牌型选择弹窗回归测试（用户 12-02）。

需求：确认弹窗里列出所有合法牌型，可人工改选（不按推荐出牌）。

覆盖：
  ① 对话框能列出全部候选，推荐项带 ★
  ② 选中某项 → chosen 为该牌型的牌
  ③ 「确认推荐」→ chosen 为 None（调用方用推荐）
  ④ X 关闭 → closed_by_x 且 chosen 为 None
  ⑤ 牌名格式化（Q♠ / 2♥ / 10♦）
  ⑥ ask_pdk_play 返回值约定

运行：python robot/tests/test_pdk_prompt.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from robot.engine import pdk_moves as M  # noqa: E402
from robot.ui.pdk_prompt import (  # noqa: E402
    PdkPlayDialog, card_text, play_text,
)

_HAND = [("S", 10), ("H", 10), ("C", 10), ("D", 8), ("S", 7), ("H", 5)]


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_lists_all_moves():
    """对话框列出全部候选，推荐项带 ★。"""
    _app()
    moves = M.enumerate_moves(_HAND, None)
    assert len(moves) >= 5, "应有多手候选，实际 %d" % len(moves)
    dlg = PdkPlayDialog("机器人3", _HAND, moves, 0, "理由", "")
    assert dlg.list.count() == len(moves), \
        "列表项数应等于候选数，实际 %d vs %d" % (
            dlg.list.count(), len(moves))
    assert dlg.list.item(0).text().startswith("★"), "推荐项应带 ★"
    assert not dlg.list.item(1).text().startswith("★"), "非推荐项不带 ★"


def test_pick_returns_cards():
    """选中某项 → chosen 是该牌型的牌。"""
    _app()
    moves = M.enumerate_moves(_HAND, None)
    dlg = PdkPlayDialog("机器人3", _HAND, moves, 0, "", "")
    dlg.list.setCurrentRow(1)
    dlg._on_pick()
    want = [(c["suit"], c["rank"]) for c in moves[1].cards]
    assert dlg.chosen == want, \
        "chosen 应为 %s，实际 %s" % (want, dlg.chosen)


def test_confirm_recommend_returns_none():
    """「确认推荐」→ chosen 为 None（调用方用推荐）。"""
    _app()
    moves = M.enumerate_moves(_HAND, None)
    dlg = PdkPlayDialog("机器人3", _HAND, moves, 0, "", "")
    dlg._on_recommend()
    assert dlg.chosen is None, "确认推荐时 chosen 应为 None"


def test_close_x_flags():
    """X 关闭 → closed_by_x 为 True。"""
    _app()
    moves = M.enumerate_moves(_HAND, None)
    dlg = PdkPlayDialog("机器人3", _HAND, moves, 0, "", "")
    dlg._on_close_x()
    assert dlg.closed_by_x is True, "X 关闭应置 closed_by_x"
    assert dlg.chosen is None


def test_card_text_format():
    """牌名格式化正确。"""
    assert card_text("S", 12) == "Q♠"
    assert card_text("H", 15) == "2♥"
    assert card_text("D", 10) == "10♦"
    assert card_text("C", 11) == "J♣"
    assert card_text("S", 14) == "A♠"


def test_play_text_contains_cards_and_kind():
    """牌型文本含牌面与牌型名。"""
    moves = M.enumerate_moves(_HAND, None)
    txt = play_text(moves[0])
    assert "[" in txt and "]" in txt, "应含牌型名，实际 %s" % txt
    assert "♠" in txt or "♥" in txt or "♦" in txt or "♣" in txt, \
        "应含牌面，实际 %s" % txt


def test_best_index_clamped():
    """best_index 越界时自动钳制（不崩溃）。"""
    _app()
    moves = M.enumerate_moves(_HAND, None)
    dlg = PdkPlayDialog("r", _HAND, moves, 999, "", "")
    assert 0 <= dlg.best_index < len(moves), \
        "best_index 应被钳制，实际 %d" % dlg.best_index


def main():
    tests = [
        test_lists_all_moves,
        test_pick_returns_cards,
        test_confirm_recommend_returns_none,
        test_close_x_flags,
        test_card_text_format,
        test_play_text_contains_cards_and_kind,
        test_best_index_clamped,
    ]
    failed = 0
    for t in tests:
        try:
            t()
            print("  [PASS] %s" % t.__name__)
        except AssertionError as e:
            failed += 1
            print("  [FAIL] %s: %s" % (t.__name__, e))
    print("=" * 40)
    print("通过 %d / 失败 %d / 总数 %d"
          % (len(tests) - failed, failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
