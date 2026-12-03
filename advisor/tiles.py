# -*- coding: utf-8 -*-
"""麻将推理内核：牌种模型 + shanten + 听牌 + 剩余张数 + 出牌评估。
纯逻辑，不依赖图像。

牌种编码 kind = suit*9 + (rank-1)   suit: 0=万 1=条 2=筒   花牌 kind>=27
"""
import logging
import time
from collections import Counter

# 赖子枚举的预算上限（见 _fill_laizi）。超限时返回当前最优解。
# **预算收紧**（性能修复 12-02）：原来 3000 次 / 0.25 秒，
# 但 improving_draws 会对 17 种牌各算一次 → 17 × 0.25 = 4 秒/候选。
# 实测荣昌幺鸡变 3~4 张癞子时整个决策 38~44 秒。
# 收紧到 800 次 / 0.06 秒：准确率略降（仍能找到很优解），
# 但 17 种牌累加 ≈ 1 秒，配合缓存后通常 < 0.3 秒。
_LAIZI_MAX_EVALS = 800         # 最多枚举多少个替换组合
_LAIZI_TIME_BUDGET = 0.06      # 秒；超过就不再继续枚举

# **rank_discards 总时限**（性能修复 12-02）
# 背景：荣昌幺鸡变有赖子（1条），每个候选出牌都要跑 _fill_laizi +
# improving_draws（17 种牌各一次 shanten）→ 14 个候选累加 38 秒，
# 期间机器人不响应问询 → 整局卡住（实测 11:02）。
# 这里给整个 rank_discards 设总预算，超出就**放弃剩余候选**，
# 用已评估的候选排序返回（足够好即可）。
_RANK_TIME_BUDGET = 1.0        # 秒；rank_discards 整体上限

# **癞子填充结果缓存**（性能修复 12-02）
# key = (手牌tuple, 赖子tuple, four_per_kind, n_melds) → (best_shanten, filled)
_LAIZI_CACHE = {}
_LAIZI_CACHE_MAX = 512

SUIT_NAME = {0: "万", 1: "条", 2: "筒"}
_CN = "一二三四五六七八九"
_SU = {"万": 0, "条": 1, "筒": 2}

logger = logging.getLogger(__name__)


def kind_name(k):
    """牌名：数字在前、花色在后，如 1筒 / 9条 / 3万（与模板文件名 1tong.png 对应）。"""
    if k >= 27:
        return "花%d" % (k - 26)
    return "%d%s" % (k % 9 + 1, SUIT_NAME[k // 9])


def parse_hands(text):
    """'1筒1筒2筒4筒6筒8筒1条1条2条3条3条8条8条' 或 '123456789条123筒11万' -> [kind,...]
    连续数字会被当作同一花色的多张牌。"""
    out, ranks = [], []
    for ch in text:
        if ch.isdigit():
            ranks.append(int(ch))
        elif ch in _CN:
            ranks.append(_CN.index(ch) + 1)
        elif ch in _SU and ranks:
            out.extend(_SU[ch] * 9 + r - 1 for r in ranks)
            ranks = []
    return out


class Rules:
    def __init__(self, active_suits=(0, 1, 2), missing_suit=True, flowers=False,
                 seven_pairs=True, four_per_kind=4, total_tiles=None,
                 laizi=(), win_pattern="standard", win_pattern_desc="",
                 fanji_flow=False):
        self.active_suits = set(active_suits)
        self.missing_suit = missing_suit
        self.flowers = flowers
        self.seven_pairs = seven_pairs
        self.four_per_kind = four_per_kind
        self.total_tiles = total_tiles
        # 赖子（万能牌）牌种集合。空集合 = 没有赖子（绝大多数玩法）。
        # 例：荣昌幺鸡变的 laizi={9}（1条 = 1*9+0 = 9）。
        # 赖子可当任意牌使用，影响向听 / 胡牌 / 有效进张 / 打牌评估。
        self.laizi = frozenset(int(x) for x in (laizi or ()))
        # 胡牌型（win_pattern）：
        #   "standard"   -> 标准型：4 面子 + 1 对把；是否兼收七对由 seven_pairs 决定
        #   "kan4_pair1" -> 「4坎+1对」（綦江麻将）：4 组顺子/刻子 + 1 对把，
        #                   不做定缺(missing_suit)约束、不支持七对系列
        self.win_pattern = str(win_pattern or "standard")
        # 胡牌型的人类可读说明（仅用于展示/日志，不参与判定）
        self.win_pattern_desc = str(win_pattern_desc or "")
        # 番鸡流程（綦江麻将「倒倒胡」胡牌后的番鸡动画/结算环节）。
        # 仅作规则标志透传，不参与任何胡牌/向听判定。
        self.fanji_flow = bool(fanji_flow)

    @property
    def has_laizi(self) -> bool:
        return bool(self.laizi)

    @property
    def normal_kinds(self):
        """非赖子的牌种（枚举"摸到哪张能降低向听"时用）。"""
        if not self.laizi:
            return list(self.kinds)
        return [k for k in self.kinds if k not in self.laizi]

    @property
    def kinds(self):
        ks = []
        for s in sorted(self.active_suits):
            ks.extend(range(s * 9, s * 9 + 9))
        if self.flowers:
            ks.extend(range(27, 35))
        return ks


def suits_of(hands):
    return {k // 9 for k in hands if 0 <= k < 27}


def suit_balance(hands, rules):
    """返回 (在手花色, 各花色张数)"""
    cnt = {s: 0 for s in sorted(rules.active_suits)}
    for k in hands:
        if 0 <= k < 27 and k // 9 in cnt:
            cnt[k // 9] += 1
    return {s for s, n in cnt.items() if n > 0}, cnt


#: 向听计算缓存（用户 12-03 性能修复）
#   rank_discards 对 9~12 个候选 × winning/improving 反复调 shanten，
#   cProfile 实测 _max_groups.f() 递归 23.7 万次/次决策，占 0.93s。
_MG_CACHE = {}          # (cnts元组, n_kinds, max_groups) -> 2*面子+搭子
_SHANTEN_CACHE = {}     # (cnts元组, n_kinds, n_melds) -> 向听数
_CACHE_MAX = 60000


def _cache_put(d, key, val):
    if len(d) >= _CACHE_MAX:
        for k2 in list(d)[: _CACHE_MAX // 2]:
            d.pop(k2, None)
    d[key] = val


def _max_groups(c, n_kinds, max_groups=4):
    """在不占用将牌的前提下，最大化 2*面子数 + 搭子数（面子+搭子总数 <= max_groups）。
    约束：顺子/搭子必须同花色；刻子/顺子也算一个组。
    返回最优的 (2*mentsu + tatsu)。

    max_groups 默认 4（无副露的标准型）。有 n 个副露时传 4-n：
    副露本身已经占掉了面子，手牌里只需要凑剩下的几组。
    """
    # 缓存命中 → 直接返回（用户 12-03）
    _ck = (tuple(int(x) for x in c), n_kinds, max_groups)
    _hit = _MG_CACHE.get(_ck)
    if _hit is not None:
        return _hit
    best = [0]

    def f(k, m, t):
        while k < n_kinds and c[k] == 0:
            k += 1
        if k >= n_kinds or m + t >= max_groups:
            v = 2 * m + t
            if v > best[0]:
                best[0] = v
            return
        # 剪枝：剩余组位里全按"完整面子"算的乐观上界
        budget = max_groups - m - t
        rem = 0
        for j in range(k, n_kinds):
            rem += c[j]
        x = min(budget, rem // 3)
        y = min(budget - x, (rem - 3 * x) // 2)
        if 2 * m + t + 2 * x + y <= best[0]:
            return
        n = c[k]
        if n >= 3:                                    # 刻子
            c[k] -= 3
            f(k, m + 1, t)
            c[k] += 3
        if k + 2 < n_kinds and c[k + 1] > 0 and c[k + 2] > 0                 and k // 9 == (k + 2) // 9:           # 顺子（同花色）
            c[k] -= 1; c[k + 1] -= 1; c[k + 2] -= 1
            f(k, m + 1, t)
            c[k] += 1; c[k + 1] += 1; c[k + 2] += 1
        if n >= 2:                                    # 对子当搭子(等刻)
            c[k] -= 2
            f(k, m, t + 1)
            c[k] += 2
        if k + 1 < n_kinds and c[k + 1] > 0 and k // 9 == (k + 1) // 9:
            c[k] -= 1; c[k + 1] -= 1                 # 两面搭子
            f(k, m, t + 1)
            c[k] += 1; c[k + 1] += 1
        if k + 2 < n_kinds and c[k + 2] > 0 and k // 9 == (k + 2) // 9:
            c[k] -= 1; c[k + 2] -= 1                 # 嵌张搭子
            f(k, m, t + 1)
            c[k] += 1; c[k + 2] += 1
        c[k] -= 1                                     # 这张当废牌
        f(k, m, t)
        c[k] += 1

    f(0, 0, 0)
    _cache_put(_MG_CACHE, _ck, best[0])
    return best[0]


def shanten_standard(cnts, n_kinds=27, n_melds=0):
    """标准型 (4-n)面子+1将牌 的最小向听数；-1 表示已成胡牌。

    n_melds = 已有副露（碰/杠）数量。每多一个副露，手牌里需要的面子就少一个：
        0 副露 → 手牌凑 4 组；1 副露 → 凑 3 组；……；4 副露 → 只剩 1 对将
    不传 n_melds 时行为与旧版完全一致（=0）。

    显式枚举将牌候选（含"暂不用将牌"），把"组数上限"和"将牌单独计"彻底分开，
    避免 5 组被算成胡牌、以及跨花色顺子这类经典错误。
    """
    need = max(0, 4 - int(n_melds))
    src = cnts
    c0 = [int(src.get(i, 0)) if isinstance(src, dict) else int(src[i])
          for i in range(n_kinds)]
    if not c0:
        return need * 2
    # 缓存命中 → 直接返回（用户 12-03）
    _sk = (tuple(c0), n_kinds, int(n_melds))
    _shit = _SHANTEN_CACHE.get(_sk)
    if _shit is not None:
        return _shit
    best = need * 2
    # 将牌候选：任意 >=2 张的牌，外加 -1 表示"这手还没定将牌"
    cands = [-1] + [k for k in range(n_kinds) if c0[k] >= 2]
    for pk in cands:
        c = list(c0)
        j = 1 if pk >= 0 else 0
        if pk >= 0:
            c[pk] -= 2
        v = need * 2 - _max_groups(c, n_kinds, max_groups=need) - j
        if v < best:
            best = v
    _cache_put(_SHANTEN_CACHE, _sk, best)
    return best


def shanten_seven_pairs(cnts, pairs_needed=7):
    """6 - 对子数 + max(0, 7 - 对子数 - 单张数)"""
    pairs = sum(1 for v in cnts.values() if v >= 2)
    singles = sum(1 for v in cnts.values() if v == 1)
    return (pairs_needed - 1) - pairs + max(0, pairs_needed - pairs - singles)


def _win_pattern(rules) -> str:
    """当前胡牌型：standard / kan4_pair1。"""
    return str(getattr(rules, "win_pattern", "standard") or "standard")


def _is_kan4_pair1(rules) -> bool:
    """是否「4坎+1对」胡牌型（綦江麻将）。"""
    return _win_pattern(rules) == "kan4_pair1"


def _allows_seven_pairs(rules) -> bool:
    """当前胡牌型是否允许七对。

    「4坎+1对」型（綦江）一律不支持七对系列；标准型看 rules.seven_pairs。
    """
    if _is_kan4_pair1(rules):
        return False
    return bool(getattr(rules, "seven_pairs", False))


def _allows_missing_suit(rules) -> bool:
    """当前胡牌型是否要遵守「定缺(缺一门)」约束。

    「4坎+1对」型（綦江）不玩定缺，故不做此约束。
    """
    if _is_kan4_pair1(rules):
        return False
    return bool(getattr(rules, "missing_suit", False))


def _shanten_plain(hands, rules, n_melds=0, allow_seven_pairs=None):
    """不含赖子展开的向听（标准型 + 七对取小）。

    **内部专用**：调用方须保证 hands 里没有赖子，否则用 shanten()。
    _fill_laizi 用它避免无限递归。

    allow_seven_pairs=None -> 由 rules 决定（标准型看 rules.seven_pairs；
    「4坎+1对」型一律 False）。显式传 True/False 可覆盖。
    """
    if not hands:
        return max(0, 4 - int(n_melds)) * 2
    cnts = Counter(hands)
    v = shanten_standard(cnts, n_kinds=27, n_melds=n_melds)
    if allow_seven_pairs is None:
        allow_seven_pairs = _allows_seven_pairs(rules)
    if allow_seven_pairs and int(n_melds) == 0:
        v = min(v, shanten_seven_pairs(cnts))
    return v


def _fill_laizi(hands, rules, n_melds=0):
    """把赖子替换成最合适的普通牌，返回 (最佳向听数, 替换后的手牌)。

    枚举每张赖子被当成哪个普通牌种，取向听最小的组合。

    性能设计（关键）：朴素枚举是 n^k 次完整向听计算，
        17 种牌 × 4 张赖子 = 8.3 万次，实测 rank_discards 要 67 秒，不可接受。
        三层优化：
          ① 计数枚举而非位置枚举：赖子互相等价，只枚举"每种牌用几张"，
             组合数从 n^k 降到 C(n+k-1, k)（17 种 4 张 → 4845 次）
          ② 下界剪枝：向听下界 = base 向听 - 赖子张数，达到即返回
          ③ 多放优先：先试放更多张的候选，更快命中好解

    Returns: (best_shanten, filled_hands)
    """
    hands = list(hands)
    laizi_set = rules.laizi
    if not any(k in laizi_set for k in hands):
        return _shanten_plain(hands, rules, n_melds=n_melds), hands

    base = [k for k in hands if k not in laizi_set]
    n_lz = len(hands) - len(base)
    # 候选必须是普通牌（排除赖子本身，否则再次进入本函数会无限递归）
    kinds = list(getattr(rules, "normal_kinds", None) or
                 [k for k in rules.kinds if k not in laizi_set])
    if not kinds or n_lz <= 0:
        return _shanten_plain(base, rules, n_melds=n_melds), base

    base_cnt = Counter(base)
    base_s = _shanten_plain(base, rules, n_melds=n_melds)
    cache = {}
    lower_bound = max(-1, base_s - n_lz)
    best = [base_s, list(base)]

    # **关键优化 1：候选牌种裁剪到"手牌的邻域"**
    #
    # 赖子的最优用法只会是下面几类，永远不会是"离所有手牌都很远的孤立牌"：
    #   ① 补成手里已有的对子 → 刻子（那张牌本身在手牌里）
    #   ② 补顺子的缺口（与手牌同花色、距离 <= 2）
    #   ③ 自己组成对子/刻子（用赖子互相配，任意牌种都等价，取最小可用即可）
    # 因此候选只需覆盖：手牌已有的牌 + 它们同花色 ±2 的邻居 + 1 张"万能占位"。
    # 荣昌只有 17 种牌，全枚举最多 4 张赖子 → C(20,4)=4845 次；
    # 裁剪后通常只剩 8~12 种候选 → C(15,4)=1365 次，且更容易提前触发下界。
    _have = set(base_cnt)
    _near = set()
    for k in _have:
        if k >= 27:
            continue
        _near.add(k)
        for d in (-2, -1, 1, 2):
            kk = k + d
            if 0 <= kk < 27 and kk // 9 == k // 9:      # 同花色才算邻居
                _near.add(kk)
    _cand = [k for k in kinds if k in _near]
    if _cand:
        # 手牌已有的牌优先（补对子最快降向听），其次按出现次数
        _cand.sort(key=lambda k: (0 if k in _have else 1, -base_cnt.get(k, 0), k))
        # 留一个"完全没出现过的牌种"作兜底：赖子互相配对时用得到
        _extra = [k for k in kinds if k not in _near]
        kinds = _cand + _extra[:1]

    # 预算保护：极端散牌（如 4 张赖子 + 全隔一张）枚举量会到 1.5 万次、
    # 耗时 11 秒，会卡死整个决策线程。这里设双重上限：
    #   · 最多枚举 _LAIZI_MAX_EVALS 个组合
    #   · 整体不超过 _LAIZI_TIME_BUDGET 秒
    # 超限就返回当前最优 —— 实际对局中 99% 的手牌在几十毫秒内就收敛，
    # 只有真正极端的散牌才会触顶，此时给出"足够好"而非"绝对最优"的答案。
    _deadline = time.time() + _LAIZI_TIME_BUDGET
    _evals = [0]

    def rec(start_idx, remain, picks):
        if best[0] <= lower_bound:
            return
        if _evals[0] >= _LAIZI_MAX_EVALS or time.time() > _deadline:
            return
        if remain == 0:
            _evals[0] += 1
            filled = list(base)
            for kk, cnt in picks:
                filled.extend([kk] * cnt)
            key = tuple(sorted(filled))
            v = cache.get(key)
            if v is None:
                v = _shanten_plain(filled, rules, n_melds=n_melds)
                cache[key] = v
            if v < best[0]:
                best[0] = v
                best[1] = filled
            return
        for idx in range(start_idx, len(kinds)):
            k = kinds[idx]
            used = 0
            for kk, c in picks:
                if kk == k:
                    used = c
                    break
            room = min(remain, rules.four_per_kind - base_cnt.get(k, 0) - used)
            for c in range(room, 0, -1):
                rec(idx + 1, remain - c, picks + [(k, c)])
                if best[0] <= lower_bound:
                    return

    rec(0, n_lz, [])
    if _evals[0] >= _LAIZI_MAX_EVALS or time.time() > _deadline:
        logger.debug("[赖子] 枚举触顶（%d 次），返回当前最优向听 %d",
                     _evals[0], best[0])
    return best[0], best[1]


def shanten(hands, rules, n_melds=0):
    """向听数；-1 表示已成胡。

    有赖子（万能牌）时先枚举赖子的最佳替换再算向听（见 _fill_laizi）。
    无赖子时与旧版完全一致（零额外开销）。

    胡牌型分派（rules.win_pattern）：
        "standard"   -> 标准型（4 面子 + 1 对把）；若 rules.seven_pairs 则与七对取小
        "kan4_pair1" -> 「4坎+1对」（綦江）：只按 4 面子 + 1 对把 算，不取七对
    """
    if not hands:
        return max(0, 4 - int(n_melds)) * 2
    if getattr(rules, "has_laizi", False):
        # **结果缓存**（性能修复 12-02）：
        # 癞子枚举很贵（单次可达 0.25 秒），而 rank_discards 会对
        # 同一手牌组合反复调用 → 缓存 key 用排序后的手牌 + 赖子集合。
        # 命中率很高（improving_draws 只是往手里加一张牌，组合高度重复）。
        try:
            _key = (tuple(sorted(hands)),
                    tuple(sorted(getattr(rules, "laizi", ()) or ())),
                    int(getattr(rules, "four_per_kind", 4) or 4),
                    int(n_melds))
        except Exception:
            _key = None
        if _key is not None:
            _hit = _LAIZI_CACHE.get(_key)
            if _hit is not None:
                return _hit
        v, _filled = _fill_laizi(hands, rules, n_melds=n_melds)
        if _key is not None:
            if len(_LAIZI_CACHE) >= _LAIZI_CACHE_MAX:
                # 简单容量控制：清一半（LRU 太重，够用即可）
                for _k in list(_LAIZI_CACHE)[: _LAIZI_CACHE_MAX // 2]:
                    _LAIZI_CACHE.pop(_k, None)
            _LAIZI_CACHE[_key] = v
        return v
    if _is_kan4_pair1(rules):
        # 「4坎+1对」：4 组顺子/刻子 + 1 对把 —— 结构上就是标准型的
        # 4 面子 + 1 对把，因此复用标准型向听。
        #
        # 注意：标准型算法（shanten_standard）本身就能正确区分
        #   「7 个对子能否拆成 4坎+1对」：
        #     能拆（如 123,123,456,456,77）→ 向听 -1，判胡；
        #     不能拆（如 1,2,4,5,7,8,9 条各一对）→ 向听 >= 0，不胡。
        #   所以这里**不需要**额外排除七对 —— 綦江「无七对系列」
        #   指的是不设七对**加番**，而非禁止 4坎+1对 以 7 牌种成立。
        return _shanten_plain(hands, rules, n_melds=n_melds,
                               allow_seven_pairs=False)
    return _shanten_plain(hands, rules, n_melds=n_melds)


def _is_win_standard(hands, rules, n_melds=0):
    """标准型胡牌判定（含缺一门约束）。n_melds 见 shanten_standard。

    「4坎+1对」型（綦江）转由 _is_win_kan4_pair1 判定：结构相同，
    但不守定缺约束、也不接受七对。
    """
    if len(hands) % 3 != 2:
        return False
    if _is_kan4_pair1(rules):
        return _is_win_kan4_pair1(hands, rules, n_melds=n_melds)
    have, _ = suit_balance(hands, rules)
    if _allows_missing_suit(rules) and len(rules.active_suits) >= 3 and len(have) == len(rules.active_suits):
        return False
    # 有赖子时：只要存在一种把赖子填成普通牌的方式能成胡，就算胡
    if getattr(rules, "has_laizi", False):
        v, _filled = _fill_laizi(hands, rules, n_melds=n_melds)
        return v < 0
    # 注意：14张非胡牌(如4面子+2余张)的向听数也正好是 0，
    # 只有 -1 才是真正成胡。这里必须用 < 0。
    return shanten_standard(Counter(hands), n_kinds=27, n_melds=n_melds) < 0


def _is_win_pairs(hands, rules, n_melds=0):
    # 七对是 14 张全手牌的牌型，有副露（碰/杠）就不可能成立
    if int(n_melds) > 0:
        return False
    # 「4坎+1对」型（綦江）没有七对系列
    if not _allows_seven_pairs(rules):
        return False
    if len(hands) != 7 * 2:
        return False
    have, _ = suit_balance(hands, rules)
    if _allows_missing_suit(rules) and len(rules.active_suits) >= 3 and len(have) == len(rules.active_suits):
        return False
    cnts = Counter(hands)
    if getattr(rules, "has_laizi", False):
        # 七对含赖子：普通牌先两两配对，落单的用 1 张赖子补成对，
        # 剩下的赖子两两成对。四张同牌算 2 对（龙七对也算七对）。
        n_lz = sum(v for k, v in cnts.items() if k in rules.laizi)
        pairs = 0
        singles = 0
        for k, v in cnts.items():
            if k in rules.laizi:
                continue
            pairs += v // 2
            if v % 2:
                singles += 1
        use = min(n_lz, singles)
        pairs += use
        n_lz -= use
        pairs += n_lz // 2
        return pairs >= 7
    return sum(1 for v in cnts.values() if v >= 2) == 7 and all(v >= 2 for v in cnts.values())


def _is_win_kan4_pair1(hands, rules, n_melds=0):
    """「4坎+1对」胡牌判定（綦江麻将）。

    牌型：4 组顺子/刻子（坎）+ 1 对将，共 14 张（无副露时）。
    与标准型（4 面子 + 1 对将）结构完全一致，差异只在：
        · 不做定缺(missing_suit)约束 —— 綦江麻将不玩定缺
        · 不接受七对 —— 綦江麻将没有七对系列

    实现：直接用标准型向听判断（向听 < 0 即成胡）。
    注意 14 张非胡牌（4 面子 + 2 余张）的向听正好是 0，
    只有 < 0 才是真正成胡，所以不能用 == 0。

    有赖子时：只要存在一种把赖子填成普通牌的方式能成胡，就算胡
    （_fill_laizi 在「4坎+1对」型下也只按标准型算，不会走七对）。
    """
    if len(hands) % 3 != 2:
        return False
    if getattr(rules, "has_laizi", False):
        v, _filled = _fill_laizi(hands, rules, n_melds=n_melds)
        return v < 0
    # **显式排除七对**（綦江麻将没有七对系列）。
    #
    # 为什么必须显式排除：
    #   「4坎+1对」在结构上与标准型（4面子+1对）完全一致，
    #   而标准型算法把「7 个对子」也拆成 4 刻子 + 1 对 → 同样返回 -1。
    #   所以光靠向听算法区分不了，必须显式判断"这手是不是七对"。
    # 标准型算法（shanten_standard）本身就能正确区分「7 个对子能否
    # 拆成 4坎+1对」：能拆 → -1 判胡；不能拆 → >= 0 不胡。
    # 綦江「无七对系列」指不设七对加番，而非禁止 4坎+1对 以 7 牌种成立，
    # 所以这里无需额外排除七对。
    cnts = Counter(hands)
    return shanten_standard(cnts, n_kinds=27, n_melds=n_melds) < 0


def winning_tiles(hands, rules, seen=None, n_melds=0):
    """{和牌张 kind: 可用剩余张数}。n_melds = 已有副露数。"""
    seen = Counter(seen or {})
    out = {}
    for k in rules.kinds:
        if seen.get(k, 0) >= rules.four_per_kind:
            continue
        remain = rules.four_per_kind - seen.get(k, 0)
        if remain <= 0:
            continue
        h = hands + [k]
        if (_is_win_standard(h, rules, n_melds=n_melds)
                or _is_win_pairs(h, rules, n_melds=n_melds)):
            out[k] = out.get(k, 0) + remain
    return out


def improving_draws(hands, rules, seen=None, n_melds=0, deadline=None):
    """有效进张：摸到就能降低向听数的牌 {kind: 剩余张数}

    deadline: 绝对时间戳（time.time()）；超过就提前返回已统计的部分。
              **性能修复 12-02**：有赖子时每种牌都要一次癞子枚举，
              17 种 × 每次几十毫秒 → 单个候选就能占满整个预算。
    """
    seen = seen or {}
    base = shanten(hands, rules, n_melds=n_melds)
    if base <= -1:
        return {}
    out = {}
    for k in rules.kinds:
        if deadline is not None and time.time() > deadline:
            logger.debug("[进张] 超时，跳过剩余牌种（已统计 %d 种）",
                         len(out))
            break
        remain = rules.four_per_kind - (seen or {}).get(k, 0)
        if remain <= 0:
            continue
        if shanten(hands + [k], rules, n_melds=n_melds) < base:
            out[k] = remain
    return out


def score_discard(hands, rules, seen, k, n_melds=0):
    cnt = Counter(hands)
    cnt[k] -= 1
    if cnt[k] == 0:
        del cnt[k]
    rest = [kk for kk, v in cnt.items() for _ in range(v)]
    have, _ = suit_balance(rest, rules)
    return (shanten(rest, rules, n_melds=n_melds),
            winning_tiles(rest, rules, seen=seen, n_melds=n_melds),
            sorted(have))


def rank_discards(hands, rules, seen, top_n=6, n_melds=0):
    """出牌建议：向听升序 -> 进张降序 -> 安全性降序

    n_melds = 已有副露数。副露的牌本来就不在 hands 里，
    所以天然不会被当成打出候选（碰牌是固定坎，不可拆）。
    """
    cnt = Counter(hands)
    # **自己手牌也占用张数**（用户 11-20）：
    # 有效进张 = 4 - (场上已见 + 自己手牌持有)
    # 例：打 8筒，听 4条+7筒 共 8 张，但手中有 4条×2、7筒×2
    #     → 有效进张 = 8 - 4 = 4
    _hand_cnt = Counter(hands)
    cands = []
    # **总时限**（性能修复 12-02）：有赖子时单个候选可能要 1~3 秒，
    # 14 个候选累加 38 秒 → 机器人卡死。这里设总预算，
    # 超出就停止评估剩余候选（用已评估的排序返回，足够好）。
    _t_start = time.time()
    _deadline = _t_start + _RANK_TIME_BUDGET
    for k, v in sorted(cnt.items()):
        if k >= 27:
            continue
        if cands and (time.time() - _t_start) > _RANK_TIME_BUDGET:
            logger.warning(
                "[出牌建议] 超出总时限 %.1fs，放弃剩余候选（已评估 %d 个）",
                _RANK_TIME_BUDGET, len(cands))
            break
        # **逐候选的 seen**：场上已见 + **自己手牌全部**
        # （用户 11-20：打出的那张也要算"已见"——它即将进弃牌区，
        #   谁也摸不到；例：手中 9筒×2 打一张 → 9筒 已见 2 → 剩 2 张）
        _seen_eff = Counter(seen or {})
        for _hk, _hc in _hand_cnt.items():
            _seen_eff[_hk] += _hc
        s, w, have = score_discard(hands, rules, _seen_eff, k,
                                   n_melds=n_melds)
        dd = [kk for kk, c in Counter(hands).items() for _ in range(c)]
        dd.remove(k)                                   # 打出 k 后的13-1=12张
        # 传 deadline（性能修复 12-02）：整个 rank_discards 共享预算
        u = improving_draws(dd, rules, _seen_eff, n_melds=n_melds,
                            deadline=_deadline)  # 有效进张
        _win_total = sum(w.values())
        # **"有效进张"的含义**（用户 11-20）：
        #   · 已听牌（向听 0）→ **胡牌牌张数**（Σ剩余张数）
        #   · 未听牌（向听 >0）→ 保持原进张逻辑（improving_draws）
        if s <= 0 and w:
            _eff_draws = dict(w)
            _eff_total = _win_total
        else:
            _eff_draws = u
            _eff_total = sum(u.values())
        cands.append({"kind": k, "name": kind_name(k), "n": v,
                      "shanten": s, "wins": w, "win_total": _win_total,
                      "draws": _eff_draws, "draw_total": _eff_total,
                      "raw_draws": u, "raw_draw_total": sum(u.values()),
                      "seen": _seen_eff.get(k, 0), "suits": sorted(have)})
    # 排序：向听优先 -> **可胡张数** -> 有效进张数 -> 进张张数
    #       -> 安全性(场上已见)
    #
    # **可胡张数**（用户 11-20）：多张牌打出后都能下叫（向听 0）时，
    # 打出"仍可胡的牌张数"最多的那张——保留最多胡牌机会。
    # 例：1筒/4筒/7筒 都能下叫：
    #   打 1筒 → 仍可胡 2筒1张+5筒3张+8筒2张 = 6 张
    #   打 4筒/7筒 → 只剩 2筒1张
    # → 打 1筒。
    #
    # 实现：已听牌候选（shanten<=0 且 wins 非空）之间按 win_total
    # 降序；未听牌候选保持原顺序（向听 -> 进张 -> 安全性）。
    def _sort_key(d):
        _is_tenpai = 1 if (d["shanten"] <= 0 and d.get("wins")) else 0
        if _is_tenpai:
            # 已听牌：可胡张数降序优先
            return (d["shanten"], -d["win_total"], -len(d["draws"]),
                    -d["draw_total"], -d["seen"])
        # 未听牌：保持原逻辑
        return (d["shanten"], 0, -len(d["draws"]), -d["draw_total"],
                -d["seen"])

    cands.sort(key=_sort_key)
    return cands[:top_n], cands
