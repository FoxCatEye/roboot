# -*- coding: utf-8 -*-
"""碰/杠后"等请出牌"逻辑测试。

规则（用户确认）：
  碰/杠不摸牌，牌权立刻回到自己，但必须**看到自己画面上的「请出牌」**才能出牌；
  拿旧帧硬出牌会打错牌。等待期间要向其他机器人发检查通知。

运行：python robot/tests/test_meld_turn.py
"""
import os
import sys
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))


class FakeScheduler:
    def __init__(self):
        self.notify_count = 0

    def notify_check(self):
        self.notify_count += 1


def make_loop(prompt_result, timeout=20.0):
    """造一个不碰 Qt 的 RobotLoop 壳，只测 _wait_meld_turn。"""
    from robot.robot import RobotLoop

    loop = RobotLoop.__new__(RobotLoop)
    loop.robot = types.SimpleNamespace(name="t", id="1")
    loop.scheduler = FakeScheduler()
    loop.meld_turn_timeout = timeout
    loop._must_discard_after_meld = time.time()
    loop.logs = []

    def _emit_log(level, msg):
        loop.logs.append((level, msg))

    loop._emit_log = _emit_log

    def _detect():
        return prompt_result

    loop._detect_turn_prompt_only = _detect
    return loop


def test_no_pending_meld_passes():
    """没碰/杠过 → 直接放行，不做任何检测。"""
    loop = make_loop(False)
    loop._must_discard_after_meld = 0.0
    assert loop._wait_meld_turn() is True
    assert loop.scheduler.notify_count == 0


def test_prompt_present_allows_discard():
    """画面出现「请出牌」→ 放行出牌，并清掉等待标记。"""
    loop = make_loop(True)
    assert loop._wait_meld_turn() is True
    assert loop._must_discard_after_meld == 0.0
    assert any("检测到「请出牌」" in m for _l, m in loop.logs)


def test_prompt_absent_blocks_and_notifies():
    """没有「请出牌」→ 本轮不出牌，并通知其他机器人检查。"""
    loop = make_loop(False)
    assert loop._wait_meld_turn() is False
    assert loop._must_discard_after_meld > 0        # 标记保留，下轮继续等
    assert loop.scheduler.notify_count == 1         # 发过检查通知
    assert any("尚未出现「请出牌」" in m for _l, m in loop.logs)


def test_timeout_falls_back():
    """超过等待上限 → 放行恢复常规判断，避免整局卡死。"""
    loop = make_loop(False, timeout=5.0)
    loop._must_discard_after_meld = time.time() - 6.0
    assert loop._wait_meld_turn() is True
    assert loop._must_discard_after_meld == 0.0
    assert any(lv == "WARN" and "仍未出现「请出牌」" in m for lv, m in loop.logs)


def test_timeout_zero_waits_forever():
    """timeout=0 表示不限时，一直等提示。"""
    loop = make_loop(False, timeout=0)
    loop._must_discard_after_meld = time.time() - 999.0
    assert loop._wait_meld_turn() is False


def test_clear_melds_resets_flag():
    """清空副露（胡牌/重开局）时，等待标记必须一起清掉。"""
    from robot.robot import RobotLoop

    loop = RobotLoop.__new__(RobotLoop)
    loop.robot = types.SimpleNamespace(name="t", id="1")
    loop.scheduler = None
    loop._melds = []
    loop._pending_meld_kind = None
    loop._must_discard_after_meld = time.time()
    loop.logs = []
    loop._emit_log = lambda level, msg: loop.logs.append((level, msg))

    loop._clear_melds("有人胡牌")
    assert loop._must_discard_after_meld == 0.0


def test_meld_click_sets_flag_and_notifies():
    """源码级校验：碰/杠点击后必须设等待标记 + 通知其他机器人。"""
    import inspect
    from robot.robot import RobotLoop

    src = inspect.getsource(RobotLoop._try_action_button)
    assert "_must_discard_after_meld = time.time()" in src
    assert "notify_check()" in src


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    ok = fail = 0
    for t in tests:
        try:
            t()
            print("  PASS %s" % t.__name__)
            ok += 1
        except AssertionError as e:
            print("  FAIL %s -> %s" % (t.__name__, e))
            fail += 1
        except Exception as e:
            print("  ERR  %s -> %r" % (t.__name__, e))
            fail += 1
    print("\n%d/%d passed" % (ok, ok + fail))
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
