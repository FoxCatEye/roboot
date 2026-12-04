# -*- coding: utf-8 -*-
"""检查员启动统一判定回归测试（用户 12-03 启动检测调整）。

需求：启动时绑定设备的机器人上报界面状态给调查员；
     调查员按多数派统一判定全局阶段，再给需要操作的机器人派待办。

运行：python robot/tests/test_startup_judge.py
"""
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
    m._exec = ["r%d" % i for i in range(1, n + 1)]
    m._robots = {}
    m._hu_done_ids = set()
    m._stage_done_reports = {}
    m._not_found_reports = {}
    m._screen_reports = {}
    m._last_notify_ts = 0.0
    return m


def test_majority_prepares():
    """多数机器人报"准备界面" → 全局阶段=prepare，需操作的派"准备"待办。"""
    m = _mgr(3)
    tasks = []
    m.push_robot_task = lambda rid, label, di=None, ctx="": tasks.append(
        (rid, label, ctx))
    # 2 台报 ready（有准备按钮），1 台报 ready_done（已准备）
    m.report_screen("r1", "ready")
    m.report_screen("r2", "ready")
    m.report_screen("r3", "ready_done")
    phase = m.__class__  # noqa
    # 用 RobotLoop 的判定逻辑（通过 duck typing 调用）
    from robot.robot_main import RobotLoop
    judge = RobotLoop._checker_judge_startup
    panel = type("P", (), {"scheduler": m,
                           "_emit_log": lambda self, *a, **k: None,
                           "SCREEN_NAMES": {},
                           "_SCREEN_TO_PHASE": RobotLoop._SCREEN_TO_PHASE,
                           "_screen_to_phase":
                               RobotLoop._screen_to_phase,
                           "_startup_screen_to_task":
                               RobotLoop._startup_screen_to_task,
                           "_startup_device_index":
                               RobotLoop._startup_device_index})()
    judge(panel)
    # r1/r2 报 ready → 应派"准备"待办；r3 报 ready_done → 无需操作
    got = {rid: label for rid, label, _ in tasks}
    assert got.get("r1") == "准备", "r1 应派'准备'待办，实际 %s" % got
    assert got.get("r2") == "准备", "r2 应派'准备'待办，实际 %s" % got
    assert "r3" not in got, "r3 已准备，不应派待办，实际 %s" % got


def test_majority_settle():
    """多数报小局结算 → 全局阶段=settle，派"继续游戏"待办。"""
    m = _mgr(3)
    tasks = []
    m.push_robot_task = lambda rid, label, di=None, ctx="": tasks.append(
        (rid, label, ctx))
    m.report_screen("r1", "settle_continue")
    m.report_screen("r2", "settle_continue")
    m.report_screen("r3", "playing")
    from robot.robot_main import RobotLoop
    RobotLoop._checker_judge_startup(
        type("P", (), {"scheduler": m,
                       "_emit_log": lambda self, *a, **k: None,
                       "SCREEN_NAMES": {},
                       "_SCREEN_TO_PHASE": RobotLoop._SCREEN_TO_PHASE,
                       "_screen_to_phase":
                           RobotLoop._screen_to_phase,
                       "_startup_screen_to_task":
                           RobotLoop._startup_screen_to_task,
                       "_startup_device_index":
                           RobotLoop._startup_device_index})())
    got = {rid: label for rid, label, _ in tasks}
    assert got.get("r1") == "继续游戏", "r1 应派'继续游戏'，实际 %s" % got
    assert got.get("r2") == "继续游戏", "r2 应派'继续游戏'，实际 %s" % got
    assert "r3" not in got, "r3 游戏中，不应派待办，实际 %s" % got


def test_no_reports_returns_false():
    """无人上报 → 判定返回 False（不派任何待办）。"""
    m = _mgr(3)
    tasks = []
    m.push_robot_task = lambda rid, label, di=None, ctx="": tasks.append(
        (rid, label, ctx))
    from robot.robot_main import RobotLoop
    r = RobotLoop._checker_judge_startup(
        type("P", (), {"scheduler": m,
                       "_emit_log": lambda self, *a, **k: None,
                       "SCREEN_NAMES": {},
                       "_SCREEN_TO_PHASE": RobotLoop._SCREEN_TO_PHASE})())
    assert r is False, "无人上报应返回 False，实际 %s" % r
    assert not tasks, "无人上报不应派待办"


def main():
    tests = [
        test_majority_prepares,
        test_majority_settle,
        test_no_reports_returns_false,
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
