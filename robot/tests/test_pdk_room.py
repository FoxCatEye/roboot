# -*- coding: utf-8 -*-
"""跑得快「大厅 / 茶馆 / 回房」回归测试（用户 12-17）。

覆盖 P2 新增能力（移植自参考实现 `AI_robot/_run.py`）：
  ① 大厅判定：`createroom` + `addrooms` 同时存在
  ② 茶馆判定：`Item*` 桌位容器 + 「创建房间」/「加入房间」文案
     （**不要求有房间号** —— 分类视图没有房间号，判错会去点「返回」）
  ③ 房间号读取：`roomid` 子树里的纯数字 TMP 文本
  ④ 按文字找按钮：**TAB/空格全部去掉**再比（`'同\\t意'` → `同意`），
     且优先返回**可点击祖先**（避免点到旁边的「规则」）
  ⑤ 茶馆建房/加入：只找还空着（有「创建房间」）的桌位
  ⑥ `PdkRoomRestore`：大厅点华龙、有房间号点加入、非房主不建房

运行：python robot/tests/test_pdk_room.py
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


from robot.poco_game_provider import PocoGameProvider  # noqa: E402
from robot.projects.pdk_room import PdkRoomRestore  # noqa: E402


# ---------------------------------------------------------------- 工具
def _node(name, text=None, clickable=False, pos=None, children=None):
    payload = {"name": name, "text": text, "clickable": clickable}
    if pos is not None:
        payload["pos"] = list(pos)
    n = {"name": name, "payload": payload, "children": children or []}
    return n


def _p():
    """不连设备的 provider 实例（只测控件树解析）。"""
    p = PocoGameProvider.__new__(PocoGameProvider)
    p._screen_w = 1000
    p._screen_h = 500
    return p


class _FakeSched(object):
    def __init__(self, room="", owner="r1"):
        self._room = room
        self._owner = owner
        self.reported = []

    def pdk_room_id(self):
        return self._room

    def pdk_set_room_id(self, rid, by=""):
        self._room = str(rid)

    def pdk_room_owner(self):
        return self._owner


class _FakeLoop(object):
    def __init__(self, root, sched=None, robot_id="r1"):
        self.poco_game = _p()
        self.scheduler = sched
        self._root = root
        self.robot = type("R", (), {"id": robot_id})()
        self.clicks = []
        self.logs = []

    # provider 的 _dump 直接返回预置树
    def _primary_emulator_index(self):
        return 1

    def _click_at(self, em, x, y, times=1, device_coord=True):
        self.clicks.append((x, y))
        return True

    def _emit_log(self, level, msg):
        self.logs.append((level, msg))

    def _emit_log_throttled(self, level, msg, key="", interval=0.0):
        self.logs.append((level, msg))


def _wrap_dump(loop, root):
    """让 provider._dump() 返回我们预置的树。"""
    loop.poco_game._dump = lambda *a, **k: root


# ---------------------------------------------------------------- 用例
def test_lobby_screen():
    p = _p()
    root = _node("画布", children=[
        _node("createroom", clickable=True, pos=(0.3, 0.9)),
        _node("addrooms", clickable=True, pos=(0.7, 0.9)),
    ])
    assert p.pdk_room_screen(root) == "lobby"


def test_tea_screen_without_room_id():
    """茶馆分类视图：没有房间号也算茶馆（12-17 实测，判错会去点返回）。"""
    p = _p()
    root = _node("画布", children=[
        _node("Item0", children=[
            _node("text", text="跑得快[3] 12局"),
            _node("text", text="创建房间"),
        ]),
    ])
    assert p.pdk_room_screen(root) == "tea"


def test_playing_is_neither():
    p = _p()
    root = _node("画布", children=[
        _node("PPDKRoomPanel", children=[_node("game")]),
    ])
    assert p.pdk_room_screen(root) == ""


def test_room_id():
    p = _p()
    root = _node("画布", children=[
        _node("roomid", children=[_node("text", text=" 748729 ")]),
    ])
    assert p.pdk_room_id(root) == "748729"


def test_click_text_normalizes_tab():
    """按钮文本是 '同\\t意' → 去空白后能匹配到可点击祖先。"""
    p = _p()
    btn = _node("ok", clickable=True, pos=(0.5, 0.6), children=[
        _node("text", text="同\t意"),
    ])
    root = _node("画布", children=[_node("RoomInvitePanel", children=[btn])])
    assert p.click_text_center(root, "同意", exact=True) == (500, 300)


def test_click_text_exact_skips_title():
    """exact=True 时不能点到含「同意」的标题文字。"""
    p = _p()
    root = _node("画布", children=[
        _node("text", text="玩家X要求开始2人对局，是否同意？"),
    ])
    assert p.click_text_center(root, "同意", exact=True) is None


def test_tea_create_prefers_clickable_ancestor():
    """「创建房间」与「规则」并排：必须点按钮本体，不能点文字节点。"""
    p = _p()
    item = _node("Item1", children=[
        _node("text", text="跑得快[3] 12局"),
        _node("btn", clickable=True, pos=(0.2, 0.5), children=[
            _node("text", text="创建房间"),
        ]),
        _node("text", text="规则"),
    ])
    root = _node("画布", children=[item])
    assert p.pdk_tea_create_center(root) == (200, 250)


def test_tea_create_skips_occupied_seat():
    """已有房间的桌位只有「加入房间」→ 不能拿去建房。"""
    p = _p()
    root = _node("画布", children=[
        _node("Item1", children=[
            _node("text", text="跑得快[3] 12局"),
            _node("text", text="加入房间"),
        ]),
    ])
    assert p.pdk_tea_create_center(root) is None


def test_tea_join_by_room():
    p = _p()
    root = _node("画布", children=[
        _node("Item1", children=[
            _node("text", text="跑得快[3] 12局"),
            _node("text", text="748729"),
            _node("btn", clickable=True, pos=(0.4, 0.6), children=[
                _node("text", text="加入房间"),
            ]),
        ]),
    ])
    assert p.pdk_tea_join_center(root, "748729") == (400, 300)
    # 房间号对不上 → 不能点别人的桌位
    assert p.pdk_tea_join_center(root, "999999") is None


def test_restore_lobby_clicks_hualong():
    root = _node("画布", children=[
        _node("createroom", clickable=True, pos=(0.3, 0.9)),
        _node("addrooms", clickable=True, pos=(0.7, 0.9)),
        _node("btn", clickable=True, pos=(0.1, 0.2), children=[
            _node("text", text="华龙**"),
        ]),
    ])
    loop = _FakeLoop(root)
    _wrap_dump(loop, root)
    assert PdkRoomRestore(loop).handle(root) is True
    assert loop.clicks == [(100, 100)], loop.clicks


def test_restore_tea_joins_with_room():
    root = _node("画布", children=[
        _node("Item1", children=[
            _node("text", text="跑得快[3] 12局"),
            _node("text", text="748729"),
            _node("btn", clickable=True, pos=(0.4, 0.6), children=[
                _node("text", text="加入房间"),
            ]),
        ]),
    ])
    loop = _FakeLoop(root, sched=_FakeSched(room="748729", owner="r1"),
                     robot_id="r2")
    _wrap_dump(loop, root)
    assert PdkRoomRestore(loop).handle(root) is True
    assert loop.clicks == [(400, 300)], loop.clicks


def test_restore_non_owner_waits():
    """没有房间号 + 不是房主 → 什么都不点（只等待）。"""
    root = _node("画布", children=[
        _node("Item1", children=[
            _node("text", text="跑得快[3] 12局"),
            _node("btn", clickable=True, pos=(0.2, 0.5), children=[
                _node("text", text="创建房间"),
            ]),
        ]),
    ])
    loop = _FakeLoop(root, sched=_FakeSched(room="", owner="r1"),
                     robot_id="r2")
    _wrap_dump(loop, root)
    assert PdkRoomRestore(loop).handle(root) is False
    assert loop.clicks == []


def test_restore_ignores_playing_screen():
    root = _node("画布", children=[_node("PPDKRoomPanel", children=[
        _node("game")])])
    loop = _FakeLoop(root)
    _wrap_dump(loop, root)
    assert PdkRoomRestore(loop).handle(root) is False
    assert loop.clicks == []


def main():
    tests = [
        test_lobby_screen,
        test_tea_screen_without_room_id,
        test_playing_is_neither,
        test_room_id,
        test_click_text_normalizes_tab,
        test_click_text_exact_skips_title,
        test_tea_create_prefers_clickable_ancestor,
        test_tea_create_skips_occupied_seat,
        test_tea_join_by_room,
        test_restore_lobby_clicks_hualong,
        test_restore_tea_joins_with_room,
        test_restore_non_owner_waits,
        test_restore_ignores_playing_screen,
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
