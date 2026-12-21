# -*- coding: utf-8 -*-
"""幺地人：游戏中操作决策（用户 11-20 策略）。

## 用户策略原文

1. 出牌：先打散牌；无散牌打值最小的
2. 胡：有胡必胡
3. 吐/杀：出现就点（必操作）；碰：碰后不破坏卯/坨才碰
4. 吃：吃了不导致坨卯低于七卯33/34；番牌未绝张时尽量不吃（避免
   浪费番牌组成吃卯）；优先能下叫的吃法
5. 优先级：胡 > 吐 > 杀 > 碰 > 吃 > 过
   （吐/杀/碰不互斥出现；胡可与任何同现；
    同一玩家最多同时出现 胡、碰、吃、过）

## 补充规则

补充1：操作 = 把理论卯变实际卯
    2张猫猫（理论碰卯）→ 再来1张猫猫 → 实际碰卯(8坨，进碰牌区)
    或吃 人牌/平八/三五 组成吃卯
补充2：3张相同 = 理论杀卯；点【杀】后才变实际杀卯（坨数按杀算）
补充3：下叫 = 6 实际卯 + 1 理论卯（实际卯=碰牌区+手牌实际化部分）
补充4：2丁丁+1斧头，坨数够时优先当吃卯（为下叫），不当 1理论碰卯+1单
"""
from typing import Dict, List, Tuple, Optional

from robot.stats import ydr_cards as C
from robot.stats import ydr_analyzer as A
import logging as _logging
_logger = _logging.getLogger(__name__)

# 操作优先级（值越小越先处理）
_OP_PRIORITY = {"hu": 0, "tu": 1, "sha": 2, "pong": 3, "chi": 4, "guo": 9}


# **最后决策的吃组合**（用户 11-20）：pick_operation 选中 chi 时
# 记录想要的组合（2 张手牌 tex），供 chowview 匹配选择
LAST_CHOW_PAIR: Optional[List[int]] = None


def pick_operation(buttons: dict, hand: List, is_zhuang: bool,
                   meldzone: Optional[List] = None,
                   fan_exhausted: Optional[dict] = None,
                   eaten: Optional[str] = None,
                   meld_groups: Optional[List] = None) -> Tuple[str, str]:
    """决定当前该点哪个操作按钮。

    Args:
        buttons: ydr_operate_buttons() 的结果 {name: (x,y)|None}
        hand: 本机手牌 tex 列表
        is_zhuang: 是否庄家
        meldzone: 碰牌区 tex 列表（实际化的卯）

    Returns: (action, reason)
        action ∈ hu/tu/sha/pong/chi/guo/none
    """
    # 没有任何按钮 → 不动作
    present = {k: v for k, v in buttons.items() if v is not None}
    if not present:
        return "none", "无操作按钮"

    # ---------- 1) 胡：有胡必胡 ----------
    if "hu" in present:
        return "hu", "有胡必胡"

    # ---------- 2) 吐：必操作 ----------
    if "tu" in present:
        return "tu", "吐必操作"

    # ---------- 3) 杀：必操作（理论杀卯→实际杀卯）----------
    if "sha" in present:
        return "sha", "杀必操作（理论杀卯→实际杀卯）"

    # ---------- 4) 碰：碰后仍达标才碰 ----------
    if "pong" in present:
        ok, why = _pong_ok(hand, is_zhuang, meldzone, meld_groups)
        if ok:
            return "pong", "碰后仍达标（%s）" % why
        return "guo", "碰后不达标，不碰（%s）" % why

    # ---------- 5) 吃：达标 + 番牌保护 + 下叫优先 ----------
    if "chi" in present:
        global LAST_CHOW_PAIR
        ok, why, pair = _chi_ok_ex(hand, is_zhuang, meldzone,
                                   fan_exhausted, eaten, meld_groups)
        if ok:
            LAST_CHOW_PAIR = pair
            return "chi", "吃后仍达标（%s）" % why
        LAST_CHOW_PAIR = None
        return "guo", "不宜吃（%s）" % why

    # ---------- 6) 只有【过】 ----------
    if "guo" in present:
        return "guo", "无可操作的按钮，点过"

    return "none", "未知按钮组合: %s" % list(present.keys())


# ------------------------------------------------------------------

def _meld_tuo_mao(meldzone: Optional[List],
                  groups: Optional[List] = None) -> Tuple[int, int]:
    """碰牌区既成实际卯的坨数/卯数（用户 11-20）。

    **groups 参数**（用户 12-09）：`ydr_meld_groups()` 的分组结果
    （每项含 cards/type/tuo/mao）。传入时**直接用分组自带的 tuo**——
    能正确区分"碰"(3张 4/8坨) 与"杀"(3张 6/12坨)，不再按张数猜。
    不传时退回原有按张数推算（向后兼容）。
    """
    if not meldzone:
        return 0, 0
    # **优先用分组信息**（用户 12-09）：type 已区分碰/杀/吐火/吃
    if groups:
        try:
            _tuo = sum(int(g.get("tuo") or 0) for g in groups)
            _mao = sum(int(g.get("mao") or 1) for g in groups)
            if _mao > 0:
                return _tuo, _mao
        except Exception:
            pass
    vals = []
    for t in meldzone:
        digits = "".join(ch for ch in str(t) if ch.isdigit())
        vals.append(int(digits) if digits else 0)

    total_tuo = 0
    total_mao = 0
    i = 0
    n = len(vals)
    while i < n:
        t = vals[i]
        j = i
        while j < n and vals[j] == t:
            j += 1
        run = j - i
        if run in (3, 4, 5):
            base = {3: (4, 8), 4: (6, 12), 5: (8, 16)}[run]
            total_tuo += base[1] if C.is_red(t) else base[0]
            total_mao += 1
            i = j
            continue
        if i + 2 < n:
            grp = vals[i:i + 3]
            # 吃卯 = AA + B：两张同牌 A + 一张 B，A值+B值=14
            ok_chow = False
            # **用牌值（card_value）判断，不是 tex 编号**：
            #   tex=2(丁丁) 值3；tex=20(斧头) 值11 → 3+11=14 ✓
            if grp[0] == grp[1] and grp[1] != grp[2]:
                a, b = grp[0], grp[2]
                ok_chow = (C.card_value(a) + C.card_value(b) == 14)
            elif grp[1] == grp[2] and grp[0] != grp[1]:
                a, b = grp[1], grp[0]
                ok_chow = (C.card_value(a) + C.card_value(b) == 14)
            elif grp[0] == grp[2] and grp[0] != grp[1]:
                a, b = grp[0], grp[1]
                ok_chow = (C.card_value(a) + C.card_value(b) == 14)
            if ok_chow:
                # **吃卯坨数 = 红牌个数**（用户 11-20 修正）：
                # 碰牌区已成型的吃卯，坨 = 组内红牌张数
                # 例：斧头(黑)+丁丁(红)×2 → 红2张 → 2坨
                reds = sum(1 for x in grp if C.is_red(x))
                total_tuo += reds
                total_mao += 1
                i += 3
                continue
        i += 1
    return total_tuo, total_mao


def _need_tuo(is_zhuang: bool) -> int:
    return 34 if is_zhuang else 33


def _pong_ok(hand: List, is_zhuang: bool,
             meldzone: Optional[List],
             meld_groups: Optional[List] = None) -> Tuple[bool, str]:
    """碰后是否仍达标（卯≥7 且 坨≥33/34）。

    碰 = 把手中的一个理论碰卯（2张相同）变成实际碰卯。
    对手牌整体的影响：少 2 张（进碰牌区），卯/坨重算。

    简化判定：用"碰掉某组 2 张相同"后的手牌重算 analyze，
    要求 still 卯≥7 且 坨≥need。
    """
    from robot.stats import ydr_analyzer as _A
    tex = C.hand_to_tex(hand)
    cnt = C.counts_of(tex)
    need = _need_tuo(is_zhuang)
    meld_tuo, meld_mao = _meld_tuo_mao(meldzone, meld_groups)
    # **诊断**（用户 12-09）：groups 是否收到、算出多少坨
    try:
        _logger.info("[碰诊断] 碰牌区 groups=%d组 %s => %d卯%d坨",
                     len(meld_groups or []),
                     [(g.get("type"), g.get("tuo")) for g in (meld_groups or [])],
                     meld_mao, meld_tuo)
    except Exception:
        pass

    best = None
    for t, n in cnt.items():
        if n >= 2:
            # 防御：无效 tex（card_value=0）跳过，不参与碰判定
            if C.card_value(t) <= 0:
                continue
            # 模拟碰掉 2 张 t（新碰卯坨：红8/黑4）
            remain = list(tex)
            removed = 0
            for i in range(len(remain) - 1, -1, -1):
                if remain[i] == t and removed < 2:
                    remain.pop(i)
                    removed += 1
            # **mode="play"**（用户 11-20）：起牌判定(qi)与游戏中(play)
            # 的拆解方式不同——碰后达标必须按游戏中口径算。
            s = _A.analyze([str(x) for x in remain], is_zhuang=is_zhuang,
                           mode="play")
            # **口径 B**（用户 11-20）：理论坨 = 碰牌区既成坨
            #   + 手牌最优 (7 - 碰牌区卯数) 个卯的坨
            #   碰后碰牌区多 1 卯（新碰卯）→ 额度相应减 1
            _room = max(0, 7 - (meld_mao + 1))
            _new_pong_tuo = 8 if C.is_red(t) else 4
            total_tuo = (meld_tuo + _new_pong_tuo
                         + _theo_top_tuo(s.get("melds"), _room))
            total_mao = meld_mao + 1 + int(s["mao"])
            _split_used = False
            # **卯数不足 → 拆番牌对子（最终手段）**（用户 12-09）：
            #   仅当正常拆解卯不足时，才尝试拆番牌（1理论碰卯→最多2吃卯）。
            if total_mao < 7:
                try:
                    _s2 = _A.analyze([str(x) for x in remain],
                                     is_zhuang=is_zhuang, mode="play",
                                     allow_fan_split=True)
                    _mao2 = meld_mao + 1 + int(_s2["mao"])
                    _tuo2 = (meld_tuo + _new_pong_tuo
                             + _theo_top_tuo(_s2.get("melds"), _room))
                    if _mao2 > total_mao:
                        s, total_mao, total_tuo = _s2, _mao2, _tuo2
                        _split_used = True
                except Exception:
                    pass
            ok = (total_mao >= 7 and total_tuo >= need)
            desc = "碰%s后 总卯%d/7 总坨%d/%d（碰牌区%d坨%d卯%s）" % (
                C.card_name(t), total_mao, total_tuo, need,
                meld_tuo, meld_mao,
                "，拆番牌" if _split_used else "")
            # **诊断**（用户 12-09）：每次候选都记录明细，定位碰不达标原因
            try:
                _logger.info("[碰诊断] 候选 %s: 卯%d/7 坨%d/%d%s => %s",
                             C.card_name(t), total_mao, total_tuo, need,
                             "（拆番牌）" if _split_used else "",
                             "可碰" if ok else "不达标")
            except Exception:
                pass
            if ok:
                if best is None:
                    best = (True, desc)
    if best:
        return best
    return False, "任何 2 张组碰后都无法保持 卯≥7 坨≥%d" % need


def _chi_ok(hand: List, is_zhuang: bool,
            meldzone: Optional[List],
            fan_exhausted: Optional[dict] = None,
            eaten: Optional[str] = None,
            meld_groups: Optional[List] = None) -> Tuple[bool, str]:
    ok, why, _ = _chi_ok_ex(hand, is_zhuang, meldzone, fan_exhausted,
                            eaten, meld_groups)
    return ok, why


def _theo_top_tuo(melds, room: int) -> int:
    """手牌理论拆解中坨最高的 room 个卯的坨和（口径 B）。"""
    _t = sorted((int(m.tuo) for m in (melds or [])), reverse=True)
    return sum(_t[:room]) if room > 0 else 0


def _chi_ok_ex(hand: List, is_zhuang: bool,
               meldzone: Optional[List],
               fan_exhausted: Optional[dict] = None,
               eaten: Optional[str] = None,
               meld_groups: Optional[List] = None
               ) -> Tuple[bool, str, Optional[List[int]]]:
    """吃判定（用户 11-20 终版规则）。

    手中 AA（2 张相同），来 B：
      A 是番牌（幺四/地牌/人牌）→ 不吃
      A 非番牌：
        · 手中无 B/C（无值和14 配牌）→ 若吃后有利于下叫 → 吃
        · 手中有 B/C → 不吃（留着配对手牌等来牌）
    手中 A+B（理论吃卯），来 A 或 B → 补全成型 → 吃
    AAA（eaten 与手中 2 张同牌且 A 是番牌）→ 不吃（走碰逻辑）
    """
    from robot.stats import ydr_analyzer as _A
    if not hand:
        return False, "无手牌", None
    tex = C.hand_to_tex(hand)
    cnt = C.counts_of(tex)
    need = _need_tuo(is_zhuang)
    _mt, _mm = _meld_tuo_mao(meldzone, meld_groups)
    if eaten is None:
        return False, "未提供被吃牌", None
    _ev = C.card_value(eaten)
    if _ev <= 0:
        return False, "被吃牌 tex 无效", None
    _e = int(eaten)

    # **诊断**（用户 12-08）：记录吃牌决策输入，定位"吃2四六→理论坨卯不足→包子"
    try:
        _hand_names = "+".join(C.card_name(t) for t in tex)
        _meld_names = "+".join(C.card_name(t) for t in (meldzone or [])) or "无"
        _logger.info(
            "[吃牌诊断] 输入 手牌(%d)=%s | 来牌=%s | %s | 碰牌区=%s | 门槛=%d坨7卯",
            len(tex), _hand_names, C.card_name(_e),
            "庄" if is_zhuang else "闲", _meld_names, need)
    except Exception:
        pass

    # 手中理论碰卯（2 张相同）
    pong2s = {t for t, n in cnt.items() if n >= 2}
    # 手中理论吃卯对（值和14 各 1 张）
    pair_ab = set()
    ts_all = sorted(cnt.keys())
    for i in range(len(ts_all)):
        for j in range(i + 1, len(ts_all)):
            if cnt[ts_all[i]] >= 1 and cnt[ts_all[j]] >= 1 and \
                    C.card_value(ts_all[i]) + C.card_value(ts_all[j]) == 14:
                pair_ab.add((ts_all[i], ts_all[j]))

    # 枚举吃法：3 张 = 手中 2 张 + eaten
    from collections import Counter as _CC
    results = []
    # **7 点 ABC 特吃**（用户 12-09）：7点牌有3种(高脚16/二五25/三四34)，
    # 手中已有另外2张不同的7点牌时，来任何第三张7点牌都可以吃。
    # 三张不同7点牌 = 1吃卯，坨 = 红牌数（高脚红/二五黑/三四红 = 2坨）。
    _7P = (10, 11, 12)
    if _e in _7P:
        _others = [t for t in _7P if t != _e and cnt.get(t, 0) >= 1]
        if len(_others) == 2:
            _combo7 = [_e] + _others
            _tuo7 = sum(1 for x in _combo7 if C.is_red(x))
            _remain7 = list(tex)
            for _t7 in _others:
                try:
                    _remain7.remove(_t7)
                except ValueError:
                    pass
            _s7 = _A.analyze([str(x) for x in _remain7],
                             is_zhuang=is_zhuang, mode="play")
            _room7 = max(0, 7 - (_mm + 1))
            _tot_tuo7 = (_mt + _tuo7
                         + _theo_top_tuo(_s7.get("melds"), _room7))
            _tot_mao7 = _mm + 1 + int(_s7["mao"])
            _ok7 = (_tot_mao7 >= 7 and _tot_tuo7 >= need)
            _n7 = "+".join(C.card_name(x) for x in _combo7)
            _desc7 = ("7点ABC特吃（" + _n7 + "）吃后 总卯"
                      + str(_tot_mao7) + "/7 总坨" + str(_tot_tuo7)
                      + "/" + str(need))
            results.append((bool(_ok7), _desc7, _combo7))
    # **红牌 pair 优先枚举**（用户 11-20）：值相同时红牌吃卯坨更高
    # （黑九9/红九9 都配拐子5，红九组合 3坨 > 黑九组合 1坨）
    items = sorted(cnt.items(),
                   key=lambda kv: (0 if C.is_red(kv[0]) else 1, -kv[0]))
    for i in range(len(items)):
        t1, n1 = items[i]
        for j in range(len(items)):
            t2, n2 = items[j]
            u1 = 2 if (t1 == t2) else 1
            if t1 == t2 and n1 < 2:
                continue
            u2 = 0 if (t1 == t2) else 1
            if t1 != t2 and n2 < 1:
                continue
            u3 = 3 - u1 - u2
            if u3 != 1:
                continue
            combo = ([t1] * u1) + ([t2] * u2 if t1 != t2 else []) + [_e]
            if len(combo) != 3:
                continue
            # 吃卯合法性：AA+B（某对 + 单张，值和14）
            cc = _CC(combo)
            ok_chow = False
            for av, an in cc.items():
                if an == 2:
                    bv = C.card_value(av)
                    for o in cc:
                        if o != av and C.card_value(o) + bv == 14:
                            ok_chow = True
            if not ok_chow:
                continue
            combo_key = tuple(sorted(combo))
            # === 规则分支 ===
            # AAA 型（eaten == t1 == t2）：这是碰，不走吃
            if t1 == t2 and t1 == _e:
                results.append((False,
                    "AAA 型 → 碰逻辑（%s）" % C.card_name(t1), combo))
                continue
            # 结构分析：AA 是谁（2 张同牌来自手）
            if t1 == t2:
                _aa = t1
                _b = _e if _e != t1 else t2
                # 组合 = AA(手) + B(吃来)？不对——u1=2 全来自手，
                # u3=1 是 eaten=B ✓
                _aa_from_hand = cnt.get(_aa, 0) >= 2
            else:
                # t1 与 t2 异牌 + eaten：AA = eaten 与其一同一牌？
                if t1 == _e:
                    _aa = _e
                    _b = t2
                elif t2 == _e:
                    _aa = t2
                    _b = t1
                else:
                    results.append((False, "结构异常", combo))
                    continue
                _aa_from_hand = cnt.get(_aa, 0) >= 1
            _aa_is_fan = _aa in C.YDR_CARDS
            _new_tuo = sum(1 for x in combo if C.is_red(x))

            # ---- 规则分支（用户 11-20 终版）----
            # **核心判定：手中结构**
            #   手中 AA（纯对子，2 张同牌）→ 来 B 是"拆碰卯"：
            #     A 番牌 → 不吃；A 非番牌且手中无 B/C 且吃后下叫 → 吃
            #   手中 A+B（吃卯对，含 eaten 同牌的 1 张）→ 来 A/B 是
            #     "补全成型吃卯" → 吃（无损失，推进下叫）
            # 判定：手中是否持有"AA 的另一半"（eaten 同牌 ≥1 张）
            # 或"AB 对的另一张"（另一张在手）。
            # 吃法组合里来自手牌的牌 = t1×u1 + t2×u2
            _from_hand = ([t1] * u1) + ([t2] * u2 if t1 != t2 else [])
            _fc = _CC(_from_hand)
            # 手中是否已有该组合的"同伴"（除 eaten 外凑齐 AA+B）？
            # 组合需要：aa×2 + b×1；来自手 = aa×(2-u3中aa数) ...
            # 简化：组合 3 张里来自手的 2 张 = {t1(×u1), t2(×u2)}
            # 该组合是否"补全成型"：手中已有组合所需的手牌部分
            _need_from_hand = _CC(_from_hand)
            _complete_pair_in_hand = all(
                cnt.get(k, 0) >= v for k, v in _need_from_hand.items())
            # **理论卯占用核算**（用户 11-20 板凳案例）：
            # 组合的手牌部分若占用理论卯成员（free 不足，会拆散
            # 在手理论吃卯对/理论碰卯），核算净收益：
            _s0 = _A.analyze([str(x) for x in tex],
                             is_zhuang=is_zhuang, mode="play")
            _melds0 = _s0.get("melds") or []
            #   新吃卯坨 >= 被拆理论卯坨 → 可用；否则组合不可用。
            # 案例：板凳(散牌) 来配，组合"板凳×2+四六"的手牌部分
            # = 板凳+四六；四六 free=0（被理论卯 四六+和牌(2坨) 占用）
            # → 被拆 2坨 > 收益 1坨 → 不吃。
            _occ0 = {}
            for m0 in _melds0:
                for t0 in m0.cards:
                    _occ0[t0] = _occ0.get(t0, 0) + 1
            _free0 = {k: v - _occ0.get(k, 0) for k, v in cnt.items()}
            _broken_tuo = 0
            _occupy_theo = False
            for k, v in _need_from_hand.items():
                if _free0.get(k, 0) < v:
                    # 需要占用卯成员 → 找它所在的理论卯坨
                    _occupy_theo = True
                    for m0 in _melds0:
                        if k in m0.cards and m0.kind in ("pong2", "chow") \
                                and len(m0.cards) == 2:
                            _broken_tuo = max(_broken_tuo, int(m0.tuo))
            if _occupy_theo and _new_tuo < _broken_tuo:
                results.append((False,
                    "组合占用理论卯成员（拆%d坨理论卯）而收益仅%d坨"
                    " → 不吃" % (_broken_tuo, _new_tuo), combo))
                continue
            # 组合的"理论吃卯对"判定：手中 2 张（异牌）值和14
            # （如 1人牌+1猫猫）→ 来牌补全 → 吃
            _is_ab_pair_supply = (len(_fc) == 2 and
                                  sum(_fc.values()) == 2 and
                                  C.card_value(t1) + C.card_value(t2) == 14
                                  if t1 != t2 else False)
            # 组合的"拆碰卯"判定：手中 2 张同牌（纯对子）
            _is_pong_break = (len(_fc) == 1 and sum(_fc.values()) == 2)
            if _is_pong_break:
                _aa = t1
                _aa_is_fan = _aa in C.YDR_CARDS
                _new_tuo = sum(1 for x in combo if C.is_red(x))
                if _aa_is_fan:
                    results.append((False,
                        "拆理论碰卯（%s 番牌8坨 > 吃卯%d坨）→ 不吃"
                        % (C.card_name(_aa), _new_tuo), combo))
                    continue
                # A 非番牌：手中是否有 B/C？
                has_bc = any(u != _aa and C.card_value(u) + _ev == 14
                             for u in cnt)
                if has_bc:
                    results.append((False,
                        "手中已有 B/C（有实际吃卯）→ 不吃", combo))
                    continue
                # 无 B/C：吃后有利于下叫 → 吃
                remain = list(tex)
                for k, v in _need_from_hand.items():
                    for _ in range(v):
                        remain.remove(k)
                s2 = _A.analyze([str(x) for x in remain],
                                is_zhuang=is_zhuang, mode="play")
                # **剩余卯数额度**（用户 12-08 修正）：7 卯 - 碰牌区卯数，
                # 与 _pong_ok 口径一致。原来误用 need(33/34 坨数) - _mm，
                # 单位错误导致 _theo_top_tuo 取卯数过多、坨卯核算失真。
                _room = max(0, 7 - _mm)
                total_tuo = (_mt + _new_tuo
                             + _theo_top_tuo(s2.get("melds"), _room))
                total_mao = _mm + 1 + int(s2["mao"])
                if total_mao < 7 or total_tuo < need:
                    results.append((False,
                        "吃后总卯%d/7 总坨%d/%d 不达标"
                        % (total_mao, total_tuo, need), combo))
                    continue
                xj, w_xj = _xiajiao_after_discard(remain, is_zhuang,
                                                  list(meldzone or []) + combo)
                if xj:
                    results.append((True,
                        "吃%s → %s ✓"
                        % ("+".join(C.card_name(x) for x in combo),
                           w_xj), combo))
                    continue
                results.append((False,
                    "吃%s（吃后不下叫 → 不吃）"
                    % "+".join(C.card_name(x) for x in combo), combo))
                continue
            elif _is_ab_pair_supply:
                # **手中已齐套检查**（用户 11-20 场景C）：
                # 组合 3 张若**全部已在手中齐套**（手里已有同样的
                # 成型吃卯，如 1三四+2高脚）→ 来牌补全是无增益 → 不吃。
                # 判定：组合里非 eaten 的手牌张数需求，
                # 手中持有数 **大于** 需求数（即手里还有多余的同牌
                # 构成第二套）→ 说明手里已齐套。
                # **拆散成型卯检查**（用户 11-20 场景C）：
                # 组合的非 eaten 手牌部分（2 张）若属于手中某个
                # **成型吃卯（AA+B 三张全在手）** → 吃了拆散它
                # → 无增益 → 不吃。
                # 例：手 1三四+2高脚（成型卯=三四+高脚×2），
                #     来三四 → 组合用掉 三四+高脚 → 拆散成型卯。
                _formed_sets = []
                for av_, an_ in cnt.items():
                    if an_ >= 2:
                        bv_ = C.card_value(av_)
                        for ov_ in cnt:
                            if ov_ != av_ and cnt.get(ov_, 0) >= 1 and \
                                    C.card_value(ov_) + bv_ == 14:
                                _formed_sets.append({av_: 2, ov_: 1})
                _breaks = False
                for fs_ in _formed_sets:
                    if all(k in fs_ for k in _need_from_hand):
                        _breaks = True
                        break
                if _breaks:
                    results.append((False,
                        "吃法拆散手中成型吃卯 → 无增益 → 不吃", combo))
                    continue
                # 手中 AB 对（1张+1张 值和14）→ 来牌补全成型
                # **颜色细分**（用户 11-20）：
                #   AB 均红 → 直接吃（坨高，值得补全）
                #   AB 一黑一红（1坨）/ 均黑（0坨）→ 仅当这套吃卯是
                #     "7卯33/34坨 中的必要 1 卯（实际卯）"才吃：
                #     即不吃这套卯就凑不满门槛 → 吃；
                #     有富余（不吃也达标）→ 不吃（0/1坨占 slot 无增益）
                remain = list(tex)
                for k, v in _need_from_hand.items():
                    for _ in range(v):
                        remain.remove(k)
                s2 = _A.analyze([str(x) for x in remain],
                                is_zhuang=is_zhuang, mode="play")
                # **剩余卯数额度**（用户 12-08 修正）：7 卯 - 碰牌区卯数，
                # 与 _pong_ok 口径一致。原来误用 need(33/34 坨数) - _mm，
                # 单位错误导致 _theo_top_tuo 取卯数过多、坨卯核算失真。
                _room = max(0, 7 - _mm)
                total_tuo = (_mt + _new_tuo
                             + _theo_top_tuo(s2.get("melds"), _room))
                total_mao = _mm + 1 + int(s2["mao"])
                if total_mao < 7 or total_tuo < need:
                    results.append((False,
                        "吃后总卯%d/7 总坨%d/%d 不达标"
                        % (total_mao, total_tuo, need), combo))
                    continue
                # **AB补全 = 理论卯实际化 → 必吃**（用户 11-20 终版）：
                # 这套吃卯是"理论 7卯33/34坨 拆解中本来就有的理论卯"
                # （AB 对在手），吃牌不会导致理论坨卯变化——
                # 只是把理论卯实际化 → 实际卯+1 → **5 下叫牌走**。
                # 不论颜色（双红/黑红/双黑）都吃。
                # （实战案例：来板凳22，吃板凳+梅子 0坨——它是理论
                #   拆解里的 1 卯，吃后实际化推进下叫 → 吃。）
                # **补全完整吃卯 = 理论 7 卯中的 1 卯 → 必吃**
                # （用户 11-20 澄清）：
                #   · 手中 AA（对子）+ 来 B   → 成型 AA+B 完整吃卯
                #   · 手中 AB（两张单张）+ 来 A/B → 补全完整吃卯
                # 吃进来即完成一个实际卯（理论卯实际化）→ 下叫推进。
                # **不要求整手牌零散牌**（那是更强的条件）。
                results.append((True,
                    "补全理论吃卯（%s+%s）吃%s → 成型 %d坨"
                    "（理论7卯中的1卯，实际化 → 必吃）"
                    % (C.card_name(t1), C.card_name(t2),
                       C.card_name(_e), _new_tuo), combo))
                continue
            else:
                # 结构不属于上述两类（如手中只有 1 张参与且无对）
                # 按吃后下叫/达标兜底
                remain = list(tex)
                for k, v in _need_from_hand.items():
                    for _ in range(v):
                        remain.remove(k)
                s2 = _A.analyze([str(x) for x in remain],
                                is_zhuang=is_zhuang, mode="play")
                # **剩余卯数额度**（用户 12-08 修正）：7 卯 - 碰牌区卯数，
                # 与 _pong_ok 口径一致。原来误用 need(33/34 坨数) - _mm，
                # 单位错误导致 _theo_top_tuo 取卯数过多、坨卯核算失真。
                _room = max(0, 7 - _mm)
                total_tuo = (_mt + _new_tuo
                             + _theo_top_tuo(s2.get("melds"), _room))
                total_mao = _mm + 1 + int(s2["mao"])
                if total_mao < 7 or total_tuo < need:
                    results.append((False,
                        "吃后总卯%d/7 总坨%d/%d 不达标"
                        % (total_mao, total_tuo, need), combo))
                    continue
                xj, w_xj = _xiajiao_after_discard(remain, is_zhuang,
                                                  list(meldzone or []) + combo)
                if xj:
                    results.append((True,
                        "吃%s → %s ✓"
                        % ("+".join(C.card_name(x) for x in combo),
                           w_xj), combo))
                    continue
                results.append((False,
                    "吃%s（吃后不下叫 → 不吃）"
                    % "+".join(C.card_name(x) for x in combo), combo))
                continue

    if not results:
        return False, "手中无含被吃牌的吃卯组合", None
    # 按组合聚合：同组合只要有保护/不达标记录 → 不可用
    _vd = {}
    for okr_i, why_i, combo_i in results:
        key = tuple(sorted(combo_i))
        if okr_i:
            _vd.setdefault(key, (True, why_i, combo_i))
        else:
            prev = _vd.get(key)
            if prev and prev[0]:
                _vd[key] = (False, why_i, combo_i)
            elif key not in _vd:
                _vd[key] = (False, why_i, combo_i)
    # **手牌部分精确计算**（用户 11-20）：combo(3张) - eaten(1张)
    # 用 Counter 差集（正确处理同牌，如 AA=板凳×2 中 1 手 1 来）
    from collections import Counter as _CCr
    _ok_items = [(w, p) for (v, w, p) in _vd.values() if v]
    # **诊断**（用户 12-08）：记录所有候选组合的判定，定位吃2四六→坨卯不足
    try:
        for _v, _w, _c in _vd.values():
            _cn = "+".join(C.card_name(x) for x in _c)
            _logger.info("[吃牌诊断]   候选 %s => %s | %s",
                         _cn, "可吃" if _v else "不吃", _w)
        _logger.info("[吃牌诊断] 最终判定: %s",
                     ("吃 " + "+".join(C.card_name(x) for x in _ok_items[0][1]))
                     if _ok_items else "不吃（全部候选被拒）")
    except Exception:
        pass
    if _ok_items:
        _why, _combo = _ok_items[0]
        _cc = _CCr(_combo)
        if eaten is not None:
            _cc[int(eaten)] -= 1
            if _cc[int(eaten)] <= 0:
                del _cc[int(eaten)]
        _pair = sorted(_cc.elements())
        return True, _why, _pair
    # 全部不可用：给出代表性原因
    return False, (next(iter(_vd.values()))[1]
                   if _vd else "无吃法"), None



def _xiajiao_after_discard(remain_tex, is_zhuang: bool,
                           meldzone: Optional[List]) -> Tuple[bool, str]:
    """吃后打一张（符合出牌条件）再判下叫（用户 11-20）。

    出牌条件：非软杀/软吐成员（n>=3 不可打）。
    任一候选打后 check_xiajiao 为 True → (True, 说明)。
    """
    cnt = C.counts_of(remain_tex)
    best_desc = ""
    for t in sorted(set(remain_tex)):
        if cnt.get(t, 0) >= 3:
            continue          # 软杀/软吐成员不可打
        after = [x for x in remain_tex if x != t]
        if not after:
            continue
        xj, w = check_xiajiao([str(x) for x in after], is_zhuang,
                              meldzone)
        if xj:
            return True, "吃后打%s → %s" % (C.card_name(t), w)
        if not best_desc:
            best_desc = "打%s %s" % (C.card_name(t), w[:30])
    return False, best_desc or "无可打候选"


def _plan_xiajiao_actual(cnt: Dict[int, int]) -> List:
    """下叫专用拆解（用户 12-10）：尽量多凑**实际吃卯**（AA+B）。

    下叫 = 6 实际卯 + 1 理论卯。普通 analyze 会因"拆碰卯保护"
    保留对子作理论碰卯，导致凑不出 6 实际卯。

    规则：
      · 对子 A(2张) + 单张 B，值和14 → 1 实际吃卯（坨 = 3张红牌数）
      · 单张 B 可以来自散牌，也可以来自**另一个对子拆出的 1 张**
      · 拆出的对子剩余 1 张回散牌池

    Returns: 拆解出的 Meld 列表（实际吃卯在前）
    """
    from robot.stats import ydr_analyzer as _A
    chows = []
    pool = []
    pairs = []
    for t in sorted(cnt):
        n = cnt[t]
        if n >= 3:
            continue                      # 软杀/软吐不可拆
        elif n == 2:
            pairs.append(t)
        else:
            pool.append(t)

    used = set()
    # ① 对子 + 散牌单张
    for a in list(pairs):
        if a in used:
            continue
        best_b = None
        best_tuo = -1
        for b in pool:
            if b in used or not C.can_chow(a, b):
                continue
            _ct = _A._chow_full_of(a, a, b).tuo
            if _ct > best_tuo:
                best_tuo = _ct
                best_b = b
        if best_b is not None:
            chows.append(_A._chow_full_of(a, a, best_b))
            used.add(a)
            used.add(best_b)
    # ② 对子 + 另一个对子拆出的 1 张
    for i, a in enumerate(pairs):
        if a in used:
            continue
        for j, b in enumerate(pairs):
            if i == j or b in used or a in used:
                continue
            if not C.can_chow(a, b):
                continue
            chows.append(_A._chow_full_of(a, a, b))
            used.add(a)
            used.add(b)
            break
    # ③ 剩余对子 = 理论碰卯
    groups = []
    for t in pairs:
        if t in used:
            continue
        groups.append(_A._group_of(t, 2))
    # ④ 剩余散牌（含从对子拆出的剩余张）
    rest = [x for x in pool if x not in used]
    for t in pairs:
        if t in used:
            rest.append(t)      # 拆出 1 张后剩的 1 张
    return chows + groups, rest


def _xiajiao_eval(melds, cnt, mm, mt, need_tuo):
    """按给定的拆解评估下叫（用户 12-10）。

    下叫 = **6 实际卯 + 1 理论卯**（碰牌区实际卯 + 手中实际卯 = 6），
    且理论卯 ≥ 1、散牌 ≤ 1、坨数 ≥ 门槛。

    Returns: (是否下叫, 说明, 实际卯, 理论卯, 坨, 散牌列表)
    """
    # 实际卯：手中 n>=3 的组（软杀/软吐/硬吐）各 1 卯
    _actual_hand = sum(1 for n in cnt.values() if n >= 3)
    actual = mm + _actual_hand
    # 理论卯：拆解中非实际化的卯（pong2=碰卯对、chow=吃卯对）
    theo = sum(1 for m in melds if m.kind in ("pong2", "chow"))
    # 实际吃卯（chow 3张）也算 1 实际卯
    _actual_chow = sum(1 for m in melds
                        if m.kind == "chow" and len(m.cards) == 3)
    actual += _actual_chow
    # 散牌（空闲口径）
    _occ = {}
    for m in melds:
        for t in m.cards:
            _occ[t] = _occ.get(t, 0) + 1
    _free = {k: v - _occ.get(k, 0) for k, v in cnt.items()}
    _loose = [k for k, v in _free.items() if v >= 1]
    # 坨（口径 B）：碰牌区既成 + 手牌最优 (7-碰牌区卯) 个卯
    _room = max(0, 7 - mm)
    _tuo = mt + _theo_top_tuo(melds, _room)
    _ok = (actual == 6 and theo >= 1 and len(_loose) <= 1
           and _tuo >= need_tuo)
    _desc = ("实际%d卯+理论%d卯，坨%d/%d%s"
             % (actual, theo, _tuo, need_tuo,
                "（含散牌%s，打掉即下叫）"
                % C.card_name(_loose[0]) if _loose else ""))
    return _ok, _desc, actual, theo, _tuo, _loose


def check_xiajiao(hand: List, is_zhuang: bool,
                  meldzone: Optional[List] = None) -> Tuple[bool, str]:
    """下叫判定（用户 12-10）。

    **下叫 = 6 实际卯 + 1 理论卯**：
      · 实际卯：碰牌区既成卯 + 手中软杀/软吐(3张以上) + 手中实际吃卯
      · 理论卯：碰卯(2张相同) 或 吃卯对(值和14 各1张)——等来牌实际化
      · 散牌 ≤ 1 张（出牌动作本身打掉它）
      · 坨数 ≥ 33（闲）/34（庄）

    **拆对子只在可下叫时允许**（用户 12-10）：标准拆解（analyze）
    不能下叫时，才尝试"为下叫拆对子"的拆解（AA+B 实际吃卯）；
    拆解仍按标准优先级（坨高优先）。
    """
    from robot.stats import ydr_analyzer as _A
    tex = C.hand_to_tex(hand)
    cnt = C.counts_of(tex)
    _mt, _mm = _meld_tuo_mao(meldzone)
    need_tuo = 34 if is_zhuang else 33

    # ---------- ① 标准拆解优先（用户 12-10）----------
    s = _A.analyze([str(x) for x in tex], is_zhuang=is_zhuang,
                   mode="play")
    melds = s.get("melds") or []
    _ok, _desc, _act, _theo, _tuo, _loose = _xiajiao_eval(
        melds, cnt, _mm, _mt, need_tuo)
    if _ok:
        return True, _desc + " → 已下叫"

    # ---------- ② 为下叫拆对子（仅当标准拆解不成立时）----------
    # 案例（用户 12-10）：斧头56×2+人牌44×2+二红24×2，碰牌区5实际卯。
    #   打掉二红24 → 剩 人牌44×2+二红24×1 = 实际吃卯(8+6=14)
    #             + 斧头56×2 = 理论碰卯 → 6实际+1理论 → 下叫。
    #   标准拆解会因"拆碰卯保护"保留对子作理论碰卯，凑不出 6 实际卯。
    try:
        _melds2, _rest2 = _plan_xiajiao_actual(cnt)
        _ok2, _desc2, _act2, _theo2, _tuo2, _loose2 = _xiajiao_eval(
            _melds2, cnt, _mm, _mt, need_tuo)
        if _ok2:
            return True, _desc2 + " → 已下叫（拆对子成实际吃卯）"
        # 记录标准拆解的失败原因（用于说明）
        _std_desc = ("实际%d卯+理论%d卯，坨%d/%d%s"
                     % (_act, _theo, _tuo, need_tuo,
                        "（有散牌%s）" % "+".join(
                            C.card_name(x) for x in _loose[:3])
                        if _loose else ""))
    except Exception:
        _std_desc = ("实际%d+理论%d=不足7卯" % (_act, _theo)
                     if _act + _theo < 7 else
                     "实际%d理论%d坨%d（坨需%d）"
                     % (_act, _theo, _tuo, need_tuo))

    if _loose:
        return False, ("实际%d理论%d坨%d，有散牌 %s（%d张）"
                       % (_act, _theo, _tuo,
                          "+".join(C.card_name(x) for x in _loose[:3]),
                          len(_loose)))
    return False, _std_desc


def pick_discard(hand: List, meldzone: Optional[List] = None,
                 is_zhuang: bool = False,
                 visible_cards: Optional[List] = None,
                 meld_groups: Optional[List] = None
                 ) -> Tuple[Optional[str], str]:
    """出牌决策（用户 11-20 终版：软杀吐 × 卯数 分支）。

    总前提：打出后（碰牌区+剩余手牌）仍 ≥ 7卯/33-34坨。

    分支（软杀=3张相同/软吐=4张相同，理论卯数=手牌拆解总卯）：
      1. 无软杀吐 + 理论卯>7：黑散 > 红散 > 拆纯黑吃卯 > 拆黑红吃卯
         > 实际吃卯中的单牌
      2. 无软杀吐 + 理论卯=7：黑散 > 红散 > 实际吃卯中的单牌（不拆卯）
      3. 有软杀吐 + 理论卯>7：黑散 > 拆纯黑吃卯 > 红散 > 拆黑红吃卯打黑
         > 实际吃卯中的单牌
      4. 有软杀吐 + 理论卯=7：黑散 > 红散 > 实际吃卯中的单牌（不拆卯）

    散牌定义：扣除组合占用后，无任何可用配对的牌。
    "有利于下叫"：吃后实际卯+1 且 理论卯-1（靠近 6实际+1理论）且坨够。

    绝对规则：碰牌区不可拆；软杀/软吐不可拆。
    """
    from robot.stats import ydr_analyzer as _A
    if not hand:
        return None, "无手牌"
    tex = C.hand_to_tex(hand)
    cnt = C.counts_of(tex)
    s = _A.analyze([str(x) for x in tex], is_zhuang=is_zhuang, mode="play")
    melds = s.get("melds") or []
    need_mao, need_tuo = 7, (34 if is_zhuang else 33)

    # ---------- 基础数据 ----------
    # 软杀/软吐判定：手中有 3 张相同（软杀）或 4 张相同（软吐）
    has_sha_tu = any(n >= 3 for n in cnt.values())
    # 理论卯数（手牌拆解总卯）
    total_mao = int(s.get("mao", 0) or 0)
    # 碰牌区
    _mt, _mm = _meld_tuo_mao(meldzone, meld_groups)

    def _theo_metrics(remain_tex):
        """**理论坨/理论卯统一口径**（用户 11-20 口径 B）：
        理论坨 = 碰牌区既成坨 + 手牌理论拆解中**坨最高的
                  (7 - 碰牌区卯数)** 个卯的坨（不足则全取）
        理论卯 = 碰牌区既成卯 + 手牌理论卯数
        Returns: (理论坨, 理论卯)
        """
        s2 = _A.analyze([str(x) for x in remain_tex],
                        is_zhuang=is_zhuang, mode="play")
        _m2 = s2.get("melds") or []
        _tuo_list = sorted((int(m.tuo) for m in _m2), reverse=True)
        _room = max(0, need_mao - _mm)      # 手牌可用的卯额度
        _top_tuo = sum(_tuo_list[:_room]) if _room else 0
        return (_mt + _top_tuo, _mm + int(s2["mao"]))

    def _still_ok(remain_tex) -> bool:
        """打后理论坨/理论卯仍达标（用户 11-20 统一前提）。"""
        _tuo, _mao = _theo_metrics(remain_tex)
        return (_mao >= need_mao and _tuo >= need_tuo)

    # **已现牌感知**（用户 11-20）：每种牌剩余可见张数
    # 已现越多 → 手中这张越难等来配对/实际化 → 越先打
    # 案例：手有散牌 和牌/猫猫/二红，下家碰和牌×3（绝张）、
    #   弃牌区二红×2 → 优先级 猫猫>二红>和牌 → 优先打和牌
    _vis = {}
    if visible_cards:
        for x in visible_cards:
            try:
                _k = int(x)
            except (TypeError, ValueError):
                continue
            _vis[_k] = _vis.get(_k, 0) + 1

    def _fan_protected_t(t: int) -> bool:
        """**番牌保护核心规则**（用户 11-20）：幺四/地牌/人牌 在
        未绝张时不能拆/不能打。绝张 = 5 张全现（剩余 0）。"""
        if t not in C.YDR_CARDS:
            return False
        _seen = _vis.get(t, 0)
        _in_hand = cnt.get(t, 0)
        return (5 - _seen - _in_hand) > 0

    def _ok_remove(t: int) -> bool:
        # **番牌保护**：未绝张番牌不可打（核心规则）
        if _fan_protected_t(t):
            return False
        remain = list(tex)
        if t not in remain:
            return False
        remain.remove(t)
        return _still_ok(remain)

    # 散牌 v2（扣除组合占用）
    _occupied = {}
    for m in melds:
        for t in m.cards:
            _occupied[t] = _occupied.get(t, 0) + 1
    _free = {t: n - _occupied.get(t, 0) for t, n in cnt.items()}
    _has_pair = set()
    for t, ft in _free.items():
        if ft >= 2:
            _has_pair.add(t)
        for u, fu in _free.items():
            if u == t or ft < 1:
                continue
            if C.card_value(u) + C.card_value(t) != 14:
                continue
            if fu >= 1:
                # 两张都是空闲单张 → 2 张理论吃卯对
                _has_pair.add(t)
                _has_pair.add(u)
            elif cnt.get(u, 0) == 2:
                # **对子做 AA**（用户 11-20）：
                #   黑九 + 2拐子 = 完整吃卯（AA=拐子×2 + B=黑九）
                #   高脚 + 2三四 = 成型实际卯
                # 对子即使 free=0（已成组）也算——它本来就在吃卯里。
                # **必须恰好 2 张**：3 张以上是杀组，不可拆。
                _has_pair.add(t)
    left = [t for t, ft in _free.items() if ft >= 1 and t not in _has_pair]

    # **成型实际吃卯识别**（用户 11-20）：
    # 散牌候选中，若与手中**对子（n>=2）**构成 AA+B（散牌值+
    # 对子值=14）且该散牌只此 1 张（free==1）→ 它是对子的
    # "配对 B 张"——天牌×2+地牌、幺四×2+红九：结构已实际化
    # （等来第 3 张天牌/幺四碰，或来 B 张吃）
    # → 该散牌回归实际卯结构，**不打**（从 left 移除）。
    # **成型 B 择优**（用户 11-20：幺四×2 的 B 有红九3坨/黑九2坨
    # → 只保留坨最高的组合，落选 B 回归散牌可打）
    _pair_bs = {}       # 对子 tex → [(坨, b_tex), ...]
    # **基于 free==1 的所有牌**（不依赖 left——left 已排除"有配对"
    # 的牌，成型 B 恰恰是"有配对"的：高脚+2三四）
    for t in sorted(_free.keys()):
        ft_t = _free.get(t, 0)
        if ft_t != 1:
            continue          # 只处理唯一 1 张的牌（成型 B 张）
        for u, n_u in cnt.items():
            # **AA 必须恰好 2 张**（用户 11-20）：3 张及以上是杀组
            # （软杀/吐），**不可拆**成 AA+B → 不能当对子用。
            # 例：板凳22 的配对是 四六46×3（杀组）→ 不成立。
            if n_u != 2 or u == t or \
                    C.card_value(u) + C.card_value(t) != 14:
                continue
            # 组合坨 = 对子红张数 + B 红张数
            _tuo = sum(1 for x in [u, u, t] if C.is_red(x))
            _pair_bs.setdefault(u, []).append((_tuo, t))
    _formed_b = set()
    for u, bs in _pair_bs.items():
        if not bs:
            continue
        bs.sort(key=lambda x: -x[0])      # 坨高优先
        # **拆碰卯保护**（用户 11-20）：吃卯坨 < 被拆对子的碰卯坨
        # → 保留对子作理论碰卯（红8/黑4坨），B 张落回散牌。
        # 例：猫猫×2(8坨碰卯) + 人牌44(3坨吃卯) → 3<8 → 不成型，
        #     人牌44 是散牌（打掉即下叫）。
        _pong_tuo = 8 if C.is_red(u) else 4
        # **方案B（用户 12-09）**：对子可组多个实际吃卯 B 时，
        # 坨最优的 B 保留（不算纯单牌），次优的落回纯单牌。
        # 原因：打掉次优B后剩"2对子+1张配牌"，可视为"1理论碰卯+1单牌"
        # 或"1实际吃卯"。前者坨数不变，但视为实际吃卯（坨最优B）更容易下叫。
        # 案例：2梅子+1和牌(1坨)+1板凳(0坨) → 和牌保留，板凳纯单牌该打。
        # **只有1个候选B时**保持原逻辑（吃卯坨<碰卯坨 → B仍是散牌），
        # 避免误伤"幺四×2+红九"这类只有单一配牌的牌型。
        if len(bs) >= 2 and bs[0][0] < _pong_tuo:
            _formed_b.add(bs[0][1])       # 多候选：坨最优B保留
            continue
        if bs[0][0] < _pong_tuo:
            continue
        # **0 坨也算吃卯**（用户 11-20：黑九 + 2拐子 = 完整吃卯，
        # 不能当纯黑散）——只有"坨更高的 B"才被择优保留。
        _formed_b.add(bs[0][1])           # 只留坨最高的 B
    if _formed_b:
        left = [t for t in left if t not in _formed_b]

    def _fan_protected(t: int) -> bool:
        """**番牌保护核心规则**（用户 11-20）：
        幺四/地牌/人牌 在**未绝张**时不能拆/不能打。
        绝张 = 该牌 5 张全现（剩余 0）。
        """
        if t not in C.YDR_CARDS:
            return False
        return _remain_cnt(t) > 0      # 未绝张 → 保护
        
    def _not_fan(t: int) -> bool:
        return not _fan_protected(t)
    blacks = [t for t in left if not C.is_red(t)]
    reds_left = [t for t in left if C.is_red(t)]

    # ---------- 候选生成器 ----------
    # **每张牌共 5 张**（用户 11-20 修正：幺地人牌每色 5 张）
    CARD_EACH = 5

    def _remain_cnt(t: int) -> int:
        """该牌在牌堆中的剩余可见张数（5 - 已现 - 手中其他张）。

        绝张 = 剩 0（5 张全现）。"""
        _seen = _vis.get(t, 0)
        _in_hand = cnt.get(t, 0)
        return max(0, CARD_EACH - _seen - _in_hand)


    # **散牌分层**（用户 11-20 第4条）：
    #   层1: 单黑散（真正孤立，无任何值和14 配对潜力）
    #   层2: 单红散（孤立的黑红/纯红牌）
    #   层3: 黑散可组完整吃卯成员（如 斧头+2丁丁——斧头打出后
    #        手中 2丁丁 仍可等吃来斧头/丁丁组吃卯）
    #   层4: 红散可组完整吃卯成员
    # 层内排序：剩余可见度升序 → 值小（确定性）
    # **孤立判定含可见度**：配对对象已绝张（剩0）→ 视为孤立
    def _iso_flag(t: int) -> bool:
        """孤立 = 无配对潜力（含理论吃卯成员判定，用户 11-20 三态）。

        三态：
          ① 孤立单张（无配对，或配对对象已绝张）→ 可打
          ② 理论吃卯成员（与另一张**单张**构成值和14 对）→
             不可打——打掉即拆散理论卯（如 二红+三五 各1张）
          ③ 可组完整吃卯（配对对象是对子≥2张，打掉后结构仍完整）
             → 可打（如 斧头+2丁丁：打斧头，2丁丁等来牌仍成卯）
        本函数返回 True = ①；理论吃卯成员(②)也返回 True？
        否——②③ 都"有潜力"。用 _theo_pair_member 区分 ②。
        """
        if cnt.get(t, 0) >= 2:
            return False          # 自身对子 = 有潜力（等第3张）
        for u in cnt:
            if u == t:
                continue
            if C.card_value(u) + C.card_value(t) == 14:
                # **对子做 AA**（用户 11-20：黑九 + 2拐子 = 完整吃卯）
                #   对方是对子（cnt>=2，即使 free=0 已成组）→ 这张是
                #   成型实际吃卯的 B 张 → 不孤立
                if cnt.get(u, 0) == 2:
                    return False
                # 配对对象必须**空闲**（free≥1）——若它已被组合
                # 占用（如 四六×2 成理论碰卯），这张就没有可用配对
                # → 视为孤立单张（用户 11-20 案例：板凳22 无配对）
                if _free.get(u, 0) >= 1 and (
                        _remain_cnt(u) >= 1
                        or cnt.get(u, 0) > 1):
                    return False  # 配对对象还有戏
        return True

    def _theo_pair_member(t: int) -> bool:
        """**理论吃卯成员**（用户 11-20 三态②）：与另一张**单张**
        （各 1 张）构成值和 14 → 打掉即拆散理论卯 → 不可打。
        例：二红24(6)+三五35(8) 各 1 张 → 二红是理论卯成员。
        """
        if cnt.get(t, 0) != 1:
            return False          # 自身是对子/软杀，不是"单张对"
        for u, n_u in cnt.items():
            if u == t or n_u != 1:
                continue
            if C.card_value(u) + C.card_value(t) == 14:
                # 对方也必须空闲（未被组合占用）
                if _free.get(u, 0) >= 1:
                    return True
        return False

    def _can_form_chow(t: int) -> bool:
        """**可组完整吃卯**（三态③）：有配对潜力且**不是**理论吃卯
        成员——配对对象是对子（打掉 t 后结构仍完整）。
        例：斧头(1)+丁丁×2：打斧头，丁丁对仍在等来牌 → 可组。
        反例：二红(1)+三五(1) → 打二红三五孤张 → 不可组（②）。
        """
        if _theo_pair_member(t):
            return False
        return not _iso_flag(t)

    def _best_black(layer: str = "all"):
        """黑散分层。layer: "iso"=仅单黑(层1)；"form"=仅可组吃卯(层3)；
        "all"=依次。"""
        cands = sorted(set(blacks))
        if layer in ("iso", "all"):
            iso = [t for t in cands if _iso_flag(t) and _ok_remove(t)]
            if iso:
                # 纯黑散：剩余可见度少（等不来配对）优先 → 值小
                iso.sort(key=lambda t: (_remain_cnt(t),
                                        1 if t in C.YDR_CARDS else 0,
                                        C.card_value(t)))
                t = iso[0]
                return t, ("单黑散（%s，剩%d张可等）" % (
                    C.card_name(t), _remain_cnt(t)))
            if layer == "iso":
                return None, ""
        if layer in ("form", "all"):
            form = [t for t in cands if _ok_remove(t)]
            if form:
                form.sort(key=lambda t: (_remain_cnt(t), C.card_value(t)))
                t = form[0]
                return t, ("黑散（可组完整吃卯，%s）" % C.card_name(t))
        return None, ""

    def _best_red(layer: str = "all"):
        """红散分层。layer: "iso"=仅单红(层2)；"form"=仅可组吃卯(层4)；
        "all"=依次。"""
        cands = sorted(set(reds_left))
        if layer in ("iso", "all"):
            iso = [t for t in cands if _iso_flag(t) and _ok_remove(t)]
            if iso:
                # **纯单排序**（用户 11-20）：纯黑>黑红>纯红
                # → 色层（card_color: 0纯黑 1黑红 2纯红）
                # → 剩余可见度 → 非番优先 → 值小
                iso.sort(key=lambda t: (C.card_color(t),
                                        _remain_cnt(t),
                                        1 if t in C.YDR_CARDS else 0,
                                        C.card_value(t)))
                t = iso[0]
                return t, ("单红散（%s，剩%d张可等）" % (
                    C.card_name(t), _remain_cnt(t)))
            if layer == "iso":
                return None, ""
        if layer in ("form", "all"):
            form = [t for t in cands if _ok_remove(t)]
            if form:
                form.sort(key=lambda t: (1 if t in C.YDR_CARDS else 0,
                                         _remain_cnt(t), C.card_value(t)))
                t = form[0]
                return t, ("红散（可组完整吃卯，%s）" % C.card_name(t))
        return None, ""

    def _break_chow(pure_black: bool = True):
        """拆理论吃卯：pure_black=True 只拆纯黑组合；False 拆含红。
        组内打黑牌优先（v1.4.36），打后需 still_ok。"""
        chow_pairs = [m for m in melds if m.kind == "chow" and
                      len(m.cards) == 2 and m.cards[0] != m.cards[1]]
        if pure_black:
            chow_pairs = [m for m in chow_pairs
                          if all(not C.is_red(t) for t in m.cards)]
        else:
            chow_pairs = [m for m in chow_pairs
                          if any(C.is_red(t) for t in m.cards)]
        chow_pairs.sort(key=lambda m: int(m.tuo))
        for m in chow_pairs:
            best_t = None
            best_key = None
            for t in sorted(set(m.cards)):
                remain = list(tex)
                if t not in remain:
                    continue
                remain.remove(t)
                if not _still_ok(remain):
                    continue
                s2 = _A.analyze([str(x) for x in remain],
                                is_zhuang=is_zhuang, mode="play")
                color_key = 1 if C.is_red(t) else 0
                if pure_black:
                    # **组内按配对潜力**（用户 11-20）：
                    # 无其他配对潜力的先打（如 梅子——无配对）；
                    # 有潜力的保留（如 板凳——可与四六×2 组实际吃卯）。
                    # 判定：打掉 t 后，t 是否仍与手中其他牌有
                    # 值和14 配对潜力（该牌还剩对子或配对对象还在）
                    _keep_val = False
                    _cc = C.counts_of(remain)
                    for u, n_u in _cc.items():
                        if u != t and n_u >= 1 and \
                                C.card_value(u) + C.card_value(t) == 14:
                            _keep_val = True   # 配对对象还在手
                            break
                    # 自身还有剩张（对子成员打1剩1）也算有潜力
                    if _cc.get(t, 0) >= 1 and cnt.get(t, 0) >= 2:
                        _keep_val = True
                    _pot = 1 if _keep_val else 0   # 0=无潜力先打
                    cmp_key = (_pot, int(s2["mao"]), int(s2["tuo"]))
                else:
                    cmp_key = (int(s2["mao"]), int(s2["tuo"]), -color_key)
                if best_key is None or cmp_key > best_key:
                    best_key = cmp_key
                    best_t = t
            if best_t is not None:
                return best_t, ("拆理论吃卯（%s %d坨%s）打%s"
                                % ("+".join(C.card_name(x) for x in m.cards),
                                   m.tuo,
                                   "，纯黑" if pure_black else "，黑红",
                                   C.card_name(best_t)))
        return None, ""

    # ---------- 3.5) 下叫导向：坨数充足时构造下叫结构 ----------
    # （用户 11-20）案例：手 地牌 红九 幺四 人牌×3(软杀) 平八×2
    # 三五×2 长三×2，碰牌区24坨3卯 → 总9卯51坨 远超33：
    #   打三五后剩 1三五+2长三 → 三五+长三(8+6=14) pair，
    #   吃来三五/长三 → 1实际卯；剩 2 理论卯随便 1 个成型 → 下叫。
    # 条件：总坨远超门槛（坨数无忧）→ 出牌以"造下叫结构"优先。
    def _count_actual(hand_tex_list, mm_):
        """实际卯 = 碰牌区卯 + 手中 4/5 张组。"""
        _c = {}
        for x in hand_tex_list:
            _c[x] = _c.get(x, 0) + 1
        return mm_ + sum(1 for n in _c.values() if n >= 4)

    _mt0, _mm0 = _meld_tuo_mao(meldzone or [], meld_groups)
    _total_tuo0 = _mt0 + int(s.get("tuo", 0))
    # **下叫导向触发条件**（用户 11-20 修正）：坨卯充足 **且无散牌**。
    # 有散牌（黑散/红散/黑红散）时先打散牌（分支1-4 的正常顺序），
    # 散牌打完（left 为空）才进入"造下叫结构"的下叫导向。
    # （实战 bug：手 21 张有黑散 长三/二五/黑九，却打了斧头单张。）
    # **"打完即下叫"优先**（用户 11-20 / 12-10 修正）：
    #   若打掉某张牌后手牌即满足下叫（check_xiajiao 通过），
    #   那张牌就是**唯一正确的出牌**——优先于所有分支。
    #   **不限散牌**（用户 12-10）：散牌为空时也要检查对子成员——
    #   案例：斧头56×2+人牌44×2+二红24×2，碰牌区5实际卯
    #       → 打二红24/人牌44 → 6实际+1理论 → 下叫 ✓
    #       → 打斧头56 → 5实际+2理论+散牌 → 不是下叫 ✗
    #   多个候选都成立时按**标准优先级**选：散牌优先 > 对子成员，
    #   同层按打后坨数高者优先（与下叫导向的排序一致）。
    _xj_hits = []
    for _t in sorted(set(tex)):
        if cnt.get(_t, 0) >= 3:
            continue                      # 软杀/软吐不可拆
        try:
            # **只移除 1 张**（用户 12-10）：`!=` 会移除全部同牌，
            # 导致打对子时手牌少算。改为只删第一张。
            _after = list(tex)
            _after.remove(_t)
            _xj, _xj_w = check_xiajiao([str(x) for x in _after],
                                       is_zhuang, meldzone)
            if _xj:
                _is_loose = 0 if _t in left else 1
                # **散牌颜色优先级**（用户 12-15）：黑散 > 红散
                # 同层先按颜色（黑0红1），再按打后坨高优先
                _color_key = 1 if C.is_red(_t) else 0
                try:
                    _tuo_after = int(
                        _A.analyze([str(x) for x in _after],
                                   is_zhuang=is_zhuang,
                                   mode="play").get("tuo", 0))
                except Exception:
                    _tuo_after = 0
                # **坨高优先**（用户 12-15）：原来是 -_tuo_after（坨低优先），
                # 与注释"坨数高者优先"相反 → 误选红散/坨低的牌。
                _xj_hits.append((_is_loose, _color_key, -_tuo_after,
                                 _t, _xj_w))
        except Exception:
            continue
    if _xj_hits:
        _xj_hits.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
        _t, _xj_w = _xj_hits[0][3], _xj_hits[0][4]
        return str(_t), ("打完即下叫（打%s → %s）"
                         % (C.card_name(_t), _xj_w[:44]))

    if _total_tuo0 >= need_tuo + 8 and not left:
        # 坨卯无忧且无散牌 → 探测下叫导向出牌
        # **候选排序**（用户 11-20：同为番牌应先打单）：
        #   ① 单张（n==1，打单不拆对——对子保留坨/番价值）
        #   ② 对子成员（n==2）
        #   同层内番牌后置（保番）→ 打非番先
        # **三层候选**（用户 11-20）：
        #   ① 纯单牌（孤立单张）——n==1 且无配对、非成型 B
        #   ② 理论吃卯成员（拆理论吃卯）——n==1 且有单张配对
        #   ③ 拆实际吃卯：成型 AA+B 的 B 张
        #      优先级：纯黑组 > 黑红组 > 纯红组
        #   ④ 拆理论碰卯（n==2 对子成员，黑对 > 红对）
        _xj_cands = []
        for t, n in cnt.items():
            if n >= 3:
                continue          # 软杀/软吐不可拆
            _layer = None
            if n == 1:
                if t in _formed_b:
                    # ③ 拆实际吃卯：该 B 张所属组合色
                    # 组色按**坨最高的组**定（用户 11-20：
                    # 红九同时可配拐子(1坨)/幺四(3坨) → 取幺四组）
                    _grp_color = 2      # 0=纯黑 1=黑红 2=纯红
                    _best_tuo = -1
                    for u, bs in _pair_bs.items():
                        for _tuo_i, _b in bs:
                            if _b != t:
                                continue
                            _reds = sum(1 for x in [u, u, t]
                                        if C.is_red(x))
                            _c = 0 if _reds == 0 else (
                                2 if _reds == 3 else 1)
                            if _tuo_i > _best_tuo:
                                _best_tuo = _tuo_i
                                _grp_color = _c
                    _layer = (2, _grp_color)     # 层2 + 组色
                elif _theo_pair_member(t):
                    _layer = (1, 0)              # ② 拆理论吃卯
                else:
                    _layer = (0, 0)              # ① 纯单牌
            else:
                # ④ 拆理论碰卯（黑对 0 / 红对 1）
                _layer = (3, 0 if not C.is_red(t) else 1)
            # **番牌保护**（核心规则）：未绝张番牌不可打
            if _fan_protected_t(t):
                continue
            remain = list(tex)
            remain.remove(t)
            if not _still_ok(remain):
                continue
            s2 = _A.analyze([str(x) for x in remain],
                            is_zhuang=is_zhuang, mode="play")
            # 新 pair 检测（用户 11-20 修正口径）：
            # 打后手牌存在 **值和14 的可实际化结构** 即算——
            # 包括 analyze 组成的 chow 对（幺四+红九 被 analyze
            # 组进 chow 也依然是"等实际化"的理论卯）与散对。
            _has_new_pair = False
            for m2 in s2.get("melds") or []:
                if m2.kind == "pong2" and len(m2.cards) == 2:
                    _has_new_pair = True
                    break
                if m2.kind == "chow" and len(m2.cards) == 2 and \
                        m2.cards[0] != m2.cards[1] and \
                        C.card_value(m2.cards[0]) + \
                        C.card_value(m2.cards[1]) == 14:
                    _has_new_pair = True
                    break
            if not _has_new_pair:
                _c2 = {}
                for x in remain:
                    _c2[x] = _c2.get(x, 0) + 1
                _done = False
                for k in _c2:
                    for k2 in _c2:
                        if k2 != k and C.card_value(k) + \
                                C.card_value(k2) == 14:
                            _has_new_pair = True
                            _done = True
                            break
                    if _done:
                        break
            if not _has_new_pair:
                continue
            # 实际卯数不损失（打前 vs 打后：打掉1张同牌成员
            # 不减实际卯——4张组才是实际）
            _act0 = _count_actual(C.hand_to_tex(hand), _mm0)
            _act2 = _count_actual(remain, _mm0)
            if _act2 < _act0:
                continue
            # **排序（用户 11-20）**：
            #   主键 = 层（①纯单牌 0 > ②理论吃卯 1 > ③拆实际吃卯 2
            #          > ④拆理论碰卯 3）
            #   次键 = 层内子序（③组色 纯黑0>黑红1>纯红2；④黑对0>红对1）
            #   再次 = 打后剩余坨降序；番牌后置
            _fan_key = 1 if t in C.YDR_CARDS else 0
            # **剩余可见度**参与层内排序（用户 11-20：红九剩3 <
            # 高脚剩4 → 同层先打红九）
            _rem_key = _remain_cnt(t)
            _xj_cands.append((_layer[0], _layer[1], _rem_key,
                              -int(s2["tuo"]), _fan_key, t))
        # **立即下叫优先**（用户 12-19 实测：碰区5卯32坨 + 手牌
        # 四六46*2+和牌13+梅子55+二五25+三四34，打梅子55 即可下叫，
        # 但原逻辑按"层"排序把 二五25 当纯单牌打了 → 破坏理论卯
        # 二五25+三四34 → 散牌变 2 张 → 不下叫）。
        # 这里用**现有严格 check_xiajiao**（判定规则一点不改）逐张试打，
        # 有能立即下叫的就优先选它，没有再退回原层排序。
        try:
            _xj_try = []
            _cnt_t = {}
            for _x in tex:
                _cnt_t[_x] = _cnt_t.get(_x, 0) + 1
            for _t in sorted(set(tex)):
                if _cnt_t.get(_t, 0) >= 3:
                    continue          # 软杀/软吐成员不可打
                if _fan_protected_t(_t):
                    continue          # 未绝张番牌不可打
                _rm = list(tex)
                _rm.remove(_t)
                if not _rm:
                    continue
                _ok2, _w2 = check_xiajiao([str(x) for x in _rm],
                                          is_zhuang, meldzone)
                _xj_try.append((_t, _ok2, _w2))
            _logger.info("[出牌诊断] 候选下叫判定: %s",
                         ["%s:%s" % (C.card_name(_t),
                                     ("下叫✓" if _ok2 else "否"))
                          for _t, _ok2, _w2 in _xj_try])
            for _t, _ok2, _w2 in _xj_try:
                if _ok2:
                    _logger.info("[出牌诊断] 立即下叫 → 打%s（%s）",
                                 C.card_name(_t), _w2)
                    return str(_t), ("下叫导向（立即下叫：打%s → %s）"
                                     % (C.card_name(_t), _w2))
        except Exception as _e_xj:
            _logger.debug("[出牌诊断] 下叫判定异常：%s", _e_xj)

        if _xj_cands:
            _xj_cands.sort(key=lambda x: (x[0], x[1], x[2], x[3], x[4]))
            t = _xj_cands[0][5]
            _ln = {0: "纯单牌", 1: "拆理论吃卯", 2: "拆实际吃卯",
                   3: "拆理论碰卯"}
            _logger.info("[出牌诊断] 下叫导向候选排序: %s",
                         ["%s(层%d)" % (C.card_name(x[5]), x[0])
                          for x in _xj_cands[:6]])
            return str(t), ("下叫导向（%s：打%s，坨%d充足，"
                            "等实际化+1理论卯成型 → 下叫）"
                            % (_ln.get(_xj_cands[0][0], ""),
                               C.card_name(t), _total_tuo0))


    # ---------- 分支决策 ----------
    _label = "有软杀吐" if has_sha_tu else "无软杀吐"
    _mao_label = "理论卯%d%s7" % (total_mao, ">" if total_mao > 7 else "=")
    _ctx = "%s+%s" % (_label, _mao_label)

    if not has_sha_tu and total_mao > 7:
        # 分支1（用户 11-20 交错层）：单黑 > 单红 > 黑可组吃卯
        # > 红可组吃卯 > 拆纯黑 > 拆黑红 > 实际卯单牌
        # 分支1（用户 11-20 确认顺序）：单黑 > 单红 >
        # **拆理论纯黑吃卯**（组内无潜力先打）> 红可组完整吃卯
        # > 黑可组完整吃卯 > 拆黑红吃卯(⑥) > 实际卯单牌
        t, w = _best_black("iso")
        if t:
            return str(t), "分支1(%s) " % _ctx + w
        t, w = _best_red("iso")
        if t:
            return str(t), "分支1(%s) " % _ctx + w
        t, w = _break_chow(pure_black=True)
        if t:
            return str(t), "分支1(%s) " % _ctx + w
        t, w = _best_red("form")
        if t:
            return str(t), "分支1(%s) " % _ctx + w
        t, w = _best_black("form")
        if t:
            return str(t), "分支1(%s) " % _ctx + w
        t, w = _break_chow(pure_black=False)
        if t:
            return str(t), "分支1(%s) " % _ctx + w

    elif not has_sha_tu and total_mao <= 7:
        # 分支2（交错层，不拆卯）：单黑 > 单红 > 黑可组 > 红可组
        # > 实际卯单牌
        # 分支2（交错，不拆卯）：单黑 > 单红 > 拆理论纯黑吃卯
        # > 红可组 > 黑可组 > 实际卯单牌
        t, w = _best_black("iso")
        if t:
            return str(t), "分支2(%s) " % _ctx + w
        t, w = _best_red("iso")
        if t:
            return str(t), "分支2(%s) " % _ctx + w
        t, w = _break_chow(pure_black=True)
        if t:
            return str(t), "分支2(%s) " % _ctx + w
        t, w = _best_red("form")
        if t:
            return str(t), "分支2(%s) " % _ctx + w
        t, w = _best_black("form")
        if t:
            return str(t), "分支2(%s) " % _ctx + w

    elif has_sha_tu and total_mao > 8:      # 用户 11-20：软杀吐阈值 7→8
        # 分支3（用户 11-20：保持黑>红，内部交错）：
        #   单黑 > 拆纯黑 > 单红 > 拆黑红打黑 > 黑可组 > 红可组
        #   > 实际卯单牌
        t, w = _best_black("iso")
        if t:
            return str(t), "分支3(%s) " % _ctx + w
        t, w = _break_chow(pure_black=True)
        if t:
            return str(t), "分支3(%s) " % _ctx + w
        t, w = _best_red("iso")
        if t:
            return str(t), "分支3(%s) " % _ctx + w
        t, w = _break_chow(pure_black=False)
        if t:
            return str(t), "分支3(%s) " % _ctx + w
        t, w = _best_black("form")
        if t:
            return str(t), "分支3(%s) " % _ctx + w
        t, w = _best_red("form")
        if t:
            return str(t), "分支3(%s) " % _ctx + w

    else:
        # 分支4（完整交错，不拆卯）：单黑 > 单红 > 黑可组 > 红可组
        # > 实际卯单牌
        t, w = _best_black("iso")
        if t:
            return str(t), "分支4(%s) " % _ctx + w
        t, w = _best_red("iso")
        if t:
            return str(t), "分支4(%s) " % _ctx + w
        t, w = _best_black("form")
        if t:
            return str(t), "分支4(%s) " % _ctx + w
        t, w = _best_red("form")
        if t:
            return str(t), "分支4(%s) " % _ctx + w


    # ---------- 兜底（前提不满足也必须出，避免卡死）----------
    # **拆对优先打低坨对**（用户 11-20 原手牌 2幺四+2三五+2二五 案例）：
    #   打幺四14   → 总 7卯28坨（幺四碰卯8坨，番牌在手保1番）
    #   打三五35   → 总 7卯32坨（拆黑碰卯4坨，保幺四碰卯8坨+1番）✓ 优
    #   → 兜底红散若属于某个对子，拆**坨最低**的对子打一张
    #     （黑对4坨 < 红对8坨，且保番牌）
    # **兜底只打孤立单张**（用户 11-20 最终澄清）：
    #   走到兜底 = 无散牌、无可拆吃卯 → 手里全是卯的成员
    #   （碰卯对/软杀/软吐）+ 孤立单张 → **只打孤立单张**，
    #   绝不打任何卯的成员（软杀吐/碰卯都不可拆）。
    #   实战 bug 回放：手 红九+三五×4+高脚×2（三五×3软杀+1散？）
    #   → 旧兜底拆对连打 4 张三五，拆散软杀卯！
    # **单张候选收集**（用户 11-20 补充排序）：
    #   有软杀/软吐时，单张顺序：黑 > 黑红牌 > 纯红牌
    #   · 黑单张（非番，先打）
    #   · "黑红牌" = 与手中黑牌有值和14 配对潜力的单张
    #     （如 猫猫6 与平八8 黑——配成黑红吃卯 1坨；先打它，
    #       保留纯红/番牌）
    #   · 纯红孤立单张（番牌）最后打
    # 案例（实战）：手 地牌(红番) 猫猫(红) + 平八×3(黑软杀)
    #   → 猫猫与平八有黑红配对潜力 → 打猫猫，保番牌地牌
    # **孤立判定用空闲口径**（用户 11-20 确认）：
    # 配对检查基于 free（扣除组合占用后的空闲张数）——
    # 与散牌 v2 一致。案例：梅子(10) 的潜在配对板凳(4) 已被
    # chow 板凳+四六 占用（free=0）→ 梅子无可用配对 → 孤立
    # → 打梅子，而不是硬拆吃卯成员二五。
    _occ2 = {}
    for m in melds:
        for t2 in m.cards:
            _occ2[t2] = _occ2.get(t2, 0) + 1
    _free2 = {k: v - _occ2.get(k, 0) for k, v in cnt.items()}

    _singles = []
    for t, n in cnt.items():
        if _free2.get(t, 0) < 1:
            continue          # 已被组合占用（卯成员），不打
        if t in _formed_b:
            continue          # **成型实际卯成员**（如 高脚+2三四）不打
        # 手中有**空闲**的值和14 配对 → 非孤立（理论卯成员）不打
        _paired = False
        for u, fu in _free2.items():
            if u != t and fu >= 1 and \
                    C.card_value(u) + C.card_value(t) == 14:
                _paired = True
                break
        if _paired:
            continue
        _singles.append(t)

    def _single_rank(t: int):
        """单张排序键（用户 11-20 终版）：
        ① 剩余可见张数升序（剩得少先打——等不来配对）
        ② 牌色：纯黑(0) > 黑红(1) > 纯红(2)（纯红=番牌最后）
        ③ 非番牌优先，值小优先。"""
        _color = C.card_color(t)
        return (_remain_cnt(t), _color,
                t in C.YDR_CARDS, C.card_value(t), t)

    if _singles:
        _singles.sort(key=_single_rank)
        best = _singles[0]
        _layer = _single_rank(best)[1]      # [1]=牌色层（[0]=剩余数）
        _lname = {0: "纯黑", 1: "黑红牌", 2: "纯红(番)"}[_layer]
        return str(best), ("兜底单张（%s，%s层先出）" % (
            C.card_name(best), _lname))
    # **连孤立单张都没有**（全是卯成员）→ 必须出一个：
    # 候选优先级（用户 11-20：软杀不能拆，也无法拆）：
    #   ① 异牌吃卯成员（如 丁丁+斧头，坨最低优先）——吃卯可重组
    #   ② 理论碰卯成员（n==2，红8/黑4）
    #   ③ **软杀（3张）/软吐（4张+）最后**（游戏不允许拆，
    #      实在无牌可出才硬打一张）
    _members = []
    # ① 异牌吃卯：拆解中 kind=chow 且 2 张异牌的组
    #    **组内黑牌优先**（用户 11-20）：打黑留红——红牌与
    #    理论杀牌（软杀）的坨贡献更高（红杀12坨 vs 黑杀6坨），
    #    且红牌是番牌来源；打掉黑牌损失最小。
    #    排序键：类型(0=吃卯) > 黑牌优先(0) > 坨低 > 值低
    for m in melds:
        if m.kind == "chow" and len(m.cards) == 2 and \
                m.cards[0] != m.cards[1]:
            for t in set(m.cards):
                _color = 1 if C.is_red(t) else 0     # 0=黑（优先）
                _members.append((0, _color, int(m.tuo),
                                 C.card_value(t), t))
    # ② 理论碰卯（恰好 2 张）：黑牌优先
    for t, n in cnt.items():
        if n == 2:
            _color = 1 if C.is_red(t) else 0
            _tuo = 8 if C.is_red(t) else 4
            _members.append((1, _color, _tuo, C.card_value(t), t))
    # ③ 软杀（3张）/软吐（4张+）——最后候选（红黑都排后）
    for t, n in cnt.items():
        if n >= 3:
            _tuo = (12 if C.is_red(t) else 6) if n == 3 else \
                   (16 if C.is_red(t) else 8)
            _color = 1 if C.is_red(t) else 0
            _members.append((2, _color, _tuo, C.card_value(t), t))
    _members.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
    if _members:
        t = _members[0][4]
        _why = ("兜底硬打（%s，无孤立牌；候选=%s）"
                % (C.card_name(t),
                   " > ".join(C.card_name(x[2]) for x in _members[:3])))
        return str(t), _why
    all_tex = C.hand_to_tex(hand)
    if all_tex:
        best = min(set(all_tex), key=lambda t: C.card_value(t))
        return str(best), ("兜底值最小（%s）" % C.card_name(best))
    return None, "无法决策"
    if blacks:
        best = min(set(blacks), key=lambda t: C.card_value(t))
        return str(best), ("兜底黑散（%s，前提不满足）" % C.card_name(best))
    if reds_left:
        best = min(set(reds_left), key=lambda t: C.card_value(t))
        return str(best), ("兜底红散（%s，前提不满足）" % C.card_name(best))
    all_tex = C.hand_to_tex(hand)
    if all_tex:
        best = min(set(all_tex), key=lambda t: C.card_value(t))
        return str(best), ("兜底值最小（%s）" % C.card_name(best))
    return None, "无法决策"


# =====================================================================
# 扣牌判定（用户 12-11）
# =====================================================================
def check_kou_needed(hand, is_zhuang, meldzone=None, visible_cards=None,
                     skipped_pong=False, meld_groups=None):
    """理论坨是否不足（需扣牌把理论杀/吐实际化）。

    理论坨 = 碰牌区坨 + Σ(各理论卯的坨)
      · 理论杀/吐卯(3张+相同)：按坨计入
      · 理论碰卯(2张相同)：按碰卯坨；有碰未碰时只能按吃卯坨
      · 理论吃卯(2张不同值和14)：按吃卯坨；成员绝张则不计(变散牌)
    理论坨 < 门槛(33/34) → 需扣牌
    """
    from robot.stats import ydr_analyzer as _A
    tex = C.hand_to_tex(hand)
    cnt = C.counts_of(tex)
    need = _need_tuo(is_zhuang)
    mt, mm = _meld_tuo_mao(meldzone, meld_groups)

    _vis = {}
    for v in (visible_cards or []):
        _n = C.normalize(v)
        if _n:
            _vis[_n] = _vis.get(_n, 0) + 1

    def _remain(t):
        return max(0, 5 - _vis.get(t, 0) - cnt.get(t, 0))

    s = _A.analyze([str(x) for x in tex], is_zhuang=is_zhuang, mode="play")
    melds = s.get("melds") or []

    parts = ["碰区%d" % mt]
    theo_tuo = mt
    for m in melds:
        cards = list(m.cards or [])
        kind = m.kind or ""
        # ① 理论杀/吐（3张+相同）
        if len(cards) >= 3 and len(set(cards)) == 1:
            t = cards[0]
            tuo = int(m.tuo)
            theo_tuo += tuo
            parts.append("%s杀吐%d坨" % (C.card_name(t), tuo))
            continue
        # ② 理论碰卯（2张相同）
        if kind == "pong2" and len(cards) == 2 and cards[0] == cards[1]:
            t = cards[0]
            if skipped_pong:
                # 有碰未碰：只能按吃卯（配牌最高坨）
                best = 0
                best_desc = "无配牌"
                for u in C.CARDS:
                    if u == t or C.card_value(u) + C.card_value(t) != 14:
                        continue
                    if _remain(u) <= 0:
                        continue
                    ct = sum(1 for x in (t, t, u) if C.is_red(x))
                    if ct > best:
                        best = ct
                        best_desc = "%s配%s" % (C.card_name(t), C.card_name(u))
                theo_tuo += best
                parts.append("%s只能吃(%s)%d坨" % (C.card_name(t), best_desc, best))
            else:
                theo_tuo += int(m.tuo)
                parts.append("%s碰卯%d坨" % (C.card_name(t), int(m.tuo)))
            continue
        # ③ 理论吃卯（含 **7 点 ABC 特吃 `chow_abc`**）（用户 12-16）
        # 原来只认 kind == "chow"，把 chow_abc（3 张不同、值和 21 的
        # 7 点吃卯，如 高脚16+二五25+三四34）整个漏掉 → 理论坨少算 2 坨
        # → 实测恒定 33/34「不足」→ 无限扣牌（20:47 卡死）。
        if kind.startswith("chow") and len(set(cards)) > 1:
            if any(_remain(t) <= 0 for t in cards):
                parts.append("%s绝张不计坨" % "+".join(C.card_name(t) for t in cards))
                continue
            tuo = int(m.tuo)
            theo_tuo += tuo
            parts.append("%s吃卯%d坨" % ("+".join(C.card_name(t) for t in cards), tuo))
            continue

    # **散牌还能组成吃卯的坨**（用户 12-16）
    # analyze 的拆解优先级（先碰后吃）可能把**本可配对**的散牌留下
    # → 理论坨被低估 → 永远判"不足" → 无限扣牌（实测 20:47 卡死：
    # 手牌 二五25+三四34 明明值和14 可组吃卯，却没被计入，恒定 33/34）。
    try:
        from collections import Counter as _Cnt
        _used = _Cnt()
        for m in melds:
            for c in (list(m.cards or [])):
                _used[c] += 1
        _loose = []
        for t in tex:
            if _used.get(t, 0) > 0:
                _used[t] -= 1
            else:
                _loose.append(t)
        _loose.sort()
        _pair_tuo = 0
        while len(_loose) >= 2:
            t = _loose.pop()            # 取最后一张
            _hit = -1
            for i in range(len(_loose) - 1, -1, -1):
                if C.card_value(_loose[i]) + C.card_value(t) == 14:
                    _hit = i
                    break
            if _hit < 0:
                continue                # 配不上 → 这张丢弃
            u = _loose.pop(_hit)
            _pair_tuo += sum(1 for x in (t, u) if C.is_red(x))
        if _pair_tuo:
            theo_tuo += _pair_tuo
            parts.append("散牌可组吃卯%d坨" % _pair_tuo)
    except Exception:
        pass

    detail = "理论坨=%d/%d（%s）" % (theo_tuo, need, " + ".join(parts))
    if theo_tuo < need:
        return True, detail + " → 不足，需扣牌"
    return False, detail + " → 达标，不扣"
