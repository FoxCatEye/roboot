# -*- coding: utf-8 -*-
"""补杠 / 暗杠 / 明杠 判定与「按实测手牌校正」测试。

用户确认的规则：
    碰   −3
    暗杠 −3   （4 张摊开 + 从牌堆补摸 1 张）
    明杠 −2   （用别人打出的牌杠）
    补杠  0   **在原来碰的牌上补第 4 张：副露组数不变、手牌也不变**

实测故障（18:58 的日志）：
    [1] 单击「杠」按钮
    [1] 记录副露：杠 筒7（第 2 个，期望手牌 9 张）
    [1] 手牌 8 张（应为 9 张），本轮不决策   ← 一直卡到手动停止

根因一：`_gang_type()` 拿"上家打出的牌"去 `hand.count()` 判暗杠，
        这个条件几乎永不成立 → 暗杠全被判成明杠。
根因二：补杠若没匹配到原碰（牌种识别错），会被当成新增第 2 组副露。

运行：python robot/tests/test_gang.py
"""
import inspect
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

# Windows 控制台默认 GBK，打不出 "−"(U+2212) 这类字符，统一切到 UTF-8
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from robot.engine.state import GameSnapshot, Meld, wan, tiao, tong    # noqa: E402


def make_loop(melds=None, hand=None):
    """不碰 Qt 的 RobotLoop 壳。"""
    from robot.robot import RobotLoop

    loop = RobotLoop.__new__(RobotLoop)
    loop.robot = types.SimpleNamespace(name="t", id="1")
    loop.scheduler = None
    loop._melds = list(melds or [])
    loop._pending_meld_kind = None
    loop._must_discard_after_meld = 0.0
    loop.meld_turn_timeout = 20.0
    loop.logs = []
    loop._emit_log = lambda level, msg: loop.logs.append((level, msg))
    snap = GameSnapshot()
    for k in (hand or []):
        snap.hand.append(k)
    loop._last_snapshot = snap
    return loop


_FAILS = []
_PASSES = []


def check(name, cond, detail=""):
    if cond:
        print("  [PASS] %s" % name)
        _PASSES.append(name)
    else:
        print("  [FAIL] %s：%s" % (name, detail))
        _FAILS.append("%s (%s)" % (name, detail))
    return bool(cond)


# ----------------------------------------------------------------------
# 1. 杠的种类判定
# ----------------------------------------------------------------------

def test_pong_then_fourth_is_bu():
    """手里有 1 张碰过的牌 → 补杠。"""
    loop = make_loop(melds=[Meld(type="pong", kind=tiao(4))],
                     hand=[tiao(4), wan(2), wan(3)])
    gtype, kind = loop._gang_plan(fallback_kind=tong(7))
    check("补杠被识别：%s" % gtype, gtype == "bu", gtype)
    check("补杠的牌是碰过的那张（不是上家打的筒7）：%s" % kind,
          kind == tiao(4), kind)


def test_four_in_hand_is_an_gang():
    """手里 4 张同牌 → 暗杠，且牌种必须是手里那张，不是上家打的。"""
    loop = make_loop(hand=[tiao(4)] * 4 + [wan(2)])
    gtype, kind = loop._gang_plan(fallback_kind=tong(7))
    check("暗杠被识别：%s" % gtype, gtype == "an", gtype)
    check("暗杠牌种取手里那 4 张（条4），不是上家打的筒7：%s" % kind,
          kind == tiao(4), kind)


def test_three_in_hand_is_ming_gang():
    """手里 3 张 + 上家打出 → 明杠，牌种取上家那张。"""
    loop = make_loop(hand=[tong(7)] * 3 + [wan(2)])
    gtype, kind = loop._gang_plan(fallback_kind=tong(7))
    check("明杠被识别：%s" % gtype, gtype == "ming", gtype)
    check("明杠牌种取上家打出的筒7：%s" % kind, kind == tong(7), kind)


def test_old_logic_would_be_wrong():
    """反证：旧判据（hand.count(上家牌)>=4）在暗杠场景下必然失效。"""
    hand = [tiao(4)] * 4
    fallback = tong(7)
    old_would_detect_an = hand.count(fallback) >= 4
    check("旧判据确实判不出暗杠（证明修复必要）", old_would_detect_an is False,
          old_would_detect_an)


# ----------------------------------------------------------------------
# 2. 各类型对手牌数的影响
# ----------------------------------------------------------------------

def test_hand_delta_table():
    """碰/暗杠 −3、明杠 −2、补杠 0。"""
    s = GameSnapshot()
    check("初始 14 张", s.expected_hand_size() == 14, s.expected_hand_size())
    s.add_meld("pong", tiao(4))
    check("碰后 11", s.expected_hand_size() == 11, s.expected_hand_size())
    s.add_meld("gang", tong(7), gang_type="ming")
    check("再明杠后 9（−2）", s.expected_hand_size() == 9, s.expected_hand_size())
    s.add_meld("gang", wan(9), gang_type="an")
    check("再暗杠后 6（−3）", s.expected_hand_size() == 6, s.expected_hand_size())

    # 补杠是**替换**原来的碰，所以记录里只剩一条 bu 杠，期望仍是 11 张
    s2 = GameSnapshot()
    s2.add_meld("gang", tiao(4), gang_type="bu")
    check("补杠（替代碰）期望仍 11，手牌不变",
          s2.expected_hand_size() == 11, s2.expected_hand_size())


def test_bu_gang_does_not_add_meld_group():
    """补杠必须**替换**原碰，不能变成第 2 组副露。"""
    loop = make_loop(melds=[Meld(type="pong", kind=tiao(4))],
                     hand=[wan(2), wan(3)])
    ok = loop._record_bu_gang(tiao(4))
    check("补杠成功", ok is True)
    check("副露组数仍为 1（不变）", loop._melds and len(loop._melds) == 1,
          [m.type for m in loop._melds])
    check("原碰已升级为杠", loop._melds[0].type == "gang", loop._melds[0].type)
    check("杠类型是 bu", loop._melds[0].gang_type == "bu", loop._melds[0].gang_type)
    check("期望手牌仍 11 张（手牌不变）", loop._expected_hand_size() == 11,
          loop._expected_hand_size())


# ----------------------------------------------------------------------
# 3. 按实测手牌张数校正（防卡死）
# ----------------------------------------------------------------------

def test_fix_true_bu_gang_treated_as_new():
    """实测比记录多 3 张 → 这个杠其实是补杠，应并回原碰、组数不变。"""
    # 记录成：碰 + 新杠（明杠）→ 期望 9；但实际手牌 11 张（补杠，手牌不变）
    loop = make_loop(melds=[Meld(type="pong", kind=tiao(4)),
                            Meld(type="gang", kind=tiao(4), gang_type="ming")],
                     hand=[])
    before = loop._expected_hand_size()
    fixed = loop._fix_meld_by_hand_size(11)
    check("触发校正", fixed is True)
    check("校正前期望 9 张", before == 9, before)
    check("校正后期望 11 张（实测值）", loop._expected_hand_size() == 11,
          loop._expected_hand_size())
    check("副露组数回到 1 组", len(loop._melds) == 1,
          [(m.type, m.gang_type) for m in loop._melds])
    check("合并结果是一条补杠",
          loop._melds[0].type == "gang" and loop._melds[0].gang_type == "bu",
          (loop._melds[0].type, loop._melds[0].gang_type))


def test_fix_ming_to_an():
    """实测比期望少 1 张 → 明杠其实该是暗杠。"""
    loop = make_loop(melds=[Meld(type="pong", kind=tiao(4)),
                            Meld(type="gang", kind=tong(7), gang_type="ming")],
                     hand=[])
    check("校正前期望 9", loop._expected_hand_size() == 9,
          loop._expected_hand_size())
    check("触发校正", loop._fix_meld_by_hand_size(8) is True)
    check("校正后期望 8（暗杠 −3）", loop._expected_hand_size() == 8,
          loop._expected_hand_size())


def test_fix_an_to_ming():
    """实测比期望多 1 张 → 暗杠其实该是明杠。"""
    loop = make_loop(melds=[Meld(type="pong", kind=tiao(4)),
                            Meld(type="gang", kind=tong(7), gang_type="an")],
                     hand=[])
    check("校正前期望 8", loop._expected_hand_size() == 8,
          loop._expected_hand_size())
    check("触发校正", loop._fix_meld_by_hand_size(9) is True)
    check("校正后期望 9（明杠 −2）", loop._expected_hand_size() == 9,
          loop._expected_hand_size())


def test_no_fix_when_nothing_to_fix():
    """张数本来就对得上时不该乱改。"""
    loop = make_loop(melds=[Meld(type="pong", kind=tiao(4))], hand=[])
    check("11 张本来就对 → 不校正", loop._fix_meld_by_hand_size(11) is False)
    check("期望值未变", loop._expected_hand_size() == 11,
          loop._expected_hand_size())


def test_no_fix_without_melds():
    """没有副露时不做任何校正（14 vs 13 这种是等摸牌，不是类型错）。"""
    loop = make_loop(hand=[])
    check("无副露 → 不校正", loop._fix_meld_by_hand_size(13) is False)


# ----------------------------------------------------------------------
# 4. 接线校验
# ----------------------------------------------------------------------

def test_gang_plan_wired_into_click():
    """点击「杠」时必须走 _gang_plan（同时拿到类型和正确牌种）。"""
    from robot.robot import RobotLoop

    src = inspect.getsource(RobotLoop._try_action_button)
    check("点击分支调用 _gang_plan", "_gang_plan(" in src)
    check("用 tkind 记录副露（不是上家的 kind）", "_record_meld(\"gang\", tkind" in src)


def test_fix_hooked_in_both_paths():
    """两条决策路径（探测 / 常规）都要接上按实测校正。"""
    from robot.robot import RobotLoop

    for fn in (RobotLoop._step_probe, RobotLoop._decide_and_execute):
        src = inspect.getsource(fn)
        check("%s 接了 _fix_meld_by_hand_size" % fn.__name__,
              "_fix_meld_by_hand_size" in src)


def test_probe_waits_turn_prompt():
    """探测分支也必须等「请出牌」（它不走 _step_inner）。"""
    from robot.robot import RobotLoop

    src = inspect.getsource(RobotLoop._step_probe)
    check("_step_probe 调用了 _wait_meld_turn", "_wait_meld_turn" in src)


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    print("=" * 60)
    print("杠（补杠/暗杠/明杠）判定与实测校正测试")
    print("=" * 60)
    for t in tests:
        print("\n[%s]" % t.__name__)
        try:
            t()
        except Exception as e:
            print("  [ERR ] %r" % (e,))
            _FAILS.append("%s -> %r" % (t.__name__, e))
    print("\n" + "=" * 60)
    print("通过 %d / 失败 %d / 总检查 %d"
          % (len(_PASSES), len(_FAILS), len(_PASSES) + len(_FAILS)))
    if _FAILS:
        for f in _FAILS:
            print("  ✗ %s" % f)
    return 0 if not _FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
