# -*- coding: utf-8 -*-
"""停止流程回归测试（用户 12-17）。

两个实测问题：
  ① **停止后每秒刷屏**：`幺地人统计：停止完成（全部机器人已停止）` 连刷十几条
     不停（19:27:23 起）。根因：连续点【停止】会创建多个 QTimer，而
     `_finish_graceful_stop()` 只停 `self._graceful_timer` 指向的那一个 →
     旧定时器永远在跑。
  ② **停了还在点**：`优雅停止超时，强制停止剩余 3 个机器人`（19:27:20）之后
     3 秒仍看到 `幺地人：已点击【过】`（19:27:23）。

运行：python robot/tests/test_stop_flow.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

# --- 测试隔离（**必须在导入项目模块之前**）-----------------------------------
# `RobotManager.save()` 会把 ui.robot_list 写进真实 config/app_config.json。
import tempfile as _tempfile  # noqa: E402
_TEST_TMP = _tempfile.mkdtemp(prefix="robot_test_")
os.environ["APP_CONFIG_PATH"] = os.path.join(_TEST_TMP, "app_config.json")
os.environ["ROBOT_BACKUP_PATH"] = os.path.join(_TEST_TMP,
                                               "robot_list_backup.json")
with open(os.environ["APP_CONFIG_PATH"], "w", encoding="utf-8") as _f:
    _f.write('{"ui": {"robot_list": []}}')
# ---------------------------------------------------------------------------


class _FakeTimer(object):
    def __init__(self):
        self.stopped = 0

    def stop(self):
        self.stopped += 1


class _Stub(object):
    """冒充 RobotPanel：只提供 _finish/_start 用到的属性与方法。"""

    def __init__(self):
        self.logs = []
        self._graceful_timer = None
        self._graceful_done = False

    def _log_info(self, msg):
        self.logs.append(msg)

    def refresh(self):
        pass

    def _end_stats(self):
        pass


def test_finish_graceful_stop_is_idempotent():
    """收尾只能做一次 —— 否则多个定时器同时触发会每秒重复刷屏。"""
    from robot.ui.robot_panel import RobotPanel
    s = _Stub()
    tm = _FakeTimer()
    s._graceful_timer = tm
    RobotPanel._finish_graceful_stop(s, "全部机器人已停止")
    RobotPanel._finish_graceful_stop(s, "全部机器人已停止")
    RobotPanel._finish_graceful_stop(s, "全部机器人已停止")
    assert tm.stopped == 1, "定时器只该被停一次，实际 %d" % tm.stopped
    hits = [m for m in s.logs if "停止完成" in m]
    assert len(hits) == 1, "「停止完成」只该打一条，实际 %d 条：%r" % (
        len(hits), hits)
    assert s._graceful_timer is None


def test_start_graceful_stop_stops_previous_timer():
    """再点一次【停止】要先收掉上一轮定时器，不能叠着跑。"""
    import inspect
    from robot.ui.robot_panel import RobotPanel
    src = inspect.getsource(RobotPanel._start_graceful_stop)
    assert "_graceful_timer" in src and "_old.stop()" in src, \
        "_start_graceful_stop 必须先停掉已有定时器"
    assert "_graceful_done = False" in src, "新一轮要重置收尾标记"


def test_poll_stops_its_own_sender_timer():
    """轮询里要用 sender() 停掉触发它的那个定时器（僵尸定时器兜底）。"""
    import inspect
    from robot.ui.robot_panel import RobotPanel
    src = inspect.getsource(RobotPanel._poll_graceful_stop)
    assert "self.sender()" in src, \
        "_poll_graceful_stop 应停掉 sender()，否则残留定时器会永远刷屏"


def test_click_blocked_after_stop_requested():
    """已请求停止 → `_click_at` 直接返回 False，不再动设备。"""
    from robot.robot_main import RobotLoop
    s = type("L", (), {})()
    s._stop_requested = True
    s.emulator_manager = None
    assert RobotLoop._click_at(s, 0, 10, 20) is False, \
        "停止请求发出后不该再点击"


def main():
    tests = [
        test_finish_graceful_stop_is_idempotent,
        test_start_graceful_stop_stops_previous_timer,
        test_poll_stops_its_own_sender_timer,
        test_click_blocked_after_stop_requested,
    ]
    passed = failed = 0
    for t in tests:
        try:
            t()
            print("  [PASS] %s" % t.__name__)
            passed += 1
        except AssertionError as e:
            print("  [FAIL] %s: %s" % (t.__name__, e))
            failed += 1
        except Exception as e:
            print("  [ERROR] %s: %s" % (t.__name__, e))
            failed += 1
    print("=" * 40)
    print("通过 %d / 失败 %d / 总数 %d" % (passed, failed, passed + failed))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
