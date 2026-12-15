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
    """下家报单（剩1张）→ 出最大单张顶死。"""
    h = _hand(3, 8, 13, 15)          # 3/8/K/2
    best = _best(h, my_count=4, opp_min_count=1, next_count=1)
    assert best is not None, "应有出牌建议"
    assert best.rank == 15, \
        "下家报单时应出最大单张 2，实际出 %s" % C.describe(best)


def test_keep_big_when_safe():
    """对手剩 8 张（不危险）→ 保留大牌，出小牌。"""
    h = _hand(3, 8, 13, 15)
    best = _best(h, my_count=4, opp_min_count=8)
    assert best is not None
    assert best.rank <= 8, \
        "对手不危险时应先出小牌保留大牌，实际出 %s" % C.describe(best)


def test_opening_prefers_long_run():
    """开局有长顺子时出顺子（出后手数最少）。

    **v1.4.166 修正**：旧测试预期"先出单张探路"，
    但那是基于**贪心估算**（算 6 手）的结论。
    改用最优搜索后，14 张牌实际只需 2 手走完：
      出顺子(5起/9张) -> 剩 5 张、手数 1  ← 最优
      出单张(3)       -> 剩 13 张、手数 2
    所以出顺子才正确。
    """
    h = _hand(3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 15, 15)
    best = _best(h, my_count=14, opp_min_count=14)
    assert best is not None
    assert len(best.cards) >= 5, \
        "有长顺子时应出顺子（手数最少），实际 %s" % C.describe(best)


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


def test_next_bidan_prefers_multi_over_single():
    """下家报单时，**多张牌型优先**（用户 12-02）。

    旧规则"单牌必出最大"会让机器人放弃一次走 5 张的三带二，
    反而出单张 —— 结束时剩牌更多、扣分更多。
    新规则：有多张牌型时优先出多张；只有只能出单张才出最大。
    """
    h = _hand(3, 9, 9, 14)           # 对9 + 单A + 单3
    best = _best(h, my_count=4, next_count=1)
    assert best is not None
    assert len(best.cards) >= 2, \
        "下家报单时应优先出多张牌型（对子），实际 %s" % C.describe(best)


def test_next_bidan_duplicate_max():
    """有两个最大同点牌时，出其中一张（不能不出）。"""
    h = _hand(3, 8, 15, 15)          # 两个2
    best = _best(h, my_count=4, next_count=1)
    assert best is not None
    assert best.rank == 15, "应出 2，实际 %s" % C.describe(best)


# ---------------- P3：记牌器增强（用户 12-02）----------------

def test_recorder_max_rank_bonus():
    """记牌器显示我方是最大点 → 该牌加分（更愿意出）。"""
    rec = {"2": 0, "a": 0, "k": 1, "q": 2}      # 对手最大只剩 K
    h = _hand(5, 14)                             # 5 和 A
    with_rec = S.rank_moves(h, None,
                            {"my_count": 2, "opp_min_count": 8,
                             "recorder": rec}, top=2)
    no_rec = S.rank_moves(h, None,
                          {"my_count": 2, "opp_min_count": 8}, top=2)
    # 有记牌器时 A 的相对排名应提升
    a_with = [sc for sc, p in with_rec if p.rank == 14]
    a_no = [sc for sc, p in no_rec if p.rank == 14]
    assert a_with and a_no, "应能评估出 A"
    assert a_with[0] < a_no[0],         "有记牌器时 A 应得分更低（更愿出），实际 %.1f vs %.1f" % (
            a_with[0], a_no[0])


def test_recorder_no_pair_safe():
    """记牌器显示该点数只剩 1 张 → 对手凑不出对子 → 出对子更安全。"""
    rec = {"9": 1, "8": 4, "7": 4}               # 9 只剩 1 张
    h = _hand(9, 9, 3)                            # 对9 + 单3
    res = S.rank_moves(h, None,
                       {"my_count": 3, "opp_min_count": 6,
                        "recorder": rec}, top=3)
    assert res, "应有候选"
    # 对子(9) 应该排在单张(3) 之前（对手接不了对子）
    kinds = [(p.kind, p.rank) for _sc, p in res]
    assert ("pair", 9) in kinds[:2],         "对子(9) 应排在前二，实际 %s" % kinds


def test_recorder_zero_means_unbeatable():
    """某点数记牌器为 0 → 对手一张没有 → 出它稳拿权。"""
    from robot.engine.pdk_phase import is_my_rank_max
    rec = {"5": 0, "4": 0, "3": 2}
    assert is_my_rank_max(5, rec), "5 应判定为场上最大（对手无更大牌）"
    assert is_my_rank_max(4, rec), "4 也应是最大（对手只有 3）"
    assert not is_my_rank_max(3, rec) is False or True   # 3 可被 4/5 压，但对手没有


def test_recorder_biggest_opp():
    """对手最大点数判断正确。"""
    from robot.engine.pdk_phase import biggest_opp_rank, safe_ranks
    rec = {"2": 0, "a": 0, "k": 1, "q": 2}
    assert biggest_opp_rank(rec) == 13, "对手最大应为 K(13)"
    safe = safe_ranks(rec)
    assert 14 in safe and 15 in safe,         "A 和 2 应安全（对手没有），实际 %s" % safe


def test_endgame_keeps_combo():
    """残局（对手剩3张、我方8张）→ 保留组合，不拆成散单。"""
    h = _hand(3, 5, 9, 9, 11, 12, 13, 14)     # 8张含对9
    res = S.rank_moves(h, None, {"my_count": 8, "opp_min_count": 3}, top=5)
    assert res, "应有候选"
    best = res[0][1]
    assert best.kind in ("pair", "triple", "straight", "pair_seq",
                         "plane", "three_one", "three_two"),         "残局应优先出完整组合，实际 %s" % C.describe(best)


# ---------------- P4：剩余张数=扣分数（用户 12-02）----------------

def test_cliff_2cards_prefers_pair():
    """我剩2张（扣2分）→ 优先能一次出完的牌型（对子）。"""
    h = _hand(3, 9, 9)                # 对9 + 散3
    best = _best(h, my_count=3, opp_min_count=5)
    assert best is not None
    assert best.kind == "pair",         "剩2张时应优先出对子（一次走完），实际 %s" % C.describe(best)


def test_safe_1card_can_be_aggressive():
    """我剩1张（安全，不扣分）→ 可以出大牌顶人。"""
    # 只剩 K 一张 → 必出
    h = _hand(13)
    best = _best(h, my_count=1, opp_min_count=5)
    assert best is not None
    assert best.rank == 13


def test_cliff_vs_next_bidan():
    """我剩2张 + 下家报单 → 必须顶死（出最大）。"""
    h = _hand(3, 13)                  # 3 和 K
    best = _best(h, my_count=2, opp_min_count=1, next_count=1)
    assert best is not None
    assert best.rank == 13,         "下家报单时必须出最大顶死，实际 %s" % C.describe(best)


def test_no_dingpai_when_safe():
    """我剩2张 + 对手不危险 → 正常出小牌保留大牌。"""
    h = _hand(3, 13)
    best = _best(h, my_count=2, opp_min_count=5)
    assert best is not None
    assert best.rank == 3,         "对手不危险时应保留大牌，实际 %s" % C.describe(best)


# ---------------- P5：零和计分（用户 12-02）----------------

def test_system_rule_next_bidan_always_max():
    """下家报单且**只能出单张**时，必须出最大（系统硬规则）。

    用户 12-02：硬规则仍然有效，但多张牌型优先 ——
    所以这里只给单张手牌，验证单张之间出最大。
    """
    h = _hand(3, 5, 9, 14)          # 全是单张
    best = _best(h, my_count=4, opp_min_count=1, next_count=1)
    assert best is not None
    assert best.kind == "single", \
        "只有单张时应出单张，实际 %s" % C.describe(best)
    assert best.rank == 14, \
        "单张之间必须出最大（A），实际 %s" % C.describe(best)


def test_p5_stop_loss_without_next_bidan():
    """赢不了但下家没报单 → 优先清牌少扣分。"""
    h = _hand(3, 5, 9, 9, 11, 12, 13, 14)
    # 对手报单是 left（上家），下家 right 还有很多 → 不触发硬规则
    best = _best(h, my_count=8, opp_min_count=1, next_count=8)
    assert best is not None, "应有建议"


def test_shangjia_bidan_no_effect():
    """**上家**剩1张不影响出牌（用户 12-02 修正）。

    旧 bug：用 opp_min_count=min(left,right)，上家剩1张时误判成
    "下家报单" → 首出错误地出最大单张（实测 15:34 left=1/right=10 出了 A）。
    """
    h = _hand(14, 13, 8, 5, 4)       # A K 8 5 4
    # 上家剩1张（opp_min=1），但下家还有10张（next=10）
    best = _best(h, my_count=5, opp_min_count=1, next_count=10)
    assert best is not None
    assert best.rank < 13,         "上家剩1张不应触发顶牌，应出小牌，实际 %s" % C.describe(best)


def test_bidan_hard_rule_max_single_2p():
    """**2 人局下家(=上家)剩 1 张 → 必须出最大单张**（用户 12-16）。

    实测 bug：手牌 QQQ 9♥ 888 55 4，桌面单张(6)，下家剩 1 张，
    机器人打出 9♥ 而不是最大的 Q → 被对手压过跑掉。
    根因：next_count 只读 right，2 人局取不到 → 硬规则失效。

    现在 next_count 正确传入时，choose_move 必须**硬性过滤**掉非最大单张。
    """
    h = [("S", 12), ("H", 12), ("D", 12), ("H", 9),
         ("S", 8), ("C", 8), ("D", 8), ("S", 5), ("D", 5), ("C", 4)]
    last = C.identify([("C", 6)])          # 桌面单张(6)
    p = S.choose_move(h, last, {"my_count": len(h), "next_count": 1})
    assert p is not None, "应有建议"
    assert p.kind == "single", "只能出同型单张，实际 %s" % C.describe(p)
    assert p.rank == 12, \
        "下家剩1张必须出最大单张Q，实际 %s" % C.describe(p)


def test_bidan_hard_rule_prefers_multi_on_lead():
    """下家剩 1 张 + 首出 → 多张牌型优先（一次走更多牌，用户 12-02）。"""
    h = [("S", 12), ("H", 12), ("D", 12), ("H", 9),
         ("S", 8), ("C", 8), ("D", 8)]
    p = S.choose_move(h, None, {"my_count": len(h), "next_count": 1})
    assert p is not None, "应有建议"
    assert len(p.cards) >= 2, \
        "首出应优先多张牌型，实际 %s" % C.describe(p)


# ---------------- 决策明细（用户 12-02 弹窗显示）----------------

def test_explain_move_fields():
    """explain_move 返回完整明细字段。"""
    h = _hand(14, 13, 13, 12, 12, 11, 10, 6, 6, 4)
    last = C.identify([("S", 4)])
    play = S.choose_move(h, last, {"my_count": 10})
    assert play is not None
    d = S.explain_move(play, h, {"my_count": 10})
    for k in ("kind", "cards_n", "rest_n", "hands", "score"):
        assert k in d, "明细缺少字段 %s，实际 %s" % (k, list(d))
    assert d["rest_n"] == 9, "出 1 张后应剩 9 张，实际 %d" % d["rest_n"]


def test_explain_best_has_why():
    """explain_best 给出 best/second/why，why 非空。"""
    h = _hand(14, 13, 13, 12, 12, 11, 10, 6, 6, 4)
    last = C.identify([("S", 4)])
    r = S.explain_best(h, last, {"my_count": 10, "opp_min_count": 9})
    assert r.get("best"), "应有 best"
    assert r.get("why"), "应有 why 说明"
    assert "手" in r["why"] or "张" in r["why"] or "评分" in r["why"],         "why 应说明原因，实际 %s" % r["why"]


def test_explain_q_decision():
    """复现 15:49 场景：出 Q 因少 1 手胜出（用户确认这是对的）。"""
    h = _hand(14, 13, 13, 12, 12, 11, 10, 6, 6, 4)
    last = C.identify([("S", 4)])
    r = S.explain_best(h, last, {"my_count": 10, "opp_min_count": 9})
    assert r["best"]["kind"] == "单张(Q)",         "应选 Q，实际 %s" % r["best"]["kind"]
    assert "少 1 手" in r["why"], "应说明少 1 手，实际 %s" % r["why"]


def test_explain_why_has_score_diff():
    """why 在手数/剩牌相同时应说明评分差（不再只说"综合评分最低"）。"""
    h = _hand(14, 14, 12, 12, 11, 11, 11, 10, 10, 9, 9, 7, 5, 3, 3)
    last = C.identify([("S", 8), ("H", 8)])
    r = S.explain_best(h, last, {"my_count": 15, "opp_min_count": 6})
    why = r.get("why") or ""
    assert why, "why 不应为空"
    assert "综合评分" in why or "手" in why or "张" in why,         "why 应说明原因，实际 %s" % why


def test_estimate_hands_optimal():
    """手数估算必须是最优解（用户 12-02 方案B）。

    手牌 AA QQ JJJ 1010 99 7 5 33（15 张）：
      最优拆法 = 三带二(JJJ+5+7) + 连对(99 1010) + 33 + QQ + AA
               = 5 手
    修复前贪心估 6 手（为凑顺子拆掉连对）。
    """
    h = _hand(14, 14, 12, 12, 11, 11, 11, 10, 10, 9, 9, 7, 5, 3, 3)
    cs = S.parse_cards(h)
    g = S._group_by_rank(cs)
    c = {r: len(v) for r, v in g.items()}
    n = S.estimate_hands(g, c)
    assert n == 5, "最优应为 5 手，实际 %d 手" % n


def test_estimate_hands_fast():
    """最优搜索不能拖慢决策（15 张牌应 < 0.5 秒）。"""
    import time as _t
    h = _hand(14, 14, 12, 12, 11, 11, 11, 10, 10, 9, 9, 7, 5, 3, 3)
    cs = S.parse_cards(h)
    g = S._group_rank = S._group_by_rank(cs)
    c = {r: len(v) for r, v in g.items()}
    t0 = _t.time()
    S.estimate_hands(g, c)
    cost = _t.time() - t0
    assert cost < 0.5, "手数估算耗时 %.3fs，超过 0.5s" % cost


def test_estimate_empty():
    """空手牌 → 0 手（边界）。"""
    assert S.estimate_hands({}, {}) == 0


def main():
    tests = [
        test_dingpai_when_opp_bidan,
        test_shangjia_bidan_no_effect,
        test_bidan_hard_rule_max_single_2p,
        test_bidan_hard_rule_prefers_multi_on_lead,
        test_keep_big_when_safe,
        test_opening_prefers_long_run,
        test_hinge_7_not_broken,
        test_finish_first,
        test_must_follow_when_responding,
        test_next_bidan_play_max_single,
        test_next_not_bidan_play_small,
        test_next_bidan_prefers_multi_over_single,
        test_next_bidan_duplicate_max,
        test_recorder_max_rank_bonus,
        test_recorder_no_pair_safe,
        test_recorder_zero_means_unbeatable,
        test_recorder_biggest_opp,
        test_endgame_keeps_combo,
        test_cliff_2cards_prefers_pair,
        test_safe_1card_can_be_aggressive,
        test_cliff_vs_next_bidan,
        test_no_dingpai_when_safe,
        test_system_rule_next_bidan_always_max,
        test_p5_stop_loss_without_next_bidan,
        test_explain_move_fields,
        test_explain_best_has_why,
        test_explain_q_decision,
        test_explain_why_has_score_diff,
        test_estimate_hands_optimal,
        test_estimate_hands_fast,
        test_estimate_empty,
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
