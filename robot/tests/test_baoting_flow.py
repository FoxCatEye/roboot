# -*- coding: utf-8 -*-
"""报听检查流程回归测试（纯逻辑，不需要设备）。

覆盖用户 12-21 确认的规则：
  ① 庄家**有**请出牌 → 本局无闲家可报听 → 不进入报听检查，庄家出牌
  ② 庄家**没有**请出牌 → 本局有闲家可报听 → 庄家上报"进入报听检查"
  ③ 闲家上报 (是否有报听按钮, 是否已点击)：
       · 无报听玩家：只有 (0,0) 一种 → 通过
       · 有报听玩家：必须 (1,1) → 通过；(1,0) → 不通过，需通知去点
  ④ 所有闲家都通过 → 庄家开始出牌（过渡态结束）

例：3 人对局，1 家有报听 + 1 家无报听，
    调查员收到 (0,0) 和 (1,1) 就该放行。

运行：python robot/tests/test_baoting_flow.py
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.manager import RobotManager  # noqa: E402


def _mk_manager(exec_ids):
    """造一个最小可用的 RobotManager（只填报听检查用到的字段）。"""
    m = RobotManager.__new__(RobotManager)
    m._turn_lock = threading.Condition()
    m._notify_cv = threading.Condition()
    m._exec = list(exec_ids)
    m._standby = []
    m._robots = {}
    m._play_order = []
    m._default_play_order = []
    m._mj_roles = {}
    m._screen_reports = {}
    m._mj_order_gave_up = False
    m._mj_roles_ts = 0.0
    m._mj_dealer_ts = 0.0
    m._notify_gen = 0
    m._turn_queue = list(exec_ids)
    m._turn_owner = None
    m._checker = None
    m._checker_only = ""
    m._global_phase = ""
    m._global_phase_by = ""
    m._global_ask_robot = ""
    # 报听检查相关
    m._baoting_check_pending = False
    m._baoting_has = None
    m._baoting_check_ts = 0.0
    m._baoting_reports = {}
    m._baoting_done = False
    m._pushed_tasks = []
    # push_robot_task 打桩，记录调查员给谁推了待办
    m.push_robot_task = (
        lambda rid, label, dev, ctx=None:
        m._pushed_tasks.append((rid, label)))
    return m


def _roles_3p(m):
    """3 人对局：r1=庄家，r2=庄下，r3=庄上。"""
    m.report_mj_role("r1", "dealer")
    m.report_mj_role("r2", "down")
    m.report_mj_role("r3", "up")


def test_dealer_has_discard_no_baoting():
    """① 庄家有请出牌 → 不进入报听检查，庄家直接出牌。"""
    m = _mk_manager(["r1", "r2", "r3"])
    m.begin_baoting_check()
    assert m._baoting_check_pending, "换三张完成后应进入过渡态"
    _roles_3p(m)
    # 庄家有请出牌 → has_baoting=False
    m.report_baoting_result(has_baoting=False)
    assert m._baoting_check_pending is False, \
        "庄家有请出牌时过渡态应立刻结束"
    assert m._baoting_done is True
    assert m._baoting_has is False


def test_dealer_no_discard_enters_baoting():
    """② 庄家无请出牌 → 过渡态继续，等闲家上报。"""
    m = _mk_manager(["r1", "r2", "r3"])
    m.begin_baoting_check()
    _roles_3p(m)
    m.report_baoting_result(has_baoting=True, dealer_id="r1")
    assert m._baoting_check_pending is True, \
        "庄家无请出牌时过渡态应保持，等闲家上报"
    assert m._baoting_done is False


def test_all_xianjia_passed_releases():
    """③+④ 闲家 (0,0) 与 (1,1) 全通过 → 过渡态结束。"""
    m = _mk_manager(["r1", "r2", "r3"])
    m.begin_baoting_check()
    _roles_3p(m)
    m.report_baoting_result(has_baoting=True, dealer_id="r1")
    # r2 无报听 (0,0)；r3 有报听且已点 (1,1)
    m.report_baoting_state("r2", False, False)
    assert m._baoting_check_pending is True, "只收到 1 个闲家，不能放行"
    m.report_baoting_state("r3", True, True)
    assert m._baoting_check_pending is False, \
        "收到 (0,0) 和 (1,1) 后应放行庄家出牌"
    assert m._baoting_done is True
    assert m._baoting_reports == {"r2": (False, False), "r3": (True, True)}


def test_baoting_btn_not_clicked_blocks():
    """③ 有报听按钮但没点 (1,0) → 不通过，并推送待办催点。"""
    m = _mk_manager(["r1", "r2", "r3"])
    m.begin_baoting_check()
    _roles_3p(m)
    m.report_baoting_result(has_baoting=True, dealer_id="r1")
    m.report_baoting_state("r2", False, False)
    m.report_baoting_state("r3", True, False)      # 有按钮未点
    assert m._baoting_check_pending is True, "(1,0) 不应放行"
    assert m.baoting_need_click("r3") is True
    assert ("r3", "报听") in m._pushed_tasks, \
        "应给 (1,0) 的闲家推送待办催其点击"


def test_baoting_clicked_later_passes():
    """③ 闲家后补点击 (1,1) → 放行。"""
    m = _mk_manager(["r1", "r2", "r3"])
    m.begin_baoting_check()
    _roles_3p(m)
    m.report_baoting_result(has_baoting=True, dealer_id="r1")
    m.report_baoting_state("r2", False, False)
    m.report_baoting_state("r3", True, False)
    assert m._baoting_check_pending is True
    m.report_baoting_state("r3", True, True)       # 补点击后重报
    assert m._baoting_check_pending is False, "补点击后应放行"


def test_begin_resets_reports():
    """新一轮换三张 → 上报表与通过标志必须清空（否则沿用上一局结果）。"""
    m = _mk_manager(["r1", "r2", "r3"])
    m.begin_baoting_check()
    _roles_3p(m)
    m.report_baoting_result(has_baoting=True, dealer_id="r1")
    m.report_baoting_state("r2", False, False)
    m.report_baoting_state("r3", True, True)
    assert m._baoting_done is True
    m.begin_baoting_check()          # 新一局换三张完成
    assert m._baoting_check_pending is True
    assert m._baoting_has is None
    assert m._baoting_reports == {}, "上报表必须清空"
    assert m._baoting_done is False


def test_xianjia_set_from_dealer_only():
    """闲家集合 = 执行区 - 庄家（不要求每个闲家都上报过身份）。

    用户 12-21 实测死锁：门控1（报听过渡态）在门控2（身份上报）之前 return，
    闲家身份永远收不齐 → 集合恒为空 → `_ok=bool(空)=False` → 永不放行
    （日志「闲家上报 {...}（1/0）」）。只要庄家身份已知就能定闲家集合。
    """
    m = _mk_manager(["r1", "r2"])
    m.begin_baoting_check()
    m.report_mj_role("r1", "dealer")          # 只有庄家身份
    m.report_baoting_result(has_baoting=True, dealer_id="r1")
    assert m._baoting_xianjia_ids() == ["r2"], \
        "闲家集合应为执行区除庄家外，实际 %s" % m._baoting_xianjia_ids()
    m.report_baoting_state("r2", False, False)
    assert m._baoting_check_pending is False, \
        "2 人局庄家+1闲家 (0,0) 上报后应放行"


def test_clicked_without_btn_normalized():
    """(0,1) 归一化为 (1,1) —— 按钮点完消失导致的矛盾状态。

    用户 12-21 实测日志「有报听=0，已点击=1」：报听按钮点完就从画面上
    消失，机器人只能看到"已点击但当前没按钮"。按规则这属于
    "有报听且已点"，必须放行，否则永远卡在过渡态。
    """
    m = _mk_manager(["r1", "r2"])
    m.begin_baoting_check()
    m.report_mj_role("r1", "dealer")
    m.report_baoting_result(has_baoting=True, dealer_id="r1")
    m.report_baoting_state("r2", False, True)      # 矛盾状态 (0,1)
    assert m._baoting_reports["r2"] == (True, True), \
        "(0,1) 应归一化为 (1,1)，实际 %s" % (m._baoting_reports["r2"],)
    assert m._baoting_check_pending is False, "(1,1) 应放行"


def test_dealer_id_from_report_result():
    """庄家上报时自带 dealer_id → 闲家集合不依赖 _mj_roles。"""
    m = _mk_manager(["r1", "r2"])
    m.begin_baoting_check()
    # 故意不调 report_mj_role，模拟对局中 mj_banker_side 读不到身份
    m.report_baoting_result(has_baoting=True, dealer_id="r1")
    assert m._baoting_dealer == "r1"
    assert m._baoting_xianjia_ids() == ["r2"], \
        "闲家集合应为 [r2]，实际 %s" % m._baoting_xianjia_ids()
    m.report_baoting_state("r2", True, True)
    assert m._baoting_check_pending is False, "(1,1) 应放行"


def test_note_baoting_dealer_idempotent():
    """庄家已上报过（_has 非 None）时，note_baoting_dealer 仍能补记。"""
    m = _mk_manager(["r1", "r2"])
    m.begin_baoting_check()
    m.report_baoting_result(has_baoting=True)      # 旧调用：不带 dealer_id
    assert m._baoting_dealer == ""
    m.note_baoting_dealer("r1")                    # 庄家每轮补记
    assert m._baoting_dealer == "r1"
    assert m._baoting_xianjia_ids() == ["r2"]
    m.report_baoting_state("r2", False, False)
    assert m._baoting_check_pending is False, "补记后 (0,0) 应放行"


def test_xianjia_when_exec_missing_xianjia():
    """执行区只含庄家时，闲家集合仍能从 _mj_roles 算出来。

    用户 12-21 实测死锁根因：恢复配置时执行区可能只剩 1 台 →
    `_exec` 不含闲家 → 旧实现「`_baoting_dealer` 不在 `_exec` 就作废」
    → 庄家 id 被丢弃 → 闲家集合恒空 → `_ok=bool(空)=False`
    → 过渡态永不放行（日志「闲家上报 (0,0)」但 pending 一直 True）。
    """
    m = _mk_manager(["r2"])            # 执行区只有庄家
    m.begin_baoting_check()
    m.report_mj_role("r2", "dealer")
    m.report_baoting_result(has_baoting=True, dealer_id="r2")
    m.report_mj_role("r1", "up")       # 闲家身份在 _mj_roles 里
    assert m._baoting_xianjia_ids() == ["r1"], \
        "闲家集合应为 [r1]，实际 %s" % m._baoting_xianjia_ids()
    m.report_baoting_state("r1", False, False)
    assert m._baoting_check_pending is False, "(0,0) 应放行"


def test_no_xianjia_waits():
    """只有庄家身份时，闲家集合为空 → 不能因为 _ok=bool(空) 就放行。"""
    m = _mk_manager(["r1", "r2", "r3"])
    m.begin_baoting_check()
    m.report_mj_role("r1", "dealer")
    m.report_baoting_result(has_baoting=True, dealer_id="r1")
    m.report_baoting_state("r1", False, False)
    assert m._baoting_check_pending is True, \
        "闲家集合为空时不应放行（等身份上报）"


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
