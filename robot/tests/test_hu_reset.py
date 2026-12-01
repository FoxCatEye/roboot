# -*- coding: utf-8 -*-
"""重开局后「已胡」状态清理回归测试。

实测故障（15:57）：机器人1 胡牌后成为检查员，走 _step_check_screen 点
「继续游戏」，该路径不经过 _finish_continue → 从不调用
_clear_melds("…新一局开始…") → _hu_done 残留 True → step() 每轮命中
「已胡旁观」分支（无日志）→ 永远不参与新一局，全场卡死。

修复：RobotManager.mark_continue_done 全员点完（done=True）时，
统一清掉所有机器人 loop 上的 _hu_done 并 reset_hu_done()。

运行：python robot/tests/test_hu_reset.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.manager import RobotManager  # noqa: E402


class _FakeLoop:
    def __init__(self, hu_done=False, continue_done=False, reported=False,
                 melds=None):
        self._hu_done = hu_done
        self._continue_done = continue_done
        self._stage_reported_once = reported
        # 模拟副露记录（列表非空 = 有残留副露）
        self._melds = list(melds or [])
        self._cleared = 0  # _clear_melds 被调用次数

    def _clear_melds(self, reason=""):
        # 模拟 RobotLoop._clear_melds：清空副露记录
        self._melds = []
        self._cleared += 1


class _FakeRobot:
    def __init__(self, loop):
        self._loop = loop


def make_manager(exec_ids, loops):
    """构造最小可用 RobotManager：只填 _exec/_robots/_restart_remaining。"""
    m = RobotManager()
    m._exec = list(exec_ids)
    m._robots = {rid: _FakeRobot(lo) for rid, lo in zip(exec_ids, loops)}
    return m


def test_hu_done_cleared_on_all_continue_done():
    """全员点完「继续游戏」→ 所有机器人 _hu_done 必须清 False。"""
    loop1 = _FakeLoop(hu_done=True)     # 机器人1 是胡牌方（残留 True）
    loop2 = _FakeLoop(hu_done=False)
    m = make_manager(["robot_1", "robot_2"], [loop1, loop2])
    # 模拟 begin_restart 之后、机器人1 已 discard 的状态
    m._restart_mode = True
    m._restart_remaining = {"robot_2"}
    m.mark_hu_done("robot_1")           # 全局已胡记录也有残留
    assert m.hu_done_ids() == {"robot_1"}

    done = m.mark_continue_done("robot_2")   # 机器人2 最后点完
    assert done is True
    assert m._restart_mode is False
    assert loop1._hu_done is False, "胡牌方（检查员路径）的 _hu_done 必须被清"
    assert loop2._hu_done is False
    assert m.hu_done_ids() == set(), "全局已胡记录必须清空"
    print("  [PASS] 全员点完继续游戏 → 清所有 _hu_done + 全局已胡记录")


def test_stage_cleared_on_all_continue_done():
    """实测 18:55：全员点完后 _stage_name 与各 loop 的 _stage_reported_once
    必须清掉，否则机器人2 卡在「已上报本步完成，等待检查员通知」。"""
    loop1 = _FakeLoop()
    loop2 = _FakeLoop(reported=True, continue_done=True)
    m = make_manager(["robot_1", "robot_2"], [loop1, loop2])
    m._restart_mode = True
    m._restart_remaining = {"robot_2"}
    m.begin_stage("settle")
    m.report_stage_done("robot_2")
    assert m.stage_name() == "settle"

    done = m.mark_continue_done("robot_2")
    assert done is True
    assert m.stage_name() == "", "全员点完后等待阶段必须清空"
    assert m.stage_all_reported() is True, "expected 应为空（无残留等待）"
    assert loop2._stage_reported_once is False, "机器人2 上报标记必须清掉"
    assert loop1._stage_reported_once is False
    assert loop2._continue_done is False
    print("  [PASS] 全员点完继续游戏 → 清 stage + 所有 _stage_reported_once")


def test_hu_done_kept_when_not_all_done():
    """尚未全员点完（done=False）→ 不得提前清 _hu_done。"""
    loop1 = _FakeLoop(hu_done=True)
    loop2 = _FakeLoop(hu_done=False)
    m = make_manager(["robot_1", "robot_2"], [loop1, loop2])
    m._restart_mode = True
    m._restart_remaining = {"robot_1", "robot_2"}
    m.mark_hu_done("robot_1")

    done = m.mark_continue_done("robot_2")   # 还差 robot_1
    assert done is False
    assert m._restart_mode is True
    assert loop1._hu_done is True, "未全员完成时不得清 _hu_done"
    assert m.hu_done_ids() == {"robot_1"}
    print("  [PASS] 未全员完成 → 不清 _hu_done（语义保持）")


def test_melds_cleared_on_all_continue_done():
    """实测 23:06：全员点完「继续游戏」→ **所有**机器人的副露记录都要清空。

    背景：_clear_melds 只在「本机」点完且 done=True 时由 robot_main 调用；
    先点完的机器人 done=False 从不清空 -> _melds 残留上一局副露 -> 新局
    第 1 次杠被记成「第 2 个」，期望手牌算成 8 张（14-3x2）而非 11 张。
    """
    loop1 = _FakeLoop(melds=["残留副露_1"])   # 机器人1（最后点完，done=True）
    loop2 = _FakeLoop(melds=["残留副露_2"])   # 机器人2（先点完，done=False）
    m = make_manager(["robot_1", "robot_2"], [loop1, loop2])
    m._restart_mode = True
    m._restart_remaining = {"robot_2"}

    done = m.mark_continue_done("robot_2")   # 机器人2 最后点完
    assert done is True
    # 两个 loop 的副露记录都必须被清空（含"先点完"的机器人1）
    assert loop1._melds == [], "机器人1 残留副露必须被清空"
    assert loop2._melds == [], "机器人2 残留副露必须被清空"
    assert loop1._cleared >= 1
    assert loop2._cleared >= 1
    print("  [PASS] 全员点完继续游戏 → 清所有机器人副露记录")


def test_melds_kept_when_not_all_done():
    """尚未全员点完（done=False）→ 不得提前清副露记录。"""
    loop1 = _FakeLoop(melds=["残留副露_1"])
    loop2 = _FakeLoop(melds=[])
    m = make_manager(["robot_1", "robot_2"], [loop1, loop2])
    m._restart_mode = True
    m._restart_remaining = {"robot_1", "robot_2"}

    done = m.mark_continue_done("robot_2")   # 还差 robot_1
    assert done is False
    assert loop1._melds == ["残留副露_1"], "未全员完成时不得清副露"
    assert loop1._cleared == 0
    print("  [PASS] 未全员完成 → 不清副露记录（语义保持）")


def test_no_loop_attribute_tolerated():
    """机器人没有 _loop（未启动）→ 不得抛异常。"""
    m = RobotManager()
    m._exec = ["robot_1", "robot_2"]
    m._robots = {"robot_1": _FakeRobot(None), "robot_2": object()}
    m._restart_mode = True
    m._restart_remaining = {"robot_2"}
    done = m.mark_continue_done("robot_2")
    assert done is True
    print("  [PASS] _loop 缺失/为 None 时容错不抛")


def main():
    tests = [
        test_hu_done_cleared_on_all_continue_done,
        test_hu_done_kept_when_not_all_done,
        test_stage_cleared_on_all_continue_done,
        test_melds_cleared_on_all_continue_done,
        test_melds_kept_when_not_all_done,
        test_no_loop_attribute_tolerated,
    ]
    failed = 0
    for t in tests:
        try:
            t()
        except AssertionError as e:
            failed += 1
            print("  [FAIL] %s: %s" % (t.__name__, e))
    print("=" * 40)
    print("通过 %d / 失败 %d / 总数 %d" % (len(tests) - failed, failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
