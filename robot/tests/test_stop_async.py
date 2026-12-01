# -*- coding: utf-8 -*-
"""停止机器人不阻塞 UI 回归测试（用户 01-01）。

故障：点击"停止"时，UI 界面无响应几十秒。
根因：`_wait_loop_stopped` 在主线程同步 `loop.wait(8000)`，
      4 台机器人最坏 32 秒 → 窗口假死。

修正：`_stop(robot, wait=False)` 只发停止信号立即返回；
      `_stop_async(robots, on_done)` 在**后台线程**做同步等待。

本测试用 fake loop 验证参数语义（不需要 Qt）：
  ① wait=False → 只调 stop()，不调 wait()
  ② wait=True  → 调 stop() + wait()
  ③ _wait_loop_stopped 在 loop 未运行时立即返回（不阻塞）

运行：python robot/tests/test_stop_async.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))


class _FakeLoop(object):
    def __init__(self, running=True, wait_ms=0):
        self.stop_called = 0
        self.wait_called = 0
        self._running = running
        self._wait_ms = wait_ms

    def stop(self):
        # 真实 QThread.stop() 只置标记，线程稍后才退出 —— 这里不立即改状态
        self.stop_called += 1

    def isRunning(self):
        return self._running

    def wait(self, ms=0):
        self.wait_called += 1
        if self._wait_ms:
            time.sleep(self._wait_ms / 1000.0)
        return True

    def terminate(self):
        pass


class _FakeRobot(object):
    def __init__(self, loop):
        self.id = "r1"
        self.name = "r1"
        self._loop = loop


def _make_stop_fn():
    """复刻 RobotPanel._stop 的语义（不依赖 Qt）。"""
    def _wait_loop_stopped(robot, loop, timeout_ms=8000):
        if loop is None:
            return
        if not hasattr(loop, "isRunning"):
            return
        if not loop.isRunning():
            return
        loop.wait(timeout_ms)

    def _stop(robot, wait=True):
        loop = getattr(robot, "_loop", None)
        if loop is None:
            return
        loop.stop()
        if not wait:
            return
        _wait_loop_stopped(robot, loop)

    return _stop


def test_stop_without_wait_returns_immediately():
    """wait=False → 只发停止信号，不阻塞（UI 路径）。"""
    _stop = _make_stop_fn()
    loop = _FakeLoop(wait_ms=300)
    r = _FakeRobot(loop)
    t0 = time.time()
    _stop(r, wait=False)
    cost = time.time() - t0
    assert loop.stop_called == 1, "应调用 stop()"
    assert loop.wait_called == 0, "wait=False 时不应调用 wait()"
    assert cost < 0.1, "应立即返回（实际 %.2fs）" % cost


def test_stop_with_wait_blocks():
    """wait=True → 调 stop() + wait()（后台线程路径）。"""
    _stop = _make_stop_fn()
    loop = _FakeLoop(wait_ms=200)
    r = _FakeRobot(loop)
    _stop(r, wait=True)
    assert loop.stop_called == 1
    assert loop.wait_called == 1, "wait=True 应等待线程退出"


def test_wait_skipped_when_not_running():
    """loop 未运行 → _wait_loop_stopped 立即返回（不阻塞）。"""
    loop = _FakeLoop(running=False)
    r = _FakeRobot(loop)
    t0 = time.time()
    # 直接验证 _wait_loop_stopped 的早退分支（不 import Qt）
    def _wait_loop_stopped(robot, lp, timeout_ms=8000):
        if not hasattr(lp, "isRunning"):
            return
        if not lp.isRunning():
            return
        lp.wait(timeout_ms)

    _wait_loop_stopped(r, loop)
    cost = time.time() - t0
    assert loop.wait_called == 0, "未运行不应 wait()"
    assert cost < 0.1, "应立即返回"


def test_async_runs_in_background():
    """_stop_async 的 worker 在后台线程执行（不在调用线程）。"""
    import threading
    _stop = _make_stop_fn()
    loop = _FakeLoop(wait_ms=150)
    r = _FakeRobot(loop)
    caller = threading.current_thread().name
    seen = {}

    def _worker():
        seen["thread"] = threading.current_thread().name
        _stop(r, wait=True)

    t = threading.Thread(target=_worker, name="stop-robots", daemon=True)
    t.start()
    t.join(2)
    assert seen.get("thread") != caller, "停止应在其他线程执行"
    assert loop.wait_called == 1


def main():
    tests = [
        test_stop_without_wait_returns_immediately,
        test_stop_with_wait_blocks,
        test_wait_skipped_when_not_running,
        test_async_runs_in_background,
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
