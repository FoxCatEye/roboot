# -*- coding: utf-8 -*-
"""调度通知死锁回归测试。

实测故障：日志里
    17:31:13 [1] 等待出牌通知，暂不检查画面
    17:31:47 [1] 收到通知，开始检查画面     ← 中间 34 秒全场无动作
原因：两个机器人都把通知消费掉了，探测分支 `return self._step_probe()` 绕过
末尾 finally，谁都不再 notify，于是互相等死。

本测试锁死三条规则：
  1. `_wait_for_check()` 不能无限等 —— 等够 check_wait_timeout 就自己 notify 自愈
  2. 探测分支、重开局分支、抢轮次失败，都必须补发通知
  3. `_notify_siblings()` 任何异常都不能冒泡

运行：python robot/tests/test_deadlock.py
"""
import inspect
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))


class FakeScheduler:
    """wait_for_check 永远返回 False，模拟"没人发通知"。"""

    def __init__(self):
        self.notify_count = 0
        self.waits = 0

    def wait_for_check(self, robot_id, timeout=2.0):
        self.waits += 1
        return False

    def notify_check(self):
        self.notify_count += 1


class BrokenScheduler:
    def wait_for_check(self, robot_id, timeout=2.0):
        return False

    def notify_check(self):
        raise RuntimeError("boom")


def make_loop(scheduler, timeout=3.0):
    from robot.robot import RobotLoop

    loop = RobotLoop.__new__(RobotLoop)
    loop.robot = types.SimpleNamespace(name="t", id="1")
    loop.scheduler = scheduler
    loop.check_wait_timeout = timeout
    loop.logs = []
    loop._emit_log = lambda level, msg: loop.logs.append((level, msg))
    return loop


def test_self_heal_notifies_after_timeout():
    """没人发通知时，等够时限必须自己发一次，把链子转起来。"""
    sch = FakeScheduler()
    loop = make_loop(sch, timeout=3.0)

    # 打桩：第 4 次等待时让调度器"刚好"收到通知，从而跳出循环
    def _wait(robot_id, timeout=1.0):
        sch.waits += 1
        if sch.notify_count > 0 and sch.waits > 3:
            return True
        return False

    sch.wait_for_check = _wait
    assert loop._wait_for_check() is True
    assert sch.notify_count >= 1, "超时后必须主动 notify 自愈"
    assert any(lv == "WARN" and "主动唤醒" in m for lv, m in loop.logs)


def test_self_heal_keeps_waiting_when_disabled():
    """timeout=0 表示关闭自愈（纯阻塞），不应产生 notify。"""
    sch = FakeScheduler()
    loop = make_loop(sch, timeout=0)
    # 关闭自愈后必须有人发通知，否则永不出循环 —— 这里让第 2 次等待成功
    calls = {"n": 0}

    def _wait(robot_id, timeout=1.0):
        calls["n"] += 1
        return calls["n"] >= 2

    sch.wait_for_check = _wait
    assert loop._wait_for_check() is True
    assert sch.notify_count == 0


def test_notify_siblings_swallows_errors():
    """通知失败不能把主流程炸掉。"""
    loop = make_loop(BrokenScheduler())
    loop._notify_siblings()          # 不应抛异常

    loop2 = make_loop(None)
    loop2._notify_siblings()         # 没有调度器也不能抛


def test_early_returns_notify():
    """源码级校验：所有绕过末尾 finally 的提前返回都要补发通知。"""
    from robot.robot import RobotLoop

    src = inspect.getsource(RobotLoop.step)
    # 探测分支：不是自己的探测轮次 / 探测完
    assert "_notify_siblings" in src
    assert src.count("_notify_siblings") >= 4, \
        "探测、重开局、抢轮次等提前 return 都要 notify，实际 %d 处" % src.count("_notify_siblings")
    assert "is_probe_turn" in src and "finally" in src


def test_wait_for_check_has_limit():
    """`_wait_for_check` 里必须读 check_wait_timeout，不能是无上限死等。"""
    from robot.robot import RobotLoop

    src = inspect.getsource(RobotLoop._wait_for_check)
    assert "check_wait_timeout" in src
    assert "waited" in src


def test_no_heal_when_scheduler_still_active():
    """别的机器人还在正常发通知时，绝不能插一脚自愈（否则周期空转烧 CPU）。"""
    import time as _t

    sch = FakeScheduler()
    # 调度器刚刚才发过通知 → 说明全场在动，不该自愈
    sch.last_notify_ts = lambda: _t.time()
    loop = make_loop(sch, timeout=3.0)

    calls = {"n": 0}

    def _wait(robot_id, timeout=1.0):
        calls["n"] += 1
        return calls["n"] >= 5          # 第 5 次才收到真通知

    sch.wait_for_check = _wait
    assert loop._wait_for_check() is True
    assert sch.notify_count == 0, "调度器仍活跃时不该自愈唤醒"
    assert not any(lv == "WARN" for lv, _m in loop.logs)


def test_heals_when_scheduler_stalled():
    """调度器很久没发通知（真死锁）→ 必须自愈。"""
    import time as _t

    sch = FakeScheduler()
    sch.last_notify_ts = lambda: _t.time() - 60   # 一分钟没人动
    loop = make_loop(sch, timeout=3.0)

    calls = {"n": 0}

    def _wait(robot_id, timeout=1.0):
        calls["n"] += 1
        if sch.notify_count > 0:
            return True
        return False

    sch.wait_for_check = _wait
    assert loop._wait_for_check() is True
    assert sch.notify_count >= 1
    assert any(lv == "WARN" and "无人操作" in m for lv, m in loop.logs)


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    ok = fail = 0
    for t in tests:
        try:
            t()
            print("  PASS %s" % t.__name__)
            ok += 1
        except AssertionError as e:
            print("  FAIL %s -> %s" % (t.__name__, e))
            fail += 1
        except Exception as e:
            print("  ERR  %s -> %r" % (t.__name__, e))
            fail += 1
    print("\n%d/%d passed" % (ok, ok + fail))
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
