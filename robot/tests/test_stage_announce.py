# -*- coding: utf-8 -*-
"""阶段播报/推进/回退机制回归测试（用户 12-03 流程图）。

流程要求：
  · 调查员播报阶段 → 通知所有机器人检查状态
  · 机器人上报"动作完成" / "未检查到"
  · 全员完成 → 推进下一阶段；任一未检查到 → 回退上一阶段

运行：python robot/tests/test_stage_announce.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.manager import RobotManager  # noqa: E402


def _mgr(n=2):
    m = RobotManager.__new__(RobotManager)
    # 最小初始化：只初始化本测试用到的字段
    import threading, time
    m._notify_cv = threading.Condition()
    m._notify_gen = 0
    m._notify_seen = {}
    m._notify_cv_lock = None
    m._exec = ["r%d" % i for i in range(1, n + 1)]
    m._robots = {}
    m._pre_phase = ""
    m._pre_phase_stack = []
    m._phase_started_ts = 0.0
    m._not_found_reports = {}
    m._stage_done_reports = {}
    m._stage_announcement = None
    m._ready_state = {rid: False for rid in m._exec}
    m._ready_done = set()
    m._last_notify_ts = 0.0
    return m


def test_announce_and_read():
    """播报后能读到阶段名和时间戳。"""
    m = _mgr()
    assert m.stage_announcement() == ("", 0.0), "初始无播报"
    m.announce_stage("exchange", "测试")
    ph, ts = m.stage_announcement()
    assert ph == "exchange", "播报阶段应为 exchange，实际 %s" % ph
    assert ts > 0, "应有时间戳"


def test_report_done_and_all_done():
    """上报动作完成 → 全员完成判定。"""
    m = _mgr(2)
    m.push_pre_phase("dingque")
    assert not m.stage_all_done(), "无人上报时不应全员完成"
    m.report_stage_action_done("r1", "dingque")
    assert m.stage_done_count("dingque") == 1
    assert not m.stage_all_done(), "只 1 台时不应全员完成"
    m.report_stage_action_done("r2", "dingque")
    assert m.stage_all_done(), "2/2 上报后应全员完成"


def test_advance_clears_done():
    """推进到新阶段后，旧阶段的上报被清（新阶段重新计）。"""
    m = _mgr(2)
    m.push_pre_phase("dingque")
    m.report_stage_action_done("r1", "dingque")
    m.report_stage_action_done("r2", "dingque")
    ok = m.advance_stage_if_done("", "测试推进")
    # 推进本身返回 True（dingque 是最后一个，next 传空即结束前置）
    assert ok is True
    # done 上报应被 push_pre_phase 清掉
    assert m.stage_done_count("dingque") == 0, \
        "推进后旧阶段上报应清空，实际 %d" % m.stage_done_count("dingque")


def test_rollback_clears_done():
    """回退后清当前阶段的完成上报（机器人要重新检查）。"""
    m = _mgr(2)
    m.push_pre_phase("ready")
    m.push_pre_phase("exchange")
    m.report_stage_action_done("r1", "exchange")
    m.report_stage_action_done("r2", "exchange")
    prev = m.rollback_pre_phase("测试回退")
    assert prev == "ready", "应回退到 ready，实际 %s" % prev
    assert m.pre_phase() == "ready"
    assert m.stage_done_count("exchange") == 0, \
        "回退后 exchange 上报应清空"
    assert m.stage_done_count("ready") == 0, \
        "回退后 ready 也要重新检查"


def test_not_found_triggers_rollback():
    """未检查到上报 → 回退（回退阈值已收紧为「多数台」）。"""
    m = _mgr(3)
    m.push_pre_phase("dingque")
    assert not m.should_rollback_by_reports()
    # 回退收紧为「多数台未检查到」（用户 12-24 实测阶段抖动）
    m.report_not_found("r2", "dingque")
    assert not m.should_rollback_by_reports(), (
        "3 人局仅 1 台未检查到不应回退（防阶段抖动）")
    m.report_not_found("r1", "dingque")
    assert m.should_rollback_by_reports(), (
        "多数台（2/3）未检查到才回退")


def main():
    tests = [
        test_announce_and_read,
        test_report_done_and_all_done,
        test_advance_clears_done,
        test_rollback_clears_done,
        test_not_found_triggers_rollback,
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
