# -*- coding: utf-8 -*-
"""荣昌麻将**计分规则**与番型识别（用户 12-24 提供的规则表）。

牌种编码与 `robot.engine.state` 一致：
    kind = suit * 9 + (rank - 1)，suit: 0=万 1=条 2=筒

计分表（用户原文）
------------------
番型：
    大对子      4 分   4 个面子全是刻子（含碰/杠副露）
    清一色      6 分   全部同花色（含副露）
    七对        6 分   7 个对子
    龙七对     10 分   七对 + 1 根（手牌区 4 张同牌）
    双龙七对   20 分   七对 + 2 根
    三龙七对   30 分   七对 + 3 根
    金钩钓     10 分   手上只剩 1 张（4 个副露）
根（可累计）：
    手上手归    6 分   手牌区 4 张同牌（不含碰牌区）
    手上脚归    4 分   碰牌区 3 张 + 手牌区 1 张

叠加规则（用户 12-24 确认）
--------------------------
· 七对系列内部**互斥**（按根数取最高：七对/龙/双龙/三龙）
· **大对子与七对互斥**（七对手牌不算大对子）
· 清一色、金钩钓**可与任意番型叠加**
· **手上手归不与七对系列叠加**（龙七对的根已含在番型里）；
  不叠加时按实际根数计，**最多是多少就是多少**（不做封顶）
· 手上脚归**可累计**，与七对系列也不冲突（碰区 3 + 手牌 1）

本模块只做纯计算，不依赖 Qt / ADB / OpenCV，方便单元测试。
"""
from typing import Dict, List, Optional, Sequence, Tuple

# ---- 番型分 ----
FAN_DADUI = 4
FAN_QINGYISE = 6
FAN_QIDUI = 6
FAN_LONG_QIDUI = 10
FAN_SHUANG_LONG = 20
FAN_SAN_LONG = 30
FAN_JIN_GOUDIAO = 10
# ---- 根分 ----
GEN_SHOU = 6        # 手上手归
GEN_JIAO = 4        # 手上脚归

FAN_NAMES = {
    "dadui": "大对子",
    "qingyise": "清一色",
    "qidui": "七对",
    "long_qidui": "龙七对",
    "shuang_long": "双龙七对",
    "san_long": "三龙七对",
    "jin_goudiao": "金钩钓",
    "shou_gen": "手上手归",
    "jiao_gen": "手上脚归",
}

SUIT_NAMES = {0: "万", 1: "条", 2: "筒"}


# ----------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------
def suit_of(kind: int) -> int:
    """花色：0=万 1=条 2=筒；花牌（>=27）返回 -1。"""
    if kind is None or kind < 0 or kind >= 27:
        return -1
    return kind // 9


def rank_of(kind: int) -> int:
    """点数 1-9；花牌返回 0。"""
    if kind is None or kind < 0 or kind >= 27:
        return 0
    return kind % 9 + 1


def counts(hand: Sequence[int]) -> Dict[int, int]:
    """手牌计数 {kind: 张数}。"""
    out: Dict[int, int] = {}
    for k in hand or ():
        out[k] = out.get(k, 0) + 1
    return out


def _meld_kinds(melds: Optional[Sequence]) -> List[Tuple[str, int]]:
    """副露 → [(type, kind)]。"""
    out = []
    for m in melds or ():
        _t = getattr(m, "type", "")
        _k = getattr(m, "kind", -1)
        out.append((str(_t), int(_k)))
    return out


# ----------------------------------------------------------------------
# 番型识别
# ----------------------------------------------------------------------
def is_qidui(hand14: Sequence[int]) -> bool:
    """七对：14 张、全偶数、**7 个对子单位**。

    注意「龙七对」只有 6 个不同牌（其中一种 4 张 = 2 个对子单位），
    所以判据是 `sum(张数 // 2) == 7` 而不是 `不同牌种数 == 7`。
    """
    if len(hand14 or ()) != 14:
        return False
    c = counts(hand14)
    if not c or any(v % 2 != 0 for v in c.values()):
        return False
    return sum(v // 2 for v in c.values()) == 7


def qidui_gen_count(hand14: Sequence[int]) -> int:
    """七对手牌里的**根数**（手牌区 4 张同牌的种数）。"""
    if not is_qidui(hand14):
        return 0
    return sum(1 for v in counts(hand14).values() if v == 4)


def is_qingyise(hand: Sequence[int],
                melds: Optional[Sequence] = None) -> bool:
    """清一色：手牌 + 副露**全部**同花色。"""
    suits = set()
    for k in hand or ():
        s = suit_of(k)
        if s < 0:
            return False
        suits.add(s)
    for _t, k in _meld_kinds(melds):
        s = suit_of(k)
        if s < 0:
            return False
        suits.add(s)
    return len(suits) == 1


def is_jingoudiao(hand: Sequence[int],
                  melds: Optional[Sequence] = None) -> bool:
    """金钩钓：**4 个副露**且手上只剩 1~2 张（单钓将）。"""
    return len(_meld_kinds(melds)) >= 4 and 0 < len(hand or ()) <= 2


def is_dadui(hand14: Sequence[int],
             melds: Optional[Sequence] = None) -> bool:
    """大对子：**4 个面子全是刻子**（含碰/杠副露）。

    判定：副露全为碰/杠，且手牌能拆成「(4-n) 个刻子 + 1 对将」。
    """
    ms = _meld_kinds(melds)
    if not ms:
        return False
    if any(t not in ("pong", "gang") for t, _k in ms):
        return False
    n = len(ms)
    need = max(0, 4 - n)          # 手牌里还要凑几个刻子
    c = counts(hand14)
    if not c:
        return False
    # 找对将（任意一种 2 张或更多），剩下必须都是 3 的倍数
    for pair_kind in list(c.keys()):
        if c[pair_kind] < 2:
            continue
        rest = dict(c)
        rest[pair_kind] -= 2
        if rest.get(pair_kind, 0) == 0:
            del rest[pair_kind]
        ok = True
        triples = 0
        for _k, v in rest.items():
            if v % 3 != 0:
                ok = False
                break
            triples += v // 3
        if ok and triples == need:
            return True
    return False


def gen_list(hand: Sequence[int],
             melds: Optional[Sequence] = None,
             allow_shou: bool = True) -> List[str]:
    """根列表：`["shou_gen", "jiao_gen", ...]`（可累计）。

    Args:
        allow_shou: 是否允许「手上手归」。七对系列时为 False
            （用户 12-24：手归不与龙七对系列叠加）。
    """
    out: List[str] = []
    c = counts(hand)
    ms = _meld_kinds(melds)
    pong_kinds = set(k for t, k in ms if t == "pong")
    if allow_shou:
        for _k, v in c.items():
            if v == 4:
                out.append("shou_gen")
    for k in pong_kinds:
        if c.get(k, 0) == 1:
            out.append("jiao_gen")
    return out


# ----------------------------------------------------------------------
# 成胡后的总分
# ----------------------------------------------------------------------
def score_completed(hand14: Sequence[int],
                    melds: Optional[Sequence] = None) -> Tuple[int, List[Tuple[str, int]]]:
    """**已成胡牌**的总分。

    Returns:
        (总分, [(番型key, 分数), ...])
    """
    items: List[Tuple[str, int]] = []
    seven = is_qidui(hand14)
    if seven:
        r = qidui_gen_count(hand14)
        if r >= 3:
            items.append(("san_long", FAN_SAN_LONG))
        elif r == 2:
            items.append(("shuang_long", FAN_SHUANG_LONG))
        elif r == 1:
            items.append(("long_qidui", FAN_LONG_QIDUI))
        else:
            items.append(("qidui", FAN_QIDUI))
    elif is_dadui(hand14, melds):
        items.append(("dadui", FAN_DADUI))

    if is_qingyise(hand14, melds):
        items.append(("qingyise", FAN_QINGYISE))
    if is_jingoudiao(hand14, melds):
        items.append(("jin_goudiao", FAN_JIN_GOUDIAO))

    # 根：七对系列不算手归（规则见模块文档）
    for g in gen_list(hand14, melds, allow_shou=not seven):
        items.append((g, GEN_SHOU if g == "shou_gen" else GEN_JIAO))

    return (sum(s for _k, s in items), items)


def describe(items: Sequence[Tuple[str, int]]) -> str:
    """`[(key, score)]` → `"七对(6)+清一色(6)"`。"""
    return "+".join("%s(%d)" % (FAN_NAMES.get(k, k), s) for k, s in items)


# ----------------------------------------------------------------------
# 未成胡时的**番型潜力**（供弃牌决策加权）
# ----------------------------------------------------------------------
def fan_potential(hand: Sequence[int],
                  melds: Optional[Sequence] = None) -> float:
    """未成胡时各方向的**期望得分**（0 ~ 30 左右）。

    只用「已完成多少」的线性/平方折算，避免虚高：

    · 清一色：`(同色张数 / 总张数) ** 2 * 6`
    · 七对  ：`(对子数 / 7) * 6`；已有 4 张同牌时额外加龙七对的增量
    · 大对子：`(刻子数+对子数) / 5 * 4`（副露全碰/杠时更接近）
    · 金钩钓：副露满 4 组时给 10，否则按 `副露数/4 * 10 * 0.3`
    · 手上手归：已有 4 张同牌 → +6（与七对方向冲突时减半）
    · 手上脚归：碰区 3 + 手牌 1 → +4/个
    """
    hand = list(hand or ())
    ms = _meld_kinds(melds)
    if not hand and not ms:
        return 0.0
    total = len(hand) + 3 * len(ms)
    if total <= 0:
        return 0.0
    c = counts(hand)
    val = 0.0

    # 清一色
    try:
        _suits = [suit_of(k) for k in hand if suit_of(k) >= 0]
        # **副露按实际张数计入**（碰/吃 3 张、杠 4 张）：原来每副露只加 1 个
        #   花色样本，而 `total` 按 `3 * len(ms)` 算 → 占比被低估
        #   （实测 碰条5 + 8条3筒 报 9/12 而不是 11/14）。
        for _t2, k in ms:
            _s = suit_of(k)
            if _s >= 0:
                _suits.extend([_s] * (4 if _t2 == "gang" else 3))
        if _suits:
            _best = max(_suits.count(s) for s in set(_suits))
            _qy = (float(_best) / total) ** 2 * FAN_QINGYISE
            # **临门一脚**（用户 12-24）：杂色只剩 1~3 张时清一色几乎到手。
            #   只按占比平方算太弱（实测 碰条5+8条3筒 = 11/14 → 3.70，
            #   打掉杂色潜力只 +0.40 → 被"少 1 张进张"压过去，从不冲清一色）。
            #   阶梯加成让"差 3 张"也能压过进张差。
            _other = total - _best
            _qy += {1: 5.0, 2: 4.0, 3: 2.5}.get(_other, 0.0)
            val += _qy
    except Exception:
        pass

    # 七对
    _pairs = sum(1 for v in c.values() if v >= 2)
    _fours = sum(1 for v in c.values() if v == 4)
    _seven = min(1.0, _pairs / 7.0)
    val += _seven * FAN_QIDUI
    if _fours:
        # 已有根 → 龙七对/双龙/三龙 的增量
        val += _seven * (_fours * 4.0)      # 10-6=4 每根

    # 大对子
    _tri = sum(1 for v in c.values() if v >= 3)
    _ms_all_pong = bool(ms) and all(t in ("pong", "gang") for t, _k in ms)
    _base = (_tri + _pairs) / 5.0
    if _ms_all_pong:
        _base = min(1.0, _base + 0.2 * len(ms))
    val += min(1.0, _base) * FAN_DADUI

    # 金钩钓
    if len(ms) >= 4:
        val += FAN_JIN_GOUDIAO
    elif ms:
        val += (len(ms) / 4.0) * FAN_JIN_GOUDIAO * 0.3

    # 根
    _gs = gen_list(hand, melds, allow_shou=True)
    for g in _gs:
        val += (GEN_SHOU if g == "shou_gen" else GEN_JIAO)

    return round(val, 3)


def explain_potential(hand: Sequence[int],
                      melds: Optional[Sequence] = None) -> str:
    """番型潜力的可读说明（写进决策日志）。"""
    hand = list(hand or ())
    c = counts(hand)
    bits = []
    _pairs = sum(1 for v in c.values() if v >= 2)
    if _pairs:
        bits.append("对子%d" % _pairs)
    _tri = sum(1 for v in c.values() if v >= 3)
    if _tri:
        bits.append("刻子%d" % _tri)
    _fours = sum(1 for v in c.values() if v == 4)
    if _fours:
        bits.append("根%d" % _fours)
    if is_qingyise(hand, melds):
        bits.append("清一色")
    elif hand:
        # **分母用总张数（手牌 + 副露）**，与 `fan_potential()` 口径一致
        #   （用户 12-24 实测：碰条5 + 8条3筒，8/11=72.7% 被漏报）
        _suits = [suit_of(k) for k in hand if suit_of(k) >= 0]
        _ms_k = []
        for _t2, k in _meld_kinds(melds):
            _s2 = suit_of(k)
            if _s2 >= 0:
                _ms_k.extend([_s2] * (4 if _t2 == "gang" else 3))
        _suits = _suits + _ms_k
        _total = len(_suits)
        if _total:
            _b = max(_suits.count(s) for s in set(_suits))
            if float(_b) / _total >= 0.75:
                bits.append("近清一色(%d/%d)" % (_b, _total))
            elif float(_b) / _total >= 0.65:
                bits.append("偏%s(%d/%d)" % (SUIT_NAMES.get(
                    max(set(_suits), key=_suits.count), ""), _b, _total))
    return "｜".join(bits) if bits else "无明确方向"
