# -*- coding: utf-8 -*-
"""adb 实例扫描模拟器（用户 12-31：换电脑/换模拟器后刷新不出实例）。

运行：python robot/tests/test_adb_emulator_scan.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))


class _FakeADB(object):
    def __init__(self, devices):
        self._devices = devices

    def devices(self, detailed=False):
        return list(self._devices)


def _mgr(devices):
    from services.emulator_manager import EmulatorManager
    m = EmulatorManager.__new__(EmulatorManager)
    m.adb = _FakeADB(devices)
    return m


def test_mumu_port_index():
    """127.0.0.1:16736 → index 11（16384 + 32*i）。"""
    m = _mgr([{"serial": "127.0.0.1:16736", "state": "device"}])
    inst = {}
    m._merge_adb_emulators(inst)
    assert 11 in inst, inst.keys()
    assert inst[11].serial == "127.0.0.1:16736"
    assert inst[11].adb_port == 16736
    assert inst[11].state == "start_finished"


def test_other_emulator_port():
    """其他模拟器的端口当索引（Nox 62001 等）。"""
    m = _mgr([{"serial": "127.0.0.1:62001", "state": "device"}])
    inst = {}
    m._merge_adb_emulators(inst)
    assert 62001 in inst, inst.keys()
    assert inst[62001].adb_port == 62001


def test_emulator_serial():
    """emulator-5554 → index 5554，adb_port=None。"""
    m = _mgr([{"serial": "emulator-5554", "state": "device"}])
    inst = {}
    m._merge_adb_emulators(inst)
    assert 5554 in inst, inst.keys()
    assert inst[5554].adb_port is None
    assert inst[5554].serial == "emulator-5554"


def test_phone_and_offline_excluded():
    """真机 serial、offline 设备不进模拟器列表。"""
    m = _mgr([
        {"serial": "ABC123", "state": "device"},
        {"serial": "127.0.0.1:16737", "state": "offline"},
    ])
    inst = {}
    m._merge_adb_emulators(inst)
    assert not inst, inst


def test_no_duplicate_with_mumu():
    """MuMuManager 已收录的 serial 不重复添加。"""
    from services.emulator_manager import EmulatorInstance
    m = _mgr([{"serial": "127.0.0.1:16736", "state": "device"}])
    inst = {11: EmulatorInstance(11, "新测试包-左1", 16736, 1, "start_finished")}
    m._merge_adb_emulators(inst)
    assert len(inst) == 1, inst
    assert inst[11].name == "新测试包-左1"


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
