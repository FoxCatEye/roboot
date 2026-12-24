# -*- coding: utf-8 -*-
"""问询顺序回归测试（用户 12-23：庄对的下家必须是庄上）。

4 人：庄→庄下→庄对→庄上→庄
3 人：庄→庄下→庄上→庄
2 人：庄→庄对→庄
碰/杠/胡打断后只临时把打断者提到队首，其余保持身份顺序，
`_default_play_order` 不允许被 `_play_order` 的循环节重排冲掉。

运行：python robot/tests/test_ask_order.py
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.manager import RobotManager  # noqa: E402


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
    m._play_order = []
    m._default_play_order = []
    m._turn_queue = list(rids)
    m._turn_owner = None
    m._ask_circle_seen = set()
    m._hu_done_ids = set()
    m._last_activity_ts = 0.0
    return m


def test_four_player_next_of_duizhuang():
    """4 人：庄 r4 → 庄下 r2 → 庄对 r1 → 庄上 r3 → 庄 r4。
    庄对 r1 的下家必须是庄上 r3（不是庄下 r2）。"""
    m = _mk(["r1", "r2", "r3", "r4"])
    assert m.set_default_play_order(
        {"r4": "dealer", "r2": "down", "r1": "up", "r3": "up2"})
    assert m._default_play_order == ["r4", "r2", "r1", "r3"]
    assert m.next_player_by_role("r1") == "r3", \
        "庄对 r1 的下家应是庄上 r3，实际 %s" % m.next_player_by_role("r1")
    assert m.next_player_by_role("r3") == "r4"
    assert m.next_player_by_role("r4") == "r2"


def test_interrupt_does_not_break_role_order():
    """碰/杠打断：只把打断者提到队首，不能把默认身份顺序冲掉。"""
    m = _mk(["r1", "r2", "r3", "r4"])
    assert m.set_default_play_order(
        {"r4": "dealer", "r2": "down", "r1": "up", "r3": "up2"})
    # 模拟若干次出牌 + 碰打断
    m.record_play_order("r4")
    m.record_play_order("r2")
    m.record_meld_interrupt("r1")          # 庄对碰
    assert m._turn_queue[0] == "r1", "打断者应到队首"
    assert m._default_play_order == ["r4", "r2", "r1", "r3"], \
        "默认顺序不能被循环节分析冲掉，实际 %s" % m._default_play_order
    # 身份顺序的下家仍应是庄上 r3
    assert m.next_player_by_role("r1") == "r3"
    # 从 r3 出牌后，下家应回庄 r4
    m.record_play_order("r3")
    assert m.next_player_by_role("r3") == "r4"


def test_three_and_two_player_order():
    """3 人：庄→下→上；2 人：庄→对。"""
    m3 = _mk(["r1", "r2", "r3"])
    assert m3.set_default_play_order(
        {"r1": "dealer", "r2": "down", "r3": "up2"})
    assert m3._default_play_order == ["r1", "r2", "r3"]
    assert m3.next_player_by_role("r2") == "r3"
    assert m3.next_player_by_role("r3") == "r1"

    m2 = _mk(["r1", "r2"])
    assert m2.set_default_play_order({"r1": "dealer", "r2": "up"})
    assert m2._default_play_order == ["r1", "r2"]
    assert m2.next_player_by_role("r2") == "r1"


def test_hu_player_removed_from_order():
    """用户 12-24：谁胡牌直接从顺序里去掉。

    4 人 庄 r4 → 庄下 r2 → 庄对 r1 → 庄上 r3；
    庄下 r2 胡牌后变成 庄 r4 → 庄对 r1 → 庄上 r3 → 庄 r4。
    """
    m = _mk(["r1", "r2", "r3", "r4"])
    assert m.set_default_play_order(
        {"r4": "dealer", "r2": "down", "r1": "up", "r3": "up2"})
    m.mark_hu_done("r2")            # 庄下胡牌
    assert m.active_play_order() == ["r4", "r1", "r3"],         "顺序应剔除已胡的 r2，实际 %s" % m.active_play_order()
    assert m.next_player_by_role("r4") == "r1",         "庄 r4 的下家应是庄对 r1（跳过已胡的庄下）"
    assert m.next_player_by_role("r1") == "r3"
    assert m.next_player_by_role("r3") == "r4"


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
