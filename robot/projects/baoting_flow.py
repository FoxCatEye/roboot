# -*- coding: utf-8 -*-
"""荣昌系列共通：报听（报叫）流程（用户 01-01 步骤 4c）。

荣昌麻将 与 荣昌幺鸡变 共用这套报听流程 —— 放在独立模块，
两个项目文件各自继承，避免重复实现、也避免污染其他项目。

报听流程（用户确认）：
    ① 轮到自己时，先看操作区有无「报听(报叫)」按钮
    ② 有 → 点击报听（仅一次），之后本小局**只查杠/胡**、不再主动出牌
    ③ 报听后由游戏自动出牌，机器人绝不双击手牌

注：报听按钮与「胡」位置极近（实测差 ~6px），阈值 0.80 +
    位置互斥校验，避免把「胡」误判成报听。
"""
from __future__ import annotations

import logging
from typing import Optional

from robot.projects.base import HandlerContext, ProjectHandler

logger = logging.getLogger(__name__)


class RongchangBaotingMixin(object):
    """报听流程实现（荣昌系列共用）。"""

    #: 报听按钮匹配阈值（用户实测：0.7 会把「胡」误判成报听）
    BAOTING_THRESHOLD = 0.80
    #: 位置互斥校验半径（像素）
    BAOTING_CONFLICT_RADIUS = 40

    # ------------------------------------------------------------------
    # 报听按钮检查与点击
    # ------------------------------------------------------------------

    def try_baoting(self, ctx: HandlerContext) -> Optional[bool]:
        """检查并点击「报听(报叫)」按钮。

        Returns:
            True  = 已点击报听（或已处于报听状态）
            False = 无按钮 / 判定为误判 / 无需报听
        """
        loop = ctx.loop
        if loop is None:
            return False
        # 已在报听状态 → 无需重复
        if getattr(loop, "_baoting", False):
            return True
        try:
            hit = loop._find_other_button(
                "baojiao", threshold=self.BAOTING_THRESHOLD)
            if not hit:
                return False
            bx, by, bconf = hit
            # **位置互斥校验**：若同一位置也能匹配到胡/碰/杠，
            # 说明是这些按钮被误认成报听 → 宁可不点
            for other, label in (("hu", "胡"), ("peng", "碰"), ("gang", "杠")):
                try:
                    om = loop._find_other_button(other, threshold=0.75)
                except Exception:
                    om = None
                if not om:
                    continue
                ox, oy, oconf = om
                r = self.BAOTING_CONFLICT_RADIUS
                if abs(ox - bx) <= r and abs(oy - by) <= r:
                    loop._emit_log_throttled(
                        "WARN",
                        "报听候选 (%.2f) 与「%s」(%.2f) 位置重合，判为误判，跳过"
                        % (bconf, label, oconf),
                        key="baoting_conflict", interval=10.0)
                    return False
            if loop._click_other_button(
                    "baojiao", "报听", threshold=self.BAOTING_THRESHOLD):
                loop._baoting = True
                loop._baoting_done = True
                try:
                    loop._reset_fail("baoting")
                except Exception:
                    pass
                loop._emit_log(
                    "INFO",
                    "已点击「报听」按钮 → 本小局进入报听状态："
                    "只检查杠/胡，不再主动出牌")
                # 报叫检查后 → 设置麻将默认问询顺序（用户 12-01）
                try:
                    loop._mj_setup_play_order("报叫后")
                except Exception:
                    pass
                return True
        except Exception as ex:
            logger.debug("[报听] 点击异常：%s", ex)
        return False
