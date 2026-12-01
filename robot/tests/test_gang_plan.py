# -*- coding: utf-8 -*-
"""杠类型判定「缺一不可」回归测试（用户 23:06）。

用户规则：直杠 = 手牌中无 4 张同牌 + 无已碰的牌 + **取到上家打出的牌**，
三条件缺一不可。

实测故障（23:06 日志）：
    [机器人2] 杠类型判定：直杠（明杠）｜依据：直杠：手牌中无 4 张同牌、
    无已碰的牌，且未取到上家打出的牌
    [机器人2] 记录副露：直杠（明杠） 牌种未知（第 2 个，期望手牌 8 张）

根因：`_gang_plan` 的 else 分支在 fallback_kind=None（未取到上家打出的牌）
时仍硬判为直杠（ming），违背「缺一不可」。

修复：牌源未知（fallback_kind=None）时返回 ("", kind)——杠类型未知，
不硬判直杠；牌源已知（fallback_kind 非 None）时仍判明杠。

运行：python robot/tests/test_gang_plan.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

import types  # noqa: E402

from robot.robot_main import RobotLoop  # noqa: E402
from robot.engine.state import GameSnapshot  # noqa: E402


def make_loop(melds=None, hand=None, before=None, after=None):
    """构造不碰 Qt 的 RobotLoop 壳，mock 依赖。"""
    loop = RobotLoop.__new__(RobotLoop)
    loop.robot = types.SimpleNamespace(name="t", id="1")
    loop.scheduler = None
    loop._melds = list(melds or [])
    loop._pending_meld_kind = None
    loop._must_discard_after_meld = 0.0
    loop._gang_reason = ""
    loop.logs = []
    loop._emit_log = lambda level, msg: loop.logs.append((level, msg))
    snap = GameSnapshot()
    for k in (hand or []):
        snap.hand.append(k)
    loop._last_snapshot = snap
    loop._gang_hand_before = list(before or [])
    loop._gang_hand_after = list(after or [])
    # 形态判定不可用（拿不到副露区），走差集/手牌/else 分支
    loop._gang_type_by_meld_shape = lambda: None
    loop._meld_tile_kind = lambda: None
    loop._kind_name = lambda k: str(k)
    loop._is_blood_battle = lambda: False
    return loop


def test_gang_plan_unknown_source_not_ming():
    """牌源未知（fallback_kind=None）→ 不判直杠，返回类型未知 ("", None)。"""
    loop = make_loop(hand=[1, 2, 3, 4, 5, 6, 7, 8, 9, 18, 19, 20, 21, 22],
                     before=[1, 2, 3, 4, 5, 6, 7, 8, 9, 18, 19, 20, 21, 22],
                     after=[])
    gtype, kind = loop._gang_plan(None)
    assert gtype != "ming", "牌源未知时不得判为直杠（ming）"
    assert gtype == "", "牌源未知时应返回类型未知（空串）"
    assert kind is None
    assert "无法确认" in loop._gang_reason, loop._gang_reason
    print("  [PASS] 牌源未知 → 类型未知（不硬判直杠）")


def test_gang_plan_known_source_still_ming():
    """牌源已知（fallback_kind=19 即2筒）→ 仍判直杠（ming），不回归。"""
    loop = make_loop(hand=[1, 2, 3, 4, 5, 6, 7, 8, 9, 18, 19, 20, 21, 22],
                     before=[1, 2, 3, 4, 5, 6, 7, 8, 9, 18, 19, 20, 21, 22],
                     after=[])
    gtype, kind = loop._gang_plan(19)
    assert gtype == "ming", "牌源已知的正常直杠仍应判 ming，实际 %r" % gtype
    assert kind == 19
    print("  [PASS] 牌源已知 → 仍判直杠（ming）")


def test_gang_plan_hand_4_an_gang():
    """手牌有 4 张同牌 → 判暗杠（不受牌源未知影响）。"""
    loop = make_loop(hand=[5, 5, 5, 5, 1, 2, 3, 4, 6, 7, 8, 9, 18, 19],
                     before=[5, 5, 5, 5, 1, 2, 3, 4, 6, 7, 8, 9, 18, 19],
                     after=[])
    gtype, kind = loop._gang_plan(None)
    # 手牌有 4 张 kind=5（万5）→ 暗杠分支应优先
    # 注意：_gang_plan 的②暗杠判定遍历 hand 找 4 张同牌
    assert gtype in ("an", ""), "4 张同牌应判暗杠或至少非明杠，实际 %r" % gtype
    print("  [PASS] 手牌4张同牌 → 暗杠/非明杠（%r）" % gtype)


def main():
    tests = [
        test_gang_plan_unknown_source_not_ming,
        test_gang_plan_known_source_still_ming,
        test_gang_plan_hand_4_an_gang,
    ]
    failed = 0
    for t in tests:
        try:
            t()
        except AssertionError as e:
            failed += 1
            print("  [FAIL] %s: %s" % (t.__name__, e))
        except Exception as e:
            failed += 1
            print("  [ERROR] %s: %r" % (t.__name__, e))
    print("=" * 40)
    print("通过 %d / 失败 %d / 总数 %d" % (len(tests) - failed, failed,
                                          len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
