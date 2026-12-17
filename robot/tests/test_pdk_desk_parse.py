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


def _hand_tree(specs):
    """构造跑得快手牌控件树：specs = [(texture, y), ...]。"""
    single = {"name": "single", "payload": {}, "children": []}
    for i, (tex, y) in enumerate(specs):
        single["children"].append({
            "name": "bar_%d" % i,
            "payload": {"pos": [0.1 + i * 0.05, y]},
            "children": [{"name": "card", "payload": {"texture": tex}}],
        })
    node = single
    # 路径必须与 PATHS["pdk_hand"] 完全一致：
    # 画布/面板区/PPDKRoomPanel/内容区/game/hands/down/single
    for nm in ("down", "hands", "game", "内容区", "PPDKRoomPanel",
               "面板区", "画布"):
        node = {"name": nm, "payload": {}, "children": [node]}
    return node


def test_raised_small_hand_uses_cached_baseline():
    """**残局 1~2 张也要能判出提起状态**（用户 12-17 修复）。

    原来 `pdk_raised_cards()` 在 `len(items) < 3` 时直接返回空 →
    `_pdk_diagnose_raised()` 把"本该提起的牌"判成未提起 → 补点一次
    **把已提起的牌放回去** → 出牌必然失败 → 牌型被禁用。
    实测：16:09 机器人1 手牌 A♥ K♣ 出单张 K 时就是这条路径。
    修复：同一分辨率下学到过基线，就直接拿缓存基线比。
    """
    p = _new_p()
    BASE, RAISED = 0.838467, 0.805133
    # 先来一局多张牌 → 学到基线
    assert p.pdk_raised_cards(
        _hand_tree([("h3", BASE), ("h4", BASE), ("h5", BASE)])) == []
    # 残局 2 张：h3 已提起、h4 平放 → 必须判出 1 张
    got = p.pdk_raised_cards(_hand_tree([("h3", RAISED), ("h4", BASE)]))
    assert len(got) == 1, "2 张手牌里有 1 张提起必须判出来，实际 %d" % len(got)
    assert got[0][1] == 3, "判出的应是已提起的 3（rank=3），实际 %s" % (got[0],)


def test_raised_small_hand_without_baseline_is_blind():
    """没学到基线时（例如刚启动就只剩 2 张）仍返回空 —— 宁可盲判也不乱点。"""
    p = _new_p()
    assert p.pdk_raised_cards(
        _hand_tree([("h3", 0.805133), ("h4", 0.838467)])) == []


def _settle_tree(has_next, has_back):
    """构造 PDKOverSinglePanel 结算面板（可含 Next / Back 按钮）。"""
    btns = []
    if has_next:
        btns.append({"name": "Next", "payload": {},
                     "children": [{"name": "text",
                                   "payload": {"text": "继续游戏",
                                               "pos": [0.35, 0.9]}}]})
    if has_back:
        btns.append({"name": "Back", "payload": {},
                     "children": [{"name": "text",
                                   "payload": {"text": "返回",
                                               "pos": [0.65, 0.9]}}]})
    panel = {"name": "PDKOverSinglePanel", "payload": {}, "children": [
        {"name": "内容区", "payload": {}, "children": [
            {"name": "Btns", "payload": {}, "children": [
                {"name": "按钮", "payload": {}, "children": btns}]}]}]}
    node = panel
    for nm in ("面板区", "画布"):
        node = {"name": nm, "payload": {}, "children": [node]}
    return node


def test_settle_back_is_last_resort():
    """**大局结束只有「返回」时要点它**（用户 12-17 实测 16:18 死锁）。

    8/8 局打完，`PDKOverSinglePanel` 只剩 Share 和 Back（文本「返回」），
    没有「继续游戏」也没有「再来一局」。1.5.84 把 back 从候选里删掉后，
    三台全卡在「结算界面（settle_jiesuan）暂无可点按钮 → 等待」。
    """
    p = _new_p()
    act, c = p.pdk_settle_action(_settle_tree(has_next=False, has_back=True))
    assert act == "back", "只有返回时必须返回 back，实际 %r" % (act,)
    assert c is not None


def test_settle_prefers_continue_over_back():
    """有「继续游戏」时不能点「返回」（返回会退出房间）。"""
    p = _new_p()
    act, c = p.pdk_settle_action(_settle_tree(has_next=True, has_back=True))
    assert act == "continue", "有继续游戏时应点 continue，实际 %r" % (act,)
    assert c is not None


def test_settle_back_can_be_disabled():
    """allow_back=False 时仍然绝不点返回。"""
    p = _new_p()
    act, c = p.pdk_settle_action(_settle_tree(has_next=False, has_back=True),
                                 allow_back=False)
    assert (act, c) == (None, None), "allow_back=False 时不应点任何按钮"


def _text_tree(*texts):
    root = {"name": "画布", "payload": {}, "children": []}
    for t in texts:
        root["children"].append({"name": "text", "payload": {"text": t}})
    return root


def test_round_no_two_formats():
    """小局进度两种写法都要认（对齐 AI_robot 的 round_no）。

    结算面板 tips：`跑得快     第8 / 8局`
    牌桌角落 jushu：`跑得快:8/8`
    """
    p = _new_p()
    assert p.pdk_round_no(_text_tree("跑得快     第8 / 8局")) == (8, 8)
    assert p.pdk_round_no(_text_tree("跑得快:3/8")) == (3, 8)
    assert p.pdk_round_no(_text_tree("跑得快:12/12")) == (12, 12)


def test_round_no_missing_returns_none():
    p = _new_p()
    assert p.pdk_round_no(_text_tree("跑得快", "房间号：111758")) == (None, None)
    assert p.pdk_round_no({}) == (None, None)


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
        test_raised_small_hand_uses_cached_baseline,
        test_raised_small_hand_without_baseline_is_blind,
        test_settle_back_is_last_resort,
        test_settle_prefers_continue_over_back,
        test_settle_back_can_be_disabled,
        test_round_no_two_formats,
        test_round_no_missing_returns_none,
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
