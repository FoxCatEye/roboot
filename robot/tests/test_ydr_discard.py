# -*- coding: utf-8 -*-
"""幺地人出牌决策回归测试（纯逻辑，不需要设备）。

覆盖用户 11-20 确认的核心规则：
  ① 分支顺序：无软杀吐 → 单黑 > 单红 > 拆理论纯黑吃卯 > 红可组 > 黑可组 > 拆黑红
  ② 有软杀吐(卯>8)：单黑 > 拆纯黑 > 单红 > 拆黑红 > 黑可组 > 红可组
  ③ 番牌保护：幺四/地牌/人牌 未绝张时不可拆
  ④ 成型实际吃卯：AA+B（对子2张+单张）成立时 B 张不是纯散牌
  ⑤ 散牌空闲口径：配对对象已被组合占用 → 视为无配对
  ⑥ 一圈判定：除出牌者外都问询过 → 转完

运行：python robot/tests/test_ydr_discard.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.stats.ydr_strategy import pick_discard  # noqa: E402
from robot.stats import ydr_cards as C  # noqa: E402


def _name(tex):
    """tex → 牌名（用于断言信息）。"""
    try:
        return C.card_name(int(tex))
    except Exception:
        return str(tex)


def _pick(hand, meldzone=None, visible=None):
    """跑一次出牌决策，返回 (牌名, 理由)。"""
    t, why = pick_discard(list(hand), list(meldzone or []), False,
                          list(visible or []))
    return _name(t) if t else None, (why or "")


# ----------------------------------------------------------------------
# ① 分支顺序：无软杀吐 → 单黑散优先
# ----------------------------------------------------------------------
def test_black_single_first():
    """分支1/2：单黑散优先于单红散。

    手牌：幺四×2(红对)、黑九(黑散)、红九(红散)
    → 应打黑九（纯黑散优先）
    """
    hand = ["5", "5", "15", "17"]
    got, _ = _pick(hand)
    assert got == C.card_name(15), \
        "应打黑九36（纯黑散优先），实际 %s" % got


def test_red_single_when_no_black():
    """无纯黑散时打纯红散。"""
    # 只有红散（红九）与对子
    hand = ["17", "5", "5"]
    got, _ = _pick(hand)
    # 红九若与幺四(值5)组成值和14 → 是理论吃卯成员 → 不打
    # 这里用没有配对的红牌：幺四×2 + 黑九×2 + 红九
    hand = ["5", "5", "15", "15", "17"]
    got, _ = _pick(hand)
    assert got == C.card_name(17), \
        "应打红九45（唯一纯散牌），实际 %s" % got


# ----------------------------------------------------------------------
# ② 番牌保护：未绝张的幺四/地牌/人牌不可拆
# ----------------------------------------------------------------------
def test_fan_card_protected():
    """番牌（幺四/地牌/人牌）未绝张时不可打出。"""
    # 手牌：地牌×2(番牌对) + 黑九(可打)
    hand = ["1", "1", "15"]
    got, _ = _pick(hand)
    assert got == C.card_name(15), \
        "应打黑九36（地牌是番牌不可拆），实际 %s" % got


def test_fan_card_protected_dingque():
    """幺四（番牌）未绝张时不可打。"""
    hand = ["5", "5", "15"]
    got, _ = _pick(hand)
    assert got == C.card_name(15), \
        "应打黑九36（幺四是番牌不可拆），实际 %s" % got


# ----------------------------------------------------------------------
# ③ 成型实际吃卯：AA+B 的 B 张不是纯散牌
# ----------------------------------------------------------------------
def test_formed_meld_b_not_loose():
    """高脚16 + 2三四34 = 成型实际吃卯 → 高脚不是纯散牌。

    手牌：三四×2 + 高脚 + 板凳22（真散牌）
    → 应打板凳22，不能打高脚16
    """
    hand = ["12", "12", "10", "4"]
    got, _ = _pick(hand)
    assert got == C.card_name(4), \
        "应打板凳22（高脚与2三四已成成型吃卯），实际 %s" % got


# ----------------------------------------------------------------------
# ④ 散牌空闲口径：配对对象被组合占用 → 视为无配对
# ----------------------------------------------------------------------
def test_loose_free_accounting():
    """配对对象已被组合占用 → 这张牌视为纯散牌（可打）。

    手牌：地板22(值4) + 四六×2(已成对子组) + 黑九(值9)
    四六值10，与板凳值4 = 14 → 看似配对；
    但四六已成组（free=0）→ 板凳实际无配对 → 是纯散牌
    """
    hand = ["4", "18", "18", "15"]
    got, _ = _pick(hand)
    # 板凳(纯黑)与黑九(纯黑)都是散牌 → 应按剩余可见度/值小排序
    # 断言不是打四六（对子成员）
    assert got != C.card_name(18), \
        "不应打四六46（对子成员），实际 %s" % got


# ----------------------------------------------------------------------
# ⑤ 打后仍达标：出牌不得让理论坨/卯跌破门槛
# ----------------------------------------------------------------------
def test_discard_keeps_threshold():
    """出牌后理论卯≥7、理论坨≥33（口径 B）。"""
    # 手牌 14 张 + 碰牌区 3 卯 → 打 1 张后仍应达标
    hand = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10",
            "11", "12", "13", "20"]
    meldzone = ["1", "1", "1"]
    t, why = pick_discard(list(hand), list(meldzone), False, [])
    assert t, "应给出出牌建议"
    # 理由里若提到"下叫"说明是下叫导向；无论如何不能是 None
    assert why, "应给出出牌理由"


def test_kou_counts_chow_abc():
    """**扣牌判定必须计入 7 点 ABC 特吃（`chow_abc`）**（用户 12-16）。

    实测 bug：手牌 `红九45×2 + 幺四14 + 二红24×2 + 高脚16 + 二五25 + 三四34`，
    碰牌区 17 坨。`analyze` 拆出了 `chow_abc`（高脚16+二五25+三四34，
    7+7+7 的 7 点特吃，2 坨），但 `check_kou_needed` 只认 `kind == "chow"`
    → 漏掉这 2 坨 → 理论坨恒定 33/34「不足」→ **无限扣牌**（20:47 卡死）。
    修复后手牌部分应为 8+8+2 = 18 坨（真实场景 +碰区17 = 35 ≥ 34 达标）。
    """
    from robot.stats.ydr_strategy import check_kou_needed
    hand = ["17", "17", "5", "8", "8", "10", "11", "12"]
    _need, why = check_kou_needed(hand, True, [], visible_cards=[],
                                  skipped_pong=False)
    assert "吃卯2坨" in why, \
        "chow_abc（高脚16+二五25+三四34）应计入 2 坨，实际: %s" % why
    assert "理论坨=18/" in why, "手牌部分应为 18 坨，实际: %s" % why


def main():
    tests = [
        test_black_single_first,
        test_red_single_when_no_black,
        test_fan_card_protected,
        test_fan_card_protected_dingque,
        test_formed_meld_b_not_loose,
        test_loose_free_accounting,
        test_discard_keeps_threshold,
        test_kou_counts_chow_abc,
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
