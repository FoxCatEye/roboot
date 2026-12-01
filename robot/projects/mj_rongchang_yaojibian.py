# -*- coding: utf-8 -*-
"""荣昌幺鸡变项目处理器（用户 12-01：每个项目独立文件）。

项目专属规则：
    · 报听流程（baoting=True）—— 与荣昌麻将同源
    · 幺鸡变：幺鸡可当万能牌（具体规则见知识库）
    · 番鸡：无 / 血战：无 / 定缺：无
    · 换三张：支持
    · 按人数规则：2 / 3 / 4 人

迁移完成度：
    [x] 步骤 4a 规则开关（rule_flag）
    [ ] 步骤 4b 报听流程 + 幺鸡变牌型
"""
from __future__ import annotations

from typing import Optional

from robot.projects.base import HandlerContext, ProjectHandler
from robot.projects.mahjong_flow import MahjongFlowMixin
from robot.projects.blood_battle_flow import BloodBattleMixin
from robot.projects.baoting_flow import RongchangBaotingMixin


class RongchangYaojibianHandler(MahjongFlowMixin, BloodBattleMixin, RongchangBaotingMixin, ProjectHandler):
    """荣昌幺鸡变（含报听流程）。"""

    id = "rongchang_yaojibian"

    #: 本项目专属规则
    HAS_FANJI = False
    HAS_BAOTING = True
    # **血战按人数**（用户 12-01）：3/4 人是血战，2 人不是
    BLOOD_BATTLE_BY_PLAYERS = {2: False, 3: True, 4: True}
    HAS_DINGQUE = False
    HAS_EXCHANGE_THREE = True
    #: 幺鸡（1 条）可当万能牌
    HAS_WILDCARD_YAOJI = True

    def _blood_battle(self, ctx: HandlerContext) -> bool:
        """按人数判断是否血战（3/4 人 = 血战，2 人 = 普通）。"""
        n = 3
        try:
            n = int(ctx.loop._player_count())
        except Exception:
            n = 3
        return bool(self.BLOOD_BATTLE_BY_PLAYERS.get(n, False))

    def rule_flag(self, ctx: HandlerContext,
                  name: str) -> Optional[bool]:
        """荣昌幺鸡变规则开关。"""
        if name == "baoting":
            return self.HAS_BAOTING
        if name == "fanji_flow":
            return self.HAS_FANJI
        if name == "blood_battle":
            # **血战按人数**（用户 12-01）：3/4 人血战，2 人普通
            return self._blood_battle(ctx)
        if name == "dingque":
            return self.HAS_DINGQUE
        if name == "wildcard_yaoji":
            return self.HAS_WILDCARD_YAOJI
        if name == "exchange_three":
            return None if self.HAS_EXCHANGE_THREE else False
        return None
