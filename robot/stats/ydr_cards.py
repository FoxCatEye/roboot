# -*- coding: utf-8 -*-
"""幺地人（长牌）牌表定义。

牌面来源：Poco 控件树
    `画布/面板区/YDRRoomPanel/内容区/gameview/hand/loc0/hand/single`
    结构 `bar_N/single_1/bar_M/card`，其中 `card.payload.texture` 是编号 1~21。

编号对照（用户 11-17 提供，与《服务器-幺地人.md》§1.3 牌值表完全吻合）：

    tex  牌名        点数    牌值  颜色
    ---  ----------  -----  ----  ----
      1  地牌11       11      2    红
      2  丁丁12       12      3    红
      3  和牌13       13      4    红
      4  板凳22       22      4    黑
      5  幺四14       14      5    红
      6  拐子23       23      5    黑
      7  猫猫15       15      6    红
      8  二红24       24      6    红
      9  长三33       33      6    黑
     10  高脚16       16      7    红
     11  二五25       25      7    黑
     12  三四34       34      7    红
     13  平八26       26      8    黑
     14  三五35       35      8    黑
     15  黑九36       36      9    黑
     16  人牌44       44      8    红
     17  红九45       45      9    红
     18  四六46       46     10    红
     19  梅子55       55     10    黑
     20  斧头56       56     11    黑
     21  天牌66       66     12    红

**牌值** = 牌名两位数字之和（地牌11 → 2，天牌66 → 12）。
**吃卯配对**：两张牌牌值之和 = 14（`YDR#isFourteen`），
    即 地牌↔天牌、丁丁↔斧头、4点↔10点、5点↔9点、6点↔8点、7点↔7点（乱吃）。

**红牌 12 种**（用户确认：纯红 3 种 + 红黑 9 种都算红）：
    1 地牌、2 丁丁、3 和牌、5 幺四、7 猫猫、8 二红、
    10 高脚、12 三四、16 人牌、17 红九、18 四六、21 天牌

**幺地人三牌**（`YDR#isYDR`）：幺四(tex=5)、地牌(tex=1)、人牌(tex=16)
    —— 理论番只统计这三种。
"""
from typing import Dict, List, Optional, Tuple

# tex -> (牌名, 点数, 牌值, 是否红牌)
CARDS: Dict[int, Tuple[str, int, int, bool]] = {
    1:  ("地牌11", 11, 2,  True),
    2:  ("丁丁12", 12, 3,  True),
    3:  ("和牌13", 13, 4,  True),
    4:  ("板凳22", 22, 4,  False),
    5:  ("幺四14", 14, 5,  True),
    6:  ("拐子23", 23, 5,  False),
    7:  ("猫猫15", 15, 6,  True),
    8:  ("二红24", 24, 6,  True),
    9:  ("长三33", 33, 6,  False),
    10: ("高脚16", 16, 7,  True),
    11: ("二五25", 25, 7,  False),
    12: ("三四34", 34, 7,  True),
    13: ("平八26", 26, 8,  False),
    14: ("三五35", 35, 8,  False),
    15: ("黑九36", 36, 9,  False),
    16: ("人牌44", 44, 8,  True),
    17: ("红九45", 45, 9,  True),
    18: ("四六46", 46, 10, True),
    19: ("梅子55", 55, 10, False),
    20: ("斧头56", 56, 11, False),
    21: ("天牌66", 66, 12, True),
}

# 幺地人三牌（理论番只统计这三种）
YDR_CARDS = frozenset({1, 5, 16})     # 地牌、幺四、人牌

# 红牌集合
RED_CARDS = frozenset(t for t, v in CARDS.items() if v[3])

# **牌面颜色三分类**（用户 11-20）：
#   纯红（全红）：幺四/人牌/地牌 = 番牌3张
#   黑红（混合，牌面有点红有点黑）：丁丁/和牌/猫猫/二红/高脚/
#     三四/红九/四六/天牌 = 9张
#   纯黑（全黑）：板凳/拐子/长三/三五/黑九/梅子 = 9张
BLACK_CARDS = frozenset(t for t, v in CARDS.items() if not v[3])
# 黑红牌 = 红名单里"非番牌"的部分（纯红牌恰好=番牌3张）
BLACK_RED_CARDS = RED_CARDS - YDR_CARDS


def card_color(tex) -> int:
    """牌面颜色分类：0=纯黑 1=黑红(混合) 2=纯红。

    纯红牌恰为番牌（幺四/人牌/地牌），单张出牌顺序：
    黑 > 黑红 > 纯红（纯红=番牌最后打）。
    """
    n = normalize(tex)
    if n in BLACK_CARDS:
        return 0
    if n in BLACK_RED_CARDS:
        return 1
    if n in RED_CARDS:
        return 2
    return 1


def normalize(tex) -> Optional[int]:
    """把 texture 值规整成 1~21 的编号；无法识别返回 None。"""
    try:
        n = int(str(tex).strip())
    except Exception:
        return None
    return n if n in CARDS else None


def card_name(tex) -> str:
    n = normalize(tex)
    return CARDS[n][0] if n else "?"


def card_value(tex) -> int:
    """牌值（1~21 编号 → 牌名两位数字之和）。"""
    n = normalize(tex)
    return CARDS[n][2] if n else 0


def is_red(tex) -> bool:
    """是否红牌（坨数只算红牌）。"""
    n = normalize(tex)
    return bool(CARDS[n][3]) if n else False


def is_ydr(tex) -> bool:
    """是否幺地人三牌（理论番只算这三种）。"""
    n = normalize(tex)
    return n in YDR_CARDS if n else False


# 特殊吃 ABC 的三种牌（都是 7 点）：高脚、二五、三四
ABC_CARDS = frozenset({10, 11, 12})   # 高脚16、二五25、三四34


def can_chow_abc(a, b, c) -> bool:
    """三张牌能否组成特殊吃 ABC（用户 11-20）。

    条件：三张都是 7 点牌（高脚16 / 二五25 / 三四34 各一张）。
    坨数 = 红牌个数（高脚红+三四红+二五黑 = 2）。
    """
    return (a in ABC_CARDS and b in ABC_CARDS and c in ABC_CARDS
            and len({a, b, c}) == 3)


def can_chow(a, b) -> bool:
    """两张牌能否组成吃卯：牌值之和 = 14（`YDR#isFourteen`）。"""
    va, vb = card_value(a), card_value(b)
    return bool(va and vb and (va + vb) == 14)


def describe(tex) -> str:
    """调试用：`地牌11(红,值2)`。"""
    n = normalize(tex)
    if not n:
        return "?"
    name, point, val, red = CARDS[n]
    return "%s(%s,值%d)" % (name, "红" if red else "黑", val)


def hand_to_tex(hand: List) -> List[int]:
    """把一批 texture 值规整成编号列表（丢弃无法识别的）。"""
    out = []
    for t in hand or []:
        n = normalize(t)
        if n:
            out.append(n)
    return out


def counts_of(hand: List[int]) -> Dict[int, int]:
    """统计每个编号出现次数。"""
    c: Dict[int, int] = {}
    for t in hand:
        n = normalize(t)
        if n:
            c[n] = c.get(n, 0) + 1
    return c
