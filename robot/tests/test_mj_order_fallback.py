# -*- coding: utf-8 -*-
"""麻将问询顺序：报听超时兜底 + 身份日志去重 回归测试（用户 12-17）。

实测 19:36 綦江麻将 4 人局：
```
[19:36:30] [机器人4][庄家] 麻将默认问询顺序已设置（启动时收齐身份，身份=dealer）
[19:36:31] [机器人4][庄家] 麻将默认问询顺序已设置（…）
…  4 台机器人每秒各刷一条，永不停止，也不出牌
```
两个根因：
  ① `scheduler.report_mj_role()` 只要记下身份就返回 True，而
     `_default_play_order` 迟迟没设上 → 调用方每步都以为"刚设置成功"；
  ② 超时兜底的 `_baoting_check_ts` 可能是 0（没走过 `begin_baoting_check()`）
     → `if _ts and ...` 永不成立 → 顺序永远设不上。

运行：python robot/tests/test_mj_order_fallback.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

# --- 测试隔离（**必须在导入项目模块之前**）-----------------------------------
# `RobotManager.save()` 会把 ui.robot_list 写进真实 config/app_config.json。
import tempfile as _tempfile  # noqa: E402
_TEST_TMP = _tempfile.mkdtemp(prefix="robot_test_")
os.environ["APP_CONFIG_PATH"] = os.path.join(_TEST_TMP, "app_config.json")
os.environ["ROBOT_BACKUP_PATH"] = os.path.join(_TEST_TMP,
                                               "robot_list_backup.json")
with open(os.environ["APP_CONFIG_PATH"], "w", encoding="utf-8") as _f:
    _f.write('{"ui": {"robot_list": []}}')
# ---------------------------------------------------------------------------


class _FakeTimer(object):
    def __init__(self):
        self.stopped = 0

    def stop(self):
        self.stopped += 1


class _Stub(object):
    """冒充 RobotPanel：只提供 _finish/_start 用到的属性与方法。"""

    def __init__(self):
        self.logs = []
        self._graceful_timer = None
        self._graceful_done = False

    def _log_info(self, msg):
        self.logs.append(msg)

    def refresh(self):
        pass




def test_role_log_deduped():
    """同一身份只打一次日志（不同身份才再打）。"""
    from robot.robot_main import RobotLoop
    s = type("L", (), {})()
    assert RobotLoop._mj_role_log_once(s, "dealer") is True
    assert RobotLoop._mj_role_log_once(s, "dealer") is False,         "同一身份重复上报不该再打日志"
    assert RobotLoop._mj_role_log_once(s, "dealer") is False
    assert RobotLoop._mj_role_log_once(s, "up") is True, "身份变了要打一条"


def _mgr_with_roles():
    from robot.knowledge_base import KnowledgeBase
    from robot.manager import RobotManager
    m = RobotManager(knowledge_base=KnowledgeBase())
    # 用**真实机器人**（set_default_play_order 现在只认 _robots 里存在的 id，
    # 不再只认 _exec —— 见 1.5.106 的说明）
    for _i in (11, 12, 13, 14):
        m.add_robot(name="R%s" % _i, project_id="qijiang_mahjong",
                    emulator_indexes=[_i])
    _ids = [r.id for r in m.list_robots()]
    m._exec = list(_ids)
    m._mj_roles = dict(zip(_ids, ["dealer", "down", "up", "up2"]))
    m._baoting_check_pending = True
    m._baoting_has = None
    m._baoting_check_ts = 0.0
    m._default_play_order = None
    return m


def test_baoting_timeout_ts_is_backfilled():
    """`_baoting_check_ts` 为 0 时要补记，否则超时兜底永不生效。"""
    m = _mgr_with_roles()
    m._maybe_finalize_order()
    assert float(getattr(m, "_baoting_check_ts", 0) or 0) > 0,         "缺少起始时间戳时应补记，否则 12 秒兜底永远不触发"
    assert not getattr(m, "_default_play_order", None),         "刚补记时间戳时还不该设顺序（要等满 12 秒）"


def test_baoting_timeout_falls_back_to_default_order():
    """超时后按「无人报听」设默认顺序，避免整局卡死。"""
    import time as _t
    m = _mgr_with_roles()
    m._baoting_check_ts = _t.time() - 13.0
    m._maybe_finalize_order()
    assert getattr(m, "_default_play_order", None),         "报听检查超时后必须设默认问询顺序（否则零出牌）"


def test_no_dealer_gives_up_once():
    """身份齐了但没人识别成庄家 → 只放弃一次，不能每秒重算刷屏。

    实测 20:14：每秒 5 条「无人报听，进入对局」，牌局一动不动。
    """
    from robot.knowledge_base import KnowledgeBase
    from robot.manager import RobotManager
    m = RobotManager(knowledge_base=KnowledgeBase())
    m._exec = ["r1", "r2", "r3", "r4"]
    m._mj_roles = {"r1": "up", "r2": "down", "r3": "up2", "r4": "up"}
    m._baoting_check_pending = False
    m._baoting_has = None
    m._default_play_order = None
    m._mj_order_gave_up = False
    m._maybe_finalize_order()
    assert getattr(m, "_mj_order_gave_up", False) is True,         "没人识别到庄家时应标记「本局放弃」，否则会无限重算"
    assert not getattr(m, "_default_play_order", None)
    m._maybe_finalize_order()      # 再来一次：应直接返回，不抛异常
    assert getattr(m, "_mj_order_gave_up", False) is True


def test_clear_roles_resets_give_up():
    """新开大局要允许重新尝试生成顺序。"""
    from robot.knowledge_base import KnowledgeBase
    from robot.manager import RobotManager
    m = RobotManager(knowledge_base=KnowledgeBase())
    m._mj_order_gave_up = True
    m.clear_mj_roles()
    assert m._mj_order_gave_up is False


def test_dealer_in_standby_still_builds_order():
    """庄家不在 _exec（在待命区）时也要能生成顺序。

    实测 20:18：`上报到的身份：{'robot_1': 'dealer', 'robot_2': 'down'}`，
    但 robot_1 当时不在 `_exec` → 被过滤 → 没有 dealer → 顺序设不上。
    """
    from robot.knowledge_base import KnowledgeBase
    from robot.manager import RobotManager
    m = RobotManager(knowledge_base=KnowledgeBase())
    m.add_robot(name="A", project_id="qijiang_mahjong", emulator_indexes=[11])
    m.add_robot(name="B", project_id="qijiang_mahjong", emulator_indexes=[12])
    ids = [r.id for r in m.list_robots()]
    m._exec = [ids[1]]                      # 只有第二台在执行区
    role_map = {ids[0]: "dealer", ids[1]: "down"}
    assert m.set_default_play_order(role_map) is True,         "庄家即使不在 _exec 也要能生成顺序"
    assert m._default_play_order[0] == ids[0], "顺序应从庄家开始"


def test_missing_role_times_out():
    """_exec 里有机器人永远不上报 → 15 秒后放弃，不能永远等。"""
    import time as _t
    from robot.knowledge_base import KnowledgeBase
    from robot.manager import RobotManager
    m = RobotManager(knowledge_base=KnowledgeBase())
    m._exec = ["r1", "r2", "r3"]
    m._mj_roles = {"r1": "dealer"}            # r2/r3 没上报
    m._baoting_check_pending = False
    m._default_play_order = None
    m._mj_order_gave_up = False
    m._mj_roles_ts = 0.0
    m._maybe_finalize_order()                 # 第一次：记时间戳
    assert getattr(m, "_mj_order_gave_up", False) is False
    m._mj_roles_ts = _t.time() - 16.0         # 模拟已等 16 秒
    m._maybe_finalize_order()
    assert getattr(m, "_mj_order_gave_up", False) is True,         "等身份超时后应放弃，否则会无限等待"


def main():
    tests = [
        test_role_log_deduped,
        test_baoting_timeout_ts_is_backfilled,
        test_baoting_timeout_falls_back_to_default_order,
        test_no_dealer_gives_up_once,
        test_clear_roles_resets_give_up,
        test_dealer_in_standby_still_builds_order,
        test_missing_role_times_out,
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
