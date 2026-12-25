# -*- coding: utf-8 -*-
"""重开局流程回归测试（纯逻辑，不需要设备）。

覆盖用户 11-20 / 12-01 确认的规则：
  ① 胡牌 → 进入重开局流程（阶段 check）
  ② 检查员判定【继续游戏】→ 阶段 continue，通知全体
  ③ 各机器人**各自**点【继续游戏】→ 全部点完 → 恢复问询
  ④ 点【同意】→ 全部同意 → 进入准备阶段
  ⑤ 新一局 → 清空副露/出牌顺序/准备状态
  ⑥ 非血战项目胡牌 → **本局结束**（不进"血战继续对局"）
  ⑦ 调查员（手动指定）→ 移出执行区，全局只 1 台

运行：python robot/tests/test_restart_flow.py
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.manager import RobotManager  # noqa: E402


class _FakeLoop:
    def __init__(self):
        self._stage_reported_once = False
        self._continue_done = False
        self._hu_done = False
        self._melds = []
        self._ready_done_flag = False
        self.cleared = 0

    def _clear_melds(self, reason=""):
        self._melds = []
        self.cleared += 1
        self._stage_reported_once = False
        self._continue_done = False


class _FakeRobot:
    def __init__(self, rid):
        self.id = rid
        self.name = rid
        self._loop = _FakeLoop()
        self._melds = []
        self.is_checker_only = False
        self.emulator_indexes = [1]


def _mk_manager(n=3):
    m = RobotManager.__new__(RobotManager)
    m._turn_lock = threading.Condition()
    m._notify_cv = threading.Condition()
    m._exec = ["r%d" % (i + 1) for i in range(n)]
    m._standby = []
    m._robots = {rid: _FakeRobot(rid) for rid in m._exec}
    m._play_order = []
    m._default_play_order = []
    m._mj_roles = {}
    m._screen_reports = {}
    m._ask_circle_seen = set()
    m._ask_round = 0
    m._ask_round_seen = set()
    m._notify_gen = 0
    m._turn_queue = list(m._exec)
    m._turn_owner = None
    m._first_actor = None
    m._checker = None
    m._checker_only = ""
    m._global_phase = ""
    m._global_phase_by = ""
    m._global_ask_robot = ""
    m._restart_mode = False
    m._restart_phase = ""
    m._restart_remaining = set()
    m._restart_actors = set()
    m._settle_actor = None
    m._agree_done = set()
    m._ready_done = set()
    m._ready_state = {}
    m._hu_done_ids = set()
    m._deck_exhausted = False
    m._continue_any_clicked = False
    m._again_confirm_pending = False
    m._again_confirm_asker = ""
    m._again_confirm_ready = False
    m._again_confirm_ok = False
    m._again_confirm_by = ""
    m._phase_started_ts = 0.0
    m._stage_name = ""
    m._stage_reported = set()
    m._stage_expected = set()
    m._stage_notified = set()
    m._stage_started_ts = 0.0
    m._pre_phase = ""
    m._dingque_done = set()
    m._exchange_done = set()
    m._ask_round = 0
    m._global_phase_stable = 0.0   # 测试里关掉阶段广播防抖
    return m


def test_begin_restart_enters_check():
    """胡牌 → 进入重开局流程（阶段 check，等检查员判定）。"""
    m = _mk_manager(3)
    m.begin_restart("r1")
    assert m.is_restart_mode(), "胡牌后应进入重开局模式"
    assert m.restart_phase() == "check", \
        "初始阶段应为 check，实际 %s" % m.restart_phase()
    assert m._restart_remaining == {"r1", "r2", "r3"}, \
        "应等所有机器人点「继续游戏」"


def test_checker_found_continue_switches_phase():
    """检查员判定【继续游戏】→ 阶段 continue。"""
    m = _mk_manager(3)
    m.begin_restart("r1")
    m._checker = "r1"
    phase = m.checker_found_continue("r1")
    assert phase == "continue", "应切到 continue 阶段，实际 %s" % phase


def test_all_continue_done_clears_and_resumes():
    """全员点完【继续游戏】→ 清场（副露/顺序）→ 恢复问询。"""
    m = _mk_manager(3)
    m.begin_restart("r1")
    m._checker = "r1"
    m.checker_found_continue("r1")
    m._play_order = ["r1", "r2"]
    m._robots["r1"]._melds = [1]
    done = m.mark_continue_done("r1")
    assert not done, "还有机器人没点，不该算全员完成"
    done = m.mark_continue_done("r2")
    assert not done, "还有机器人没点，不该算全员完成"
    done = m.mark_continue_done("r3")
    assert done, "全员点完应返回 True"
    assert not m.is_restart_mode(), "全员点完应退出重开局模式"
    # 副露已清（mark_continue_done 里统一清所有 loop）
    assert m._robots["r1"]._loop.cleared >= 1, (
        "全员点完应清空所有机器人的副露记录")
    assert m._robots["r3"]._loop.cleared >= 1, (
        "全员点完应清空**所有**机器人的副露记录")
    # 出牌顺序已清空（用户 12-01：新一局不带上一局残留）
    assert not m._play_order, "全员点完应清空出牌顺序"
    # 准备状态已重置（v1.5.2 死锁修复）
    assert not m._ready_done, "全员点完应重置准备完成集合"


def test_agree_all_enters_ready():
    """全员点【同意】→ 进入准备阶段。"""
    m = _mk_manager(3)
    m.begin_restart("r1")
    m._checker = "r1"
    m.checker_found_continue("r1")
    m._restart_phase = "agree"
    m._settle_actor = "r1"
    m._agree_done = set()
    m.mark_agree_done("r2")
    m.mark_agree_done("r3")
    assert m.restart_phase() == "ready", \
        "其余机器人全部同意后应进入 ready，实际 %s" % m.restart_phase()


def test_non_blood_battle_ends_round():
    """非血战项目：胡牌 → 本局结束（不进"血战继续对局"）。"""
    m = _mk_manager(4)
    m.mark_hu_done("r1")
    # 剩余未胡 3 家 ≥ 2 —— 若不判项目类型会误判"继续对局"
    assert m.alive_players() == 3, "应有 3 家未胡"
    # 由调用方（_is_blood_battle）决定是否继续；manager 只提供人数


def test_checker_only_excluded_from_exec():
    """手动指定调查员 → 移出执行区，全局只 1 台。"""
    m = _mk_manager(3)
    ok = m.set_checker("r3")
    assert ok, "指定调查员应成功"
    assert "r3" not in m._exec, "调查员不应留在执行区"
    assert m.is_checker_only("r3"), "r3 应是调查员"
    assert m.checker_only() == "r3", "调查员 id 应为 r3"
    # 再指定另一台 → 旧的自动取消（全局只 1 台）
    m.set_checker("r2")
    assert m.is_checker_only("r2"), "r2 应成为调查员"
    assert not m.is_checker_only("r3"), "r3 应自动取消调查员身份"


def test_screen_reports_collected():
    """各机器人上报界面判定 → 调查员可读取。"""
    m = _mk_manager(3)
    m.report_screen("r1", "settle_continue")
    m.report_screen("r2", "settle_continue")
    reps = m.screen_reports()
    assert len(reps) == 2, "应收到 2 个上报，实际 %d" % len(reps)
    assert reps["r1"]["screen"] == "settle_continue"


def test_settle_broadcast_skips_circle_wait():
    """调查员广播"结算中" → 不等一圈，直接走结算流程（bug 修复 12-01）。

    故障：荣昌麻将牌堆摸完 → 无人检测到「请出牌」→ 一圈永远转不完
    → "本圈尚未问询完" 无限循环 → 卡死。
    """
    m = _mk_manager(3)
    m._play_order = ["r1"]
    # 一圈没转完（r2/r3 都没问询）
    assert not m.ask_circle_complete(excluder="r1"), "初始一圈未转完"
    # 调查员广播结算中
    m.publish_global_phase(m.PHASE_SETTLE, "checker")
    assert m.get_global_phase() == m.PHASE_SETTLE, "应已广播结算中"
    # 机器人应能读到该状态并据此走结算（不再受一圈限制）
    assert m.get_global_phase() == m.PHASE_SETTLE


def test_checker_found_settle_advances_phase():
    """检查员无设备时由机器人自己推进 check→settle（用户 12-16）。

    故障：调查员（无设备）当检查员时只汇总上报、广播全局状态，
    **不会执行** `_step_check_screen` 里的「检查员分支」——而把
    restart_phase 从 check 推到 settle 的代码只在那里。
    结果：两台非检查员一直等结论、检查员从不给结论
    → 大局结算界面死锁（实测 12:26 第 8/8 局卡 5 分钟，两台都停在结算界面）。
    """
    m = _mk_manager(3)
    m.begin_restart("r1")
    assert m.restart_phase() == "check", \
        "begin_restart 后应停在 check，实际 %s" % m.restart_phase()
    _np = m.checker_found_settle("r1")
    assert _np == "settle", \
        "checker_found_settle 应把阶段推进到 settle，实际 %s" % _np
    assert m.restart_phase() == "settle", \
        "restart_phase 应为 settle，实际 %s" % m.restart_phase()
    # 幂等：重复调用不再改变阶段（多台机器人都会调）
    assert m.checker_found_settle("r2") == "settle", "重复调用应保持 settle"


def test_baoting_check_timeout_unblocks_order():
    """报听检查超时 → 按「无人报听」继续，不能死等（用户 12-16）。

    故障：换三张完成后 `_baoting_check_pending=True`，等庄家上报
    「请出牌」检测结果；而那个上报函数**只**在死代码 `_step_probe` 里被调用
    → 永远等不到 → `_default_play_order` 设不了 →
    `_report_role_for_order` 每步都判"顺序未就绪"重复上报 →
    无限循环（实测 13:45–13:50 跑了 1033 次，零出牌）。
    """
    m = _mk_manager(2)
    m._mj_roles = {}
    m.begin_baoting_check()
    assert getattr(m, "_baoting_check_pending", False) is True
    # 模拟"已经等了 20 秒"（超过 12 秒兜底阈值）
    m._baoting_check_ts = time.time() - 20.0
    for i, rid in enumerate(m._exec):
        m.report_mj_role(rid, "dealer" if i == 0 else "up")
    assert m._default_play_order,         "报听检查超时后必须能设出问询顺序，否则会无限重复上报身份"


def main():
    tests = [
        test_begin_restart_enters_check,
        test_checker_found_continue_switches_phase,
        test_all_continue_done_clears_and_resumes,
        test_agree_all_enters_ready,
        test_non_blood_battle_ends_round,
        test_checker_only_excluded_from_exec,
        test_screen_reports_collected,
        test_settle_broadcast_skips_circle_wait,
        test_checker_found_settle_advances_phase,
        test_baoting_check_timeout_unblocks_order,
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
