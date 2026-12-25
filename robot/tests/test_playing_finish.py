# -*- coding: utf-8 -*-
"""playing 阶段结束判定回归测试（纯逻辑，不需要设备）。

覆盖用户 12-21 给的规则：
  ① **胡牌人数 = 参与对局人数 − 1** → playing 阶段结束，进入结算阶段
     （胡牌人数 3、对局人数 4 → 胡到 3 家即结束；对局 2 人 → 胡 1 家即结束）
  ② **未胡牌玩家均被问询、但都无操作、无【请出牌】** → 牌堆摸完
     → playing 阶段结束，进入结算阶段

运行：python robot/tests/test_playing_finish.py
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.manager import RobotManager  # noqa: E402


def _mk_manager(exec_ids):
    """造一个最小可用的 RobotManager（只填 playing 判定用到的字段）。"""
    m = RobotManager.__new__(RobotManager)
    m._turn_lock = threading.Condition()
    m._notify_cv = threading.Condition()
    m._exec = list(exec_ids)
    m._hu_players = set()
    m._no_action_asked = set()
    m._no_action_asked_ts = {}
    m._deck_zero_seen = False
    m._deck_zero_ts = 0.0
    m._deck_zero_by = ""
    m._no_action_window = 20.0
    m._screen_reports = {}
    m._standby = []
    m._robots = {}
    m._ready_done = set()
    m._ready_state = {}
    return m


def test_four_players_three_hu_finishes():
    """① 4 人局胡到 3 家 → playing 结束。"""
    m = _mk_manager(["r1", "r2", "r3", "r4"])
    assert m.playing_finished() is False, "开局时不该结束"
    m.mark_hu("r1")
    assert m.playing_finished() is False, "胡 1 家不该结束"
    m.mark_hu("r2")
    assert m.playing_finished() is False, "胡 2 家不该结束"
    m.mark_hu("r3")
    assert m.playing_finished() is True, "胡 3 家 = 4-1 → 应结束"
    assert "胡牌 3 家" in m.playing_finished_reason()


def test_two_players_one_hu_finishes():
    """① 2 人局胡 1 家 → playing 结束（胡牌人数 = 参与人数 − 1）。"""
    m = _mk_manager(["r1", "r2"])
    m.mark_hu("r1")
    assert m.playing_finished() is True, "2 人局胡 1 家即结束"


def test_all_no_action_means_deck_exhausted():
    """② 未胡牌玩家均被问询且无操作无【请出牌】→ playing 结束。"""
    m = _mk_manager(["r1", "r2", "r3"])
    m.mark_asked_no_action("r1")
    assert m.playing_finished(deck_zero=True) is False, "只问询了 1 家不该结束"
    m.mark_asked_no_action("r2")
    assert m.playing_finished(deck_zero=True) is False, "还差 1 家"
    m.mark_asked_no_action("r3")
    assert m.playing_finished(deck_zero=True) is True, "全部无操作 → 牌堆摸完 → 结束"


def test_hu_counts_towards_both_rules():
    """胡牌家不算"未胡牌玩家"，规则②按剩余人数算。"""
    m = _mk_manager(["r1", "r2", "r3", "r4"])
    m.mark_hu("r1")
    m.mark_asked_no_action("r2")
    m.mark_asked_no_action("r3")
    assert m.playing_finished(deck_zero=True) is False, \
        "还剩 1 家未胡牌未问询完，不该结束"
    m.mark_asked_no_action("r4")
    assert m.playing_finished(deck_zero=True) is True, \
        "未胡牌的 3 家都已问询且无操作 → 结束"


def test_clear_tracking_resets():
    """新一局 → 清空统计。"""
    m = _mk_manager(["r1", "r2"])
    m.mark_hu("r1")
    assert m.playing_finished() is True
    m.clear_playing_tracking()
    assert m._hu_players == set()
    assert m._no_action_asked == set()
    assert m.playing_finished() is False, "清空后不该还是结束状态"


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
