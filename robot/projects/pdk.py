# -*- coding: utf-8 -*-
"""跑得快（PDK）项目处理器（用户 01-01：每个项目独立文件）。

项目专属规则：
    · 牌型：单张/对子/三张/三带一/三带二/顺子/连对/飞机/炸弹
    · AAA 为炸弹（可选开关 robot.pdk_aaa_bomb）
    · 三带2单 只能被 三带2单 接；三带对子 只能被 三带对子 接（不可混用）
    · 出牌策略：最小代价（手数最少优先，保留大牌）

迁移完成度：
    [x] 步骤 5a choose_play（出牌决策 → pdk_strategy）
    [ ] 步骤 5b 流程（_pdk_step / 抬牌 / 点击出牌）
"""
from __future__ import annotations

import logging
from typing import Optional

from robot.projects.base import HandlerContext, ProjectHandler

logger = logging.getLogger(__name__)


class PdkHandler(ProjectHandler):
    """跑得快。"""

    id = "pdk_paodekuai"

    # ------------------------------------------------------------------
    # 出牌决策（步骤 5a 已迁移）
    # ------------------------------------------------------------------

    def choose_play(self, ctx: HandlerContext,
                    cards, last) -> Optional[list]:
        """选择要出的牌（**最小代价策略**，用户 11-13）。

        Args:
            cards: [(suit, rank, tex, (x,y)), ...]（rank 已是牌力值，2=15）
            last:  上一手的 Play 对象，或 None（本机首出）

        Returns: [(suit, rank), ...]；空表示接不上（需点「不要」）
        """
        loop = ctx.loop
        if loop is None:
            return None
        try:
            from robot.engine import pdk_cards as _pdk
            from robot.engine import pdk_strategy as _strat
            from robot.engine import pdk_moves as _mv
            if not cards:
                return []
            hand = [(c[0], c[1]) for c in cards]

            # 评估上下文：对手剩牌数 + 记牌器
            ectx = {"my_count": len(hand)}
            try:
                poco = ctx.poco_game
                if poco is not None:
                    root = poco._dump()
                    cnt = poco.pdk_opponent_counts(root) or {}
                    opp = [v for k, v in cnt.items() if k != "down"]
                    if opp:
                        ectx["opp_min_count"] = min(opp)
                    # 记牌器 = 另外两家的手牌分布（各自视角）
                    rec = poco.pdk_recorder(root) or {}
                    if rec:
                        ectx["recorder"] = rec
                        try:
                            from robot.engine.pdk_phase import (
                                describe_recorder, game_phase, PHASE_NAMES)
                            ph = game_phase(len(hand),
                                            ectx.get("opp_min_count"))
                            loop._emit_log(
                                "INFO",
                                "跑得快：阶段=%s 我方%d张 对手最少%d张 记牌器[%s]"
                                % (PHASE_NAMES.get(ph, ph), len(hand),
                                   ectx.get("opp_min_count", -1),
                                   describe_recorder(rec)))
                        except Exception:
                            pass
            except Exception:
                pass

            play = _strat.choose_move(hand, last, ectx)
            if play is None:
                return []
            # 记录候选与决策依据（便于排查）
            try:
                top = _strat.rank_moves(hand, last, ectx, top=3)
                if top:
                    loop._emit_log(
                        "INFO", "跑得快：候选 %s；选定 %s（%s）"
                        % (_mv.summarize([m for _s, m in top]),
                           _pdk.describe(play),
                           "首出" if last is None
                           else "压过 " + _pdk.describe(last)))
            except Exception:
                try:
                    loop._emit_log(
                        "INFO", "跑得快：选定 %s" % _pdk.describe(play))
                except Exception:
                    pass
            return [(c["suit"], c["rank"]) for c in play.cards]
        except Exception as e:
            logger.debug("[跑得快] 选牌异常：%s", e)
            return None
