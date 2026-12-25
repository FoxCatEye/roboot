# -*- coding: utf-8 -*-
"""荣昌麻将计分规则回归测试（用户 12-24 规则表）。

运行：python robot/tests/test_rongchang_score.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.engine import rongchang_score as S  # noqa: E402
from robot.engine.state import Meld             # noqa: E402


def _t(suit, rank):
    """kind = suit*9 + (rank-1)；suit 0=万 1=条 2=筒。"""
    return suit * 9 + (rank - 1)


def _pong(suit, rank):
    return Meld(type="pong", kind=_t(suit, rank))


def _gang(suit, rank, gtype="ming"):
    return Meld(type="gang", kind=_t(suit, rank), gang_type=gtype)


# ---------------- 番型识别 ----------------
def test_qidui_six():
    """七对 = 6 分。"""
    hand = [_t(0, 1), _t(0, 1), _t(0, 3), _t(0, 3), _t(0, 5), _t(0, 5),
            _t(1, 2), _t(1, 2), _t(1, 4), _t(1, 4), _t(2, 6), _t(2, 6),
            _t(2, 8), _t(2, 8)]
    total, items = S.score_completed(hand, [])
    assert ("qidui", 6) in items, items
    assert total == 6, (total, items)


def test_long_qidui_ten():
    """龙七对（七对 + 1 根）= 10 分，且**不再叠加手上手归**。"""
    hand = [_t(0, 1), _t(0, 1), _t(0, 1), _t(0, 1),
            _t(0, 3), _t(0, 3), _t(0, 5), _t(0, 5), _t(1, 2), _t(1, 2),
            _t(1, 4), _t(1, 4), _t(2, 6), _t(2, 6)]
    total, items = S.score_completed(hand, [])
    assert ("long_qidui", 10) in items, items
    assert ("shou_gen", 6) not in items, "手归不与龙七对叠加"
    assert total == 10, (total, items)


def test_shuang_long_twenty():
    """双龙七对（2 根）= 20 分。"""
    hand = [_t(0, 1), _t(0, 1), _t(0, 1), _t(0, 1),
            _t(0, 3), _t(0, 3), _t(0, 3), _t(0, 3),
            _t(1, 2), _t(1, 2), _t(1, 4), _t(1, 4),
            _t(2, 6), _t(2, 6)]
    total, items = S.score_completed(hand, [])
    assert ("shuang_long", 20) in items, items
    assert total == 20, (total, items)


def test_san_long_thirty():
    """三龙七对（3 根）= 30 分。"""
    hand = [_t(0, 1)] * 4 + [_t(0, 3)] * 4 + [_t(1, 2)] * 4 + [_t(2, 6)] * 2
    total, items = S.score_completed(hand, [])
    assert ("san_long", 30) in items, items
    assert total == 30, (total, items)


def test_qingyise_stacks():
    """清一色（6）可与七对叠加。"""
    hand = [_t(0, 1), _t(0, 1), _t(0, 3), _t(0, 3), _t(0, 5), _t(0, 5),
            _t(0, 7), _t(0, 7), _t(0, 2), _t(0, 2), _t(0, 4), _t(0, 4),
            _t(0, 6), _t(0, 6)]
    total, items = S.score_completed(hand, [])
    assert ("qidui", 6) in items and ("qingyise", 6) in items, items
    assert total == 12, (total, items)


def test_dadui_four():
    """大对子 = 4 分（4 个面子全刻子）。"""
    # 手牌：1万1万1万 3万3万3万 5万5万5万 7万7万 + 碰 9万
    hand = [_t(0, 1)] * 3 + [_t(0, 3)] * 3 + [_t(0, 5)] * 3 + [_t(0, 7)] * 2
    melds = [_pong(0, 9)]
    total, items = S.score_completed(hand, melds)
    assert ("dadui", 4) in items, items
    # 同时是清一色 → 4+6=10
    assert ("qingyise", 6) in items
    assert total == 10, (total, items)


def test_dadui_not_qidui():
    """大对子与七对**互斥**（用户 12-24：不能叠加）。"""
    # 7 对但有一对是碰牌区的刻子 → 手牌 11 张不是七对
    hand = [_t(0, 1)] * 2 + [_t(0, 3)] * 3 + [_t(0, 5)] * 3 + [_t(0, 7)] * 3
    melds = [_pong(0, 9)]
    total, items = S.score_completed(hand, melds)
    keys = [k for k, _s in items]
    assert "qidui" not in keys, items
    assert "dadui" in keys, items


def test_jingoudiao_ten():
    """金钩钓 = 10 分（4 副露 + 手上 1 张）。"""
    melds = [_pong(0, 1), _pong(0, 3), _pong(0, 5), _pong(0, 7)]
    hand = [_t(0, 9)]
    total, items = S.score_completed(hand, melds)
    assert ("jin_goudiao", 10) in items, items
    assert ("qingyise", 6) in items
    assert total == 16, (total, items)


def test_shou_gen_accumulates():
    """手上手归可累计：2 根 = 12 分（非七对时）。"""
    # 大对子 + 2 个手归
    hand = ([_t(0, 1)] * 4 + [_t(0, 3)] * 4 + [_t(0, 5)] * 3
            + [_t(0, 7)] * 2 + [_t(0, 9)])
    melds = []
    total, items = S.score_completed(hand, melds)
    gens = [k for k, _s in items if k == "shou_gen"]
    assert len(gens) == 2, items
    assert sum(s for k, s in items if k == "shou_gen") == 12


def test_jiao_gen():
    """手上脚归：碰区 3 张 + 手牌 1 张 = 4 分。"""
    hand = [_t(0, 9)] + [_t(0, 1)] * 3 + [_t(0, 3)] * 3 + [_t(0, 5)] * 3
    melds = [_pong(0, 9)]
    total, items = S.score_completed(hand, melds)
    assert ("jiao_gen", 4) in items, items
    assert sum(s for k, s in items if k == "jiao_gen") == 4


def test_potential_orders():
    """番型潜力：好牌 > 烂牌；七对方向 > 杂牌。"""
    good = [_t(0, 1), _t(0, 1), _t(0, 3), _t(0, 3), _t(0, 5), _t(0, 5),
            _t(0, 7), _t(0, 7), _t(0, 2), _t(0, 2), _t(0, 4), _t(0, 4),
            _t(0, 6), _t(0, 8)]
    bad = [_t(0, 1), _t(0, 4), _t(0, 7), _t(1, 2), _t(1, 5), _t(1, 8),
           _t(2, 3), _t(2, 6), _t(2, 9), _t(0, 2), _t(1, 3), _t(2, 4),
           _t(0, 5), _t(1, 6)]
    pg = S.fan_potential(good, [])
    pb = S.fan_potential(bad, [])
    assert pg > pb, (pg, pb)
    assert pg >= 5.0, pg


def test_potential_shou_gen_bonus():
    """手牌区 4 张同牌 → 潜力里含手归 6 分。"""
    a = [_t(0, 1)] * 4 + [_t(0, 4), _t(0, 7), _t(1, 2), _t(1, 5)]
    b = [_t(0, 1)] * 3 + [_t(0, 4), _t(0, 7), _t(1, 2), _t(1, 5), _t(2, 3)]
    assert S.fan_potential(a, []) > S.fan_potential(b, [])


def test_qingyise_rush_three_offsuit():
    """用户 12-24 实例：碰条5 + 手牌 8条3筒 → **应该冲清一色**。

    修复前：潜力 4.03，打筒只 +0.40（≈0.7 张进张）→ 从不冲清一色。
    修复后：阶梯加成 + 副露按张数计入 → 打筒比打条高 2.2 分
    （≈ 3.7 张进张），能真正压过进张差。
    """
    ms = [_pong(1, 5)]                      # 碰 条5
    hand = [_t(1, 1), _t(1, 2), _t(1, 3), _t(1, 4), _t(1, 6),
            _t(1, 7), _t(1, 8), _t(1, 9),
            _t(2, 1), _t(2, 4), _t(2, 7)]   # 8 条 + 3 筒
    h_keep = list(hand)
    h_keep.remove(_t(2, 7))                 # 打筒 → 冲清一色
    h_give = list(hand)
    h_give.remove(_t(1, 9))                 # 打条 → 放弃清一色
    p_keep = S.fan_potential(h_keep, ms)
    p_give = S.fan_potential(h_give, ms)
    assert p_keep - p_give >= 2.0, \
        "打筒应比打条高 >=2.0 分，实际 %.2f（%.2f vs %.2f）" % (
            p_keep - p_give, p_keep, p_give)
    # 说明里要报出「近清一色 11/14」（副露按张数计入）
    assert "11/14" in S.explain_potential(hand, ms), \
        S.explain_potential(hand, ms)


def test_meld_counts_by_tiles():
    """副露按**实际张数**计入花色统计（碰 3 张、杠 4 张）。"""
    ms_pong = [_pong(1, 5)]
    ms_gang = [_gang(1, 5)]
    hand = [_t(1, 1), _t(2, 2)]
    # 碰：条 3+1=4 张 / 总 5 张；杠：条 4+1=5 张 / 总 6 张
    assert "4/5" in S.explain_potential(hand, ms_pong), \
        S.explain_potential(hand, ms_pong)
    assert "5/6" in S.explain_potential(hand, ms_gang), \
        S.explain_potential(hand, ms_gang)


if __name__ == "__main__":
    _tests = [(k, v) for k, v in sorted(globals().items())
              if k.startswith("test_") and callable(v)]
    _ok = 0
    _fail = 0
    for _name, _fn in _tests:
        try:
            _fn()
            _ok += 1
            print("PASS %s" % _name)
        except AssertionError as _e:
            _fail += 1
            print("FAIL %s: %s" % (_name, _e))
        except Exception as _e:
            _fail += 1
            print("ERROR %s: %r" % (_name, _e))
    print("=" * 40)
    print("通过 %d / 失败 %d / 总数 %d" % (_ok, _fail, _ok + _fail))
    sys.exit(1 if _fail else 0)
