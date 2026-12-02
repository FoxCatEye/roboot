# -*- coding: utf-8 -*-
"""跑得快桌面牌解析回归测试（用户 12-02）。

故障：机器人3 应接「三带二(Q带对)」，却识别成「对子(4)」→ 接错牌
      → 出牌无效 → 卡住（实测 11:41）。

根因：桌面牌的 num 纹理用**数字**表示点数（hei12 = Q），
      而 _PDK_RANK 的键是字母（T/J/Q/K/A）→ 11~15 全部解析失败
      → 三带二的 QQQ 被丢弃，只剩 44 → 误判成对子。

运行：python robot/tests/test_pdk_desk_parse.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.poco_game_provider import PocoGameProvider  # noqa: E402


def _p():
    """不连设备的 provider 实例（只测解析函数）。"""
    return PocoGameProvider.__new__(PocoGameProvider)


def test_face_cards_numeric():
    """数字形式的 J/Q/K/A/2 能正确解析（本次 bug 核心）。"""
    p = _p()
    cases = [
        ("hei11", "heitao", ("S", 11)),    # J
        ("hei12", "heitao", ("S", 12)),    # Q  ← 故障牌
        ("hong12", "hongtao", ("H", 12)),
        ("hei13", "meihua", ("C", 13)),    # K
        ("hei14", "heitao", ("S", 14)),    # A
        ("hei15", "heitao", ("S", 15)),    # 2
    ]
    for num, color, want in cases:
        got = p._parse_desk_num(num, color)
        assert got == want, "%s/%s 应解析为 %s，实际 %s" % (
            num, color, want, got)


def test_number_cards():
    """3~10 解析正确（原逻辑不回归）。"""
    p = _p()
    for n in range(3, 11):
        got = p._parse_desk_num("hei%d" % n, "heitao")
        assert got == ("S", n), "hei%d 应解析为 (S,%d)，实际 %s" % (
            n, n, got)


def test_suits():
    """四种花色映射正确。"""
    p = _p()
    for color, suit in (("heitao", "S"), ("hongtao", "H"),
                        ("meihua", "C"), ("fangkuai", "D")):
        got = p._parse_desk_num("hei5", color)
        assert got == (suit, 5), "%s 应为 %s，实际 %s" % (color, suit, got)


def test_invalid_returns_none():
    """无法解析的输入返回 None（不抛异常）。"""
    p = _p()
    assert p._parse_desk_num("", "heitao") is None
    assert p._parse_desk_num("abc", "heitao") is None
    assert p._parse_desk_num("hei99", "heitao") is None


def test_three_with_pair_combo():
    """三带二 5 张牌能凑成合法牌型（端到端）。"""
    p = _p()
    texs = [("hei12", "heitao"), ("hong12", "hongtao"),
            ("hei12", "meihua"), ("hei4", "heitao"),
            ("hei4", "meihua")]
    cards = []
    for num, color in texs:
        r = p._parse_desk_num(num, color)
        assert r is not None, "%s/%s 应能解析" % (num, color)
        cards.append(r)
    assert len(cards) == 5, "应解析出 5 张牌（原 bug 只能解析 2 张）"
    from robot.engine import pdk_cards as _pdk
    play = _pdk.identify(cards)
    assert play is not None, "5 张牌应识别成合法牌型"
    desc = _pdk.describe(play)
    assert "三带" in desc, "应识别为三带二，实际 %s" % desc


def main():
    tests = [
        test_face_cards_numeric,
        test_number_cards,
        test_suits,
        test_invalid_returns_none,
        test_three_with_pair_combo,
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
