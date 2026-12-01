# -*- coding: utf-8 -*-
"""幺地人统计 handler 回归测试（步骤 3c，纯逻辑不需要设备）。

覆盖：
  ① handler 实现了统计三方法（get_recorder / record_hand / finish_report）
  ② 无记录器时 get_recorder 返回 None（不抛异常）
  ③ record_hand 无记录器 → (False, 0)
  ④ finish_report 无记录器 → None
  ⑤ 有记录器时 record_hand 正确转发并返回 (True, round_no)

运行：python robot/tests/test_ydr_stats.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.projects import get_handler, handler_implements  # noqa: E402
from robot.projects.base import HandlerContext  # noqa: E402


class _FakeRecorder(object):
    def __init__(self):
        self.round_no = 3
        self.calls = []
        self.finished = False

    def record_hand(self, rid, hand, stat):
        self.calls.append((rid, len(hand)))
        return True

    def finish(self):
        self.finished = True


class _FakeRobot(object):
    id = "r1"


class _FakeLoop(object):
    robot = _FakeRobot()
    scheduler = None
    poco_game = None
    kb = None
    _use_poco = True
    manager = None
    emulator_manager = None


def test_handler_implements_stats():
    """handler 实现了统计三方法。"""
    h = get_handler("yaodiren")
    assert h is not None, "幺地人 handler 应已注册"
    assert handler_implements(h, "get_recorder"), "应实现 get_recorder"
    assert handler_implements(h, "record_hand"), "应实现 record_hand"
    assert handler_implements(h, "finish_report"), "应实现 finish_report"


def test_get_recorder_none_without_owner():
    """没有记录器时返回 None（不抛异常）。"""
    h = get_handler("yaodiren")
    ctx = HandlerContext(_FakeLoop())
    assert h.get_recorder(ctx) is None, "无记录器应返回 None"


def test_record_hand_without_recorder():
    """无记录器 → (False, 0)。"""
    h = get_handler("yaodiren")
    ctx = HandlerContext(_FakeLoop())
    got = h.record_hand(ctx, ["1", "2"], {"mao": 5})
    assert got == (False, 0), "无记录器应返回 (False, 0)，实际 %s" % (got,)


def test_finish_report_without_recorder():
    """无记录器 → None。"""
    h = get_handler("yaodiren")
    ctx = HandlerContext(_FakeLoop())
    assert h.finish_report(ctx) is None, "无记录器应返回 None"


def test_record_hand_forwards():
    """有记录器 → 正确转发并返回 (True, round_no)。"""
    from robot import manager as _mgr
    class _Mgr(object):
        pass
    mgr = _Mgr()
    mgr.ydr_recorder = _FakeRecorder()
    old = getattr(_mgr, "_LAST_MANAGER", None)
    _mgr._LAST_MANAGER = mgr
    try:
        h = get_handler("yaodiren")
        ctx = HandlerContext(_FakeLoop())
        got = h.record_hand(ctx, ["1", "2", "3"], {"mao": 7})
        assert got == (True, 3), "应返回 (True, 3)，实际 %s" % (got,)
        assert mgr.ydr_recorder.calls == [("r1", 3)], \
            "应转发 (rid, len(hand))，实际 %s" % mgr.ydr_recorder.calls
    finally:
        _mgr._LAST_MANAGER = old


def test_handle_phase_migrated():
    """幺地人流程主体（handle_phase）已迁到 projects/（步骤 3e）。"""
    h = get_handler("yaodiren")
    assert handler_implements(h, "handle_phase"),         "幺地人应实现 handle_phase（流程主体）"


def test_handle_phase_all_branches_safe():
    """handle_phase 六个阶段分支都能进入且不抛异常。"""
    h = get_handler("yaodiren")

    class _Poco(object):
        def ydr_qi_state(self, r):
            return {"present": False}

        def ydr_tou_state(self, r):
            return {"present": False}

        def ydr_operate_buttons(self, r):
            return {}

        def ydr_hand_cards(self, r):
            return []

        def ydr_meldzone_cards(self, r):
            return []

        def ydr_playcard_tex(self, r):
            return None

        def ydr_chowview_eaten(self, r):
            return None

        def ydr_fan_exhausted(self, r):
            return None

        def ydr_settle_click(self, k, r):
            return None

        def ydr_guo_center(self, r):
            return None

    class _Loop(object):
        robot = None
        scheduler = None
        poco_game = _Poco()
        kb = None
        _use_poco = True
        confirm_mode = False

        def _emit_log(self, *a, **k):
            pass

        def _emit_log_throttled(self, *a, **k):
            pass

        def _ydr_is_zhuang(self, r=None):
            return False

        def _ydr_can_qi(self, r, p):
            return (False, "x")

        def _ydr_can_tou(self, r, p):
            return (False, "x")

        def _ydr_click(self, c, l):
            return False

    ctx = HandlerContext(_Loop())
    for ph in ("qi", "tou", "operate", "settle_over", "settle_all", "play"):
        h.handle_phase(ctx, ph, {}, ctx.poco_game, None, False)


def main():
    tests = [
        test_handler_implements_stats,
        test_get_recorder_none_without_owner,
        test_record_hand_without_recorder,
        test_finish_report_without_recorder,
        test_record_hand_forwards,
        test_handle_phase_migrated,
        test_handle_phase_all_branches_safe,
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
