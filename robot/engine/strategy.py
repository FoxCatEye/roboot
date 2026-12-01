# -*- coding: utf-8 -*-
"""策略引擎：把知识库里的策略字段（禁用牌/风格/分数表）应用到候选出牌。

设计原则：
    - DecisionEngine 里嵌入了一个内联版本（_apply_strategy），便于单次调用
    - 本模块提供「独立可测」的版本：给定 (所有候选, 策略 dict, rules) → 排序后的 (候选, 分数)
    - 两者逻辑保持一致；如需修改策略，同步更新两处或用本模块替换 DecisionEngine 内嵌逻辑

典型用法：
    engine = StrategyEngine()
    ranked = engine.rank(candidates, rules, strategy_dict, snapshot)
"""
from typing import List, Tuple, Optional

from robot.engine.state import GameSnapshot


class StrategyEngine:
    """把知识库策略应用到候选出牌排序。"""

    def __init__(self, forbidden_penalty: float = 1000.0):
        """Args:
            forbidden_penalty: 禁用牌的降分幅度。默认 -1000，实际不可选。
        """
        self.forbidden_penalty = forbidden_penalty

    def rank(self,
             candidates: List[dict],
             rules,
             strategy: dict,
             snapshot: Optional[GameSnapshot] = None) -> List[Tuple[dict, float]]:
        """按策略打分并降序排序。

        Args:
            candidates: tiles.rank_discards 返回的完整候选列表（含"打出此牌后"的各项指标）
            rules: tiles.Rules 对象（用于识别 kind 花色）
            strategy: 知识库 strategy 段 dict
            snapshot: 当前快照，可选，用于额外规则

        Returns:
            [(raw_candidate, score), ...] 分数降序
        """
        strategy = strategy or {}
        forbidden = set(strategy.get("forbidden_tiles", []) or [])
        style = strategy.get("style", "balanced")
        prefer_suits = strategy.get("prefer_suits") or []
        score_table = strategy.get("score_table") or {}

        out: List[Tuple[dict, float]] = []
        for c in candidates:
            k = c["kind"]
            shanten = c.get("shanten", 8)
            draws = c.get("draw_total", 0)
            wins = c.get("win_total", 0)
            safety = c.get("seen", 0)

            # 基础分：向听越小越好；有效进张 / 听牌张数越多越好
            s = 100.0 - shanten * 10.0 + draws * 0.3 + wins * 0.5

            # 清一色偏好
            suit = k // 9 if 0 <= k < 27 else -1
            if suit >= 0 and suit in prefer_suits:
                s += 1.0

            # 风格
            if style == "conservative":
                s += safety * 0.5
            elif style == "aggressive":
                if shanten == 0:
                    s += 5.0
                rank = k % 9 if suit >= 0 else -1
                if 2 <= rank <= 6:
                    s += 0.5

            # 分数表：胡牌候选按加权
            if wins > 0:
                for rule_name, weight in score_table.items():
                    if rule_name in ("平胡", "清一色", "清对", "暗七对", "带归"):
                        if style == "aggressive":
                            s += 0.1 * weight
                        break

            # 禁用牌：大幅下降
            if k in forbidden:
                s -= self.forbidden_penalty

            out.append((c, s))

        out.sort(key=lambda x: -x[1])
        return out

    @staticmethod
    def filter_forbidden(candidates: List[dict], strategy: dict) -> List[dict]:
        """过滤掉禁用牌（保留非禁用项）。"""
        forbidden = set((strategy or {}).get("forbidden_tiles", []) or [])
        return [c for c in candidates if c["kind"] not in forbidden]

    @staticmethod
    def is_forbidden(kind: int, strategy: dict) -> bool:
        return kind in set((strategy or {}).get("forbidden_tiles", []) or [])
