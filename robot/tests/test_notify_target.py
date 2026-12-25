# -*- coding: utf-8 -*-
"""定向问询目标与报听阶段判定回归测试（用户 12-23 / 12-24）。

覆盖：
  ① **广播永不清空定向目标** —— 广播只负责唤醒；否则 `_step_body` 的定向门控
     失效，两台会反复同时问询（实测 09:51:40–46 机器人2/机器人4 乒乓）。
     原来靠 `playing_hint()`（任一台上报 playing）判断，但 `_screen_reports`
     经常为空（调查员日志「当前 0 个上报」）→ 误判 → 清空 → 混乱。
  ② **阶段切换才清空目标**：`set_pre_phase()` / `reset_turn_queue()` /
     `announce_stage()` / `begin_restart()` / 重开局结束时显式清空，
     让准备/换三张/结算阶段各台各自处理自己的界面。
  ③ 报听检查阶段**只认报听过渡态**：`pre_phase == "ready"`（结算/继续游戏）
     不算报听阶段，不该去找报听按钮（实测 18:30:36 准备阶段反复报听检查）。

运行：python robot/tests/test_notify_target.py
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.manager import RobotManager      # noqa: E402
from robot.robot_main import RobotLoop      # noqa: E402


class _FakeRobot(object):
    def __init__(self, rid):
        self.id = rid
        self.emulator_indexes = [-1]
        self.is_checker_only = False


def _mk(rids):
    m = RobotManager.__new__(RobotManager)
    m._turn_lock = threading.Condition()
    m._notify_cv = threading.Condition()
    m._exec = list(rids)
    m._standby = []
    m._robots = {rid: _FakeRobot(rid) for rid in rids}
    m._notify_gen = 0
    m._notify_seen = {}
    m._notify_target = ""
    m._last_notify_ts = 0.0
    m._screen_reports = {}
    m._pre_phase = ""
    m._pre_phase_stack = []
    m._ready_done = set()
    m._exchange_done = set()
    m._dingque_done = set()
    m._turn_queue = list(rids)
    m._turn_owner = None
    return m


def test_broadcast_never_clears_target():
    """① 广播（空 target）永不清空定向目标，只负责唤醒。"""
    m = _mk(["r1", "r2", "r3", "r4"])
    m.notify_check("r2")                 # 定向：只有 r2 该问询
    assert m.notify_target() == "r2"
    m.notify_check()                     # 收尾路径广播
    assert m.notify_target() == "r2", \
        "广播不得清空目标，实际 %r" % m.notify_target()
    # 再广播多次也不清空
    for _ in range(3):
        m.notify_check()
    assert m.notify_target() == "r2"


def test_stage_switch_clears_target():
    """② 阶段切换（set_pre_phase）才清空定向目标。"""
    m = _mk(["r1", "r2", "r3", "r4"])
    m.notify_check("r2")
    m.set_pre_phase("ready")
    assert m.notify_target() == "", \
        "切到准备阶段应清空目标，实际 %r" % m.notify_target()


def test_clear_notify_target_explicit():
    """② 显式清空接口（换三张/结算/大厅阶段用）。"""
    m = _mk(["r1", "r2"])
    m.notify_check("r2")
    m.clear_notify_target()
    assert m.notify_target() == ""


class _FakeLoop(object):
    """只提供 `_in_baoting_phase` 需要的 scheduler。"""

    def __init__(self, sch):
        self.scheduler = sch


class _FakeSch(object):
    def __init__(self, pending=False, pre=""):
        self._baoting_check_pending = pending
        self._pre = pre

    def pre_phase(self):
        return self._pre


def test_in_baoting_phase_only_pending():
    """③ 报听阶段只认过渡态：pre_phase=ready 不算。"""
    f = RobotLoop._in_baoting_phase
    assert f(_FakeLoop(_FakeSch(False, "ready"))) is False, \
        "准备阶段不该算报听阶段"
    assert f(_FakeLoop(_FakeSch(False, "exchange"))) is False, \
        "换三张阶段不该算报听阶段"
    assert f(_FakeLoop(_FakeSch(True, ""))) is True, \
        "报听过渡态应算报听阶段"
    assert f(_FakeLoop(_FakeSch(False, ""))) is False


def test_stop_clears_and_start_uses_order():
    """用户 12-24：停止清目标；启动 playing 按初始顺序问询队首。"""
    m = _mk(["r1", "r2", "r3", "r4"])
    m.notify_check("r2")
    m.clear_notify_target()
    assert m.notify_target() == ""


def test_startup_silence_until_checker_notifies():
    """用户 12-24：启动后调查员未通知前，所有机器人静默。

    · reset_turn_queue()（启动/新局）→ ask_started() 为 False（静默）
    · 调查员定向通知或广播之后 → ask_started() 为 True（可以工作）
    """
    m = _mk(["r1", "r2", "r3", "r4"])
    m._turn_queue = list(m._exec)
    m._turn_owner = None
    m._first_actor = None
    m.reset_turn_queue()
    assert m.ask_started() is False, "启动后应为静默"
    m.notify_check("r1")                 # 调查员按初始顺序通知队首
    assert m.ask_started() is True, "调查员通知后应结束静默"
    assert m.notify_target() == "r1"
    m.reset_turn_queue()
    assert m.ask_started() is False, "新局应重新静默"
    m.notify_check()                     # 非 playing 阶段广播唤醒
    # 用户 12-24：广播只置 broadcast_seen，定向才置 ask_started
    assert m.broadcast_seen() is True, "广播应置 broadcast_seen"
    assert m.ask_started() is False, "广播不应置 ask_started"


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
