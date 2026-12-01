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

import logging
from typing import Optional

from robot.projects.base import HandlerContext, ProjectHandler
from robot.projects.mahjong_flow import MahjongFlowMixin
from robot.projects.blood_battle_flow import BloodBattleMixin

logger = logging.getLogger(__name__)


class XuezhanMahjongHandler(MahjongFlowMixin, BloodBattleMixin, ProjectHandler):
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

    # ------------------------------------------------------------------
    # 定缺决策（步骤 4d 已迁移）
    # ------------------------------------------------------------------

    def choose_dingque_suit(self, ctx: HandlerContext) -> Optional[str]:
        """选择要打缺的花色（血战 3/4 人局）。

        策略（用户确认）：选手中**张数最少**的花色作为缺门；
        若最少的有多个（并列）→ 随机选一个。

        Returns:
            "wan" / "tiao" / "tong"；手牌未识别到 → None（调用方重试）
        """
        import random as _random
        loop = ctx.loop
        if loop is None:
            return None
        try:
            snap = getattr(loop, "_last_snapshot", None)
            hand = list(getattr(snap, "hand", []) or [])
            if not hand:
                # 手牌没识别到就绝不瞎选
                try:
                    loop._emit_log_throttled(
                        "WARN", "定缺：本机手牌未识别到，暂不选择",
                        key="dingque_no_hand", interval=3.0)
                except Exception:
                    pass
                return None
            # 只统计当前规则启用的花色（2 人局只有条/筒）
            rules = {}
            try:
                rules = loop._effective_rules() or {}
            except Exception:
                rules = {}
            suits = list(rules.get("active_suits") or [0, 1, 2])
            cnt = {s: 0 for s in suits}
            for k in hand:
                if 0 <= k < 27 and (k // 9) in cnt:
                    cnt[k // 9] += 1
            if not cnt:
                return None
            min_n = min(cnt.values())
            cands = [s for s, n in cnt.items() if n == min_n]
            suit = _random.choice(cands)
            _name = {0: "万", 1: "条", 2: "筒"}
            detail = " ".join("%s%d" % (_name[s], cnt[s])
                              for s in sorted(cnt))
            try:
                if len(cands) > 1:
                    loop._emit_log(
                        "INFO",
                        "定缺：候选花色 %s 张数并列最少（%d 张），随机选「%s」"
                        % ("/".join(_name[s] for s in cands), min_n,
                           _name[suit]))
                else:
                    loop._emit_log(
                        "INFO",
                        "定缺：手牌分布 %s，选最少花色「%s」（%d 张）"
                        % (detail, _name[suit], min_n))
            except Exception:
                pass
            return {0: "wan", 1: "tiao", 2: "tong"}[suit]
        except Exception as e:
            logger.debug("[定缺] 选择花色异常：%s", e)
            return None

