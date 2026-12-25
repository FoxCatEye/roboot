# -*- coding: utf-8 -*-
"""playing 结束规则②「牌堆摸完」回归测试（用户 12-24）。

**问题**：规则②原来只要「未胡牌玩家都被问询过且无操作」就算牌堆摸完，
而定向问询下轮次没到本台时也会被记进 `_no_action_asked` → 正常对局被误判
进结算（实机 50 秒内 `playing 阶段结束` 出现 815 次）。

**修复**：规则②必须**牌堆真为 0** 才成立；无操作记录还要求在**同一圈**
（`_no_action_window`，默认 20 秒）内；参与人数口径改为 `_participants()`。

运行：python robot/tests/test_playing_finish_deck.py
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
    m._hu_players = set()
    m._no_action_asked = set()
    m._no_action_asked_ts = {}
    m._no_action_window = 20.0
    m._deck_zero_seen = False
    m._deck_zero_ts = 0.0
    m._deck_zero_by = ""
    m._screen_reports = {}
    return m


def test_rule2_requires_deck_zero():
    """① 牌堆 > 0 → 规则②不成立（这是误判的根源）。"""
    m = _mk(["r1", "r2"])
    m.mark_asked_no_action("r1")
    m.mark_asked_no_action("r2")
    assert m.playing_finished(deck_zero=False) is False, \
        "牌堆未摸完时不能按规则②结束"
    assert m.playing_finished(deck_zero=True) is True, \
        "牌堆为 0 且全员无操作 → 应结束"


def test_rule2_ignores_stale_asks():
    """② 无操作记录超出窗口 → 不算「同一圈」的结论。"""
    m = _mk(["r1", "r2"])
    m.mark_asked_no_action("r1")
    m.mark_asked_no_action("r2")
    for k in m._no_action_asked_ts:
        m._no_action_asked_ts[k] -= 60.0      # 60 秒前的旧记录
    assert m.playing_finished(deck_zero=True) is False, \
        "过期无操作记录不该判定规则②"


def test_rule1_uses_participants():
    """③ 参与人数口径用 `_participants()`（不含调查员/未绑定）。"""
    m = _mk(["r1", "r2"])
    m._exec = ["r1", "r2", "r5_checker"]      # 误把调查员算进执行区
    m._robots["r5_checker"] = _FakeRobot("r5_checker")
    m._robots["r5_checker"].is_checker_only = True
    m.mark_hu("r1")
    # 参与者只有 2 台 → 胡 1 家 = 2-1 → 结束
    assert m.playing_finished(deck_zero=False) is True, \
        "2 人局胡 1 家即结束（口径应按参与者算）"


def test_deck_zero_marked_by_robot():
    """④ `mark_deck_zero()` → `deck_zero_seen()` 为真。"""
    m = _mk(["r1", "r2"])
    assert m.deck_zero_seen() is False
    assert m.mark_deck_zero("r1") is True
    assert m.deck_zero_seen() is True
    assert m.deck_zero_seen(within=0.0) is True


def test_action_resets_no_action_window():
    """⑤ 中间有操作 → 无操作统计清零（重新计算）。"""
    m = _mk(["r1", "r2"])
    m.mark_asked_no_action("r1")
    m.mark_asked_no_action("r2")
    assert m.playing_finished(deck_zero=True) is True
    m.mark_activity("r2")
    assert m._no_action_asked == set()
    assert m._no_action_asked_ts == {}, "时间戳表也要清"
    assert m.playing_finished(deck_zero=True) is False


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
