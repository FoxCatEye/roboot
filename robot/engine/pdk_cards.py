# -*- coding: utf-8 -*-
"""跑得快（扑克）牌型识别与出牌决策。

牌力（用户 11-12 确认的常规规则）：
    3 < 4 < … < K < A < **2**（2 最大，且**不进顺子/连对/飞机**）

支持的牌型：
    · single    单张
    · pair      对子
    · triple    三张
    · triple2   三带二（三张 + 对子 / 三张 + 2 张单牌，
                由 `Play.kicker_is_pair` 区分；**没有三带一**，用户 12-17）
    · straight  顺子（≥5 张连续单牌）
    · pair_seq  连对（≥2 组连续对子，如 334455）
    · plane     飞机（≥2 组连续三张，如 333444）
    · plane1    飞机带单（每组三张带 1 张单牌）
    · plane2    飞机带对（每组三张带 1 个对子）
    · bomb      炸弹（4 张同点）

比较规则：
    · 同牌型才可比较；**炸弹**可压任意非炸弹
    · 顺子：必须等长，比起始牌力
    · 连对：必须等组数，比起始牌力
    · 飞机（含带牌）：必须等组数，比三张部分的起始牌力
    · 三带：比三张的牌力（带的牌不参与比较）
"""
from __future__ import annotations

from typing import Dict, List, Optional

# 牌力映射：3 最小，2 最大
RANK_CHAR = {"3": 3, "4": 4, "5": 5, "6": 6, "7": 7, "8": 8,
             "9": 9, "T": 10, "J": 11, "Q": 12, "K": 13,
             "A": 14, "2": 15}
RANK_NAME = {v: k for k, v in RANK_CHAR.items()}
RANK_DISPLAY = {3: "3", 4: "4", 5: "5", 6: "6", 7: "7", 8: "8",
                9: "9", 10: "10", 11: "J", 12: "Q", 13: "K",
                14: "A", 15: "2"}

# 顺子/连对/飞机可用的最大牌力：A=14（2=15 不参与组合牌型）
_SEQ_MAX = 14

# **AAA 视为炸弹的规则开关**（用户 11-13：勾选「AAA 为炸弹」时生效）
# 勾选后 AAA 是**最大的炸弹**（压过 7777 等所有炸弹）。
# 由 `set_aaa_bomb(True)` 打开；默认关闭（AAA 只是普通三张）。
_AAA_AS_BOMB = False


# **三带二「带2单」的接牌兼容开关**（用户 11-13）
#
# 游戏当前有 bug：上家出「三张 + 2 张单牌」时，**只能用 2 单接**，
# 用对子接会被拒绝。等游戏修复后把本开关设为 True 即可放开（对子也能接）。
#
#   False（默认，兼容当前游戏 bug）：
#       上家带 2 单 → 本机**只能**带 2 单
#   True（游戏修复后）：
#       上家带 2 单 → 本机可带 2 单 **或** 对子
# **固定规则**（用户 11-19 确认为正式规则，不再是游戏 bug 规避）：
#     上家出「三带 2 单」 → 本机**只能**用「三带 2 单」接
#     上家出「三带 对子」 → 本机**只能**用「三带 对子」接
# 两者不可混用。保留开关函数只为兼容旧配置，实际不再改变行为。
_PDK_TRIPLE2_2SING_ACCEPT_PAIR = False


def set_triple2_2sing_accept_pair(enabled: bool) -> None:
    """兼容旧配置的空实现（用户 11-19：已成为固定规则）。

    「三带2单」只能被「三带2单」接，「三带对子」只能被「三带对子」接。
    此函数保留仅为避免旧配置/旧调用报错，不再改变行为。
    """
    global _PDK_TRIPLE2_2SING_ACCEPT_PAIR
    # 仍记录但**不影响判定逻辑**（见 find_play 里已固定按上家类型匹配）
    _PDK_TRIPLE2_2SING_ACCEPT_PAIR = bool(enabled)


def triple2_2sing_accept_pair() -> bool:
    """历史接口，恒为 False（固定规则下不允许混用）。"""
    return False


def set_aaa_bomb(enabled: bool) -> None:
    """设置「AAA 是否为炸弹」规则（用户勾选状态）。

    勾选后 AAA 视为**最大炸弹**：可压任意非炸弹，且炸弹间 AAA 最大。
    """
    global _AAA_AS_BOMB
    _AAA_AS_BOMB = bool(enabled)


def aaa_bomb_enabled() -> bool:
    """当前是否启用「AAA 为炸弹」规则。"""
    return bool(_AAA_AS_BOMB)
_STRAIGHT_MIN = 5      # 顺子最短 5 张
_PAIR_SEQ_MIN = 2      # 连对最短 2 组（3344）
_PLANE_MIN = 2         # 飞机最短 2 组（333444）

KIND_NAMES = {
    "single": "单张", "pair": "对子", "triple": "三张",
    # **没有「三带一」**（用户 12-17 实机确认）：这版跑得快只有三带二
    # （triple2 由 kicker_is_pair 区分「带 1 对」/「带 2 单」）。
    "triple2": "三带二",
    "straight": "顺子", "pair_seq": "连对",
    "plane": "飞机", "plane1": "飞机带单", "plane2": "飞机带对",
    "bomb": "炸弹",
}


class Play(object):
    """一手牌（牌型 + 主牌力 + 长度/组数 + 具体牌）。"""

    __slots__ = ("kind", "rank", "length", "cards", "units",
                 "kicker_is_pair")

    def __init__(self, kind: str, rank: int, length: int, cards,
                 units: int = 1, kicker_is_pair: bool = False):
        self.kind = kind
        self.rank = rank          # 主牌力（比较用）
        self.length = length      # 总张数
        self.cards = list(cards)
        self.units = units        # 顺子=张数；连对=对数；飞机=三张组数
        # 三带二专用：带的 2 张**是否成对**（用户规则 11-13）
        self.kicker_is_pair = bool(kicker_is_pair)

    def __repr__(self):
        return "Play(%s rank=%d len=%d units=%d)" % (
            self.kind, self.rank, self.length, self.units)

    def is_bomb(self) -> bool:
        return self.kind == "bomb"

    def label(self) -> str:
        return KIND_NAMES.get(self.kind, self.kind)


def parse_cards(cards) -> List[Dict]:
    """把 [(suit, rank), ...] 或 [{suit,rank},...] 规范成 [{suit,rank},...]。"""
    if not cards:
        return []
    out = []
    if isinstance(cards[0], dict):
        for c in cards:
            r = int(c.get("rank", 0))
            if 3 <= r <= 15:
                out.append({"suit": c.get("suit", ""), "rank": r})
        return out
    for it in cards:
        if not it or len(it) < 2:
            continue
        suit, rank = it[0], int(it[1])
        if 3 <= rank <= 15:
            out.append({"suit": suit, "rank": rank})
    return out


def _group_by_rank(cards) -> Dict[int, List[Dict]]:
    g: Dict[int, List[Dict]] = {}
    for c in cards:
        g.setdefault(c["rank"], []).append(c)
    return g


def _consecutive_start(ranks, need_len: int):
    """在 ranks 里找长度为 need_len 的连续段，返回所有可能的起始牌力列表。

    只允许牌力 ≤ 14（A），2 不参与。
    """
    rs = sorted(r for r in set(ranks) if r <= _SEQ_MAX)
    out = []
    if len(rs) < need_len:
        return out
    s = set(rs)
    for start in range(3, _SEQ_MAX - need_len + 2):
        if all((start + i) in s for i in range(need_len)):
            out.append(start)
    return out


def identify(cards) -> Optional[Play]:
    """识别一手牌的牌型；无法识别返回 None。"""
    cs = parse_cards(cards)
    n = len(cs)
    if n == 0:
        return None
    groups = _group_by_rank(cs)
    ranks = sorted(groups.keys())
    counts = {r: len(v) for r, v in groups.items()}
    singles = [r for r in ranks if counts[r] == 1]
    pairs = [r for r in ranks if counts[r] == 2]
    triples = [r for r in ranks if counts[r] == 3]
    quads = [r for r in ranks if counts[r] == 4]

    # ===== 基础牌型 =====
    if n == 1:
        return Play("single", cs[0]["rank"], 1, cs)
    if n == 2:
        if len(groups) == 1:
            return Play("pair", ranks[0], 2, cs)
        return None
    if n == 3:
        if len(groups) == 1:
            # **AAA 为炸弹**规则（用户 11-13）：勾选后 AAA 是最小张数的炸弹，
            # 且为**最大炸弹** → 用 rank=16（比任何 4 张炸弹的 3~15 都大）。
            if _AAA_AS_BOMB and ranks[0] == 14:
                return Play("bomb", 16, 3, cs)
            return Play("triple", ranks[0], 3, cs)
        return None
    if n == 4:
        if quads:
            return Play("bomb", quads[0], 4, cs)
        # **「3 张 + 1 张」不是合法牌型**（用户 12-17 实机确认）：
        # 这版跑得快只有三带二，没有三带一。原来这里返回 triple1，
        # 结果出牌被游戏拒绝（11 次尝试 0 次成功）→ 死循环。
        # 现在判为「未识别」，走不到下面就连同连对一起 return None。
        # **连对 2 组**（3344）：漏检过，必须在 n==4 这里判，否则被 return None 吃掉
        if len(pairs) == 2 and not singles and not triples:
            starts = _consecutive_start(pairs, 2)
            if starts:
                return Play("pair_seq", starts[0], 4, cs, units=2)
        return None

    # ===== 炸弹（4 张同点）优先 =====
    if quads and n == 4:
        return Play("bomb", quads[0], 4, cs)

    # ===== 三带二 =====
    #
    # 用户规则（11-13）：跑得快**默认允许三带二**，两种写法都合法：
    #   ① 三张 + **1 对**（如 555+99）
    #   ② 三张 + **2 张单牌**（如 555+9+10，不要求成对）
    # 接牌时：上家带对子就带对子，上家带 2 单就带 2 张即可。
    if n == 5 and len(triples) == 1:
        # 三张之外的 2 张：**对子** 或 **2 张散牌**，都算合法三带二。
        # 但要记住是哪一种 —— 接牌规则不同（用户 11-13）：
        #   上家带「2 单」 → 本机可带 2 单或对子
        #   上家带「对子」 → 本机**必须**带对子
        _tri_rank = triples[0]
        _kick = [c["rank"] for c in cs if c["rank"] != _tri_rank]
        _is_pair = (len(_kick) == 2 and _kick[0] == _kick[1])
        return Play("triple2", triples[0], 5, cs, kicker_is_pair=_is_pair)

    # ===== 顺子（全单张连续）=====
    if n >= _STRAIGHT_MIN and len(singles) == n:
        starts = _consecutive_start(singles, n)
        if starts:
            return Play("straight", starts[0], n, cs, units=n)

    # ===== 连对（全对子连续）=====
    if (n >= _PAIR_SEQ_MIN * 2 and len(pairs) == n // 2
            and n % 2 == 0 and not singles and not triples and not quads):
        cnt = n // 2
        starts = _consecutive_start(pairs, cnt)
        if starts:
            return Play("pair_seq", starts[0], n, cs, units=cnt)

    # ===== 飞机（连续三张），含带牌 =====
    if triples:
        # 纯飞机：333444
        if n == len(triples) * 3 and len(triples) >= _PLANE_MIN:
            starts = _consecutive_start(triples, len(triples))
            if starts:
                return Play("plane", starts[0], n, cs, units=len(triples))
        # 飞机带单：每组带 1 张 → 总张数 = 组数*4
        if len(triples) >= _PLANE_MIN and n == len(triples) * 4:
            starts = _consecutive_start(triples, len(triples))
            if starts:
                # 带的牌数 = 组数（其余牌任意，允许单/对拆开）
                extra = n - len(triples) * 3
                if extra == len(triples):
                    return Play("plane1", starts[0], n, cs,
                                units=len(triples))
        # 飞机带对：每组带 1 对 → 总张数 = 组数*5
        if len(triples) >= _PLANE_MIN and n == len(triples) * 5:
            starts = _consecutive_start(triples, len(triples))
            if starts:
                return Play("plane2", starts[0], n, cs,
                            units=len(triples))
    return None


def can_beat(mine: Optional[Play], last: Optional[Play]) -> bool:
    """我这手牌能否压过上一手；last=None 表示首出。"""
    if mine is None:
        return False
    if last is None:
        return True
    if mine.is_bomb():
        if last.is_bomb():
            # AAA 炸弹用 rank=16 表示最大，天然大于任何 4 张炸弹
            return mine.rank > last.rank
        return True
    if last.is_bomb():
        return False
    if mine.kind != last.kind:
        return False
    # 组合牌型要求单位数一致
    if mine.kind in ("straight", "pair_seq", "plane", "plane1", "plane2"):
        if mine.units != last.units:
            return False
        return mine.rank > last.rank
    # **三带二的两种形态不能互相压**（用户 12-16 明确）：
    #   带 1 个对子（kicker_is_pair=True）≠ 带 2 张单牌（False），
    #   只能同形态比大小。原来这里不比较该字段 → 会误判「能接」。
    if mine.kind == "triple2":
        if bool(getattr(mine, "kicker_is_pair", False)) != \
                bool(getattr(last, "kicker_is_pair", False)):
            return False
        return mine.rank > last.rank
    # 三带类：比三张牌力
    return mine.rank > last.rank


def find_play(hand, last: Optional[Play]) -> Optional[Play]:
    """从手牌里找一手能压过 last 的牌；找不到返回 None（应点「不要」）。"""
    cs = parse_cards(hand)
    if not cs:
        return None
    groups = _group_by_rank(cs)
    ranks = sorted(groups.keys())
    counts = {r: len(v) for r, v in groups.items()}

    # ---------- 首出 ----------
    # 用户要求（11-12）：「首出出牌能否出好点，不要单张」。
    # 策略：优先**成型的组合牌**（一次走多张、保留大牌），
    #       只有全是散牌时才出单张。
    if last is None:
        p = _lead_combo(groups, counts, ranks)
        if p is not None:
            return p
        return Play("single", ranks[0], 1, [groups[ranks[0]][0]])

    k = last.kind
    # ---------- 单张 ----------
    if k == "single":
        for r in ranks:
            if r > last.rank:
                return Play("single", r, 1, [groups[r][0]])
    # ---------- 对子 ----------
    elif k == "pair":
        for r in ranks:
            if r > last.rank and counts[r] >= 2:
                return Play("pair", r, 2, groups[r][:2])
    # ---------- 三张 ----------
    elif k == "triple":
        for r in ranks:
            if r > last.rank and counts[r] >= 3:
                return Play("triple", r, 3, groups[r][:3])
    # ---------- 三带一：已删除 ----------
    # 这版跑得快没有「三带一」牌型（用户 12-17 实机确认：11 次出牌全被拒），
    # 只有三带二（见下面的 triple2 分支）。`identify()` 也不再产生该牌型，
    # 所以这里的旧分支永远不会被走到，直接移除以免误用。
    # ---------- 三带二 ----------
    #
    # 用户规则（11-13）：上家带**对子**就带对子；上家带**2 张单牌**
    # 就带 2 张单牌即可。两种都能接。
    # 判断方式：看上家那手牌里"带的 2 张"是否成对。
    elif k == "triple2":
        # 上家带的是不是对子？看 last.cards 里非三张部分的点数分布
        _last_triple_rank = last.rank
        _kicker_ranks = [c["rank"] for c in last.cards
                         if c["rank"] != _last_triple_rank]
        _last_used_pair = (len(_kicker_ranks) == 2
                           and _kicker_ranks[0] == _kicker_ranks[1])
        for t in [r for r in ranks if counts[r] >= 3 and r > last.rank]:
            if _last_used_pair:
                # 上家带的是**对子** → 本机**必须**带对子（不能拿 2 单凑）
                kicker = _pick_kicker(groups, counts, exclude={t},
                                      need_pairs=1)
                _kp = True
            else:
                # 上家带的是**2 张单牌** → 本机**只能**用 2 单接（用户 11-19）。
                # 「三带2单」与「三带对子」不可混用：
                #   · 上家带对子 → 必须带对子（见上面的 if 分支）
                #   · 上家带 2 单 → 必须带 2 单（本分支）
                kicker = _pick_two_singles(groups, counts, exclude={t})
                _kp = False
            if kicker and len(kicker) == 2:
                return Play("triple2", t, 5,
                            groups[t][:3] + kicker, kicker_is_pair=_kp)
    # ---------- 顺子 ----------
    elif k == "straight":
        p = _find_seq_play(groups, counts, "straight", last.units, last.rank)
        if p:
            return p
    # ---------- 连对 ----------
    elif k == "pair_seq":
        p = _find_seq_play(groups, counts, "pair_seq", last.units, last.rank)
        if p:
            return p
    # ---------- 飞机（三种）----------
    elif k in ("plane", "plane1", "plane2"):
        p = _find_plane_play(groups, counts, k, last.units, last.rank)
        if p:
            return p
    # ---------- 炸弹兜底 ----------
    for r in ranks:
        if counts[r] >= 4:
            if last.is_bomb() and r <= last.rank:
                continue
            return Play("bomb", r, 4, groups[r][:4])
    return None


def _longest_seq_start(ranks) -> Optional[int]:
    """在 ranks 里找**最长连续段**的起始牌力；没有 ≥2 的连续段返回 None。

    只考虑牌力 ≤ A(14)，2 不参与组合牌型。
    """
    rs = sorted(set(r for r in ranks if r <= _SEQ_MAX))
    if len(rs) < 2:
        return None
    best_start, best_len = None, 0
    i = 0
    while i < len(rs):
        j = i
        while j + 1 < len(rs) and rs[j + 1] - rs[j] == 1:
            j += 1
        run = j - i + 1
        if run > best_len:
            best_len, best_start = run, rs[i]
        i = j + 1
    return best_start


def _run_len_from(counts, start: int, need: int) -> int:
    """从 start 起，连续多少个牌力满足「counts >= need」。"""
    n = 0
    while (start + n) in counts and counts[start + n] >= need:
        n += 1
    return n


def _lead_combo(groups, counts, ranks) -> Optional[Play]:
    """首出时找一手**组合牌**（一次尽量多走牌），找不到返回 None。

    用户要求（11-12）：首出不要出单张，优先出成型组合。
    优先级（张数多、牌力小的优先，保留大牌）：
        ① 飞机（连续三张 ≥2 组）
        ② 连对（连续对子 ≥2 组）
        ③ 顺子（连续单张 ≥5 张）
        ④ 三张 / 三带一
        ⑤ 对子
    """
    # ① 飞机（纯飞机；带牌留到跟牌阶段再考虑，避免拆散其他组合）
    tri = sorted(r for r in counts if counts[r] >= 3 and r <= _SEQ_MAX)
    if len(tri) >= _PLANE_MIN:
        start = _longest_seq_start(tri)
        if start is not None:
            units = _run_len_from(counts, start, 3)
            if units >= _PLANE_MIN:
                cards = []
                for i in range(units):
                    cards.extend(groups[start + i][:3])
                return Play("plane", start, units * 3, cards, units=units)

    # ② 连对（≥2 组）
    pair_ranks = sorted(r for r in counts if counts[r] >= 2 and r <= _SEQ_MAX)
    if len(pair_ranks) >= _PAIR_SEQ_MIN:
        start = _longest_seq_start(pair_ranks)
        if start is not None:
            units = _run_len_from(counts, start, 2)
            if units >= _PAIR_SEQ_MIN:
                cards = []
                for i in range(units):
                    cards.extend(groups[start + i][:2])
                return Play("pair_seq", start, units * 2, cards, units=units)

    # ③ 顺子（≥5 张）
    seq_ranks = sorted(r for r in counts if r <= _SEQ_MAX)
    if len(seq_ranks) >= _STRAIGHT_MIN:
        start = _longest_seq_start(seq_ranks)
        if start is not None:
            units = _run_len_from(counts, start, 1)
            if units >= _STRAIGHT_MIN:
                cards = [groups[start + i][0] for i in range(units)]
                return Play("straight", start, units, cards, units=units)

    # ④ 三张（**只出三张**：这版跑得快没有「三带一」，用户 12-17）
    if tri:
        t = tri[0]
        return Play("triple", t, 3, groups[t][:3])

    # ⑤ 对子（最小）
    for r in ranks:
        if counts[r] >= 2:
            return Play("pair", r, 2, groups[r][:2])
    return None


def _pick_two_singles(groups, counts, exclude):
    """挑 2 张单牌当垫牌（优先真散牌，其次拆对子/三张）。

    用户规则（11-13）：三带二允许「三张 + 2 张单牌」，
    此时垫的 2 张不要求成对。
    """
    picked = []
    # 第一轮：真散牌（count==1）
    for r in sorted(counts):
        if r in exclude or counts[r] != 1:
            continue
        picked.append(groups[r][0])
        if len(picked) == 2:
            return picked
    # 第二轮：拆对子/三张
    for r in sorted(counts):
        if r in exclude or counts[r] < 2:
            continue
        for c in groups[r][:2]:
            if len(picked) >= 2:
                break
            picked.append(c)
        if len(picked) == 2:
            return picked
    return picked if len(picked) == 2 else None


def _pick_kicker(groups, counts, exclude, need_pairs: int = 0):
    """给三带/飞机挑带牌。

    need_pairs=0 → 带一张单牌（优先真单张，其次拆对子）
    need_pairs=1 → 带一个对子
    """
    if need_pairs == 1:
        for r in sorted(counts):
            if r in exclude or counts[r] < 2:
                continue
            return groups[r][:2]
        return None
    # 优先单张
    for r in sorted(counts):
        if r in exclude or counts[r] != 1:
            continue
        return [groups[r][0]]
    # 其次拆对子
    for r in sorted(counts):
        if r in exclude or counts[r] < 2:
            continue
        return [groups[r][0]]
    return None


def _find_seq_play(groups, counts, kind: str, units: int,
                   min_rank: int) -> Optional[Play]:
    """找顺子（每点 ≥1 张）或连对（每点 ≥2 张），起始牌力 > min_rank。"""
    need = 2 if kind == "pair_seq" else 1
    avail = sorted(r for r in counts
                   if counts[r] >= need and r <= _SEQ_MAX)
    if len(avail) < units:
        return None
    s = set(avail)
    for start in range(3, _SEQ_MAX - units + 2):
        if start <= min_rank:
            continue
        seq = list(range(start, start + units))
        if not all(x in s for x in seq):
            continue
        cards = []
        for x in seq:
            cards.extend(groups[x][:need])
        k = "pair_seq" if kind == "pair_seq" else "straight"
        return Play(k, start, units * need, cards, units=units)
    return None


def _find_plane_play(groups, counts, kind: str, units: int,
                     min_rank: int) -> Optional[Play]:
    """找飞机（含带单/带对），三张部分起始牌力 > min_rank。"""
    tri = sorted(r for r in counts if counts[r] >= 3 and r <= _SEQ_MAX)
    if len(tri) < units:
        return None
    s = set(tri)
    for start in range(3, _SEQ_MAX - units + 2):
        if start <= min_rank:
            continue
        seq = list(range(start, start + units))
        if not all(x in s for x in seq):
            continue
        base = []
        for x in seq:
            base.extend(groups[x][:3])
        exclude = set(seq)
        if kind == "plane":
            return Play("plane", start, units * 3, base, units=units)
        if kind == "plane1":
            extra = []
            for _ in range(units):
                kk = _pick_kicker(groups, counts, exclude=exclude,
                                  need_pairs=0)
                if not kk:
                    break
                extra.extend(kk)
                # 避免同一张被重复挑
                exclude = exclude | {kk[0]["rank"]} if counts[kk[0]["rank"]] == 1 else exclude
            if len(extra) >= units:
                return Play("plane1", start, units * 4,
                            base + extra[:units], units=units)
        if kind == "plane2":
            extra = []
            for _ in range(units):
                kk = _pick_kicker(groups, counts, exclude=exclude,
                                  need_pairs=1)
                if not kk:
                    break
                extra.extend(kk)
                exclude = exclude | {kk[0]["rank"]}
            if len(extra) >= units * 2:
                return Play("plane2", start, units * 5,
                            base + extra[:units * 2], units=units)
    return None


def find_lead_play(hand) -> Optional[Play]:
    """首出选牌（最小单张 → 最小对子 → 最小三张）。"""
    return find_play(hand, None)


def describe(play: Optional[Play]) -> str:
    """牌型的可读描述。"""
    if play is None:
        return "无"
    rn = RANK_DISPLAY.get(play.rank, str(play.rank))
    if play.kind in ("straight", "pair_seq", "plane", "plane1", "plane2"):
        return "%s(%s起/%d张)" % (play.label(), rn, play.length)
    if play.kind == "triple2":
        # 标出带的 2 张是「对子」还是「2 单」（接牌规则不同）
        _k = "带对" if play.kicker_is_pair else "带2单"
        return "%s(%s/%s)" % (play.label(), rn, _k)
    return "%s(%s)" % (play.label(), rn)
