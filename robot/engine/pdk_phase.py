# -*- coding: utf-8 -*-
"""跑得快：牌局阶段 + 记牌推测（用户 11-13 第③④点）。

## 第③点：动态权重（开局 / 中盘 / 残局）

根据**对手最少剩牌数**（`playerstatus/{left,right}/cardnum/text`）
和**我方手牌数**判断当前阶段，调整攻防权重：

| 阶段 | 判定 | 策略倾向 |
|---|---|---|
| 开局 opening | 双方都 ≥10 张 | 正常，优先走组合、保留大牌 |
| 中盘 midgame | 对手 5~9 张 | 适度抢出牌权，开始压制 |
| 残局 endgame | **对手 ≤4 张** | **必须压死**，优先出大牌/对子，防关门 |
| 冲刺 sprint | 我方 ≤4 张 | 优先一次走完，不计代价 |

## 第④点：记牌与猜牌

`recorder`（记牌器）给的是**另外两家手牌的点数分布**（实测验证：
记牌器总和 == left+right 剩牌合计）。据此可以：

1. **判断某个牌型是否还可能存在**：
   例如记牌器 `2=0` → 对手没有 2 了，我的 A 就是最大单张。
2. **对手可能剩什么**：
   记牌器里某点数剩余张数 ≥2 → 对手可能有对子。
3. **我方最大牌是否必胜**：
   若记牌器里比某牌更大的点数全为 0 → 该牌是当前最大，可以放心出。

注意：记牌器是**各自视角**（每台机器人不同），必须逐机读取。
"""
from __future__ import annotations

from typing import Dict, List, Optional

# 点数 → 牌力
_RANK_OF = {"2": 15, "a": 14, "k": 13, "q": 12, "j": 11, "10": 10,
            "9": 9, "8": 8, "7": 7, "6": 6, "5": 5, "4": 4, "3": 3}
_RANK_NAME = {v: k for k, v in _RANK_OF.items()}


# ---------------- 第③点：阶段判定 ----------------

def game_phase(my_count: int, opp_min: Optional[int]) -> str:
    """判断牌局阶段。

    Args:
        my_count: 我方手牌数
        opp_min:  对手中**最少**的手牌数（None 表示未知）

    Returns: "sprint" / "endgame" / "midgame" / "opening"
    """
    if my_count <= 4:
        return "sprint"          # 我方快走完：优先一次出完
    if opp_min is not None and opp_min <= 4:
        return "endgame"         # 对手快走完：必须压死
    if opp_min is not None and opp_min <= 9:
        return "midgame"         # 中盘：抢权压制
    if my_count <= 8:
        return "midgame"
    return "opening"


PHASE_NAMES = {"opening": "开局", "midgame": "中盘",
               "endgame": "残局", "sprint": "冲刺"}


# ---------------- 第④点：记牌推测 ----------------

def recorder_to_counts(rec: Dict[str, int]) -> Dict[int, int]:
    """把记牌器（{"2":0,"a":1,...}）转成 {牌力: 剩余张数}。"""
    out: Dict[int, int] = {}
    if not rec:
        return out
    for k, v in rec.items():
        r = _RANK_OF.get(str(k).lower())
        if r is not None:
            try:
                out[r] = int(v)
            except Exception:
                pass
    return out


def is_my_rank_max(rank: int, rec: Dict[str, int]) -> bool:
    """**我这张牌是否已经是场上最大**（对手没有更大的了）。

    记牌器 = 对手手牌分布；若所有比 rank 大的点数都是 0，
    说明对手压不过这张牌 → 可以放心出（"必胜牌"）。
    """
    cnts = recorder_to_counts(rec)
    if not cnts:
        return False
    for r, n in cnts.items():
        if r > rank and n > 0:
            return False
    return True


def opponent_may_have_pair(rank: int, rec: Dict[str, int]) -> bool:
    """对手是否**可能有**该点数的对子（记牌器里该点数剩 ≥2 张）。"""
    cnts = recorder_to_counts(rec)
    return cnts.get(rank, 0) >= 2


def biggest_opp_rank(rec: Dict[str, int]) -> Optional[int]:
    """对手手中**最大**的点数（记牌器里还有牌的最大牌力）。"""
    cnts = recorder_to_counts(rec)
    have = [r for r, n in cnts.items() if n > 0]
    return max(have) if have else None


def safe_ranks(rec: Dict[str, int]) -> List[int]:
    """列出**对手压不过**的点数（这些牌可以先手安全打出）。

    从最大往下：某点数 r 满足「所有 > r 的点数剩余为 0」即安全。
    """
    cnts = recorder_to_counts(rec)
    if not cnts:
        return []
    big = biggest_opp_rank(rec)
    if big is None:
        return [3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]   # 对手没牌了
    # 所有 > big 的点数都安全
    return [r for r in range(big + 1, 16)]


def describe_recorder(rec: Dict[str, int]) -> str:
    """记牌器摘要（日志用）。"""
    if not rec:
        return "无"
    cnts = recorder_to_counts(rec)
    parts = []
    for r in sorted(cnts, reverse=True):
        n = cnts[r]
        if n:
            parts.append("%s×%d" % ({15: "2", 14: "A", 13: "K", 12: "Q",
                                     11: "J", 10: "10"}.get(r, str(r)), n))
    return " ".join(parts) if parts else "对手已无牌"
