# -*- coding: utf-8 -*-
"""幺地人结算决策 handler 回归测试（步骤 3d，纯逻辑不需要设备）。

覆盖 xmind 主基调 + 用户 11-20 的结算规则：
  ① 小局：有【准备开始】→ next（各点各的）
  ② 小局：有【进入结算】+ 本机是执行者 → jiesuan
  ③ 小局：有【进入结算】+ 非执行者 → wait（等【同意】）
  ④ 大局：执行者 → again（点【再来一局】）
  ⑤ 大局：其他 → wait（等房间创建）
  ⑥ 【准备开始】优先于【进入结算】

运行：python robot/tests/test_ydr_settle.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.projects import get_handler, handler_implements  # noqa: E402
from robot.projects.base import HandlerContext  # noqa: E402


class _FakeLoop(object):
    robot = None
    scheduler = None
    poco_game = None
    kb = None
    _use_poco = True


def _decide(has_next, has_jiesuan, is_actor):
    h = get_handler("yaodiren")
    return h.decide_settle(HandlerContext(_FakeLoop()),
                           has_next, has_jiesuan, is_actor)


def test_implements_decide_settle():
    """handler 实现了 decide_settle。"""
    h = get_handler("yaodiren")
    assert handler_implements(h, "decide_settle"), "应实现 decide_settle"


def test_next_takes_priority():
    """有【准备开始】→ next（即使同时有【进入结算】）。"""
    act, why = _decide(True, True, False)
    assert act == "next", "【准备开始】应优先，实际 %s（%s）" % (act, why)


def test_actor_clicks_jiesuan():
    """有【进入结算】+ 执行者 → jiesuan。"""
    act, why = _decide(False, True, True)
    assert act == "jiesuan", "执行者应点【进入结算】，实际 %s（%s）" % (act, why)


def test_non_actor_waits():
    """有【进入结算】+ 非执行者 → wait。"""
    act, why = _decide(False, True, False)
    assert act == "wait", "非执行者应等待，实际 %s（%s）" % (act, why)


def test_actor_clicks_again():
    """大局结算执行者 → again（点【再来一局】）。"""
    act, why = _decide(False, False, True)
    assert act == "again", "执行者应点【再来一局】，实际 %s（%s）" % (act, why)


def test_others_wait_room():
    """大局结算其他机器人 → wait（等房间创建）。"""
    act, why = _decide(False, False, False)
    assert act == "wait", "其他应等待房间，实际 %s（%s）" % (act, why)


def main():
    tests = [
        test_implements_decide_settle,
        test_next_takes_priority,
        test_actor_clicks_jiesuan,
        test_non_actor_waits,
        test_actor_clicks_again,
        test_others_wait_room,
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
