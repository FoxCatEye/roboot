# -*- coding: utf-8 -*-
"""麻将问询顺序：参与者变化后重算（用户 12-29 实测 4 人局）。

现象：
```
18:02:17 麻将默认问询顺序已设置（2 人）：robot_2 → robot_1
… 切到 4 人局（真机 robot_3 / robot_4 加入）后：
18:11:25 [机器人3][庄下] 本机非问询目标（目标=robot_1），本轮不问询
18:11:26 [机器人4][庄对] 本机非问询目标（目标=robot_2），本轮不问询
```
真机其实能识别（机器人4 有「识别到 0 副露，13 张手牌」），
只是问询顺序还是 2 人局的 → 新成员永远「非问询目标」。

运行：python robot/tests/test_mj_order_rebuild.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))


def _mgr(n):
    from robot.knowledge_base import KnowledgeBase
    from robot.manager import RobotManager
    m = RobotManager(knowledge_base=KnowledgeBase())
    for i in range(11, 11 + n):
        m.add_robot(name="R%d" % i, project_id="qijiang_mahjong",
                    emulator_indexes=[i])
    ids = [r.id for r in m.list_robots()]
    m._exec = list(ids)
    m._baoting_check_pending = False
    m._baoting_has = None
    m._baoting_check_ts = 0.0
    m._default_play_order = None
    return m, ids


def test_participant_change_clears_order():
    """参与者从 2 人变 4 人 → 旧顺序作废。"""
    m, ids = _mgr(2)
    m._mj_roles = {ids[0]: "dealer", ids[1]: "up"}
    m._default_play_order = list(ids)
    # 新加入 2 台（真机）
    for i in (13, 14):
        m.add_robot(name="R%d" % i, project_id="qijiang_mahjong",
                    emulator_indexes=[i])
    m._exec = [r.id for r in m.list_robots()]
    m._maybe_finalize_order()
    assert not getattr(m, "_default_play_order", None), \
        "参与者变化后旧顺序必须作废（否则新成员永远非问询目标）"
    assert not getattr(m, "_mj_roles", None), \
        "身份也要重新收（座位/庄家可能都变了）"


def test_participant_change_rebuilds_four():
    """4 人身份齐了 → 重建 4 人顺序（含新成员）。"""
    m, ids = _mgr(2)
    m._mj_roles = {ids[0]: "dealer", ids[1]: "up"}
    m._default_play_order = list(ids)
    for i in (13, 14):
        m.add_robot(name="R%d" % i, project_id="qijiang_mahjong",
                    emulator_indexes=[i])
    m._exec = [r.id for r in m.list_robots()]
    m._maybe_finalize_order()
    all_ids = [r.id for r in m.list_robots()]
    for rid, role in zip(all_ids, ("dealer", "up2", "down", "up")):
        m.report_mj_role(rid, role)
    order = list(getattr(m, "_default_play_order", None) or [])
    assert len(order) == 4, "应重建为 4 人顺序，实际 %r" % (order,)
    assert set(order) == set(all_ids), order


def test_report_mj_role_new_member_clears_order():
    """新成员上报身份 → 旧顺序作废（report_mj_role 内的兜底）。"""
    m, ids = _mgr(2)
    m._mj_roles = {ids[0]: "dealer", ids[1]: "up"}
    m._default_play_order = list(ids)
    m.add_robot(name="R13", project_id="qijiang_mahjong",
                emulator_indexes=[13])
    m._exec = [r.id for r in m.list_robots()]
    new_id = m._exec[-1]
    m.report_mj_role(new_id, "down")
    order = list(getattr(m, "_default_play_order", None) or [])
    assert new_id in order or not order, \
        "新成员上报身份后顺序必须重算（当前 %r）" % (order,)


def test_role_change_clears_order():
    """庄家轮换（身份变化）→ 旧问询顺序作废重算（1.6.11）。"""
    m, ids = _mgr(4)
    m._mj_roles = {ids[0]: "dealer", ids[1]: "up2",
                   ids[2]: "down", ids[3]: "up"}
    m._default_play_order = list(ids)
    m.report_mj_role(ids[2], "dealer")      # 机器人3 变庄家
    assert not getattr(m, "_default_play_order", None),         "身份变化后旧顺序必须作废（否则问询顺序不再庄家优先）"


def test_role_change_clears_baoting_state():
    """庄家轮换清空顺序时，报听状态也要清（1.6.15）。

    否则 _maybe_finalize_order 一直走「有人报听 → set_baoting_play_order」
    （只设 _turn_queue，不设 _default_play_order）→ 门控2 恒 False → 死循环。
    """
    m, ids = _mgr(2)
    m._mj_roles = {ids[0]: "up", ids[1]: "dealer"}
    m._default_play_order = list(ids)
    m._baoting_done = True
    m._baoting_has = True
    m._baoting_phase_active = True
    m._baoting_check_pending = False
    m.report_mj_role(ids[0], "dealer")          # robot_1 变庄家
    assert not m._baoting_done and m._baoting_has is None,         "身份变化后报听状态必须清空"
    assert not m._baoting_phase_active
    m.report_mj_role(ids[1], "up")
    order = list(getattr(m, "_default_play_order", None) or [])
    assert order, "报听状态清掉后应能重建默认顺序"
    assert order[0] == ids[0], order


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
