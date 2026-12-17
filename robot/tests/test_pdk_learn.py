# -*- coding: utf-8 -*-
"""跑得快「动态学习下家」回归测试（用户 12-17）。

座位顺序不固定（房间重排、掉线重进都会换位），硬编码「下家 = right」
会指错人 —— 实测把 15 张的那台当成下家，漏掉真正报单的对手 →
「下家剩 1 张必须出最大单张」静默失效 → 出小牌被游戏直接拒绝。

学的方法（对齐参考实现 `AI_robot/_run.py:395-417`）：
    **X 出牌成功后，下一个被问询（follow/cannot）的机器人就是 X 的下家。**

覆盖：
  ① `pdk_learn_next` / `pdk_next_of`：学到、重复不学、自己不算、换人更新
  ② `pdk_set_room_id` 换房 → 下家映射与手牌数一起清空（座位整体重排）
  ③ `pdk_set_hand_count` / `pdk_hand_count`（让「学到的下家」真正可用）
  ④ `pdk_turn_gen` 每上一手牌 +1（同一轮只学一次）
  ⑤ `choose_play`：有学到的下家 → next_count 用它上报的张数
  ⑥ `choose_play`：没学到 → 退回「上家对侧」（上家在 left → 下家 right）
  ⑦ `choose_play`：2 人局 → 唯一对手（right，取不到退 left）

运行：python robot/tests/test_pdk_learn.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

# --- 测试隔离（**必须在导入项目模块之前**）-----------------------------------
# `RobotManager.save()` 会把 ui.robot_list 写进**真实**的 config/app_config.json，
# 备份文件路径也在导入时求值。不隔离的话，跑一次测试就会把用户配好的机器人
# 列表整个覆盖掉（实测 19:10：用户的 4 台机器人被测试里的 A/B 顶掉）。
import tempfile as _tempfile
_TEST_TMP = _tempfile.mkdtemp(prefix="robot_test_")
os.environ["APP_CONFIG_PATH"] = os.path.join(_TEST_TMP, "app_config.json")
os.environ["ROBOT_BACKUP_PATH"] = os.path.join(_TEST_TMP,
                                               "robot_list_backup.json")
with open(os.environ["APP_CONFIG_PATH"], "w", encoding="utf-8") as _f:
    _f.write('{"ui": {"robot_list": []}}')
# ---------------------------------------------------------------------------


from robot.knowledge_base import KnowledgeBase  # noqa: E402
from robot.manager import RobotManager  # noqa: E402
from robot.projects import HandlerContext  # noqa: E402
from robot.projects.pdk import PdkHandler  # noqa: E402


# ---------------------------------------------------------------- 工具
def _mgr():
    return RobotManager(knowledge_base=KnowledgeBase())


class _FakePoco(object):
    """假 provider：只实现 choose_play 用到的几个读控件方法。"""

    def __init__(self, counts=None, desk_side=None):
        self._counts = dict(counts or {})
        self._desk_side = desk_side

    def _dump(self):
        return {"name": "画布", "payload": {}, "children": []}

    def pdk_opponent_counts(self, root=None):
        return dict(self._counts)

    def pdk_last_play_on_desk(self, root=None, player_count=3):
        return (self._desk_side, []) if self._desk_side else (None, [])

    def pdk_recorder(self, root=None):
        return {}


class _FakeLoop(object):
    def __init__(self, poco, sched, robot_id="r1", pc=3):
        self.poco_game = poco
        self.scheduler = sched
        self.robot = type("R", (), {"id": robot_id})()
        self._pc = pc
        self._pdk_banned_kinds = set()
        self._use_poco = True
        self.logs = []

    def _pdk_player_count(self):
        return self._pc

    def _emit_log(self, level, msg):
        self.logs.append((level, msg))

    def _emit_log_throttled(self, level, msg, key="", interval=0.0):
        self.logs.append((level, msg))

    def _pdk_note_next_side(self, last_side, next_side):
        self.logs.append(("INFO", "side:%s>%s" % (last_side, next_side)))


def _capture_ctx(loop, cards, last=None):
    """跑一次 choose_play，抓取它传给 choose_move 的 ctx。"""
    import robot.engine.pdk_strategy as strat
    box = {}
    orig = strat.choose_move

    def fake(hand, last=None, ctx=None):
        box["ctx"] = dict(ctx or {})
        return None                      # → choose_play 返回 []

    strat.choose_move = fake
    try:
        PdkHandler().choose_play(HandlerContext(loop), cards, last)
    finally:
        strat.choose_move = orig
    return box.get("ctx", {})


_CARDS = [("S", 3), ("H", 4), ("D", 5), ("C", 6), ("S", 7),
          ("H", 8), ("D", 9), ("C", 10)]


# ---------------------------------------------------------------- 用例
def test_learn_next_basic():
    m = _mgr()
    assert m.pdk_next_of("r1") == ""
    assert m.pdk_learn_next("r1", "r2") is True
    assert m.pdk_next_of("r1") == "r2"
    # 重复学同一对 → 不算新信息
    assert m.pdk_learn_next("r1", "r2") is False
    # 换人 → 更新
    assert m.pdk_learn_next("r1", "r3") is True
    assert m.pdk_next_of("r1") == "r3"


def test_learn_next_rejects_self():
    m = _mgr()
    assert m.pdk_learn_next("r1", "r1") is False
    assert m.pdk_learn_next("", "r2") is False
    assert m.pdk_learn_next("r1", "") is False
    assert m.pdk_next_of("r1") == ""


def test_learn_next_cleared_on_new_room():
    m = _mgr()
    m.pdk_set_room_id("748729", "r1")
    m.pdk_learn_next("r1", "r2")
    m.pdk_set_hand_count("r2", 5)
    assert m.pdk_next_of("r1") == "r2"
    # 换房 → 座位可能整体重排，映射与手牌数一起作废
    m.pdk_set_room_id("999999", "r1")
    assert m.pdk_next_of("r1") == ""
    assert m.pdk_hand_count("r2") is None


def test_hand_count_roundtrip():
    m = _mgr()
    assert m.pdk_hand_count("r2") is None
    m.pdk_set_hand_count("r2", 7)
    assert m.pdk_hand_count("r2") == 7
    m.pdk_clear_hand_counts()
    assert m.pdk_hand_count("r2") is None


def test_turn_gen_increments_on_play():
    m = _mgr()
    g0 = m.pdk_turn_gen()
    m.pdk_set_last_play("PLAY", "r2")
    assert m.pdk_turn_gen() == g0 + 1


def test_learn_from_first_pass_after_play():
    """X 出牌后第一个点「不要」的人 = X 的下家（用户 12-17 确定性判据）。

    这条替代了「本机 follow/cannot ⇒ 我是下家」的写法：
    三台并发读控件树时，残留操作区节点会让没被问询的机器人也报 follow，
    实测下家会在两台之间每 2 秒横跳一次。
    """
    m = _mgr()
    m.pdk_set_last_play("PLAY", "r3")
    m.pdk_add_pass("r1")                     # r1 先点「不要」
    assert m.pdk_next_of("r3") == "r1"
    m.pdk_add_pass("r2")                     # 之后 r2 再点，不改变结论
    assert m.pdk_next_of("r3") == "r1"


def test_learn_from_next_player_after_play():
    """X 出牌后没人「不要」、直接是别人出牌 → 那个出牌的人就是 X 的下家。"""
    m = _mgr()
    m.pdk_set_last_play("P1", "r3")
    m.pdk_set_last_play("P2", "r2")          # r2 接牌
    assert m.pdk_next_of("r3") == "r2"


def test_learn_ignores_self_action():
    """同一台机器人自己再出牌/再不要，不算学习。"""
    m = _mgr()
    m.pdk_set_last_play("P1", "r3")
    m.pdk_add_pass("r3")
    assert m.pdk_next_of("r3") == ""
    m.pdk_set_last_play("P2", "r3")
    assert m.pdk_next_of("r3") == ""


def test_room_owner_falls_back_to_first_exec():
    """谁点「再来一局」：优先结算方，否则退到执行区第一台。

    只认 `is_settle_actor()` 时，没进过重开局流程（`_settle_actor` 为 None）
    会导致**没有任何一台**去点「再来一局」→ 三台一起卡在大局结算
    （实测 16:25 bigsettle_noinvite 等待 29 次）。
    """
    m = _mgr()
    m._exec = ["robot_3", "robot_1", "robot_2"]
    m._settle_actor = None
    assert m.pdk_room_owner() == "robot_1", "无结算方时应退到执行区第一台"
    m._settle_actor = "robot_3"
    assert m.pdk_room_owner() == "robot_3", "有结算方时用结算方"


def test_choose_play_uses_learned_next():
    """学到 r2 是 r1 的下家 → next_count 取 r2 上报的张数（不是 right）。"""
    m = _mgr()
    m.pdk_learn_next("r1", "r2")
    m.pdk_set_hand_count("r2", 1)
    # 牌面读数故意给成 right=9，验证不会被它盖掉
    loop = _FakeLoop(_FakePoco(counts={"left": 5, "right": 9}), m,
                     robot_id="r1")
    ctx = _capture_ctx(loop, _CARDS, last="SOME")
    assert ctx.get("next_count") == 1, ctx
    assert ctx.get("next_robot") == "r2", ctx


def test_choose_play_falls_back_to_opposite_side():
    """没学到 → 上家在 left ⇒ 下家 = right，next_count 取 right 的张数。"""
    m = _mgr()
    loop = _FakeLoop(_FakePoco(counts={"left": 5, "right": 2},
                               desk_side="left"), m, robot_id="r1")
    ctx = _capture_ctx(loop, _CARDS, last="SOME")
    assert ctx.get("next_count") == 2, ctx
    assert ctx.get("next_side") == "right", ctx


def test_choose_play_two_players_uses_only_opponent():
    """2 人局：下家 = 唯一对手；right 没有就退 left。"""
    m = _mgr()
    loop = _FakeLoop(_FakePoco(counts={"left": 1}, desk_side="right"), m,
                     robot_id="r1", pc=2)
    ctx = _capture_ctx(loop, _CARDS, last="SOME")
    assert ctx.get("next_count") == 1, ctx
    assert ctx.get("next_side") == "left", ctx


def main():
    tests = [
        test_learn_next_basic,
        test_learn_next_rejects_self,
        test_learn_next_cleared_on_new_room,
        test_hand_count_roundtrip,
        test_turn_gen_increments_on_play,
        test_learn_from_first_pass_after_play,
        test_learn_from_next_player_after_play,
        test_learn_ignores_self_action,
        test_room_owner_falls_back_to_first_exec,
        test_choose_play_uses_learned_next,
        test_choose_play_falls_back_to_opposite_side,
        test_choose_play_two_players_uses_only_opponent,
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
