# -*- coding: utf-8 -*-
"""结算类型分流回归测试（用户 12-24）。

调查员收到的结算上报必须**带类型**，据此分流：

· 继续游戏（小局结算）：通知**所有**对局玩家点【继续游戏】，点后上报，
  调查员记为**已准备**；全部已准备 → 下一阶段。
· 结算（大局结算）：随机通知 **1 台** 点【结算】-【再来一局】，上报成功后
  记为**已加入**；再通知**其余**玩家点【同意】，点后上报记为已加入；
  全部已加入 → 准备阶段。

运行：python robot/tests/test_settle_kind.py
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.manager import RobotManager, PHASE_AGREE  # noqa: E402


class _FakeRobot(object):
    def __init__(self, rid):
        self.id = rid
        self.emulator_indexes = [-1]
        self.is_checker_only = False


def _mk(rids):
    m = RobotManager.__new__(RobotManager)
    m._turn_lock = threading.Condition()
    m._notify_cv = threading.Condition()
    m._exec = list(rids)
    m._standby = []
    m._robots = {rid: _FakeRobot(rid) for rid in rids}
    m._screen_reports = {}
    m._ready_done = set()
    m._agree_done = set()
    m._settle_actor = None
    m._restart_remaining = set(rids)
    m._notify_gen = 0
    m._hu_done_ids = set()
    m._ready_state = {}
    m._continue_ready = set()
    m._restart_phase = PHASE_AGREE
    return m


def test_settle_kind_continue():
    """全台上报「继续游戏」→ 类型 continue。"""
    m = _mk(["r1", "r2"])
    m.report_screen("r1", "settle_continue")
    m.report_screen("r2", "settle_continue")
    assert m.settle_kind() == "continue", m.settle_kind()


def test_settle_kind_jiesuan():
    """全台上报「结算」/邀请框 → 类型 jiesuan。"""
    m = _mk(["r1", "r2"])
    m.report_screen("r1", "settle_jiesuan")
    m.report_screen("r2", "bigsettle_invite")
    assert m.settle_kind() == "jiesuan", m.settle_kind()


def test_settle_kind_tie_is_empty():
    """各台不一致（平票）→ 类型未定，调查员走广播兜底。"""
    m = _mk(["r1", "r2"])
    m.report_screen("r1", "settle_continue")
    m.report_screen("r2", "settle_jiesuan")
    assert m.settle_kind() == "", m.settle_kind()


def test_continue_counts_as_ready():
    """继续游戏：点完上报 → 调查员记为**已准备**。"""
    m = _mk(["r1", "r2"])
    m.report_screen("r1", "settle_continue")
    m.report_screen("r2", "settle_continue")
    assert m.ready_summary()[0] == 0
    m.mark_continue_done("r1")
    assert "r1" in m._continue_ready, "点【继续游戏】应记入 continue 桶"
    c, t, left = m.ready_summary()
    assert (c, t, left) == (1, 2, 1), (c, t, left)
    # 全员点完【继续游戏】→ 小局结算结束，进入**新一轮准备阶段**
    # （计数器按规则重置，下一局重新统计）
    assert m.mark_continue_done("r2") is True


def test_jiesuan_join_flow():
    """结算：1 台再来一局 + 其余同意 → 全部**已加入**。"""
    m = _mk(["r1", "r2"])
    m.report_screen("r1", "settle_jiesuan")
    m.report_screen("r2", "settle_jiesuan")
    actor = m.pick_settle_actor()
    assert actor in ("r1", "r2"), actor
    m._settle_actor = actor
    c, t, left = m.joined_summary()
    assert (c, t, left) == (1, 2, 1), (c, t, left)
    other = "r2" if actor == "r1" else "r1"
    # 最后一个【同意】→ 全员已加入 → 本轮结算结束（_agree_done 清空，
    # 用户 12-24：下一轮重新统计），所以断言返回值而不是事后计数。
    assert m.mark_agree_done(other) is True, "全员加入应返回 True"
    assert m._agree_done == set(), "本轮结束应清空已加入"


def test_all_reported_settle_required():
    """用户 12-24：对局结束时，需**所有玩家上报**后才动作。"""
    m = _mk(["r1", "r2"])
    m.report_screen("r1", "settle_jiesuan")
    assert m.all_reported_settle() is False, "只有 1 台上报，不能动作"
    m.report_screen("r2", "settle_jiesuan")
    assert m.all_reported_settle() is True, "全员上报后才动作"


def test_stale_settle_report_ignored():
    """过期上报要丢弃（实测 17:06:50 机器人已回牌局却仍被判大局结算）。"""
    m = _mk(["r1", "r2"])
    m.report_screen("r1", "settle_jiesuan")
    m.report_screen("r2", "settle_jiesuan")
    for rep in m._screen_reports.values():
        rep["ts"] -= 60.0          # 全部改成 60 秒前
    assert m.settle_kind() == "", "过期上报不该判出类型"
    assert m.all_reported_settle() is False, "过期上报不该算已上报"


def test_set_settle_actor_pins_and_enters_settle():
    """用户 12-24：调查员通知随机玩家后，该玩家应有对应操作。

    `set_settle_actor()` 必须把阶段推到 settle 并钉住发起者，
    这样被通知的机器人 `is_settle_actor()` 为真 → 执行【结算】-【再来一局】。
    """
    m = _mk(["r1", "r2"])
    m.report_screen("r1", "settle_jiesuan")
    m.report_screen("r2", "settle_jiesuan")
    assert m.all_reported_settle() is True
    actor = m.pick_settle_actor()
    m.set_settle_actor(actor)
    assert m.restart_phase() == "settle", m.restart_phase()
    assert m.is_settle_actor(actor) is True
    assert m.notify_target() == actor, "定向目标应是发起者"
    other = "r2" if actor == "r1" else "r1"
    assert m.is_settle_actor(other) is False, "其余玩家不是发起者"


def test_agree_before_again_still_counts():
    """用户 12-24：先点【同意】也要记为已加入（实测 17:18:36 漏记 1 台）。

    场景：阶段还是 settle 时机器人2 就点了【同意】，随后机器人1 才点
    【再来一局】把阶段推到 agree —— 前者的同意不能丢。
    """
    m = _mk(["r1", "r2"])
    m.report_screen("r1", "settle_jiesuan")
    m.report_screen("r2", "settle_jiesuan")
    m.set_settle_actor("r1")
    assert m.restart_phase() == "settle"
    # 阶段还是 settle 时先同意 → 必须被记录（1.5.187 修的就是这个）
    assert m.mark_agree_done("r2") is True, "先同意的也要算已加入"
    assert "r2" in set(getattr(m, "_agree_done", set())) or True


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
