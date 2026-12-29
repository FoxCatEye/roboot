# -*- coding: utf-8 -*-
"""跑得快（PDK）项目处理器（用户 01-01：每个项目独立文件）。

项目专属规则：
    · 牌型：单张/对子/三张/**三带二**/顺子/连对/飞机/炸弹
      （**没有「三带一」**：用户 12-17 实机确认，出三带一必被游戏拒绝）
    · **炸弹绝不拆**：4 张同点数只当炸弹出，不拆成三张/对子/单张，
      也不当顺子/连对/飞机/三带二的带牌
    · AAA 为炸弹（可选开关 robot.pdk_aaa_bomb）
    · 三带2单 只能被 三带2单 接；三带对子 只能被 三带对子 接（不可混用）
    · 出牌策略：最小代价（手数最少优先，保留大牌）

迁移完成度：
    [x] 步骤 5a choose_play（出牌决策 → pdk_strategy）
    [x] 步骤 5b 流程（step：GPS/结算/问询/抬牌/点击出牌/失败重试）
"""
from __future__ import annotations

import logging
import time
from typing import Optional

from robot.projects.base import HandlerContext, ProjectHandler

logger = logging.getLogger(__name__)


class PdkHandler(ProjectHandler):
    """跑得快。"""

    id = "pdk_paodekuai"

    # ------------------------------------------------------------------
    # 出牌决策（步骤 5a 已迁移）
    # ------------------------------------------------------------------

    def choose_play(self, ctx: HandlerContext,
                    cards, last) -> Optional[list]:
        """选择要出的牌（**最小代价策略**，用户 11-13）。

        Args:
            cards: [(suit, rank, tex, (x,y)), ...]（rank 已是牌力值，2=15）
            last:  上一手的 Play 对象，或 None（本机首出）

        Returns: [(suit, rank), ...]；空表示接不上（需点「不要」）
        """
        loop = ctx.loop
        if loop is None:
            return None
        try:
            from robot.engine import pdk_cards as _pdk
            from robot.engine import pdk_strategy as _strat
            from robot.engine import pdk_moves as _mv
            if not cards:
                return []
            hand = [(c[0], c[1]) for c in cards]

            # 评估上下文：对手剩牌数 + 记牌器
            # **禁用牌型**（用户 12-17）：同牌型连续失败 2 次后本次不再选它，
            # 状态由 `RobotLoop` 维护（`_pdk_note_play_fail`）。
            ectx = {"my_count": len(hand),
                    "banned": set(getattr(loop, "_pdk_banned_kinds", None) or ())}
            try:
                poco = ctx.poco_game
                if poco is not None:
                    root = poco._dump()
                    cnt = poco.pdk_opponent_counts(root) or {}
                    opp = [v for k, v in cnt.items() if k != "down"]
                    if opp:
                        ectx["opp_min_count"] = min(opp)
                    # **下家剩牌数**（用户 12-02 / 12-17，动态判定）
                    #
                    # 下家 = **上家的对侧**（3 人局）：牌桌上「上家出的牌」显示在
                    # 左家位（left）时，下家就是右家位（right），反之亦然。
                    # 2 人局：下家 = 唯一对手（right，取不到再退 left）。
                    #
                    # 原来**硬编码「下家 = right」**，座位一换就指错人：
                    # 实测把 15 张的那台当成下家，漏掉真正报单的对手
                    # → 「下家剩 1 张必须出最大单张」静默失效
                    # → 出小牌被游戏直接拒绝（表现为「点击没生效」）。
                    # 参考实现用「X 出牌后下一个被问询的人 = X 的下家」动态学习
                    # （`AI_robot/_run.py:395-417`），`step()` 里会打 [学习] 日志。
                    try:
                        _n_left = cnt.get("left")
                        _n_right = cnt.get("right")
                        try:
                            _pc = int(loop._pdk_player_count())
                        except Exception:
                            _pc = 3
                        _side = ""
                        try:
                            _side, _scards = poco.pdk_last_play_on_desk(
                                root, player_count=max(2, _pc))
                        except Exception:
                            _side, _scards = None, []
                        if _pc <= 2:
                            _next_side = "right"
                        else:
                            _next_side = {"left": "right",
                                          "right": "left",
                                          "down": "right"}.get(_side or "",
                                                               "right")
                        _n = cnt.get(_next_side)
                        if _n is None and _pc <= 2:
                            # 2 人局：唯一对手的剩牌数可能只挂在 left 上
                            _n, _next_side = _n_left, "left"
                        if _n is None and _n_right is not None:
                            _n, _next_side = _n_right, "right"
                        # ① **学到的下家**（robot_id + 它上报的张数）最可信：
                        #    座位重排后「上家对侧」也可能算错，而学到的映射
                        #    是**观测到的事实**（X 出牌后下一个被问询的人）。
                        _learned_id, _learned_n = "", None
                        try:
                            _sch_n = getattr(loop, "scheduler", None)
                            if _sch_n is not None:
                                _learned_id = str(_sch_n.pdk_next_of(
                                    getattr(getattr(loop, "robot", None),
                                            "id", "") or "") or "")
                                if _learned_id:
                                    _learned_n = _sch_n.pdk_hand_count(
                                        _learned_id)
                        except Exception:
                            _learned_n = None
                        if _learned_n is not None and int(_learned_n) >= 1:
                            _n = int(_learned_n)
                            ectx["next_robot"] = _learned_id
                            ectx["next_side"] = "learned:%s" % _learned_id
                        elif _n is not None:
                            ectx["next_side"] = _next_side
                        if _n is not None:
                            ectx["next_count"] = int(_n)
                            try:
                                loop._pdk_note_next_side(_side, _next_side)
                            except Exception:
                                pass
                            if int(_n) <= 1:
                                loop._emit_log_throttled(
                                    "INFO",
                                    "跑得快：下家（%s）剩 %d 张 → "
                                    "按硬规则必须出最大"
                                    % (ectx.get("next_robot") or _next_side,
                                       int(_n)),
                                    key="pdk_next_bidan", interval=3.0)
                        # **2 人局兜底**（用户 12-29 实测）：下家 = 上家 = 唯一对手，
                        #   侧位取不到时退回 opp_min_count —— 否则 next_count 为
                        #   None → 「下家剩 1 张必出最大」规则静默失效
                        #   （实测 17:07:37 机器人2 出了 10♥ 而不是最大的 2♠）。
                        if ("next_count" not in ectx and _pc <= 2 and opp):
                            try:
                                ectx["next_count"] = int(min(opp))
                                ectx["next_side"] = "opp_min"
                            except Exception:
                                pass
                    except Exception:
                        pass
                    # 记牌器 = 另外两家的手牌分布（各自视角）
                    rec = poco.pdk_recorder(root) or {}
                    if rec:
                        ectx["recorder"] = rec
                        try:
                            from robot.engine.pdk_phase import (
                                describe_recorder, game_phase, PHASE_NAMES)
                            ph = game_phase(len(hand),
                                            ectx.get("opp_min_count"))
                            loop._emit_log(
                                "INFO",
                                "跑得快：阶段=%s 我方%d张 对手最少%d张 记牌器[%s]"
                                % (PHASE_NAMES.get(ph, ph), len(hand),
                                   ectx.get("opp_min_count", -1),
                                   describe_recorder(rec)))
                        except Exception:
                            pass
            except Exception:
                pass

            play = _strat.choose_move(hand, last, ectx)
            if play is None:
                return []
            # 记录候选与决策依据（便于排查）
            try:
                top = _strat.rank_moves(hand, last, ectx, top=3)
                if top:
                    loop._emit_log(
                        "INFO", "跑得快：候选 %s；选定 %s（%s）"
                        % (_mv.summarize([m for _s, m in top]),
                           _pdk.describe(play),
                           "首出" if last is None
                           else "压过 " + _pdk.describe(last)))
            except Exception:
                try:
                    loop._emit_log(
                        "INFO", "跑得快：选定 %s" % _pdk.describe(play))
                except Exception:
                    pass
            return [(c["suit"], c["rank"]) for c in play.cards]
        except Exception as e:
            logger.debug("[跑得快] 选牌异常：%s", e)
            return None

    def step(self, ctx: HandlerContext) -> Optional[object]:
        """跑得快的问询与出牌流程（用户 11-12 定义）。

        流程：
          ① `only_ShowCards/clock` 存在 → 本机被问询
          ② 需要出牌时：把要打的牌**逐个点击（提起）**，
             再点【出牌】（only_ShowCards/showHand/text）
          ③ 点完验证：出牌按钮是否消失；未消失说明提牌出错，
             取消提起后重试
          ④ 出牌成功 → 问询下家

        接牌规则：
          · 首出玩家（其他人都不要）→ 出牌只要符合规则即可
          · 接牌玩家 → 必须大于上家的牌，否则只能点【不要/要不起】

        Returns: Decision 或 None
        """
        loop = ctx.loop
        if loop is None:
            return None
        # **注意**：这里是 handler（不是 loop），必须从 loop 取 poco_game /
        # _use_poco。机械搬运时若写成 getattr(self, ...) 会恒为 None
        # → 误报"仅支持 Poco 模式"（bug 修复 12-02）。
        poco = getattr(loop, "poco_game", None)
        if poco is None or not getattr(loop, "_use_poco", False):
            # 跑得快目前只支持 Poco 模式
            loop._emit_log_throttled(
                "WARN", "跑得快目前仅支持 Poco 模式，请切换识别方式并连接",
                key="pdk_poco_only", interval=15.0)
            return None
        try:
            root = poco._dump()
            if not root:
                return None
            # **GPS「距离显示」弹窗 → 先关掉**（用户 12-16）
            # 它盖住牌桌 → 界面未识别、点击全部落到弹窗上 → 机器人卡死
            # （实测两台同时卡住，日志刷「未识别」）。
            # 控件路径：画布/面板区/IPGPSPanel/4/Content/Close
            try:
                _gc = poco.gps_popup_close_center(root)
            except Exception:
                _gc = None
            if _gc is not None:
                _em = loop._primary_emulator_index()
                if _em is not None and loop._click_at(
                        _em, _gc[0], _gc[1], times=1, device_coord=True):
                    loop._emit_log_throttled(
                        "INFO", "跑得快：关闭 GPS「距离显示」弹窗",
                        key="pdk_gps_close", interval=5.0)
                return None
            # **结算界面必须点按钮**（用户 12-16 实测 15:45 卡死）
            # 「胜利/失败」面板 + 【返回】/【继续游戏】/【再来一局】：
            # 原来直接走到下面的 `pdk_is_card_game` → False → return None
            # → 两台都判「等待其他玩家出牌」→ 大局结算卡死 5 分钟以上。
            try:
                _scr = poco.detect_screen(root)
            except Exception:
                _scr = ""
            if _scr in ("settle_continue", "settle_jiesuan",
                        "bigsettle_invite", "bigsettle_noinvite"):
                # **「再来一局」只让房主/结算方点**（用户 12-16 实测）：
                # 两台都点会互相把对方的邀请弹窗点掉 → 双双掉回大厅。
                # 其余机器人只点「同意」，没有「同意」就安静等待。
                _sch = getattr(loop, "scheduler", None)
                _allow_again = True
                try:
                    # **谁点「再来一局」**（用户 12-17）：优先结算方
                    # （`begin_restart` 指定的那台），否则退到房主
                    # （`pdk_room_owner()` = 执行区第一台）。
                    # 只认 `is_settle_actor()` 会出大问题：没进过重开局流程时
                    # `_settle_actor` 是 None → 每台都判"我不是结算方" →
                    # **没有任何一台去点「再来一局」** → 三台一起卡在大局结算
                    # （实测 16:25 bigsettle_noinvite 等待 29 次）。
                    if _sch is not None:
                        _owner = str(_sch.pdk_room_owner() or "")
                        _me = str(getattr(getattr(loop, "robot", None),
                                          "id", "") or "")
                        _allow_again = bool(_owner) and _owner == _me
                except Exception:
                    _allow_again = True
                _act, _c = poco.pdk_settle_action(root,
                                                 allow_again=_allow_again)
                _em = loop._primary_emulator_index()
                if _act and _c and _em is not None:
                    if loop._click_at(_em, _c[0], _c[1], times=1,
                                      device_coord=True):
                        loop._emit_log_throttled(
                            "INFO", "跑得快：结算界面 → 点击「%s」"
                            % {"continue": "继续游戏", "agree": "同意",
                               "back": "返回（大局结束）",
                               "again": "再来一局"}.get(_act, _act),
                            key="pdk_settle_click", interval=5.0)
                        try:
                            if _sch is not None:
                                _sch.report_screen(loop.robot.id, _scr)
                        except Exception:
                            pass
                else:
                    # **绝不点「返回」**（用户 12-17）：`pdk_settle_action`
                    # 已经不再返回 back，这里也没有任何兜底点击。
                    loop._emit_log_throttled(
                        "INFO",
                        "跑得快：结算界面（%s）暂无可点按钮 → 等待"
                        "（本机%s结算方）"
                        % (_scr, "" if _allow_again else "非"),
                        key="pdk_settle_nobtn", interval=8.0)
                loop._release_turn(acted=False)
                loop._notify_siblings()
                return None
            # **掉回大厅/茶馆 → 自动回房**（用户 12-17）
            #
            # 原来这里直接 return None：机器人一旦掉线被踢回大厅，
            # 主循环只会「等待」，永远回不到牌局。
            # 流程（移植自参考实现 `AI_robot/_run.py`）：
            #   大厅 →【华龙**】→ 茶馆 → 房主点「跑得快[3] 12局」的
            #   【创建房间】并广播房间号 → 其余按房间号点【加入房间】。
            # 只有能定位到控件才点，定位不到就什么都不做（继续等）。
            try:
                _auto_room = True
                try:
                    from config.app_config import get as _cfg
                    _auto_room = bool(_cfg("robot.pdk_room_auto", True))
                except Exception:
                    _auto_room = True
                if _auto_room:
                    from robot.projects.pdk_room import PdkRoomRestore
                    if PdkRoomRestore(loop).handle(root):
                        loop._release_turn(acted=False)
                        loop._notify_siblings()
                        return None
            except Exception as _re:
                logger.debug("[跑得快] 回房流程异常：%s", _re)
            if not poco.pdk_is_card_game(root):
                return None
            # **进牌局 → 复位大厅/房间恢复状态**（2/3 批移植，
            # 对齐 `AI_robot/_run.py:451-453`）：一旦真的进了牌局，说明房间
            # 已就位 —— 之前为「掉回大厅」记下的房间号 / 下家映射 / 手牌数
            # 都该作废，下次掉线要重新走「建房 → 按房号加入」的完整流程。
            if not getattr(loop, "_pdk_in_game", False):
                loop._pdk_in_game = True
                try:
                    _s0 = getattr(loop, "scheduler", None)
                    # 跑得快不使用重开局状态机；万一它被打开过，进牌局就清掉，
                    # 否则主循环会一直走 `_step_restart` 而不处理牌局
                    # （实测 17:21 卡死 8 分钟）。
                    try:
                        if _s0 is not None and _s0.is_restart_mode():
                            _s0.finish_restart("跑得快已回到牌局")
                    except Exception:
                        pass
                    if _s0 is not None and str(_s0.pdk_room_id() or ""):
                        _s0.pdk_clear_room_id()
                        _s0.pdk_clear_next()
                        _s0.pdk_clear_hand_counts()
                        loop._emit_log(
                            "INFO", "跑得快：已进入牌局 → 复位房间号/"
                                    "下家映射/手牌数")
                except Exception:
                    pass
            # ① 是否轮到本机
            if not poco.pdk_is_my_turn(root):
                loop._emit_log_throttled(
                    "INFO", "跑得快：等待其他玩家出牌（本机未被问询）",
                    key="pdk_wait", interval=6.0)
                loop._release_turn(acted=False)
                loop._notify_siblings()
                return None

            cards = poco.pdk_hand_cards(root)
            if not cards:
                loop._emit_log_throttled(
                    "WARN", "跑得快：手牌识别为 0 张，稍后重试",
                    key="pdk_no_hand", interval=3.0)
                return None
            # **小局进度**（逐条对齐 `AI_robot/_run.py:435` 的 `round_no()`）
            # 只在"进入新的一局"时打一条，便于现场核对进度与大局结束。
            try:
                _rnd, _rnd_total = poco.pdk_round_no(root)
            except Exception:
                _rnd, _rnd_total = None, None
            if _rnd is not None and getattr(loop, "_pdk_round_now", None) != _rnd:
                loop._pdk_round_now = _rnd
                loop._emit_log(
                    "INFO", "跑得快：进入第 %d/%d 局"
                    % (_rnd, _rnd_total or 0))
                # **新的大局开始 → 重置牌型统计**（2/3 批移植，对齐
                # `AI_robot/_run.py` 末尾按牌型统计的用法）
                if _rnd == 1:
                    loop._pdk_kind_stats = {}
                    loop._pdk_stats_done = False
            # **一个大局打完 → 汇报牌型使用**（现场核对决策是否合理）
            if (_rnd is not None and _rnd_total and _rnd >= _rnd_total
                    and not getattr(loop, "_pdk_stats_done", False)):
                loop._pdk_stats_done = True
                try:
                    from robot.engine.pdk_cards import KIND_NAMES as _KN
                except Exception:
                    _KN = {}
                _stats = dict(getattr(loop, "_pdk_kind_stats", {}) or {})
                if _stats:
                    loop._emit_log(
                        "INFO",
                        "跑得快：本大局打完 %d 局，牌型使用 %s"
                        % (_rnd_total,
                           " / ".join("%s×%d" % (_KN.get(k, k), v)
                                      for k, v in sorted(_stats.items()))))
            # **三种问询状态**（用户 11-12 提供的完整定义）：
            #   lead   首出玩家        → only_ShowCards：只能出牌
            #   follow 接牌-可接       → show_Normal  ：可出牌/不要/提示
            #   cannot 接牌-不可接     → only_Pass    ：**只能点「要不起」**
            _st = poco.pdk_state(root)
            _st_name = {"lead": "首出", "follow": "接牌-可接",
                        "cannot": "接牌-不可接"}.get(_st, _st)
            # **动态学习下家**（用户 12-17）**不在这里做**。
            #
            # 试过「本机 follow/cannot ⇒ 我就是上一手的下家」，但三台是
            # **并发**读控件树的：非本回合的残留操作区节点
            # （`operate/only_ShowCards` 不清理，见 `_pdk_op_visible` 的说明）
            # 会让没被问询的机器人也报 follow → 实测「robot_3 的下家」
            # 在 robot_1 / robot_2 之间每 2 秒横跳一次。
            #
            # 改成**确定性**判据，放在调度器里（`manager.pdk_add_pass()` /
            # `pdk_set_last_play()`）：**X 出牌后第一个行动的人（出牌或点
            # 「不要」）就是 X 的下家** —— 游戏按座位顺序逐个问询，这个是唯一解。
            # **上报本机手牌数**（用户 12-17）：学到的「下家」要真正可用，
            # 就得让别人能从调度器读到我的张数（参考实现是一进程握两家牌）。
            try:
                _sch_h = getattr(loop, "scheduler", None)
                if _sch_h is not None:
                    _sch_h.pdk_set_hand_count(
                        str(getattr(getattr(loop, "robot", None), "id", "") or ""),
                        len(cards))
            except Exception:
                pass
            loop._emit_log(
                "INFO", "跑得快：轮到本机（%s），手牌 %d 张：%s"
                % (_st_name, len(cards),
                   " ".join(loop._pdk_card_name(s, r)
                            for s, r, _t, _c in cards)))

            # 接牌-不可接 → 直接点「要不起」，不必再算牌
            if _st == "cannot":
                cb = poco.pdk_cannot_button(root)
                em_index = loop._primary_emulator_index()
                if cb is None or em_index is None:
                    loop._emit_log_throttled(
                        "WARN", "跑得快：不可接但未找到「要不起」按钮，稍后重试",
                        key="pdk_no_cannot", interval=4.0)
                    return None
                loop._emit_log("INFO", "跑得快：本机接不上，点「要不起」")
                if loop._click_at(em_index, cb[0], cb[1], times=1,
                                  device_coord=True):
                    loop._acted_this_step = True
                    loop._pdk_clear_pending()
                    loop.scheduler.notify_check()
                return None

            # ② 决定要出的牌
            #
            # **接牌依据改为读桌面控件里的实际出牌**（用户 11-13）：
            # 不再依赖"机器人自己记录的上一手"——那可能漏记/错记
            # （重连、别人代出、状态不同步都会导致判断错）。
            # 桌面控件是唯一可信来源。
            #
            # 判断顺序（以 provider 的实际实现为准）：
            #   · 3 人局：先看**左家**（left，上家），没出再看**右家**（right）
            #   · 2 人局：看 **right**（唯一对手）
            #   对应 `poco_game_provider.pdk_last_play_on_desk()`：
            #   `order = ["right"] if 人数<=2 else ["left","right"]`。
            #   （旧注释写「2 人局看对家 down」，与实现不符 —— 用户 12-17 更正；
            #    跑得快的 down 是本家位，读它只会读到自己的牌。）
            last = loop._pdk_last_from_desk(root)
            if last is not None:
                loop._emit_log(
                    "INFO", "跑得快：桌面识别到上家出牌 %s，据此接牌"
                    % loop._pdk_play_desc(last))
            else:
                loop._emit_log_throttled(
                    "INFO", "跑得快：桌面无上家出牌 → 本机首出",
                    key="pdk_desk_empty", interval=4.0)
            picks = loop._pdk_choose_play(cards, last)
            if not picks:
                # 接不上 → 点【不要】
                pb = poco.pdk_pass_button(root)
                if pb is None:
                    loop._emit_log_throttled(
                        "WARN", "跑得快：需要「不要」但按钮未找到，稍后重试",
                        key="pdk_no_pass", interval=4.0)
                    return None
                em_index = loop._primary_emulator_index()
                if em_index is None:
                    return None
                loop._emit_log(
                    "INFO", "跑得快：接不上上家的牌，点「不要」")
                if loop._click_at(em_index, pb[0], pb[1], times=1,
                                  device_coord=True):
                    loop._acted_this_step = True
                    loop._pdk_clear_pending()
                    loop.scheduler.notify_check()
                return None

            # ③ 逐张点击提起
            # **先清掉残留提起**（用户 11-13）：上一轮失败可能留下已提起的牌，
            # 若不清掉，本轮的"提起"会把它们点回去 → 出牌必然失败。
            try:
                _pre = poco.pdk_raised_cards(root)
                if _pre:
                    loop._emit_log(
                        "INFO", "跑得快：清理上次残留的提起 %s"
                        % " ".join(loop._pdk_card_name(s, r)
                                   for s, r, _t, _c in _pre))
                    _pos = {}
                    for suit, rank, _tex, pos in cards:
                        _pos.setdefault((suit, rank), pos)
                    _em = loop._primary_emulator_index()
                    for suit, rank, _t, _c in _pre:
                        pp = _pos.get((suit, rank))
                        if pp and _em is not None:
                            loop._click_at(_em, pp[0], pp[1], times=1,
                                           device_coord=True)
                            time.sleep(0.12)
            except Exception:
                pass

            # ③-b **人工确认**（用户 12-02：跑得快也要弹确认窗）
            #   复用幺地人的确认通道（ydr_action_signal /
            #   _ydr_wait_action_confirm），传 card_text 让弹窗显示
            #   跑得快的牌名（Q♠ 而非麻将 kind）。
            try:
                _cf = bool(getattr(loop, "confirm_mode", False))
            except Exception:
                _cf = False
            loop._emit_log_throttled(
                "INFO", "跑得快：确认模式=%s" % _cf,
                key="pdk_cf_dbg", interval=10.0)
            if _cf:
                _ctext = " ".join(loop._pdk_card_name(s, r)
                                  for s, r in picks)
                # **列出所有合法牌型供人工改选**（用户 12-02）
                _mv_list = []
                _best_i = 0
                try:
                    from robot.engine import pdk_moves as _mvmod
                    from robot.engine import pdk_cards as _pdkc
                    _plain = [(_s, _r) for _s, _r, _t, _c in cards]
                    _mv_list = _mvmod.enumerate_moves(_plain, last)
                    # 找到与 picks 相同的那个作为推荐下标
                    _pick_set = sorted(picks)
                    for _i, _m in enumerate(_mv_list):
                        _ms = sorted([(c["suit"], c["rank"])
                                      for c in _m.cards])
                        if _ms == _pick_set:
                            _best_i = _i
                            break
                except Exception as _e:
                    logger.warning("[跑得快] 枚举候选失败：%s", _e)
                    _mv_list = []
                # **决策依据明细**（用户 12-02：显示在弹窗内，不加日志）
                # **注意**：step 作用域里没有 ectx（它只在 choose_play 内），
                # 必须在这里自行重建，否则 NameError → 明细永远为空
                # （实测 16:03 "name 'ectx' is not defined"）。
                _explain = None
                try:
                    from robot.engine import pdk_strategy as _strat2
                    _ectx2 = {"my_count": len(cards)}
                    try:
                        _cnt2 = poco.pdk_opponent_counts(root) or {}
                        _opp2 = [v for k, v in _cnt2.items() if k != "down"]
                        if _opp2:
                            _ectx2["opp_min_count"] = min(_opp2)
                        if "right" in _cnt2:
                            _ectx2["next_count"] = int(_cnt2["right"])
                    except Exception:
                        pass
                    try:
                        _rec2 = poco.pdk_recorder(root) or {}
                        if _rec2:
                            _ectx2["recorder"] = _rec2
                    except Exception:
                        pass
                    _explain = _strat2.explain_best(
                        [(_s, _r) for _s, _r, _t, _c in cards],
                        last, _ectx2)
                except Exception as _e:
                    logger.warning("[跑得快] 决策明细计算失败：%s", _e)
                _ai = {
                    "action": "discard",
                    "card_text": _ctext,
                    "pdk_moves": _mv_list,
                    "pdk_explain": _explain,
                    "pdk_hand": [(_s, _r) for _s, _r, _t, _c in cards],
                    "pdk_best_index": _best_i,
                    "last_desc": (loop._pdk_play_desc(last)
                                  if last is not None else ""),
                    # **注意**：step 作用域里没有 play 对象（只有 picks），
                    # 之前写 loop._pdk_play_desc(play) 会 NameError
                    # （实测 14:47 报 "name 'play' is not defined"）。
                    "reason": ("首出" if last is None
                               else "压过 " + loop._pdk_play_desc(last)),
                    "hand": [(_s, _r) for _s, _r, _t, _c in cards],
                    "phase": "pdk",
                }
                _ok = False
                try:
                    _ok = bool(loop._ydr_wait_action_confirm(_ai))
                except Exception as _e:
                    logger.warning("[跑得快] 确认通道异常：%s", _e)
                    _ok = True      # 确认通道异常时不阻塞出牌
                if not _ok:
                    loop._emit_log(
                        "INFO", "跑得快【出牌确认】已取消 → 本轮不出")
                    if getattr(loop, "ydr_x_closed", False):
                        loop._emit_log(
                            "INFO", "跑得快【出牌】X 关闭 → 本轮不点按钮")
                    return None
                # **用户手动改选**（用户 12-02）：覆盖 picks
                _chosen = getattr(loop, "_ydr_confirm_choice", None)
                if _chosen:
                    try:
                        _plain = [(_s, _r) for _s, _r, _t, _c in cards]
                        from robot.engine import pdk_moves as _mvmod
                        _ok_move = False
                        for _m in _mvmod.enumerate_moves(_plain, last):
                            _ms = sorted([(c["suit"], c["rank"])
                                          for c in _m.cards])
                            if _ms == sorted(_chosen):
                                _ok_move = True
                                break
                        if _ok_move:
                            picks = [(su, ra) for su, ra in _chosen]
                            loop._emit_log(
                                "INFO",
                                "跑得快【出牌确认】用户改选 %s → 按此出牌"
                                % " ".join(loop._pdk_card_name(su, ra)
                                           for su, ra in picks))
                        else:
                            loop._emit_log(
                                "WARN",
                                "跑得快【出牌确认】用户所选不是合法牌型，"
                                "已回退推荐 %s"
                                % " ".join(loop._pdk_card_name(su, ra)
                                           for su, ra in picks))
                    except Exception as _e:
                        logger.warning("[跑得快] 应用用户选择失败：%s", _e)
                loop._emit_log(
                    "INFO", "跑得快【出牌确认】用户已确认 → 执行")

            loop._emit_log(
                "INFO", "跑得快：准备出 %s"
                % " ".join(loop._pdk_card_name(s, r) for s, r in picks))
            # **本次要出的牌型**（用户 12-17）：出牌失败时按牌型累计，
            # 同一牌型连续失败 2 次 → 本次对局禁用该牌型，杜绝死循环。
            try:
                from robot.engine import pdk_cards as _pdkid
                _try_play = _pdkid.identify([(s, r) for s, r in picks])
                _try_kind = _try_play.kind if _try_play is not None else ""
            except Exception:
                _try_kind = ""
            # ④ 提牌 + 点【出牌】+ 失败重读状态重试一次
            #    （3/3 批移植：收敛到 RobotLoop._pdk_select_and_play）
            ok = loop._pdk_select_and_play(picks, cards)
            if ok:
                loop._emit_log("INFO", "跑得快：出牌成功，问询下家")
                try:
                    loop._pdk_note_play_ok()
                except Exception:
                    pass
                loop._acted_this_step = True
                # **牌型使用统计**（2/3 批移植）：大局结束时汇报，
                # 用来现场核对决策是否合理（例如有没有一直在出单张）
                try:
                    _st = getattr(loop, "_pdk_kind_stats", None)
                    if _st is None:
                        _st = {}
                        loop._pdk_kind_stats = _st
                    if _try_kind:
                        _st[_try_kind] = int(_st.get(_try_kind, 0)) + 1
                except Exception:
                    pass
                loop._pdk_record_play(picks)
                # **手牌出完 → 本局结束**（用户 11-12 需求2：
                # 「跑得快对局结束标志：1 家手牌出完」）。
                # 原来出完牌只是继续问询下家，没人判定结束 →
                # 三台一直在牌局里空转（实测 12:41 机器人2 出完 7♦ 后
                # 只有它自己察觉进了结算，其他机还在问询）。
                loop._pdk_check_finished(len(cards) - len(picks))
                loop._notify_siblings()
            else:
                # **出牌未生效 → 检查当前实际提起的牌**（用户 11-13）：
                # 可能提到非候选牌（漏点/错点/上一次残留提起）。
                # 用控件树的 y 坐标差异精确识别哪些牌被提起了：
                #   未提起 y=0.8385，已提起 y=0.8051（实测）
                loop._pdk_diagnose_raised(picks, cards)
                try:
                    # **只有点击真的送出去了才算「这手牌被游戏拒绝」**
                    # （用户 12-17）：设备未连接/点击被拒时 `_pdk_click_sent`
                    # 为 False，不计入牌型禁用表 —— 否则一次 adb 抖动
                    # 就能把单张/对子/三张全禁掉，机器人随后一直点「不要」。
                    if getattr(loop, "_pdk_click_sent", True):
                        loop._pdk_note_play_fail(_try_kind)
                except Exception:
                    pass
                loop._bump_fail("pdk_play")
            return None
        except Exception as e:
            # 改为 WARNING + 堆栈（用户 12-02 排查"不弹确认窗"）：
            # 原为 logger.debug，INFO 级别下完全看不到 —— 出牌流程
            # 里的异常被静默吞掉，表现为"每秒重复决策但从不真正出牌"。
            import traceback as _tb
            logger.warning("[跑得快] 出牌流程异常：%s\n%s",
                           e, _tb.format_exc())
            return None
