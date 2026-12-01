# -*- coding: utf-8 -*-
"""血战麻将项目处理器（用户 12-01：每个项目独立文件）。

项目专属规则：
    · 血战到底（blood_battle=True）—— 有人胡牌后本局**继续**，
      直到只剩 1 家未胡
    · 定缺（has_dingque）—— 3/4 人局需定缺
    · 番鸡：无 / 报听：无
    · 换三张：支持
    · 按人数规则：2 / 3 / 4 人

迁移完成度：
    [x] 步骤 4a 规则开关（rule_flag）
    [ ] 步骤 4b 血战继续对局判定
    [ ] 步骤 4c 定缺流程
"""
from __future__ import annotations

from typing import Optional

from robot.projects.base import HandlerContext, ProjectHandler


class XuezhanMahjongHandler(ProjectHandler):
    """血战麻将（血战到底）。"""

    id = "xuezhan_mahjong"

    #: 本项目专属规则
    HAS_FANJI = False
    HAS_BAOTING = False
    HAS_BLOOD_BATTLE = True
    HAS_DINGQUE = True
    HAS_EXCHANGE_THREE = True

    def rule_flag(self, ctx: HandlerContext,
                  name: str) -> Optional[bool]:
        """血战麻将规则开关。

        本项目**有血战、有定缺、无番鸡、无报听**。
        """
        if name == "blood_battle":
            return self.HAS_BLOOD_BATTLE
        if name == "dingque":
            # 定缺实际还看人数（3/4 人局）——交给框架按人数判断
            return None
        if name == "fanji_flow":
            return self.HAS_FANJI
        if name == "baoting":
            return self.HAS_BAOTING
        if name == "exchange_three":
            return None if self.HAS_EXCHANGE_THREE else False
        return None
