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


# ---------------- 1.6.2：麻将 4 项目物理拆分 ----------------
def test_mahjong_flows_own_phase_methods():
    """麻将 4 项目 flow 各自**独占**阶段方法（1.6.2 物理拆分）。"""
    import importlib
    mods = [
        ("mj_qijiang_flow", "QijiangFlow"),
        ("mj_rongchang_flow", "RongchangFlow"),
        ("mj_rongchang_yaojibian_flow", "YaojibianFlow"),
        ("mj_xuezhan_flow", "XuezhanFlow"),
    ]
    for m, c in mods:
        mod = importlib.import_module("robot.flows." + m)
        cls = getattr(mod, c)
        for name in mod._PHASE_METHODS:
            assert hasattr(cls, name), "%s 缺少独占阶段方法 %s" % (c, name)
            # 必须是本类自己定义的方法（不是从 RobotLoop 继承来的）
            assert name in cls.__dict__,                 "%s.%s 不是本类定义（应独占实现）" % (c, name)


def test_robotloop_has_no_shared_phase_methods():
    """RobotLoop 不再保留共用麻将阶段方法（已下沉到各项目 flow）。"""
    for name in ("_step_restart", "_step_settle", "_step_continue",
                 "_step_check_screen", "_check_pre_game_phases",
                 "_handle_baoting_check_transition", "_report_ready",
                 "_act_by_screen", "_step_inner", "_step_probe",
                 "_step_checker_only"):
        assert not hasattr(RobotLoop, name),             "RobotLoop 不应再有共用阶段方法 %s（应属于各项目 flow）" % name


def test_flow_guard_blocks_shared_fallback():
    """flow 的 __getattr__ 禁止阶段方法回落到 RobotLoop。"""
    from robot.flows.mj_rongchang_flow import RongchangFlow
    f = RongchangFlow.__new__(RongchangFlow)
    f.loop = None
    # 直接调 __getattr__：阶段方法名不得回落到 RobotLoop
    try:
        RongchangFlow.__getattr__(f, "_step_restart")
        raise AssertionError("应禁止阶段方法回落")
    except AttributeError:
        pass


def test_no_baoting_flows_have_noop_handler():
    """无报听的綦江/血战 flow 有 no-op 报听过渡态（返回 False）。"""
    import importlib
    for m, c in (("mj_qijiang_flow", "QijiangFlow"),
                 ("mj_xuezhan_flow", "XuezhanFlow")):
        mod = importlib.import_module("robot.flows." + m)
        f = getattr(mod, c).__new__(getattr(mod, c))
        f.loop = None
        assert f._handle_baoting_check_transition({}) is False,             "%s 的报听过渡态应返回 False" % c


def test_flow_modules_have_required_globals():
    """flow 模块必须自带 logger / time / _HAS_QT（1.6.3 修复：NameError）。"""
    import importlib
    for m in ("mj_qijiang_flow", "mj_rongchang_flow",
              "mj_rongchang_yaojibian_flow", "mj_xuezhan_flow"):
        mod = importlib.import_module("robot.flows." + m)
        for name in ("logger", "time", "_HAS_QT"):
            assert hasattr(mod, name),                 "%s 缺少全局 %s（会 NameError）" % (m, name)


def test_auto_action_button_clicked():
    """全自动模式：检测到碰/杠/胡/吃按钮必须**自动点击**（1.6.4）。"""
    import inspect
    src = inspect.getsource(RobotLoop._decide_and_execute)
    assert "_try_action_button_with_retry" in src,         "pending 分支必须调用 _try_action_button_with_retry 自动点按钮"
    assert "请扩展决策引擎" not in src,         "旧的「如需自动碰/杠/胡请扩展决策引擎」占位日志应已删除"


def test_flow_watchdog_call_no_args():
    """4 个 flow 调 `_watchdog_tick` 不能传参（1.6.8）。

    现象（用户 17:33:09）：綦江胡牌后「番鸡：未找到「番鸡」按钮」反复出现。
    根因：`self._watchdog_tick(_scr_wd)` 传了 1 个参数，而
    `_watchdog_tick(self)` 不接受参数 → 每步 TypeError 被外层 except 吞掉
    → try 块后面所有兜底（统计上报/结算点击/准备/邀请/继续游戏/番鸡/GPS）
    **全被跳过**（日志里这些兜底日志全是 0 次）。
    """
    import importlib
    for m in ("mj_qijiang_flow", "mj_rongchang_flow",
              "mj_rongchang_yaojibian_flow", "mj_xuezhan_flow"):
        src = importlib.import_module("robot.flows." + m).__loader__.get_source(
            "robot.flows." + m)
        assert "_watchdog_tick(_scr_wd)" not in src,             "%s 仍在传参调 _watchdog_tick" % m
        assert "self._watchdog_tick()" in src,             "%s 应以无参方式调用 _watchdog_tick" % m


def test_continue_clears_settle_protection():
    """点过【继续游戏】后要解除 `_hu_settle_pending` 保护（1.6.9）。

    现象（用户 17:54:58）：两台都点了【继续游戏】、已进入新对局，
    但 `finish_restart()` 被「结算保护」挡住 → 永远卡在 重开局 阶段=check。
    """
    import importlib
    for m in ("mj_qijiang_flow", "mj_rongchang_flow",
              "mj_rongchang_yaojibian_flow", "mj_xuezhan_flow"):
        src = importlib.import_module("robot.flows." + m).__loader__.get_source(
            "robot.flows." + m)
        assert "_hu_settle_pending = False" in src,             "%s 点【继续游戏】后要解除结算保护" % m
        assert src.count("_hu_settle_pending = False") >= 3,             "%s 应在 继续游戏/界面已在牌局中/check 三处解除保护" % m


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
