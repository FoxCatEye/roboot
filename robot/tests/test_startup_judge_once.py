# -*- coding: utf-8 -*-
"""验证启动判定只判一次（用户 10:23 频繁介入修复）。

playing（全员已在牌局）后 _startup_judged 置 True，
后续调用返回 False，不再重复刷屏。
"""
import io
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))


def _mgr(n=3):
    from robot.manager import RobotManager
    m = RobotManager.__new__(RobotManager)
    m._notify_cv = threading.Condition()
    m._turn_lock = threading.Lock()
    m._notify_gen = 0
    m._notify_seen = {}
    m._last_notify_ts = 0.0
    m._exec = ["r%d" % i for i in range(1, n + 1)]
    m._robots = {}
    m._hu_done_ids = set()
    m._stage_done_reports = {}
    m._not_found_reports = {}
    m._screen_reports = {}
    return m


def _panel(m):
    from robot.robot_main import RobotLoop
    return type("P", (), {
        "scheduler": m,
        "_emit_log": lambda self, *a, **k: None,
        "SCREEN_NAMES": {},
        "_SCREEN_TO_PHASE": RobotLoop._SCREEN_TO_PHASE,
        "_screen_to_phase": RobotLoop._screen_to_phase,
        "_startup_screen_to_task": RobotLoop._startup_screen_to_task,
        "_startup_device_index": RobotLoop._startup_device_index,
        "_startup_judged": False,
    })()


def test_playing_sets_flag_and_stops():
    """全员 playing → 判定一次后置标志，后续调用返回 False。"""
    from robot.robot_main import RobotLoop
    m = _mgr(3)
    m.report_screen("r1", "playing")
    m.report_screen("r2", "playing")
    m.report_screen("r3", "playing")
    p = _panel(m)
    assert p._startup_judged is False, "初始未判定"
    first = RobotLoop._checker_judge_startup(p)
    assert first is True, "首次判定应返回 True"
    assert p._startup_judged is True, "playing 后应置标志"
    # 第二次：标志已置 → 直接返回 False，不再判定
    second = RobotLoop._checker_judge_startup(p)
    assert second is False, "第二次应返回 False（已判定过），实际 %s" % second


def test_prepare_stage_still_dispatches():
    """准备阶段（非 playing）第一次判定仍派待办，但置标志只判一次。"""
    # 用户 12-04 出入2：启动判定只做一次（无论阶段），不再限定 playing。
    # 旧逻辑只在 playing 置标志 -> prepare/exchange 每轮重复判定刷屏。
    from robot.robot_main import RobotLoop
    m = _mgr(2)
    tasks = []
    m.push_robot_task = lambda rid, label, di=None, ctx="": tasks.append(
        (rid, label, ctx))
    m.report_screen("r1", "ready")
    m.report_screen("r2", "ready")
    p = _panel(m)
    r = RobotLoop._checker_judge_startup(p)
    assert r is True
    # 新行为：第一次判定（无论阶段）就置标志，之后不再重复
    assert p._startup_judged is True, \
        "第一次判定后应置标志（只判一次），实际 %s" % p._startup_judged
    assert len(tasks) == 2, "两台都应派'准备'待办，实际 %d" % len(tasks)
    # 第二次调用：已判定过 -> 返回 False，不再派待办
    tasks.clear()
    second = RobotLoop._checker_judge_startup(p)
    assert second is False, "第二次应返回 False（已判定过），实际 %s" % second
    assert len(tasks) == 0, "第二次不应再派待办，实际 %d" % len(tasks)


def main():
    tests = [
        test_playing_sets_flag_and_stops,
        test_prepare_stage_still_dispatches,
    ]
    failed = 0
    for t in tests:
        try:
            t()
            print("  [PASS] %s" % t.__name__)
        except AssertionError as e:
            failed += 1
            print("  [FAIL] %s: %s" % (t.__name__, e))
    print("=" * 44)
    print("通过 %d / 失败 %d / 总数 %d"
          % (len(tests) - failed, failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
