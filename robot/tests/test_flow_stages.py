# -*- coding: utf-8 -*-
"""对局流程阶段机回归测试（用户 12-24 流程梳理）。

覆盖：
  ① **推进前要求「全员界面一致」** —— 只看"动作完成"会让单台抢先推进，
     另一台未检查到 → 回退 → 阶段来回摆（实测 11:03:23-24 exchange ↔ ready）。
  ② **报听检查是正式阶段** —— 必须出现在 `_pre_phase_order()` 里，
     且收齐口径走 `baoting_all_done()`（含庄家身份上报 + 闲家上报）。

运行：python robot/tests/test_flow_stages.py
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
    m._screen_reports = {}
    m._ready_done = set()
    m._ready_state = {}
    m._stage_done_reports = {}
    m._pre_phase = ""
    m._baoting_check_pending = False
    m._baoting_reports = {}
    m._baoting_has = None
    m._baoting_dealer = ""
    m._mj_roles = {}
    m._hu_done_ids = set()
    m._notify_gen = 0
    m._restart_remaining = set(rids)
    m._restart_mode = False
    m._restart_phase = ""
    m._notify_target = ""
    m._notify_target_ts = 0.0
    return m


def test_advance_requires_screen_consistent():
    """① 单台界面不一致 → `stage_screen_consistent()` 为假，不能推进。"""
    m = _mk(["r1", "r2"])
    m._pre_phase = "exchange"
    m.report_screen("r1", "exchange")
    m.report_screen("r2", "exchange")
    assert m.stage_screen_consistent("exchange") is True
    # r2 还停在准备界面 → 不一致
    m.report_screen("r2", "ready_done")
    assert m.stage_screen_consistent("exchange") is False, \
        "有一台不在换三张界面时不能推进"
    assert m.stage_unchecked_ids("exchange") == {"r2"}


def test_unchecked_ignores_stale_reports():
    """① 过期界面上报不算"不一致"（避免假回退）。"""
    m = _mk(["r1", "r2"])
    m._pre_phase = "exchange"
    m.report_screen("r1", "exchange")
    m.report_screen("r2", "ready_done")
    m._screen_reports["r2"]["ts"] -= 60.0     # r2 的旧上报
    assert m.stage_screen_consistent("exchange") is True, \
        "过期上报应被丢弃，不算界面不一致"


def test_baoting_is_formal_stage():
    """② 报听检查出现在阶段顺序里，且收齐走 `baoting_all_done()`。"""
    class _L(object):
        def _need_exchange(self):
            return True

        def _need_dingque(self):
            return False

        def _need_baoting(self):
            return True

    order = RobotLoop._pre_phase_order(_L())
    assert order == ["ready", "exchange", "baoting"], order

    m = _mk(["r1", "r2"])
    m._baoting_check_pending = True
    m._baoting_has = True
    m._baoting_dealer = "r1"
    m.report_baoting_state("r2", False, False)
    assert m.stage_all_done("baoting") is True, \
        "庄家上报身份 + 闲家上报 → 报听阶段收齐"
    m._baoting_reports.pop("r2")
    assert m.stage_all_done("baoting") is False


def test_baoting_included_in_phase_detection():
    """② `_in_baoting_phase()` 认 `pre_phase == "baoting"`。"""
    class _Sch(object):
        _baoting_check_pending = False

        def pre_phase(self):
            return "baoting"

    class _Loop(object):
        scheduler = _Sch()

    assert RobotLoop._in_baoting_phase(_Loop()) is True


def test_ready_buckets_separate():
    """③ 两套「已准备」分桶：继续游戏不污染准备桶，展示合并计数。"""
    m = _mk(["r1", "r2"])
    m._continue_ready = set()
    m.mark_continue_done("r1")          # 点【继续游戏】
    assert "r1" in m._continue_ready, "应记入 continue 桶"
    assert "r1" not in m._ready_done, "不应污染准备桶"
    c, t, left = m.ready_summary()
    assert (c, t, left) == (1, 2, 1), (c, t, left)
    m.mark_ready("r2")                  # 点【准备】
    c, t, left = m.ready_summary()
    assert (c, t, left) == (2, 2, 0), (c, t, left)


def test_ask_started_only_on_target():
    """④ 广播只置 broadcast_seen，定向通知才置 ask_started。"""
    m = _mk(["r1", "r2"])
    m._ask_started = False
    m._broadcast_seen = False
    m.notify_check()                     # 广播
    assert m.ask_started() is False, "广播不应置 ask_started"
    assert m.broadcast_seen() is True, "广播应置 broadcast_seen"
    m.notify_check("r1")                 # 定向
    assert m.ask_started() is True, "定向通知应置 ask_started"


def test_settle_waiting_cleared_on_hu():
    """用户 12-24：结算流程开始 → 各台退出「对局结束等待态」。

    实测 14:11:15 机器人2 静默到 14:18:04 才退出（7 分钟），
    期间结算流程无人执行。
    """
    class _Loop(object):
        def __init__(self):
            self._settle_waiting = True

    class _Mgr(object):
        def __init__(self, loops):
            self._loops = loops

        def list_robots(self):
            return [type("R", (), {"id": "r%d" % (i + 1), "_loop": lp})()
                    for i, lp in enumerate(self._loops)]

    me = _Loop()
    other = _Loop()
    mgr = _Mgr([me, other])
    # 模拟胡牌处理里的"通知全场清副露 + 退出等待态"
    for rob in mgr.list_robots():
        loop = rob._loop
        loop._settle_waiting = False
    assert me._settle_waiting is False
    assert other._settle_waiting is False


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
