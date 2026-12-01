# -*- coding: utf-8 -*-
"""副露（碰/杠）支持相关的单元测试。

覆盖三件事：
  1. 手牌张数：每碰/杠一次，决策时期望手牌 = 14 - 3n，最少 2 张
  2. 已现张：打出的牌 + 碰/杠的牌都算已现（杠算 4 张，碰算 3 张）
  3. 向听：有副露时目标面子数从 4 变成 4-n，副露的牌不参与手牌

跑法（项目自带 python）：
    E:\\Test_project\\test\\.python\\python.exe robot\\tests\\test_melds.py
"""
import io
import os
import sys

# 测试隔离：必须在导入项目模块之前设置
import tempfile as _tempfile
_TEST_TMP = _tempfile.mkdtemp(prefix="robot_meld_test_")
os.environ["APP_CONFIG_PATH"] = os.path.join(_TEST_TMP, "app_config.json")
os.environ["ROBOT_BACKUP_PATH"] = os.path.join(_TEST_TMP, "robot_list_backup.json")
with open(os.environ["APP_CONFIG_PATH"], "w", encoding="utf-8") as _f:
    _f.write('{"ui": {"robot_list": []}}')

if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
sys.path.insert(0, _ROOT)

from robot.engine.state import GameSnapshot, wan, tiao, tong
from robot.engine.decision import DecisionEngine
from robot.engine.strategy import StrategyEngine

OK = "[PASS]"
FAIL = "[FAIL]"
_results = []


def check(name, cond, detail=""):
    _results.append(bool(cond))
    print("  %s %s%s" % (OK if cond else FAIL, name, ("：" + detail) if detail else ""))


def _rules():
    from robot.paths import load_tiles
    t = load_tiles()
    return t.Rules(active_suits=(1, 2), missing_suit=False, flowers=False,
                   seven_pairs=True, four_per_kind=4, total_tiles=72)


# ---------------------------------------------------------------------------
# 1. 手牌张数
# ---------------------------------------------------------------------------

def test_expected_hand_size():
    """每碰/杠一次手牌减少：碰 -3、暗杠 -3、明杠 -2、补杠 0，最少 2 张。

    杠会从牌堆再摸 1 张，所以暗杠只相当于损失 3 张（4 张摊开 + 摸回 1 张），
    明杠（用别人打出的牌杠）损失 2 张，补杠只是把碰的 3 张升级成 4 张，手牌不变。
    """
    s = GameSnapshot()
    check("无副露时期望 14 张", s.expected_hand_size() == 14, "got %s" % s.expected_hand_size())

    s.add_meld("pong", tiao(5))
    check("碰 1 次后应为 11 张", s.expected_hand_size() == 11, "got %s" % s.expected_hand_size())

    s.add_meld("gang", tong(3), gang_type="ming")
    check("再明杠 1 次后应为 9 张（明杠 -2）", s.expected_hand_size() == 9, "got %s" % s.expected_hand_size())

    s.add_meld("pong", wan(2))
    check("第 3 副露后应为 6 张", s.expected_hand_size() == 6, "got %s" % s.expected_hand_size())

    s.add_meld("gang", wan(7), gang_type="an")
    check("第 4 副露后应为 3 张（暗杠 -3）", s.expected_hand_size() == 3, "got %s" % s.expected_hand_size())

    check("melds 记录数 = 4", s.meld_count() == 4, "got %s" % s.meld_count())


def test_expected_hand_size_floor():
    """4 次碰（-12）后手牌到下限 2 张。"""
    s = GameSnapshot()
    for i, k in enumerate((wan(1), wan(2), wan(3), wan(4))):
        s.add_meld("pong", k)
    check("4 次碰后手牌下限 2 张", s.expected_hand_size() == 2,
          "got %s" % s.expected_hand_size())


def test_meld_clear():
    """对局结束（胡牌）后必须清空副露记录。"""
    s = GameSnapshot()
    s.add_meld("pong", tiao(5))
    s.add_meld("gang", tong(3))
    check("清空前有 2 个副露", s.meld_count() == 2, "got %s" % s.meld_count())
    s.clear_melds()
    check("清空后 0 个副露", s.meld_count() == 0, "got %s" % s.meld_count())
    check("清空后期望手牌恢复 14 张", s.expected_hand_size() == 14,
          "got %s" % s.expected_hand_size())


# ---------------------------------------------------------------------------
# 2. 已现张
# ---------------------------------------------------------------------------

def test_all_visible_counts_melds():
    """碰算 3 张、杠算 4 张，都要计入已现张（验证听数要用）。"""
    s = GameSnapshot()
    s.discards = {0: [tiao(1), tiao(2)], 1: [tong(9)]}
    s.add_meld("pong", tiao(5))
    s.add_meld("gang", tong(3), gang_type="ming")
    seen = s.all_visible()
    check("牌河已现 1条 1 张", seen.get(tiao(1)) == 1, "got %s" % seen.get(tiao(1)))
    check("牌河已现 1筒 1 张", seen.get(tong(9)) == 1, "got %s" % seen.get(tong(9)))
    check("碰的 5条算 3 张", seen.get(tiao(5)) == 3, "got %s" % seen.get(tiao(5)))
    check("杠的 3筒算 4 张", seen.get(tong(3)) == 4, "got %s" % seen.get(tong(3)))


def test_all_visible_other_seats():
    """别家副露也要计入已现张（原 melds dict 路径）。"""
    s = GameSnapshot()
    s.melds = {1: [("pong", tong(7)), ("gang", wan(4))]}
    seen = s.all_visible()
    check("别家碰的 7筒算 3 张", seen.get(tong(7)) == 3, "got %s" % seen.get(tong(7)))
    check("别家杠的 4万算 4 张", seen.get(wan(4)) == 4, "got %s" % seen.get(wan(4)))


# ---------------------------------------------------------------------------
# 3. 向听：有副露时目标面子数 4 → 4-n
# ---------------------------------------------------------------------------

def test_shanten_with_melds():
    """11 张手牌 + 1 副露，应按 3 面子 + 1 将来算向听。

    手牌：123条 456条 78条 11筒  = 2 面子 + 1 搭子 + 1 将
    加上 1 个副露（碰），需要 3 面子 + 1 将 → 还差 1 个面子，向听 = 1
    """
    from advisor.tiles import shanten
    rules = _rules()
    hand = [tiao(1), tiao(2), tiao(3), tiao(4), tiao(5), tiao(6),
            tiao(7), tiao(8), tong(1), tong(1)]
    # 10 张 = 11 张里拿掉一张？这里用 10 张（摸牌后 11 张的听牌态）
    v0 = shanten(hand, rules)
    v1 = shanten(hand, rules, n_melds=1)
    check("有副露时向听不应高于无副露", v1 <= v0, "n_melds=1 -> %s, n_melds=0 -> %s" % (v1, v0))
    check("10 张 + 1 副露应听牌（向听 0）", v1 == 0, "got %s" % v1)


def test_win_with_melds():
    """11 张已成型 + 1 个副露 = 胡牌。"""
    rules = _rules()
    eng = DecisionEngine()
    # 3 面子 + 1 将 = 11 张
    hand = [tiao(1), tiao(2), tiao(3), tiao(4), tiao(5), tiao(6),
            tong(1), tong(2), tong(3), tong(5), tong(5)]
    check("11 张 + 1 副露应判胡", eng._can_win(hand, rules, None, n_melds=1),
          "11张: %s" % hand)
    # 对照：同样 11 张，若当作无副露（应该凑 4 组）就不是胡
    check("同样 11 张按 0 副露不算胡", not eng._can_win(hand, rules, None, n_melds=0),
          "n_melds=0 时不应判胡")


# ---------------------------------------------------------------------------
# 4. 决策：副露不可拆
# ---------------------------------------------------------------------------

def test_decide_excludes_meld_tiles():
    """决策不能把副露的牌当成可打出的候选。"""
    rules = _rules()
    eng = DecisionEngine()
    s = GameSnapshot()
    # 碰了 5条，手牌里不应再出现 5条
    s.add_meld("pong", tiao(5))
    s.hand = [tiao(1), tiao(2), tiao(3), tiao(4),
              tong(1), tong(2), tong(3), tong(4), tong(9), tong(9)]
    s.drawn = tong(8)
    d = eng.decide(s, rules, {}, {})
    check("决策正常返回", d.action in ("discard", "win", "idle"), "action=%s" % d.action)
    if d.action == "discard":
        alts = [a.kind for a in d.alternatives]
        check("候选里不含副露的 5条", tiao(5) not in alts,
              "候选=%s" % alts)
        check("推荐牌不是副露的 5条", d.recommended != tiao(5),
              "recommended=%s" % d.recommended)


# ---------------------------------------------------------------------------
# 5. 调度层：上一家打出的牌
# ---------------------------------------------------------------------------

def test_scheduler_discard_log():
    """碰/杠时要从调度器拿"上一家打出的牌"。"""
    from robot.manager import RobotManager
    m = RobotManager()
    m.clear_discards()
    check("初始没有出牌记录", m.last_discard() is None, "got %s" % (m.last_discard(),))

    m.record_discard("robot_a", tiao(5))
    hit = m.last_discard(exclude="robot_b")
    check("能拿到别人打出的牌", hit == ("robot_a", tiao(5)), "got %s" % (hit,))
    check("排除自己时拿不到（不能碰自己打的牌）",
          m.last_discard(exclude="robot_a") is None,
          "got %s" % (m.last_discard(exclude="robot_a"),))

    m.record_discard("robot_b", tong(3))
    hit2 = m.last_discard(exclude="robot_a")
    check("取最近一次出牌", hit2 == ("robot_b", tong(3)), "got %s" % (hit2,))

    m.clear_discards()
    check("清空后没有记录", m.last_discard() is None, "got %s" % (m.last_discard(),))


def main():
    print("=" * 60)
    print("副露（碰/杠）支持测试")
    print("=" * 60)
    for fn in (test_expected_hand_size, test_meld_clear,
               test_all_visible_counts_melds, test_all_visible_other_seats,
               test_shanten_with_melds, test_win_with_melds,
               test_decide_excludes_meld_tiles, test_scheduler_discard_log):
        print("\n[%s]" % fn.__name__)
        try:
            fn()
        except Exception as e:
            _results.append(False)
            print("  %s 异常: %r" % (FAIL, e))
    total = len(_results)
    passed = sum(1 for r in _results if r)
    print("\n" + "=" * 60)
    print("通过 %d / 失败 %d / 总数 %d" % (passed, total - passed, total))
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
