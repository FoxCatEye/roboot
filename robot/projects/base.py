# -*- coding: utf-8 -*-
"""项目处理器基类（用户 12-01 项目隔离重构：步骤 1 骨架）。

背景：
    多个项目的代码混在 robot_main.py（1 万行）/
    poco_game_provider.py / manager.py 里，改一个项目可能影响其他项目。
    本模块定义**项目级流程处理器**的统一接口，
    让各项目专属的决策与流程逻辑逐步迁到各自文件里。

设计原则（C 最小版）：
    · robot_main.py 仍是**纯框架**（调度/线程/日志/信号）
    · 项目差异通过 handler 注入：handler = PROJECT_HANDLERS[kb.id]
    · 迁移是**渐进**的：handler 没实现的方法回落到现有逻辑
      （框架用 `handler_implements()` 判断，避免行为变化）
"""
from __future__ import annotations

from typing import Any, Dict, Optional


class HandlerContext(object):
    """传给 handler 的运行上下文（对 RobotLoop 的只读视图）。

    字段按需增加；handler **只读**这些字段，
    写操作仍走 robot_main 的既有方法（保证单一写入点）。
    """

    def __init__(self, loop) -> None:
        self.loop = loop                      # RobotLoop 实例
        self.robot = getattr(loop, "robot", None)
        self.scheduler = getattr(loop, "scheduler", None)
        self.poco_game = getattr(loop, "poco_game", None)
        self.kb = getattr(loop, "kb", None)

    @property
    def use_poco(self) -> bool:
        return bool(getattr(self.loop, "_use_poco", False))


class ProjectHandler(object):
    """项目级流程处理器基类。

    子类按项目实现需要的方法；**未实现的方法返回 None/False**，
    框架据此回落到现有通用逻辑（渐进迁移、可随时停）。
    """

    #: 知识库项目 id（子类必须覆盖）
    id: str = ""

    # ------------------------------------------------------------------
    # 出牌决策
    # ------------------------------------------------------------------

    def decide_discard(self, ctx: HandlerContext) -> Optional[tuple]:
        """出牌决策。

        Returns:
            (tex, 理由) —— tex 为该项目的牌标识（幺地人是 tex 字符串、
            麻将是 kind int）；None = 交给框架默认逻辑。
        """
        return None

    # ------------------------------------------------------------------
    # 吃碰杠胡决策
    # ------------------------------------------------------------------

    def decide_action(self, ctx: HandlerContext) -> Optional[tuple]:
        """操作决策（吃/碰/杠/胡/过）。

        Returns:
            (action, 理由, extra) —— None = 交给框架默认逻辑。
        """
        return None

    # ------------------------------------------------------------------
    # 规则开关判定（麻将专属：番鸡/血战/报听/换三张/定缺）
    # ------------------------------------------------------------------

    def rule_flag(self, ctx: HandlerContext, name: str) -> Optional[bool]:
        """规则开关（项目配置驱动）。

        Args:
            name: fanji_flow / blood_battle / baoting / exchange_three / dingque

        Returns:
            True/False；None = 交给框架默认逻辑。
        """
        return None

    # ------------------------------------------------------------------
    # 阶段识别
    # ------------------------------------------------------------------

    def detect_phase(self, ctx: HandlerContext) -> Optional[str]:
        """识别本机当前阶段/界面。

        Returns:
            阶段标识（项目自定义）；None = 交给框架默认逻辑。
        """
        return None

    # ------------------------------------------------------------------
    # 起牌/偷牌判定（幺地人专属，放基类作通用可选能力）
    # ------------------------------------------------------------------

    def can_qi(self, ctx: HandlerContext) -> Optional[tuple]:
        """是否可起牌。

        Returns:
            (can: bool, detail: str) —— None = 交给框架默认逻辑。
        """
        return None

    def can_tou(self, ctx: HandlerContext) -> Optional[tuple]:
        """是否可偷牌。

        Returns:
            (can: bool, detail: str) —— None = 交给框架默认逻辑。
        """
        return None

    # ------------------------------------------------------------------
    # 胡牌后处理
    # ------------------------------------------------------------------

    def on_hu(self, ctx: HandlerContext) -> Optional[bool]:
        """胡牌后处理（番鸡/血战判定/下叫推进）。

        Returns:
            True = 已处理完毕（框架不再走默认路径）；
            None/False = 交给框架默认逻辑。
        """
        return None

    # ------------------------------------------------------------------
    # 前置阶段（换三张/定缺/报叫等）
    # ------------------------------------------------------------------

    def pre_game_phase(self, ctx: HandlerContext) -> Optional[bool]:
        """开局前置阶段处理。

        Returns:
            True = 本轮已处理（框架直接结束 step）；
            None/False = 交给框架默认逻辑。
        """
        return None

    # ------------------------------------------------------------------
    # 结算决策（幺地人：小局/大局结算该点哪个按钮）
    # ------------------------------------------------------------------

    def decide_settle(self, ctx: HandlerContext,
                      has_next: bool, has_jiesuan: bool,
                      is_actor: bool) -> Optional[tuple]:
        """结算决策：该点哪个按钮。

        Args:
            has_next:     有【准备开始】按钮
            has_jiesuan:  有【进入结算】按钮
            is_actor:     本机是否大局结算执行者

        Returns:
            (action, why) —— action ∈ next/jiesuan/again/agree/wait/none；
            None = 交给框架默认逻辑。
        """
        return None

    # ------------------------------------------------------------------
    # 结算/重开局流程
    # ------------------------------------------------------------------

    def settle_flow(self, ctx: HandlerContext) -> Optional[bool]:
        """小局/大局结算流程处理。

        Returns:
            True = 已处理；None/False = 交给框架默认逻辑。
        """
        return None
