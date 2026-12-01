# -*- coding: utf-8 -*-
"""机器人会话状态与决策数据结构。

牌种编码与 advisor.tiles 保持一致：
    kind = suit * 9 + (rank - 1)
    suit: 0=万 1=条 2=筒；花牌 kind >= 27
    kind_name(k) 由 tiles.kind_name 提供

本模块只做纯数据结构，不依赖 Qt / ADB / OpenCV，方便单元测试。
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

KIND_WAN = 0
KIND_TIAO = 1
KIND_TONG = 2


@dataclass
class Meld:
    """一次副露（碰/杠/吃）。

    Attributes:
        type: "pong" / "gang" / "chi"
        kind: 牌种 kind（同 GameSnapshot.hand 的编码）
        gang_type: 仅 gang 有意义："an"=暗杠(手里4张) / "ming"=明杠 /
                   "bu"=补杠(碰后摸到第4张)。只用于日志与瞬时校验。
    """
    type: str
    kind: int
    gang_type: str = ""

    def tile_count(self) -> int:
        """这个副露占几张牌（用于"已现张"统计）：杠 4 张，碰/吃 3 张。"""
        return 4 if self.type == "gang" else 3

    def hand_delta(self) -> int:
        """这一手操作让手牌减少了几张（相对 14 张基准）。

        **三种副露都是 -3，没有例外**（用户实测校正）：

            碰    ：别人回合手牌 13 张，拿出 2 张 -> 11 张，不摸牌
            直杠  ：别人回合手牌 13 张，拿出 3 张 -> 10 张，补摸 1 张 -> 11 张
            暗杠  ：自己回合手牌 14 张，拿出 4 张 -> 10 张，补摸 1 张 -> 11 张
            补杠  ：原有碰(11 张)，拿出 1 张 -> 10 张，补摸 1 张 -> 11 张

        统一结论：`手牌 = 14 - 3 * 副露组数`。

        历史 bug：直杠曾写成 -2（按"手牌 3 张 + 别人 1 张，补摸 1 张"算），
        那是从 14 张起算的错误推导 —— 直杠发生在**别人回合**，
        当时手牌只有 13 张，不是 14 张。用 -2 会算出期望 12 张，
        而实测 11 张永远对不上，`_fix_meld_by_hand_size()` 于是把
        直杠一律"校正"成暗杠（实测 14:29:06 直杠被判成暗杠）。

        补杠同理必须是 3，不能是 0 —— 否则会把期望值算回 14 张。
        """
        if self.type == "pong":
            return 3
        if self.type == "gang":
            # 暗杠/直杠/补杠一律 -3（见上面的推导）
            return 3
        return 3

    def to_tuple(self):
        return (self.type, self.kind)


@dataclass
class GameSnapshot:
    """一次识别到的完整牌桌状态。

    Attributes:
        hand: 我的手牌（13 或 14 张 kind 列表，按从左到右排列）
        hand_boxes: 与 hand 一一对应的牌面外接框 (x1, y1, x2, y2)，截图坐标系
        drawn: 刚摸到的牌 kind（未和 hand 合并，用于决策时区分处理）；None 表示无
        discards: 各家打出牌。{seat_idx: [kind, ...]}，seat 0 通常为自家
        melds: 别家明牌组合（只用于"已现张"统计）。
            {seat_idx: [(type, kind), ...]}，type ∈ {chi, pong, gang}
        my_melds: 自家副露（碰/杠），按发生顺序记录。
            决策时用 len(my_melds) 推算期望手牌数、以及向听计算的目标面子数。
        wall_remain: 牌墙剩余张数；None 表示未识别到
        seat: 机器人自身座位索引
        round_index: 本局第几轮（1 起）
    """
    hand: List[int] = field(default_factory=list)
    hand_boxes: List[Tuple[int, int, int, int]] = field(default_factory=list)
    # 每张手牌的花色判定结果（0=万 1=条 2=筒），与 hand 一一对应
    hand_suits: List[Optional[int]] = field(default_factory=list)
    # 花色判定的可靠程度（True=结构特征明确判定；False=存疑）
    hand_suit_confident: List[bool] = field(default_factory=list)
    drawn: Optional[int] = None
    discards: Dict[int, List[int]] = field(default_factory=dict)
    melds: Dict[int, List[Tuple[str, int]]] = field(default_factory=dict)
    my_melds: List["Meld"] = field(default_factory=list)
    wall_remain: Optional[int] = None
    seat: int = 0
    round_index: int = 1
    # 结算界面占位快照（用户 11-10 方案A）：结算面板覆盖了牌桌，
    # 牌张控件在 Poco 树里仍 visible=True。为防误识别，结算界面直接返回
    # 空手牌/空副露的占位快照并置 settle_covered=True——消费方据此
    # **跳过**牌张相关逻辑（副露校正、出牌决策等）。
    settle_covered: bool = False

    # ------------------------------------------------------------------
    # 副露（碰/杠）
    # ------------------------------------------------------------------

    def add_meld(self, type: str, kind: int, gang_type: str = "") -> "Meld":
        """记录一次碰/杠。只有实际做了这个操作的机器人需要调用。"""
        m = Meld(type=type, kind=kind, gang_type=gang_type)
        self.my_melds.append(m)
        return m

    def meld_count(self) -> int:
        """自家副露数量（碰/杠各算 1 个面子）。"""
        return len(self.my_melds)

    def clear_melds(self) -> None:
        """清空副露记录。对局结束（有人胡牌 / 重开局）时必须调用。"""
        self.my_melds.clear()

    def hand_delta(self) -> int:
        """本局副露累计让手牌减少了多少张（规则见 Meld.hand_delta）。"""
        return sum(m.hand_delta() for m in self.my_melds)

    def expected_hand_size(self) -> int:
        """决策时期望的手牌张数。

        以 14 张为基准，按 Meld.hand_delta() 递减，最少 2 张
        （4 个碰时手牌正好只剩 1 对将）。
        """
        return max(2, 14 - self.hand_delta())

    # ------------------------------------------------------------------
    # 可见牌
    # ------------------------------------------------------------------

    def all_visible(self) -> Dict[int, int]:
        """场上所有已出现的牌（除自己手牌和刚摸牌）的 Counter。

        包含：各家打出的牌 + 各家副露。**碰算 3 张、杠算 4 张**——
        听牌张数计算依赖这个，算少了会把已经绝张的牌当成还能摸到。
        """
        seen: Dict[int, int] = {}
        for kinds in self.discards.values():
            for k in kinds:
                seen[k] = seen.get(k, 0) + 1
        # 自家副露
        for m in self.my_melds:
            seen[m.kind] = seen.get(m.kind, 0) + m.tile_count()
        # 别家副露（旧格式 (type, kind)，不记录吃的具体牌）
        for _seat, melds in self.melds.items():
            for item in melds:
                if not isinstance(item, (list, tuple)) or len(item) < 2:
                    continue
                mtype, mkind = item[0], item[1]
                if mtype == "chi":
                    # 吃是 3 张不同的牌，旧格式没有记录具体牌种，无法精确计入
                    continue
                n = 4 if mtype == "gang" else 3
                seen[mkind] = seen.get(mkind, 0) + n
        return seen

    def hand_with_drawn(self) -> List[int]:
        """14 张手牌 = 13 张 + 刚摸（用于打分）。"""
        if self.drawn is None:
            return list(self.hand)
        return list(self.hand) + [self.drawn]

    def hand_suit_names(self) -> List[str]:
        """返回手牌花色名列表（用于日志展示）。"""
        names = {0: "万", 1: "条", 2: "筒"}
        return [names.get(s, "?") if s is not None else "?" for s in self.hand_suits]

    def to_dict(self) -> dict:
        return {
            "hand": list(self.hand),
            "hand_boxes": [list(b) for b in self.hand_boxes],
            "hand_suits": list(self.hand_suits),
            "hand_suit_confident": list(self.hand_suit_confident),
            "drawn": self.drawn,
            "discards": {k: list(v) for k, v in self.discards.items()},
            "melds": {k: [list(m) for m in v] for k, v in self.melds.items()},
            "my_melds": [{"type": m.type, "kind": m.kind, "gang_type": m.gang_type}
                         for m in self.my_melds],
            "wall_remain": self.wall_remain,
            "seat": self.seat,
            "round_index": self.round_index,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "GameSnapshot":
        my_melds = []
        for m in (d.get("my_melds") or []):
            if isinstance(m, dict):
                my_melds.append(Meld(type=m.get("type", ""), kind=int(m.get("kind", -1)),
                                     gang_type=m.get("gang_type", "")))
            elif isinstance(m, (list, tuple)) and len(m) >= 2:
                my_melds.append(Meld(type=m[0], kind=int(m[1]),
                                     gang_type=(m[2] if len(m) > 2 else "")))
        return cls(
            hand=list(d.get("hand", [])),
            drawn=d.get("drawn"),
            discards={int(k): list(v) for k, v in (d.get("discards") or {}).items()},
            melds={int(k): [tuple(m) for m in v] for k, v in (d.get("melds") or {}).items()},
            my_melds=my_melds,
            wall_remain=d.get("wall_remain"),
            seat=int(d.get("seat", 0)),
            round_index=int(d.get("round_index", 1)),
        )


@dataclass
class DiscardCandidate:
    """一张候选出牌的评估结果（供 UI 展示与策略引擎排序）。"""
    kind: int
    name: str
    count: int
    shanten: int
    win_total: int
    draw_total: int
    safety: int
    score: float = 0.0
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "name": self.name,
            "count": self.count,
            "shanten": self.shanten,
            "win_total": self.win_total,
            "draw_total": self.draw_total,
            "safety": self.safety,
            "score": round(self.score, 3),
            "reason": self.reason,
        }


@dataclass
class Decision:
    """机器人一次决策输出。

    action 取值：
        - "discard"：打出 recommended
        - "win"：胡牌
        - "pass"：过
        - "pong" / "gang" / "chi"：碰 / 杠 / 吃
        - "idle"：当前无需动作（等待下家出牌等）
    """
    action: str = "idle"
    recommended: Optional[int] = None
    score: float = 0.0
    confidence: float = 0.0
    reasoning: str = ""
    alternatives: List[DiscardCandidate] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "action": self.action,
            "recommended": self.recommended,
            "score": round(self.score, 3),
            "confidence": round(self.confidence, 3),
            "reasoning": self.reasoning,
            "alternatives": [a.to_dict() for a in self.alternatives],
            "metadata": dict(self.metadata),
        }


# 常用 kind 常量（供快速书写测试与规则）
def wan(n: int) -> int:
    """万 1-9。"""
    return KIND_WAN * 9 + (n - 1)


def tiao(n: int) -> int:
    """条 1-9。"""
    return KIND_TIAO * 9 + (n - 1)


def tong(n: int) -> int:
    """筒 1-9。"""
    return KIND_TONG * 9 + (n - 1)
