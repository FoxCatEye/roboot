# -*- coding: utf-8 -*-
"""荣昌幺鸡变项目处理器（用户 12-01：每个项目独立文件）。

项目专属规则：
    · 报听流程（baoting=True）—— 与荣昌麻将同源
    · 幺鸡变：幺鸡可当万能牌（具体规则见知识库）
    · 番鸡：无 / 血战：无 / 定缺：无
    · 换三张：支持
    · 按人数规则：2 / 3 / 4 人

迁移完成度：
    [x] 步骤 4a 规则开关（rule_flag）
    [ ] 步骤 4b 报听流程 + 幺鸡变牌型
"""
from __future__ import annotations

from typing import Optional

from robot.projects.base import HandlerContext, ProjectHandler


class RongchangYaojibianHandler(ProjectHandler):
    """荣昌幺鸡变（含报听流程）。"""

    id = "rongchang_yaojibian"

    #: 本项目专属规则
    HAS_FANJI = False
    HAS_BAOTING = True
    # **血战按人数**（用户 12-01）：3/4 人是血战，2 人不是
    BLOOD_BATTLE_BY_PLAYERS = {2: False, 3: True, 4: True}
    HAS_DINGQUE = False
    HAS_EXCHANGE_THREE = True
    #: 幺鸡（1 条）可当万能牌
    HAS_WILDCARD_YAOJI = True

    def _blood_battle(self, ctx: HandlerContext) -> bool:
        """按人数判断是否血战（3/4 人 = 血战，2 人 = 普通）。"""
        n = 3
        try:
            n = int(ctx.loop._player_count())
        except Exception:
            n = 3
        return bool(self.BLOOD_BATTLE_BY_PLAYERS.get(n, False))

    def rule_flag(self, ctx: HandlerContext,
                  name: str) -> Optional[bool]:
        """荣昌幺鸡变规则开关。"""
        if name == "baoting":
            return self.HAS_BAOTING
        if name == "fanji_flow":
            return self.HAS_FANJI
        if name == "blood_battle":
            # **血战按人数**（用户 12-01）：3/4 人血战，2 人普通
            return self._blood_battle(ctx)
        if name == "dingque":
            return self.HAS_DINGQUE
        if name == "wildcard_yaoji":
            return self.HAS_WILDCARD_YAOJI
        if name == "exchange_three":
            return None if self.HAS_EXCHANGE_THREE else False
        return None

    # ==============================================================
    # **项目独立流程**（用户 12-02 方案A：不与其他项目共用）
    # 以下方法原在 mahjong_flow / baoting_flow / blood_battle_flow，
    # 现内联到本项目 —— 改这里不会影响其他项目。
    # ==============================================================

    # **项目独立流程用到的常量**（用户 12-02 方案A：从 Mixin 内联）
    BAOTING_THRESHOLD = 0.80
    BAOTING_CONFLICT_RADIUS = 40
    BLOOD_MIN_ALIVE = 2

    # ---- step_exchange ----
    def step_exchange(self, ctx: HandlerContext) -> Optional[object]:
        """换三张流程：点「确定」→ 等待换牌动画（麻将通用）。

        用户确认的流程（不需要机器人自己选牌）：
            开局 → 换三张（点确定）→ 定缺 → 操作检查 → 出牌

        **迁移自 robot_main._step_exchange（步骤 4e）**，逻辑零改动。
        """
        """换三张流程：点击「确定」按钮，等待换牌动画。

        用户确认的实际流程（不需要机器人自己选牌）：
            开局 → **换三张（点确定）** → 定缺 → 操作检查 → 出牌

        游戏在换三张界面已经预选好了三张牌，机器人只需点击「确定」；
        点完会有换牌动画，动画期间不能做别的操作。

        模版：`huansanzhang_queding`（换三张_确定），绑定区域 `huansanzhangquyu`。
        """
        loop = ctx.loop
        if loop is None:
            return None

        # **设置麻将默认问询顺序**（用户 12-04）：庄家在全员准备后、换三张前
        #   就能确定。旧触发点在"换三张确认后"，那时 Zhuang 标记可能不可见
        #   → mj_banker_side 返回 "" → 座位顺序没设置 → 轮转退回 _exec 顺序。
        #   现提前到换三张开始时触发。带一次性守卫，避免每步重复触发。
        if not getattr(self, "_mj_order_setup_done", False):
            self._mj_order_setup_done = True
            try:
                loop._mj_setup_play_order("换三张开始")
            except Exception as ex:
                logger.debug("[换三张] 设置默认问询顺序异常：%s", ex)

        # 已点过确定：不再重复点击（等待逻辑由 _check_pre_game_phases 外层负责）
        #
        # **二次确认**（bug 修复 12-01）：标志为 True 时**再查一次 Ok**——
        # 若按钮又出现，说明上一轮的"已换牌"判定有误（路径匹配失败等），
        # 此时清掉标志、正常点确定，避免一直在换三张界面空等。
        if getattr(self, "_exchange_done_flag", False):
            _recheck = None
            try:
                if loop._use_poco and loop.poco_game is not None:
                    _recheck = loop.poco_game.button_center(
                        "huansanzhang_queding")
            except Exception:
                _recheck = None
            if _recheck is not None:
                # **连续点击保护**（用户 12-16 实测死循环）
                # 面板被游戏逻辑阻塞时（换牌动画中 / 状态机已推进但界面残留），
                # 每步都走「按钮还在 → 重置标志 → 再点」→ 约 1 秒点一次。
                # 实测 76 秒点了 66 次，把游戏状态机打乱：两台同时卡死
                # （一台停在换三张面板、另一台停在「换牌中」10 分钟不动）。
                _cnt = int(getattr(loop, "_exchange_click_count", 0) or 0)
                if _cnt >= 3:
                    loop._emit_log_throttled(
                        "WARN",
                        "换三张：已点击 %d 次「确定」但面板仍在 → 停止点击，"
                        "等游戏推进（避免连点打乱状态机）" % _cnt,
                        key="exchange_click_limit", interval=10.0)
                    loop._wait_for_check()
                    return None
                loop._emit_log(
                    "INFO",
                    "换三张：本机标记已换牌但仍有「确定」按钮 → 重置并点击"
                    "（第 %d 次）" % (_cnt + 1))
                loop._exchange_done_flag = False
            else:
                loop._wait_for_check()
                return None

        # **用 `Ok` 按钮是否存在判断本机是否需要换牌**（用户 11-16 实测）：
        #
        # 游戏的真实设计（三台设备 dump 对比确认）：
        #   · 本机**未换牌** → HuanSanZhang 下有 `Ok`（clickable=True）
        #   · 本机**已换牌** → `Ok` 消失，`State/Down` 出现
        #
        # 实测数据：
        #   r1: 无 Ok，State.Down 存在  → 已换，不该点
        #   r2: 有 Ok（1170,711）      → 未换，必须点
        #   r3: 无 Ok，State.Down 存在  → 已换，不该点
        #
        # 之前靠 `State/Down` 的 texture 判断是错的：
        #   Down 节点的 texture 在"已换"和"未换"时都可能为空/中文，
        #   读不准，导致 r1/r3 一直尝试点不存在的 Ok → 死循环刷日志
        #   （实测 15:14 刷了几十条「检测到换三张，点确定」）。
        try:
            poco = getattr(self, "poco_game", None)
            if poco is not None and getattr(self, "_use_poco", False):
                _ok_btn = poco.button_center("huansanzhang_queding")
                if _ok_btn is None:
                    # 没有 Ok 按钮 → 本机已换牌，等其他人
                    loop._exchange_done_flag = True
                    loop._emit_log_throttled(
                        "INFO", "换三张：本机已换牌（无「确定」按钮），等待其他玩家",
                        key="exchange_done_wait", interval=5.0)
                    loop._wait_for_check()
                    return None
                # 有 Ok → 需要点，继续往下走
                loop._emit_log(
                    "INFO", "换三张：检测到「确定」按钮 at %s，点击换牌"
                    % (_ok_btn,))
        except Exception as e:
            logger.debug("[换三张] Ok 按钮判断异常：%s", e)

        # **先选中 3 张同花色牌**（用户 12-16）：确定按钮要求先选中才生效。
        # 原实现假设「游戏已预选好三张牌，只需点确定」→ 实测（庄家）面板
        # 上**没有预选**，点确定只有按下动画、毫无反应 → 每秒重试 →
        # 76 秒连点 66 次把游戏状态机打乱 → 两台死锁。
        # mj_exchange_plan 幂等：已选好时返回空 → 直接走下面的点击确定。
        try:
            if loop._use_poco and loop.poco_game is not None:
                _clicks, _det = loop.poco_game.mj_exchange_plan()
                if _clicks:
                    _em = loop._primary_emulator_index()
                    if _em is not None:
                        import time as _t2
                        for _c in _clicks:
                            loop._click_at(_em, _c[0], _c[1], times=1,
                                           device_coord=True)
                            _t2.sleep(0.15)
                        loop._emit_log(
                            "INFO", "换三张：%s（点击 %d 张牌）"
                            % (_det, len(_clicks)))
                        try:
                            loop._release_turn(acted=True)
                        except Exception:
                            pass
                        return None      # 选完牌，下一步再点确定
        except Exception as _ex:
            logger.debug("[换三张] 选牌异常：%s", _ex)

        try:
            if not loop._click_other_button("huansanzhang_queding", "换三张确定"):
                # 没找到按钮：可能界面还没出来，或已经过了这一步
                if loop._bump_fail("exchange"):
                    return loop._screen_fallback("exchange")
                return None

            loop._reset_fail("exchange")
            loop._exchange_done_flag = True
            # 点击计数（用户 12-16）：连续点击保护用
            loop._exchange_click_count = int(
                getattr(loop, "_exchange_click_count", 0) or 0) + 1
            loop._mark_activity()

            # 计数：所有机器人都点完确定才进入下一阶段（定缺）
            all_done = False
            try:
                loop._push_pre_phase("exchange")
                all_done = loop.scheduler.mark_exchange_done(loop.robot.id)
                try:
                    if hasattr(loop.scheduler, "report_stage_action_done"):
                        loop.scheduler.report_stage_action_done(
                            loop.robot.id, "exchange")
                except Exception:
                    pass
            except Exception as ex:
                logger.debug("[换三张] 计数异常：%s", ex)
                all_done = True

            if all_done:
                loop._emit_log("INFO", "换三张：已点确定；全部机器人完成，进入下一阶段")
                # **进入报听检查过渡态**（用户 12-07）：换三张全部完成后，
                # 等庄家本机 0.25s 检测「请出牌」判报听有无，期间不发 step 开始；
                # 检测完由调度器按结果设顺序（有报听→闲家优先；无报听→庄家优先）。
                try:
                    loop.scheduler.begin_baoting_check()
                except Exception as ex:
                    logger.debug("[报听检查] 进入过渡态异常：%s", ex)
            else:
                left = 0
                try:
                    left = loop.scheduler.pre_phase_pending()
                except Exception:
                    pass
                loop._emit_log(
                    "INFO", "换三张：已点确定；等待其他机器人（还差 %d 个）" % left)

            # 换牌动画期间画面会变化，让出轮次稍后再看（不阻塞）
            try:
                loop._release_turn(acted=True)
                loop.scheduler.notify_check()
            except Exception:
                pass
            return None
        except Exception as ex:
            logger.debug("[换三张] 异常：%s", ex)
        return None

    # ---- step_dingque ----
    def step_dingque(self, ctx: HandlerContext) -> Optional[object]:
        """定缺流程：选择并点击要打缺的花色（麻将通用）。

        已定缺的机器人不重复点，只等待其他机器人完成。

        **迁移自 robot_main._step_dingque（步骤 4e）**，逻辑零改动。
        """
        """定缺流程：选择并点击要打缺的花色。

        已定缺的机器人不再重复点，只等待其他机器人完成，
        全部完成后才进入下一阶段（与「准备」同理）。
        """
        loop = ctx.loop
        if loop is None:
            return None
        # 已经定缺过：等待其他人，不重复点击
        if getattr(self, "_dingque_suit", None) is not None:
            try:
                if loop.scheduler.pre_phase_pending() > 0:
                    loop._emit_log_throttled(
                        "INFO", "已定缺，等待其他机器人完成（还差 %d 个）"
                                % loop.scheduler.pre_phase_pending(),
                        key="wait_dingque", interval=5.0)
                    loop._wait_for_check()
                    return None
            except Exception:
                pass
            return None

        # 定缺必须基于【本机自己的手牌】判断：先做一次完整识别拿到手牌。
        # （启动检测/前置检查都是 light 截图，_last_snapshot 可能为空；
        #   没有手牌就选会退化成随机，且各家结果雷同，看起来像"抄第一个玩家"）
        #
        # 重要（用户确认）：定缺界面出现时**游戏可能还在发牌**，手牌不足
        # 一整套。此时按残缺手牌判断花色不可靠，必须等发完再定缺。
        snap = loop._grab_snapshot()
        hand = list(getattr(snap, "hand", []) or []) if snap is not None else []
        want = loop._dingque_expect_hand()
        if len(hand) < want:
            # 记录连续两次数数，判断是否已停发（数量不再变化）
            prev = getattr(self, "_dingque_last_hand_n", -1)
            loop._dingque_last_hand_n = len(hand)
            if prev >= 0 and len(hand) == prev and len(hand) >= 4:
                # 连续两次数量一致：发牌大概率已完成（或识别稳定），
                # 按实际数量继续判断，不再干等
                loop._emit_log("INFO",
                               "定缺：手牌 %d 张（期望 %d），数量已稳定，按现有手牌判断"
                               % (len(hand), want))
            else:
                loop._emit_log_throttled(
                    "INFO", "定缺：手牌仅 %d 张（应 %d 张），等发牌完成后重试"
                            % (len(hand), want),
                    key="dingque_dealing", interval=1.5)
                return None
        else:
            loop._dingque_last_hand_n = -1

        choice = loop._choose_dingque()
        if not choice:
            # 手牌没识别到：不选择，等下一轮重试
            if loop._bump_fail("dingque"):
                return loop._screen_fallback("dingque")
            return None
        label = {"wan": "万", "tiao": "条", "tong": "筒"}.get(choice, choice)
        loop._emit_log("INFO", "定缺：本机选择打缺「%s」（依据本家手牌独立判断）" % label)
        # 先试用户模版
        for name in ("dingque_%s" % choice, "dingque"):
            if loop._click_other_button(name, "定缺%s" % label):
                # 记住定缺花色，后续出牌必须优先打缺牌
                loop._dingque_suit = {"wan": 0, "tiao": 1, "tong": 2}.get(choice)
                loop._reset_fail("dingque")
                # 计数：所有机器人都定缺后才进入下一阶段
                all_done = False
                try:
                    loop._push_pre_phase("dingque")
                    all_done = loop.scheduler.mark_dingque_done(loop.robot.id)
                    try:
                        if hasattr(loop.scheduler, "report_stage_action_done"):
                            loop.scheduler.report_stage_action_done(
                                loop.robot.id, "dingque")
                    except Exception:
                        pass
                except Exception as ex:
                    logger.debug("[定缺] 计数异常：%s", ex)
                if all_done:
                    loop._emit_log("INFO",
                                   "定缺已确定：%s；全部机器人定缺完成，进入下一阶段" % label)
                    # **设置麻将默认问询顺序**（用户 12-01）：定缺后
                    loop._mj_setup_play_order("定缺后")
                else:
                    left = 0
                    try:
                        left = loop.scheduler.pre_phase_pending()
                    except Exception:
                        pass
                    loop._emit_log("INFO",
                                   "定缺已确定：%s；等待其他机器人定缺（还差 %d 个）"
                                   % (label, left))
                return None
        if loop._bump_fail("dingque"):
            return loop._screen_fallback("dingque")
        return None

    # ---- step_baoting ----
    def step_baoting(self, ctx: HandlerContext) -> Optional[object]:
        """报听状态下的回合处理（荣昌麻将系列）。

        流程：轮到自己 → 先查操作区有无杠/胡 → 没有就通知下家不出牌。

        **迁移自 robot_main._step_baoting（步骤 4e）**，逻辑零改动。
        """
        """报听状态下的回合处理（荣昌麻将系列专属）。

        用户确认的流程：
          1. 轮到自己时，**先检查操作区**有无 杠/胡
          2. 没有操作 → 直接通知下家，本机不出牌
          3. 有操作 → 执行操作，**操作后再次检查**是否还有操作
             （例如杠完可能又出现胡；或杠完又冒出别的杠）
          4. 反复检查直到没有操作为止，然后通知下家

        注意：报听（报叫）后游戏会自动出牌，机器人绝不能双击手牌。
        """
        loop = ctx.loop
        if loop is None:
            return None
        max_round = 3          # 最多连续操作 3 轮，防止异常时死循环
        acted_any = False
        for r in range(1, max_round + 1):
            if not loop._has_frame():
                loop._grab_snapshot(light=True)
            if not loop._has_frame():
                return None
            if loop._try_action_button_with_retry():
                acted_any = True
                loop._mark_activity()
                if r < max_round:
                    loop._emit_log(
                        "INFO", "报听：第 %d 轮检测到操作并已执行，再次检查是否还有操作" % r)
                    # 等画面刷新（动画/网络往返），再查一次
                    time.sleep(float(getattr(self, "baoting_recheck_gap", 0.8) or 0))
                    loop._grab_snapshot(light=True)
                    continue
                loop._emit_log(
                    "INFO", "报听：已达连续操作上限 %d 轮，先通知下家" % max_round)
                break
            # 本轮没有操作
            if r == 1:
                loop._emit_log_throttled(
                    "INFO", "报听：操作区无杠/胡，直接通知下家（不出牌）",
                    key="baoting_noop", interval=5.0)
            else:
                loop._emit_log(
                    "INFO", "报听：操作后无更多操作（共执行 %d 次），通知下家" % (r - 1))
            break

        if acted_any:
            # 操作过：重置失败计数，避免误触发多界面检查
            loop._turn_prompt_fail_count = 0
        # 无论有没有操作，报听状态下都不出牌，直接把轮次交给下一个
        try:
            loop._release_turn(acted=acted_any)
            loop.scheduler.notify_check()
        except Exception:
            pass
        return None

    # ---- try_baoting ----
    def try_baoting(self, ctx: HandlerContext) -> Optional[bool]:
        """检查并点击「报听(报叫)」按钮。

        Returns:
            True  = 已点击报听（或已处于报听状态）
            False = 无按钮 / 判定为误判 / 无需报听
        """
        loop = ctx.loop
        if loop is None:
            return False
        # 已在报听状态 → 无需重复
        if getattr(loop, "_baoting", False):
            return True
        try:
            hit = loop._find_other_button(
                "baojiao", threshold=self.BAOTING_THRESHOLD)
            if not hit:
                return False
            bx, by, bconf = hit
            # **位置互斥校验**：若同一位置也能匹配到胡/碰/杠，
            # 说明是这些按钮被误认成报听 → 宁可不点
            for other, label in (("hu", "胡"), ("peng", "碰"), ("gang", "杠")):
                try:
                    om = loop._find_other_button(other, threshold=0.75)
                except Exception:
                    om = None
                if not om:
                    continue
                ox, oy, oconf = om
                r = self.BAOTING_CONFLICT_RADIUS
                if abs(ox - bx) <= r and abs(oy - by) <= r:
                    loop._emit_log_throttled(
                        "WARN",
                        "报听候选 (%.2f) 与「%s」(%.2f) 位置重合，判为误判，跳过"
                        % (bconf, label, oconf),
                        key="baoting_conflict", interval=10.0)
                    return False
            if loop._click_other_button(
                    "baojiao", "报听", threshold=self.BAOTING_THRESHOLD):
                loop._baoting = True
                loop._baoting_done = True
                try:
                    loop._reset_fail("baoting")
                except Exception:
                    pass
                loop._emit_log(
                    "INFO",
                    "已点击「报听」按钮 → 本小局进入报听状态："
                    "只检查杠/胡，不再主动出牌")
                # 报叫检查后 → 设置麻将默认问询顺序（用户 12-01）
                try:
                    loop._mj_setup_play_order("报叫后")
                except Exception:
                    pass
                return True
        except Exception as ex:
            logger.debug("[报听] 点击异常：%s", ex)
        return False

    # ---- should_continue_blood_battle ----
    def should_continue_blood_battle(self, ctx: HandlerContext) -> bool:
        """本家胡牌后是否应继续对局（剩余未胡 >= 2）。"""
        sch = ctx.scheduler
        if sch is None:
            return False
        try:
            alive = sch.alive_players()
        except Exception:
            return False
        return alive >= self.BLOOD_MIN_ALIVE
import time
