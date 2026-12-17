# -*- coding: utf-8 -*-
"""AI_robot → 跑得快「逐条对齐移植」回归测试（用户 12-17）。

覆盖 2/3、3/3 批搬进来的东西：
  ① `RobotLoop._pdk_select_and_play()`：提牌 → 点【出牌】→ 失败重读状态重试
     （对齐 `AI_robot/_run.py` 的 `select_and_play()`）
  ② `projects/pdk.py` 出牌流程**收敛**到该入口（不再自己拼 toggle+click）
  ③ 进牌局复位大厅/房间恢复状态（`_run.py:451-453`）
  ④ 牌型使用统计（`_run.py` 末尾按牌型统计的用法）
  ⑤ 小局进度 `pdk_round_no`（1.5.95 已搬，这里做存在性校验）

运行：python robot/tests/test_pdk_flow_port.py
"""
import inspect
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


_REPO = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))


def _src(rel):
    import io
    with io.open(os.path.join(_REPO, rel), encoding="utf-8") as f:
        return f.read()


def test_select_and_play_entry_exists():
    """RobotLoop 必须有统一的「提牌+出牌+重试」入口。"""
    from robot.robot_main import RobotLoop
    assert hasattr(RobotLoop, "_pdk_select_and_play"), \
        "缺少 _pdk_select_and_play（3/3 批移植）"
    fn = getattr(RobotLoop, "_pdk_select_and_play")
    assert callable(fn)


def test_select_and_play_retries_after_reread():
    """入口里必须包含「重读控件树后重试」——只 sleep 不重读没用。"""
    from robot.robot_main import RobotLoop
    src = inspect.getsource(RobotLoop._pdk_select_and_play)
    assert "time.sleep(1.2)" in src, "失败后应等一拍再重试"
    assert "pdk_hand_cards" in src, "重试必须重读手牌坐标（不是用旧快照）"
    assert "pdk_raised_cards" in src, "重试前应把残留提起放回"
    assert "pdk_click_play" in src, "重试要重新点【出牌】"


def test_pdk_flow_uses_single_entry():
    """projects/pdk.py 不再自己拼 toggle+click，必须走统一入口。"""
    src = _src("robot/projects/pdk.py")
    assert "_pdk_select_and_play" in src, \
        "projects/pdk.py 必须调用 _pdk_select_and_play"
    assert "_pdk_toggle_cards(picks, cards, raise_up=True)" not in src, \
        "出牌流程已收敛，不该再在 pdk.py 里直接提牌"


def test_enter_game_resets_lobby_state():
    """进牌局要复位大厅恢复状态（房间号/下家映射/手牌数）。"""
    src = _src("robot/projects/pdk.py")
    assert "_pdk_in_game" in src
    assert "pdk_clear_room_id" in src
    assert "pdk_clear_next" in src
    assert "pdk_clear_hand_counts" in src


def test_room_restore_marks_not_in_game():
    """掉回大厅/茶馆要把 `_pdk_in_game` 复位，否则再进牌局不会重新恢复。"""
    src = _src("robot/projects/pdk_room.py")
    assert src.count("_pdk_in_game = False") >= 2, \
        "大厅与茶馆两个分支都应复位 _pdk_in_game"


def test_kind_stats_present():
    """牌型使用统计：成功计数 + 大局结束汇报。"""
    src = _src("robot/projects/pdk.py")
    assert "_pdk_kind_stats" in src, "缺牌型使用统计"
    assert "本大局打完" in src, "大局结束应汇报牌型使用"


def test_round_no_reader_exists():
    """小局进度读取（1.5.95 搬运）。"""
    from robot.poco_game_provider import PocoGameProvider
    assert hasattr(PocoGameProvider, "pdk_round_no")


def main():
    tests = [
        test_select_and_play_entry_exists,
        test_select_and_play_retries_after_reread,
        test_pdk_flow_uses_single_entry,
        test_enter_game_resets_lobby_state,
        test_room_restore_marks_not_in_game,
        test_kind_stats_present,
        test_round_no_reader_exists,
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
