# -*- coding: utf-8 -*-
"""项目隔离回归测试（用户 12-25）。

覆盖：
  ① 6 个项目各有独立流程入口（_PROJECT_FLOW 映射完整）
  ② `_step_body` 是**纯路由**，不含项目专属阶段代码
  ③ 跑得快 / 幺地人的独立入口**不调用**麻将阶段方法
  ④ 荣昌计分决策白名单：仅 rongchang_mahjong / rongchang_yaojibian 启用

运行：python robot/tests/test_project_isolation.py
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.engine import decision as D  # noqa: E402
from robot.robot_main import RobotLoop  # noqa: E402


ALL_PROJECTS = (
    "pdk_paodekuai", "yaodiren", "qijiang_mahjong",
    "rongchang_mahjong", "rongchang_yaojibian", "xuezhan_mahjong",
)


def test_project_flow_table_complete():
    """① 6 个项目各有独立入口，且入口方法都真实存在。"""
    table = RobotLoop._PROJECT_FLOW
    for pid in ALL_PROJECTS:
        assert pid in table, "缺少项目独立入口：%s" % pid
        fn = table[pid]
        assert hasattr(RobotLoop, fn), "入口方法不存在：%s" % fn


def test_step_body_is_pure_router():
    """② `_step_body` 只做分发，不含任何项目专属阶段代码。"""
    src = inspect.getsource(RobotLoop._step_body)
    for ban in ("_step_restart", "_check_pre_game_phases", "_pdk_step",
                "_ydr_step", "_run_fanji_flow", "gps_popup_close_center",
                "detect_screen", "_handle_baoting_check_transition",
                "mark_exchange_done"):
        assert ban not in src, "`_step_body` 不应含项目专属代码 %s" % ban
    assert "_PROJECT_FLOW" in src


def test_pdk_and_ydr_do_not_call_mahjong_phases():
    """③ 跑得快 / 幺地人独立入口不调用麻将阶段。"""
    mahjong = ("_step_restart", "_step_continue", "_step_settle",
               "_check_pre_game_phases", "_step_exchange",
               "_step_dingque", "_step_baoting",
               "_handle_baoting_check_transition")
    for fn in ("_step_pdk_flow", "_pdk_room_flow", "_pdk_room_restore",
               "_step_ydr_flow"):
        src = inspect.getsource(getattr(RobotLoop, fn))
        for ban in mahjong:
            assert ban not in src, "%s 不应调用麻将阶段 %s" % (fn, ban)


def test_rc_score_whitelist():
    """④ 荣昌计分白名单：仅荣昌两项目启用。"""
    assert D._RC_SCORE_PROJECTS == frozenset(
        {"rongchang_mahjong", "rongchang_yaojibian"}), \
        D._RC_SCORE_PROJECTS
    for pid in ("qijiang_mahjong", "xuezhan_mahjong",
                "pdk_paodekuai", "yaodiren"):
        assert pid not in D._RC_SCORE_PROJECTS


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
