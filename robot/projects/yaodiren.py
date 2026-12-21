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

import logging
import time
from typing import Optional, Tuple

from robot.projects.base import HandlerContext, ProjectHandler

logger = logging.getLogger(__name__)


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
            # **碰牌区分组必须一起传**（用户 12-21）：
            # 只传 meldzone（打散的 tex 列表）时，_meld_tuo_mao() 会走
            # "按张数硬猜"的兜底，要求同牌相邻 → 吃卯/碰卯识别失败 →
            # 碰区卯数/坨数少算（实测 5卯32坨 被算成 4卯28坨）→
            # 下叫判定的 mm 偏小 → 该打梅子55 却打二五25。
            try:
                meld_groups = poco.ydr_meld_groups(root)
            except Exception:
                meld_groups = None
        except Exception:
            return None
        try:
            from robot.stats.ydr_strategy import pick_discard
            return pick_discard(hand, meldzone, is_zhuang, visible,
                                meld_groups)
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
            # **碰牌区分组**（用户 12-09）：含 type/tuo，能正确区分
            # 碰(3张4/8坨)/杀(6/12坨)/吐火(8/16坨)/吃(红牌数)
            try:
                _meld_groups = poco.ydr_meld_groups(root)
                # **诊断**（用户 12-09）：确认 groups 是否读到
                try:
                    logger.info(
                        "[诊断/decide_action] groups=%d组 %s",
                        len(_meld_groups or []),
                        [(g.get("type"), g.get("tuo"))
                         for g in (_meld_groups or [])])
                except Exception:
                    pass
            except Exception as _ge:
                _meld_groups = None
                try:
                    logger.warning(
                        "[诊断/decide_action] ydr_meld_groups 异常: %r", _ge)
                except Exception:
                    pass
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
            return pick_operation(btns, hand, is_z, meld, fan_ex, _eaten,
                                  _meld_groups)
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
            # **新小局发牌未完成 → 这一拍不决策**（用户 12-16）：
            #   发牌动画期间手牌是半副、庄家标记还是上一局的，
            #   此时算出的「坨N/34或33」不可信，不能据此点「过」放弃起牌。
            if not loop._ydr_deal_settled(hand):
                return (None, "发牌中（%d 张）" % len(hand))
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
        """是否可以偷牌（手上有 4 或 5 张相同 **且理论坨卯达标**）。

        **用户 12-11 规则**：如果玩家不可打（理论坨卯不足），
        那么就不能偷牌，只能过。

        判定口径与起牌一致：`analyze` 的 `can_play`
        （卯≥7 且 坨≥闲33/庄34 且 番≥1）。

        Returns: (can_tou: bool, detail: str)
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
            from robot.stats import ydr_cards as _C
            cnt = _C.counts_of(_C.hand_to_tex(hand))
            hits = [(t, n) for t, n in cnt.items() if n >= 4]
            if not hits:
                return (False, "无可偷（需≥4张相同）")
            desc = ", ".join("%s×%d" % (_C.card_name(t), n)
                             for t, n in hits)
            # **理论坨卯达标校验**（用户 12-11）：不可打 → 不能偷，只能过
            try:
                is_zhuang = bool(loop._ydr_is_zhuang(root))
                from robot.stats import ydr_analyzer as _A
                if not loop._ydr_deal_settled(hand):
                    return (None, "发牌中（%d 张）" % len(hand))
                s = _A.analyze(hand, is_zhuang=is_zhuang)
                if not s.get("can_play", 0):
                    _d = ("不可打（%s 卯%d/7 坨%d/%d 番%d/1）→ 不能偷，只能过"
                          % ("庄" if is_zhuang else "闲",
                             int(s.get("mao", 0) or 0),
                             int(s.get("tuo", 0) or 0),
                             int(s.get("need_tuo", 33) or 33),
                             int(s.get("fan", 0) or 0)))
                    return (False, "有%s，但%s" % (desc, _d))
                _d = "可偷：%s（%s 卯%d/7 坨%d/%d 番%d/1）" % (
                    desc, "庄" if is_zhuang else "闲",
                    int(s.get("mao", 0) or 0),
                    int(s.get("tuo", 0) or 0),
                    int(s.get("need_tuo", 33) or 33),
                    int(s.get("fan", 0) or 0))
                return (True, _d)
            except Exception as e:
                logger.debug("[偷牌] 坨卯判定异常，按可偷处理：%s", e)
                return (True, "可偷：%s" % desc)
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

    @staticmethod
    def _skipped_pong_of(loop, cur_hand=None) -> bool:
        """读取"有碰未碰"标记，**校验是否同一局**（用户 12-15）。

        统计关闭时 `rec=None`、`round_no` 恒为 1，无法靠局号区分 →
        改用**碰牌区快照**：设置标记时记录碰牌区 tex 列表，判定时
        若碰牌区已变化（新局发牌/碰牌），标记失效。

        否则上局残留标记会让同一副牌出现"只能吃"/"碰卯"两种判断。
        """
        if not getattr(loop, "_ydr_skipped_pong", False):
            return False
        # 碰牌区快照校验（优先，统计关闭时也有效）
        _set_meld = getattr(loop, "_ydr_skipped_pong_set_meld", None)
        if _set_meld is not None and cur_hand is not None:
            # cur_hand 这里实际传的是当前 meldzone（见调用处）
            try:
                _cur_meld = list(cur_hand)
                if sorted(str(x) for x in _set_meld) != \
                        sorted(str(x) for x in _cur_meld):
                    return False
            except Exception:
                pass
        # 局号校验（统计开启时）
        try:
            _rec = loop._ydr_recorder()
            _cur = int(getattr(_rec, "round_no", 0) or 0) if _rec else 0
            _set = int(getattr(loop, "_ydr_skipped_pong_set_round", 0) or 0)
            if _set and _cur and _set != _cur:
                return False
        except Exception:
            pass
        return True

    def _handle_kou(self, ctx, root, poco, reason=None) -> bool:
        """扣牌流程（用户 12-11）。

        触发：operate 阶段 act=guo 且理论坨不足（reason 由调用方传入），
        或 kou 阶段（koupai 按钮单独出现）。
        点【扣】→ 二次确认【确定】。
        人工确认模式：先弹操作确认（含原因），确定后再点【扣】，
        再弹二次确认确认，确定后才点【确定】。
        """
        loop = ctx.loop
        if loop is None:
            return False
        _hand = poco.ydr_hand_cards(root)
        _reason = str(reason or "理论坨不足，建议扣牌")
        loop._emit_log_throttled(
            "INFO", "幺地人【诊断/扣牌】%s" % _reason,
            key="ydr_kou_cond", interval=3.0)
        # **扣牌死循环保护**（用户 12-16）：实测「理论坨=33/34 不足」
        # 时点扣→确定→下一轮又判 33/34 → 又扣，无限循环（20:47 卡住）。
        # 原因：理论坨计算漏算了散牌能组成的吃卯（二五25+三四34 本可
        # 组吃卯），导致永远差 1 坨；而扣牌只把"理论杀/吐"实际化，
        # 手里没有 3 张相同牌时扣牌根本改变不了手牌 → 坨数恒定。
        # 同一局扣 2 次仍判不足 → 停止扣牌，改点过（交回正常流程）。
        # **按「理论坨数值」判重**（用户 12-16）：同一坨数已经扣过 →
        # 再扣也改变不了（按规则理论杀/吐未实际化前就计入坨数）
        # → 直接点过，不再浪费两次点击 + 两次弹窗确认。
        _tuo_key = ""
        try:
            import re as _re2
            _m = _re2.search(r"理论坨=(\d+)/", _reason)
            if _m:
                _tuo_key = _m.group(1)
        except Exception:
            _tuo_key = ""
        _last_key = getattr(loop, "_ydr_kou_last_key", None)
        if _tuo_key and _last_key == _tuo_key:
            loop._emit_log_throttled(
                "WARN",
                "幺地人【扣牌】理论坨=%s 已扣过且未改善 → 直接点过"
                "（扣牌改变不了坨数）" % _tuo_key,
                key="ydr_kou_loop", interval=5.0)
            setattr(loop, "_ydr_kou_declined", True)
            _gc = poco.ydr_guo_center(root)
            if _gc and loop._ydr_click(_gc, "过"):
                loop._emit_log("INFO", "幺地人【扣牌】跳过扣牌后已点过")
            return True
        # 兜底：同一局最多扣 3 次（防止坨数在几个值之间来回跳）
        _retry = int(getattr(loop, "_ydr_kou_retry", 0) or 0)
        if _retry >= 3:
            loop._emit_log_throttled(
                "WARN",
                "幺地人【扣牌】本局已扣 %d 次仍判不足 → 停止扣牌改点过"
                % _retry,
                key="ydr_kou_loop2", interval=5.0)
            setattr(loop, "_ydr_kou_declined", True)
            _gc = poco.ydr_guo_center(root)
            if _gc and loop._ydr_click(_gc, "过"):
                loop._emit_log("INFO", "幺地人【扣牌】停止扣牌后已点过")
            return True
        setattr(loop, "_ydr_kou_retry", _retry + 1)
        setattr(loop, "_ydr_kou_last_key", _tuo_key)
        # 人工确认模式：先弹操作确认（含原因）
        if loop.confirm_mode:
            _ai = {"action": "kou", "reason": _reason,
                   "hand": _hand, "phase": "kou", "prio": 2,
                   "from_draw": False, "buttons": {}}
            _ok = loop._ydr_wait_action_confirm(_ai)
            if not _ok:
                if getattr(loop, "ydr_x_closed", False):
                    return True
                loop._emit_log("INFO", "幺地人【扣牌】人工取消 → 不扣，改点过")
                # **标记本局已拒绝扣牌**（用户 12-14）：阻止下一轮再弹
                setattr(loop, "_ydr_kou_declined", True)
                # **取消扣牌后必须点过释放 operate**，否则问询不释放 → 反复弹
                _gc = poco.ydr_guo_center(root)
                if _gc and loop._ydr_click(_gc, "过"):
                    loop._emit_log("INFO", "幺地人【扣牌】取消后已点过")
                return True
        # 点【扣】
        _kp = poco._find_by_path(root, poco.PATHS["ydr_koupai"])
        if not _kp or not loop._ydr_click(poco._node_center(_kp[0]), "扣"):
            loop._emit_log("WARN", "幺地人【扣牌】点击【扣】失败")
            return True
        loop._emit_log("INFO", "幺地人【扣牌】已点击【扣】，等待二次确认")
        # 二次确认弹窗：黄色按钮下的 Text = 「确 定」（用户 12-11）
        import time as _t
        for _ in range(10):
            _t.sleep(0.1)
            _r2 = poco._dump()
            _qd = poco._find_by_path(_r2, poco.PATHS["ydr_alert_confirm"])
            if not _qd:
                continue
            _btn = _qd[0]
            _txt = ""
            for _ch in poco._iter_nodes(_btn):
                _tt = str((_ch.get("payload") or {}).get("text") or "")
                if _tt:
                    _txt += _tt
            _txt_clean = _txt.replace(" ", "").replace("\u3000", "")
            if "确定" not in _txt_clean:
                loop._emit_log(
                    "WARN", "幺地人【扣牌】二次确认按钮文本非确定（%r），不点"
                    % _txt)
                setattr(loop, "_ydr_kou_declined", True)
                _gc4 = poco.ydr_guo_center(root)
                if _gc4 and loop._ydr_click(_gc4, "过"):
                    loop._emit_log("INFO", "幺地人【扣牌】文本不符后已点过")
                return True
            # 人工确认模式：二次确认弹窗也要人工确认
            if loop.confirm_mode:
                _ai2 = {"action": "kou_confirm",
                        "reason": "二次确认：确定执行扣牌？",
                        "hand": _hand, "phase": "kou", "prio": 2,
                        "from_draw": False, "buttons": {}}
                _ok2 = loop._ydr_wait_action_confirm(_ai2)
                if not _ok2:
                    if getattr(loop, "ydr_x_closed", False):
                        return True
                    loop._emit_log("INFO", "幺地人【扣牌】二次确认取消 → 不扣，改点过")
                    setattr(loop, "_ydr_kou_declined", True)
                    _gc2 = poco.ydr_guo_center(root)
                    if _gc2 and loop._ydr_click(_gc2, "过"):
                        loop._emit_log("INFO", "幺地人【扣牌】二次取消后已点过")
                    return True
            _c = poco._node_center(_btn)
            if _c and loop._ydr_click(_c, "确定"):
                loop._emit_log("INFO", "幺地人【扣牌】已点击【确定】→ 扣牌完成")
            else:
                loop._emit_log("WARN", "幺地人【扣牌】点击【确定】失败")
            return True
        loop._emit_log("WARN", "幺地人【扣牌】二次确认弹窗未出现 → 放弃扣牌并点过")
        setattr(loop, "_ydr_kou_declined", True)
        _gc3 = poco.ydr_guo_center(root)
        if _gc3 and loop._ydr_click(_gc3, "过"):
            loop._emit_log("INFO", "幺地人【扣牌】弹窗未出现后已点过")
        return True


    def handle_phase(self, ctx: HandlerContext, phase: str,
                    root, poco, rec, stats_on: bool) -> bool:
        """按阶段执行动作（用户 11-20 流程图）。

        Returns: True 表示本步已处理（调用方应结束 step）
        """
        loop = ctx.loop
        if loop is None:
            return False
        try:
            # ---------- 起牌阶段 ----------
            if phase == "qi":
                st = poco.ydr_qi_state(root)
                if not st.get("present"):
                    return False
                c = st.get("center")
                # **算法判定可起**（Poco 区分不了高亮/置灰）
                _hq = loop._ydr_handler_call("can_qi", None)
                if _hq is not None:
                    _can, _detail = _hq
                else:
                    _can, _detail = loop._ydr_can_qi(root, poco)
                # _can is None：发牌未完成 → 不点「起」也不点「过」，等下一拍
                if _can is None:
                    loop._emit_log_throttled(
                        "DEBUG", "幺地人【起牌】等待（%s）" % _detail,
                        key="ydr_qi_wait", interval=2.0)
                    return True
                if _can:
                    # 【起】可能被游戏置灰（Poco 读不出置灰态）：点了几次界面没反应
                    # 就判定禁用，改点【过】破局，避免每秒空点直到小局卡死
                    # 计数只在 _ydr_click 真送出点击后才 +1：adb 未连接时
                    # 点击返回 False、界面也不会变，那不是置灰（用户 12-17）
                    _try_n = loop._ydr_retry_peek("qi", _detail)
                    if _try_n >= loop.YDR_BTN_MAX_TRY:
                        gc0 = poco.ydr_guo_center(root)
                        if gc0 and loop._ydr_click(gc0, "过"):
                            loop._emit_log(
                                "WARNING",
                                "幺地人【起牌】【起】连点 %d 次界面无变化"
                                "（游戏置灰）→ 改点【过】" % _try_n)
                            loop._ydr_retry_clear("qi")
                            return True
                    if c and loop._ydr_click(c, "起"):
                        loop._ydr_retry_note("qi", _detail)
                        loop._emit_log(
                            "INFO", "幺地人【起牌】可起（%s）→ 已点击【起】"
                            % _detail)
                        return True
                else:
                    gc = poco.ydr_guo_center(root)
                    if gc and loop._ydr_click(gc, "过"):
                        loop._emit_log(
                            "INFO", "幺地人【起牌】不可起（%s）→ 已点击【过】"
                            % _detail)
                        return True
                return True

            # ---------- 偷牌阶段 ----------
            if phase == "tou":
                st = poco.ydr_tou_state(root)
                if not st.get("present"):
                    return False
                c = st.get("center")
                _ht = loop._ydr_handler_call("can_tou", None)
                if _ht is not None:
                    _can_tou, _tou_detail = _ht
                else:
                    _can_tou, _tou_detail = loop._ydr_can_tou(root, poco)
                if _can_tou is None:
                    loop._emit_log_throttled(
                        "DEBUG", "幺地人【偷牌】等待（%s）" % _tou_detail,
                        key="ydr_tou_wait", interval=2.0)
                    return True
                if _can_tou:
                    # 同【起】：Poco 读不出【偷】的置灰态，靠连点无反应反推
                    # 同【起】：只在点击真正送出后才计数（adb 断连不算）
                    _tou_n = loop._ydr_retry_peek("tou", _tou_detail)
                    if _tou_n >= loop.YDR_BTN_MAX_TRY:
                        gt0 = poco.ydr_guo_center(root)
                        if gt0 and loop._ydr_click(gt0, "过"):
                            loop._emit_log(
                                "WARNING",
                                "幺地人【偷牌】【偷】连点 %d 次界面无变化"
                                "（游戏置灰）→ 改点【过】" % _tou_n)
                            loop._ydr_retry_clear("tou")
                            return True
                    if c and loop._ydr_click(c, "偷"):
                        loop._ydr_retry_note("tou", _tou_detail)
                        loop._emit_log(
                            "INFO", "幺地人【偷牌】可偷（%s）→ 已点击【偷】"
                            % _tou_detail)
                        return True
                else:
                    gc = poco.ydr_guo_center(root)
                    if gc and loop._ydr_click(gc, "过"):
                        loop._emit_log(
                            "INFO", "幺地人【偷牌】不可偷（%s）→ 已点击【过】"
                            % _tou_detail)
                        return True
                return True

            # ---------- 游戏中操作问询（胡/吐/杀/碰/吃/过）----------
            if phase == "operate":
                btns = poco.ydr_operate_buttons(root)
                hand = poco.ydr_hand_cards(root)
                is_z = loop._ydr_is_zhuang(root)
                meld = poco.ydr_meldzone_cards(root)
                # **诊断**（用户 12-09）：吃按钮存在却未弹确认/自动点过
                try:
                    loop._emit_log_throttled(
                        "INFO",
                        "幺地人【诊断/operate】进入 按钮=%s 手牌%d张 "
                        "庄=%s 碰牌区%d张"
                        % (sorted(k for k, v in btns.items() if v),
                           len(hand), is_z, len(meld)),
                        key="ydr_operate_enter", interval=3.0)
                except Exception:
                    pass
                # **被吃/碰/杀/吐的目标牌**（用户 11-20）：
                # 来源 = playcardviews（本家/下家/上家摸打区），
                # 这是问询阶段就能读到的被操作牌。
                _eaten = None
                _eaten_loc = None
                try:
                    # **同时读位置**（用户 12-09）：同级操作按 loc0>loc3>loc1 排序
                    _eaten, _eaten_loc = poco.ydr_playcard_with_loc(root)
                    if _eaten is None:
                        _eaten = poco.ydr_playcard_tex(root)
                except Exception:
                    _eaten = None
                if _eaten is None:
                    # 备用：chowview 已弹出时从其 card 读
                    try:
                        _eaten = poco.ydr_chowview_eaten(root)
                    except Exception:
                        _eaten = None
                try:
                    fan_ex = poco.ydr_fan_exhausted(root)
                except Exception:
                    fan_ex = None
                # **项目隔离重构（步骤 3a，用户 12-01）**：
                # 操作决策改走项目 handler；None/异常 → 回落现有逻辑。
                act, why = None, ""
                _diag_src = ""
                try:
                    from robot.projects import (
                        get_handler as _gh, handler_implements as _hi,
                        HandlerContext as _HCtx,
                    )
                    _h = _gh(getattr(loop.kb, "id", "") or "")
                    _diag_hid = getattr(loop.kb, "id", "") or ""
                    _diag_have = _hi(_h, "decide_action")
                    if _diag_have:
                        _res = _h.decide_action(_HCtx(loop))
                        if _res:
                            act, why = _res
                            _diag_src = "handler"
                except Exception as _e:
                    logger.debug("[项目隔离] decide_action 异常（回落）：%s", _e)
                    _diag_src = "handler异常"
                if act is None:
                    try:
                        from robot.stats.ydr_strategy import pick_operation as _po
                        act, why = _po(btns, hand, is_z, meld, fan_ex, _eaten)
                        _diag_src = _diag_src or "pick_operation"
                    except Exception as _e2:
                        # **关键**（用户 12-09）：pick_operation 异常会让
                        # handle_phase 抛出去 → 上层返回 False → 兜底点过。
                        loop._emit_log(
                            "WARN",
                            "幺地人【诊断/决策异常】pick_operation 抛异常：%r"
                            "（kb.id=%r）" % (_e2, _diag_hid))
                        raise
                # **诊断**（用户 12-09）：记录决策来源，定位"进入operate却未决策"
                try:
                    loop._emit_log_throttled(
                        "INFO",
                        "幺地人【诊断/来源】act=%s src=%s kb.id=%r"
                        % (act, _diag_src or "未设置", _diag_hid),
                        key="ydr_decide_src", interval=3.0)
                except Exception:
                    pass
                if act == "none":
                    loop._emit_log_throttled(
                        "INFO", "幺地人【操作】无按钮可点（%s）" % why,
                        key="ydr_operate_none", interval=5.0)
                    return True
                # **诊断**（用户 12-09）：记录最终决策（吃/过/碰…）
                try:
                    loop._emit_log_throttled(
                        "INFO", "幺地人【诊断/决策】act=%s why=%s eaten=%r"
                        % (act, why[:60], _eaten),
                        key="ydr_operate_act", interval=3.0)
                except Exception:
                    pass
                # **有碰未碰标记**（用户 12-11）：出现碰按钮但选择不碰
                # → 本小局后续这对只能组吃卯，不能碰（持续有效）。
                if ("pong" in btns and btns.get("pong")) and act != "pong":
                    setattr(loop, "_ydr_skipped_pong", True)
                    # **记录设置时的局号**（用户 12-15）：判定时校验，
                    # 防止上局残留标记污染本局。
                    try:
                        _rec = loop._ydr_recorder()
                        setattr(loop, "_ydr_skipped_pong_set_round",
                                int(getattr(_rec, "round_no", 0) or 0)
                                if _rec else 0)
                        # 碰牌区快照（统计关闭时靠它判定新局）
                        setattr(loop, "_ydr_skipped_pong_set_meld",
                                list(poco.ydr_meldzone_cards(root)))
                    except Exception:
                        setattr(loop, "_ydr_skipped_pong_set_round", 0)
                        setattr(loop, "_ydr_skipped_pong_set_meld", None)
                    loop._emit_log(
                        "INFO", "幺地人【有碰未碰】出现碰按钮但未碰"
                        "（act=%s，局号=%s）→ 本局标记：对子只能组吃卯"
                        % (act, getattr(loop, "_ydr_skipped_pong_set_round", "?")))
                # **扣牌判定**（用户 12-11）：act=guo 且理论坨不足
                # → 不点过，直接触发扣牌流程。
                # **本局已拒绝扣牌 → 跳过扣牌判定**（用户 12-14）：
                # 取消扣牌后若不拦，下一轮又判 guo+不足 → 又弹，
                # 形成 8 秒内反复弹窗。
                _kou_declined = bool(getattr(
                    loop, "_ydr_kou_declined", False))
                if act == "guo" and not _kou_declined:
                    _kp_node = poco._find_by_path(
                        root, poco.PATHS["ydr_koupai"])
                    if _kp_node:
                        try:
                            from robot.stats.ydr_strategy import check_kou_needed
                            _vis = list(getattr(poco, "ydr_desk_cards",
                                                lambda r=None: [])() or [])
                            try:
                                _vis = poco.ydr_desk_cards(root) or []
                            except Exception:
                                pass
                            # **必须用 ydr_meld_groups**（用户 12-14）：
                            # 碰牌区牌在 tex 列表里是打散的，按 tex 顺序猜
                            # 会把 8坨3卯 误算成 3坨2卯 → 误弹扣牌。
                            try:
                                _mg = poco.ydr_meld_groups(root)
                            except Exception:
                                _mg = None
                            _need_kou, _kwhy = check_kou_needed(
                                hand, is_z, meld, visible_cards=_vis,
                                skipped_pong=self._skipped_pong_of(loop, meld),
                                meld_groups=_mg)
                            loop._emit_log(
                                "INFO", "幺地人【诊断/扣牌判定】%s" % _kwhy)
                            if _need_kou:
                                # 直接触发扣牌确认（不点过）
                                return self._handle_kou(ctx, root, poco,
                                                        reason=_kwhy)
                        except Exception as e:
                            loop._emit_log(
                                "WARN", "幺地人【扣牌判定】异常：%s" % e)
                # **人工确认**（用户 11-20）：除只有【过】外需确认
                _only_guo = (list(btns.get(k) for k in btns if btns[k])
                             and all(k == "guo" for k in btns if btns[k]))
                # **杀/吐不弹人工确认**（用户 11-20）：直接点
                _no_confirm = act in ("sha", "tu")
                if loop.confirm_mode and not _only_guo and not _no_confirm:
                    _prio = {"hu": 0, "tu": 1, "sha": 2, "pong": 3,
                             "chi": 4}.get(act, 9)
                    _ai = {"action": act, "reason": why,
                           "eaten": _eaten or "",
                           "eaten_loc": _eaten_loc or "",
                           "hand": hand, "phase": "operate",
                           "prio": _prio, "from_draw": False,
                           "buttons": {k: True for k in btns if btns[k]}}
                    _ok = loop._ydr_wait_action_confirm(_ai)
                    if not _ok:
                        if getattr(loop, "ydr_x_closed", False):
                            # **X 关闭**（用户 11-20）：本轮不点任何按钮
                            loop._emit_log(
                                "INFO", "幺地人【操作】X 关闭 → 本轮不点按钮")
                            return True
                        # 用户取消 → 改点过
                        _g = btns.get("guo")
                        if _g and loop._ydr_click(_g, "过"):
                            loop._emit_log("INFO", "幺地人【操作】人工取消 → 已点过")
                        return True
                    loop._emit_log("INFO", "幺地人【操作】人工确认 → 执行 %s" % act)
                target = btns.get(act)
                # **无该按钮可点**（用户 12-09）：决策 = 某动作但界面没这个
                # 按钮（如只有 pong 却判 guo）→ 不点击、不刷"点击失败"，
                # 等系统自动取消/下一轮再看，避免 operate 阶段空转刷屏。
                if target is None:
                    loop._emit_log_throttled(
                        "INFO",
                        "幺地人【操作】决策=%s 但界面无该按钮（按钮=%s）"
                        "→ 本轮不点击，等系统处理" % (
                            act, sorted(k for k, v in btns.items() if v)),
                        key="ydr_no_btn_%s" % act, interval=5.0)
                    return True
                if loop._ydr_click(target, act):
                    # **点击成功后失效 step 内的 dump 缓存**（用户 12-21）：
                    # `_dump()` 有 step 级缓存（_step_root_valid），操作后在同一
                    # step 内再 dump 会返回**操作前的旧树** → 吃二级弹窗、
                    # 碰牌区都读不到最新状态（实测 碰后 1 秒的出牌诊断
                    # 仍读到碰之前的 4 垒碰区）。
                    try:
                        poco.end_step()
                    except Exception:
                        pass
                    if _no_confirm:
                        loop._emit_log(
                            "INFO", "幺地人【操作】%s 直接执行（不需确认）" % act)
                    loop._emit_log(
                        "INFO", "幺地人【操作】决策=%s（%s）→ 已点击【%s】"
                        % (act, why, act))
                    # **吃二级选择**（用户 11-20 终版）：
                    #   仅一种组合 → 直接点（不需确认）
                    #   多种组合 + 人工确认 → 弹窗列全部选项由用户选
                    #   多种组合 + 非确认模式 → 决策组合匹配，失败回退坨最高
                    if act == "chi":
                        import time as _t
                        _t.sleep(0.8)          # 等弹窗出现
                        _root2 = poco._dump()
                        _opts = poco.ydr_chow_options(_root2)
                        if len(_opts) <= 1:
                            # **重读**（用户 11-25：多组合时 0.8s 可能
                            # 未渲染完，只读到 1 组 → 再等 0.6s 重读）
                            _t.sleep(0.6)
                            _root2 = poco._dump()
                            _opts = poco.ydr_chow_options(_root2)
                        if not _opts:
                            loop._emit_log(
                                "INFO",
                                "幺地人【吃选择】无弹窗（仅一种吃法或未弹出）")
                            return True
                        if len(_opts) <= 1:
                            # 仅一种：直接点
                            _c = _opts[0].get("center")
                            if _c and loop._ydr_click(_c, "吃组合"):
                                loop._emit_log(
                                    "INFO", "幺地人【吃选择】仅一种组合，已点")
                                return True
                            loop._emit_log(
                                "WARN", "幺地人【吃选择】组合点击失败")
                            return True
                        loop._emit_log(
                            "INFO", "幺地人【吃选择】读到 %d 种组合" % len(_opts))
                        # **多种组合**
                        if loop.confirm_mode:
                            # 人工确认：跨线程请求 UI 弹窗，等用户选
                            _want = getattr(
                                __import__("robot.stats.ydr_strategy",
                                           fromlist=["LAST_CHOW_PAIR"]),
                                "LAST_CHOW_PAIR", None)
                            _idx = loop._ydr_wait_chow_choose(_opts, _want)
                            if _idx == -3:
                                # **操作权失效**（上家已碰/吃成功）
                                # → 本轮不点任何按钮（系统自动取消按钮）
                                loop._emit_log(
                                    "INFO",
                                    "幺地人【吃选择】操作权失效"
                                    "（上家已操作）→ 本轮不点")
                                return True
                            if _idx == -1:
                                # X 关闭/取消 → 本轮不点按钮
                                loop._emit_log(
                                    "INFO",
                                    "幺地人【吃选择】用户取消/X → 本轮不点")
                                return True
                            if 0 <= _idx < len(_opts):
                                _c = _opts[_idx].get("center")
                                if _c and loop._ydr_click(_c, "吃组合"):
                                    loop._emit_log(
                                        "INFO",
                                        "幺地人【吃选择】用户已选第%d组"
                                        % (_idx + 1))
                                    return True
                            loop._emit_log(
                                "WARN", "幺地人【吃选择】组合点击失败")
                            return True
                        # 非确认模式：决策组合匹配 → 坨最高回退
                        _want = getattr(
                            __import__("robot.stats.ydr_strategy",
                                       fromlist=["LAST_CHOW_PAIR"]),
                            "LAST_CHOW_PAIR", None)
                        best = poco.ydr_chow_pick_matching(_root2, _want)
                        if best:
                            _x, _y, _matched = best
                            if loop._ydr_click((_x, _y), "吃组合"):
                                if _matched:
                                    loop._emit_log(
                                        "INFO",
                                        "幺地人【吃选择】已选决策组合（%s）"
                                        % "+".join(
                                            __import__(
                                                "robot.stats.ydr_cards",
                                                fromlist=["card_name"]
                                            ).card_name(x)
                                            for x in (_want or [])))
                                else:
                                    loop._emit_log(
                                        "WARN",
                                        "幺地人【吃选择】决策组合未匹配到"
                                        "界面选项，回退坨最高")
                                return True
                            loop._emit_log(
                                "WARN", "幺地人【吃选择】组合点击失败")
                        else:
                            loop._emit_log(
                                "INFO", "幺地人【吃选择】无弹窗（仅一种吃法或未弹出）")
                    return True
                loop._emit_log_throttled(
                    "WARN", "幺地人【操作】点击【%s】失败（%s）" % (act, why),
                    key="ydr_operate_clickfail", interval=5.0)
                return True

            # ---------- 扣牌阶段（用户 12-11）----------
            # 碰后手牌只剩杀吐牌、且无胡按钮 → 点【扣】→ 二次确认【确定】。
            # 放在 operate 之后：koupai 不是 hu/pong/chi 按钮，
            # ydr_phase 单独判为 "kou"。
            if phase == "kou":
                # koupai 按钮单独出现时，也需判定理论坨不足才扣
                try:
                    from robot.stats.ydr_strategy import check_kou_needed
                    _kh = poco.ydr_hand_cards(root)
                    _km = poco.ydr_meldzone_cards(root)
                    _kv = poco.ydr_desk_cards(root) or []
                    _kiz = bool(loop._ydr_is_zhuang(root))
                    try:
                        _kmg = poco.ydr_meld_groups(root)
                    except Exception:
                        _kmg = None
                    _kneed, _kwhy = check_kou_needed(
                        _kh, _kiz, _km, visible_cards=_kv,
                        skipped_pong=self._skipped_pong_of(loop, _km),
                        meld_groups=_kmg)
                    if not _kneed:
                        loop._emit_log_throttled(
                            "INFO", "幺地人【扣牌】理论坨达标不扣（%s）" % _kwhy,
                            key="ydr_kou_skip", interval=5.0)
                        return False
                    return self._handle_kou(ctx, root, poco, reason=_kwhy)
                except Exception as e:
                    loop._emit_log("WARN", "幺地人【扣牌阶段】判定异常：%s" % e)
                    return False

            # ---------- 小局结算（幺地人：YdrOverPanel）----------
            # **幺地人流程与麻将不同**（用户 11-20）：各机器人各自
            # 点自己模拟器上的按钮，不走"检查员统一点"的模式。
            #   · 有【进入结算】→ 点它（进入大局结算）
            #   · 无【进入结算】、只有【准备开始】→ 黄局：点它（v1.4.78）
            if phase == "settle_over":
                # **小局结算**（1.4.80 版 + xmind 主基调）：
                #   · 有【准备开始】（大局未结束）→ 各机器人点它
                #   · 有【进入结算】（大局结束）→ 调查员随机选 1 个机器人
                #     执行【进入结算】→【再来一局】，其余等通知点【同意】
                _c_next = poco.ydr_settle_click("next", root)
                _c_js = poco.ydr_settle_click("jiesuan", root)
                # **项目隔离重构（步骤 3d，用户 12-01）**：结算决策走 handler。
                # 决策 = "该点哪个按钮"；协同（执行者选取/标记完成）仍在下文。
                _settle_act = None
                try:
                    _is_actor = False
                    try:
                        _sch_d = loop.scheduler
                        _myid = getattr(loop.robot, "id", "")
                        _is_actor = bool(_sch_d.ydr_big_actor() == _myid
                                         or _sch_d.is_ydr_big_actor(_myid))
                    except Exception:
                        _is_actor = False
                    _sd = loop._ydr_handler_call(
                        "decide_settle", None)
                    if _sd is None:
                        from robot.projects import (
                            get_handler as _gh4,
                            handler_implements as _hi4,
                            HandlerContext as _HC4,
                        )
                        _h4 = _gh4(getattr(loop.kb, "id", "") or "")
                        if _hi4(_h4, "decide_settle"):
                            _r4 = _h4.decide_settle(
                                _HC4(self), bool(_c_next), bool(_c_js),
                                _is_actor)
                            if _r4:
                                _settle_act = _r4[0]
                                loop._emit_log_throttled(
                                    "INFO", "幺地人【结算决策】%s（%s）"
                                    % (_settle_act, _r4[1]),
                                    key="ydr_settle_decision", interval=8.0)
                except Exception as _e:
                    logger.debug("[项目隔离] decide_settle 异常（回落）：%s", _e)
                if _c_next and loop._ydr_click(_c_next, "准备开始"):
                    loop._emit_log(
                        "INFO", "幺地人【小局结算】已点击【准备开始】")
                    loop._notify_siblings()
                    return True
                if _c_js:
                    _sch = loop.scheduler
                    _actor = ""
                    try:
                        _actor = _sch.ydr_big_actor()
                        if not _actor:
                            _actor = _sch.begin_ydr_big_settle(
                                getattr(loop.robot, "id", ""))
                    except Exception:
                        _actor = ""
                    if _actor and _actor != getattr(loop.robot, "id", ""):
                        # **只在收到执行者通知后点【同意】**（用户 11-20：
                        # 不主动检查按钮）。执行者点【再来一局】、房间创建
                        # 成功 → mark_ydr_big_done → notify → 本机才点同意。
                        _ready = False
                        try:
                            _ready = bool(_sch.ydr_big_ready())
                        except Exception:
                            _ready = False
                        if _ready:
                            try:
                                _c_ty = poco.button_center("同意",
                                                           root=root)
                            except Exception:
                                _c_ty = None
                            if _c_ty and loop._ydr_click(_c_ty, "同意"):
                                loop._emit_log(
                                    "INFO",
                                    "幺地人【小局结算】已点击【同意】"
                                    "（收到执行者通知）")
                                loop._notify_siblings()
                                return True
                            loop._emit_log_throttled(
                                "INFO",
                                "幺地人【小局结算】已收到通知，"
                                "等待【同意】按钮出现",
                                key="ydr_tongyi_wait", interval=5.0)
                            return True
                        loop._emit_log_throttled(
                            "INFO",
                            "幺地人【小局结算】大局结束 → 等待执行者%s"
                            "点【进入结算】/房间创建通知" % _actor,
                            key="ydr_big_wait", interval=6.0)
                        return True
                    if _c_js and loop._ydr_click(_c_js, "进入结算"):
                        loop._emit_log(
                            "INFO",
                            "幺地人【小局结算】已点击【进入结算】（大局结束）")
                        loop._notify_siblings()
                        return True
                loop._emit_log_throttled(
                    "INFO", "幺地人【小局结算】未找到可点按钮",
                    key="ydr_settle_over_wait", interval=5.0)
                return True

            # ---------- 大局结算（幺地人：YdrAllOverPanel）----------
            if phase == "settle_all":
                _sch = loop.scheduler
                _is_actor = False
                try:
                    _is_actor = _sch.is_ydr_big_actor(
                        getattr(loop.robot, "id", ""))
                except Exception:
                    _is_actor = False
                if _is_actor:
                    _c_og = poco.ydr_settle_click("onegame", root)
                    if _c_og and loop._ydr_click(_c_og, "再来一局"):
                        loop._emit_log(
                            "INFO",
                            "幺地人【大局结算】已点击【再来一局】（执行者）")
                        try:
                            _sch.mark_ydr_big_done(
                                getattr(loop.robot, "id", ""))
                        except Exception:
                            pass
                        loop._notify_siblings()
                        return True
                    loop._emit_log_throttled(
                        "INFO", "幺地人【大局结算】等待【再来一局】按钮",
                        key="ydr_settle_all_wait", interval=5.0)
                    return True
                # 其他机器人：**【同意】在小局结算界面点**（xmind）
                # 大局结算界面只等待（房间已创建）
                loop._emit_log_throttled(
                    "INFO", "幺地人【大局结算】等待房间创建完成",
                    key="ydr_agree_wait", interval=6.0)
                return True

            # ---------- 出牌阶段 ----------
            if phase == "play":
                hand = poco.ydr_hand_cards(root)
                _mz = poco.ydr_meldzone_cards(root)
                _iz = loop._ydr_is_zhuang(root)
                _vis = poco.ydr_all_visible_cards(root)
                # **项目隔离重构（步骤 2，用户 12-01）**：
                # 出牌决策改走项目 handler（robot/projects/yaodiren.py）；
                # handler 返回 None（未注册/异常）→ 回落现有逻辑，
                # 行为与迁移前完全一致。
                tex, why = None, ""
                try:
                    from robot.projects import (
                        get_handler as _gh, handler_implements as _hi,
                        HandlerContext as _HCtx,
                    )
                    _h = _gh(getattr(loop.kb, "id", "") or "")
                    if _hi(_h, "decide_discard"):
                        _res = _h.decide_discard(_HCtx(loop))
                        if _res:
                            tex, why = _res
                except Exception as _e:
                    logger.debug("[项目隔离] decide_discard 异常（回落）：%s", _e)
                if tex is None:
                    from robot.stats.ydr_strategy import pick_discard as _pd
                    tex, why = _pd(hand, _mz, _iz, _vis)
                if tex is None:
                    loop._emit_log_throttled(
                        "WARN", "幺地人【出牌】无法选择（%s）" % why,
                        key="ydr_play_fail", interval=5.0)
                    return True
                # **人工确认**（用户 11-20）：出牌需确认
                if loop.confirm_mode:
                    _ai = {"action": "discard", "card": tex, "reason": why,
                           "hand": hand, "phase": "play", "prio": -1,
                           "from_draw": True, "buttons": {}}
                    _ok = loop._ydr_wait_action_confirm(_ai)
                    if not _ok:
                        if getattr(loop, "ydr_x_closed", False):
                            loop._emit_log(
                                "INFO", "幺地人【出牌】X 关闭 → 本轮不点按钮")
                            return True
                        loop._emit_log(
                            "INFO", "幺地人【出牌】人工取消（稍后重试）")
                        return True
                    loop._emit_log("INFO", "幺地人【出牌】人工确认 → 执行")
                # 找到该牌在手牌区的坐标并**双击**打出
                pos = poco.ydr_card_center(root, tex)
                if pos is None:
                    loop._emit_log_throttled(
                        "WARN", "幺地人【出牌】未找到 %s 的位置（%s）" % (tex, why),
                        key="ydr_play_nopos", interval=5.0)
                    return True
                em_index = loop._primary_emulator_index()
                if em_index is None:
                    return True
                # **双击出牌 + 验证是否生效**（用户 12-16）
                # 原来双击后**不验证**，直接记「已双击打出」→ 游戏若还没
                # 处理（动画/延迟）或双击没生效，下一轮又读到同一张牌 →
                # 反复双击同一坐标。实测机器人2：1707 次出牌里 1516 次
                # 是「1~2 秒内重复打出同一张」，占 89%。
                _n_before = len(hand)
                _cnt_before = list(hand).count(tex)
                _played = False
                for _try in range(2):
                    okc = bool(loop._click_at(em_index, pos[0], pos[1],
                                              times=2, device_coord=True))
                    if not okc:
                        break
                    # 等游戏处理，最多 ~1.6 秒
                    for _ in range(8):
                        time.sleep(0.2)
                        try:
                            _r2 = poco._dump()
                            _h2 = poco.ydr_hand_cards(_r2) or []
                        except Exception:
                            continue
                        # 生效判据：手牌变少，或该牌张数变少
                        if (len(_h2) < _n_before
                                or list(_h2).count(tex) < _cnt_before):
                            _played = True
                            break
                    if _played:
                        break
                if _played:
                    loop._emit_log(
                        "INFO", "幺地人【出牌】已双击打出 %s（%s）" % (tex, why))
                else:
                    loop._emit_log_throttled(
                        "WARN", "幺地人【出牌】双击 %d 次未生效（%s，坐标=%s）"
                        "→ 交给下一轮重新决策" % (3, why, pos),
                        key="ydr_play_ineffective", interval=5.0)
                return True

            return False
        except Exception as e:
            logger.debug("[幺地人] 阶段处理异常：%s", e)
            return False
