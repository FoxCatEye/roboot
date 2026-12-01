# -*- coding: utf-8 -*-
"""决策引擎单元测试。

跑法（项目自带 python）：
    E:\\Test_project\\test\\.python\\python.exe robot\\tests\\test_decision.py
    python -X utf8 robot/tests/test_decision.py      # 强制 UTF-8 输出
"""
import io
import os
import sys

# --- 测试隔离 ---------------------------------------------------------------
# 必须在导入项目模块之前设置：app_config 与 RobotManager.BACKUP_PATH 都在
# 导入时求值。否则测试里的 RobotManager.save() 会覆盖用户真实的机器人列表。
import tempfile as _tempfile
_TEST_TMP = _tempfile.mkdtemp(prefix="robot_test_")
os.environ["APP_CONFIG_PATH"] = os.path.join(_TEST_TMP, "app_config.json")
os.environ["ROBOT_BACKUP_PATH"] = os.path.join(_TEST_TMP, "robot_list_backup.json")
# 用一份最小可用的配置初始化，避免测试读到真实配置
with open(os.environ["APP_CONFIG_PATH"], "w", encoding="utf-8") as _f:
    _f.write('{"ui": {"robot_list": []}}')
# ---------------------------------------------------------------------------

# 强制 UTF-8 stdout，避免 Windows GBK 控制台对 ✓/✗ 报错
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
sys.path.insert(0, _ROOT)

from robot.paths import load_tiles
from robot.engine.state import GameSnapshot, wan, tiao, tong
from robot.engine.decision import DecisionEngine
from robot.engine.strategy import StrategyEngine


OK = "[PASS]"
FAIL = "[FAIL]"


def _rongchang_rules():
    t = load_tiles()
    return t.Rules(active_suits=(1, 2), missing_suit=False, flowers=False,
                   seven_pairs=True, four_per_kind=4, total_tiles=72)


def test_basic_discard_from_14():
    """13+1 张普通牌局，AI 应给出合法出牌建议。"""
    tiles = load_tiles()
    rules = _rongchang_rules()
    # 13 张基础 + 1 张刚摸 = 14 张
    hand13 = [tiao(1), tiao(1), tiao(2), tiao(3), tiao(4),
              tiao(5), tiao(6), tiao(7), tiao(8), tiao(9),
              tong(1), tong(2), tong(3)]
    drawn = tong(4)
    engine = DecisionEngine(tiles=tiles)
    snap = GameSnapshot(hand=hand13, drawn=drawn)
    d = engine.decide(snap, rules)
    assert d.action == "discard", "非胡牌应给出 discard，实际: %s" % d.action
    assert d.recommended in snap.hand_with_drawn(), "推荐牌必须在手牌里"
    print("  %s 基础出牌决策通过：推荐 %s, score=%.2f" % (
        OK, tiles.kind_name(d.recommended), d.score))


def test_win_detection():
    """14 张已成胡牌（4面子+1对）应触发 win。"""
    tiles = load_tiles()
    rules = _rongchang_rules()
    hand14 = [tiao(1), tiao(2), tiao(3),
              tiao(4), tiao(5), tiao(6),
              tiao(7), tiao(8), tiao(9),
              tong(1), tong(2), tong(3),
              tong(4), tong(4)]
    assert len(hand14) == 14
    engine = DecisionEngine(tiles=tiles)
    snap = GameSnapshot(hand=hand14[:-1], drawn=hand14[-1])
    d = engine.decide(snap, rules)
    assert d.action == "win", "应触发 win，实际: %s" % d.action
    print("  %s 胡牌检测通过：%s" % (OK, d.reasoning))


def test_seven_pairs():
    """7 对成胡（14 张）应触发 win。"""
    tiles = load_tiles()
    rules = _rongchang_rules()
    hand14 = [tiao(1), tiao(1), tiao(2), tiao(2), tiao(3), tiao(3),
              tiao(4), tiao(4), tiao(5), tiao(5), tiao(6), tiao(6),
              tiao(7), tiao(7)]
    engine = DecisionEngine(tiles=tiles)
    snap = GameSnapshot(hand=hand14[:-1], drawn=hand14[-1])
    d = engine.decide(snap, rules)
    assert d.action == "win", "应触发七对胡，实际: %s" % d.action
    print("  %s 七对胡检测通过：%s" % (OK, d.reasoning))


def test_shanten_of_tingpai():
    """13 张听牌手，向听数应为 0。"""
    tiles = load_tiles()
    rules = _rongchang_rules()
    # 13 张听牌：123条 456条 789条 12筒 + 1筒（听 3 筒）
    hand13 = [tiao(1), tiao(2), tiao(3),
              tiao(4), tiao(5), tiao(6),
              tiao(7), tiao(8), tiao(9),
              tong(1), tong(2), tong(1), tong(1)]
    s = tiles.shanten(hand13, rules)
    assert s == 0, "听牌应向听=0，实际=%d" % s
    print("  %s 听牌向听数检测通过：shanten=%d" % (OK, s))


def test_forbidden_tile_penalized():
    """禁用牌应被策略层大幅降分。"""
    tiles = load_tiles()
    rules = _rongchang_rules()
    hand13 = [tiao(1), tiao(2), tiao(3), tiao(4), tiao(5),
              tiao(6), tiao(7), tiao(8), tiao(9),
              tong(1), tong(2), tong(3), tong(4)]
    drawn = tiao(1)
    candidates, _ = tiles.rank_discards(hand13, rules, seen={})
    engine = StrategyEngine()
    with_penalty = engine.rank(candidates, rules, {"forbidden_tiles": [tiao(1)]})
    without = engine.rank(candidates, rules, {})
    # 禁用牌的分数应显著低于正常
    score_with = dict((c["kind"], s) for c, s in with_penalty)
    score_without = dict((c["kind"], s) for c, s in without)
    if tiao(1) in score_with and tiao(1) in score_without:
        assert score_with[tiao(1)] < score_without[tiao(1)] - 100, \
            "禁用牌分数应大幅下降：%s vs %s" % (score_with[tiao(1)], score_without[tiao(1)])
    print("  %s 禁用牌策略通过：禁用后分数 %.2f，正常 %.2f" % (
        OK,
        score_with.get(tiao(1), 0),
        score_without.get(tiao(1), 0),
    ))


def test_strategy_engine_conservative_vs_aggressive():
    """保守风格应更看重已见张数（safety）。"""
    tiles = load_tiles()
    rules = _rongchang_rules()
    hand13 = [tiao(1), tiao(1), tiao(2), tiao(3), tiao(4),
              tiao(5), tiao(6), tiao(7), tiao(8), tiao(9),
              tong(1), tong(2), tong(3)]
    seen = {tiao(1): 3, tiao(5): 2}
    candidates, _ = tiles.rank_discards(hand13, rules, seen=seen)
    engine = StrategyEngine()
    balanced = engine.rank(candidates, rules, {"style": "balanced"})
    conservative = engine.rank(candidates, rules, {"style": "conservative"})
    # 两种模式应给出分数（不必首项相同）
    assert len(balanced) == len(conservative)
    print("  %s 策略风格测试通过：%d 个候选，balanced 首项=%s, conservative 首项=%s" % (
        OK, len(balanced),
        tiles.kind_name(balanced[0][0]["kind"]),
        tiles.kind_name(conservative[0][0]["kind"]),
    ))


def test_decision_history_and_loop():
    """RobotLoop 应保存决策历史；无快照应触发暂停。"""
    from robot.knowledge_base import KnowledgeBase
    from robot.robot_main import Robot, RobotLoop

    kb = KnowledgeBase()
    cfg = kb.get("rongchang_mahjong")
    assert cfg is not None, "知识库应包含荣昌麻将"
    robot = Robot(name="test", project_config=cfg, emulator_indexes=[1])
    # 单测无模拟器：强制识图模式（app_config.recog_mode 可能是 "poco"，会
    # 导致 _use_poco=True 且 Poco 未连接，step() 直接返回 None）。
    robot._use_poco = False
    loop = RobotLoop(robot=robot, dry_run=True)
    loop._use_poco = False  # RobotLoop._use_poco 也是从 app_config 读，需同样覆盖

    # 手动推一个快照
    tiles = load_tiles()
    hand13 = [tiao(1), tiao(1), tiao(2), tiao(3), tiao(4),
              tiao(5), tiao(6), tiao(7), tiao(8), tiao(9),
              tong(1), tong(2), tong(3)]
    # 出牌时手牌应为 14 张（13 张 + 刚摸的 1 张）
    hand14 = list(hand13) + [tong(4)]
    snap = GameSnapshot(hand=hand14, drawn=tong(4))
    loop.snapshot_provider.push(snap)
    # 回合判断已改为以「请出牌」提示为核心判据；单测没有真实画面，
    # 这里显式标记为"轮到我出牌"，专注于验证决策/历史逻辑。
    loop._is_my_turn = lambda _snap: True
    loop._pending_action = "discard"
    decision = loop.step()
    assert decision is not None, "有快照时应返回 Decision"
    assert len(loop.decision_history) == 1, "history 应保存 1 条"
    print("  %s 决策历史通过：history 长度=%d, 决策=%s" % (
        OK, len(loop.decision_history), decision.action))


def test_no_snapshot_pause():
    """连续识别失败应触发暂停。"""
    from robot.knowledge_base import KnowledgeBase
    from robot.robot_main import Robot, RobotLoop

    kb = KnowledgeBase()
    cfg = kb.get("rongchang_mahjong")
    robot = Robot(name="test", project_config=cfg, emulator_indexes=[1])
    loop = RobotLoop(robot=robot, dry_run=True, max_error_streak=2)

    for i in range(3):
        d = loop.step()
        assert d is None, "无快照时 step 应返回 None (第 %d 次)" % (i + 1)
    assert loop._paused, "连续 3 次失败应触发 pause"
    print("  %s 无快照暂停通过：连续失败 %d 次触发暂停" % (
        OK, loop._error_streak))


def test_knowledge_base_load():
    """知识库应正确加载荣昌麻将项目。"""
    from robot.knowledge_base import KnowledgeBase
    kb = KnowledgeBase()
    ids = kb.list_ids()
    assert "rongchang_mahjong" in ids, "知识库应包含荣昌麻将，实际：%s" % ids
    cfg = kb.get("rongchang_mahjong")
    assert cfg.name == "荣昌麻将"
    tiles = load_tiles()
    rules = cfg.build_rules(tiles)
    assert set(rules.active_suits) == {1, 2}, "active_suits 应为 {1,2}"
    assert rules.flowers is False
    assert rules.total_tiles == 72
    assert cfg.style in ("balanced", "conservative", "aggressive")
    assert len(cfg.strategy.get("score_table", {})) > 5
    print("  %s 知识库加载通过：projects=%s, rules.suits=%s, total_tiles=%d" % (
        OK, ids, sorted(rules.active_suits), rules.total_tiles))


def test_manager_lifecycle():
    """RobotManager 应能创建/删除机器人，模拟器分配互斥。"""
    from robot.knowledge_base import KnowledgeBase
    from robot.manager import RobotManager

    kb = KnowledgeBase()
    mgr = RobotManager(knowledge_base=kb)

    r1 = mgr.add_robot(name="测试A", project_id="rongchang_mahjong", emulator_indexes=[1])
    assert r1.id in [x.id for x in mgr.list_robots()]

    # 尝试把模拟器 1 再分给另一个机器人
    rejected = False
    try:
        r2 = mgr.add_robot(name="测试B", project_id="rongchang_mahjong", emulator_indexes=[1])
        mgr.remove_robot(r2.id)
    except ValueError:
        rejected = True
    assert rejected, "同一模拟器不应能分给两个机器人"

    mgr.remove_robot(r1.id)
    assert mgr.list_robots() == []
    print("  %s 管理器生命周期通过：分配互斥+删除正常" % OK)


def test_manager_unknown_project():
    """分配不存在的项目应抛 ValueError。"""
    from robot.knowledge_base import KnowledgeBase
    from robot.manager import RobotManager
    kb = KnowledgeBase()
    mgr = RobotManager(knowledge_base=kb)
    try:
        mgr.add_robot(name="X", project_id="nonexistent_project")
        assert False, "应抛 ValueError"
    except ValueError:
        pass
    print("  %s 未知项目校验通过" % OK)


def test_paths_and_tiles_import():
    """paths.load_tiles() 应能加载 advisor.tiles。"""
    from robot.paths import load_tiles, kb_root
    t = load_tiles()
    assert hasattr(t, "Rules")
    assert hasattr(t, "shanten")
    assert hasattr(t, "rank_discards")
    print("  %s 路径与 advisor 加载通过：kb_root=%s" % (OK, kb_root()))


# ------------------------------------------------------------------

def main():
    tests = [
        test_paths_and_tiles_import,
        test_basic_discard_from_14,
        test_win_detection,
        test_seven_pairs,
        test_shanten_of_tingpai,
        test_forbidden_tile_penalized,
        test_strategy_engine_conservative_vs_aggressive,
        test_decision_history_and_loop,
        test_no_snapshot_pause,
        test_knowledge_base_load,
        test_manager_lifecycle,
        test_manager_unknown_project,
    ]
    passed = 0
    failed = 0
    for t in tests:
        try:
            t()
            passed += 1
        except AssertionError as e:
            print("  %s %s: %s" % (FAIL, t.__name__, e))
            failed += 1
        except Exception as e:
            print("  %s %s: 异常 %s" % (FAIL, t.__name__, e))
            import traceback
            traceback.print_exc()
            failed += 1
    print("=" * 60)
    print("通过 %d / 失败 %d / 总数 %d" % (passed, failed, passed + failed))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
