# -*- coding: utf-8 -*-
"""綦江麻将项目处理器（用户 12-01：每个项目独立文件）。

项目专属规则：
    · 番鸡流程（fanji_flow=True）—— 胡牌后点【番鸡】→ 播动画 3 秒
      → 进小局结算
    · 报听：无 / 血战：无（胡牌即本局结束）/ 定缺：无
    · 换三张：支持（界面证据驱动）
    · 胡牌牌型：坎4对1（4 组顺/刻 + 1 对将）

迁移完成度：
    [x] 步骤 4a 规则开关（rule_flag）
    [x] 步骤 4c 番鸡流程（on_hu → run_fanji_flow 实现）
"""
from __future__ import annotations

import logging
import time
from typing import Optional, Tuple

from robot.projects.base import HandlerContext, ProjectHandler
from robot.projects.mahjong_flow import MahjongFlowMixin

logger = logging.getLogger(__name__)


class QijiangMahjongHandler(MahjongFlowMixin, ProjectHandler):
    """綦江麻将。"""

    id = "qijiang_mahjong"

    #: 本项目专属规则（写死，避免被其他项目配置影响）
    HAS_FANJI = True
    HAS_BAOTING = False
    HAS_BLOOD_BATTLE = False
    HAS_DINGQUE = False
    HAS_EXCHANGE_THREE = True

    #: 番鸡动画时长（秒）
    FANJI_ANIMATION_SEC = 3.0
    #: 找按钮重试次数 / 间隔（番鸡按钮胡牌后才弹出，有渲染延迟）
    FANJI_FIND_RETRY = 6
    FANJI_FIND_INTERVAL = 0.5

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

    # ------------------------------------------------------------------
    # 番鸡流程（步骤 4c 已迁移）
    # ------------------------------------------------------------------

    def _find_fanji_button(self, ctx: HandlerContext) -> Optional[Tuple]:
        """定位「番鸡」按钮 → (x, y, conf) 或 None。

        Poco 模式用控件路径（房间面板/Fanji，用户 12-01 提供）；
        识图模式用模板匹配。**带重试**：按钮在胡牌后才弹出。
        """
        loop = ctx.loop
        _poco = ctx.poco_game
        _use_poco = ctx.use_poco and _poco is not None

        def _try_once():
            if _use_poco:
                try:
                    _c = _poco.button_center("fanji")
                    if _c is not None:
                        return (_c[0], _c[1], 1.0)
                except Exception as e:
                    logger.debug("[番鸡] Poco 定位异常：%s", e)
            try:
                return loop._find_other_button("fanji", threshold=0.7)
            except Exception as e:
                logger.debug("[番鸡] 模板匹配异常：%s", e)
                return None

        hit = _try_once()
        if hit:
            return hit
        for _ in range(self.FANJI_FIND_RETRY):
            time.sleep(self.FANJI_FIND_INTERVAL)
            hit = _try_once()
            if hit:
                return hit
        return None

    def run_fanji_flow(self, ctx: HandlerContext) -> bool:
        """番鸡流程：找按钮 → 点击 → 等动画 → 进结算。

        Returns: True = 番鸡完成；False = 无按钮/点击失败（跳过）。
        """
        loop = ctx.loop
        if loop is None:
            return False
        hit = self._find_fanji_button(ctx)
        if not hit:
            loop._emit_log("INFO", "番鸡：未找到「番鸡」按钮，跳过番鸡流程")
            return False
        x, y, conf = hit
        loop._emit_log(
            "INFO", "番鸡：检测到「番鸡」按钮 at (%d,%d)（conf=%.2f）"
            % (x, y, conf))
        ok = False
        try:
            em_index = loop._action_emulator_index()
            if em_index is not None:
                ok = loop._click_at(
                    em_index, x, y, times=1,
                    device_coord=bool(ctx.use_poco and ctx.poco_game is not None))
        except Exception as e:
            logger.debug("[番鸡] 点击失败：%s", e)
        if not ok:
            loop._emit_log("WARN", "番鸡：点击「番鸡」按钮失败，继续正常流程")
            return False
        loop._emit_log(
            "INFO", "番鸡：播放番鸡动画，最多 %.0f 秒（可点击屏幕关闭）"
            % self.FANJI_ANIMATION_SEC)
        try:
            loop._wait_fanji_animation(self.FANJI_ANIMATION_SEC)
        except Exception as e:
            logger.debug("[番鸡] 等待动画异常：%s", e)
        loop._emit_log("INFO", "番鸡：动画结束，进入小局结算界面")
        return True

    def on_hu(self, ctx: HandlerContext) -> Optional[bool]:
        """綦江麻将胡牌后处理：走番鸡流程。

        Returns:
            True  = 番鸡完成（本局结束，走结算）
            False = 无按钮/失败（框架继续走正常胡牌流程）
        """
        if not self.HAS_FANJI:
            return False
        return self.run_fanji_flow(ctx)
