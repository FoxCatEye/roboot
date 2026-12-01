# -*- coding: utf-8 -*-
"""麻将默认问询顺序回归测试（纯逻辑，不需要设备）。

覆盖用户 12-01 确认的规则：
  ① 4 人：庄 → 庄家下家 → 庄家对家 → 庄家上家
  ② 3 人：庄 → 庄家下家 → 庄家上家
  ③ 2 人：庄 → 庄家对家
  ④ 身份上报未收齐 → 不设默认顺序
  ⑤ 新大局 → 清空身份与默认顺序（重新判断庄家）
  ⑥ 实际出牌顺序**不覆盖**默认顺序（大局内默认优先）
  ⑦ 碰杠胡打断 → 临时插队到队首

运行：python robot/tests/test_mj_order.py
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.manager import RobotManager  # noqa: E402


def _mk_manager(exec_ids):
    """造一个最小可用的 RobotManager（只填用到的字段）。"""
    m = RobotManager.__new__(RobotManager)
    m._turn_lock = threading.Condition()
    m._notify_cv = threading.Condition()
    m._exec = list(exec_ids)
    m._standby = []
    m._robots = {}
    m._play_order = []
    m._default_play_order = []
    m._mj_roles = {}
    m._screen_reports = {}
    m._ask_circle_seen = set()
    m._ask_round = 0
    m._ask_round_seen = set()
    m._notify_gen = 0
    m._turn_queue = list(exec_ids)
    m._turn_owner = None
    m._checker = None
    m._checker_only = ""
    m._global_phase = ""
    m._global_phase_by = ""
    m._global_ask_robot = ""
    return m


def test_four_players_order():
    """4 人：庄 → 下 → 对 → 上。"""
    m = _mk_manager(["r1", "r2", "r3", "r4"])
    m.report_mj_role("r1", "dealer")
    m.report_mj_role("r2", "down")
    m.report_mj_role("r3", "up")
    ok = m.report_mj_role("r4", "up2")
    assert ok, "收齐 4 个身份后应成功设置默认顺序"
    assert m._default_play_order == ["r1", "r2", "r3", "r4"], \
        "4 人顺序应为 [庄,下,对,上]，实际 %s" % m._default_play_order


def test_three_players_order():
    """3 人：庄 → 下 → 上（无对家）。"""
    m = _mk_manager(["r1", "r2", "r3"])
    m.report_mj_role("r1", "dealer")
    m.report_mj_role("r2", "down")
    ok = m.report_mj_role("r3", "up2")
    assert ok, "收齐 3 个身份后应成功设置默认顺序"
    assert m._default_play_order == ["r1", "r2", "r3"], \
        "3 人顺序应为 [庄,下,上]，实际 %s" % m._default_play_order


def test_two_players_order():
    """2 人：庄 → 对。"""
    m = _mk_manager(["r1", "r2"])
    m.report_mj_role("r1", "dealer")
    ok = m.report_mj_role("r2", "up")
    assert ok, "收齐 2 个身份后应成功设置默认顺序"
    assert m._default_play_order == ["r1", "r2"], \
        "2 人顺序应为 [庄,对]，实际 %s" % m._default_play_order


def test_not_all_reported_no_order():
    """身份未收齐 → 不设默认顺序。"""
    m = _mk_manager(["r1", "r2", "r3"])
    m.report_mj_role("r1", "dealer")
    m.report_mj_role("r2", "down")
    assert not m._default_play_order, \
        "身份未收齐不应设置默认顺序（实际 %s）" % m._default_play_order


def test_new_game_clears_roles():
    """新大局 → 清空身份与默认顺序（重新判断庄家）。"""
    m = _mk_manager(["r1", "r2"])
    m.report_mj_role("r1", "dealer")
    m.report_mj_role("r2", "up")
    assert m._default_play_order, "应已设置默认顺序"
    m.clear_mj_roles()
    m.clear_default_play_order()
    assert not m._mj_roles, "新大局应清空身份上报"
    assert not m._default_play_order, "新大局应清空默认顺序"


def test_actual_play_does_not_override():
    """实际出牌顺序**不覆盖**默认顺序（大局内默认优先）。"""
    m = _mk_manager(["r1", "r2", "r3"])
    for rid, role in (("r1", "dealer"), ("r2", "down"), ("r3", "up2")):
        m.report_mj_role(rid, role)
    _default = list(m._default_play_order)
    m.record_play_order("r2")
    assert m._turn_queue == _default, \
        "实际出牌后队列应保持默认顺序（实际 %s）" % m._turn_queue


def test_meld_interrupt_inserts_front():
    """碰杠胡打断 → 临时插队到队首。"""
    m = _mk_manager(["r1", "r2", "r3"])
    for rid, role in (("r1", "dealer"), ("r2", "down"), ("r3", "up2")):
        m.report_mj_role(rid, role)
    m.record_meld_interrupt("r3")
    assert m._turn_queue[0] == "r3", \
        "打断后应从 r3 开始（实际 %s）" % m._turn_queue


def test_ask_circle_complete():
    """一圈判定：除出牌者外都问询过 → 转完。"""
    m = _mk_manager(["r1", "r2", "r3"])
    m._play_order = ["r1"]                 # r1 是上次出牌者
    assert not m.ask_circle_complete(excluder="r1"), "初始不该算转完"
    m.note_ask_turn("r2")
    assert not m.ask_circle_complete(excluder="r1"), "r3 还没问询"
    m.note_ask_turn("r3")
    assert m.ask_circle_complete(excluder="r1"), "r2/r3 都问询过 → 转完"


def main():
    tests = [
        test_four_players_order,
        test_three_players_order,
        test_two_players_order,
        test_not_all_reported_no_order,
        test_new_game_clears_roles,
        test_actual_play_does_not_override,
        test_meld_interrupt_inserts_front,
        test_ask_circle_complete,
    ]
    failed = 0
    for t in tests:
        try:
            t()
            print("  [PASS] %s" % t.__name__)
        except AssertionError as e:
            failed += 1
            print("  [FAIL] %s: %s" % (t.__name__, e))
    print("=" * 40)
    print("通过 %d / 失败 %d / 总数 %d"
          % (len(tests) - failed, failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
