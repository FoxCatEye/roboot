# -*- coding: utf-8 -*-
"""准备阶段状态机回归测试（纯逻辑，不需要设备）。

覆盖用户 12-21 规则：
  · 准备阶段 = 小局结算点【继续游戏】 / 再来一局点【准备】
    → `restart_phase=="continue"` 或 `pre_phase=="ready"`
  · 换三张（exchange）/ playing / 大局结算（settle/again/agree）
    **不是**准备阶段，不再判断准备状态
  · 两种"已准备"必须走同一条上报路径（mark_ready + report_stage_action_done），
    否则调查员的 `stage_all_done("ready")` 永远凑不齐
  · 进入新一轮准备阶段要重新统计（旧状态不残留）
  · 统计口径用 `_participants()`（有设备且非调查员），不是 `_exec`

运行：python robot/tests/test_ready_phase.py
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.manager import RobotManager, PHASE_CONTINUE, PHASE_SETTLE  # noqa


class _FakeRobot(object):
    def __init__(self, rid, emu, checker=False):
        self.id = rid
        self.emulator_indexes = list(emu)
        self.is_checker_only = checker


def _mk_manager(exec_ids, participants=None):
    """造一个最小可用的 RobotManager（只填准备阶段用到的字段）。"""
    m = RobotManager.__new__(RobotManager)
    m._turn_lock = threading.Condition()
    m._notify_cv = threading.Condition()
    m._exec = list(exec_ids)
    m._standby = []
    m._ready_state = {}
    m._ready_done = set()
    m._stage_done_reports = {}
    m._pre_phase = ""
    m._pre_phase_stack = []
    m._restart_mode = False
    m._restart_phase = ""
    m._notify_gen = 0
    m._notify_seen = {}
    m._big_settle_n = 0
    # 参与者：默认等于 exec，除非显式给出
    _parts = participants if participants is not None else list(exec_ids)
    m._robots = {}
    for rid in _parts:
        m._robots[rid] = _FakeRobot(rid, [-1])
    return m


def test_in_ready_phase_continue():
    """小局结算（restart continue）属于准备阶段。"""
    m = _mk_manager(["r1", "r2"])
    m._restart_mode = True
    m._restart_phase = PHASE_CONTINUE
    assert m.in_ready_phase() is True


def test_in_ready_phase_prepare():
    """点【准备】（pre_phase=ready）属于准备阶段。"""
    m = _mk_manager(["r1", "r2"])
    m._pre_phase = "ready"
    assert m.in_ready_phase() is True


def test_not_ready_in_exchange_playing_settle():
    """换三张 / playing / 大局结算都不是准备阶段。"""
    m = _mk_manager(["r1", "r2"])
    m._pre_phase = "exchange"
    assert m.in_ready_phase() is False, "换三张阶段不该再判断准备"
    m._pre_phase = ""
    assert m.in_ready_phase() is False, "playing（pre_phase 为空）不是准备阶段"
    m._restart_mode = True
    m._restart_phase = PHASE_SETTLE
    m._pre_phase = "ready"
    assert m.in_ready_phase() is False, "大局结算阶段不是准备阶段"


def test_both_paths_must_report_stage_action():
    """只 mark_ready 不算完成；两种路径都要上报阶段动作才算齐。"""
    m = _mk_manager(["r1", "r2"])
    m._pre_phase = "ready"
    # r1 走「继续游戏」旧路径：只 mark_ready（不上报阶段动作）
    m.mark_ready("r1")
    assert m.ready_count() == 1
    assert m.stage_all_done("ready") is False, \
        "只 mark_ready 不算阶段完成（这正是历史死锁根因）"
    # r2 走统一上报：mark_ready + report_stage_action_done
    m.mark_ready("r2")
    m.report_stage_action_done("r2", "ready")
    assert m.stage_all_done("ready") is False, "r1 还没上报阶段动作"
    m.report_stage_action_done("r1", "ready")
    assert m.stage_all_done("ready") is True


def test_enter_ready_resets_previous_round():
    """进入新一轮准备阶段 → 重新统计（旧状态不残留）。"""
    m = _mk_manager(["r1", "r2", "r3", "r4"])
    m._pre_phase = "exchange"
    m.mark_ready("r1")
    m.mark_ready("r2")
    m.report_stage_action_done("r1", "ready")
    assert m.ready_count() == 2
    m.enter_ready_phase()
    assert m.ready_count() == 0, "新一轮必须从 0 开始统计"
    assert m.in_ready_phase() is True
    assert m.stage_all_done("ready") is False, "阶段动作上报也要清空"


def test_ready_total_uses_participants_not_exec():
    """统计口径用 _participants()：_exec 漏算时也不能少算人数。"""
    m = _mk_manager(["r1"], participants=["r1", "r2", "r3", "r4"])
    assert m.ready_total() == 4, \
        "应等于参与对局人数 4，实际 %d" % m.ready_total()
    m.mark_ready("r1")
    _c, _t, _p = m.ready_summary()
    assert (_c, _t, _p) == (1, 4, 3), "汇总应为 (1,4,3)，实际 %s" % (
        (_c, _t, _p),)


def test_advance_to_exchange_stops_ready_judgement():
    """推进到换三张后：不再处于准备阶段、准备统计被清空。"""
    m = _mk_manager(["r1", "r2"])
    m._pre_phase = "ready"
    m.mark_ready("r1")
    m.mark_ready("r2")
    m.report_stage_action_done("r1", "ready")
    m.report_stage_action_done("r2", "ready")
    assert m.advance_stage_if_done("exchange", "全员完成") is True, \
        "全员已上报阶段动作 → 应能推进到 exchange"
    assert m.pre_phase() == "exchange"
    assert m.in_ready_phase() is False, "换三张开始后不再判断准备状态"
    m.reset_ready_state("准备阶段结束，进入换三张阶段")
    assert m.ready_count() == 0


def test_big_settle_counter():
    """大局计数用于 10 大局验收。"""
    m = _mk_manager(["r1", "r2"])
    assert m.big_settle_count() == 0
    assert m.note_big_settle() == 1
    assert m.note_big_settle() == 2
    assert m.big_settle_count() == 2


def test_phase_prompt_after_first_report():
    """用户 12-23：第一个上报满 5 秒后，向仍未上报的玩家催报。"""
    m = _mk_manager(["r1", "r2", "r3", "r4"])
    m._pre_phase = "ready"
    # 还没有任何上报 → 不催
    assert m.phase_prompt_targets("ready", wait=0.0) == []
    m.mark_ready("r1")
    m.report_stage_action_done("r1", "ready")
    # 第一个上报后，wait=0 → 立即能算出未上报的 3 台
    _tg = m.phase_prompt_targets("ready", wait=0.0)
    assert _tg == ["r2", "r3", "r4"], "应催未上报的 3 台，实际 %s" % (_tg,)
    # 默认 wait=5s → 刚上报时还不催
    assert m.phase_prompt_targets("ready") == [], "5 秒内不该催"
    # 催过之后不再重复催同一台
    m.note_phase_prompt("ready", "r4")
    assert "r4" not in m.phase_prompt_targets("ready", wait=0.0)
    # 被催的那台能取到「当前阶段」
    assert m.take_phase_prompt("r4") == "ready"
    assert m.take_phase_prompt("r4") == "", "取过一次就清空"


def test_phase_prompt_reset_new_round():
    """进入新一轮准备阶段 → 催报状态重置，可重新催。"""
    m = _mk_manager(["r1", "r2"])
    m._pre_phase = "ready"
    m.mark_ready("r1")
    m.note_phase_prompt("ready", "r2")
    assert m.phase_prompt_targets("ready", wait=0.0) == []
    m.enter_ready_phase()
    m.mark_ready("r1")
    _tg = m.phase_prompt_targets("ready", wait=0.0)
    assert _tg == ["r2"], "新一轮应能重新催 r2，实际 %s" % (_tg,)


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
