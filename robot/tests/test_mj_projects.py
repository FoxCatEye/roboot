# -*- coding: utf-8 -*-
"""麻将各项目规则判定回归测试（步骤 4a，纯逻辑不需要设备）。

每个麻将项目**独立文件**（用户 12-01：不要放到一起），本测试验证
各项目的规则开关互不串味：

  綦江麻将      fanji=True,  baoting=False, blood=False, dingque=False
  荣昌麻将      fanji=False, baoting=True,  blood=False, dingque=False
  荣昌幺鸡变    fanji=False, baoting=True,  blood=False, dingque=False
  血战麻将      fanji=False, baoting=False, blood=True,  dingque=None(按人数)

运行：python robot/tests/test_mj_projects.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.projects import get_handler, handler_implements, _HANDLERS  # noqa
from robot.projects.base import HandlerContext  # noqa


class _FakeKB(object):
    id = ""
    rules = {}
    strategy = {}


class _FakeLoop(object):
    robot = None
    scheduler = None
    poco_game = None
    kb = _FakeKB()
    _use_poco = True

    def _effective_rules(self):
        return {}

    _n = 3

    def _player_count(self):
        return self._n


def _flag(pid, name):
    h = get_handler(pid)
    assert h is not None, "handler %s 应已注册" % pid
    return h.rule_flag(HandlerContext(_FakeLoop()), name)


def test_all_projects_registered():
    """5 个项目都注册（幺地人 + 4 个麻将）。"""
    for pid in ("yaodiren", "qijiang_mahjong", "rongchang_mahjong",
                "rongchang_yaojibian", "xuezhan_mahjong"):
        assert get_handler(pid) is not None, "%s 应已注册" % pid


def test_mahjong_handlers_implement_rule_flag():
    """4 个麻将 handler 都实现了 rule_flag。"""
    for pid in ("qijiang_mahjong", "rongchang_mahjong",
                "rongchang_yaojibian", "xuezhan_mahjong"):
        h = get_handler(pid)
        assert handler_implements(h, "rule_flag"), \
            "%s 应实现 rule_flag" % pid


def test_qijiang_flags():
    """綦江麻将：番鸡 True，报听/血战/定缺 False。"""
    assert _flag("qijiang_mahjong", "fanji_flow") is True, "綦江应有番鸡"
    assert _flag("qijiang_mahjong", "baoting") is False, "綦江无报听"
    assert _flag("qijiang_mahjong", "blood_battle") is False, "綦江无血战"
    assert _flag("qijiang_mahjong", "dingque") is False, "綦江无定缺"


def _flag_n(pid, name, n):
    """指定人数下的规则开关。"""
    h = get_handler(pid)
    loop = _FakeLoop()
    loop._n = n
    return h.rule_flag(HandlerContext(loop), name)


def test_rongchang_flags():
    """荣昌麻将：报听 True；血战按人数（3/4 人血战，2 人普通）。"""
    assert _flag("rongchang_mahjong", "baoting") is True, "荣昌应有报听"
    assert _flag("rongchang_mahjong", "fanji_flow") is False, "荣昌无番鸡"
    assert _flag("rongchang_mahjong", "dingque") is False, "荣昌无定缺"
    # **血战按人数**（用户 12-01：荣昌也是血战类型）
    assert _flag_n("rongchang_mahjong", "blood_battle", 2) is False,         "荣昌 2 人不应血战"
    assert _flag_n("rongchang_mahjong", "blood_battle", 3) is True,         "荣昌 3 人应是血战"
    assert _flag_n("rongchang_mahjong", "blood_battle", 4) is True,         "荣昌 4 人应是血战"


def test_rongchang_yaojibian_flags():
    """荣昌幺鸡变：报听 True + 幺鸡万能。"""
    assert _flag("rongchang_yaojibian", "baoting") is True, "幺鸡变应有报听"
    assert _flag("rongchang_yaojibian", "fanji_flow") is False, "无番鸡"
    assert _flag("rongchang_yaojibian", "wildcard_yaoji") is True, \
        "幺鸡变应有万能幺鸡"


def test_xuezhan_flags():
    """血战麻将：血战 True，番鸡/报听 False，定缺交回框架按人数判。"""
    assert _flag("xuezhan_mahjong", "blood_battle") is True, "血战应有血战"
    assert _flag("xuezhan_mahjong", "fanji_flow") is False, "无番鸡"
    assert _flag("xuezhan_mahjong", "baoting") is False, "无报听"
    assert _flag("xuezhan_mahjong", "dingque") is None, \
        "定缺应按人数判断（返回 None 交回框架）"


def test_projects_isolated():
    """各项目互不串味：番鸡只在綦江，报听只在荣昌系。"""
    fanji = [pid for pid in ("qijiang_mahjong", "rongchang_mahjong",
                             "rongchang_yaojibian", "xuezhan_mahjong")
             if _flag(pid, "fanji_flow") is True]
    assert fanji == ["qijiang_mahjong"], \
        "只有綦江有番鸡，实际 %s" % fanji

    baoting = [pid for pid in ("qijiang_mahjong", "rongchang_mahjong",
                               "rongchang_yaojibian", "xuezhan_mahjong")
               if _flag(pid, "baoting") is True]
    assert baoting == ["rongchang_mahjong", "rongchang_yaojibian"], \
        "只有荣昌系有报听，实际 %s" % baoting

    # 血战类型：血战麻将（恒 True）+ 荣昌系（3/4 人时 True）
    blood3 = [pid for pid in ("qijiang_mahjong", "rongchang_mahjong",
                              "rongchang_yaojibian", "xuezhan_mahjong")
              if _flag_n(pid, "blood_battle", 3) is True]
    assert blood3 == ["rongchang_mahjong", "rongchang_yaojibian",
                      "xuezhan_mahjong"],         "3 人时血战类型应含荣昌系+血战，实际 %s" % blood3
    blood2 = [pid for pid in ("qijiang_mahjong", "rongchang_mahjong",
                              "rongchang_yaojibian", "xuezhan_mahjong")
              if _flag_n(pid, "blood_battle", 2) is True]
    assert blood2 == ["xuezhan_mahjong"],         "2 人时只有血战麻将血战，实际 %s" % blood2


def test_only_qijiang_has_fanji_flow():
    """只有綦江实现 run_fanji_flow / on_hu（番鸡流程隔离）。"""
    qj = get_handler("qijiang_mahjong")
    assert handler_implements(qj, "run_fanji_flow"),         "綦江应实现 run_fanji_flow"
    assert handler_implements(qj, "on_hu"), "綦江应实现 on_hu"
    for pid in ("rongchang_mahjong", "rongchang_yaojibian",
                "xuezhan_mahjong"):
        h = get_handler(pid)
        assert not handler_implements(h, "run_fanji_flow"),             "%s 不应实现番鸡流程" % pid
        assert not handler_implements(h, "on_hu"),             "%s 不应实现番鸡 on_hu" % pid


def test_fanji_animation_config():
    """綦江番鸡参数（动画 3 秒 / 重试 6 次）。"""
    qj = get_handler("qijiang_mahjong")
    assert qj.FANJI_ANIMATION_SEC == 3.0
    assert qj.FANJI_FIND_RETRY == 6
    assert qj.FANJI_FIND_INTERVAL == 0.5


def test_baoting_flow_isolated():
    """报听流程只在荣昌系实现（baoting_flow 隔离）。"""
    for pid in ("rongchang_mahjong", "rongchang_yaojibian"):
        h = get_handler(pid)
        assert handler_implements(h, "try_baoting"),             "%s 应实现 try_baoting（报听流程）" % pid
    for pid in ("qijiang_mahjong", "xuezhan_mahjong"):
        h = get_handler(pid)
        assert not handler_implements(h, "try_baoting"),             "%s 不应实现报听流程" % pid


def test_baoting_threshold():
    """报听阈值 0.80 + 互斥半径 40（防误判「胡」）。"""
    for pid in ("rongchang_mahjong", "rongchang_yaojibian"):
        h = get_handler(pid)
        assert h.BAOTING_THRESHOLD == 0.80, "阈值应为 0.80"
        assert h.BAOTING_CONFLICT_RADIUS == 40, "互斥半径应为 40"


def test_blood_battle_flow_isolated():
    """血战继续判定只在血战类型实现（blood_battle_flow 隔离）。"""
    for pid in ("xuezhan_mahjong", "rongchang_mahjong",
                "rongchang_yaojibian"):
        h = get_handler(pid)
        assert handler_implements(h, "should_continue_blood_battle"),             "%s 应实现 should_continue_blood_battle" % pid
    h = get_handler("qijiang_mahjong")
    assert not handler_implements(h, "should_continue_blood_battle"),         "綦江不应实现血战继续判定"


def test_blood_min_alive():
    """血战继续规则：剩余未胡 >= 2。"""
    for pid in ("xuezhan_mahjong", "rongchang_mahjong",
                "rongchang_yaojibian"):
        h = get_handler(pid)
        assert h.BLOOD_MIN_ALIVE == 2, "应为 2"


def test_dingque_only_xuezhan():
    """定缺决策只在血战麻将实现。"""
    h = get_handler("xuezhan_mahjong")
    assert handler_implements(h, "choose_dingque_suit"),         "血战应实现定缺决策"
    for pid in ("qijiang_mahjong", "rongchang_mahjong",
                "rongchang_yaojibian"):
        assert not handler_implements(
            get_handler(pid), "choose_dingque_suit"),             "%s 不应实现定缺决策" % pid


def test_mahjong_flow_mixin():
    """麻将通用流程（换三张/定缺/报听回合）4 个项目都有。"""
    for pid in ("qijiang_mahjong", "rongchang_mahjong",
                "rongchang_yaojibian", "xuezhan_mahjong"):
        h = get_handler(pid)
        for m in ("step_exchange", "step_dingque", "step_baoting"):
            assert handler_implements(h, m),                 "%s 应实现 %s（麻将通用流程）" % (pid, m)
    # 幺地人不该有麻将流程
    h = get_handler("yaodiren")
    for m in ("step_exchange", "step_dingque", "step_baoting"):
        assert not handler_implements(h, m),             "幺地人不应实现 %s" % m


def test_yaodiren_has_no_rule_flag():
    """幺地人没实现 rule_flag（麻将专属能力，不串味）。"""
    h = get_handler("yaodiren")
    assert not handler_implements(h, "rule_flag"), \
        "幺地人不应实现麻将的 rule_flag"


def _fake_provider(hand, raised_idx):
    """构造一个不连设备的 provider，手牌/坐标由参数给出。"""
    from robot.poco_game_provider import PocoGameProvider
    p = PocoGameProvider.__new__(PocoGameProvider)
    p._screen_w, p._screen_h = 2340, 1080
    BASE, UP = 869, 755      # 未提起 / 已提起 的 y（实测）
    nodes = [{"code": c, "center": (x, UP if i in raised_idx else BASE)}
             for i, (c, x) in enumerate(hand)]
    p._self_hand_tiles = lambda root=None: nodes
    p._hand_code = lambda n: n["code"]
    p._node_center = lambda n: n["center"]
    p._dump = lambda root=None: {"fake": True}
    return p


_HAND = [("1筒", 200), ("2筒", 380), ("5筒", 570), ("9筒", 760),
         ("1条", 950), ("3条", 1140), ("7条", 1330), ("2万", 1520),
         ("5万", 1710), ("8万", 1900), ("6筒", 2090), ("4条", 2280),
         ("9万", 2470)]


def test_exchange_plan_selects_three_same_suit():
    """换三张：没选牌时要选 3 张**同花色**（用户 12-16）。

    实测死循环根因：换三张面板要求先选 3 张同花色牌，确定才生效；
    原实现假设「游戏已预选好」，点确定只有按下动画 → 76 秒连点 66 次
    → 打乱游戏状态机 → 两台死锁。
    """
    p = _fake_provider(_HAND, set())
    clicks, _det = p.mj_exchange_plan(root={"fake": True})
    assert len(clicks) == 3, "应选 3 张，实际 %d" % len(clicks)


def test_exchange_plan_noop_when_ready():
    """已选好 3 张同花色 → 不应再点击（否则会把选中的点掉）。"""
    p = _fake_provider(_HAND, {0, 1, 2})
    clicks, det = p.mj_exchange_plan(root={"fake": True})
    assert len(clicks) == 0, "已选好不该再点，实际 %d 次（%s）" % (
        len(clicks), det)


def test_exchange_plan_fills_missing():
    """已提起 2 张同花色 → 只补选 1 张，不把已选的 2 张点掉。"""
    p = _fake_provider(_HAND, {0, 1})
    clicks, det = p.mj_exchange_plan(root={"fake": True})
    assert len(clicks) == 1, "应只补选 1 张，实际 %d 次（%s）" % (
        len(clicks), det)


def test_exchange_plan_clears_mixed_suits():
    """已提起的牌花色混杂 → 全部点回后重选 3 张同花色。"""
    p = _fake_provider(_HAND, {0, 4})       # 筒 + 条
    clicks, _det = p.mj_exchange_plan(root={"fake": True})
    assert len(clicks) == 5, "2 张点回 + 3 张重选 = 5，实际 %d" % len(clicks)


def test_step_inner_calls_try_baoting():
    """真实流程 `_step_inner` 必须调用 `_try_baoting`（用户 12-16）。

    故障：12-10 取消 `_step_probe` 后，点「报叫」的逻辑只留在那个死方法里
    （生产代码从未调用它），而 `_step_inner` 只处理"已报听则不出牌"，
    **从不点报叫** → 实测 12:55 / 13:20 两台卡在「等待玩家报听中 / 报叫」
    界面，5.5 分钟刷 11.5 万条「暂未轮到我出牌」。
    """
    import inspect
    from robot.flows.mj_rongchang_flow import RongchangFlow
    src = inspect.getsource(RongchangFlow._step_inner)
    assert "_try_baoting" in src, \
        "_step_inner 必须调用 _try_baoting，否则报听（报叫）界面会卡死"
    assert "_need_baoting" in src, \
        "_step_inner 里应先用 _need_baoting() 判断项目是否启用报听"


def test_step_body_handles_baoting_transition():
    """真实流程 `_step_body` 必须调用 `_handle_baoting_check_transition`（用户 12-16）。

    故障：该处理只存在于死代码 `_step_probe`（生产代码从不调用）→
    换三张完成后 `_baoting_check_pending` 永远等不到庄家的
    「请出牌」结果 → `_default_play_order` 设不了 →
    `_report_role_for_order` 无限重复上报（实测 1033 次，零出牌）。
    """
    import inspect
    from robot.flows.mj_rongchang_flow import RongchangFlow
    src = inspect.getsource(RongchangFlow.run)
    assert "_handle_baoting_check_transition" in src,         "_step_body 必须处理报听检查过渡态，否则问询顺序永远设不了"


def test_settlement_guard_handles_jiesuan():
    """兜底保护必须处理「结算」按钮（用户 12-16）。

    故障：`_poco_settlement_guard` 只处理「继续游戏」「同意」，
    **漏了「结算」** → 机器人把大局结算界面当成牌局：
    把结算面板展示的胡牌读成「5 副露 0 张手牌」（条6x3 x5），
    每步都判「手牌 0 张，本轮不决策」→ 死循环刷屏，
    三台同时卡在「您赢了 / 结算」界面 5 分钟以上，谁也不点【结算】。
    """
    import inspect
    from robot.robot_main import RobotLoop
    src = inspect.getsource(RobotLoop._poco_settlement_guard)
    assert "SCREEN_SETTLE_JIESUAN" in src,         "_poco_settlement_guard 必须处理 SCREEN_SETTLE_JIESUAN（结算按钮）"
    assert "checker_found_settle" in src,         "结算分支应推进重开局流程（checker_found_settle）"


def main():
    tests = [
        test_all_projects_registered,
        test_mahjong_handlers_implement_rule_flag,
        test_qijiang_flags,
        test_rongchang_flags,
        test_rongchang_yaojibian_flags,
        test_xuezhan_flags,
        test_projects_isolated,
        test_only_qijiang_has_fanji_flow,
        test_fanji_animation_config,
        test_baoting_flow_isolated,
        test_baoting_threshold,
        test_blood_battle_flow_isolated,
        test_blood_min_alive,
        test_dingque_only_xuezhan,
        test_mahjong_flow_mixin,
        test_yaodiren_has_no_rule_flag,
        test_exchange_plan_selects_three_same_suit,
        test_exchange_plan_noop_when_ready,
        test_exchange_plan_fills_missing,
        test_exchange_plan_clears_mixed_suits,
        test_step_inner_calls_try_baoting,
        test_step_body_handles_baoting_transition,
        test_settlement_guard_handles_jiesuan,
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
