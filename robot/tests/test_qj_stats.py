# -*- coding: utf-8 -*-
"""綦江麻将鸡牌统计 回归测试（用户 12-17）。

覆盖：
  ① 鸡牌计数口径：手牌(Hands) + 胡牌(HuCard/Card1) 里"有 State 的牌张"，
     **HuCard/CardJi 下的 State 不计**；
  ② 胡牌者标注：本家结算面板出现 HuCard → 判定本家胡；
  ③ 统计记录器：按「小局 × 机器人」记账、标注胡牌者、上限 0=不限、报表内容。

运行：python robot/tests/test_qj_stats.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

# --- 测试隔离（**必须在导入项目模块之前**）-----------------------------------
import tempfile as _tempfile  # noqa: E402
_TEST_TMP = _tempfile.mkdtemp(prefix="robot_test_")
os.environ["APP_CONFIG_PATH"] = os.path.join(_TEST_TMP, "app_config.json")
os.environ["ROBOT_BACKUP_PATH"] = os.path.join(_TEST_TMP,
                                               "robot_list_backup.json")
with open(os.environ["APP_CONFIG_PATH"], "w", encoding="utf-8") as _f:
    _f.write('{"ui": {"robot_list": []}}')
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------- 工具
# 结构按 22:31 真机诊断还原：
#   Hands 下每个牌张 bar 有 Bg+Card；**鸡牌**多一个 State
#   HuCard/Card1 下胡牌牌张是 Bg+Card+**Hu**（没有 State）
#   HuCard/CardJi 下是 Bg+Card+State（用户明确**不计**）
def _bar(name, state=False):
    kids = [{"name": "Bg", "children": []},
            {"name": "Card", "children": []}]
    if state:
        kids.append({"name": "State", "children": []})
    return {"name": name, "payload": {}, "children": kids}


def _hu_bar(name):
    return {"name": name, "payload": {}, "children": [
        {"name": "Bg", "children": []},
        {"name": "Card", "children": []},
        {"name": "Hu", "children": []}]}


def _wrap(inner, path):
    node = inner
    for nm in reversed(path):
        node = {"name": nm, "payload": {}, "children": [node]}
    return node


_QJ = ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
       "房间面板", "OverPanel", "内容区", "Items", "bar_0", "Cards"]


def _tree(hands=0, hands_state=0, card1=0, cardji=0, cardji_state=0):
    hands_node = {"name": "Hands", "payload": {}, "children": [
        _bar("h%d" % i, state=(i < hands_state)) for i in range(hands)]}
    hucard = {"name": "HuCard", "payload": {}, "children": [
        {"name": "Card1", "payload": {}, "children": [
            _hu_bar("c%d" % i) for i in range(card1)]},
        {"name": "CardJi", "payload": {}, "children": [
            _bar("j%d" % i, state=(i < cardji_state))
            for i in range(cardji)]},
    ]}
    cards = {"name": "Cards", "payload": {}, "children": [hands_node, hucard]}
    return _wrap(cards, _QJ[:-1])


def _p():
    from robot.poco_game_provider import PocoGameProvider
    p = PocoGameProvider.__new__(PocoGameProvider)
    p._screen_w, p._screen_h = 2340, 1080
    return p


# ---------------------------------------------------------------- 用例
def test_ji_count_hands_and_hu():
    """鸡牌 = 手牌里带 State 的张数（实测 Card1 里没有 State）。"""
    p = _p()
    assert p.qj_ji_count(_tree(hands=5, hands_state=3, card1=2)) == 3


def test_ji_count_excludes_cardji():
    """**CardJi 下的 State 不计**（用户明确要求）。"""
    p = _p()
    assert p.qj_ji_count(_tree(hands=2, hands_state=2, cardji=4,
                               cardji_state=4)) == 2


def test_ji_count_ignores_cards_without_state():
    """没有 State 的牌张不计。"""
    p = _p()
    assert p.qj_ji_count(_tree(hands=5, hands_state=2)) == 2


def test_ji_count_missing_panel_returns_minus1():
    """结算面板不存在 → -1（调用方据此跳过）。"""
    p = _p()
    assert p.qj_ji_count({"name": "画布", "payload": {}, "children": []}) == -1


def test_is_hu_by_hucard():
    """本家结算面板出现 HuCard → 判定本家胡牌。"""
    p = _p()
    assert p.qj_is_hu(_tree(hands=2, card1=2)) is True,         "Card1 里有带 Hu 的牌张 → 本家胡牌"
    assert p.qj_is_hu(_tree(hands=2)) is False
    assert p.qj_is_hu(_tree(hands=2, cardji=2, cardji_state=2)) is False,         "只有 CardJi（番鸡牌）不算胡牌"


def test_recorder_marks_winner_and_limit():
    """记录器：按小局记账、标注胡牌者、上限 0=不限。"""
    from robot.stats.qj_stats import QjStatsRecorder
    rec = QjStatsRecorder(max_rounds=0)
    rec.start(["r1", "r2", "r3"], 0)
    rec.record("r1", 1, 3, False)
    rec.record("r2", 1, 1, True)          # r2 胡
    rec.record("r3", 1, 0, False)
    assert rec.hu_of(1) == "r2", "第 1 局胡牌者应为 r2"
    assert rec.round_complete(1) is True
    assert rec.should_stop() is False, "上限 0 不该自动停"
    assert rec.total_of("r1") == 3


def test_recorder_limit_triggers_stop():
    """上限 2 局 → 完成第 2 局后应停止。"""
    from robot.stats.qj_stats import QjStatsRecorder
    rec = QjStatsRecorder(max_rounds=2)
    rec.start(["r1", "r2"], 2)
    for rnd in (1, 2):
        rec.record("r1", rnd, rnd, False)
        rec.record("r2", rnd, 1, rnd == 1)
    assert rec.rounds_done() == 2
    assert rec.should_stop() is True


def test_report_html_contains_winner_and_total():
    """报表要能看出每局鸡牌数、谁胡的、以及合计。"""
    from robot.stats.qj_stats import QjStatsRecorder, build_html
    rec = QjStatsRecorder(max_rounds=0)
    rec.start(["r1", "r2"], 0)
    rec.record("r1", 1, 4, True)
    rec.record("r2", 1, 2, False)
    rec.finish()
    html = build_html(rec)
    assert "第 1 局" in html
    assert "🐔胡" in html, "报表里要标注该局谁胡的"
    assert "合计" in html and "4 张" in html


def test_toggle_enables_input():
    """勾选「统计」后，局数输入框必须**可见且可编辑**。

    实测：`_update_room_visibility` 在勾选前把输入框设成 disabled，
    勾选后只改了 visible → 输入框看得见却打不进字。
    """
    import inspect
    from robot.ui.robot_panel import RobotPanel
    src = inspect.getsource(RobotPanel._on_qj_stats_toggled)
    assert "setVisible" in src and "setEnabled" in src,         "勾选回调必须同时 setVisible + setEnabled"


def test_start_all_hooks_qj_stats():
    """UI「启动全部」必须初始化綦江统计记录器。

    实测：`manager.start_all()` 里有 `_qj_stats_begin()`，但 **UI 的「启动全部」
    是逐个 `_start(robot)`，不走 `manager.start_all()`** → 统计从未初始化，
    日志里一条「綦江统计」都没有。幺地人统计早就挂在 `_on_start_all` 上，
    綦江也必须挂那里。
    """
    import inspect
    from robot.ui.robot_panel import RobotPanel
    src = inspect.getsource(RobotPanel._on_start_all)
    assert "_qj_stats_begin" in src,         "_on_start_all 必须调用 manager._qj_stats_begin()"


def test_step_body_has_fanji_fallback():
    """胡牌后的「番鸡」按钮必须有**每步兜底**检查（用户 12-17 实测 21:17 卡死）。

    綦江胡牌后游戏弹出番鸡按钮，必须点它才进小局结算；
    原来只在少数分支调 `_run_fanji_flow()`，走不到就永久卡住
    （三台都在「暂未轮到我出牌」空转、0 次点击）。
    """
    import inspect
    from robot.flows.mj_qijiang_flow import QijiangFlow
    src = inspect.getsource(QijiangFlow.run)
    # **必须检查真实调用**（用户 12-29）：1.6.2 生成 flow 时误删了番鸡块，
    # 但测试只断言字符串 `_run_fanji_flow` —— 命中了注释 → 漏检。
    assert "self._run_fanji_flow()" in src,         "_step_body 必须有番鸡兜底**调用**（不是注释）"
    assert 'button_center(' in src and '"fanji"' in src,         "_step_body 要检查番鸡按钮"


def test_describe_panel_marks_state():
    """诊断输出要能看出每个牌张节点有没有 State 子节点。"""
    p = _p()
    txt = p.qj_describe_panel(_tree(hands=2, hands_state=1, card1=1,
                                    cardji=1, cardji_state=1))
    assert "Hands" in txt and "Card1" in txt and "CardJi" in txt
    assert "!" in txt, "有 State 的牌张应带标记，方便核对口径"


def test_zero_hand_clicks_ready():
    """手牌区读不到（0 张）时要点【准备】进下一局，不能死等。

    实测 22:46 綦江：小局结束后停在准备界面（屏幕显示【第1/8局】、hand 路径
    0 命中），三台都判「手牌 0 张（应为 13 张）」→ 空转 5 分钟、0 次点击。
    """
    import inspect
    from robot.robot_main import RobotLoop
    src = inspect.getsource(RobotLoop._decide_and_execute)
    assert "手牌区不可见" in src, "_decide_and_execute 必须处理 0 张手牌的情况"
    assert 'button_center("准备")' in src, "0 张手牌时应点【准备】"


def test_ready_uses_participants_not_exec():
    """准备阶段要按"有设备且非调查员"算全体，不能用可能残缺的 _exec。

    实测 23:04：_exec={robot_2} → 「全部已准备（1/1）」→ 重置 → 无限循环。
    """
    from robot.knowledge_base import KnowledgeBase
    from robot.manager import RobotManager
    m = RobotManager(knowledge_base=KnowledgeBase())
    for _i in (11, 12, 14):
        m.add_robot(name="R%s" % _i, project_id="qijiang_mahjong",
                    emulator_indexes=[_i])
    _ids = [r.id for r in m.list_robots()]
    m._exec = [_ids[1]]                      # 残缺的执行区
    assert m._participants() == set(_ids),         "参与对局应是有设备且非调查员的全部机器人"
    assert m.mark_ready(_ids[0]) is False, "只准备 1 台不该算全体就绪"
    assert m.mark_ready(_ids[1]) is False
    assert m.mark_ready(_ids[2]) is True, "三台都准备才算全体就绪"


def test_begin_restart_debounced():
    """重开局流程要防抖，否则 reset_ready_state 每 0.35 秒重置一次（实测 1700 次）。"""
    import inspect
    from robot.manager import RobotManager
    src = inspect.getsource(RobotManager.begin_restart)
    assert "_restart_finished_ts" in src, "begin_restart 必须检查上次结束时间做防抖"
    src2 = inspect.getsource(RobotManager.finish_restart)
    assert "_restart_finished_ts" in src2 or "_finish_restart_locked" in src2


def test_settle_continue_clicked():
    """结算面板「您赢了」要能点【继续游戏】（Btns/BtnNext，无中文 text）。

    实测 23:48 真机画面：一台停在结算面板，另外两台在「已准备」干等第3/8局。
    """
    import inspect
    from robot.poco_game_provider import PocoGameProvider
    from robot.robot_main import RobotLoop
    src = inspect.getsource(PocoGameProvider.button_center)
    assert "BtnNext" in src, "button_center 必须能识别 Btns/BtnNext（继续游戏）"
    from robot.flows.mj_qijiang_flow import QijiangFlow
    src2 = inspect.getsource(QijiangFlow.run)
    assert "继续游戏" in src2, "_step_body 要有结算面板点继续游戏的兜底"


def test_settle_tap_prompt():
    """「点击屏幕任意位置进入结算」提示要能识别（真机截图确认 00:00 卡在第6/8局）。"""
    from robot.poco_game_provider import PocoGameProvider
    pg = PocoGameProvider.__new__(PocoGameProvider)
    tree = {"name": "画布", "payload": {}, "children": [
        {"name": "Tip", "payload": {"text": "点击屏幕任意位置进入结算"}}]}
    assert pg.settle_tap_prompt(tree) is True
    assert pg.settle_tap_prompt({"name": "画布", "payload": {},
                                 "children": []}) is False


def main():
    tests = [
        test_ji_count_hands_and_hu,
        test_ji_count_excludes_cardji,
        test_ji_count_ignores_cards_without_state,
        test_ji_count_missing_panel_returns_minus1,
        test_is_hu_by_hucard,
        test_recorder_marks_winner_and_limit,
        test_recorder_limit_triggers_stop,
        test_report_html_contains_winner_and_total,
        test_toggle_enables_input,
        test_start_all_hooks_qj_stats,
        test_step_body_has_fanji_fallback,
        test_describe_panel_marks_state,
        test_zero_hand_clicks_ready,
        test_ready_uses_participants_not_exec,
        test_begin_restart_debounced,
        test_settle_continue_clicked,
        test_settle_tap_prompt,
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
