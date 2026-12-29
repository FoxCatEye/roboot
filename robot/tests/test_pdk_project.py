# -*- coding: utf-8 -*-
"""跑得快（PDK）项目处理器回归测试（步骤 5a，纯逻辑不需要设备）。

覆盖：
  ① handler 已注册且实现 choose_play
  ② 空手牌 → 返回 []
  ③ 无 loop → 返回 None（回落）
  ④ 首出能选出一手牌（简单手牌）
  ⑤ 幺地人/麻将不实现 choose_play（不串味）

运行：python robot/tests/test_pdk_project.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.projects import get_handler, handler_implements  # noqa: E402
from robot.projects.base import HandlerContext  # noqa: E402


class _FakeKB(object):
    id = "pdk_paodekuai"


class _FakePoco(object):
    def _dump(self):
        return {}

    def pdk_opponent_counts(self, root=None):
        return {}

    def pdk_recorder(self, root=None):
        return {}


class _FakeLoop(object):
    robot = None
    scheduler = None
    poco_game = _FakePoco()
    kb = _FakeKB()
    _use_poco = True

    def __init__(self):
        self.logs = []

    def _emit_log(self, level, msg):
        self.logs.append((level, msg))

    def _emit_log_throttled(self, level, msg, key="", interval=10.0):
        self.logs.append((level, msg))


def test_registered():
    """PDK handler 已注册且实现 choose_play。"""
    h = get_handler("pdk_paodekuai")
    assert h is not None, "pdk_paodekuai 应已注册"
    assert handler_implements(h, "choose_play"), "应实现 choose_play"


def test_empty_cards_returns_empty():
    """空手牌 → []。"""
    h = get_handler("pdk_paodekuai")
    ctx = HandlerContext(_FakeLoop())
    assert h.choose_play(ctx, [], None) == [], "空手牌应返回 []"


def test_no_loop_returns_none():
    """HandlerContext(loop=None) → None（由框架回落）。"""
    h = get_handler("pdk_paodekuai")
    ctx = HandlerContext(None)
    assert ctx.loop is None
    assert h.choose_play(ctx, [], None) is None, \
        "loop 为 None 时应返回 None"


def test_first_play_picks_something():
    """首出（last=None）应能选出合法的一手牌。"""
    h = get_handler("pdk_paodekuai")
    # 3=rank3 ... 简单给 4 张不同点数
    cards = [("spade", 3, "t1", (0, 0)),
             ("heart", 4, "t2", (0, 0)),
             ("club", 5, "t3", (0, 0)),
             ("diamond", 6, "t4", (0, 0))]
    got = h.choose_play(HandlerContext(_FakeLoop()), cards, None)
    assert got is not None, "首出不应返回 None"
    assert isinstance(got, list) and len(got) >= 1, \
        "首出应至少选出一张，实际 %s" % (got,)


def test_step_migrated():
    """跑得快流程主体（step）已迁到 projects/pdk.py（步骤 5b）。"""
    h = get_handler("pdk_paodekuai")
    assert handler_implements(h, "step"), "跑得快应实现 step"


def test_step_safe_with_empty_poco():
    """step 在空 dump 下安全返回（不抛异常）。"""
    h = get_handler("pdk_paodekuai")
    ctx = HandlerContext(_FakeLoop())
    r = h.step(ctx)
    assert r is None or isinstance(r, object), "应安全返回"


def test_only_pdk_implements_step():
    """只有跑得快实现 step（不串味，其他项目走原逻辑）。"""
    for pid in ("yaodiren", "qijiang_mahjong", "rongchang_mahjong",
                "rongchang_yaojibian", "xuezhan_mahjong"):
        h = get_handler(pid)
        assert not handler_implements(h, "step"),             "%s 不应实现跑得快的 step" % pid


def test_step_uses_loop_not_self():
    """step 必须从 loop 取 poco_game/_use_poco（bug 修复 12-02）。

    故障：机械搬运时写成 getattr(self, "poco_game") —— self 是 handler，
    恒为 None → 即使配置是 Poco 模式也误报"仅支持 Poco 模式"，
    导致跑得快完全不工作。
    """
    h = get_handler("pdk_paodekuai")

    class _Poco(object):
        def _dump(self):
            return {}

    class _Loop(object):
        robot = None
        scheduler = None
        poco_game = _Poco()
        kb = None
        _use_poco = True          # Poco 模式

        def __init__(self):
            self.logs = []

        def _emit_log(self, lvl, msg):
            self.logs.append(msg)

        def _emit_log_throttled(self, lvl, msg, key="", interval=10.0):
            self.logs.append(msg)

    lp = _Loop()
    h.step(HandlerContext(lp))
    assert not any("仅支持 Poco" in x for x in lp.logs),         "Poco 模式下不应误报'仅支持 Poco'，实际日志 %s" % lp.logs


def test_step_no_poco_still_warns():
    """非 Poco 模式仍应提示（不能把检查丢掉）。"""
    h = get_handler("pdk_paodekuai")

    class _Loop(object):
        robot = None
        scheduler = None
        poco_game = None
        kb = None
        _use_poco = False

        def __init__(self):
            self.logs = []

        def _emit_log(self, lvl, msg):
            self.logs.append(msg)

        def _emit_log_throttled(self, lvl, msg, key="", interval=10.0):
            self.logs.append(msg)

    lp = _Loop()
    h.step(HandlerContext(lp))
    assert any("仅支持 Poco" in x for x in lp.logs),         "非 Poco 模式应提示，实际日志 %s" % lp.logs


def test_other_projects_do_not_implement():
    """幺地人/麻将不实现 choose_play（不串味）。"""
    for pid in ("yaodiren", "qijiang_mahjong", "rongchang_mahjong",
                "rongchang_yaojibian", "xuezhan_mahjong"):
        h = get_handler(pid)
        assert not handler_implements(h, "choose_play"), \
            "%s 不应实现跑得快的 choose_play" % pid


def test_pdk_step_handles_settle_screen():
    """跑得快 `step()` 必须处理结算界面（用户 12-16）。

    故障：`step()` 遇到「胜利/失败」结算面板时直接走到
    `pdk_is_card_game(root)` → False → `return None`，
    没人点【返回】→ 两台都判「等待其他玩家出牌」
    → 大局结算卡死 5 分钟以上（实测 15:45，第 12/12 局）。
    麻将的 `_step_settle` 只认麻将模板，跑得快的
    `Next/Back/OneGame` 完全不同，必须单独处理。
    """
    import inspect
    from robot.projects.pdk import PdkHandler
    src = inspect.getsource(PdkHandler.step)
    assert "pdk_settle_action" in src,         "pdk.step 必须调用 pdk_settle_action 点结算按钮"
    assert "settle_jiesuan" in src,         "pdk.step 必须识别结算类界面"


def test_step_body_closes_gps_before_restart():
    """`_step_body` 必须在**重开局流程之前**关 GPS「距离显示」弹窗（用户 12-16）。

    故障：弹窗盖住整块牌桌。原来只有 `pdk.step()` / 麻将前置阶段里关它，
    而重开局模式下走 `_step_restart()`，**根本到不了那些地方**
    → 弹窗一直挡着 → 两台都判「等待结算方点结算/再来一局」→ 卡死
    （实测新房间 504220 第 0/12 局，X 按钮就在右上角却没人点）。
    """
    import inspect
    from robot.robot_main import RobotLoop
    # 用户 12-25：跑得快已完全独立 —— GPS 弹窗关闭在跑得快自己的
    # `_pdk_room_flow()` 里，不再依赖麻将的 `_step_body_impl`。
    src = inspect.getsource(RobotLoop._pdk_room_flow)
    assert "gps_popup_close_center" in src,         "_pdk_room_flow 必须关 GPS 弹窗（否则结算流程被弹窗卡死）"


def test_step_body_handles_pdk_settle_buttons():
    """`_step_body` 必须处理跑得快结算按钮（用户 12-16）。

    故障：跑得快小局结算按钮是 `PDKOverSinglePanel/Btns/Next`（继续游戏）、
    `Back`（返回），大局是 `PKAllOverPanel/Btns/OneGame`（再来一局）——
    与麻将模板完全不同。麻将的 `_step_continue` / `_step_settle` 认不到，
    重开局模式下两台都卡在「阶段=continue」互相等（实测 16:10）。
    """
    import inspect
    from robot.robot_main import RobotLoop
    # 用户 12-25：跑得快结算按钮在独立流程 `_pdk_room_flow()` 里处理
    src = inspect.getsource(RobotLoop._pdk_room_flow)
    assert "pdk_settle_action" in src,         "_pdk_room_flow 必须用 pdk_settle_action 点跑得快结算按钮"


def test_card_game_skips_restart_state_machine():
    """跑得快**不进重开局状态机**（用户 12-17，对齐 AI_robot）。

    `_run.py` 里根本没有"重开局阶段机"，它直接看界面点按钮。
    原来应用对跑得快也走这套：打满 8/8 后 `begin_restart()` 把 phase 停在
    `check`，而检查员是**没有设备的调查员**、等不到上报 → 三台永远在
    「阶段=check」空转，新一局已经开打也不处理（实测 17:21 卡死 8 分钟）。
    """
    import inspect
    from robot.robot_main import RobotLoop
    # 用户 12-25：跑得快有自己的独立流程 `_step_pdk_flow`，
    # **完全不进麻将重开局状态机**（不调 _step_restart / _step_continue）。
    src = inspect.getsource(RobotLoop._step_pdk_flow)
    assert "_step_restart" not in src,         "_step_pdk_flow 不应调用麻将 _step_restart"
    assert "_step_continue" not in src,         "_step_pdk_flow 不应调用麻将 _step_continue"
    src2 = inspect.getsource(RobotLoop._pdk_check_finished)
    assert "not self._is_card_game()" in src2,         "_pdk_check_finished 不应给跑得快调 begin_restart"

def test_card_game_skips_mahjong_only_checks():
    """跑得快必须跳过麻将专属检测（用户 12-16）。

    跑得快复用麻将的核心（RobotLoop / RobotManager），但这些检测对扑克无效，
    每步空转还会 dump 一次 Poco（每次 80~500ms）：
      · `_looks_like_playing_now` 走「请出牌」文本检测
        → 实测 5 分钟 86 次无效 dump + 86 条「turn_tip 未命中」日志
      · `_need_exchange` 为找「换三张界面证据」做 dump
      · `_report_role_for_order` 调 `mj_banker_side`（麻将庄家位置）
        → 打「麻将默认问询顺序已设置」这种误导日志
    """
    import inspect
    from robot.robot_main import RobotLoop

    src_look = inspect.getsource(RobotLoop._looks_like_playing_now)
    assert "_is_card_game" in src_look,         "_looks_like_playing_now 必须为跑得快走扑克判据"
    assert "pdk_is_card_game" in src_look,         "_looks_like_playing_now 必须用 pdk_is_card_game 判断跑得快牌局"

    src_ex = inspect.getsource(RobotLoop._need_exchange)
    assert "card_game" in src_ex,         "_need_exchange 必须为扑克项目直接返回 False"

    src_role = inspect.getsource(RobotLoop._report_role_for_order)
    assert "card_game" in src_role,         "_report_role_for_order 必须为扑克项目跳过（无庄家位置）"


def test_card_game_ready_phase_enabled():
    """跑得快准备界面必须能走前置阶段处理（用户 12-16）。

    故障：`_has_pre_game_phase()` 只认 `_need_dingque()` / `_need_exchange()`，
    跑得快两者都 False → `_check_pre_game_phases()` **从不被调用** →
    准备界面无人点【准备】→ 卡在「445秒后玩家未准备将被踢出房间」。
    （`detect_screen()` 现场验证能正确返回 `ready`。）
    """
    import inspect
    from robot.robot_main import RobotLoop
    src = inspect.getsource(RobotLoop._has_pre_game_phase)
    assert "card_game" in src,         "_has_pre_game_phase 必须为扑克项目放行准备界面"
    assert "ready" in src,         "_has_pre_game_phase 必须识别 ready/ready_done 界面"


def test_pdk_room_flow_clicks_prepare():
    """跑得快独立流程必须点【准备】（1.6.5）。

    现象（用户 12-29）：切到跑得快后模拟器停在房间准备界面（房间 762252 /
    局数 0/8），`_pdk_in_game()` 因 detect_screen()=="ready" 返回 False →
    `_pdk_room_flow()` 只处理 GPS/结算/房间恢复，**没人点【准备】** →
    启动后完全无反应（日志只有 _pdk_in_game dump）。
    """
    import inspect
    from robot.robot_main import RobotLoop
    src = inspect.getsource(RobotLoop._pdk_room_flow)
    assert 'button_center("准备"' in src,         "_pdk_room_flow 必须点【准备】（跑得快房间准备界面）"
    assert "_pdk_ready_ts" in src, "准备点击要有节流时间戳"


def test_pdk_finished_round_recorded():
    """「本局结束」标记要记下局号（1.6.6：识别陈旧标记）。"""
    import threading
    from robot.manager import RobotManager
    m = RobotManager.__new__(RobotManager)
    m._turn_lock = threading.Condition()
    m._pdk_finished = False
    m._pdk_finished_by = ""
    m._pdk_finished_round = None
    assert m.pdk_finished_round() is None
    m.pdk_mark_finished("r1", 1)
    assert m.pdk_is_finished() is True
    assert m.pdk_finished_round() == 1, m.pdk_finished_round()
    m.pdk_reset_finished()
    assert m.pdk_is_finished() is False
    assert m.pdk_finished_round() is None


def test_pdk_in_game_clears_stale_finished():
    """_pdk_in_game 必须按局号清除陈旧「本局结束」标记（1.6.6）。

    现象（用户 12-29）：点过「继续游戏」、画面已推进到下一局，但
    `_pdk_finished` 还留着 → `_pdk_in_game()` 永远 False → 卡在「继续游戏」。
    """
    import inspect
    from robot.robot_main import RobotLoop
    src = inspect.getsource(RobotLoop._pdk_in_game)
    assert "pdk_reset_finished" in src, "_pdk_in_game 要清除陈旧标记"
    assert "pdk_finished_round" in src, "_pdk_in_game 要按局号识别陈旧标记"
    src2 = inspect.getsource(RobotLoop._pdk_room_flow)
    assert "pdk_reset_finished" in src2,         "点完【继续游戏】/【再来一局】后要清除「本局结束」标记"


def test_pdk_player_count_reads_robots():
    """_pdk_player_count 必须直接读 manager 的 `_robots`（1.6.7）。

    现象（用户 17:07:37）：2 人局被判成 3 人局 → 下家侧位判断错 →
    `next_count` 为 None → 「下家剩 1 张必出最大」规则静默失效
    （机器人2 出了 10♥ 而不是最大的 2♠）。
    """
    import inspect
    from robot.robot_main import RobotLoop
    src = inspect.getsource(RobotLoop._pdk_player_count)
    assert "_robots" in src, "_pdk_player_count 要读 manager 的 _robots"
    assert 'getattr(self.scheduler, "manager"' not in src,         "不要再用不存在的 scheduler.manager 属性"


def test_pdk_next_count_two_player_fallback():
    """2 人局 next_count 取不到时退回 opp_min（1.6.7）。"""
    import io as _io
    src = _io.open("robot/projects/pdk.py", encoding="utf-8").read()
    assert 'next_count" not in ectx' in src,         "pdk.py 要有 next_count 缺失的兜底"
    assert 'ectx["next_side"] = "opp_min"' in src,         "2 人局兜底要记 next_side=opp_min"


def main():
    tests = [
        test_registered,
        test_empty_cards_returns_empty,
        test_no_loop_returns_none,
        test_first_play_picks_something,
        test_step_migrated,
        test_step_safe_with_empty_poco,
        test_only_pdk_implements_step,
        test_step_uses_loop_not_self,
        test_step_no_poco_still_warns,
        test_other_projects_do_not_implement,
        test_pdk_step_handles_settle_screen,
        test_step_body_closes_gps_before_restart,
        test_step_body_handles_pdk_settle_buttons,
        test_card_game_skips_restart_state_machine,
        test_card_game_skips_mahjong_only_checks,
        test_card_game_ready_phase_enabled,
        test_pdk_room_flow_clicks_prepare,
        test_pdk_finished_round_recorded,
        test_pdk_in_game_clears_stale_finished,
        test_pdk_player_count_reads_robots,
        test_pdk_next_count_two_player_fallback,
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
