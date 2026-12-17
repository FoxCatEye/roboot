# -*- coding: utf-8 -*-
"""跑得快：掉回大厅 / 茶馆后的**自动回房**流程（用户 12-17）。

移植自参考实现 `E:\Test_project\AI_robot\_run.py`（实机验证过的同一套路径）。

## 为什么需要

机器人掉线、被踢、或大局结算后没跟上「同意」，界面会停在
**大厅** 或 **茶馆**。原来的 `PdkHandler.step()` 在这里直接
`return None`（`pdk_is_card_game()` 为 False）→ 主循环只会「等待」，
**永远回不到牌局**，只能人工把机器人一台台点回去。

## 流程（用户 12-16 指定，必须走茶馆）

```
大厅 → 点【华龙**】 → 茶馆（可视化桌位列表）
  房主：点「跑得快[3] 12局」的【创建房间】 → 读到房间号 → 广播给全场
  其余：在茶馆找到该房间号的桌位 → 点【加入房间】
  → 各自点【准备】 → 开局
```

## 纪律（实机踩过的坑）

· **只有房主建房**：茶馆里每台点「创建房间」都会各自建一间房，
  其余机器人必须用**房间号**加入，否则永远开不了局。
· **茶馆的「返回大厅」只切画面**，人还在房间内 → 不能据此判断是否离房，
  而且**从不点它**（点了会把机器人退出房间）。
· 每一步都「**能定位到控件才点**」，定位不到就什么都不做（只等待）。
· 所有按钮文字都读 `payload["text"]` 并**去掉所有空白**
  （按钮文本里是 TAB：`'同\t意'`），见 `poco_game_provider._node_texts()`。
"""
from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

#: 建房后等房间号渲染出来的轮询次数 / 间隔（参考实现用 14 × 0.6s）
_ROOM_ID_POLL = 14
_ROOM_ID_INTERVAL = 0.6


class PdkRoomRestore(object):
    """掉回大厅/茶馆后的自动回房（每一步只做一个动作，靠主循环反复调用推进）。"""

    def __init__(self, loop):
        self.loop = loop

    # ------------------------------------------------------------ 内部
    def _pg(self):
        return getattr(self.loop, "poco_game", None)

    def _sch(self):
        return getattr(self.loop, "scheduler", None)

    def _rid(self) -> str:
        """本机 robot_id。"""
        try:
            return str(getattr(getattr(self.loop, "robot", None), "id", "") or "")
        except Exception:
            return ""

    def _click(self, center, label: str) -> bool:
        """点一个坐标（能点才点，点完打日志）。"""
        if not center:
            return False
        try:
            em = self.loop._primary_emulator_index()
        except Exception:
            em = None
        if em is None:
            return False
        try:
            ok = bool(self.loop._click_at(em, center[0], center[1], times=1,
                                          device_coord=True))
        except Exception as e:
            logger.debug("[跑得快][回房] 点击异常：%s", e)
            ok = False
        if ok:
            try:
                self.loop._emit_log(
                    "INFO", "跑得快：回房 → 点击「%s」at (%d,%d)"
                    % (label, center[0], center[1]))
            except Exception:
                pass
        return ok

    def _throttle(self, msg: str, key: str, interval: float = 8.0) -> None:
        try:
            self.loop._emit_log_throttled("INFO", msg, key=key,
                                          interval=interval)
        except Exception:
            pass

    # ------------------------------------------------------------ 对外
    def handle(self, root=None) -> bool:
        """处理一次大厅/茶馆界面。

        Returns: True 表示本轮已经动手（调用方应结束本 step）。
        """
        pg = self._pg()
        if pg is None:
            return False
        if root is None:
            try:
                root = pg._dump()
            except Exception:
                root = None
        if not root:
            return False
        try:
            scr = pg.pdk_room_screen(root)
        except Exception:
            scr = ""
        if scr == "lobby":
            # 掉回大厅 → 下次进牌局要重新走一遍恢复流程（2/3 批移植）
            try:
                self.loop._pdk_in_game = False
            except Exception:
                pass
            return self._from_lobby(pg, root)
        if scr == "tea":
            try:
                self.loop._pdk_in_game = False
            except Exception:
                pass
            return self._from_tea(pg, root)
        return False

    def _from_lobby(self, pg, root) -> bool:
        """大厅 → 点【华龙**】进茶馆。"""
        c = None
        try:
            c = pg.pdk_tea_goto_center(root)
        except Exception:
            c = None
        if not c:
            self._throttle("跑得快：在大厅但没找到【华龙】茶馆入口 → 等待",
                           "pdk_room_lobby", 10.0)
            return False
        return self._click(c, "华龙茶馆")

    def _from_tea(self, pg, root) -> bool:
        """茶馆 → 房主建房 / 其余按房间号加入。"""
        sch = self._sch()
        rid = self._rid()
        room = ""
        owner = ""
        if sch is not None:
            try:
                room = str(sch.pdk_room_id() or "")
            except Exception:
                room = ""
            try:
                owner = str(sch.pdk_room_owner() or "")
            except Exception:
                owner = ""

        # ① 已有房间号 → 加入
        if room:
            c = None
            try:
                c = pg.pdk_tea_join_center(root, room)
            except Exception:
                c = None
            if c:
                return self._click(c, "加入房间 %s" % room)
            # 找不到该房间号的桌位：可能已经加入（等界面切到牌局），只等待
            self._throttle("跑得快：茶馆里没找到房间号 %s 的桌位 → 等待"
                           % room, "pdk_room_join_wait", 8.0)
            return False

        # ② 还没有房间号 → 只有房主建房
        if owner and rid and owner != rid:
            self._throttle("跑得快：等待房主（%s）建房…" % owner,
                           "pdk_room_wait_owner", 8.0)
            return False

        c = None
        try:
            c = pg.pdk_tea_create_center(root)
        except Exception:
            c = None
        if not c:
            self._throttle(
                "跑得快：茶馆里没找到「跑得快[3] 12局」的空桌位（创建房间）"
                " → 等待", "pdk_room_create_miss", 8.0)
            return False
        if not self._click(c, "创建房间"):
            return False
        # 建房后轮询房间号（roomid 的 TMP 文本不是立刻可读）
        for _ in range(_ROOM_ID_POLL):
            time.sleep(_ROOM_ID_INTERVAL)
            try:
                _r = pg._dump()
                _id = pg.pdk_room_id(_r)
            except Exception:
                _id = None
            if _id:
                if sch is not None:
                    try:
                        sch.pdk_set_room_id(_id, rid)
                    except Exception:
                        pass
                try:
                    self.loop._emit_log(
                        "INFO", "跑得快：建房成功，房间号 %s（已通知全场）" % _id)
                except Exception:
                    pass
                return True
        self._throttle("跑得快：已点【创建房间】但没读到房间号 → 稍后重试",
                       "pdk_room_no_id", 6.0)
        return True
