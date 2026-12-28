# -*- coding: utf-8 -*-
"""决策引擎：根据当前牌局快照输出一次决策（打什么 / 胡 / 过 / 碰杠）。

职责边界：
    - 只负责「给定完整快照 → 输出 Decision」
    - 不做图像识别、不做点击、不做 UI
    - 通过 advisor.tiles 计算向听/听牌/有效进张
    - 通过 StrategyEngine 叠加知识库策略（禁用牌、风格、分数表）

对外主要入口：DecisionEngine.decide(snapshot, rules, kb_strategy, ctx)
"""
import logging
import time
from collections import Counter
from typing import Optional

from robot.paths import load_tiles
from robot.engine import rongchang_score as _rc
from robot.engine.state import (
    Decision, DiscardCandidate, GameSnapshot,
)

# **荣昌计分决策项目白名单**（用户 12-25）：仅荣昌麻将 / 荣昌幺鸡变启用，
#   綦江 / 血战 / 跑得快 / 幺地人不受荣昌番型表与低分不胡影响。
_RC_SCORE_PROJECTS = frozenset({"rongchang_mahjong", "rongchang_yaojibian"})

logger = logging.getLogger(__name__)


class DecisionEngine:
    """基于 advisor.tiles 与知识库策略的出牌决策器。"""

    def __init__(self, tiles=None):
        """Args:
            tiles: 可注入用于测试的 tiles 模块；默认走 paths.load_tiles()
        """
        self._tiles = tiles or load_tiles()
        self.t = self._tiles
        # 最近一次决策各候选的**番型潜力**（荣昌计分加权用，日志/解释）
        self._last_fan_pot = {}

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------

    def decide(self,
               snapshot: GameSnapshot,
               rules,
               kb_strategy: Optional[dict] = None,
               ctx: Optional[dict] = None) -> Decision:
        """根据当前快照输出一条决策。

        Args:
            snapshot: 牌桌状态
            rules: tiles.Rules 对象（来自知识库）
            kb_strategy: 知识库策略段 dict（可为 None，此时只走 tiles 基础评估）
            ctx: 附加上下文（如 is_draw_phase / is_turn 等）

        Returns:
            Decision 对象
        """
        kb_strategy = kb_strategy or {}
        ctx = ctx or {}
        # **荣昌计分是否启用**（用户 12-25）：仅荣昌两项目；
        #   `ctx["rc_score"]` 显式 False 也可关闭。
        _rc_on = (str(ctx.get("project_id", "") or "") in _RC_SCORE_PROJECTS
                  and bool(ctx.get("rc_score", True)))
        # 14 张手牌 = hand + 刚摸。hand_with_drawn 总是追加 drawn（不判断重复），
        # 保证 _can_win 拿到完整 14 张（胡牌判定）与 rank_discards 的 14 张基础。
        hand = snapshot.hand_with_drawn()
        if not hand:
            return Decision(action="idle", reasoning="无手牌")

        # 副露数量：每碰/杠一次，手牌里需要凑的面子就少一个（4 → 4-n）
        n_melds = snapshot.meld_count() if hasattr(snapshot, "meld_count") else 0
        seen = snapshot.all_visible()
        is_draw_phase = ctx.get("is_draw_phase", True)

        # 1) 先判断能不能胡
        # **计时**（用户 12-10）：定位 decide 内部耗时
        _t_win = time.time()
        _can = self._can_win(hand, rules, seen, n_melds=n_melds)
        _win_ms = int((time.time() - _t_win) * 1000)
        if _can:
            # **荣昌计分：低分胡牌可以放弃**（用户 12-24 确认允许）
            #   三条同时满足才放弃：
            #     ① 牌堆剩余 >= 20（牌还多，有时间做大牌）
            #     ② 本机是庄家
            #     ③ 当前成胡总分 < PASS_THRESHOLD（默认 8 分）
            _score_total, _score_items = _rc.score_completed(
                hand, getattr(snapshot, "my_melds", []) or [])
            _pass = False
            try:
                _deck = ctx.get("deck_count", None)
                _thr = float(kb_strategy.get("rc_pass_threshold", 8) or 8)
                _pass = bool(_rc_on
                             and ctx.get("is_dealer", False)
                             and _deck is not None and int(_deck) >= 20
                             and _score_total < _thr)
            except Exception:
                _pass = False
            if _pass:
                logger.info("[荣昌计分] 放弃低分胡（%s 共 %d 分 < 阈值，"
                            "牌堆 %s 张，庄家）→ 继续做牌",
                            _rc.describe(_score_items), _score_total,
                            ctx.get("deck_count"))
            else:
                return Decision(
                    action="win",
                    recommended=None,
                    score=10.0,
                    confidence=1.0,
                    reasoning="手牌已成胡牌（%d 张%s）｜%s 共 %d 分" % (
                        len(hand), "，%d 副露" % n_melds if n_melds else "",
                        _rc.describe(_score_items), _score_total),
                    metadata={"hand_size": len(hand), "n_melds": n_melds,
                              "rc_score": _score_total,
                              "rc_items": _score_items},
                )

        # 2) 决策要打哪张：先用 tiles.rank_discards 拿到候选
        #    rank_discards 期望 **14 张手牌（含刚摸）**，它自己会遍历"打出 k"，
        #    打出 k 后剩 13 张（score_discard 内部 rest = 14 - k）。
        #    注意：**摸牌也是可打出的候选**——打出刚摸的牌直接下叫/听牌是
        #    常见好选择。此前把 drawn 从 base_13 移除导致摸牌不在候选
        #    （用户 11-10 18:27：打出 1条 可直接下叫（向听 0），但候选无
        #    1条，误选 8筒）。
        hand14 = [k for k in hand]
        base_13 = [k for k in hand14]
        if snapshot.drawn is not None and snapshot.drawn in base_13:
            base_13.remove(snapshot.drawn)  # 13 张基础（不含摸牌），仅用于 _shanten_after 比较
        if not hand14:
            # 极端情况（比如初始只有 1 张），直接打出刚摸的
            return Decision(
                action="discard",
                recommended=snapshot.drawn,
                score=0.0,
                confidence=0.3,
                reasoning="手牌不足，直接打出刚摸牌",
            )

        # **计时**（用户 12-10）：定位 decide 内部耗时
        _t_rank = time.time()
        top, all_cands = self.t.rank_discards(hand14, rules, seen=seen, top_n=12,
                                              n_melds=n_melds)
        _rank_ms = int((time.time() - _t_rank) * 1000)
        if _win_ms >= 300 or _rank_ms >= 300:
            logger.info("[耗时] 麻将决策 胡牌判定 %d ms | 弃牌排序 %d ms",
                        _win_ms, _rank_ms)
        # **副露诊断**（用户 11-20）：碰牌区是已成型坎，不参与剩余
        # 手牌的坎组成 → 副露数必须正确，才能算出正确向听。
        try:
            logger.info("[麻将决策诊断] 手牌%d张(含摸牌%d) 副露%d组 "
                        "→ 需凑面子%d组 期望手牌%d张 | my_melds=%s "
                        "seen非零=%d种",
                        len(hand14),
                        1 if snapshot.drawn is not None else 0,
                        n_melds, max(0, 4 - n_melds),
                        14 - 3 * n_melds,
                        [(m.kind, m.tile_count()) for m in snapshot.my_melds],
                        len([1 for v in seen.values() if v]))
        except Exception:
            pass

        # 3) **多张牌可下叫时，优先按"可胡张数"选**（用户 11-20）：
        #    例：1筒/4筒/7筒 打出都可下叫 → 打 1筒（仍可胡 6 张）
        #    （此规则**优先于**"摸牌优先"，因为它保留最多胡牌机会）
        _tenpai_cands = [c for c in all_cands
                         if c["shanten"] <= 0 and c.get("wins")]
        if len(_tenpai_cands) >= 1:
            # 可下叫候选：按 可胡张数降序 → 有效进张 → 安全性
            _tenpai_cands.sort(
                key=lambda c: (-c.get("win_total", 0), -len(c.get("draws") or []),
                               -c.get("draw_total", 0), -c.get("seen", 0)))
            chosen_raw = _tenpai_cands[0]
        elif snapshot.drawn is not None:
            # 3.1) 若刚摸到的牌就是最优丢弃候选，优先打出
            #      （更贴近「摸牌打这张」的自然决策）
            for c in all_cands:
                if c["kind"] == snapshot.drawn:
                    # 若此牌打出后向听数未增加，则它本身就是好选择
                    if c["shanten"] <= self._shanten_after(base_13, rules, seen,
                                                           keep=snapshot.drawn,
                                                           n_melds=n_melds):
                        chosen_raw = c
                        break
            else:
                chosen_raw = top[0] if top else all_cands[0]
        else:
            chosen_raw = top[0] if top else all_cands[0]

        # 4) 用策略引擎重排（禁用牌 / 风格 / 清一色偏好等）
        scored = self._apply_strategy(all_cands, rules, kb_strategy)

        # 4.5) **荣昌计分加权**（用户 12-24）：番型潜力参与排序
        #   打出某张后剩余手牌的「番型潜力」越高越优先 → 引擎会在
        #   "进张略少但番型分高"时改选番型牌（保清一色/七对/根）。
        try:
            _fan_w = float(kb_strategy.get("rc_fan_weight", 0.5) or 0.0)
        except Exception:
            _fan_w = 0.5
        if _rc_on and _fan_w > 0 and scored:
            _melds = getattr(snapshot, "my_melds", []) or []
            _fan_map = {}
            _new = []
            for _c, _sc in scored:
                try:
                    _rest = list(hand14)
                    _rest.remove(_c["kind"])
                    _pot = _rc.fan_potential(_rest, _melds)
                except Exception:
                    _pot = 0.0
                _fan_map[_c["kind"]] = _pot
                _new.append((_c, _sc + _fan_w * _pot))
            scored = _new
            self._last_fan_pot = _fan_map
        scored.sort(key=lambda x: -x[1])  # 分数降序

        # 5) 如果 chosen 也在 scored 里，直接用它；否则回落到榜首
        chosen = chosen_raw
        chosen_score = 0.0
        for c, s in scored:
            if c["kind"] == chosen["kind"]:
                chosen_score = s
                break
        else:
            chosen = scored[0][0] if scored else chosen
            chosen_score = scored[0][1] if scored else 0.0

        # 6) 安全阀：禁用牌
        forbidden = set(kb_strategy.get("forbidden_tiles", []) or [])
        if chosen["kind"] in forbidden:
            logger.warning("禁用牌 [%s] 被决策引擎避开", self.t.kind_name(chosen["kind"]))
            for c, s in scored:
                if c["kind"] not in forbidden:
                    chosen = c
                    chosen_score = s
                    break

        # 7) 转成 DiscardCandidate 列表
        alts: list = []
        for c, s in scored:
            alts.append(DiscardCandidate(
                kind=c["kind"],
                name=c.get("name", self.t.kind_name(c["kind"])),
                count=c.get("n", 1),
                shanten=c["shanten"],
                win_total=c.get("win_total", 0),
                draw_total=c.get("draw_total", 0),
                safety=c.get("seen", 0),
                score=s,
                reason=self._reason_of(c, chosen["kind"]),
            ))

        # 生成可读的决策依据：说明"为什么是这张"
        reason_text = self._explain_choice(chosen, scored, alts)

        # **荣昌计分说明**（用户 12-24，仅荣昌系）：番型潜力 + 当前牌型
        _fan_note = ""
        if _rc_on:
            try:
                _melds = getattr(snapshot, "my_melds", []) or []
                _rest_chosen = list(hand14)
                _rest_chosen.remove(chosen["kind"])
                _pot = float((self._last_fan_pot or {}).get(chosen["kind"], 0.0))
                if _pot > 0:
                    _fan_note = "｜番型潜力 %.1f（%s）" % (
                        _pot, _rc.explain_potential(_rest_chosen, _melds))
                _cur_total, _cur_items = _rc.score_completed(hand, _melds)
                if _cur_items:
                    _fan_note += "｜当前牌型 %s=%d 分" % (
                        _rc.describe(_cur_items), _cur_total)
            except Exception:
                _fan_note = ""
        if _fan_note:
            reason_text = reason_text + _fan_note

        return Decision(
            action="discard",
            recommended=chosen["kind"],
            score=chosen_score,
            confidence=min(1.0, 0.5 + chosen_score * 0.05),
            reasoning=reason_text,
            alternatives=alts,
            metadata={
                "is_draw_phase": is_draw_phase,
                "top_shanten": min((c["shanten"] for c in top), default=None),
                "rc_fan_pot": float((self._last_fan_pot or {}).get(
                    chosen["kind"], 0.0)),
            },
        )

    # ------------------------------------------------------------------
    # 胡牌判定
    # ------------------------------------------------------------------

    def _can_win(self, hand, rules, seen=None, n_melds=0) -> bool:
        """手牌是否已经成胡牌（含标准型和七对）。

        n_melds = 已有副露数。有副露时手牌张数应为 14-3n，七对不可能成立。
        """
        if len(hand) % 3 != 2:
            return False
        cnt = Counter(hand)
        if self.t._is_win_standard(hand, rules, n_melds=n_melds):
            return True
        if getattr(rules, "seven_pairs", False) and int(n_melds) == 0:
            if self.t._is_win_pairs(hand, rules, n_melds=n_melds):
                return True
        return False

    def _shanten_after(self, base_13, rules, seen, keep, n_melds=0) -> int:
        """若保留 keep 打完剩余，向听数是多少（仅用于内部比较）。"""
        hand = list(base_13) + [keep]
        return self.t.shanten(hand, rules, n_melds=n_melds)

    # ------------------------------------------------------------------
    # 策略应用
    # ------------------------------------------------------------------

    def _apply_strategy(self, all_cands, rules, kb_strategy: dict):
        """对每个候选给出策略调整后的分数。返回 [(raw_cand, score), ...]"""
        forbidden = set(kb_strategy.get("forbidden_tiles", []) or [])
        style = kb_strategy.get("style", "balanced")
        prefer = kb_strategy.get("prefer_suits") or []
        score_map = kb_strategy.get("score_table") or {}

        scored = []
        for c in all_cands:
            k = c["kind"]
            base = float(c.get("score", 0.0))
            s = base

            # 基础排序 key：向听优先（越小越好），有效进张越多越好
            shanten = c["shanten"]
            draws = c.get("draw_total", 0)
            wins = c.get("win_total", 0)
            # 一个粗略的连续分数：向听每降一档给 10 分，进张每张 0.3，
            # 听牌张数每张 0.5
            # **已听牌时不重复计分**（用户 11-20）：已听牌候选的
            # "有效进张"就是"胡牌牌张数"（draws == wins）→ 只算一次。
            if shanten <= 0 and wins:
                s = 100 - shanten * 10 + wins * 0.5
            else:
                s = 100 - shanten * 10 + draws * 0.3 + wins * 0.5

            # 策略：清一色偏好
            if prefer:
                suit = k // 9 if 0 <= k < 27 else -1
                if suit in prefer and suit >= 0:
                    s += 1.0

            # 策略：禁用牌（大幅降分）
            if k in forbidden:
                s -= 1000

            # 策略：风格
            if style == "conservative":
                s += c.get("seen", 0) * 0.5  # 越多人打过的牌越安全
            elif style == "aggressive":
                # 偏好靠近胡牌的候选（shanten 越小越好）
                if shanten == 0:
                    s += 5.0
                # 更倾向打中间牌
                suit = k // 9 if 0 <= k < 27 else -1
                rank = k % 9 if suit >= 0 else -1
                if 2 <= rank <= 6:
                    s += 0.5

            # 策略：分数表奖励（针对已听牌/听牌多的情况，鼓励某些特定出法）
            if wins > 0:
                for rule_name, weight in score_map.items():
                    if rule_name in ("平胡", "清一色", "清对", "暗七对", "带归"):
                        # 只是粗略加权，实际项目里可以细化
                        if style == "aggressive":
                            s += 0.1 * weight
                        break

            scored.append((c, s))
        return scored

    def _explain_choice(self, chosen, scored, alts) -> str:
        """生成"为什么打这张"的可读说明。"""
        name = self.t.kind_name(chosen["kind"])
        # **已听牌（向听0）时是"胡牌张数"，未听牌是"有效进张"**
        # （用户 11-20）
        if chosen["shanten"] <= 0 and chosen.get("win_total"):
            parts = [
                "打出 %s：打出后向听 %d，胡牌张数 %d 张" % (
                    name, chosen["shanten"], chosen.get("draw_total", 0))
            ]
        else:
            parts = [
                "打出 %s：打出后向听 %d，有效进张 %d 张" % (
                    name, chosen["shanten"], chosen.get("draw_total", 0))
            ]

        # 与次优候选比较，说明相对优势
        others = [a for a in alts if a.kind != chosen["kind"]]
        if others:
            nxt = others[0]
            diff = chosen.get("draw_total", 0) - nxt.draw_total
            if nxt.shanten < chosen["shanten"]:
                parts.append("注意：%s 向听更小(%d)，是被策略过滤后才选此牌"
                             % (nxt.name, nxt.shanten))
            elif diff > 0:
                parts.append("比次选 %s 多 %d 张有效进张" % (nxt.name, diff))
            elif diff < 0:
                parts.append("有效进张比 %s 少 %d 张，但安全性/策略评分更优"
                             % (nxt.name, -diff))
            else:
                parts.append("与次选 %s 进张相当，按安全性择优" % nxt.name)

        # 手上张数说明
        n = chosen.get("n", 1)
        if n >= 2:
            parts.append("手中有 %d 张同牌" % n)

        # 已见张数（安全性）
        seen = chosen.get("seen", 0)
        if seen:
            parts.append("场上已见 %d 张" % seen)

        return "；".join(parts)

    @staticmethod
    def _reason_of(c: dict, chosen_kind: int) -> str:
        parts = [
            "shanten=%d" % c.get("shanten", -1),
            "draw_total=%d" % c.get("draw_total", 0),
        ]
        if c.get("seen", 0) > 0:
            parts.append("seen=%d" % c["seen"])
        return " ".join(parts)
