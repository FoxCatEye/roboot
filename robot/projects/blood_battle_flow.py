# -*- coding: utf-8 -*-
"""血战到底共通流程（用户 01-01 步骤 4d）。

**适用项目**（血战类型）：
    · xuezhan_mahjong        血战麻将（恒血战）
    · rongchang_mahjong      荣昌麻将（3/4 人血战，2 人普通）
    · rongchang_yaojibian    荣昌幺鸡变（同上）

**不适用**：qijiang_mahjong（綦江，胡牌即本局结束）

血战规则（用户确认）：
    有人胡牌后，若**剩余未胡玩家 >= 2** 就继续对局，
    否则本局结束（只剩 1 家没胡，没有对手了）。
"""
from __future__ import annotations

import logging

from robot.projects.base import HandlerContext

logger = logging.getLogger(__name__)


class BloodBattleMixin(object):
    """血战继续对局判定（血战类型项目共用）。"""

    #: 继续对局所需的最少未胡家数
    BLOOD_MIN_ALIVE = 2

    def should_continue_blood_battle(self, ctx: HandlerContext) -> bool:
        """本家胡牌后是否应继续对局（剩余未胡 >= 2）。"""
        sch = ctx.scheduler
        if sch is None:
            return False
        try:
            alive = sch.alive_players()
        except Exception:
            return False
        return alive >= self.BLOOD_MIN_ALIVE
