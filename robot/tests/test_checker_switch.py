# -*- coding: utf-8 -*-
"""调查员切回模拟器：应恢复为对战机器人（回归测试）。

用户实测问题（12-01）：
    某个机器人切换为调查员后，再切换回模拟器，启动后**未参与对局**。

根因：
    set_checker() 把机器人移出 _exec 并放进 _standby；
    取消调查员身份时只清了 robot.is_checker_only，
    **没有移回 _exec** → 启动时它仍在待命区 → 不参与对局。

运行：python robot/tests/test_checker_switch.py
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.manager import RobotManager  # noqa: E402


class _FakeRobot(object):
    def __init__(self, rid, idxs=None):
        self.id = rid
        self.name = rid
        self.emulator_indexes = list(idxs or [])
        self.is_checker_only = False


class _FakeInst(object):
    def __init__(self, idx):
        self.index = idx
        self.connected = True


class _FakeEM(object):
    def __init__(self, idxs):
        self.instances = {i: _FakeInst(i) for i in idxs}


def _mk_manager(n=3, emulators=(11, 14, 15)):
    m = RobotManager.__new__(RobotManager)
    m._turn_lock = threading.Condition()
    m._notify_cv = threading.Condition()
    m._exec = ["r%d" % (i + 1) for i in range(n)]
    m._standby = []
    m._robots = {}
    for i, rid in enumerate(m._exec):
        idx = emulators[i] if i < len(emulators) else None
        m._robots[rid] = _FakeRobot(rid, [idx] if idx else [])
    m._emulator_owner = {}
    m._checker = None
    m._checker_only = ""
    m._screen_reports = {}
    m._notify_gen = 0
    m._turn_queue = list(m._exec)
    m._turn_owner = None
    m._play_order = []
    m._default_play_order = []
    m._mj_roles = {}
    m._ask_circle_seen = set()
    m._ask_round = 0
    m._ask_round_seen = set()
    m.emulator_manager = _FakeEM(emulators)
    return m


def test_set_checker_moves_out_of_exec():
    """指定调查员 → 移出执行区，进入待命区。"""
    m = _mk_manager()
    m.set_checker("r3")
    assert "r3" not in m._exec, "调查员应移出执行区"
    assert "r3" in m._standby, "调查员应进待命区"
    assert m.is_checker_only("r3")


def test_cancel_checker_and_rebind_restores_exec():
    """取消调查员 + 重新绑定模拟器 → 应回到执行区（用户实测问题）。"""
    m = _mk_manager()
    # ① 切换为调查员
    m.set_checker("r3")
    r3 = m._robots["r3"]
    r3.emulator_indexes = []
    r3.is_checker_only = True
    assert "r3" not in m._exec

    # ② 切回模拟器：清身份 + 重新绑定
    r3.is_checker_only = False
    m.set_checker("")
    ok = m.set_robot_emulators("r3", [15])
    assert ok, "重新绑定模拟器应成功"

    # ③ **关键断言**：移回执行区
    moved = m.move_to_exec("r3")
    assert moved, "原调查员绑定设备后应能移回执行区"
    assert "r3" in m._exec, "应回到执行区参与对局"
    assert "r3" not in m._standby, "不应留在待命区"


def test_move_to_exec_requires_binding():
    """未绑定设备 → move_to_exec 拒绝（防止"全体"判定凑不齐）。"""
    m = _mk_manager()
    m._robots["r3"].emulator_indexes = []
    assert not m.move_to_exec("r3"), "未绑定设备不应进执行区"


def test_move_to_exec_rejects_unknown_device():
    """绑定了不存在的设备 → move_to_exec 拒绝。"""
    m = _mk_manager()
    m._robots["r3"].emulator_indexes = [99]      # 99 不在 instances
    assert not m.move_to_exec("r3"), "设备不存在不应进执行区"


def test_checker_still_excluded_while_active():
    """调查员身份生效期间仍在待命区（不能误入执行区）。"""
    m = _mk_manager()
    m.set_checker("r3")
    assert m.is_checker_only("r3")
    assert "r3" not in m._exec, "调查员生效期间不应在执行区"
    # 此时即便绑定设备也不该自动回执行区（由 UI 显式 move_to_exec）


def main():
    tests = [
        test_set_checker_moves_out_of_exec,
        test_cancel_checker_and_rebind_restores_exec,
        test_move_to_exec_requires_binding,
        test_move_to_exec_rejects_unknown_device,
        test_checker_still_excluded_while_active,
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
