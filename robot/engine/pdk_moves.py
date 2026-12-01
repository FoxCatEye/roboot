# -*- coding: utf-8 -*-
"""跑得快：手牌拆分枚举（供「最小代价」评估用）。

设计目标（用户 11-13 第①点）：
    按牌型分类（单张/对子/顺子/连对/三带/飞机/炸弹），
    **枚举所有合法出牌组合**，交给策略层打分排序。

核心 API：
    enumerate_moves(hand, last) -> List[Play]
        列出当前可出的所有合法组合：
          · last 为 None（首出）→ 按可拆出的牌型全枚举
          · last 非空（接牌）  → 只枚举同型且更大的（外加炸弹）
        返回的 Play 对象都带 `cards`，可直接用于点牌。

实现要点：
    · 枚举规模必须可控 —— 16 张手牌的组合数爆炸，
      所以按"牌型模板"枚举（单/对/三/顺/连对/飞机/炸弹），
      不做任意子集枚举。
    · 三带、飞机带牌：带牌部分优先用**最小的散牌**，
      避免把关键牌当垫牌。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from robot.engine.pdk_cards import (
    Play, RANK_DISPLAY, _SEQ_MAX, _STRAIGHT_MIN, _PAIR_SEQ_MIN,
    _PLANE_MIN, _group_by_rank, _consecutive_start, parse_cards,
)

# 枚举上限：防止一局里算出几百个候选拖慢决策
MAX_MOVES = 400


def _mk(kind: str, rank: int, cards, units: int = 1,
        kicker_is_pair: bool = False) -> Play:
    return Play(kind, rank, len(cards), cards, units=units,
                kicker_is_pair=kicker_is_pair)


def enumerate_moves(hand, last: Optional[Play] = None) -> List[Play]:
    """枚举所有合法出牌组合。

    Args:
        hand: [(suit, rank), ...] 或 [{"suit","rank"}, ...]
        last: 上一手 Play；None 表示首出

    Returns:
        List[Play]（去重后，最多 MAX_MOVES 个）
    """
    cs = parse_cards(hand)
    if not cs:
        return []
    groups = _group_by_rank(cs)
    counts = {r: len(v) for r, v in groups.items()}
    ranks = sorted(counts.keys())

    moves: List[Play] = []

    # ---------- 单张 ----------
    if last is None or last.kind == "single":
        for r in ranks:
            if last is not None and r <= last.rank:
                continue
            moves.append(_mk("single", r, [groups[r][0]]))

    # ---------- 对子 ----------
    if last is None or last.kind == "pair":
        for r in ranks:
            if counts[r] < 2:
                continue
            if last is not None and r <= last.rank:
                continue
            moves.append(_mk("pair", r, groups[r][:2]))

    # ---------- 三张 ----------
    if last is None or last.kind == "triple":
        for r in ranks:
            if counts[r] < 3:
                continue
            if last is not None and r <= last.rank:
                continue
            moves.append(_mk("triple", r, groups[r][:3]))

    # ---------- 三带一 ----------
    if last is None or last.kind == "triple1":
        for r in ranks:
            if counts[r] < 3:
                continue
            if last is not None and r <= last.rank:
                continue
            for kc in _enum_kickers(groups, counts, exclude={r},
                                    need_pairs=0)[:4]:
                moves.append(_mk("triple1", r, groups[r][:3] + kc))

    # ---------- 三带二 ----------
    # 用户规则（11-13）：
    #   · 上家带「2 单」→ 本机可带对子或 2 单
    #   · 上家带「对子」→ 本机**必须**带对子
    if last is None or last.kind == "triple2":
        _need_pair_only = (last is not None
                           and getattr(last, "kicker_is_pair", False))
        for r in ranks:
            if counts[r] < 3:
                continue
            if last is not None and r <= last.rank:
                continue
            if _need_pair_only:
                for kc in _enum_kickers(groups, counts, exclude={r},
                                        need_pairs=1)[:4]:
                    moves.append(_mk("triple2", r, groups[r][:3] + kc,
                                     kicker_is_pair=True))
            else:
                # 上家带的是「2 单」。
                #
                # **兼容当前游戏 bug**（用户 11-13）：游戏只接受用 2 单接，
                # 所以跟牌时**只枚举 2 单方案**；等游戏修复后把
                # `set_triple2_2sing_accept_pair(True)` 打开即可恢复
                # 「对子也能接」。
                from robot.engine.pdk_cards import (
                    triple2_2sing_accept_pair as _accept_pair)
                _allow_pair = _accept_pair()
                # 首出或游戏已修复 → 枚举带对子方案
                if last is None or _allow_pair:
                    for kc in _enum_kickers(groups, counts, exclude={r},
                                            need_pairs=1)[:2]:
                        moves.append(_mk("triple2", r, groups[r][:3] + kc,
                                         kicker_is_pair=True))
                # 带 2 张散牌的方案（跟牌时这是唯一可行方案）
                if last is None or not _allow_pair:
                    for kc in _enum_kickers(groups, counts, exclude={r},
                                            need_pairs=0, count=2)[:2]:
                        if len(kc) == 2:
                            moves.append(_mk("triple2", r,
                                             groups[r][:3] + kc,
                                             kicker_is_pair=False))

    # ---------- 顺子 ----------
    if last is None or last.kind == "straight":
        seq_ranks = [r for r in ranks if r <= _SEQ_MAX]
        lengths = ([last.units] if last is not None
                   else range(_STRAIGHT_MIN, len(seq_ranks) + 1))
        for L in lengths:
            if L < _STRAIGHT_MIN:
                continue
            for start in _consecutive_start(seq_ranks, L):
                if last is not None and start <= last.rank:
                    continue
                cards = [groups[start + i][0] for i in range(L)]
                if any(start + i not in counts for i in range(L)):
                    continue
                moves.append(_mk("straight", start, cards, units=L))

    # ---------- 连对 ----------
    if last is None or last.kind == "pair_seq":
        pr = [r for r in ranks if counts[r] >= 2 and r <= _SEQ_MAX]
        units_list = ([last.units] if last is not None
                      else range(_PAIR_SEQ_MIN, len(pr) + 1))
        for U in units_list:
            if U < _PAIR_SEQ_MIN:
                continue
            for start in _consecutive_start(pr, U):
                if last is not None and start <= last.rank:
                    continue
                cards = []
                for i in range(U):
                    cards.extend(groups[start + i][:2])
                moves.append(_mk("pair_seq", start, cards, units=U))

    # ---------- 飞机（纯 / 带单 / 带对）----------
    tr = [r for r in ranks if counts[r] >= 3 and r <= _SEQ_MAX]
    for kind, extra_per in (("plane", 0), ("plane1", 1), ("plane2", 2)):
        if last is not None and last.kind != kind:
            continue
        units_list = ([last.units] if last is not None
                      else range(_PLANE_MIN, len(tr) + 1))
        for U in units_list:
            if U < _PLANE_MIN:
                continue
            for start in _consecutive_start(tr, U):
                if last is not None and start <= last.rank:
                    continue
                base = []
                for i in range(U):
                    base.extend(groups[start + i][:3])
                if kind == "plane":
                    moves.append(_mk("plane", start, base, units=U))
                    continue
                exclude = {start + i for i in range(U)}
                if extra_per == 1:
                    kickers = _enum_kickers(groups, counts, exclude=exclude,
                                            need_pairs=0, count=U)
                else:
                    kickers = _enum_kickers(groups, counts, exclude=exclude,
                                            need_pairs=2, count=U)
                if kickers:
                    cards = base + kickers[0]
                    moves.append(_mk(kind, start, cards, units=U))

    # ---------- 炸弹 ----------
    for r in ranks:
        if counts[r] < 4:
            continue
        if last is not None and last.is_bomb() and r <= last.rank:
            continue
        moves.append(_mk("bomb", r, groups[r][:4]))

    # 去重（同牌型同主牌力同张数视为同一手，保留第一个）
    seen = set()
    out = []
    for m in moves:
        key = (m.kind, m.rank, m.length, m.units, m.kicker_is_pair)
        if key in seen:
            continue
        seen.add(key)
        out.append(m)
        if len(out) >= MAX_MOVES:
            break
    return out


def _enum_kickers(groups, counts, exclude, need_pairs: int = 0,
                  count: int = 1):
    """枚举垫牌组合（按代价从小到大）。

    need_pairs=0 → 每组带 1 张单牌（优先真散牌，其次拆对/拆三）
    need_pairs=1 → 带 1 个对子
    need_pairs=2 → 带 1 个对子一组（飞机带对用，每单位一组）
    count        → 需要几组

    Returns: List[List[card]]（最多 4 个方案）
    """
    avail_single = []   # (rank, card) 真散牌，优先
    avail_pair = []     # (rank, [c1,c2])
    for r in sorted(counts):
        if r in exclude:
            continue
        n = counts[r]
        if need_pairs == 0:
            if n == 1:
                avail_single.append((r, [groups[r][0]]))
            elif n == 2:
                avail_single.append((r, [groups[r][0]]))   # 拆对子
            elif n >= 3:
                avail_single.append((r, [groups[r][0]]))   # 拆三张
        else:
            if n >= 2:
                avail_pair.append((r, groups[r][:2]))

    if need_pairs == 0:
        pool = avail_single
        if len(pool) < count:
            return []
        # 取最小的 count 张（不同点数）
        picked = pool[:count]
        return [[c for _r, cs in picked for c in cs]]

    pool = avail_pair
    if len(pool) < count:
        return []
    picked = pool[:count]
    return [[c for _r, cs in picked for c in cs]]


def summarize(moves: List[Play]) -> str:
    """把候选列表压缩成可读摘要（日志用）。"""
    if not moves:
        return "无"
    from collections import Counter
    c = Counter(m.kind for m in moves)
    parts = []
    for k, n in c.items():
        from robot.engine.pdk_cards import KIND_NAMES
        parts.append("%s×%d" % (KIND_NAMES.get(k, k), n))
    return " ".join(parts)
