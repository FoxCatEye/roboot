# -*- coding: utf-8 -*-
"""模拟器区「连接 / 断开」回归测试（用户 12-17）。

两个实测问题：
  ① **启动就是「断开」按钮**：1.5.88/1.5.89 在 `refresh()` 里加了
     "运行中但未连接的设备自动 adb connect"，于是 App 一启动
     `inst.connected` 就被置 True → 模拟器区那行按钮立刻显示「断开」，
     可 Poco 其实没连。
  ② **点「断开」没反应**：`disconnect(index)` 只做了 `adb disconnect`，
     Poco 控件树连接还留着；而 `_on_disconnect` 之后会 `refresh()`，
     又立刻被"自动连接"补回去 → 按钮一直停在「断开」，看起来点了没用。

修复：
  · 去掉 `refresh()` 里的自动连接（启动时按钮回到「连接」）；
  · `disconnect()` 连 Poco 一起断（`poco_disconnect`）；
  · adb 的补齐保留在 `poco_connect()` 里 —— 用户点「连接」时顺手把 adb 补上，
    这样机器人点击不会因为 `connected=False` 被拒。

运行：python robot/tests/test_emu_connect.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

# --- 测试隔离（**必须在导入项目模块之前**）-----------------------------------
# `RobotManager.save()` 会把 ui.robot_list 写进**真实**的 config/app_config.json，
# 备份文件路径也在导入时求值。不隔离的话，跑一次测试就会把用户配好的机器人
# 列表整个覆盖掉（实测 19:10：用户的 4 台机器人被测试里的 A/B 顶掉）。
import tempfile as _tempfile
_TEST_TMP = _tempfile.mkdtemp(prefix="robot_test_")
os.environ["APP_CONFIG_PATH"] = os.path.join(_TEST_TMP, "app_config.json")
os.environ["ROBOT_BACKUP_PATH"] = os.path.join(_TEST_TMP,
                                               "robot_list_backup.json")
with open(os.environ["APP_CONFIG_PATH"], "w", encoding="utf-8") as _f:
    _f.write('{"ui": {"robot_list": []}}')
# ---------------------------------------------------------------------------


from services.emulator_manager import EmulatorInstance, EmulatorManager  # noqa: E402


class _FakeAdb(object):
    def __init__(self):
        self.disconnected = []
        self.closed = []
        self.connected = []

    def disconnect(self, port):
        self.disconnected.append(port)

    def close_channel(self, serial):
        self.closed.append(serial)

    def connect(self, port):
        self.connected.append(port)
        return True

    def is_connected(self, serial):
        return True


def _em():
    """最小可用的 EmulatorManager（不走 __init__，只装测试要用的东西）。"""
    em = EmulatorManager.__new__(EmulatorManager)
    inst = EmulatorInstance(11, "新测试包-左1", 16736, 1, "start_finished")
    inst.connected = True
    inst.poco_connected = True
    inst.poco_game = object()
    em.instances = {11: inst}
    em.adb = _FakeAdb()
    em._poco_port_map = {}
    em._poco_calls = []
    em.poco_disconnect = lambda serial: em._poco_calls.append(serial) or True
    em._scrcpy_calls = []

    class _SS(object):
        def scrcpy_disconnect(self, serial):
            em._scrcpy_calls.append(serial)
            return True
    em.screenshot_service = _SS()
    # 默认按"识图模式"跑（需要 scrcpy）；Poco 模式的用例单独关掉
    em._scrcpy_allowed = lambda: True
    return em, inst


def test_disconnect_also_drops_poco():
    """点「断开」必须连 Poco 一起断，否则按钮会一直显示「断开」。"""
    em, inst = _em()
    assert em.disconnect(11) is True
    assert em._poco_calls == [inst.serial], \
        "断开时应调用 poco_disconnect，实际 %r" % (em._poco_calls,)
    assert inst.connected is False, "断开后 connected 必须是 False"
    assert inst.adb_port in em.adb.disconnected, "断开时应做 adb disconnect"


def test_disconnect_stops_scrcpy():
    """断开时也要停 scrcpy 拉流（否则切换设备时两边抢 adb forward →
    出现「scrcpy 握手失败: video socket 关闭」，实测 18:24:33）。"""
    em, inst = _em()
    assert em.disconnect(11) is True
    assert em._scrcpy_calls == [inst.serial],         "断开时应停掉该设备的 scrcpy，实际 %r" % (em._scrcpy_calls,)


def test_disconnect_unknown_index_is_safe():
    em, _ = _em()
    assert em.disconnect(999) is False


def test_refresh_does_not_auto_connect():
    """`refresh()` 不能再自动连 —— 否则启动就显示「断开」、断开也被补回去。"""
    import inspect
    src = inspect.getsource(EmulatorManager.refresh)
    assert "自动重连成功" not in src, \
        "refresh() 不应再自动 adb connect（用户 12-17：启动显示断开/断开无效）"
    assert "自动连接成功" not in src


def test_scrcpy_skipped_in_poco_mode():
    """Poco 模式下完全不碰 scrcpy（用户 12-17 明确）。

    scrcpy 只在**识图模式**下才连接、且由机器人区【连接】触发；
    原来 `connect()`/`poco_connect()` 无条件预热 → 切换设备时和新会话抢
    adb forward → 「scrcpy 握手失败: video socket 关闭」（实测 18:24:33）。
    """
    em, inst = _em()
    em._scrcpy_allowed = lambda: False
    # 断开时不能去停 scrcpy（Poco 模式压根没连过）
    assert em.disconnect(11) is True
    assert em._scrcpy_calls == [],         "Poco 模式下断开不该碰 scrcpy，实际 %r" % (em._scrcpy_calls,)
    # 预热也必须被拦住
    em._prewarm_scrcpy(inst.serial)
    assert em._scrcpy_calls == []


def test_poco_connect_does_not_prewarm_scrcpy():
    """`poco_connect()` 里不该再调 `_prewarm_scrcpy`。"""
    import inspect
    src = inspect.getsource(EmulatorManager.poco_connect)
    assert "_prewarm_scrcpy" not in src,         "Poco 连接不该预热 scrcpy（Poco 模式不用 scrcpy）"

def test_poco_connect_keeps_adb_fill():
    """`poco_connect()` 里的 adb 补齐必须保留（否则点击会被拒）。"""
    import inspect
    src = inspect.getsource(EmulatorManager.poco_connect)
    assert "随 Poco 连接补齐 adb" in src or "adb.connect(inst.adb_port)" in src


def main():
    tests = [
        test_disconnect_also_drops_poco,
        test_disconnect_stops_scrcpy,
        test_disconnect_unknown_index_is_safe,
        test_refresh_does_not_auto_connect,
        test_scrcpy_skipped_in_poco_mode,
        test_poco_connect_does_not_prewarm_scrcpy,
        test_poco_connect_keeps_adb_fill,
    ]
    passed = failed = 0
    for t in tests:
        try:
            t()
            print("  [PASS] %s" % t.__name__)
            passed += 1
        except AssertionError as e:
            print("  [FAIL] %s: %s" % (t.__name__, e))
            failed += 1
        except Exception as e:
            print("  [ERROR] %s: %s" % (t.__name__, e))
            failed += 1
    print("=" * 40)
    print("通过 %d / 失败 %d / 总数 %d" % (passed, failed, passed + failed))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
