# -*- coding: utf-8 -*-
"""幺地人：拆牌 + 卯数 + 坨数 + 理论番 + 吐火统计。

规则全部由用户 11-17 确认（依据《服务器-幺地人.md》+ 用户口述修正）。

## 一、成组规则（手上相同张数 → 理论牌型）

| 手上张数 | 理论牌型 | 坨（黑 / 红）| 卯 |
|---|---|---|---|
| 2 张 | 理论坎（按 3 张算）| 4 / 8  | 1 |
| 3 张 | 理论杀（按 4 张算）| 6 / 12 | 2 |
| 4 张 | 理论吐（软吐，按 5 张算）| 8 / 16 | 2 |
| 5 张 | 硬吐（按 5 张算）| 8 / 16 | 2 |

**≥2 张即成组，不可拆**（除非卯数不足时按下述"拆牌策略"尝试）。

## 二、吃卯

两张牌**牌值之和 = 14** 可配成吃卯（`YDR#isFourteen`）。
坨数按**理论 3 张（ABA）**中的红牌数计算：

    吃卯坨数 = min(3, 手上两张的红牌数 + 1)

例：人牌(红) + 猫猫(红) → 3 坨；平八(黑) + 二红(红) → 2 坨。

## 三、卯数门槛与拆牌策略（用户 11-17）

    可打 = 卯数 >= 7 且 坨数 >= 33(闲) / 34(庄)

**拆牌策略**：当"不拆"方案卯数 < 7 时，尝试把 2 张组拆开去配吃卯，
只有「卯数增加 **且** 坨数仍达标」才采纳。

用户给的例子（2 人牌 + 1 猫猫 + 1 二红）：
  · 不拆：人牌×2 = 理论坎 → 1 卯 / 8 坨
  · 拆开：人牌+猫猫 = 吃(3坨) + 人牌+二红 = 吃(3坨) → 2 卯 / 6 坨
  → 卯 +1 但坨 -2，仅在卯不够时值得

## 四、理论番（用户 11-17）

    理论番 = 幺地人三牌番 + 吐火番

  · 幺地人三牌（幺四 tex=5、地牌 tex=1、人牌 tex=16）：
        2 张 → 1 番、3 张 → 2 番、4 张 → 3 番、5 张 → 4 番
  · 吐火：每个吐火 = 1 番
  · 合计 < 3 番 → 报表记 "-"

## 五、吐火计数（用户 11-17）

    软吐个数 × 2 + 硬吐个数 × 1
  · 软吐 = 4 张相同（吐掉别人的第 5 张）
  · 硬吐 = 5 张全在手
  （用户例：软吐 2 个 + 硬吐 1 个 → 记为 3）
"""
from typing import Dict, List, Optional, Tuple

from robot.stats import ydr_cards as C

# 成组表：张数 -> (黑坨, 红坨)
GROUP_TUO = {2: (4, 8), 3: (6, 12), 4: (8, 16), 5: (8, 16)}
# 成组表：张数 -> 卯
GROUP_MAO = {2: 1, 3: 2, 4: 2, 5: 2}

MIN_MAO = 7
MIN_TUO_XIAN = 33
MIN_TUO_ZHUANG = 34
FAN_REPORT_THRESHOLD = 3


class Meld(object):
    """一组牌（成组或吃卯）。"""

    __slots__ = ("kind", "cards", "tuo", "mao", "is_group", "red_count")

    def __init__(self, kind: str, cards: List[int], tuo: int, mao: int,
                 is_group: bool = True):
        self.kind = kind          # pong2/pong3/sha4/tuhuo5/chow
        self.cards = list(cards)
        self.tuo = int(tuo)
        self.mao = int(mao)
        self.is_group = bool(is_group)
        self.red_count = sum(1 for t in self.cards if C.is_red(t))

    def __repr__(self) -> str:
        names = "+".join(C.card_name(t) for t in self.cards)
        return "<%s %s %d坨 %d卯>" % (self.kind, names, self.tuo, self.mao)


def _expand_to_units(melds: List[Meld]) -> List[Tuple[int, str]]:
    """把卯展开成「卯单位」列表（用户 11-18）。

    每组按卯数拆成若干单位：
      · 第 1 个单位 → 完整坨数
      · 后续单位   → **0 坨**（只计卯数）

    例：3 张杀（12坨/2卯）→ [(12, "sha#1"), (0, "sha#2")]

    Returns: [(坨数, 标签), ...]
    """
    units: List[Tuple[int, str]] = []
    for m in melds:
        n = max(1, int(m.mao))
        units.append((m.tuo, "%s#1" % m.kind))
        for k in range(2, n + 1):
            units.append((0, "%s#%d" % (m.kind, k)))
    return units


def _best_subset_tuo(melds: List[Meld], max_mao: int = MIN_MAO
                     ) -> Tuple[int, int, List[Meld]]:
    """在「卯数不超 max_mao」约束下取**坨数最大**的组合（用户 11-18）。

    关键：杀/吐的第 2 个卯**按 0 坨计**，只参与卯数。

    实现：
      1. 展开成卯单位（每个单位 1 卯）
      2. 按坨数降序排列
      3. 取前 max_mao 个单位（因为每个单位卯数都是 1，
         取最大的几个自然就是最优解 —— 无需回溯）

    Returns: (最优坨数, 对应卯数, 选中的卯列表)
    """
    if not melds:
        return 0, 0, []

    units = _expand_to_units(melds)
    total_mao = len(units)
    # 每个单位 1 卯 → 取坨数最大的 min(max_mao, total) 个
    units.sort(key=lambda x: -x[0])
    take = min(int(max_mao), total_mao)
    tuo = sum(u[0] for u in units[:take])

    # 返回选中的原卯（去重，保持信息完整）
    return tuo, take, list(melds)

def _group_of(t: int, n: int) -> Meld:
    """把 n 张相同的牌组成一组。"""
    k = min(n, 5)
    black, red = GROUP_TUO[k]
    tuo = red if C.is_red(t) else black
    mao = GROUP_MAO[k]
    kind = {2: "pong2", 3: "pong3", 4: "sha4", 5: "tuhuo5"}[k]
    return Meld(kind, [t] * k, tuo, mao, is_group=True)


def _chow_of(a: int, b: int) -> Meld:
    """两张牌配成吃卯，坨 = 预期红牌个数（用户 11-20）。

    规则：最佳第三张**选能使红牌最多的**（即若一红一黑，
    第三张选与红牌同类的）：
      · 红+红 → 第三张选红 → 3坨
      · 红+黑 → 第三张选红 → 2坨（如平八+猫猫：最佳第三张是猫猫）
      · 黑+黑 → 第三张只能黑 → 0坨（坨数足够时为下叫才这样配）
    """
    red = (1 if C.is_red(a) else 0) + (1 if C.is_red(b) else 0)
    if red == 2:
        tuo = 3          # 第三张选红
    elif red == 1:
        tuo = 2          # 第三张选红（与那张红同类）
    else:
        tuo = 0          # 双黑，第三张也是黑
    return Meld("chow", [a, b], tuo, 1, is_group=False)


def _chow_full_of(a: int, b: int, c: int) -> Meld:
    """**完整吃卯**（3 张 AA+B，用户 11-20）：对子两张 + 单张 B。

    坨 = 3 张里的红牌个数（红3张=3坨 / 红2黑1=2坨 / …）。
    kind 用 "chow" 但 cards 有 3 张（区别于 2 张的"理论吃卯对"）。
    """
    _reds = sum(1 for x in (a, b, c) if C.is_red(x))
    return Meld("chow", [a, b, c], _reds, 1, is_group=True)


def _best_chow_pairs(pool: List[int]) -> Tuple[List[Meld], List[int]]:
    """在一批散牌里贪心配吃卯（优先坨高）。

    Returns: (melds, 未配上的散牌)
    """
    n = len(pool)
    cand = []
    for i in range(n):
        for j in range(i + 1, n):
            a, b = pool[i], pool[j]
            if C.can_chow(a, b):
                m = _chow_of(a, b)
                cand.append((m.tuo, i, j, m))
    # 坨高优先；同坨时优先红牌多的
    cand.sort(key=lambda x: (-x[0], -x[3].red_count))
    used = set()
    melds: List[Meld] = []
    for tuo, i, j, m in cand:
        if i in used or j in used:
            continue
        used.add(i); used.add(j)
        melds.append(m)
    left = [pool[k] for k in range(n) if k not in used]
    return melds, left


def _abc_of(pool: List[int]) -> Tuple[List[Meld], List[int]]:
    """从散牌池中提取特殊吃 ABC（高脚10+二五11+三四12，用户 11-20）。

    三个 7 点牌各一张 → 1 吃卯，坨 = 红牌个数 = 2。
    """
    melds: List[Meld] = []
    rest = list(pool)
    while True:
        have = [t for t in (10, 11, 12) if t in rest]
        if len(have) < 3:
            break
        for t in (10, 11, 12):
            rest.remove(t)
        melds.append(Meld("chow_abc", [10, 11, 12], 2, 1))
    return melds, rest


def _split_groups(cnt: Dict[int, int], max_group_size: int = 5
                  ) -> Tuple[List[Meld], List[int]]:
    """按"不拆"方案成组。

    剩余散牌：n=1 的牌；以及 n>max_group_size 时的余数。
    """
    groups: List[Meld] = []
    pool: List[int] = []
    for t in sorted(cnt):
        n = cnt[t]
        if n >= 2:
            groups.append(_group_of(t, n))
        else:
            pool.append(t)
    return groups, pool


def _plan_no_split(cnt: Dict[int, int]) -> Tuple[List[Meld], List[int]]:
    """方案 A：所有 ≥2 张都成组，散牌配吃；先提特殊吃 ABC。"""
    groups, pool = _split_groups(cnt)
    abcs, pool = _abc_of(pool)
    chows, left = _best_chow_pairs(pool)
    return groups + abcs + chows, left


def _plan_split(cnt: Dict[int, int], allow_fan_split: bool = False
                ) -> Tuple[List[Meld], List[int]]:
    """方案 B：单张之间尽量多组 chow（对子默认不拆，用户 11-20）。

    与方案 A 的差别：A 只做"特殊吃 ABC"；B 把**所有单张**两两配
    吃卯对（值和14），尽量多出卯。
    对子（n==2）保持独立成理论碰卯（红8/黑4坨）——不拆：
    拆了对子只能换来 0~3 坨的 2 张吃卯对，亏。

    **allow_fan_split**（用户 12-09）：拆番牌对子是**最终手段**——
    仅当翻遍所有碰卯都无法达标时，才允许把**番牌对子**拆成两张单张
    （1理论碰卯 → 最多2理论吃卯）来凑卯数。默认 False 不拆。

    Returns: (melds, 散牌)
    """
    groups: List[Meld] = []
    pool: List[int] = []
    for t in sorted(cnt):
        n = cnt[t]
        if n == 2 and allow_fan_split and t in C.YDR_CARDS:
            # 番牌对子拆成两张单张 → 进 pool 参与配吃卯
            pool.append(t)
            pool.append(t)
        elif n >= 2:
            groups.append(_group_of(t, n))     # 对子/软杀吐：独立成组
        else:
            pool.append(t)
    abcs, pool = _abc_of(pool)
    chows, left = _best_chow_pairs(pool)
    return groups + abcs + chows, left


def _plan_actual_first(cnt: Dict[int, int]
                       ) -> Tuple[List[Meld], List[int]]:
    """方案 C：优先吃卯 AA+B（用户 11-20）。

    AA+B（A 2张 + B 1张，值和14）在手**即成吃卯**，无需吃牌。
    对每个 2 张组 A：若散牌池中有单张 B（值和14）→ 配成吃卯，
    剩下 1 张 A 回散牌池。剩余 2张组保持理论碰卯。
    """
    groups: List[Meld] = []
    chows: List[Meld] = []
    pool: List[int] = []
    pair2 = []

    for t in sorted(cnt):
        n = cnt[t]
        if n >= 3:
            groups.append(_group_of(t, n))
        elif n == 2:
            pair2.append(t)
        else:
            pool.append(t)

    for t in list(pair2):
        partner = None
        singles = sorted({x for x in pool if pool.count(x) == 1})
        # **拆碰卯保护**（用户 11-20）：吃卯坨 < 被拆碰卯坨 → 不拆。
        # 例：2拐子（全黑碰卯4坨）+ 黑九：配吃卯0坨 < 4坨 → 不配，
        #     保留 2拐子理论碰卯（可等第3张变实际碰卯8坨/黑4坨，
        #     或保持 4坨参与7卯）。
        # 只在"散牌是红牌"等需要腾黑牌的场景下，才允许低坨置换？
        # 不——统一规则：吃卯坨 >= 碰卯坨才拆。
        _pong_tuo = _group_of(t, 2).tuo
        _best_partner = None
        _best_chow_tuo = -1
        for x in singles:
            if C.can_chow(t, x):
                # 完整吃卯的坨 = 3 张红牌数（对子2张+单张）
                _ct = _chow_full_of(t, t, x).tuo
                if _ct > _best_chow_tuo:
                    _best_chow_tuo = _ct
                    _best_partner = x
        if _best_partner is None or _best_chow_tuo < _pong_tuo:
            # 无 partner，或所有吃法坨数都低于碰卯 → 不拆
            continue
        partner = _best_partner
        # **完整吃卯**（用户 11-20）：对子 2 张 + 单张 B = 3 张，
        # 对子的两张**都进这个吃卯**（不是拆 1 张）。
        # 坨 = 3 张红牌数（红3=3坨/红2=2坨/…），不再是"预期红数"。
        pool.remove(partner)
        chows.append(_chow_full_of(t, t, partner))
        pair2.remove(t)

    for t in pair2:
        groups.append(_group_of(t, 2))
        if t in pool:
            pool.remove(t)

    # **特殊吃 ABC**（用户 11-20）：剩余散牌里先提高脚+二五+三四
    abcs, pool = _abc_of(pool)
    chows2, left = _best_chow_pairs(pool)
    return groups + chows + abcs + chows2, left


def analyze(hand: List, is_zhuang: bool = False,
            mode: str = "qi", allow_fan_split: bool = False) -> dict:
    """核心：分析一手牌，返回完整统计。

    Args:
        hand: texture 编号列表（1~21，可含字符串）
        is_zhuang: 是否庄家（门槛 34，否则 33）
        mode: 拆解用途（用户 11-20）：
            "qi"    —— **起牌判定**：按最大理论坨卯（方案 A 优先，
                       2丁丁 stays 理论碰卯 8坨，不配吃卯）
            "play"  —— **游戏中**：为尽快下叫，"1对+1单"（AA+B 值和14）
                       优先划为 1 实际吃卯（方案 C）

    Returns:
        dict: mao / tuo / can_play / fan / tuhuo 等
    """
    tex = C.hand_to_tex(hand)
    cnt = C.counts_of(tex)
    need_tuo = MIN_TUO_ZHUANG if is_zhuang else MIN_TUO_XIAN

    # 方案 A：不拆
    melds_a, left_a = _plan_no_split(cnt)
    mao_a = sum(m.mao for m in melds_a)
    tuo_a = sum(m.tuo for m in melds_a)

    # 方案 B：拆 2 张组（只在 A 卯不足时尝试）
    melds_b, left_b = None, None
    mao_b = tuo_b = -1
    if mao_a < MIN_MAO and any(v == 2 for v in cnt.values()):
        melds_b, left_b = _plan_split(cnt, allow_fan_split=allow_fan_split)
        mao_b = sum(m.mao for m in melds_b)
        tuo_b = sum(m.tuo for m in melds_b)

    # **方案 C：优先吃卯（AA+B）**（用户 11-20 通用规则）：
    #   AA+B（值和14，3张）在手**已经是吃卯**，无需吃别人的牌。
    #   例：2丁丁(3)+1斧头(11) → 1吃卯（3+11=14），刚好3张。
    melds_c, left_c = None, None
    mao_c = tuo_c = -1
    _has_pair2 = any(v == 2 for v in cnt.values())
    _has_single = any(v == 1 for v in cnt.values())
    _sel_c: List[Meld] = []
    if _has_pair2 and _has_single:
        melds_c, left_c = _plan_actual_first(cnt)
        mao_c = sum(m.mao for m in melds_c)
        _tuo_c, _mao_c7, _sel_c = _best_subset_tuo(melds_c, MIN_MAO)

    # **坨数改为「≤7 卯的最优子集」**（用户 11-18）：
    #   卯数报全部，但坨数只累加卯数不超过 7 的那几组中最省坨的组合。
    _tuo_a, _mao_a7, _sel_a = _best_subset_tuo(melds_a, MIN_MAO)
    if melds_b is not None:
        _tuo_b, _mao_b7, _sel_b = _best_subset_tuo(melds_b, MIN_MAO)
    else:
        _tuo_b, _mao_b7, _sel_b = -1, 0, []

    # 方案选择（用户 11-20）：都达标时优先方案 C（含吃卯，利于下叫）
    def _score(mao_all, tuo7):
        return (1 if mao_all >= MIN_MAO else 0, tuo7, mao_all)

    _a_ok = (mao_a >= MIN_MAO and _tuo_a >= need_tuo)
    _b_ok = (melds_b is not None and mao_b >= MIN_MAO and _tuo_b >= need_tuo)
    _c_ok = (melds_c is not None and mao_c >= MIN_MAO and _tuo_c >= need_tuo)

    # 方案选择（用户 11-20 最终规则，按 mode 分流）：
    #   mode="qi"   → 起牌判定：**最大理论坨卯**（A 优先，其次 B 拆卯）
    #   mode="play" → 游戏中：为下叫优先方案 C（AA+B 实际吃卯），
    #                 但不破坏达标性（C 不达标而 A 达标时仍用 A）
    if mode == "play":
        # 游戏中：方案 C（AA+B 吃卯）的使用前提是**坨卯仍达标**
        # （用户 11-20 补充4：在坨卯足够的情况下（7卯33/34坨）才可当吃卯）。
        #   C 达标 → 用 C（实际卯利于下叫）
        #   C 不达标但 A 达标 → 用 A（保住达标，不冒险）
        #   都不达标 → 用坨大的（A），保留最大理论值
        if _c_ok:
            melds, left, mao, tuo = melds_c, left_c, mao_c, _tuo_c
            sel = _sel_c
            plan = "actual"
        elif _a_ok:
            melds, left, mao, tuo = melds_a, left_a, mao_a, _tuo_a
            sel = _sel_a
            plan = "keep"
        elif melds_b is not None and _score(mao_b, _tuo_b) > _score(mao_a, _tuo_a):
            melds, left, mao, tuo = melds_b, left_b, mao_b, _tuo_b
            sel = _sel_b
            plan = "split"
        else:
            melds, left, mao, tuo = melds_a, left_a, mao_a, _tuo_a
            sel = _sel_a
            plan = "keep"
    else:
        # mode="qi"：最大理论坨卯（原逻辑）
        if melds_b is not None and _score(mao_b, _tuo_b) > _score(mao_a, _tuo_a):
            melds, left, mao, tuo = melds_b, left_b, mao_b, _tuo_b
            sel = _sel_b
            plan = "split"
        else:
            melds, left, mao, tuo = melds_a, left_a, mao_a, _tuo_a
            sel = _sel_a
            plan = "keep"

    # 番 / 吐火（**先算**，下面 can_play 要用到 fan）
    fan = theoretical_fan(cnt)
    soft, hard = count_tuhuo(cnt)
    # **吐火计数**（用户 11-18 修正）：
    #   软吐个数 × 1 + 硬吐个数 × 1
    tuhuo_count = soft * 1 + hard * 1

    # **可起判定**（用户 11-19）：
    #   ① 总卯 >= 7
    #   ② 坨 >= 闲33 / 庄34
    #   ③ 番 >= 1
    #
    # 注意：**散牌可以有**（用户 11-19 明确）——
    # "19 张能成卯、剩 1 张散牌" 仍然可以起牌。
    # 所以不要求"20 张全部成卯"，散牌只是不计入卯数/坨数。
    _all_formed = (len(left) == 0)      # 仅作信息记录，不作为门槛
    can_play = 1 if (mao >= MIN_MAO
                     and tuo >= need_tuo and fan >= 1) else 0

    return {
        "hand_size": len(tex),
        "mao": mao,
        "tuo": tuo,
        "need_tuo": need_tuo,
        "can_play": can_play,
        "all_formed": _all_formed,          # 是否所有牌都组成卯（无散牌）
        "leftover_count": len(left),
        "plan": plan,                    # keep / split
        "melds": melds,
        "selected": sel,                 # 参与坨数计算的卯（≤7 卯子集）
        "leftovers": left,
        "fan": fan,
        "fan_text": str(fan) if fan >= FAN_REPORT_THRESHOLD else "-",
        "tuhuo": tuhuo_count,
        "tuhuo_text": str(tuhuo_count) if tuhuo_count > 0 else "-",
        "soft": soft,
        "hard": hard,
        "tex": tex,
    }


def theoretical_fan(cnt: Dict[int, int]) -> int:
    """理论番 = 幺地人三牌番 + 吐火番（每个吐火 1 番）。

    Args:
        cnt: {tex: 张数}
    """
    ydr = 0
    for t in C.YDR_CARDS:
        n = cnt.get(t, 0)
        if n >= 2:
            ydr += (n - 1)          # 2→1, 3→2, 4→3, 5→4
    # **吐火番**（用户 11-18）：软吐（4张）+ 硬吐（5张）**各算 1 番**
    # 原实现 `n // 5` 只匹配 5 张，4 张的软吐被漏掉了。
    soft, hard = count_tuhuo(cnt)
    tuhuo = soft * 1 + hard * 1
    return ydr + tuhuo


def count_tuhuo(cnt: Dict[int, int]) -> Tuple[int, int]:
    """统计软吐 / 硬吐个数。

    Returns: (soft, hard)
      soft = 4 张相同的种数
      hard = ≥5 张相同的种数
    """
    soft = sum(1 for n in cnt.values() if n == 4)
    hard = sum(1 for n in cnt.values() if n >= 5)
    return soft, hard


def summarize(hand: List, is_zhuang: bool = False) -> dict:
    """`analyze()` 的别名，保持与其他模块接口一致。"""
    return analyze(hand, is_zhuang)


def describe(hand: List, is_zhuang: bool = False) -> str:
    """一行可读摘要（日志用）。"""
    s = analyze(hand, is_zhuang)
    return ("%d张 | 卯%d 坨%d(需%d) | 番%s 吐火%s → %s"
            % (s["hand_size"], s["mao"], s["tuo"], s["need_tuo"],
               s["fan_text"], s["tuhuo_text"],
               "可打" if s["can_play"] else "不可打"))


def detail_lines(hand: List, is_zhuang: bool = False) -> List[str]:
    """多行明细（日志/调试用）。"""
    s = analyze(hand, is_zhuang)
    out = []
    out.append("手牌 %d 张：%s" % (
        s["hand_size"], " ".join(C.card_name(t) for t in s["tex"])))
    out.append("拆牌方案：%s" % ("拆开2张组" if s["plan"] == "split" else "不拆"))
    for m in s["melds"]:
        out.append("  %-8s %-26s %2d坨 %d卯" % (
            m.kind, "+".join(C.card_name(t) for t in m.cards), m.tuo, m.mao))
    if s["leftovers"]:
        out.append("  散牌     %s" % " ".join(
            C.card_name(t) for t in s["leftovers"]))
    out.append("卯数 %d（需≥%d）%s" % (
        s["mao"], MIN_MAO, "达标" if s["mao"] >= MIN_MAO else "不足"))
    out.append("坨数 %d（需≥%d）%s" % (
        s["tuo"], s["need_tuo"],
        "达标" if s["tuo"] >= s["need_tuo"] else "不足"))
    out.append("可打 %d | 理论番 %s | 吐火 %s（软%d硬%d）" % (
        s["can_play"], s["fan_text"], s["tuhuo_text"], s["soft"], s["hard"]))
    return out
