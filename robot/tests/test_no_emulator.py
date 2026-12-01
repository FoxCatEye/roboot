# -*- coding: utf-8 -*-
"""模拟器未连接时的处理测试。

实测场景：执行区勾了 2 个机器人，但只连接了 1 个模拟器。
没连的那个机器人每 2 秒就"未检测到操作按钮或「请出牌」"，
既误导又会抢轮次拖慢真正在跑的那个。

规则：
  1. provider 要在没截到图时把 source_ok() 置 False
  2. 机器人探测时先取图，拿不到就节流提示 + 立刻让出轮次，不再往下走
  3. 老 provider 没有 source_ok() → 不做判断，按"有画面"处理（向后兼容）

运行：python robot/tests/test_no_emulator.py
"""
import inspect
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

_FAILS = []
_PASSES = []


def check(name, cond, detail=""):
    if cond:
        print("  [PASS] %s" % name)
        _PASSES.append(name)
    else:
        print("  [FAIL] %s：%s" % (name, detail))
        _FAILS.append("%s (%s)" % (name, detail))
    return bool(cond)


class FakeSch:
    def __init__(self):
        self.notify_count = 0
        self.released = []

    def notify_check(self):
        self.notify_count += 1

    def acquire_turn(self, rid, timeout=0.3):
        return True

    def wait_for_check(self, rid, timeout=1.0):
        return True

    def is_restart_mode(self):
        return False

    def first_actor(self):
        return "1"


def make_loop(source_ok=None):
    from robot.robot import RobotLoop

    loop = RobotLoop.__new__(RobotLoop)
    loop.robot = types.SimpleNamespace(name="t", id="2")
    loop.scheduler = FakeSch()
    loop.logs = []
    loop._emit_log = lambda level, msg: loop.logs.append((level, msg))
    loop._throttle_ts = {}
    loop.probe_interval = 0
    loop._last_probe_ts = 0.0
    loop._error_streak = 0
    loop._button_handled = False
    loop._melds = []
    loop._must_discard_after_meld = 0.0

    prov = types.SimpleNamespace()
    prov.get_last_screenshot = lambda: ""
    if source_ok is not None:
        prov.source_ok = lambda: source_ok
    loop.snapshot_provider = prov
    loop._grab_snapshot = lambda light=False: None
    loop._release_turn = lambda acted=False: loop.scheduler.released.append(acted)
    return loop


def test_has_frame_false_when_disconnected():
    """provider 说没画面 → _has_frame() 为 False。"""
    loop = make_loop(source_ok=False)
    check("没连接 → _has_frame() 为 False", loop._has_frame() is False)


def test_has_frame_true_when_connected():
    loop = make_loop(source_ok=True)
    check("已连接 → _has_frame() 为 True", loop._has_frame() is True)


def test_has_frame_backward_compatible():
    """老 provider 没有 source_ok()，不能因此被误判成"没画面"。"""
    loop = make_loop(source_ok=None)
    check("无 source_ok() → 按有画面处理", loop._has_frame() is True)


def test_has_frame_swallows_error():
    """source_ok() 抛异常时不能炸，也不能误判为断开。"""
    loop = make_loop(source_ok=True)

    def boom():
        raise RuntimeError("x")

    loop.snapshot_provider.source_ok = boom
    check("source_ok 抛异常 → 返回 True（保守）", loop._has_frame() is True)


def test_probe_releases_turn_when_no_frame():
    """没画面时探测必须立刻让出轮次，不往下做按钮/提示检测。"""
    loop = make_loop(source_ok=False)
    called = {"action": 0, "prompt": 0}
    loop._try_action_button = lambda: called.__setitem__("action", called["action"] + 1)
    loop._detect_turn_prompt_only = lambda: called.__setitem__(
        "prompt", called["prompt"] + 1)

    r = loop._step_probe()
    check("返回 None", r is None)
    check("没有去检测按钮", called["action"] == 0, called["action"])
    check("没有去检测「请出牌」", called["prompt"] == 0, called["prompt"])
    check("释放了轮次", loop.scheduler.released == [False],
          loop.scheduler.released)
    check("发出了检查通知", loop.scheduler.notify_count >= 1,
          loop.scheduler.notify_count)
    check("提示了原因（模拟器未连接）",
          any("模拟器未连接" in m for _l, m in loop.logs),
          [m for _l, m in loop.logs])


def test_probe_log_throttled():
    """连续多次没画面，只应打一条日志（节流 15 秒）。"""
    loop = make_loop(source_ok=False)
    for _ in range(8):
        loop._last_probe_ts = 0.0
        loop._step_probe()
    warns = [m for lv, m in loop.logs if "模拟器未连接" in m]
    check("8 次无画面只提示 1 次", len(warns) == 1, len(warns))


def test_wired_in_source():
    """源码级校验：探测入口先取图、再判有画面、再打 step 开始。"""
    from robot.robot import RobotLoop

    src = inspect.getsource(RobotLoop._step_probe)
    i_grab = src.find("_grab_snapshot(light=True)")
    i_check = src.find("if not self._has_frame():")
    i_step = src.find('self._emit_log("INFO", "step 开始")')
    check("取图在 _has_frame 之前", 0 <= i_grab < i_check, (i_grab, i_check))
    check("_has_frame 判断在 step 开始之前", 0 <= i_check < i_step,
          (i_check, i_step))


def test_provider_sets_source_flag():
    """provider 必须在截不到图时把 source_ok 置 False。"""
    from robot.screenshot_provider import ScreenshotSnapshotProvider

    src = inspect.getsource(ScreenshotSnapshotProvider.next)
    check("失败路径置 _source_ok = False", "_source_ok = False" in src)
    check("成功截图标 _source_ok = True", "_source_ok = True" in src)
    check("提供 source_ok() 方法",
          hasattr(ScreenshotSnapshotProvider, "source_ok"))


def test_provider_skips_disconnected():
    """provider 必须跳过未连接的模拟器（不能截别人的画面）。"""
    from robot.screenshot_provider import ScreenshotSnapshotProvider

    src = inspect.getsource(ScreenshotSnapshotProvider.next)
    check("有 `not inst.connected` 的跳过判断", "not inst.connected" in src)


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    print("=" * 60)
    print("模拟器未连接时的处理测试")
    print("=" * 60)
    for t in tests:
        print("\n[%s]" % t.__name__)
        try:
            t()
        except Exception as e:
            print("  [ERR ] %r" % (e,))
            _FAILS.append("%s -> %r" % (t.__name__, e))
    print("\n" + "=" * 60)
    print("通过 %d / 失败 %d / 总检查 %d"
          % (len(_PASSES), len(_FAILS), len(_PASSES) + len(_FAILS)))
    for f in _FAILS:
        print("  ✗ %s" % f)
    return 0 if not _FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
