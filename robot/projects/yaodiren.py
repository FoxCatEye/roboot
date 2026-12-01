# -*- coding: utf-8 -*-
"""幺地人项目处理器（用户 12-01 项目隔离重构：步骤 2 决策）。

现状（渐进迁移）：
    本文件承载**决策**（出牌建议 + 操作决策）。
    流程（起牌/偷牌/统计/结算）仍在 robot_main.py，
    后续步骤逐步迁入。

迁移完成度：
    [x] 步骤 2  decide_discard（出牌决策 → ydr_strategy.pick_discard）
    [x] 步骤 3a decide_action（操作决策 → ydr_strategy.pick_operation）
    [ ] 步骤 3b 起牌/偷牌判定
    [x] 步骤 3c 统计（记录器/记录手牌/生成报表）
    [x] 步骤 3d 结算决策（decide_settle）
"""
from __future__ import annotations

from typing import Optional, Tuple

from robot.projects.base import HandlerContext, ProjectHandler


class YaodirenHandler(ProjectHandler):
    """幺地人（长牌）项目处理器。"""

    id = "yaodiren"

    # ------------------------------------------------------------------
    # 出牌决策（步骤 2 已迁移）
    # ------------------------------------------------------------------

    def decide_discard(self, ctx: HandlerContext) -> Optional[Tuple[str, str]]:
        """幺地人出牌决策 → ydr_strategy.pick_discard。

        输入从 ctx.loop 的 Poco 提供者取（与 robot_main 现状一致）：
          · ydr_hand_cards        手牌 tex 列表
          · ydr_meldzone_cards    碰牌区
          · _ydr_is_zhuang        是否庄家
          · ydr_all_visible_cards 已现牌（绝张/剩余可见度用）

        Returns:
            (tex, 理由) —— 与 pick_discard 返回一致。
        """
        poco = ctx.poco_game
        loop = ctx.loop
        if poco is None:
            return None
        try:
            root = poco._dump()
            hand = poco.ydr_hand_cards(root)
            meldzone = poco.ydr_meldzone_cards(root)
            is_zhuang = bool(loop._ydr_is_zhuang(root))
            visible = poco.ydr_all_visible_cards(root)
        except Exception:
            return None
        try:
            from robot.stats.ydr_strategy import pick_discard
            return pick_discard(hand, meldzone, is_zhuang, visible)
        except Exception:
            return None

    # ------------------------------------------------------------------
    # 操作决策（步骤 3a 已迁移）
    # ------------------------------------------------------------------

    def decide_action(self, ctx: HandlerContext) -> Optional[tuple]:
        """幺地人操作决策（吃/碰/杠/胡/过）→ ydr_strategy.pick_operation。

        输入从 ctx 的 Poco 提供者取（与 robot_main 现状一致）：
          · ydr_operate_buttons   当前可点按钮 {hu/tu/sha/pong/chi/guo: 坐标}
          · ydr_hand_cards        手牌
          · _ydr_is_zhuang        是否庄家
          · ydr_meldzone_cards    碰牌区
          · ydr_fan_exhausted     绝张
          · 被操作牌（ydr_playcard_tex，备用 ydr_chowview_eaten）

        Returns:
            (action, why) —— action ∈ hu/tu/sha/pong/chi/guo/none。
        """
        poco = ctx.poco_game
        loop = ctx.loop
        if poco is None:
            return None
        try:
            root = poco._dump()
            btns = poco.ydr_operate_buttons(root)
            hand = poco.ydr_hand_cards(root)
            is_z = bool(loop._ydr_is_zhuang(root))
            meld = poco.ydr_meldzone_cards(root)
            _eaten = None
            try:
                _eaten = poco.ydr_playcard_tex(root)
            except Exception:
                _eaten = None
            if _eaten is None:
                try:
                    _eaten = poco.ydr_chowview_eaten(root)
                except Exception:
                    _eaten = None
            try:
                fan_ex = poco.ydr_fan_exhausted(root)
            except Exception:
                fan_ex = None
        except Exception:
            return None
        try:
            from robot.stats.ydr_strategy import pick_operation
            return pick_operation(btns, hand, is_z, meld, fan_ex, _eaten)
        except Exception:
            return None

    # ------------------------------------------------------------------
    # 起牌/偷牌判定（步骤 3b 已迁移）
    # ------------------------------------------------------------------

    def can_qi(self, ctx: HandlerContext) -> Optional[tuple]:
        """是否可以起牌（总卯≥7、坨≥闲33/庄34、番≥1）。

        Returns: (can_qi: bool, detail: str)
        """
        poco = ctx.poco_game
        loop = ctx.loop
        if poco is None:
            return None
        try:
            root = poco._dump()
            hand = poco.ydr_hand_cards(root)
            if not hand:
                return (False, "读不到手牌")
            is_zhuang = bool(loop._ydr_is_zhuang(root))
            from robot.stats import ydr_analyzer as _A
            s = _A.analyze(hand, is_zhuang=is_zhuang)
            detail = ("%s 卯%d/7 坨%d/%d 番%d/1 散牌%d"
                      % ("庄" if is_zhuang else "闲",
                         int(s.get("mao", 0) or 0),
                         int(s.get("tuo", 0) or 0),
                         int(s.get("need_tuo", 33) or 33),
                         int(s.get("fan", 0) or 0),
                         int(s.get("leftover_count", 0) or 0)))
            return (bool(s.get("can_play", 0)), detail)
        except Exception as e:
            return (False, "判定异常：%s" % e)

    def can_tou(self, ctx: HandlerContext) -> Optional[tuple]:
        """是否可以偷牌（手上有 4 或 5 张相同）。

        Returns: (can_tou: bool, detail: str)
        """
        poco = ctx.poco_game
        if poco is None:
            return None
        try:
            root = poco._dump()
            hand = poco.ydr_hand_cards(root)
            if not hand:
                return (False, "读不到手牌")
            from robot.stats import ydr_cards as _C
            cnt = _C.counts_of(_C.hand_to_tex(hand))
            hits = [(t, n) for t, n in cnt.items() if n >= 4]
            if hits:
                desc = ", ".join("%s×%d" % (_C.card_name(t), n)
                                 for t, n in hits)
                return (True, "可偷：%s" % desc)
            return (False, "无可偷（需≥4张相同）")
        except Exception as e:
            return (False, "判定异常：%s" % e)


    # ------------------------------------------------------------------
    # 统计（步骤 3c 已迁移）
    # ------------------------------------------------------------------

    def get_recorder(self, ctx: HandlerContext):
        """取共享统计记录器（挂在 RobotManager 上，三台共用）。

        背景（用户 11-18 实测）：RobotLoop 上**没有** manager 属性，
        统计数据挂在 RobotManager 上。原实现用 getattr(self, "manager")
        恒为 None → 记录器取不到 → 手牌一次都没记录（报表空白）。
        这里通过 manager 模块单例 + emulator_manager 反向引用 + 兜底。
        """
        loop = ctx.loop
        try:
            from robot import manager as _mgr_mod
            g = getattr(_mgr_mod, "_LAST_MANAGER", None)
            if g is not None:
                rec = getattr(g, "ydr_recorder", None)
                if rec is not None:
                    return rec
            em = getattr(loop, "emulator_manager", None)
            for attr in ("robot_manager", "owner", "_owner"):
                g = getattr(em, attr, None)
                if g is not None and getattr(g, "ydr_recorder", None) is not None:
                    return g.ydr_recorder
            mgr = getattr(loop, "manager", None)
            if mgr is not None:
                return getattr(mgr, "ydr_recorder", None)
            return None
        except Exception:
            return None

    def record_hand(self, ctx: HandlerContext, hand, stat):
        """记录一手牌到统计（每局每台只记一次）。

        Returns: (recorded: bool, round_no: int) —— 失败时 recorded=False。
        """
        rec = self.get_recorder(ctx)
        if rec is None:
            return (False, 0)
        try:
            rid = getattr(ctx.robot, "id", "") if ctx.robot else ""
            fine = rec.record_hand(rid, hand, stat)
            return (bool(fine), int(getattr(rec, "round_no", 0) or 0))
        except Exception:
            return (False, 0)

    def finish_report(self, ctx: HandlerContext) -> Optional[str]:
        """生成统计报表（HTML）并返回文件路径。"""
        rec = self.get_recorder(ctx)
        if rec is None:
            return None
        try:
            from robot.stats import report_html as _R
            rec.finish()
            path = _R.default_report_path()
            saved = _R.save_html(rec, path)
            return saved or None
        except Exception:
            return None


    # ------------------------------------------------------------------
    # 结算决策（步骤 3d 已迁移）
    # ------------------------------------------------------------------

    def decide_settle(self, ctx: HandlerContext, has_next: bool,
                      has_jiesuan: bool, is_actor: bool) -> Optional[tuple]:
        """幺地人结算决策（xmind 主基调 + 用户 11-20/1.4.80）。

        规则：
          ① 小局结算
             · 有【准备开始】（大局未结束）→ 各机器人**各点各的**：next
             · 有【进入结算】（大局结束）→ 执行者点 jiesuan，
               其余机器人 wait（等【同意】在小局结算界面点）
          ② 大局结算
             · 执行者 → 点【再来一局】：again
             · 其他   → 等待房间创建：wait

        Returns: (action, why)
        """
        if has_next:
            return ("next", "有【准备开始】（大局未结束，各点各的）")
        if has_jiesuan:
            if is_actor:
                return ("jiesuan", "本机是大局结算执行者")
            return ("wait", "非执行者，等【同意】")
        # 无按钮：看是否大局结算阶段（由框架传 has_jiesuan=False 区分）
        if is_actor:
            return ("again", "大局结算执行者点【再来一局】")
        return ("wait", "等待房间创建完成")
