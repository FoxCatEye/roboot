# -*- coding: utf-8 -*-
"""綦江麻将项目处理器（用户 12-01：每个项目独立文件）。

项目专属规则：
    · 番鸡流程（fanji_flow=True）—— 胡牌后点【番鸡】→ 播动画 3 秒
      → 进小局结算
    · 报听：无
    · 血战：无（胡牌即本局结束）
    · 定缺：无
    · 换三张：支持（界面证据驱动）
    · 胡牌牌型：坎4对1（4 组顺/刻 + 1 对将）

迁移完成度：
    [x] 步骤 4a 规则开关（rule_flag）
    [ ] 步骤 4b 番鸡流程（on_hu）
"""
from __future__ import annotations

from typing import Optional

from robot.projects.base import HandlerContext, ProjectHandler


class QijiangMahjongHandler(ProjectHandler):
    """綦江麻将。"""

    id = "qijiang_mahjong"

    #: 本项目专属规则（写死，避免被其他项目配置影响）
    HAS_FANJI = True
    HAS_BAOTING = False
    HAS_BLOOD_BATTLE = False
    HAS_DINGQUE = False
    HAS_EXCHANGE_THREE = True

    def rule_flag(self, ctx: HandlerContext,
                  name: str) -> Optional[bool]:
        """綦江麻将规则开关。

        本项目**无报听、无血战、无定缺**，只有番鸡 + 换三张。
        """
        if name == "fanji_flow":
            return self.HAS_FANJI
        if name == "baoting":
            return self.HAS_BAOTING
        if name == "blood_battle":
            return self.HAS_BLOOD_BATTLE
        if name == "dingque":
            return self.HAS_DINGQUE
        if name == "exchange_three":
            # 换三张：项目支持，具体是否在换三张阶段由界面证据判断
            return None if self.HAS_EXCHANGE_THREE else False
        return None
