# -*- coding: utf-8 -*-
"""机器人切换绑定设备 / 指定调查员 的占用释放回归测试（用户 12-17）。

故障（实测 19:05:16 / 19:06:03）：
```
[19:05:12] 机器人3 模拟器切换为 [真机] DCO_AL00
[19:05:15] 机器人3 已指定为调查员（只判定，不参与对局）
[19:05:16] 模拟器 [-1] 已被其他机器人占用      ← 之后谁都绑不上真机
```
根因：把机器人改成调查员时只写了 `robot.emulator_indexes = []`，
**绕过了 `_emulator_owner` 的释放** → `_emulator_owner[-1]` 永远指着它。

运行：python robot/tests/test_robot_bind.py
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


from robot.knowledge_base import KnowledgeBase  # noqa: E402
from robot.manager import RobotManager  # noqa: E402


def _mgr():
    return RobotManager(knowledge_base=KnowledgeBase())


def _two():
    m = _mgr()
    r1 = m.add_robot(name="A", project_id="rongchang_mahjong",
                     emulator_indexes=[-1])
    r2 = m.add_robot(name="B", project_id="rongchang_mahjong",
                     emulator_indexes=[])
    return m, r1, r2


def test_checker_releases_device():
    """指定调查员必须释放设备占用，否则真机永远"被占用"。"""
    m, r1, r2 = _two()
    assert m.set_checker(r1.id) is True
    assert list(r1.emulator_indexes) == [], "调查员不该绑定设备"
    assert m.set_robot_emulators(r2.id, [-1]) is True, \
        "调查员释放后，另一台机器人应能占用真机 [-1]"


def test_ghost_owner_self_heals():
    """占用记录指向"已不再绑定"的机器人时，自动释放（自愈脏数据）。"""
    m, r1, r2 = _two()
    # 模拟旧版本留下的幽灵占用：直接清空绑定，没走释放
    r1.emulator_indexes = []
    assert m.set_robot_emulators(r2.id, [-1]) is True, \
        "幽灵占用应被自愈释放"


def test_real_conflict_still_blocked():
    """真·占用冲突仍然要拦住（别把校验改没了）。"""
    m, r1, r2 = _two()
    assert m.set_robot_emulators(r2.id, [-1]) is False, \
        "A 确实绑着 [-1] 时，B 不能被允许"


def main():
    tests = [
        test_checker_releases_device,
        test_ghost_owner_self_heals,
        test_real_conflict_still_blocked,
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
