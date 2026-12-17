# -*- coding: utf-8 -*-
"""跑得快：出牌代价评估（用户 11-13 第②点「最小代价」策略）。

核心思想：
    同一手牌往往有多种出法，要选**代价最小**的那种。
    「代价」= 出完这手后，剩余手牌变得更难走 / 损失了关键牌。

评分维度（分数越低越好）：
    1. **手数损失**：出牌后剩余手牌需要几手才能走完（越少越好）。
       这是最核心的指标 —— 手数越少越接近走完。
    2. **拆散惩罚**：把顺子/连对/三张拆成散牌 → 加分（惩罚）。
    3. **大牌保留**：出掉 2/A/K 等大牌 → 加分（惩罚），
       留着它们后续压制对手。
    4. **炸弹保留**：拆炸弹 → 重罚。
    5. **残局调整**（第③点）：对手剩牌少时，优先出能压死的大牌。

用法：
    choose_move(hand, last, ctx) -> Optional[Play]
        ctx 里可带 opponent_counts / recorder / my_count 等信息。
"""
from __future__ import annotations

import logging
import time

from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

from robot.engine.pdk_cards import (
    Play, RANK_DISPLAY, _SEQ_MAX, _STRAIGHT_MIN, _PAIR_SEQ_MIN,
    _PLANE_MIN, _group_by_rank, parse_cards, identify,
)
from robot.engine.pdk_moves import enumerate_moves


# ---------------- 手数估算 ----------------

#: 手数估算的**跨调用缓存**（用户 12-02 性能修复）
#   key = ((点数, 张数), ...) 排序后的元组，value = 最少手数
#   为什么需要：choose_move 对每个候选都调一次 estimate_hands，
#   若每次都用独立 memo，同一子状态会被重复计算几十次
#   —— 实测 16 张全散牌单次决策 37.5 秒。
_HANDS_CACHE: Dict[tuple, int] = {}
_HANDS_CACHE_MAX = 20000

#: 单次手数估算的**时间上限**（用户 12-02）
#   DFS 最坏情况（16 张全散）要 4.8 秒，会拖住机器人。
#   这里设硬上限，超时返回"当前已找到的最优值"（足够好即可）。
_HANDS_TIME_BUDGET = 0.35
_HANDS_EVAL_BUDGET = 20000       # 最多展开多少个状态

#: **choose_move 整体时间预算**（用户 12-02）
#   每个候选都会调 estimate_hands，极端手牌下累计会超时。
#   超出后跳过剩余候选，用已评估的最优返回（足够好）。
_CHOOSE_TIME_BUDGET = 0.8


def kb_score(hand, play) -> tuple:
    """知识库口径的局面分：**(剩余手数, 剩余张数 + 10×剩余炸弹数)**，越小越好。

    主键 = 出完这手后剩余手牌**还要几手**才出得完（回合成本，最关键）；
    次键 = 剩余张数 + 10×剩余炸弹数（≈ 预计输分：剩 N 张 = N×底分，
           每个还没出去的炸弹再 +10 分）。

    对齐参考实现 `AI_robot/_me.py:214-230`。
    「不破坏组合」在这里自然体现：为了凑三带二去拆连对/顺子，
    剩余手牌会被切成更多手 → 主键变大 → 该候选被淘汰。
    """
    cnt: Dict[int, int] = {}
    for c in parse_cards(hand):
        cnt[c["rank"]] = cnt.get(c["rank"], 0) + 1
    for c in (play.cards or []):
        r = c["rank"] if isinstance(c, dict) else int(c)
        cnt[r] = cnt.get(r, 0) - 1
    rem = {r: n for r, n in cnt.items() if n > 0}
    if not rem:
        return (-1, 0)                 # 出完：最优
    bombs = sum(1 for n in rem.values() if n >= 4)
    return (estimate_hands(None, rem), sum(rem.values()) + 10 * bombs)


def estimate_hands(groups: Dict[int, List], counts: Dict[int, int]) -> int:
    """计算剩余手牌最少需要**几手**才能走完（最优搜索，用户 12-02）。

    **为什么不用贪心**：贪心按固定顺序（飞机→顺子→连对→三张→对子→单张）
    抽取，会为了凑顺子而拆掉连对，导致手数偏大。
    实测：AA QQ JJJ 1010 99 7 5 33（15张）
      贪心 → 6 手
      最优 → 5 手（三带二 JJJ+5+7 / 连对 99 1010 / 33 / QQ / AA）

    算法：带记忆化的 DFS。每层枚举"当前可以出的一手牌型"，
    递归求剩余牌的最少手数，取最小值。

    复杂度控制：
      · 记忆化 key = 排序后的 (点数, 张数) 元组
      · 只枚举"最大连续段"的顺子/连对/飞机，避免重复
      · 手牌种类最多 15 种，实际状态数远小于理论上限
    """
    c = {int(r): int(n) for r, n in (counts or {}).items() if n > 0}
    if not c:
        return 0
    key = tuple(sorted(c.items()))
    hit = _HANDS_CACHE.get(key)
    if hit is not None:
        return hit
    # 容量控制：超限清一半（简单策略，够用）
    if len(_HANDS_CACHE) >= _HANDS_CACHE_MAX:
        for _k in list(_HANDS_CACHE)[: _HANDS_CACHE_MAX // 2]:
            _HANDS_CACHE.pop(_k, None)
    v = _min_hands(c, {}, [time.time() + _HANDS_TIME_BUDGET, 0])
    _HANDS_CACHE[key] = v
    return v


def _min_hands(c: Dict[int, int], memo: Dict[tuple, int],
               _budget: Optional[list] = None) -> int:
    """DFS 求最少手数（c = {点数: 张数}）。

    预算控制（用户 12-02）：_budget = [截止时间戳, 已展开状态数]，
    超时就返回"当前已找到的最优"（贪心式剪枝，牺牲绝对最优换响应速度）。
    16 张全散牌最坏要 4.8 秒，不可接受。
    """
    import time as _t
    c = {r: n for r, n in c.items() if n > 0}
    if not c:
        return 0
    key = tuple(sorted(c.items()))
    if key in memo:
        return memo[key]

    # 预算检查（超时/超量 → 用一个快速下界顶上）
    if _budget is not None:
        _budget[1] += 1
        if _budget[1] > _HANDS_EVAL_BUDGET or _t.time() > _budget[0]:
            return _fast_lower_bound(c)

    best = [99]

    # ① 炸弹（4 张同点）→ 1 手
    for r, n in list(c.items()):
        if n >= 4:
            nc = dict(c)
            nc[r] -= 4
            v = 1 + _min_hands(nc, memo, _budget)
            if v < best[0]:
                best[0] = v
            break        # 一次只试一个炸弹，其余递归会覆盖

    # ② 飞机（连续三张，至少 _PLANE_MIN 组）
    _try_runs(c, memo, best, need=3, min_len=_PLANE_MIN, cost_per=3, _budget=_budget)

    # ③ 连对（连续对子，至少 _PAIR_SEQ_MIN 组）
    _try_runs(c, memo, best, need=2, min_len=_PAIR_SEQ_MIN, cost_per=2, _budget=_budget)

    # ④ 顺子（连续单张，至少 _STRAIGHT_MIN 张）
    _try_runs(c, memo, best, need=1, min_len=_STRAIGHT_MIN, cost_per=1, _budget=_budget)

    # ⑤ **三带二 / 三带一**（用户 12-02 补充）
    #    之前漏了这两种牌型，而"三带二 JJJ+5+7"正是最优拆法的核心。
    for r in sorted(c):
        if c[r] < 3:
            continue
        # 三带一：带一张单牌（优先带最小的散牌）
        for r1 in sorted(c):
            if r1 == r or c.get(r1, 0) < 1:
                continue
            nc = dict(c)
            nc[r] -= 3
            nc[r1] -= 1
            v = 1 + _min_hands(nc, memo, _budget)
            if v < best[0]:
                best[0] = v
            break        # 只带最小的一张（带大的没意义）
        # 三带二：**带一对**
        for r2 in sorted(c):
            if r2 == r or c.get(r2, 0) < 2:
                continue
            nc = dict(c)
            nc[r] -= 3
            nc[r2] -= 2
            v = 1 + _min_hands(nc, memo, _budget)
            if v < best[0]:
                best[0] = v
            break        # 只带最小的一对
        # 三带二：**带两张不同单牌**（用户 12-02 补充）
        #   引擎的 identify 支持 `三带二(J/带2单)`（JJJ+5+7），
        #   之前只枚举了带对子，漏了这种 → 最优拆法搜不到。
        _singles = [x for x in sorted(c) if x != r and c.get(x, 0) >= 1]
        if len(_singles) >= 2:
            # 优先带最小的两张散牌（保留大牌）
            r1_, r2_ = _singles[0], _singles[1]
            nc = dict(c)
            nc[r] -= 3
            nc[r1_] -= 1
            nc[r2_] -= 1
            v = 1 + _min_hands(nc, memo, _budget)
            if v < best[0]:
                best[0] = v
        # 三带二：带"一张单牌 + 一张对子里的牌"也算两张单牌
        #   （如 JJJ + 5 + 3，其中 33 还有一张）—— 由上面的组合覆盖

    # ⑥ 三张 / 对子 / 单张（兜底：每种点数单独出）
    for r in sorted(c):
        n = c[r]
        take = min(n, 3) if n >= 3 else n
        nc = dict(c)
        nc[r] -= take
        v = 1 + _min_hands(nc, memo, _budget)
        if v < best[0]:
            best[0] = v

    memo[key] = best[0]
    return best[0]


def _fast_lower_bound(c: Dict[int, int]) -> int:
    """快速下界（预算耗尽时的兜底）：按贪心估算。

    不使用完整 DFS，只按"最大牌型优先"粗算一个近似值。
    """
    cc = dict(c)
    hands = 0
    # 炸弹
    for r in list(cc):
        if cc.get(r, 0) >= 4:
            hands += 1
            cc[r] -= 4
    # 连对 / 顺子 / 三张 / 对子 / 单张（粗略）
    for r in sorted(cc):
        n = cc[r]
        while n > 0:
            take = min(n, 3)
            hands += 1
            n -= take
    return max(0, hands)


def _try_runs(c, memo, best, need: int, min_len: int, cost_per: int,
              _budget=None) -> None:
    """枚举所有"连续段"的连牌（顺子/连对/飞机），更新 best。

    Args:
        need:      每档至少几张（顺子 1、连对 2、飞机 3）
        min_len:   最少几档（顺子 5、连对 3、飞机 2）
        cost_per:  每档消耗几张
    """
    ranks = sorted(r for r in c if r <= _SEQ_MAX and c.get(r, 0) >= need)
    if len(ranks) < min_len:
        return
    # 找所有连续段
    i = 0
    while i < len(ranks):
        j = i
        while j + 1 < len(ranks) and ranks[j + 1] - ranks[j] == 1:
            j += 1
        seg = ranks[i:j + 1]
        if len(seg) >= min_len:
            # 枚举段内所有长度 >= min_len 的子段
            for a in range(len(seg)):
                for b in range(a + min_len, len(seg) + 1):
                    sub = seg[a:b]
                    nc = dict(c)
                    for r in sub:
                        nc[r] -= cost_per
                    v = 1 + _min_hands(nc, memo, _budget)
                    if v < best[0]:
                        best[0] = v
        i = j + 1


def _find_run(ranks, need: int) -> Optional[int]:
    """在有序 ranks 里找长度 >= need 的连续段起始；找不到返回 None。"""
    rs = sorted(set(r for r in ranks if r <= _SEQ_MAX))
    if len(rs) < need:
        return None
    i = 0
    while i < len(rs):
        j = i
        while j + 1 < len(rs) and rs[j + 1] - rs[j] == 1:
            j += 1
        if (j - i + 1) >= need:
            # 取最长段里**最小**的起始（先走小牌）
            return rs[i]
        i = j + 1
    return None


# ---------------- 代价评估 ----------------

def evaluate(play: Play, hand, ctx: Optional[dict] = None) -> float:
    """给一手出牌打分（**分数越低越好**）。

    Args:
        play: 候选出牌
        hand: 出牌前的完整手牌（用于算剩余）
        ctx:  {'opp_min_count': 对手最少剩牌, 'my_count': 我的手牌数,
               'is_lead': 是否首出}

    Returns: 代价分数
    """
    ctx = ctx or {}
    cs = parse_cards(hand)
    groups = _group_by_rank(cs)
    counts = {r: len(v) for r, v in groups.items()}

    # 出手前手数
    before = estimate_hands(groups, counts)

    # 扣除本手用掉的牌
    rest = {}
    for r, items in groups.items():
        rest[r] = list(items)
    for c in play.cards:
        r = c["rank"]
        if rest.get(r):
            rest[r].pop()
    rest = {r: v for r, v in rest.items() if v}
    rest_groups = _group_by_rank(
        [c for v in rest.values() for c in v]) if rest else {}
    rest_counts = {r: len(v) for r, v in rest_groups.items()}
    after = estimate_hands(rest_groups, rest_counts) if rest else 0

    # ① **剩余张数 = 扣分数**（用户 12-02 明确规则）
    #   跑得快结算：剩 N 张扣 N 分，但 **剩 1 张不扣分**（特殊规则）。
    #   所以真正的损失函数是：
    #       剩 0 张 → 0 分（还赢了）
    #       剩 1 张 → 0 分（安全）
    #       剩 N≥2  → N 分
    #   关键跃变：2 张 → 1 张 直接少扣 2 分（断崖式收益）。
    #
    #   评估时"出完这手后还剩几张"= len(rest)，
    #   用 _loss_after 量化，并给 **剩 2 张** 额外危险提示。
    _rest_n = len(rest and [c for v in rest.values() for c in v] or [])
    score = float(after) * 10.0          # 手数（组织效率，保留）
    # 张数损失（真正的结算扣分）
    # **权重按牌局阶段缩放**（用户 12-02）：
    #   开局/中盘手牌多，"剩几张"还远，权重压低（让组织效率主导）；
    #   残局/冲刺临近结算，权重要高（此时每张都直接影响扣分）。
    _loss_w = 1.0
    try:
        _ph_now = ctx.get("phase") or ""
    except Exception:
        _ph_now = ""
    if _ph_now in ("opening", "midgame", ""):
        _loss_w = 0.25                    # 开局/中盘：轻微考虑
    elif _ph_now == "endgame":
        _loss_w = 1.0
    elif _ph_now == "sprint":
        _loss_w = 1.2
    if _rest_n <= 1:
        score -= 6.0 * _loss_w            # 安全（不扣分）→ 加分
    else:
        score += _rest_n * 2.0 * _loss_w  # 剩越多扣越多
        if _rest_n == 2:
            # **断崖**：2 张扣 2 分，但出掉 1 张就变 0 分
            score += 6.0 * _loss_w

    # ② 本手张数越多越好（一次走掉更多牌）
    score -= len(play.cards) * 1.5

    # ②-b **出牌点数越小越好**（接牌尤其重要）：
    #    能压过的牌里，尽量出小的、把大牌留到后面压制。
    #    权重需足够大，否则"手数"会把大牌推上来
    #    （实测：接单张5 时错选了 K/9，而 6/7 更该出）。
    score += play.rank * 1.8

    # ③ 拆散惩罚：本手是散牌，但用了原本属于组合的牌
    score += _split_penalty(play, groups, counts)

    # ④ 大牌惩罚：出掉 2/A/K 扣分（希望留到后面）
    for c in play.cards:
        r = c["rank"]
        if r >= 15:          # 2
            score += 6.0
        elif r >= 14:        # A
            score += 4.0
        elif r >= 13:        # K
            score += 2.0

    # ⑤ 炸弹：**取消「+25」硬惩罚**（用户 12-17）
    #
    # 原来用一个常数惩罚阻止出炸，但它会盖过「剩 1 张就赢」「一把走完」
    # 等正向信号，导致该炸的时候不炸。
    # 现在炸弹的价值由两处体现，更接近知识库/参考实现的口径：
    #   · `choose_move()` 里的**结构化门控**：首出/接牌都优先非炸，
    #     只有别无选择才甩炸弹；
    #   · `kb_score()` 的次键：没出去的炸弹每个算 +10 分（预计输分）。
    # 参考实现 `AI_robot/_me.py:214-230`、`_me.py:340/364-365`。

    # ⑥ **牌局阶段动态调整**（第③点）
    opp_min = ctx.get("opp_min_count")
    my_count = ctx.get("my_count", len(cs))
    try:
        from robot.engine.pdk_phase import game_phase
        # **阶段判定用下家数据**（用户 12-02）：
        # 上家剩几张不影响我出牌，所以不能用 min(left,right)。
        # next_count（下家）已知时优先用它，否则退回 opp_min。
        _phase_opp = ctx.get("next_count")
        if _phase_opp is None:
            _phase_opp = opp_min
        phase = game_phase(my_count, _phase_opp)
    except Exception:
        phase = "opening"

    # ⑥-00 **P5 零和计分策略**（用户 12-02 确认）
    #   计分规则：赢家得分 = 所有输家扣分总和
    #   我的收益 = 【赢时】Σ(对手剩牌) − 【输时】我的剩牌
    #
    #   → 双重目标：自己少剩牌 + 让对手多剩牌
    #
    #   P5-1 **赢面评估**：我剩牌少且牌型完整（能 2 手内走完）
    #        → 全力抢出牌权，不浪费大牌去顶人（先保证自己赢）
    #   P5-2 **止损**：对手马上走完（≤2 张）而我剩很多（≥6 张）
    #        且明显来不及 → 降低顶牌权重，优先清自己的牌
    #        （输定了就少扣分，比徒劳顶人划算）
    _my_safe = (my_count <= 3)              # 我很快能走完
    _i_can_win = False
    if _my_safe:
        try:
            # 出完这手后剩几手 —— 1 手内能走完就算"赢面大"
            _i_can_win = (after <= 1)
        except Exception:
            _i_can_win = False
    _opp_danger = (opp_min is not None and opp_min <= 2)
    # **P5-2 止损判定**（用户 12-02 零和计分）：
    #   对手马上走完 + 我还有很多牌 → 基本赢不了。
    #   此时"顶人"是徒劳的（他迟早会走完），不如优先清自己的牌少扣分。
    #   阈值：对手 ≤2 张 且 我 ≥6 张 且 我手数 ≥3（组织不出快速走完）
    _hopeless = (_opp_danger and my_count >= 6 and after >= 3)

    if _i_can_win:
        # **赢面大**：抢权优先，出能让自己尽快走完的牌
        # （不再为了顶人而出偏离"少手数"的牌）
        score -= 5.0
        if _rest_n <= 2:
            score -= 4.0
    if _hopeless:
        # **赢不了**（对手马上走完 + 我还很多）→ 优先清牌少扣分
        #   抵消下面的顶牌奖励（顶了也来不及，不如多条牌走掉）
        _hopeless_adj = True
    else:
        _hopeless_adj = False

    # ⑥-0 **P4-2：按"我自己是否安全"调整攻防**（用户 12-02 扣分规则）
    #   跑得快结算：剩 N 张扣 N 分，但**剩 1 张不扣分**。
    #   所以：
    #     · 我剩 1 张 → 已安全（不扣分）→ 尽力阻止别人走完
    #                   （即使顶牌耗光手牌也无所谓）
    #     · 我剩 2 张 → 断崖危险（扣 2 分）→ 拼命自己走完 > 顶别人
    #     · 我剩 ≥3 张 → 正常权衡
    # 注意：这里看的是**出牌后**剩几张（_rest_n），不是当前张数。
    #   "我当前 3 张、出对子后剩 1 张" 同样是跳出了扣分区。
    _safe_me = (_rest_n <= 1)
    _cliff_me = (_rest_n == 2)

    # ⑥-a **下家报单：单牌必出最大**（用户 12-02 明确要求）
    #   跑得快里下家 = right。下家只剩 1 张时，若我出小单张，
    #   他直接用那张走掉；所以**单牌必须出我手里最大的**。
    #   注意：这是"硬规则"，权重必须足够大，压过所有其他考量
    #   （包括"保留大牌"的 rank*1.8 和手数最优）。
    # ⑥-0b **P4-3：我剩 2 张 → 优先"能一次出完 2 张"的牌型**
    #   剩 2 张扣 2 分，出掉任何一张就变"剩 1 张 → 不扣分"，
    #   能一次走完（对子/连对）则直接赢 → 收益最大。
    if _cliff_me:
        # 出完这手后剩 2 张（还没跳出扣分区）→ 鼓励出能多带牌的牌型
        # 注意：牌型名必须与 `pdk_moves` 实际产出的保持一致
        # （三带二 = `triple2`，**没有 `three_two` / `three_one`**，
        #  原来写成 three_two 导致这个加分**永远不生效** —— 用户 12-17 修）
        if play.kind in ("pair", "pair_seq", "triple2"):
            score -= 6.0          # 能多带牌走更好

    # ⑥-0b2 **出完这手就剩 ≤1 张（安全）→ 加分**
    # 同样按阶段缩放：开局手牌多，"剩1张"是远期目标，不该压过组织效率。
    if _rest_n <= 1:
        score -= 10.0 * _loss_w

    # ⑥-0c **P4-2b：我已安全（剩1张）→ 允许激进顶人**
    if _safe_me:
        # 反正不扣分，尽力阻止对手走完（对手没走完对他也是损失）
        if play.kind == "single":
            score -= play.rank * 1.5    # 出大牌顶人不再有心理负担

    # **系统硬规则**（用户 12-02）：下家剩1张 → 单牌必出最大。
    #   这条不受 _hopeless（止损）、阶段、其他任何考量影响 ——
    #   用户明确「必须遵守」。所以放在最后、权重最大。
    _next_n = ctx.get("next_count")
    _next_bidan = (_next_n is not None and int(_next_n) <= 1)
    if _next_bidan:
        # **多张牌型优先**（用户 12-02 修正）：
        # 下家报单时，若手里有多张牌型（对子/三张/顺子/连对/三带），
        # 优先出多张 —— 一次走更多牌，结束时剩牌少 = 少扣分。
        # 只有**只能出单张**（手里没有多张牌型可选）时，
        # 才必须出最大单张。
        #
        # 实现：给多张牌型一个大额奖励，给单张一个小额奖励；
        # 这样当多张牌型存在时它必然胜出，而当只有单张候选时，
        # 单张之间的排序仍由 rank 决定（出最大）。
        if len(play.cards) >= 2:
            # 多张牌型：奖励随张数增加（走得越多越好）
            score -= 500.0 + len(play.cards) * 20.0
        elif play.kind == "single":
            # 单张：奖励随点数增加（出最大），但幅度远小于多张牌型
            score -= 100.0 + play.rank * 10.0

    # ⑥-b **顶牌**（P0，用户 12-02）：
    #     资料要点「顶住上家、放活下家」——
    #     对手快走完时，用**中等偏大的单张**顶住，别出小牌放他走。
    #     与"保留大牌"的目标冲突时的取舍：
    #       对手剩 >=3 张 → 保留大牌更重要（顶牌只小幅加分）
    #       对手剩 <=2 张（报单/报双）→ 顶牌压倒一切
    # ⑥-b **顶牌：只按下家（next_count）判定**（用户 12-02 修正）
    #   **不能用 opp_min_count**（= min(left,right)）——
    #   那会把"上家剩1张"误判成"下家剩1张"，导致首出时错误地
    #   出最大单张（实测 15:34：left=1/right=10，却出了 A）。
    #
    #   用户明确的规则：
    #     · 下家剩1张 + 我出单张 → 必须出最大（硬规则，见 ⑥-a）
    #     · 下家剩1张 + 我出非单张 → 按打分
    #     · 上家剩几张 → **完全不影响**我出什么
    if _next_n is not None and 2 <= int(_next_n) <= 4:
        # 下家 2~4 张：适度顶（还没到报单，但快了）
        if play.kind == "single":
            score -= 2.5
        elif play.kind in ("pair", "triple"):
            score -= 1.5

    # **P5-2 止损**（用户 12-02）：赢不了 → 优先清自己的牌（少扣分）
    # 注意：单张之间**扣分相同**（都只减 1 张），选哪张不影响结算，
    # 所以这里只奖励"一次走更多张"的牌型，单张之间不做区分
    # （否则会为了"出小牌"而偏离其他合理考量）。
    if _hopeless:
        if len(play.cards) >= 2:
            score -= 10.0         # 一次走掉 2+ 张 → 少扣分
            score -= len(play.cards) * 1.5   # 走得越多越好

    # ⑥-c **开局探路**（P1，用户 12-02）：
    #     资料要点「先出单张探路，再出连对/顺子」——
    #     开局把散单先走掉、留住完整组合到中后段控制。
    #     这里给开局单张加分，用来抵消 _split_penalty 的拆组合惩罚。
    if phase == "opening" and play.kind == "single":
        # 权重加强（用户 12-02：P4 的张数损失会推高"一次多出"，
        # 需要更强的探路奖励才能压过顺子）
        score -= 8.0
        # 探路优先出**小单张**（大牌留着压）
        if play.rank <= 10:
            score -= 3.0
        else:
            score += 3.0

    # ⑥-d **7 / J 是顺子枢纽牌**（P2，用户 12-02）：
    #     7 连接下顺（5-6-7-8），J 连接上顺（10-J-Q-K）。
    #     拆掉它们会让相邻的两张都变成孤张 → 额外惩罚。
    if play.kind in ("single", "pair", "triple") and play.rank in (7, 11):
        # 只有"拆掉了连续组合"才罚（本身不参与顺子就不罚）
        _has_lower = counts.get(play.rank - 1, 0) > 0
        _has_upper = counts.get(play.rank + 1, 0) > 0
        if _has_lower or _has_upper:
            score += 2.5

    if phase == "endgame":
        # **残局保留牌型**（P3，用户 12-02）：
        # 对手快出完时，出牌要"既压住又不拆光自己的牌型"。
        # 优先出**完整组合**（对子/三张/顺子），少出拆散的单张——
        # 因为残局每一手都很关键，拆散后剩一堆散牌会被对手关门。
        # 权重需压过 endgame 的 "出大牌" 倾向（rank*3.5）：
        # 残局宁可出对子（对手可能接不了）也不拆成散单。
        # 牌型名同 `pdk_moves` 的产出（三带二 = `triple2`；没有 three_one）。
        # 原来这里写 `three_one`/`three_two` → 死分支，残局的
        # 「优先出完整组合」加分从来没生效过（用户 12-17 修）。
        if play.kind in ("pair", "triple", "straight", "pair_seq",
                         "plane", "triple2"):
            score -= 12.0
        # 拆组合出的单张 → 额外惩罚（残局更容易被关门）
        _pen = _split_penalty(play, groups, counts)
        if _pen > 0:
            score += _pen * 1.5

    if phase == "endgame":
        # **下家** ≤4 张：必须压死，别留小牌被关门
        # （用户 12-02：判定依据是下家，不是 min(left,right)）
        # **P5-2 修正**：若已判定赢不了（对手马上走完 + 我还很多牌），
        # 压死没意义（他迟早走完），此时不该为了"压"而出大牌 ——
        # 应该优先清自己的牌少扣分。这里把权重按 _hopeless 大幅降低。
        _ew = 0.0 if _hopeless else 1.0
        score -= play.rank * 3.5 * _ew
        if play.kind in ("pair", "triple"):
            score -= 6.0 * _ew
        if play.kind == "single" and play.rank <= 10:
            score += 12.0 * _ew
    elif phase == "sprint":
        # 我方 ≤4 张：优先一次走完，不计代价
        # **但对手也在冲刺（opp_min<=2）时，顶牌优先于少手数**
        _opp_danger = (opp_min is not None and opp_min <= 2)
        if not _opp_danger:
            score -= len(play.cards) * 3.0
        if after == 0:
            score -= 80.0
    elif phase == "midgame":
        # 中盘：稍微抢权，但仍保留大牌
        score -= play.rank * 0.6
        score -= len(play.cards) * 0.5

    # ⑦ 记牌推测（第④点 / P3 增强，用户 12-02）
    rec = ctx.get("recorder")
    if rec:
        try:
            from robot.engine.pdk_phase import (
                is_my_rank_max, opponent_may_have_pair, biggest_opp_rank,
                recorder_to_counts,
            )
            # ⑦-a 这手是场上最大点 → 出了能稳拿出牌权
            if is_my_rank_max(play.rank, rec):
                score -= 4.0
                # ⑦-a2 **必过牌**：若该点数在记牌器里为 0
                #     （对手一张都没有）→ 出了绝对没人压得住 → 更值得出
                try:
                    # 原来这里直接引用 `_RANK_MAP` —— 该名字**从未定义**，
                    # 抛 NameError 后被外层 `except: pass` 吞掉，
                    # 导致「必过牌」加分从来没生效过（用户 12-17 修）。
                    # 正确做法：用 pdk_phase 的 `recorder_to_counts()` 统一换算。
                    _cnts = recorder_to_counts(rec or {})
                    if _cnts.get(play.rank, 0) == 0:
                        score -= 3.0
                except Exception:
                    pass

            # ⑦-b **对手没有对子 → 出对子/三张更安全**
            #     记牌器里该点数只剩 1 张 → 对手凑不出对子
            if play.kind in ("pair", "triple"):
                try:
                    if not opponent_may_have_pair(play.rank, rec):
                        score -= 3.5
                except Exception:
                    pass

            # ⑦-c **对手最大牌很小 → 我方中牌也能稳拿权**
            #     对手最大点 <= 10 时，我出 J 以上必然拿权
            try:
                _big = biggest_opp_rank(rec)
                if _big is not None and play.rank > _big:
                    score -= 2.0
            except Exception:
                pass

            # ⑦-d **拆掉对手可能要的对子要小心**
            #     出单张时，若该点数记牌器剩 >=2（对手可能有对子）
            #     → 我出单张等于帮他拆？不，是给他机会接。
            #     真正要防的是：我出的单张正好被他小牌接住 → 略罚
            if play.kind == "single":
                try:
                    if opponent_may_have_pair(play.rank, rec):
                        score += 1.0
                except Exception:
                    pass
        except Exception:
            pass

    # ⑧ 能一把走完，绝对优先
    if after == 0:
        score -= 60.0

    return score


def _split_penalty(play: Play, groups, counts) -> float:
    """拆散组合的惩罚。

    如果本手是单张/对子，但该点数原本属于顺子/连对/三张的一部分，
    说明拆了组合 → 扣分（希望保留组合完整性）。
    """
    pen = 0.0
    if play.kind in ("single", "pair", "triple"):
        r = play.rank
        n = counts.get(r, 0)
        used = len(play.cards)
        # 三张里抽 1 张当单张
        if n >= 3 and used == 1:
            pen += 5.0
        elif n >= 3 and used == 2:
            pen += 3.0
        # 抽对子里 1 张当单张
        elif n == 2 and used == 1:
            pen += 2.5
    return pen


def choose_move(hand, last: Optional[Play],
                ctx: Optional[dict] = None) -> Optional[Play]:
    """选择代价最小的出牌；无合法出牌返回 None（应点「不要」/「要不起」）。

    Args:
        hand: 手牌 [(suit,rank),...] 或 [{"suit","rank"},...]
        last: 上一手 Play；None = 首出
        ctx:  评估上下文（对手剩牌等）
    """
    moves = enumerate_moves(hand, last)
    if not moves:
        return None
    ctx = dict(ctx or {})

    # **禁用牌型**（用户 12-17 防死循环，对齐参考实现 `AI_robot/_me.py:327-330`）
    #
    # 某牌型被游戏连续拒绝 2 次后，由调用方记进 `ctx["banned"]`；
    # 本次决策就不再选它 —— 否则会「同一手反复重试」把整局卡死
    # （实测 triple1 就是 11 次尝试 0 次成功）。
    #
    # 接牌时若全被禁 → 返回 None（点「不要」）比重复送死安全；
    # 首出必须出牌，则 fail-open 保留原候选。
    _banned = ctx.get("banned") or ()
    if _banned:
        _kept = [m for m in moves if m.kind not in _banned]
        if _kept:
            moves = _kept
        elif last is not None:
            try:
                logger.info("[跑得快] 接牌候选全部被禁用 %s → 本轮「不要」",
                            sorted(_banned))
            except Exception:
                pass
            return None

    # **系统硬规则：下家剩 1 张（报单）**（用户 12-02 / 12-16 确认）
    #   2 人局时下家同时也是上家（唯一对手），这条尤其关键：
    #   打出小牌会被对手直接压过跑掉。
    #   优先级（用户 12-02）：多张牌型存在时只从多张里选（一次走更多牌）；
    #   只能出单张时必须出**最大单张**。
    #   **实现为候选过滤**（不是打分）：避免被其它权重（拆组合惩罚、
    #   保留牌型等）盖过 → 真正保证「必须出最大」。
    try:
        _nn = ctx.get("next_count")
        if _nn is not None and int(_nn) <= 1:
            _multi = [m for m in moves if len(m.cards) >= 2]
            if _multi:
                moves = _multi
            else:
                _mx = max(m.rank for m in moves)
                moves = [m for m in moves if m.rank == _mx]
    except Exception:
        pass

    # **炸弹不主动出**（用户 12-17，对齐参考实现 `_me.py:340 / 364-365`）
    #
    # 炸弹是**唯一能压任何牌型**的牌，拆/甩掉就没了：
    #   · 首出（自由出牌）：只要还有别的牌可出，就不用炸弹；
    #   · 接牌：只要还有**非炸**能压过，就不用炸弹。
    # 只有别无选择时才甩炸弹（此时 `_nonbomb` 为空，保留原候选）。
    # 原来靠 `evaluate()` 里的「炸弹 +25」硬惩罚来阻止，会盖过
    # 「剩 1 张就赢」等正向信号；改为结构化门控 + 次键体现价值。
    try:
        _nonbomb = [m for m in moves if m.kind != "bomb"]
        if _nonbomb:
            moves = _nonbomb
    except Exception:
        pass
    if "my_count" not in ctx:
        ctx["my_count"] = len(parse_cards(hand))
    ctx["is_lead"] = last is None
    # 阶段标记（便于日志/调试）
    try:
        from robot.engine.pdk_phase import game_phase
        # 阶段判定用下家（用户 12-02），无则退回 opp_min
        _po = ctx.get("next_count")
        if _po is None:
            _po = ctx.get("opp_min_count")
        ctx["phase"] = game_phase(ctx["my_count"], _po)
    except Exception:
        ctx["phase"] = "opening"

    best = None
    best_key = None
    _deadline = time.time() + _CHOOSE_TIME_BUDGET
    _evaluated = 0
    # **按张数降序评估**（用户 12-02 性能优化）：
    # enumerate_moves 按点数排序（单张在前、顺子在后），
    # 预算截断时只会评估到单张 → 错过更优的顺子/连对/三带二。
    # 先评估张数多的牌型，截断时拿到的仍是"走得更多"的好候选。
    _ordered = sorted(moves, key=lambda m: (-len(m.cards), m.rank))
    for m in _ordered:
        # **整体预算**（用户 12-02）：超出就停，用已找到的最优返回。
        # 注意：至少评估 1 个，否则会返回 None 导致"接不上"误判。
        if _evaluated > 0 and time.time() > _deadline:
            try:
                logger.debug("[跑得快] 候选评估超时，已评估 %d/%d 个",
                             _evaluated, len(moves))
            except Exception:
                pass
            break
        _evaluated += 1
        # **排序口径 = 知识库主键/次键**（用户 12-17）：
        #   主键「剩余还要几手」→ 次键「剩余张数 + 10×剩余炸弹数」→
        #   最后才用 `evaluate()` 的启发式（残局出大牌/顶牌/探路/记牌器…）
        #   做**细排**。这样启发式不会再盖过「手数更少 / 输分更小」这两条
        #   最重要的规则（对齐参考实现 `AI_robot/_me.py:334-337` 的 score_key）。
        try:
            _kb = kb_score(hand, m)
        except Exception:
            _kb = (0, 0)
        s = evaluate(m, hand, ctx)
        _key = (_kb[0], _kb[1], s)
        if best_key is None or _key < best_key:
            best, best_key = m, _key
    return best


def rank_moves(hand, last: Optional[Play],
               ctx: Optional[dict] = None, top: int = 5):
    """返回按代价排序的前 N 个候选（调试/日志用）。

    Returns: [(score, Play), ...]（分数升序 = 最优在前）
    """
    moves = enumerate_moves(hand, last)
    ctx = dict(ctx or {})
    if "my_count" not in ctx:
        ctx["my_count"] = len(parse_cards(hand))
    # 加总预算（与 choose_move 一致，用户 12-02）
    _deadline = time.time() + _CHOOSE_TIME_BUDGET
    scored = []
    _ordered = sorted(moves, key=lambda m: (-len(m.cards), m.rank))
    for i, m in enumerate(_ordered):
        if i > 0 and time.time() > _deadline:
            break
        scored.append((evaluate(m, hand, ctx), m))
    scored.sort(key=lambda x: x[0])
    return scored[:top]


def explain_move(play: Play, hand, ctx: Optional[dict] = None) -> dict:
    """一手的评估明细（用户 12-02：供人工确认弹窗显示决策依据）。

    Returns:
        {
          "kind": "单张"/"对子"/...,
          "cards_n": 本手张数,
          "rest_n":  出完后剩余张数（= 结算扣分，剩1张为0）,
          "hands":   出完后还需几手走完（越少越好）,
          "score":   综合评分（越低越好）,
        }
    """
    ctx = dict(ctx or {})
    if "my_count" not in ctx:
        ctx["my_count"] = len(parse_cards(hand))
    cs = parse_cards(hand)
    groups = _group_by_rank(cs)
    counts = {r: len(v) for r, v in groups.items()}

    rest = {r: list(items) for r, items in groups.items()}
    for c in play.cards:
        r = c["rank"]
        if rest.get(r):
            rest[r].pop()
    rest = {r: v for r, v in rest.items() if v}
    rest_n = len([c for v in rest.values() for c in v]) if rest else 0
    if rest:
        rg = _group_by_rank([c for v in rest.values() for c in v])
        rc = {r: len(v) for r, v in rg.items()}
        hands = estimate_hands(rg, rc)
    else:
        hands = 0

    try:
        from robot.engine import pdk_cards as _C
        kind_desc = _C.describe(play)
    except Exception:
        kind_desc = str(getattr(play, "kind", ""))

    return {
        "kind": kind_desc,
        "cards_n": len(play.cards),
        "rest_n": rest_n,
        "hands": hands,
        "score": round(evaluate(play, hand, ctx), 1),
    }


def explain_best(hand, last: Optional[Play],
                 ctx: Optional[dict] = None) -> dict:
    """最优手的明细 + 与次优的对比说明（弹窗用）。

    Returns:
        {
          "best":  explain_move 结果,
          "second": explain_move 结果或 None,
          "why":  一句话说明（为什么选它）
        }
    """
    ctx = dict(ctx or {})
    if "my_count" not in ctx:
        ctx["my_count"] = len(parse_cards(hand))
    scored = rank_moves(hand, last, ctx, top=2)
    if not scored:
        return {"best": None, "second": None, "why": "无合法出牌"}
    best = explain_move(scored[0][1], hand, ctx)
    second = explain_move(scored[1][1], hand, ctx) if len(scored) > 1 else None

    why = []
    if second is not None:
        _dh = second["hands"] - best["hands"]
        if _dh > 0:
            why.append("比次优少 %d 手（%d→%d）"
                       % (_dh, second["hands"], best["hands"]))
        elif _dh < 0:
            why.append("手数多 %d 但其余更优" % (-_dh))
        _dr = second["rest_n"] - best["rest_n"]
        if _dr > 0:
            why.append("少剩 %d 张" % _dr)
        elif _dr < 0:
            why.append("多剩 %d 张但更快走完" % (-_dr))
    if best["rest_n"] <= 1:
        why.append("出后剩 %d 张（不扣分）" % best["rest_n"])
    if not why:
        # 手数/剩牌都相同 → 说明评分差来自其他因子
        # （出牌点数、记牌器、拆组合等），给出评分差更直观
        if second is not None:
            _ds = second["score"] - best["score"]
            if _ds > 0.05:
                why.append("综合评分最优（比次选低 %.1f 分）" % _ds)
            else:
                why.append("综合评分最优")
        else:
            why.append("唯一合法出牌")
    return {"best": best, "second": second, "why": "；".join(why)}
