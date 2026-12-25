# -*- coding: utf-8 -*-
"""阶段 n/n 收齐口径回归测试（用户 12-23 流程规范，N = 对局人数）。

覆盖：
  ① playing 结束条件②：未胡玩家全部「被问询且无操作」→ 结束；
     **中间只要有一次操作，就重新计算**（`_no_action_asked` 清零）。
  ② 大局结算 n/n：点【再来一局】的发起者**也计入**完成集合。
  ③ 报听检查阶段 n/n：**含庄家**（庄家上报身份即完成）。

运行：python robot/tests/test_stage_n_of_n.py
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.manager import RobotManager, PHASE_AGAIN  # noqa: E402


class _FakeRobot(object):
    def __init__(self, rid):
        self.id = rid
        self.emulator_indexes = [-1]
        self.is_checker_only = False


def _mk(ids):
    m = RobotManager.__new__(RobotManager)
    m._turn_lock = threading.Condition()
    m._notify_cv = threading.Condition()
    m._exec = list(ids)
    m._robots = {rid: _FakeRobot(rid) for rid in ids}
    m._hu_players = set()
    m._no_action_asked = set()
    m._last_activity_ts = 0.0
    m._agree_done = set()
    m._restart_phase = PHASE_AGAIN
    m._notify_gen = 0
    m._baoting_check_pending = False
    m._mj_roles = {}
    m._baoting_reports = {}
    m._baoting_has = None
    m._baoting_dealer = ""
    return m


def test_no_action_reset_by_action():
    """② 未胡玩家全部无操作 → 结束；有操作则重新计算。"""
    m = _mk(["r1", "r2", "r3", "r4"])
    m._no_action_window = 20.0
    m._no_action_asked_ts = {}
    m.mark_hu("r4")            # 1 家胡牌 → 3 家未胡
    m.mark_asked_no_action("r1")
    m.mark_asked_no_action("r2")
    m.mark_asked_no_action("r3")
    assert m.playing_finished(deck_zero=True) is True, (
        "3 人未胡且都无操作 + 牌堆0 → 应结束")
    # 中间出现一次操作 → 重新计算
    m.mark_activity("r2")
    assert m._no_action_asked == set(), "有操作后应清零重新计算"
    assert m.playing_finished(deck_zero=True) is False, "重新计算后不应立即结束"


def test_agree_counts_initiator():
    """② 点【再来一局】的发起者也计入结算阶段 n/n。"""
    m = _mk(["r1", "r2", "r3", "r4"])
    m.mark_again_done("r1")
    assert "r1" in m._agree_done, "发起者应计入已完成集合"
    assert len(m._agree_done) == 1


def test_baoting_n_includes_dealer():
    """③ 报听检查阶段 n/n 含庄家（庄家上报身份即完成）。"""
    m = _mk(["r1", "r2", "r3", "r4"])
    m._baoting_check_pending = True
    m._baoting_has = True
    m._baoting_dealer = "r1"
    m.report_baoting_state("r2", False, False)
    m.report_baoting_state("r3", False, False)
    _c, _t, _p = m.baoting_summary()
    assert (_c, _t) == (3, 4), "庄家+2 闲家 = 3/4，实际 %s" % ((_c, _t),)
    assert m.baoting_all_done() is False
    m.report_baoting_state("r4", True, True)
    assert m.baoting_all_done() is True, "4/4 应全员完成"
    assert m._baoting_check_pending is False, "收齐后应结束报听检查阶段"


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
