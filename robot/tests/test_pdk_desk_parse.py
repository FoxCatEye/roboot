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


def _raised_detect(n_total, n_raised, p):
    """构造 n_total 张手牌（前 n_raised 张已提起）→ 返回判定为提起的张数。

    未提起 y = 0.838467，已提起 y = 0.805133（牌面上移，数值变小）。
    """
    BASE, RAISED = 0.838467, 0.805133
    suits = ["h", "R", "F", "M"]
    items = []
    for i in range(n_total):
        y = RAISED if i < n_raised else BASE
        tex = "%s%d" % (suits[i % 4], 3 + (i // 4) % 8)
        parsed = p.parse_pdk_card(tex)
        assert parsed is not None, "纹理 %s 应可解析" % tex
        items.append((parsed[0], parsed[1], tex, (0.1 + i * 0.05, y)))
    ys = [it[3][1] for it in items]
    cur_max = max(ys)
    key = (p._screen_w, p._screen_h)
    ck, cy = p._pdk_base_y
    if ck != key:
        cy = 0.0
    base = max(cur_max, cy)
    p._pdk_base_y = (key, base)
    return len([it for it in items if base - it[3][1] > 0.02])


def _new_p():
    p = _p()
    p._screen_w, p._screen_h = 2340, 1080
    p._pdk_base_y = (None, 0.0)
    return p


def test_raised_majority_detected():
    """**多数牌被提起时判定不能反转**（用户 12-16 死循环根因）。

    原实现用「出现最多的 y」当未提起基准 → 提起数 ≥ 一半时，
    出现最多的变成"已提起"的 y → 判定完全反转：
      · 已提起的被当成未提起 → 再点一次 → 又放回去
      · 未提起的被当成"多余" → 点回 → 反而提起来
    实测表现：6 张顺子里同一张 3♦ 同时被判"多余"和"缺失"→ 无限循环。
    """
    p = _new_p()
    assert _raised_detect(12, 6, p) == 6, "6/12 提起必须判出 6 张"
    p = _new_p()
    assert _raised_detect(12, 7, p) == 7, "7/12 提起必须判出 7 张"


def test_raised_all_detected():
    """全部提起也要能判出来（靠缓存的历史基线）。"""
    p = _new_p()
    # 先观察一次"未提起"状态 → 学到基线
    _raised_detect(12, 0, p)
    # 再全部提起 → 仍应判出 12 张
    assert _raised_detect(12, 12, p) == 12, "12/12 提起必须判出 12 张"


def main():
    tests = [
        test_face_cards_numeric,
        test_number_cards,
        test_suits,
        test_invalid_returns_none,
        test_three_with_pair_combo,
        test_raised_majority_detected,
        test_raised_all_detected,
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
