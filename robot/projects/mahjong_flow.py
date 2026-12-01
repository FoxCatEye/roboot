# -*- coding: utf-8 -*-
"""麻将流程主体（用户 01-01 步骤 4e）。

**适用范围**：所有麻将项目通用（换三张 / 定缺 / 报听回合）。
项目**专属**逻辑不放这里：
    · 番鸡流程  → mj_qijiang.py
    · 报听按钮点击 → baoting_flow.py（荣昌系）
    · 血战继续判定 → blood_battle_flow.py（血战类型）
    · 定缺花色选择 → mj_xuezhan.py（血战专属策略）

本模块只放"三个麻将项目都走同样流程"的部分。

迁移完成度：
    [x] step_exchange   换三张流程
    [x] step_dingque    定缺流程
    [x] step_baoting    报听回合处理
"""
from __future__ import annotations

import logging

from robot.projects.base import HandlerContext

logger = logging.getLogger(__name__)


class MahjongFlowMixin(object):
    """麻将通用流程（换三张 / 定缺 / 报听回合）。"""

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
                loop._emit_log(
                    "INFO",
                    "换三张：本机标记已换牌但仍有「确定」按钮 → 重置并点击")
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

        try:
            if not loop._click_other_button("huansanzhang_queding", "换三张确定"):
                # 没找到按钮：可能界面还没出来，或已经过了这一步
                if loop._bump_fail("exchange"):
                    return loop._screen_fallback("exchange")
                return None

            loop._reset_fail("exchange")
            loop._exchange_done_flag = True
            loop._mark_activity()

            # 计数：所有机器人都点完确定才进入下一阶段（定缺）
            all_done = False
            try:
                loop._push_pre_phase("exchange")
                all_done = loop.scheduler.mark_exchange_done(loop.robot.id)
            except Exception as ex:
                logger.debug("[换三张] 计数异常：%s", ex)
                all_done = True

            if all_done:
                loop._emit_log("INFO", "换三张：已点确定；全部机器人完成，进入下一阶段")
                # **设置麻将默认问询顺序**（用户 12-01）：换三张后
                loop._mj_setup_play_order("换三张后")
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
