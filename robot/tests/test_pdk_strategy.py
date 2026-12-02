# -*- coding: utf-8 -*-
"""跑得快出牌策略回归测试（用户 12-02 新增顶牌/探路/枢纽牌）。

参考资料要点：
  · 「顶住上家、放活下家」—— 对手快走完时用中等偏大单张顶
  · 「先出单张探路，再出连对/顺子」
  · 「7 是连接下顺关键牌，J 是上顺关键牌」

覆盖：
  ① 对手报单（剩1张）→ 出大牌顶，不出最小单张
  ② 对手剩多张（不危险）→ 保留大牌，出小牌
  ③ 开局有散单 → 先出单张探路（优于直接出顺子）
  ④ 7/J 作为顺子枢纽被拆时扣分
  ⑤ 一把走完绝对优先

运行：python robot/tests/test_pdk_strategy.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.engine import pdk_cards as C  # noqa: E402
from robot.engine import pdk_strategy as S  # noqa: E402


def _hand(*ranks):
    return [("S", r) for r in ranks]


def _best(hand, last=None, **ctx):
    res = S.rank_moves(hand, last, ctx, top=6)
    return res[0][1] if res else None


def test_dingpai_when_opp_bidan():
    """对手报单（剩1张）→ 出大牌顶，不出最小的 3。"""
    h = _hand(3, 8, 13, 15)          # 3/8/K/2
    best = _best(h, my_count=4, opp_min_count=1)
    assert best is not None, "应有出牌建议"
    assert best.rank >= 13, \
        "对手报单时应出 K/A/2 顶死，实际出 %s" % C.describe(best)


def test_keep_big_when_safe():
    """对手剩 8 张（不危险）→ 保留大牌，出小牌。"""
    h = _hand(3, 8, 13, 15)
    best = _best(h, my_count=4, opp_min_count=8)
    assert best is not None
    assert best.rank <= 8, \
        "对手不危险时应先出小牌保留大牌，实际出 %s" % C.describe(best)


def test_opening_single_probe():
    """开局有散单 → 先出单张探路。"""
    # 3 是散单，5-9 能凑顺子
    h = _hand(3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 15, 15)
    best = _best(h, my_count=14, opp_min_count=14)
    assert best is not None
    assert best.kind == "single", \
        "开局应先出单张探路，实际 %s" % C.describe(best)
    assert best.rank <= 10, \
        "探路应出小单张，实际 %s" % C.describe(best)


def test_hinge_7_not_broken():
    """7 是顺子枢纽（5-6-7-8）→ 不应拆它出单张。"""
    h = _hand(5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 15, 15, 3)
    best = _best(h, my_count=14, opp_min_count=14)
    assert best is not None
    # 出 7 单张会断掉 5-6-7-8 顺子 → 不该选
    if best.kind == "single":
        assert best.rank != 7, "不应拆枢纽牌 7 出单张"


def test_finish_first():
    """能一把走完时绝对优先。"""
    # 剩 2 张同点 → 出对子直接走完
    h = _hand(9, 9)
    best = _best(h, my_count=2, opp_min_count=10)
    assert best is not None
    assert len(best.cards) == 2, "应一次出完 2 张，实际 %s" % C.describe(best)


def test_must_follow_when_responding():
    """接牌时必须大于上家（不能乱出）。"""
    h = _hand(5, 6, 7, 9, 12)
    last = C.identify([("S", 8)])        # 上家出单张 8
    assert last is not None
    best = _best(h, last, my_count=5, opp_min_count=10)
    if best is not None:
        assert best.rank > 8, \
            "接牌必须大于 8，实际 %s" % C.describe(best)


def test_next_bidan_play_max_single():
    """下家报单（剩1张）→ 单牌必出最大（用户 12-02 明确要求）。"""
    h = _hand(3, 8, 13, 15)          # 3/8/K/2
    best = _best(h, my_count=4, next_count=1, opp_min_count=1)
    assert best is not None
    assert best.kind == "single", "应出单张，实际 %s" % C.describe(best)
    assert best.rank == 15,         "下家报单时必须出最大单张（2），实际 %s" % C.describe(best)


def test_next_not_bidan_play_small():
    """下家不报单（剩5张）→ 仍出小牌保留大牌。"""
    h = _hand(3, 8, 13, 15)
    best = _best(h, my_count=4, next_count=5, opp_min_count=5)
    assert best is not None
    assert best.rank <= 8,         "下家不危险时应保留大牌，实际 %s" % C.describe(best)


def test_next_bidan_prefers_biggest_among_all():
    """下家报单时，即使有对子也优先出最大单张。"""
    h = _hand(3, 9, 9, 14)           # 对9 + 单A + 单3
    best = _best(h, my_count=4, next_count=1)
    assert best is not None
    assert best.kind == "single" and best.rank == 14,         "应出最大单张 A，实际 %s" % C.describe(best)


def test_next_bidan_duplicate_max():
    """有两个最大同点牌时，出其中一张（不能不出）。"""
    h = _hand(3, 8, 15, 15)          # 两个2
    best = _best(h, my_count=4, next_count=1)
    assert best is not None
    assert best.rank == 15, "应出 2，实际 %s" % C.describe(best)


def main():
    tests = [
        test_dingpai_when_opp_bidan,
        test_keep_big_when_safe,
        test_opening_single_probe,
        test_hinge_7_not_broken,
        test_finish_first,
        test_must_follow_when_responding,
        test_next_bidan_play_max_single,
        test_next_not_bidan_play_small,
        test_next_bidan_prefers_biggest_among_all,
        test_next_bidan_duplicate_max,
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
