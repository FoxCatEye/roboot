# -*- coding: utf-8 -*-
"""荣昌幺鸡变**独立流程**（用户 12-25 全项目独立化）。
本模块独占该项目全部阶段判断与流程代码，不与其他项目共享任何阶段方法。
由 RobotLoop 对应入口实例化并调用 run()。
"""
import logging
import time
from typing import Optional
from robot.engine.state import Decision

logger = logging.getLogger(__name__)

try:
    from PySide6.QtCore import QThread, Signal
    _HAS_QT = True
except Exception:
    _HAS_QT = False
_PHASE_METHODS = frozenset(('_step_restart', '_step_settle', '_step_continue', '_step_check_screen', '_check_pre_game_phases', '_handle_baoting_check_transition', '_report_ready', '_act_by_screen', '_step_inner', '_step_probe', '_step_checker_only'))

class YaojibianFlow(object):
    """荣昌幺鸡变独立流程：阶段方法独占，设备/点击等基础设施代理到 RobotLoop。"""
    def __init__(self, loop):
        self.loop = loop
    def __getattr__(self, name):
        if name in _PHASE_METHODS:
            raise AttributeError("%s 独占阶段方法未定义: %s" % (self.__class__.__name__, name))
        return getattr(self.loop, name)


    def run(self) -> Optional[Decision]:
        """step 主体（原 step 方法），拆出来便于包 dump 复用边界。"""
        # **调查员**（用户 12-01）：只判定不操作，且不参与问询轮转
        try:
            _sch = getattr(self, "scheduler", None)
            if _sch is not None and _sch.is_checker_only(self.robot.id):
                # **启动日志**（用户 12-01：启动时非游戏中也要看到
                # 调查员相关日志）
                if not getattr(self, "_checker_started_logged", False):
                    self._checker_started_logged = True
                    self._emit_log(
                        "INFO",
                        "调查员已启动：不绑定设备，只做界面判定汇总"
                        "（不出牌/不碰杠胡）")
                return self._step_checker_only()
        except Exception:
            pass
        # **收到调查员「当前阶段」通知 → 立即切到该阶段并执行**（用户 12-23）：
        #   调查员在第一个上报满 5 秒后，会向仍未上报的玩家定向通知当前阶段。
        #   本机无论现在处于什么状态，都立即按该阶段处理：
        #   处于小局结算界面就点【继续游戏】、准备界面就点【准备】……
        #   做完立刻上报（`_report_ready` / 阶段动作上报）。
        try:
            _sch_p = getattr(self, "scheduler", None)
            if _sch_p is not None:
                _ph_hit = _sch_p.take_phase_prompt(self.robot.id)
                if _ph_hit:
                    _nm = {"ready": "准备阶段", "exchange": "换三张阶段",
                           "dingque": "定缺阶段"}.get(_ph_hit, _ph_hit)
                    self._emit_log(
                        "INFO",
                        "收到调查员通知：当前阶段=%s → 立即按界面执行并上报"
                        % _nm)
                    _scr_hit = ""
                    try:
                        if self._use_poco and self.poco_game is not None:
                            _scr_hit = self.poco_game.detect_screen()
                    except Exception:
                        _scr_hit = ""
                    try:
                        self._act_by_screen(_scr_hit)
                    except Exception as _e_ab:
                        logger.debug("[阶段通知] 按画面执行异常：%s", _e_ab)
                    try:
                        if _ph_hit == "ready":
                            self._report_ready("收到阶段通知")
                    except Exception as _e_rr:
                        logger.debug("[阶段通知] 上报准备异常：%s", _e_rr)
                    # **报听检查阶段**：本机正常流程每轮都会重新上报，
                    #   这里不提前 return，继续走下面的报听门控。
                    if _ph_hit == "baoting":
                        _ph_hit = ""
                    else:
                        self._notify_siblings()
                        return None
        except Exception as _e_ph:
            logger.debug("[阶段通知] 处理异常：%s", _e_ph)
        # **每步上报当前界面（节流 2 秒）**（用户 12-24）：
        #   调查员靠各台上报判定阶段，而门控3/门控4 等分支会在上报之前
        #   `return None` → 调查员「当前 0 个上报」→ 换三张/报听永远推不动
        #   （实测 17:27:25 起反复「等待各机器人上报界面判定（当前 0 个上报）」）。
        try:
            _sch_r = getattr(self, "scheduler", None)
            if (_sch_r is not None and self._use_poco
                    and self.poco_game is not None
                    and time.time() - getattr(self, "_last_scr_report_ts", 0.0)
                    > 2.0):
                _scr_r = self.poco_game.detect_screen()
                if _scr_r:
                    _sch_r.report_screen(self.robot.id, _scr_r)
                    self._last_scr_report_ts = time.time()
        except Exception:
            pass

        # **启动后、调查员通知前 → 全员静默**（用户 12-24）：
        #   启动瞬间各台线程几乎同时开跑，若谁都可以自我问询就会互相打架；
        #   规则是"启动后调查员未通知前，所有参与对局的机器人静默"，
        #   由调查员启动判定后按初始问询顺序通知第一台。
        #   （没有调查员时不生效，避免单机/无调查员场景卡死）
        try:
            _sch_s = getattr(self, "scheduler", None)
            if (_sch_s is not None
                    and not (_sch_s.ask_started()
                                or _sch_s.broadcast_seen())
                    and any(_sch_s.is_checker(r) for r in _sch_s._robots)):
                # **静默但不哑**：仍要把当前界面报给调查员（它靠这个判定阶段），
                #   只是不操作、不问询。否则调查员永远「当前 0 个上报」→ 死锁。
                try:
                    _rep0 = (_sch_s.screen_reports() or {}).get(self.robot.id)
                    if (not _rep0 and self._use_poco
                            and self.poco_game is not None):
                        _scr0 = self.poco_game.detect_screen()
                        if _scr0:
                            _sch_s.report_screen(self.robot.id, _scr0)
                except Exception:
                    pass
                return None
        except Exception:
            pass

        # **已上报 → 只等检查员通知，不做其他判断**（用户 17:19 第 2 点）。
        #
        # 上报后本阶段的事已经做完了，剩下的等检查员统一推进，
        # 不要再去做界面判断（否则会冒出多余的日志和动作）。
        if getattr(self, "_stage_reported_once", False):
            try:
                sch = getattr(self, "scheduler", None)
                if sch is not None:
                    # **阶段已切换 → 立即解除阻塞**（用户 12-21）：
                    #   旧实现只有 30 秒超时自愈，导致每个阶段推进后
                    #   已上报的机器人白等最多 30 秒（准备→换三张最明显）。
                    #   现在比对"上报时的阶段"与当前阶段，不同就清标记继续。
                    _rep_ph = str(getattr(self, "_stage_reported_for", "") or "")
                    _cur_ph = ""
                    try:
                        _cur_ph = str(sch.pre_phase() or "")
                    except Exception:
                        _cur_ph = ""
                    # **准备阶段允许反复上报**（用户 12-23）：
                    #   「阶段=continue（本机点【继续游戏】）」这条日志代表
                    #   本机已经点过继续游戏/准备，**可以再次上报**，
                    #   调查员收到后去重即可（mark_ready /
                    #   report_stage_action_done 都是集合语义，天然幂等）。
                    #   原来这里会一直阻塞在「已上报本步完成，等待检查员通知」，
                    #   而另一台从未上报 → 准备状态长期停在 2/4（实测 10:36–10:57）。
                    _in_ready = False
                    try:
                        _in_ready = bool(sch.in_ready_phase())
                    except Exception:
                        _in_ready = False
                    if _in_ready:
                        self._stage_reported_once = False
                        self._stage_reported_for = ""
                        self._report_ready("再次上报")
                    elif _rep_ph and _cur_ph != _rep_ph:
                        self._stage_reported_once = False
                        self._stage_reported_for = ""
                        self._emit_log_throttled(
                            "INFO",
                            "阶段已从 %s 切到 %s，解除「已上报」等待"
                            % (_rep_ph, _cur_ph or "(无)"),
                            key="stage_unblock", interval=3.0)
                    else:
                        # stage_name 是**方法**，必须调用而不是 getattr ——
                        # getattr(sch, "stage_name", "") 拿到的是 bound method
                        # 对象，永远 truthy，导致 end_stage() 清空全局阶段后
                        # 这台机器人仍被卡在「已上报本步完成，等待检查员通知」，
                        # 其它机器人已进对局流程、它却永远不参与出牌。
                        _stage = sch.stage_name() if callable(
                            getattr(sch, "stage_name", None)) else ""
                        # **超时自愈**（用户 11-11）：stage 超过 30 秒仍未收齐，
                        # 说明有机器人永远不会上报（胡牌/掉线/流程已切换）——
                        # 此时必须清掉 stage 让本机恢复工作，否则永久空转
                        # （实测 16:31 机器人2 胡牌后静默 40 分钟）。
                        if _stage:
                            _age = 0.0
                            try:
                                _age = float(sch.stage_age()) if hasattr(
                                    sch, "stage_age") else 0.0
                            except Exception:
                                _age = 0.0
                            if _age > 30.0:
                                self._emit_log(
                                    "WARN",
                                    "阶段 %s 超过 %.0f 秒未收齐（有机器人不再上报），"
                                    "清理阶段状态恢复工作" % (_stage, _age))
                                try:
                                    sch.end_stage()
                                except Exception:
                                    pass
                                self._stage_reported_once = False
                            else:
                                self._emit_log_throttled(
                                    "INFO", "已上报本步完成，等待检查员通知",
                                    key="stage_wait", interval=8.0)
                                try:
                                    self._release_turn(acted=False)
                                    self.scheduler.notify_check()
                                except Exception:
                                    pass
                                return None
            except Exception:
                pass

        # **全局阶段等待**（用户 16:40）：
        #   · 已收齐 → 由**检查员**统一宣布进入下一阶段
        #   · 2 秒未上报 → 通知对应机器人（催一次）
        try:
            self._check_stage_progress()
        except Exception as e:
            logger.debug("[阶段等待] 异常：%s", e)

        # **检查员通知的待办**（用户 16:12）：
        #   检查员只通知**需要完成操作**的那个机器人，
        #   本机取到待办就直接点自己的按钮，不用再各自重新检查一遍。
        try:
            if self._run_pending_task():
                return None
        except Exception as e:
            logger.debug("[待办] 执行失败：%s", e)

        # **检查员副露校正通知**（用户 15:13）：
        #   检查员测得本机实测手牌数后，会通知"你的副露应该是几组"，
        #   由本机自己判断是碰/直杠/暗杠（组数增加）还是补杠（组数不变）。
        #   这里每轮开头检查一次，收到就处理。
        try:
            if self._apply_meld_correction():
                self._reset_fail()
        except Exception as e:
            logger.debug("[副露校正] 处理失败：%s", e)

        # 本家已胡牌 → 本局不再参与出牌/碰/杠/胡（自己已胡）。
        #   · 血战到底：本局继续，但自己只旁观（让出轮次、通知他人）。
        #   · 倒倒胡 / 綦江麻将：胡牌即本局结束，同样不再点任何牌局按钮。
        # 注意：**不在重开局流程时**才拦 —— 重开局（结算→继续游戏→准备）
        # 是另一条流程，由 restart_mode 分支处理，不受这里影响。
        # 修复：非血战（倒倒胡/綦江）胡牌后 _hu_done 也应为 True，
        # 否则机器人会在结算界面/游戏结束后仍识别到「胡」按钮再次点击，
        # 误触发新一轮重开局（实测 19:01:23 机器人1 点胡 942,543）。
        if getattr(self, "_hu_done", False):
            _sch0 = getattr(self, "scheduler", None)
            _in_restart = False
            try:
                if _sch0 is not None:
                    _in_restart = bool(_sch0.is_restart_mode())
            except Exception:
                _in_restart = False
            if not _in_restart:
                try:
                    _sch0.release_turn(self.robot.id, acted=False)
                    _sch0.notify_check()
                except Exception:
                    pass
                return None

        # 启动后首次执行：先检测当前模拟器处于什么界面（只记录，不做操作）
        #
        # **调查员跳过**（用户 12-01）：它不绑定设备，取不到画面，
        # 跑启动检测只会一直报"拿不到画面（模拟器未连接？）"。
        _is_ck = False
        try:
            _sch_ck = getattr(self, "scheduler", None)
            _is_ck = bool(_sch_ck is not None
                          and _sch_ck.is_checker_only(self.robot.id))
        except Exception:
            _is_ck = False
        if not getattr(self, "_startup_detected", False):
            if _is_ck:
                self._startup_detected = True
                self._emit_log("INFO",
                               "调查员已启动：不绑定设备，只做界面判定汇总")
            else:
                try:
                    self._step_startup_detect()
                except Exception as ex:
                    logger.debug("[界面检测] 启动检测异常：%s", ex)
            # 检测完继续走正常流程，不阻塞

        sch = self.scheduler
        if sch is not None:
            try:
                # **幺地人优先于重开局模式**（用户 11-20 修复）：
                # 胡牌后 begin_restart 会进入"重开局模式"——那是**麻将**
                # 的流程（找【继续游戏】/【结算】/【同意】）。
                # 幺地人界面上的按钮是【准备开始】/【进入结算】，
                # 走麻将流程 → 小局结算界面没人点【准备开始】→ 卡死。
                # 所以幺地人分流必须提到重开局判断**之前**。
                # 幺地人已独立到 _step_ydr_flow，不在此流程
                # **GPS「距离显示」弹窗必须先关**（用户 12-16 实测 15:54）
                #
                # 弹窗会盖住整块牌桌。原来只有 `pdk.step()` / 麻将前置阶段
                # 里关它，而**重开局模式下走 `_step_restart()`，
                # 根本到不了那些地方** → 弹窗一直挡着 → 两台都判
                # 「等待结算方点结算/再来一局」→ 卡死（实测新房间 504220
                # 第 0/12 局，X 按钮就在右上角却没人点）。
                try:
                    if self._use_poco and self.poco_game is not None:
                        _gr = self.poco_game._dump()
                        # **统计上报必须最先做**（用户 12-18）：
                        # 原来这行在所有兜底之后，而 1.5.124 的准备兜底
                        # 会先 return None → 上报永远跑不到 → 报表全 0
                        # （实测 胡牌 42 次、鸡牌上报 0 次）。
                        try:
                            _scr_wd = self.poco_game.detect_screen(_gr)
                        except Exception:
                            _scr_wd = ""
                        # **不带参数**（用户 12-29）：`_watchdog_tick(self)` 不接受参数，
                        #   原来传了 `_scr_wd` → 每步 TypeError 被外层 except
                        #   吞掉 → try 块后面所有兜底（统计上报/结算点击/
                        #   准备按钮/邀请/继续游戏/番鸡/GPS）**全被跳过**。
                        self._watchdog_tick()
                        self._qj_try_report(_gr)
                        # **重开局流程残留兜底**（用户 12-18 实测 16:46）：
                        # 三台其实都在 playing（对局中），但重开局流程还停在
                        # agree 阶段，机器人反复「未找到「同意」按钮 → 问询检查员
                        # 「再来一局」是否成功 → 稍后再试」→ 死循环。
                        # 界面已经是牌局，就该强制结束重开局流程。
                        try:
                            if self.poco_game.detect_screen(_gr) == "playing":
                                _sc0 = getattr(self, "scheduler", None)
                                if (_sc0 is not None
                                        and _sc0.is_restart_mode()):
                                    # **已点过【继续游戏】→ 先解除结算保护**（用户 12-29）
                                    try:
                                        if getattr(self, "_continue_done", False):
                                            _sc0._hu_settle_pending = False
                                    except Exception:
                                        pass
                                    _sc0.finish_restart("界面已在牌局中（兜底）")
                                    self._emit_log(
                                        "INFO",
                                        "界面已在牌局中 → 结束重开局流程")
                        except Exception as _e_rr:
                            logger.debug("[重开局] 兜底异常：%s", _e_rr)
                        # **「点击屏幕任意位置进入结算」兜底**（用户 12-17 真机截图）
                        # 綦江小局结束后先出现这句提示，点一下屏幕才进结算面板；
                        # 不点就一直停在牌桌上（实测 00:00 第6/8局卡住）。
                        try:
                            if self.poco_game.settle_tap_prompt(_gr):
                                _em_t = self._primary_emulator_index()
                                if _em_t is not None and self._click_at(
                                        _em_t, 1170, 540, times=1,
                                        device_coord=True):
                                    self._emit_log_throttled(
                                        "INFO",
                                        "「点击屏幕任意位置进入结算」→ 已点击屏幕",
                                        key="settle_tap", interval=3.0)
                                    return None
                        except Exception as _e_tp:
                            logger.debug("[结算] 点击屏幕异常：%s", _e_tp)
                        # **准备按钮兜底**（用户 12-18 实测 16:14）：
                        # 胡牌 → 重开局流程后，三台都停在准备界面
                        # （screen=ready，准备按钮在 (1170,827)），
                        # 但**没有任何一台去点它**（日志「点【准备】」= 0 次），
                        # 应用就一直"检查邀请弹窗/等已准备"空转。
                        try:
                            _rd = self.poco_game.button_center("准备", root=_gr)
                            _em_r = self._primary_emulator_index()
                            if (_rd is not None and _em_r is not None
                                    and (time.time() - float(getattr(
                                        self, "_ready_ts", 0.0))) > 5.0):
                                if self._click_at(_em_r, _rd[0], _rd[1],
                                                  times=1, device_coord=True):
                                    self._ready_ts = time.time()
                                    self._emit_log(
                                        "INFO", "准备界面 → 点【准备】")
                                    # **点完【准备】要上报**（用户 12-30 实测
                                    #   10:26）：原来只点了按钮、没调
                                    #   mark_ready/mark_ready_done → 调查员
                                    #   settle:ready 永远 1/2 → 卡在 ready 循环
                                    #   （游戏其实已进换三张）。
                                    try:
                                        _sch_r = getattr(self, "scheduler", None)
                                        if _sch_r is not None:
                                            _sch_r.mark_ready(self.robot.id)
                                            _sch_r.mark_ready_done(self.robot.id)
                                    except Exception:
                                        pass
                                    return None
                        except Exception as _e_rd:
                            logger.debug("[准备] 兜底点击异常：%s", _e_rd)
                        # **重开局邀请弹窗优先点掉**（用户 12-18 真机确认，
                        # 反复出现多次的顽固 bug）：弹窗盖住结算面板，
                        # 机器人一直点【继续游戏】被弹窗吃掉 → 卡在结算界面，
                        # 另两台已正常进房。弹窗里的按钮是 InBtns/ok。
                        try:
                            _iv = self.poco_game.invite_ok_center(_gr)
                            _em_i = self._primary_emulator_index()
                            if (_iv is not None and _em_i is not None
                                    and (time.time() - float(getattr(
                                        self, "_invite_ts", 0.0))) > 5.0):
                                if self._click_at(_em_i, _iv[0], _iv[1],
                                                  times=1, device_coord=True):
                                    self._invite_ts = time.time()
                                    self._emit_log(
                                        "INFO", "重开局邀请弹窗 → 点【确定】")
                                    # **点完「确定」要上报「同意」**（用户 12-30
                                    #   实测 00:53）：原来只点了按钮、没调
                                    #   mark_agree_done → 调查员「已加入 1/4」
                                    #   永远不涨 → 卡在 settle:settle 循环。
                                    try:
                                        _sch_iv = getattr(self, "scheduler", None)
                                        if _sch_iv is not None:
                                            _sch_iv.mark_again_done(self.robot.id)
                                            _sch_iv.mark_agree_done(self.robot.id)
                                    except Exception:
                                        pass
                                    return None
                        except Exception as _e_iv:
                            logger.debug("[邀请] 处理异常：%s", _e_iv)
                        # **小局结算兜底**（用户 12-17 看真机画面确认 23:48）：
                        # 结算面板「您赢了」上的按钮是 Btns/BtnNext（继续游戏），
                        # 图片按钮没有中文 text。一台停在这里没点，另外两台
                        # 就永远停在「已准备」干等（第3/8局开不了）。
                        # 只要面板在、按钮在，就直接点掉。
                        try:
                            _pc = self.poco_game.button_center(
                                "继续游戏", root=_gr)
                            _em_c = self._primary_emulator_index()
                            if (_pc is not None and _em_c is not None
                                    and (time.time() - float(getattr(
                                        self, "_continue_ts", 0.0))) > 5.0):
                                if self._click_at(_em_c, _pc[0], _pc[1],
                                                  times=1, device_coord=True):
                                    # **时间窗节流**（同番鸡）：一次性锁会让
                                    # 第一次点击没生效时永久死等（实测 13:45
                                    # 机器人1 卡在 settle_continue，继续游戏按钮
                                    # (1887,984) 还在，另两台 ready_done 干等）。
                                    self._continue_done = True
                                    self._continue_ts = time.time()
                                    # **点过【继续游戏】→ 解除结算保护**（用户 12-29 实测）：
                                    #   新一局已开始，但 `_hu_settle_pending` 还留着 →
                                    #   `finish_restart()` 被挡 → 永远卡在 阶段=check。
                                    try:
                                        _schc = getattr(self, "scheduler", None)
                                        if _schc is not None:
                                            _schc._hu_settle_pending = False
                                    except Exception:
                                        pass
                                    self._emit_log(
                                        "INFO",
                                        "结算面板(%s) → 点【继续游戏】"
                                        % (self.poco_game.detect_screen(_gr)
                                           or "?"))
                                    # **点完【继续游戏】要上报**（用户 12-30）：
                                    #   调查员靠 `_continue_ready` 判「已完成」。
                                    try:
                                        _sch_c = getattr(self, "scheduler", None)
                                        if _sch_c is not None:
                                            _sch_c.mark_continue_done(self.robot.id)
                                    except Exception:
                                        pass
                                    return None
                        except Exception as _e_cn:
                            logger.debug("[结算] 继续游戏异常：%s", _e_cn)
                        # **番鸡兜底**（用户 12-17 实测 21:17 卡死）
                        # 綦江麻将胡牌后游戏弹出「番鸡」按钮，**必须点它**才会
                        # 进入小局结算；原来只有少数分支会调 `_run_fanji_flow()`，
                        # 一旦走不到就永久卡在番鸡界面（三台都在
                        # 「暂未轮到我出牌」空转，0 次点击）。
                        # 这里改成**每步先看一眼**：只要番鸡按钮在，就点。
                        try:
                            if (str(getattr(self.kb, "id", "") or "")
                                    == "qijiang_mahjong"
                                    and self.poco_game.button_center(
                                        "fanji", root=_gr) is not None
                                    and (time.time() - float(getattr(
                                        self, "_fanji_ts", 0.0))) > 5.0):
                                if self._run_fanji_flow():
                                    # **时间窗节流**（用户 12-17 实时监控发现死锁）：
                                    # 原来是一次性锁 `_fanji_done`，第一次点若没
                                    # 真正生效（结算面板上 Fanji 节点仍在），
                                    # 锁已置位 → 永不重试；而复位条件 hand_n>0
                                    # 在卡死时永不成立 → 机器人1 永远卡住
                                    # （实测 01:06：screen=playing 但 fanji 按钮
                                    #  仍在，另两台干等）。改成每 5 秒允许再点一次。
                                    self._fanji_ts = time.time()
                                    self._fanji_done = True
                                    return None
                        except Exception as _e_fj:
                            logger.debug("[番鸡] 兜底检查异常：%s", _e_fj)
                        # **綦江麻将：小局结算 → 上报鸡牌数**（用户 12-17）
                        # 复用这次 dump，不额外增加一次控件树拉取。
                        _gc = (self.poco_game.gps_popup_close_center(_gr)
                               if _gr else None)
                        # **麻将版 GPS「距离显示」弹窗**（用户 12-30 实测 01:05）：
                        #   綦江/荣昌 4 人局弹窗是 MJRoomPanel/GPS/GpsPanel
                        #   （不是跑得快的 IPGPSPanel）→ 原路径匹配 0 命中 →
                        #   弹窗永不关 → 界面未识别、手牌 0 张 → 看门狗停 loop。
                        #   关闭方式 = 点右上角 GPS 切换按钮。
                        if _gc is None and _gr:
                            try:
                                _gc = self.poco_game.gps_popup_close_center_mj(_gr)
                            except Exception:
                                _gc = None
                        if _gc is not None:
                            _em = self._primary_emulator_index()
                            if _em is not None and self._click_at(
                                    _em, _gc[0], _gc[1], times=1,
                                    device_coord=True):
                                self._emit_log_throttled(
                                    "INFO", "关闭 GPS「距离显示」弹窗（重开局流程）",
                                    key="gps_close_restart", interval=5.0)
                                self._notify_siblings()
                                return None
                except Exception as _e:
                    logger.debug("[GPS] 关闭弹窗异常：%s", _e)
                # **跑得快结算按钮**（用户 12-16 实测 16:10 卡死）
                #
                # 跑得快小局结算的按钮是 `PDKOverSinglePanel/Btns/Next`
                # （继续游戏）/`Back`（返回），大局是 `PKAllOverPanel/Btns/OneGame`
                # （再来一局）—— 与麻将模板完全不同。
                # 麻将的 `_step_continue` / `_step_settle` 只认麻将模板，
                # 在重开局模式下两台都卡在「阶段=continue」互相等。
                # 这里用 `pdk_settle_action()` 直接点它。
                # 跑得快已独立到 _step_pdk_flow，不在此流程
                # 重开局模式：停止问询，按阶段推进（继续游戏/结算/同意/准备）
                # **跑得快不走这套状态机**（用户 12-17，对齐 `AI_robot`）：
                # `_run.py` 里根本没有"重开局阶段机"，它直接看界面点按钮。
                # 原来这里对跑得快也生效 → 打满 8/8 后 `begin_restart()` 把
                # phase 停在 `check`，而检查员是**没有设备的调查员**、等不到
                # 上报 → 三台永远在「阶段=check」空转，新一局已经开打
                # （实测 17:21 卡住 8 分钟，牌局停在 第1/8 局）。
                if sch.is_restart_mode() and not self._is_card_game():
                    # **状态机与画面长期不一致 → 强制结束重开局**（用户 12-23）：
                    #   实测 10:15–10:28 卡死：牌桌其实已在 playing 等【碰】/【过】，
                    #   但重开局停在 check 且无「请出牌」（碰/过 提示时没有请出牌）
                    #   → `_looks_like_playing_now()` 判 False → 状态机永不出局
                    #   → 机器人不处理操作按钮 → 整局静默。
                    #   这里按"本机界面 = playing"持续超过 25 秒做兜底，
                    #   结束重开局回到正常问询（操作按钮/出牌都能处理）。
                    try:
                        return self._step_restart()
                    finally:
                        # 同样是提前 return，必须把通知补出去
                        self._notify_siblings()
                # **跑得快（扑克）必须在麻将调度之前分流**（用户 11-12）：
                # 麻将的 `_step_probe` 在抢轮次前就会跑（探测「请出牌」/操作按钮），
                # 跑得快没有这些元素 → 会一直判「未检测到」并派检查员，
                # 永远走不到 `_step_inner`（实测 16:49 三台都在跑麻将流程）。
                # 所以这里直接走扑克的独立流程。
                # 跑得快已独立到 _step_pdk_flow，不在此流程
                # **报听检查过渡态必须先处理**（用户 12-16 修复）
                #
                # 换三张完成 → `begin_baoting_check()` 置
                # `_baoting_check_pending=True`；只有
                # `_handle_baoting_check_transition()` 会让**庄家**上报
                # 「请出牌」检测结果（`_baoting_has`）。而它原来**只**在
                # 死代码 `_step_probe` 里被调用（生产流程从不执行）→
                # 永远没人上报 → `_maybe_finalize_order` 一直 return
                # （在等报听结果）→ `_default_play_order` 设不了 →
                # `_report_role_for_order` 每步都判"顺序未就绪"→ 重复上报
                # → **无限循环**（实测 13:45–13:50 跑了 1033 次，零出牌）。
                # **对局结束等待态优先于任何门控**（用户 12-24）：
                #   清副露 → 上报界面 → 静默，等调查员派结算流程；
                #   但**结算流程已启动**（restart_mode）时不能挡，否则继续游戏 /
                #   【结算】-【再来一局】/【同意】都执行不了。
                try:
                    if (getattr(self, "_settle_waiting", False)
                            and not self.scheduler.is_restart_mode()):
                        _sw = ""
                        try:
                            if self._use_poco and self.poco_game is not None:
                                _sw = self.poco_game.detect_screen()
                                if _sw:
                                    self.scheduler.report_screen(self.robot.id, _sw)
                        except Exception:
                            pass
                        self._emit_log_throttled(
                            "INFO",
                            "对局已结束（等待调查员派结算流程）→ 仅上报界面 %s，本机静默"
                            % (_sw or "?"),
                            key="settle_waiting_gate", interval=8.0)
                        return None
                except Exception:
                    pass

                try:
                    _bc = None
                    if self._use_poco and self.poco_game is not None:
                        _bc = self.poco_game._dump()
                    if _bc and self._handle_baoting_check_transition(_bc):
                        self._emit_log_throttled(
                            "WARN",
                            "[门控1] 卡在报听检查过渡态"
                            "（_baoting_check_pending=True）→ 本轮跳过，未进入出牌流程",
                            key="gate1_bt_trans", interval=5.0)
                        self._notify_siblings()
                        return None
                except Exception as _e:
                    logger.debug("[报听检查] 过渡态处理异常：%s", _e)
                # **启动时优先收齐身份**（用户 12-10）：取消探测后，
                # 首出牌者 = 问询顺序队首（按庄家位置），因此**身份必须
                # 先收齐**。若启动时已在对局中（跳过换三张/定缺等前置
                # 阶段），每台都应尽快上报自己的庄家身份。
                try:
                    # **顺序已设好就不再挡**（用户 12-24）：实测 11:03:24
                    #   机器人2 已「麻将默认问询顺序已设置（身份=dealer）」，
                    #   门控2 仍每轮打「卡在问询顺序未就绪」并 return。
                    _order_ok = bool(getattr(self.scheduler,
                                             "_default_play_order", None))
                    # **参与者变化 → 重算问询顺序**（用户 12-29 实测 4 人局）：
                    #   2 人局定的顺序在切到 4 人局后不会重算 → robot_3/robot_4
                    #   永远「非问询目标」。这里发现人数不一致就重算一次。
                    if _order_ok:
                        try:
                            _parts_o = self.scheduler._participants()
                            if (_parts_o and set(getattr(
                                    self.scheduler, "_default_play_order", [])
                                    or []) != set(_parts_o)):
                                self.scheduler._maybe_finalize_order()
                                _order_ok = bool(getattr(
                                    self.scheduler, "_default_play_order", None))
                        except Exception:
                            pass
                    # **庄家轮换 → 重新收身份重算顺序**（用户 12-29 实测）：
                    #   每小局庄家轮换后 `_mj_roles`/`_default_play_order` 还是
                    #   上一局的 → 问询顺序不再「庄家 → 庄下 → 庄对 → 庄上」。
                    if _order_ok:
                        try:
                            _pg_o = getattr(self, "poco_game", None)
                            _side_now = ""
                            if (_pg_o is not None
                                    and getattr(self, "_use_poco", False)):
                                _side_now = str(_pg_o.mj_banker_side() or "")
                            if _side_now:
                                _roles_now = getattr(
                                    self.scheduler, "_mj_roles", None) or {}
                                if _side_now != str(
                                        _roles_now.get(self.robot.id, "") or ""):
                                    self.scheduler.report_mj_role(
                                        self.robot.id, _side_now)
                                    _order_ok = bool(getattr(
                                        self.scheduler, "_default_play_order", None))
                        except Exception:
                            pass
                    if (not _order_ok) and self._report_role_for_order():
                        self._emit_log_throttled(
                            "WARN",
                            "[门控2] 卡在问询顺序未就绪"
                            "（_report_role_for_order=True）→ 本轮跳过，未进入出牌流程",
                            key="gate2_role", interval=5.0)
                        self._notify_siblings()
                        return None
                except Exception as e:
                    logger.debug("[麻将顺序] 启动上报身份异常：%s", e)
                # **开局前置阶段必须在等待/抢轮次之前处理**（用户 11-11）：
                # 准备/换三张/定缺是**每台机器人各自的界面**，与"轮到我
                # 出牌/探测"无关。原来放在 `_step_inner()` 里，只有抢到轮次
                # 的那台才执行 → 其余机器人卡在 `_wait_for_check()` 永远等
                # 不到通知（实测 19:23 机器人1 独占定缺、机器人2/3 从未
                # 执行，机器人1 反复"还差 2 个"空转）。
                #
                # **前置阶段绝不触发抢轮次**（用户 12-21 明确要求）：
                #   这里**无条件**尝试前置阶段处理，命中就结束本轮，
                #   压根不走到下面的 `_acquire_turn()`。
                #   原来还有一道 `_has_pre_game_phase()` 门槛（麻将的
                #   准备阶段被它挡掉 → 落到抢轮次 → 抢不到就跳过
                #   → 永远点不了【准备】，实测 [机器人4][庄下] 每 5 秒
                #   「抢轮次失败」，其他台一直「还差 1 个」）。
                #   `_check_pre_game_phases()` 内部按界面类型自行判定，
                #   不在准备/换三张/定缺界面就返回 False，不会误触发。
                try:
                    if self._check_pre_game_phases():
                        # **上报不能被门控吞掉**（用户 12-24）：机器人2 点了
                        #   【准备】后仍被门控3 挡，日志顺序显示「门控3 跳过」
                        #   先于「检测到已准备」，准备上报因此缺失。
                        try:
                            self._report_ready("门控3：前置阶段界面")
                        except Exception:
                            pass
                        self._emit_log_throttled(
                            "WARN",
                            "[门控3] 卡在前置阶段（准备/换三张/定缺）"
                            "→ 本轮跳过，未进入出牌流程",
                            key="gate3_pre", interval=5.0)
                        self._notify_siblings()
                        return None
                except Exception as e:
                        logger.debug("[前置阶段] 处理异常：%s", e)
                # **取消探测**（用户 12-10）：首出牌者 = 问询顺序队首
                # （`set_default_play_order` 按庄家位置排好），不再由
                # 各家轮流探测「请出牌」争抢。
                # 身份未收齐时队列是 `_exec` 顺序，收齐后自动纠正。
                # **定向问询门控**（用户 12-21）：
                #   playing 阶段**每次只问询 1 个机器人**——由上一个身份
                #   的玩家通知下一个（庄→庄下→庄对→庄上→庄…）。
                #   没接到问询通知的机器人这轮**不问询**（原样静默）。
                #   **非 playing 阶段保持广播（原样）**：准备/换三张/定缺/
                #   结算 仍是各台各自处理自己的界面。
                _playing_now = self._is_playing_now()
                # **牌局已开始 → 准备阶段必须结束**（用户 12-21）：
                #   启动瞬间可能残留 `pre_phase=="ready"`（本机还没开局就
                #   看到准备界面点过【准备】）→ playing 期间调查员会一直
                #   播报「准备状态：已准备 N/M」。一旦确认在牌局中，
                #   就结束准备阶段，之后不再判断任何准备状态。
                if _playing_now:
                    try:
                        if str(self.scheduler.pre_phase() or "") == "ready":
                            self.scheduler.set_pre_phase("")
                            self._emit_log(
                                "INFO",
                                "牌局已开始 → 准备阶段结束，不再判断准备状态")
                    except Exception as _e_pre:
                        logger.debug("[准备阶段] 结束残留 ready 异常：%s", _e_pre)
                # **定向门控以"调度器是否已定向通知别人"为准**（用户 12-23）：
                #   原来用 `_is_playing_now()` 判断 —— 但碰/杠动画等瞬间画面
                #   可能短暂不是 playing → 门控失效 → 机器人互相广播唤醒 →
                #   空转（实测 16:25:28-16:25:30 机器人1 连续 3 步
                #   「未检测到【请出牌】→ 通知下家」，而它已经没有牌权）。
                #   只要调度器有定向目标、且不是我，本轮就不问询。
                try:
                    _tgt = self.scheduler.notify_target()
                except Exception:
                    _tgt = ""
                if _tgt and _tgt != self.robot.id:
                    # **目标长时间没推进 → 释放**（用户 12-24）：否则全场静默死锁
                    if self.scheduler.notify_target_stale(8.0):
                        self._emit_log(
                            "WARN",
                            "问询目标 %s 超过 8 秒无动作 → 清空定向目标，恢复广播问询" % _tgt)
                        try:
                            self.scheduler.clear_notify_target()
                        except Exception:
                            pass
                    else:
                        self._emit_log_throttled(
                            "INFO", "本机非问询目标（目标=%s），本轮不问询" % _tgt,
                            key="not_target", interval=10.0)
                        return None      # 未接到问询通知 → 本轮不问询

                # **碰/杠后本机仍在自己的回合**（用户 12-23）：
                #   不需要等别人通知，直接进入出牌决策。
                if not getattr(self, "_after_meld_turn", False):
                    if not self._wait_for_check():
                        return None
            except Exception as e:
                # 这里以前是静的 pass。探测分支里对 snapshot(None) 取属性
                # 抛的 AttributeError 就是这样被藏了很久，表现为日志里
                # 紧挨着两条 "step 开始" 但什么都没发生。现在同样的异常只记一次。
                key = repr(e)
                if getattr(self, "_last_step_err", None) != key:
                    self._last_step_err = key
                    logger.warning("[%s] step 调度异常：%r", self.robot.name, e)
        # 正常轮转：轮到自己才操作
        #
        # **playing 阶段不抢轮次**（用户 12-21）：定向问询已经保证
        # "每次只问询 1 台"（上一个通知下一个）。抢轮次在这里只会添乱
        # ——队列在前置阶段 `return None` 时不 release_turn，队首永远是
        # 同一台，没抢到的那台永久卡死（实测 [机器人4][庄下] 每 5 秒
        # 「抢轮次失败」）。**非 playing 阶段保持原样**（仍抢轮次）。
        _need_turn = not self._is_playing_now()
        if _need_turn and not self._acquire_turn():
            # **抢轮次只为"出牌决策"服务**（用户 12-21 说明）：
            #   串行问询的目的是防止多台同时 dump Poco（每次 200ms+）、
            #   同时点击同一界面、日志交错。而
            #   **准备 / 换三张 / 定缺 / 结算 都是每台机器人各自的界面**，
            #   与"轮到我出牌"无关；串行反而会让没抢到的那台永远卡住
            #   —— 队列在前置阶段 `return None` 时不 release_turn，
            #   队首永远是同一台（实测 [机器人4][庄下] 每 5 秒"抢轮次失败"，
            #   其他台一直「已准备，等待其他机器人（还差 1 个）」）。
            _sc_nt = ""
            try:
                if self._use_poco and self.poco_game is not None:
                    _sc_nt = self.poco_game.detect_screen()
            except Exception:
                _sc_nt = ""
            # ① 前置阶段（准备/换三张/定缺）
            try:
                if self._check_pre_game_phases():
                    self._notify_siblings()
                    return None
            except Exception as _e_pg:
                logger.debug("[前置阶段] 抢轮次失败后补检异常：%s", _e_pg)
            # ② 结算类界面 → 兜底点击（继续游戏/同意/再来一局）
            if _sc_nt in (self.SCREEN_SETTLE_CONTINUE,
                          self.SCREEN_SETTLE_JS,
                          self.SCREEN_BIGSETTLE_INVITE,
                          self.SCREEN_BIGSETTLE_NOINVITE):
                try:
                    if self._poco_settlement_guard():
                        self._notify_siblings()
                        return None
                except Exception as _e_sg:
                    logger.debug("[兜底] 抢轮次失败后补检异常：%s", _e_sg)
            # ③ 真的轮到出牌才需要等轮次；其他界面把"卡在哪"打清楚
            try:
                _head = (self.scheduler._turn_queue or [None])[0]
            except Exception:
                _head = None
            self._emit_log_throttled(
                "WARN",
                "[门控4] 抢轮次失败（队首=%s 本机=%s 界面=%s）→ 本轮跳过"
                % (_head or "?", self.robot.id,
                   self.SCREEN_NAMES.get(_sc_nt, _sc_nt) or "(未识别)"),
                key="gate4_turn", interval=5.0)
            # 没抢到轮次也要通知，否则持有轮次的那方若正好在等通知就会互等
            self._notify_siblings()
            return None
        try:
            return self._step_inner()
        finally:
            acted = bool(getattr(self, "_acted_this_step", False))
            # 碰/杠后本家保留轮次（出牌），不交棒下家——否则下家被问询时
            # 无「请出牌」（游戏里是碰/杠者出牌），绕一圈才轮回本家，违背
            # 用户状态机「有操作→操作→出牌→问询下家」（用户 11-10）。
            keep = bool(getattr(self, "_keep_turn_after_meld", False))
            self._keep_turn_after_meld = False
            if not keep:
                # 本轮结束（无论是否真的操作）都交棒
                _t_rel = time.time()
                self._release_turn(acted=acted)
                # **交棒**（用户 12-21 规则）：
                #   · playing 阶段 → **定向通知**下一个身份的玩家
                #     （每次只问询 1 台；牌局开始由调查员通知庄家）
                #   · 非 playing 阶段 → **广播**（原样，各台各自处理）
                # **规则 2（用户 12-23）**：本局因胡牌结束 → **不交棒、不通知下家**，
                #   直接进结算流程（`begin_restart` 已在胡牌处理里调过）。
                _skip_notify = bool(getattr(self, "_hu_ended_game", False))
                if _skip_notify:
                    self._hu_ended_game = False
                if _skip_notify:
                    _nxt = ""
                else:
                    _nxt = ""
                    try:
                        if self._is_playing_now():
                            _nxt = self._notify_next_player()
                    except Exception:
                        _nxt = ""
                if not _nxt and sch is not None and not _skip_notify:
                    # 通知其他机器人：可以开始检查了
                    # （胡牌结束时也不广播，避免把别人拉回问询）
                    try:
                        sch.notify_check()
                    except Exception:
                        pass
                # **计时**（用户 12-10）：交棒耗时（下一台何时能开始）
                _rel_ms = int((time.time() - _t_rel) * 1000)
                if _rel_ms >= 300:
                    self._emit_log(
                        "INFO", "[耗时] 交棒给下一台用时 %d ms" % _rel_ms)


    def _step_restart(self) -> Optional[Decision]:
        """重开局流程的阶段分发。

        check    : 随机 1 个机器人判断是【继续游戏】还是【结算】
        continue : 全体点「继续游戏」
        settle   : 检查员点「结算」
        again    : 检查员点「再来一局」
        agree    : 其余机器人点「同意」
        ready    : 全体点「准备」
        """
        sch = self.scheduler
        phase = ""
        try:
            phase = sch.restart_phase()
        except Exception:
            phase = ""
        # **阶段看门狗**（用户 12-23）：阶段 40 秒不推进 → 按画面直接行动。
        #   实测 settle/agree 会因多台重复上报而反复回退，状态机原地打转
        #   （11:24–11:25 全 4 台卡在「阶段=settle（等待别人点）」）。
        #   到点就按画面做该做的事（点继续游戏/结算/再来一局/同意/准备，
        #   或界面已在牌局中则结束重开局），不再等状态机。
        # 诊断（用户 11-11）：把「本机在重开局流程的哪个阶段」记下来，
        # 否则出现"点完再来一局后无人点同意"时完全看不到各机在干什么
        # （实测 18:07 机器人2 胡牌后静默，无法定位卡在哪一步）。
        #
        # **措辞按阶段区分**（用户 12-21）：原来统一写
        # 「本机等别人操作/负责点同意」，但
        #   check    = 判定本局是【继续游戏】还是【结算】
        #   continue = 点【继续游戏】
        #   settle   = 点【结算】
        #   again    = 点【再来一局】
        #   agree    = 点【同意】
        #   ready    = 点【准备】
        # 只有 agree 才是"点同意" → 措辞与阶段不符会误导排查。
        try:
            _actor = getattr(sch, "settle_actor", None)
            _actor = _actor() if callable(_actor) else _actor
            _is_actor = (_actor == getattr(self.robot, "id", None))
            _hint = {
                "check": ("本机负责判定：继续游戏 / 结算"
                          if _is_actor
                          else "本机等待判定：继续游戏 / 结算"),
                "continue": "本机点【继续游戏】",
                "settle": ("本机点【结算】"
                           if _is_actor
                           else "本机等待【结算】（别的机器人负责点）"),
                "again": ("本机点【再来一局】"
                          if _is_actor
                          else "本机等待【再来一局】（别的机器人负责点）"),
                "agree": "本机点【同意】",
                "ready": "本机点【准备】",
            }.get(phase, "本机等待阶段推进")
            self._emit_log_throttled(
                "INFO",
                "重开局流程：阶段=%s（%s）" % (phase or "(空)", _hint),
                key="restart_phase_%s" % phase, interval=5.0)
        except Exception:
            pass
        if phase == "check":
            return self._step_check_screen()
        if phase in ("", "continue"):
            return self._step_continue()
        return self._step_settle(phase)

    # ------------------------------------------------------------------
    # 「再来一局」确认机制（用户 11-13）
    # ------------------------------------------------------------------


    def _step_settle(self, phase: str) -> Optional[Decision]:
        """结算流程：结算 → 再来一局 → 同意 → 准备。

        规则（用户确认）：
          1. 检查员判定为【结算】后，由**它自己**点【结算】，再点【再来一局】
          2. 其余机器人检测【同意】并点击
          3. 除检查员外的机器人全部同意后进入准备阶段
          4. 所有机器人在准备区（zhunbeiquyu）点【准备】
          5. 点完准备 → 进入首次「请出牌」检查
        """
        sch = self.scheduler
        name = {"settle": "结算", "again": "再来一局",
                "agree": "同意", "ready": "准备"}.get(phase, phase)

        # 先刷新一张图，后面的模版匹配都基于它
        #
        # **Poco 模式不依赖截图**（用户 11-11 卡死修复）：Poco 用控件树
        # 定位按钮，`_has_frame()` 若因未接 scrcpy 而返回 False，会导致
        # 该机器人每轮都在这里 `return None` —— 永远不点「同意」，
        # 而检查员已在等它（实测 18:07：点完「再来一局」后机器人2 静默）。
        _poco_ok = bool(self._use_poco and self.poco_game is not None)
        if not _poco_ok:
            self._grab_snapshot(light=True)
            if not self._has_frame():
                self._emit_log_throttled(
                    "WARN", "拿不到画面（模拟器未连接？），跳过%s流程" % name,
                    key="no_frame_settle", interval=15.0)
                return None

        if phase in ("settle", "again"):
            # 用户（11-11）流程定义：
            #   ① 检测到【结算】→ 通知所有机器人当前阶段
            #   ② 其余机器人**静默等待**（不动作、不刷日志）
            #   ③ **随机一个**机器人（settle_actor）**连续**点【结算】→【再来一局】
            #   ④ 点完「再来一局」→ 立即通知其他机器人点【同意】
            #
            # 所以 settle 和 again 合并处理：由 settle_actor 一轮内连点两步，
            # 点完马上 mark_again_done 把阶段推到 agree 并 notify_all，
            # 其他机器人立刻收到通知去点「同意」（不用再等下一轮 step）。
            # **先看当前界面**（用户 11-17 修复）：
            # 原来这段只在"结算方"分支里做，导致**非结算方**
            # 即使在邀请弹窗界面（该点「同意」）也只会静默等待 →
            # 结算方点完「再来一局」后阶段没推进，全场卡死
            # （实测 11:57：机器人2 在 bigsettle_invite 界面静默 2 分钟）。
            _scr = "unknown"
            if self._use_poco and self.poco_game is not None:
                try:
                    _scr = self.poco_game.detect_screen()
                except Exception:
                    _scr = "unknown"

            # **邀请框已弹出 → 无论谁是结算方，都该点「同意」**
            # （用户 11-17：必须实际识别到「同意」按钮才点，不推测）
            if _scr == self.SCREEN_BIGSETTLE_INVITE:
                if self.poco_game.button_center("同意") is not None:
                    self._emit_log(
                        "INFO", "检测到邀请框 +「同意」按钮 → 点击同意")
                    if self._click_other_button("tongyi", "同意"):
                        self._reset_fail("agree")
                        try:
                            sch.mark_again_done(self.robot.id)
                            sch.mark_agree_done(self.robot.id)
                        except Exception:
                            pass
                        self._emit_log("INFO", "已点「同意」")
                        # **上报里带上结算类型**（用户 12-24）：调查员靠它分流
                        try:
                            if self.scheduler is not None:
                                self.scheduler.report_screen(self.robot.id, "settle_jiesuan")
                        except Exception:
                            pass
                    return None

            if not sch.is_settle_actor(self.robot.id):
                # ② 静默等待：这一步由结算方独占，本机什么都不做。
                self._emit_log_throttled(
                    "INFO",
                    "等待结算方点「结算/再来一局」（本机静默等待）",
                    key="wait_settle_actor", interval=6.0)
                return None

            # **邀请框已弹出**（用户 11-12）：说明「再来一局」已经点过了，
            # 本机现在该做的是点「同意」，不该再去点「再来一局」
            # （按钮已消失，点了也无效，还会把阶段拖在 again 卡住）。
            # 邀请框已在上面统一处理（非结算方也走同一分支），这里不再重复。

            _skip_settle = _scr in (self.SCREEN_BIGSETTLE_NOINVITE,
                                    self.SCREEN_BIGSETTLE_INVITE)

            # ③-2 点「结算」（已在结算阶段点过就跳过，避免重复点）
            if not _skip_settle and phase == "settle":
                if self._click_settle_button("jiesuan", "结算"):
                    self._reset_fail("settle")
                    try:
                        sch.mark_settle_done(self.robot.id)
                    except Exception:
                        pass
                    # 等「再来一局」新界面渲染出来（Poco 最多等 2 秒）
                    self._wait_settle_ui("再来一局")
                elif self._bump_fail("settle"):
                    return self._screen_fallback("settle")

            # ③-3 点「再来一局」，点完**立即**通知其他人点「同意」
            if self._click_settle_button("zailiayiju", "再来一局"):
                self._reset_fail("again")
                # **跳过「结算」点击时补一次 mark_settle_done**（用户 12-30）：
                #   `_skip_settle`（bigsettle_noinvite/invite 界面）时上面没点
                #   「结算」→ 阶段还是 settle → mark_again_done 会因
                #   phase != again 返回 False → 状态机永远停在 settle。
                try:
                    sch.mark_settle_done(self.robot.id)
                except Exception:
                    pass
                # mark_again_done 内部把阶段推到 agree + notify_all，
                # 其他机器人随即被唤醒去点「同意」。
                try:
                    sch.mark_again_done(self.robot.id)
                except Exception:
                    pass
                self._emit_log(
                    "INFO", "已点「再来一局」，通知其他机器人点「同意」")
                # **上报里带上结算类型**（用户 12-24）：调查员靠它分流
                try:
                    if self.scheduler is not None:
                        self.scheduler.report_screen(
                            self.robot.id, "settle_jiesuan")
                except Exception:
                    pass
                # **大局完成计数**（用户 12-21 验收口径）：
                #   「再来一局」点成功 = 一个大局结束，日志直接给出累计数，
                #   验收"连续 10 个大局"时不用靠猜。
                try:
                    _bn = sch.note_big_settle()
                    self._emit_log(
                        "INFO", "【统计】第 %d 个大局完成（本进程累计）" % _bn)
                except Exception as _e_bs:
                    logger.debug("[统计] 大局计数异常：%s", _e_bs)
                self._wait_settle_ui("同意")
            elif self._bump_fail("again"):
                return self._screen_fallback("again")
            return None

        if phase == "agree":
            # **创建房间失败 → 回退 check**（用户 11-17 流程图）：
            # 「任意机器人未检查到 2 种情况，视为创建房间失败，
            #   调查员回退判断大局是否结束检查」
            #
            # 2 种情况 = ① 邀请框（未加入）② 邀请好友/准备按钮（已加入）。
            # 这里让**检查员**负责判定：超时仍看不到任何一种 → 回退。
            if sch.is_settle_actor(self.robot.id) or sch.is_checker(self.robot.id):
                try:
                    if sch.agree_failed():
                        scr = ""
                        try:
                            scr = self.poco_game.detect_screen() if self.poco_game else ""
                        except Exception:
                            scr = ""
                        # 只有在"既不是邀请框、也不是已加入"时才回退
                        if scr not in ("bigsettle_invite", "ready",
                                       "ready_done", "settle_continue",
                                       "settle_jiesuan", "playing"):
                            self._emit_log(
                                "WARN",
                                "创建房间失败：agree 阶段超时且未见邀请框/已加入"
                                "（当前=%s）→ 回退 check 重新判定" % (scr or "unknown"))
                            try:
                                sch.rollback_to_check("邀请未出现")
                            except Exception:
                                pass
                            return None
                except Exception:
                    pass
            if sch.is_settle_actor(self.robot.id):
                # **检查员侧：处理其他机器人的确认请求**（用户 11-13）
                self._pdk_handle_again_confirm()
                return None                 # 发起者不需要同意
            if self._click_other_button("tongyi", "同意"):
                self._reset_fail("agree")
                if sch.mark_agree_done(self.robot.id):
                    self._emit_log("INFO", "其余机器人全部已同意，进入准备阶段")
            elif self._bump_fail("agree"):
                return self._screen_fallback("agree")
            else:
                # **点不到「同意」→ 回问检查员确认**（用户 11-13）：
                # 检查员（点「再来一局」的那台）需要确认它到底点成功没有：
                #   · 成功 → 大家重新检查邀请框（再等等就会弹出来）
                #   · 失败 → 检查员重新点「再来一局」，再通知大家点同意
                self._pdk_ask_again_confirm()
                self._emit_log_throttled(
                    "WARN", "未找到「同意」按钮，已询问检查员"
                            "「再来一局」是否点成功，稍后重试",
                    key="agree_no_btn", interval=4.0)
            return None

        if phase == "ready":
            # 先看「已准备」标记：本机已完成准备就直接上报，不找按钮了。
            # （点过准备后按钮就消失了，只靠找按钮会一直空转。）
            try:
                getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
                shot = getter() if callable(getter) else ""
            except Exception:
                shot = ""
            if shot and self._match_ready_done(shot):
                if not getattr(self, "_ready_done_flag", False):
                    self._emit_log("INFO", "检测到「已准备」，本机已完成准备，"
                                            "上报等待其他机器人")
                    self._report_ready_done()
                else:
                    self._emit_log_throttled(
                        "INFO", "已准备，等待其他机器人",
                        key="wait_ready2", interval=5.0)
                    # **前置阶段（准备/换三张/定缺）不能阻塞等通知**（用户 12-30 实测 12:24）：
                    #   定向问询时 `_notify_target` 指向别人 → `wait_for_check` 立刻返回 False
                    #   → 死循环且永远不再检查画面 → 错过「换三张确定」。改为直接返回，
                    #   下一步重新看界面（与其它前置分支一致）。
                    pass  # 不阻塞：下一步重新检测前置阶段
                return None

            # **点「准备」之前先关 GPS 弹窗**（用户 11-13）：
            # 再来一局 → 所有人同意 → 进房后会弹出 GPS 授权框，
            # 它会**挡住「准备」按钮** → 必须先关掉才能点准备。
            # 原来只在 `_check_pre_game_phases`（准备界面那条路径）加了，
            # 而重开局流程走的是这里（`_step_settle` 的 ready 阶段），
            # 所以实测 17:01 三台都没关 GPS 就直接点准备。
            try:
                if self._pdk_close_gps():
                    self._emit_log("INFO", "已关闭 GPS 弹窗，继续点击「准备」")
                else:
                    # GPS 弹窗还在（关不掉）→ 别急着点准备，等下一轮重试，
                    # 否则会点到弹窗背景上（用户 11-13）
                    if self._gps_popup_present():
                        self._emit_log_throttled(
                            "WARN", "GPS 弹窗仍存在，先关闭再准备",
                            key="gps_still_there", interval=3.0)
                        return None
            except Exception:
                pass

            if self._click_other_button("zhunbei", "准备", region_rect=self._ready_area()):
                self._reset_fail("ready")
                # **全局准备状态**：点了「准备」→ 本机已准备
                try:
                    sch.mark_ready(self.robot.id)
                except Exception:
                    pass
                if sch.mark_ready_done(self.robot.id):
                    self._clear_melds("新的大局开始，清空副露")
                    try:
                        sch.clear_discards()
                    except Exception:
                        pass
                    self._emit_log("INFO", "全部准备完成，新一局开始，进入首次「请出牌」检查")
                    # 用户要求：开局有发牌/飞牌动画，动画里的牌面高光/飘字会被
                    # 误认成「碰/杠」按钮（实测 10:03:11 把开局动画认成杠）。
                    # 这里等动画播完再进下一步，避免误判。
                    self._wait_deal_animation()
            elif self._bump_fail("ready"):
                return self._screen_fallback("ready")
            return None

        return None


    def _step_continue(self) -> Optional[Decision]:
        """【继续游戏】阶段：检查员已判定是继续游戏界面，全体各点一次。

        与旧逻辑的区别：不再靠「重试 5 次找不到就转结算」来猜界面类型——
        界面类型已由检查员在 check 阶段判定，这里只负责点自己那一份。
        """
        # **本机已回到牌局 → 立即结束重开局流程 + 清阶段**（实测 19:51）：
        # 启动时两台设备状态不同 —— 机器人1 在结算（未准备）、机器人2 已准备。
        # 机器人1 点「继续游戏」后直接进入游戏（检测到请出牌），但没上报
        # 「已准备」→ 全局 stage 没收齐 → `stage_name()` 一直非空 →
        # 机器人2 卡在「已上报本步完成，等待检查员通知」。
        # 这里：一旦本机检测到已回到牌局，立即 finish_restart + end_stage，
        # 把 stage 清空，让卡住的其它机器人放行（进入正常问询流程）。
        try:
            if (self._is_playing_now()
                    or self._looks_like_playing_now()):
                self._emit_log(
                    "INFO",
                    "本机已回到牌局（界面=游戏中），结束重开局流程并清阶段")
                sch0 = getattr(self, "scheduler", None)
                if sch0 is not None:
                    try:
                        sch0.finish_restart("本机已回到牌局")
                    except Exception:
                        pass
                    try:
                        if hasattr(sch0, "end_stage"):
                            sch0.end_stage()
                    except Exception:
                        pass
                    try:
                        self._stage_reported_once = False
                    except Exception:
                        pass
                    try:
                        self._continue_done = False
                    except Exception:
                        pass
                return None
        except Exception:
            pass
        # **全体已准备 → 进入对局流程检查**
        #
        # 用户需求：已准备人数 == 机器人数 → 全场就绪 → 恢复对局流程。
        # （各机的「继续游戏」是各自的按钮，必须每台都点过才算就绪。）
        #
        # **但游戏中不检查准备状态**（用户 14:48）：
        #   准备状态只在"结算 → 准备"这条流程里有意义；
        #   一旦界面已是"游戏中"，就不要再拿准备状态做判定。
        try:
            if (self.scheduler is not None
                    and self.scheduler.all_ready()
                    and self.scheduler.is_restart_mode()
                    # **只在准备阶段判定**（用户 12-21）：换三张/playing/
                    # 大局结算阶段不再判断准备状态。
                    and self.scheduler.in_ready_phase()
                    and not self._is_in_game_phase()):
                self._emit_log(
                    "INFO", "全体已准备（%d/%d），结束重开局流程，进入对局流程检查"
                    % (self.scheduler.ready_count(),
                       self.scheduler.ready_total()))
                try:
                    self.scheduler.finish_restart("全体已准备")
                except Exception as e:
                    logger.debug("[准备状态] 结束重开局失败：%s", e)
                self._continue_done = False
                self._reset_fail()
                return None
        except Exception:
            pass

        # **本机已是「已准备」界面 → 直接标记完成**（用户 16:12）。
        #
        # 「继续游戏」是各自的按钮，但点过之后画面就变成
        # 「准备界面（无准备按钮）」了 —— 这时再去找按钮是找不到的。
        # 检查员应该只通知**还没点**的那台机器人，
        # 已点过的直接记账完成（准备状态 = 3/4）。
        try:
            screen_now = self._detect_screen_now()
            if screen_now in (self.SCREEN_READY_DONE, self.SCREEN_WAITING):
                self._continue_done = True
                # **记账必须每次都做**（用户 12-21 实测卡死修复）：
                #   `mark_continue_done()` 是 discard 语义、`mark_ready()`
                #   是 set 语义，**都是幂等的**，重复调用无害。
                #   原来这两句被 `if not _stage_reported_once:` 守卫包着
                #   → 只要这台机器人在别的路径先消耗掉了那个标志，
                #   它就**永远不记账** → `_restart_remaining` 永远差它
                #   → 重开局阶段永远停在 continue（实测 17:29–17:35：
                #   只有 1 台真正点到【继续游戏】，其余 3 台界面已是
                #   「已准备」却没记账，几分钟都推进不了）。
                #   守卫只保留给"阶段上报"（避免重复刷日志）。
                # **结算界面不算已准备**（用户 12-24 实测）：两台都停在大局结算界面
                #   （房间 260851 / 第 4/4 局 / 有【结算】按钮）时，这里无条件记账会让
                #   调查员「全体已准备 2/2」→ 错误进 exchange → 门控3/报听 0/2 卡死。
                _scr_mc = ""
                try:
                    if self._use_poco and self.poco_game is not None:
                        _scr_mc = self.poco_game.detect_screen()
                except Exception:
                    _scr_mc = ""
                if _scr_mc not in ("settle_jiesuan",
                                    "bigsettle_invite", "bigsettle_noinvite"):
                    try:
                        self.scheduler.mark_continue_done(self.robot.id)
                    except Exception:
                        pass
                # **③ 界面已是「已准备」= 准备阶段-已准备**（用户 12-21）：
                #   统一走 `_report_ready()`（内部已含 mark_ready +
                #   report_stage_action_done，且只在准备阶段生效）。
                # **结算界面不能算「已准备」**（用户 12-24 实测）：
                #   两台都停在大局结算界面（房间 260851 / 第 4/4 局 / 有【结算】按钮），
                #   却被这里无条件记成已准备 → 调查员「全体已准备 2/2」→ 错误进入
                #   exchange（换三张）→ 门控3 卡住、报听 0/2 卡死。
                _scr_rd = ""
                try:
                    if self._use_poco and self.poco_game is not None:
                        _scr_rd = self.poco_game.detect_screen()
                except Exception:
                    _scr_rd = ""
                # 只挡**大局结算**：小局结算（settle_continue）点【继续游戏】
                # 本来就算已准备，不能一起挡掉。
                _SETTLE_SCREENS = ("settle_jiesuan",
                                   "bigsettle_invite", "bigsettle_noinvite")
                if _scr_rd in _SETTLE_SCREENS:
                    self._emit_log_throttled(
                        "INFO",
                        "仍在结算界面（%s）→ 不上报已准备，等调查员派结算流程"
                        % _scr_rd,
                        key="still_settle_no_ready", interval=8.0)
                else:
                    try:
                        self._report_ready("界面已是已准备")
                    except Exception:
                        pass
                if not getattr(self, "_stage_reported_once", False):
                    self._stage_reported_once = True
                    self._stage_reported_for = "ready"
                    self._emit_log(
                        "INFO", "本机已是「已准备」界面，"
                                "本步完成（已点过「继续游戏」），上报")
                    # 阶段上报（全局收齐才推进）
                    try:
                        if hasattr(self.scheduler, "report_stage_done"):
                            self.scheduler.report_stage_done(self.robot.id)
                    except Exception:
                        pass
                else:
                    self._emit_log_throttled(
                        "INFO", "已上报本步完成，等待其他机器人",
                        key="stage_wait", interval=8.0)
                return None
        except Exception:
            pass

        # 注意：「继续游戏」是**每个机器人自己的按钮**（用户 13:2x 纠正）。
        # 不能因为别人点了就跳过自己的 —— 各自的弹窗要各自点。
        # 本机若已点过（_continue_done），走下面的等待分支；
        # 本机若没点过但画面上已无该按钮，说明**本机这一步已完成**
        # （已点或界面已推进），上报完成即可。
        # 已点过：等其他人点完即可（不重复点，也不误判为结算）
        if getattr(self, "_continue_done", False):
            waited = 0.0
            while waited < 15.0:
                # 停止卡顿修复：等待「其他人点完」时响应停止请求，
                # 否则线程最多卡在这里 15 秒（实测点停止卡几秒）。
                if getattr(self, "_stop_requested", False):
                    self._emit_log("INFO", "检测到停止请求，退出等待其他人点继续游戏")
                    return None
                time.sleep(2.0)
                waited += 2.0
                try:
                    if not self.scheduler.is_restart_mode():
                        return None
                    if self.scheduler.restart_phase() != "continue":
                        return None
                except Exception:
                    break
            return None

        # 每轮重试前先确认：调度器是否还停在 continue 阶段。
        # 若已切到 settle/agree 或整个重开局流程已结束，说明别人已经处理完，
        # 本机不该再在这里反复截图（否则会一直卡在 continue）。
        try:
            if not self.scheduler.is_restart_mode():
                return None
            if self.scheduler.restart_phase() not in ("", "continue"):
                return None
        except Exception:
            pass

        self._emit_log("INFO", "step 开始（继续游戏）")
        retries = int(getattr(self, "continue_retries", 5) or 1)
        gap = float(getattr(self, "continue_retry_interval", 2.0) or 0)

        for i in range(1, retries + 1):
            # **Poco 模式不依赖截图**（用户 11-11）：Poco 用控件树定位按钮，
            # `_has_frame()` 依赖 scrcpy 截图帧，Poco 模式下可能一直为 False
            # → 卡在「拿不到画面」重试，永远点不了「继续游戏」。
            _poco_ok = bool(self._use_poco and self.poco_game is not None)
            if not _poco_ok:
                self._grab_snapshot(light=True)
                if not self._has_frame():
                    self._emit_log_throttled(
                        "WARN", "拿不到画面（模拟器未连接？），%.0f 秒后重试（%d/%d）" % (gap, i, retries),
                        key="no_frame_continue", interval=15.0)
                    time.sleep(gap)
                    continue
            if self._try_continue_button():
                self._reset_fail("continue")
                self._finish_continue()
                return None
            else:
                # 连续 2 次识别不到 → 全屏判定当前画面，按状态决策
                if self._bump_fail("continue"):
                    # 本机是否**确实**已点过？需连续多次确认，
                    # 避免弹窗还没渲染出来就误报完成（会漏点按钮）。
                    if self._confirm_no_button_already_done():
                        self._emit_log(
                            "INFO", "本机已是「无准备按钮」界面（多次确认），"
                                    "上报本步完成（已点过「继续游戏」）")
                        self._finish_continue()
                        return None
                    return self._screen_fallback("continue")
                if i < retries:
                    self._emit_log(
                        "INFO", "未检测到「继续游戏」，%.1f 秒后重试（%d/%d）" % (gap, i, retries))
            if i < retries and gap > 0:
                time.sleep(gap)

        # 多次都没点到「继续游戏」。
        #
        # 这里**不能**直接 _finish_continue() 把自己标记为"已完成"：
        # 若本机弹窗其实还在（只是没识别到），标记完成后调度器会认为全员点完、
        # 结束重开局流程，但本机那台的弹窗从未被点 → 两台都卡在结算界面，
        # 之后一直"未检测到操作按钮"空转（实测 11:01:04~11:01:29）。
        #
        # 但也不能无限等：若超时仍未点完，说明本机确实点不到，
        # 交给调度器兜底推进（转结算流程），避免全场空转。
        stalled = False
        try:
            stalled = self.scheduler.continue_stalled(self.robot.id)
        except Exception:
            stalled = False

        if stalled:
            self._emit_log(
                "WARN", "连续 %d 次未点到「继续游戏」且已超时，转结算兜底流程" % retries)
            try:
                self.scheduler.continue_failed(self.robot.id)
            except Exception as e:
                logger.debug("切换结算流程失败：%s", e)
        else:
            self._emit_log(
                "WARN", "连续 %d 次未点到「继续游戏」，等待下一轮继续尝试" % retries)
        return None


    def _step_check_screen(self) -> Optional[Decision]:
        """胡牌后：由随机选出的检查员判断小局结算界面是【继续游戏】还是【结算】。

        非检查员：什么都不做，等检查员判定后按新阶段行动。
        检查员  ：先找【继续游戏】；找到 → 通知全体点「继续游戏」；
                  找不到 → 判定为【结算】，进入 settle 阶段（自己点结算）。
        """
        sch = self.scheduler
        try:
            is_checker = sch.is_checker(self.robot.id)
        except Exception:
            is_checker = False
        if not is_checker:
            # 非检查员：等待检查员给出结论（阻塞等待，不空转）。
            #
            # 但要防一种实测场景（10:48 用户反馈）：
            #   两台机器人启动时状态不同 —— 一台已点过「继续游戏」进入牌局，
            #   另一台还在结算界面。检查员可能就在已经开打的那台上，
            #   它不会再来判定，于是本机永远等不到结论。
            # 因此非检查员也要能自己看一眼：如果界面已经是「游戏中」，
            # 说明这一局已经在打了，直接结束重开局流程。
            #
            # **但必须先排除"结算面板还没弹出来"的过渡期**（用户 11-17）：
            # 实测 13:05 机器人2 胡牌后 1 秒内就判定"已是牌局中"，
            # 那时结算面板还没渲染，看到的是牌桌 → 误判退出 →
            # 检查员点「继续游戏」后没人跟进，卡了 2 分钟。
            # 现在：先等结算类界面出现（最多 `check_settle_wait` 秒），
            # 若等到了就以结算流程为准；等不到才认为是"已回牌局"。
            _settle_seen = False
            if self._use_poco and self.poco_game is not None:
                _wait_s = float(getattr(self, "check_settle_wait", 3.0) or 0)
                _deadline = time.time() + _wait_s
                while time.time() < _deadline:
                    try:
                        _sc = self.poco_game.detect_screen()
                    except Exception:
                        _sc = "unknown"
                    if _sc in ("settle_continue", "settle_jiesuan",
                               "bigsettle_invite", "bigsettle_noinvite"):
                        _settle_seen = True
                        break
                    if _sc in ("ready", "ready_done"):
                        # 已准备界面：说明本机该走的流程已走完
                        break
                    time.sleep(0.3)
            # **自检 + 上报**（用户 12-04 方案A）：调查员是检查员（无设备），
            # robot_1/2/3 各自用 Poco 自检并上报自身状态给调查员，
            # 不再等检查员设备判定（调查员走 _step_checker_only 到不了这里）。
            _sc = "unknown"
            try:
                _sc = self.poco_game.detect_screen() if self.poco_game else "unknown"
            except Exception:
                _sc = "unknown"
        
            if _sc == "settle_continue":
                # 小局结算界面（有「继续游戏」）→ 点「继续游戏」→ 上报已点继续游戏
                # **推进 check->continue**（用户 12-04）：旧逻辑由检查员
                #   checker_found_continue 推进；现检查员是无设备的调查员，
                #   由检测到继续游戏的机器人推进（幂等，重复调无害）。
                try:
                    sch.checker_found_continue(self.robot.id)
                except Exception as _e:
                    logger.debug("[重开局] 推进 continue 失败：%s", _e)
                if self._try_continue_button():
                    self._continue_done = True
                    try:
                        sch.mark_continue_done(self.robot.id)
                    except Exception:
                        pass
                    try:
                        sch.report_screen(self.robot.id, "ready_done")
                    except Exception:
                        pass
            elif _sc in ("settle_jiesuan", "bigsettle_invite", "bigsettle_noinvite"):
                # 大局结算界面 → 上报，调查员驱动大局结算流程
                try:
                    sch.report_screen(self.robot.id, _sc)
                except Exception:
                    pass
                # **检查员无设备 → 由本机推进 check→settle**（用户 12-16）
                # 调查员（无设备）当检查员时只广播全局状态，不会执行
                # _step_check_screen 的检查员分支 → 没人推进阶段 →
                # 两台非检查员永远等结论 → 大局结算死锁
                # （实测 12:26 第 8/8 局卡 5 分钟，两台都停在结算界面）。
                # checker_found_settle 幂等（phase!=check 时直接返回），
                # 重复调用无害；它会随机选一台当结算方去点【结算】。
                try:
                    if self._checker_has_no_device(sch):
                        _np = sch.checker_found_settle(self.robot.id)
                        if _np == "settle":
                            self._emit_log(
                                "INFO",
                                "检查员无设备（调查员）→ 本机判定【结算】，"
                                "推进重开局阶段 check→settle")
                except Exception as _e:
                    logger.debug("[重开局] 推进 settle 失败：%s", _e)
            # **换三张界面 → 说明新一局已真正开始**（用户 12-24 实测 60 分钟
            #   卡换三张：结算被误退出后，游戏进了换三张，而调度器还停在
            #   `settle:check`，机器人只重复打「重开局流程：阶段=check」从不去点
            #   「换三张确定」。这里主动收尾残留结算流程并推进前置阶段。
            elif _sc == "exchange":
                try:
                    if sch.is_restart_mode():
                        # **强制解除结算保护**：真实画面已到换三张，残留结算
                        #   流程必须收尾（否则被 `_hu_settle_pending` 挡住 → 反复重入）
                        try:
                            sch._hu_settle_pending = False
                        except Exception:
                            pass
                        sch.finish_restart("检测到换三张界面，新一局已开始")
                except Exception as _e_ex0:
                    logger.debug("[重开局] 换三张收尾失败：%s", _e_ex0)
                try:
                    self._push_pre_phase("exchange")
                except Exception as _e_ex1:
                    logger.debug("[前置阶段] 推进 exchange 失败：%s", _e_ex1)
                self._emit_log(
                    "INFO",
                    "重开局检查：检测到换三张界面 → 结束残留结算流程，进入换三张阶段")

            elif _sc in ("ready", "ready_done"):
                # 已准备界面 → 上报已点继续游戏（本步已完成）
                try:
                    sch.report_screen(self.robot.id, "ready_done")
                except Exception:
                    pass
            elif (_sc == self.SCREEN_PLAYING
                  or self._looks_like_playing_now()):
                # 已是牌局中 → 结束重开局流程
            # **对局结束等待态 → 只上报界面，静默**（用户 12-24）：
            #   「所有玩家清空副露后，上报界面类型，然后静默，调查员汇总后按流程走」
            #   原来这里会 `finish_restart("非检查员发现界面已回到牌局")`，把结算流程
            #   直接掐断（实测 17:44:08 两台都「本机界面已是牌局中，结束重开局流程」，
            #   随后调查员「准备状态 0/2」「当前 0 个上报」）。
                if getattr(self, "_settle_waiting", False):
                    try:
                        sch.report_screen(self.robot.id, _sc or "playing")
                    except Exception:
                        pass
                    self._emit_log_throttled(
                        "INFO",
                        "对局已结束（等待调查员派结算流程）→ 仅上报界面 %s，本机静默"
                        % (_sc or "playing"),
                        key="settle_waiting_silent", interval=8.0)
                else:
                    self._emit_log("INFO", "重开局检查：本机界面已是牌局中，结束重开局流程")
                    try:
                        # **已点过【继续游戏】→ 先解除结算保护**（用户 12-29）
                        if getattr(self, "_continue_done", False):
                            sch._hu_settle_pending = False
                    except Exception:
                        pass
                    try:
                        sch.finish_restart("非检查员发现界面已回到牌局")
                    except Exception as e:
                        logger.debug("[重开局] 结束失败：%s", e)
                    self._continue_done = False
                    self._reset_fail()
                # 未检查到 → 上报 unknown（需回退）
                try:
                    sch.report_screen(self.robot.id, "unknown")
                except Exception:
                    pass
            return None

        # 胡牌到结算弹窗弹出之间有动画延迟，且 scrcpy 推流有 1~2 帧滞后，
        # 单次截图很容易拿到「牌桌/过渡帧」而误判成【结算】。
        # 因此这里做多次采样：先等弹窗出现，再看是哪一种。
        wait_s = float(getattr(self, "check_wait_settle", 12.0) or 0)
        gap = float(getattr(self, "check_sample_gap", 1.0) or 1.0)
        tries = max(1, int(wait_s / gap))
        # **Poco 模式**（用户 11-11）：读的是实时控件树，没有 scrcpy 推流
        # 帧延迟问题，不需要 12 次 / 12 秒的过渡采样。3 次、每次 0.5 秒足够
        # （胡牌 → 结算弹窗在 Poco 树里即刻可见）。
        if self._use_poco and self.poco_game is not None:
            waits = float(getattr(self, "poco_check_wait_settle", 1.5))
            gaps = float(getattr(self, "poco_check_sample_gap", 0.5))
            tries = max(1, int(waits / gaps))
            gap = gaps

        seen_settle_btn = False
        _poco_mode = bool(self._use_poco and self.poco_game is not None)
        for i in range(tries):
            if not _poco_mode:
                self._grab_snapshot(light=True)
                if not self._has_frame():
                    self._emit_log_throttled(
                        "WARN", "拿不到画面（模拟器未连接？），稍后重试检查结算界面",
                        key="no_frame_check", interval=10.0)
                    return None

            # 先「只探测不点击」看有没有【继续游戏】。
            # 必须 probe_only：否则该函数在找不到继续游戏时会退而点「结算」，
            # 既误点又会被当成"点到了继续游戏"。
            if self._try_continue_button(probe_only=True):
                self._emit_log("INFO", "检查员判定：小局结算 → 点「继续游戏」并通知其他机器人")
                self._try_continue_button()   # 确认后再真正点一次
                self._continue_done = True
                try:
                    sch.checker_found_continue(self.robot.id)
                except Exception as e:
                    logger.debug("通知继续游戏失败：%s", e)
                try:
                    sch.mark_continue_done(self.robot.id)
                except Exception:
                    pass
                return None

            # 再确认是否真的出现了【结算】按钮。
            # 结算按钮出现才说明确实是大局结算；两个都找不到 = 画面还在过渡。
            #
            # **Poco 模式**：直接用控件树判界面（用户 11-11），不走识图模板，
            # 也不做 12 次 / 12 秒的过渡采样轮询——Poco 读的是实时控件树，
            # 界面没到就是没到，轮询只是白等。
            if self._use_poco and self.poco_game is not None:
                try:
                    _scr = self.poco_game.detect_screen()
                except Exception:
                    _scr = "unknown"
                if _scr == self.SCREEN_SETTLE_JS:
                    seen_settle_btn = True
                    break
                if _scr == self.SCREEN_SETTLE_CONTINUE:
                    # 小局结算（有「继续游戏」）——上面 probe 已处理，
                    # 这里只做兜底，避免误判大局结算。
                    continue
                if _scr == self.SCREEN_BIGSETTLE_NOINVITE:
                    seen_settle_btn = True
                    break
            elif self._find_other_button("jiesuan"):
                seen_settle_btn = True
                break

            if i < tries - 1:
                # 用户反馈「点停止卡顿几秒」：本循环最多 sleep 12 秒，
                # 停止时线程卡在这里，_stop_requested 置位也要等满。
                # 每轮检查停止标记，提前退出，让线程尽快回到 run 循环顶。
                if getattr(self, "_stop_requested", False):
                    self._emit_log("INFO", "检测到停止请求，退出结算界面采样")
                    return None
                self._emit_log_throttled(
                    "INFO", "未检测到结算按钮，可能画面还在过渡，%.1f 秒后重查（%d/%d）"
                            % (gap, i + 1, tries),
                    key="check_transition", interval=3.0)
                time.sleep(gap)

        if seen_settle_btn:
            self._emit_log("INFO", "检查员判定：大局结算 → 点「结算」，再点「再来一局」，通知其他机器人点「同意」")
        else:
            # 等满仍没看到结算按钮：不做「结算」判定，避免把过渡帧当大局结算。
            # 退回继续游戏阶段，让全体按「继续游戏」再试一次（点不到会自动跳过）。
            self._emit_log("WARN", "等待结算按钮超时，按小局结算处理，通知全体尝试「继续游戏」")
            try:
                sch.checker_found_continue(self.robot.id)
            except Exception as e:
                logger.debug("通知继续游戏失败：%s", e)
            return None

        try:
            sch.checker_found_settle(self.robot.id)
        except Exception as e:
            logger.debug("通知结算流程失败：%s", e)
        return None


    def _check_pre_game_phases(self) -> bool:
        """按固定顺序检查开局前置阶段，命中则执行对应动作。

        顺序：准备 → 换三张 → 定缺

        Returns: True 表示已处理（调用方应结束本轮），False 表示不在前置阶段。
        """
        # **阶段状态检查 + 回退**（用户 11-17 流程图）：
        #   ① 各机器人检查状态；**连续 2 次都不匹配**（间隔 0.5~1 秒）
        #      → 上报"未检查到，需要回退"
        #   ② 调查员收到上报 → **统一回退**上一阶段
        try:
            _scr0 = ""
            if self._use_poco and self.poco_game is not None:
                try:
                    _scr0 = self.poco_game.detect_screen()
                except Exception:
                    _scr0 = ""
            # **只在真正处于前置阶段时才做"未检查到→回退"判定**
            # （用户 12-21）：`_check_pre_game_phases()` 现在被**无条件**调用
            # （前置阶段绝不触发抢轮次），若不守卫，牌局界面识别成 unknown 时
            # 会误报"未检查到"→ 误触发回退。
            try:
                _ph_now = str(
                    self.scheduler.pre_phase()) if self.scheduler else ""
            except Exception:
                _ph_now = ""
            # **已进入牌局 → 前置阶段必然已结束**（用户 12-23）：
            #   实测 playing 期间还在打「exchange 阶段连续 2 次未检查到 →
            #   上报检查员，需要回退」→ 回退把阶段打回 ready → 反复churn。
            #   这里：在牌局中就补记换三张完成（幂等），并且**不做回退判定**，
            #   让调查员把 exchange 收齐 → 前置阶段结束 → 正常出牌。
            _in_game = False
            try:
                _in_game = self._is_playing_now()
            except Exception:
                _in_game = False
            if _in_game:
                if _ph_now == "exchange":
                    try:
                        self.scheduler.mark_exchange_done(self.robot.id)
                        if hasattr(self.scheduler,
                                   "report_stage_action_done"):
                            self.scheduler.report_stage_action_done(
                                self.robot.id, "exchange")
                    except Exception as _e_ex:
                        logger.debug("[前置阶段] 牌局中补记换三张异常：%s", _e_ex)
                return False
            if _ph_now:
                self._report_phase_not_found(_scr0)
                self._maybe_rollback_pre_phase(_scr0)
        except Exception as e:
            logger.debug("[前置阶段] 回退检查异常：%s", e)
        # Poco 模式：用 Poco 控件判断 准备/已准备/换三张/定缺
        # （换三张、定缺路径由用户 11-11 提供：.../游戏/Rules/HuanSanZhang、
        #   .../游戏/Rules/DingQue；报听仍走识图模板）
        if self._use_poco and self.poco_game is not None:
            try:
                screen = self.poco_game.detect_screen()
                if screen == self.SCREEN_READY_DONE:
                    if not getattr(self, "_ready_done_flag", False):
                        self._emit_log("INFO", "前置阶段：检测到「已准备」（Poco），"
                                                "本机已完成准备，上报等待其他机器人")
                        self._report_ready_done()
                    else:
                        self._emit_log_throttled(
                            "INFO", "前置阶段：已准备，等待其他机器人",
                            key="wait_ready", interval=10.0)
                        # **前置阶段（准备/换三张/定缺）不能阻塞等通知**（用户 12-30 实测 12:24）：
                        #   定向问询时 `_notify_target` 指向别人 → `wait_for_check` 立刻返回 False
                        #   → 死循环且永远不再检查画面 → 错过「换三张确定」。改为直接返回，
                        #   下一步重新看界面（与其它前置分支一致）。
                        pass  # 不阻塞：下一步重新检测前置阶段
                    return True
                if screen == self.SCREEN_READY:
                    if getattr(self, "_ready_done_flag", False):
                        self._emit_log_throttled(
                            "INFO", "前置阶段：已准备，等待其他机器人",
                            key="wait_ready", interval=5.0)
                        # **前置阶段（准备/换三张/定缺）不能阻塞等通知**（用户 12-30 实测 12:24）：
                        #   定向问询时 `_notify_target` 指向别人 → `wait_for_check` 立刻返回 False
                        #   → 死循环且永远不再检查画面 → 错过「换三张确定」。改为直接返回，
                        #   下一步重新看界面（与其它前置分支一致）。
                        pass  # 不阻塞：下一步重新检测前置阶段
                        return True
                    # **先关 GPS 弹窗**（用户 11-12）：
                    # 再来一局/同意后所有玩家都会弹 GPS 授权框，
                    # 它会挡住「准备」按钮 → 必须先点 Close 才能点准备。
                    if self._pdk_close_gps():
                        self._emit_log("INFO", "已关闭 GPS 弹窗，继续点击「准备」")
                    elif self._gps_popup_present():
                        # 弹窗还在 → 先关掉，别点准备（会点到弹窗上）
                        self._emit_log_throttled(
                            "WARN", "GPS 弹窗仍存在，先关闭再准备",
                            key="gps_still_there2", interval=3.0)
                        return True
                    if self._click_other_button("zhunbei", "准备"):
                        self._ready_done_flag = True
                        try:
                            self.scheduler.mark_ready(self.robot.id)
                            self._ensure_ready_phase()
                            self.scheduler.mark_ready_done(self.robot.id)
                        except Exception:
                            pass
                        self._clear_melds("新的大局开始，清空副露")
                        try:
                            self.scheduler.clear_discards()
                        except Exception:
                            pass
                    return True
                # **换三张**（用户 11-11）：.../游戏/Rules/HuanSanZhang/Ok
                # 用户勾选了「换三张」规则时开局会先出这个界面；游戏已预选
                # 好三张牌，机器人只需点「确定」。原来 Poco 分支直接
                # `return False` 视为进入对局 → 永远不点确定，卡死在这一步
                # （实测 18:59 三台机器人都在「准备→游戏中」空转）。
                if screen == self.SCREEN_EXCHANGE:
                    if self._need_exchange():
                        # 节流（用户 11-16）：本机已换牌时会一直停在这个界面
                        # 等其他人，原来每秒刷一条日志（实测 15:14 刷了几十条）。
                        self._emit_log_throttled(
                            "INFO", "前置阶段：检测到【换三张】界面（Poco）",
                            key="exchange_phase", interval=8.0)
                        self._step_exchange()
                    return True
                # **定缺**（用户 11-11）：.../游戏/Rules/DingQue/Ding
                if screen == self.SCREEN_DINGQUE:
                    if False:  # 本项目无定缺
                        self._emit_log(
                            "INFO", "前置阶段：检测到【定缺】界面（Poco），选择打缺花色")
                        self._step_dingque()
                    return True
                # 非前置界面：Poco 未提供报听路径，视为进入对局
                return False
            except Exception as e:
                logger.debug("Poco 前置阶段失败：%s", e)
                return False

        try:
            shot = ""
            getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
            if callable(getter):
                shot = getter() or ""
            if not shot:
                return False
            rec = self._ensure_recognizer()
            if rec is None:
                return False

            # ①-a 「已准备」标记 → 本机已完成准备，等其他人
            #
            # 用户新增「已准备」模版（yizhunbei）：
            #   识别到 = 该玩家已完成准备，在等待其他玩家准备。
            # 此时**不该再去点准备按钮**（按钮已消失，点不到），
            # 应直接上报完成，等其他人。
            if self._match_ready_done(shot):
                if not getattr(self, "_ready_done_flag", False):
                    self._emit_log("INFO", "前置阶段：检测到「已准备」，"
                                            "本机已完成准备，上报等待其他机器人")
                    self._report_ready_done()
                else:
                    # 节流：不要每轮都刷"已准备，等待其他机器人"
                    self._emit_log_throttled(
                        "INFO", "前置阶段：已准备，等待其他机器人",
                        key="wait_ready", interval=10.0)
                    # **前置阶段（准备/换三张/定缺）不能阻塞等通知**（用户 12-30 实测 12:24）：
                    #   定向问询时 `_notify_target` 指向别人 → `wait_for_check` 立刻返回 False
                    #   → 死循环且永远不再检查画面 → 错过「换三张确定」。改为直接返回，
                    #   下一步重新看界面（与其它前置分支一致）。
                    pass  # 不阻塞：下一步重新检测前置阶段
                return True

            # ①-b 准备界面（有准备按钮）→ 点它
            #    与其他阶段同理：所有人都点了准备才算完成
            if rec.match_other_template(shot, "zhunbei", threshold=0.7):
                if getattr(self, "_ready_done_flag", False):
                    # 自己已点过准备，等其他人
                    self._emit_log_throttled(
                        "INFO", "前置阶段：已准备，等待其他机器人",
                        key="wait_ready", interval=5.0)
                    # **前置阶段（准备/换三张/定缺）不能阻塞等通知**（用户 12-30 实测 12:24）：
                    #   定向问询时 `_notify_target` 指向别人 → `wait_for_check` 立刻返回 False
                    #   → 死循环且永远不再检查画面 → 错过「换三张确定」。改为直接返回，
                    #   下一步重新看界面（与其它前置分支一致）。
                    pass  # 不阻塞：下一步重新检测前置阶段
                    return True
                if self._click_other_button("zhunbei", "准备",
                                            region_rect=self._ready_area()):
                    self._ready_done_flag = True
                    all_done = False
                    try:
                        # **全局准备状态**：点了「准备」→ 本机已准备
                        self.scheduler.mark_ready(self.robot.id)
                        self._ensure_ready_phase()
                        all_done = self.scheduler.mark_ready_done(self.robot.id)
                    except Exception:
                        all_done = True
                    if all_done:
                        self._clear_melds("新的大局开始，清空副露")
                        try:
                            self.scheduler.clear_discards()
                        except Exception:
                            pass
                        self._emit_log("INFO", "前置阶段：全部机器人已准备，进入下一阶段")
                    else:
                        left = 0
                        try:
                            left = self.scheduler.pre_phase_pending()
                        except Exception:
                            pass
                        self._emit_log("INFO", "前置阶段：已准备，等待其他机器人（还差 %d 个）" % left)
                    return True
                return False

            # ② 换三张（仅勾选该规则时）
            #    同样要全员完成才进入定缺
            if self._need_exchange() and self._looks_like_exchange(shot):
                if getattr(self, "_exchange_done_flag", False):
                    # **看到【已换牌】就算完成**（用户 12-24 规范）：
                    #   `_exchange_done_flag` 由项目 handler 在「确定按钮消失 = 已换牌」时置真，
                    #   原来只等进入牌局才上报，这里补一次上报（幂等），不必等到发牌。
                    try:
                        if hasattr(self.scheduler, "report_stage_action_done"):
                            self.scheduler.report_stage_action_done(
                                self.robot.id, "exchange")
                    except Exception:
                        pass
                    self._emit_log_throttled(
                        "INFO", "前置阶段：已换三张，等待其他机器人",
                        key="wait_exchange", interval=5.0)
                    # **前置阶段（准备/换三张/定缺）不能阻塞等通知**（用户 12-30 实测 12:24）：
                    #   定向问询时 `_notify_target` 指向别人 → `wait_for_check` 立刻返回 False
                    #   → 死循环且永远不再检查画面 → 错过「换三张确定」。改为直接返回，
                    #   下一步重新看界面（与其它前置分支一致）。
                    pass  # 不阻塞：下一步重新检测前置阶段
                    return True
                self._emit_log("INFO", "前置阶段：换三张界面")
                self._step_exchange()
                return True

            # ③ 定缺（仅 3/4 人局）
            if False and self._looks_like_dingque(shot):  # 本项目无定缺
                self._emit_log_throttled("INFO", "前置阶段：定缺界面",
                                         key="dingque_ui", interval=3.0)
                self._step_dingque()
                return True

            return False
        except Exception as ex:
            logger.debug("[前置阶段] 检查异常：%s", ex)
            return False


    def _handle_baoting_check_transition(self, root: Optional[dict]) -> bool:
        """报听检查过渡态处理（用户 12-07）。

        换三张全部完成后进入过渡态（scheduler._baoting_check_pending=True），
        期间所有机器人不发 "step 开始"。本方法做两件事：
          ① 上报我的身份（收齐用于设顺序）
          ② 庄家本机：等 0.25s 后检查自己有无「请出牌」→ 广播报听结果
        Returns: True=仍在过渡态（本轮跳过，不发 step 开始）。
        """
        sch = getattr(self, "scheduler", None)
        if sch is None or not getattr(sch, "_baoting_check_pending", False):
            self._bt_transition_since = 0.0
            return False
        if not (self._use_poco and self.poco_game is not None):
            return False
        _role = ""
        try:
            # **只在牌局类界面才判庄家身份**（用户 12-21 实测误判）：
            #   换三张/准备界面是**覆盖层**，牌桌的
            #   `Heads/下方/GameStates/States/Zhuang` 仍会命中，
            #   于是闲家被误判成 dealer → 它抢先上报"庄家无请出牌"
            #   → 真庄家（`_baoting_has` 已非 None）不再检测 →
            #   报听检查由错的一方发起，整局卡死。
            #   实测日志：`[机器人1][庄对] 报听检查：庄家无「请出牌」→ …`
            #   —— 明明是闲家，却走了庄家分支。
            _sc_now = ""
            try:
                _sc_now = self.poco_game.detect_screen(root)
            except Exception:
                _sc_now = ""
            # **换三张覆盖层淡出期间也要能判身份**（用户 12-23 实测卡死）：
            #   换三张点完确定的瞬间界面仍是「换三张」，按上面的守卫
            #   `_role` 恒为空 → **庄家永远不上报** → `_baoting_check_pending`
            #   永远为 True → 门控1 全场卡死（实测 11:05:25 起持续 20+ 分钟）。
            #   覆盖层一般 1 秒内消失，所以「过渡态已超过 3 秒」就允许判身份。
            _bt_age = 0.0
            try:
                _bt_age = time.time() - float(
                    getattr(sch, "_baoting_check_ts", 0.0) or 0.0)
            except Exception:
                _bt_age = 0.0
            if (_sc_now in ("playing", "settle_continue", "settle_jiesuan",
                            "bigsettle_invite", "bigsettle_noinvite")
                    or _bt_age > 3.0):
                _role = self.poco_game.mj_banker_side(root) or ""
        except Exception as _e:
            logger.debug("[报听检查] 判身份异常：%s", _e)
        # ① 上报身份（收齐用于设顺序）
        if _role:
            try:
                sch.report_mj_role(self.robot.id, _role)
            except Exception:
                pass
        # **庄家每轮补记自己的 id**（用户 12-21）：`report_baoting_result()`
        # 只在第一次（`_baoting_has is None`）被调用，若庄家早已上报过，
        # 闲家集合仍算不出来 → 过渡态卡死（实测「闲家上报 (1,1) 但
        # pending 一直 True」）。这里幂等补记，不改变任何判定。
        if _role == "dealer":
            try:
                sch.note_baoting_dealer(self.robot.id)
            except Exception:
                pass
        _has = getattr(sch, "_baoting_has", None)

        # ② **庄家：检测有无「请出牌」并上报**（用户 12-21 规则①②）
        #    庄家有请出牌 → 本局无闲家可报听 → 不进入报听检查，庄家直接出牌
        #    庄家无请出牌 → 本局有闲家可报听 → 上报"进入报听检查"
        if _role == "dealer" and _has is None:
            time.sleep(0.25)   # 等换三张后动画稳定（用户指定 0.25s）
            _has_discard = False
            try:
                _root2 = self.poco_game._dump()
                _has_discard = bool(_root2) and self.poco_game.is_turn_prompt(_root2)
            except Exception:
                _has_discard = False
            try:
                sch.report_baoting_result(has_baoting=not _has_discard,
                                          dealer_id=self.robot.id)
            except Exception as _e_rep:
                logger.debug("[报听检查] 庄家上报异常：%s", _e_rep)
            self._emit_log(
                "INFO", "报听检查：庄家%s「请出牌」→ %s"
                % ("有" if _has_discard else "无",
                   "本局无闲家可报听，庄家出牌"
                   if _has_discard else "本局进入报听检查，通知闲家上报"))
            return bool(getattr(sch, "_baoting_check_pending", False))

        # ③ **闲家：上报 (是否有报听按钮, 是否已点击)**（用户 12-21 规则③）
        #    无报听玩家只有 (0,0)；有报听玩家必须 (1,1)；
        #    有按钮但没点 (1,0) → 先点再报，点完仍失败则上报 (1,0) 等催促。
        if _role and _role != "dealer" and _has:
            # **has_btn 要看"本局是否出现过报听按钮"，不能只看当前画面**
            # （用户 12-21 实测日志自相矛盾「有按钮=0，已点击=1」）：
            #   报听按钮**点完就消失**，`_baoting_button_present()` 自然返回
            #   False，但 `_baoting=True` → 上报成 (0,1) 这个非法状态，
            #   按规则既不等于 (0,0) 也不等于 (1,1)，导致判定卡住。
            #   一旦点过报听（_baoting=True）就说明本机属于"有报听"玩家。
            _present = False
            try:
                _present = self._baoting_button_present()
            except Exception:
                _present = False
            if _present:
                self._baoting_btn_seen = True
            _clicked = bool(getattr(self, "_baoting", False))
            if _clicked:
                self._baoting_btn_seen = True
            _has_btn = bool(getattr(self, "_baoting_btn_seen", False))
            if _has_btn and not _clicked:
                try:
                    self._try_baoting()
                except Exception as _e_tb:
                    logger.debug("[报听检查] 闲家点报听异常：%s", _e_tb)
                _clicked = bool(getattr(self, "_baoting", False))
            try:
                sch.report_baoting_state(self.robot.id, _has_btn, _clicked)
            except Exception as _e_st:
                logger.debug("[报听检查] 闲家上报异常：%s", _e_st)
            self._emit_log_throttled(
                "INFO",
                "报听检查：闲家上报（有报听=%d，已点击=%d）"
                % (1 if _has_btn else 0, 1 if _clicked else 0),
                key="baoting_xj_report", interval=3.0)
            return bool(getattr(sch, "_baoting_check_pending", False))

        # 身份未判定出 / 庄家结果未到 → 过渡态继续等（下一轮再判）
        return True


    def _report_ready(self, reason: str = "") -> None:
        """**上报「准备阶段-已准备」**（用户 12-21 统一入口）。

        两种"已准备"必须走同一条上报路径，否则调查员的
        `stage_all_done("ready")` 永远凑不齐：
          ① 小局结算界面点【继续游戏】  → reason="点【继续游戏】"
          ② 再来一局后点【准备】        → reason="点【准备】"
          ③ 界面本来已是「已准备」      → reason="界面已是已准备"

        只在**准备阶段**有效（`in_ready_phase()`）；换三张开始后
        不再判断准备状态（用户 12-21）。
        """
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return
        try:
            if not sch.in_ready_phase():
                return          # 非准备阶段 → 不统计、不上报
        except Exception:
            return
        # **点完必须看到【已准备】才算完成**（用户 12-24 规范）：
        #   「玩家需要点击准备（会显示【已准备】）才算完成阶段」。
        #   只对"本机刚点过按钮"的路径做确认；界面本来就是已准备
        #   （reason=界面已是已准备）或门控补报的路径不拦，避免把上报又吞掉。
        _need_cfm = ("点【准备】" in reason) or ("点【继续游戏】" in reason)
        if _need_cfm and not self._confirm_ready_ui():
            self._emit_log_throttled(
                "WARN",
                "点击后 8 秒仍未显示【已准备】，本步不上报（%s）" % (reason or "-"),
                key="ready_ui_unconfirmed", interval=10.0)
            return
        try:
            sch.mark_ready(self.robot.id)
        except Exception as _e_mk:
            logger.debug("[准备阶段] mark_ready 异常：%s", _e_mk)
        try:
            if hasattr(sch, "report_stage_action_done"):
                sch.report_stage_action_done(self.robot.id, "ready")
        except Exception as _e_rs:
            logger.debug("[准备阶段] 阶段上报异常：%s", _e_rs)
        self._emit_log_throttled(
            "INFO",
            "准备阶段-已准备（%s），已上报调查员，等待通知进入换三张阶段"
            % (reason or "本机已准备"),
            key="ready_reported", interval=8.0)


    def _act_by_screen(self, screen: str) -> Optional[Decision]:
        """根据界面状态执行对应动作。"""
        try:
            # 准备界面（**已准备**）→ 本机已完成，上报，不点任何按钮
            #
            # 用户规则（13:2x）："未点 - 点击「准备」按钮，已点 - 上报通知"。
            # 「已准备」模版（yizhunbei）就是"已点"的明确信号。
            if screen == self.SCREEN_READY_DONE:
                # 只在**首次**上报，之后节流等待（用户 17:43：不要每轮重复）
                if not getattr(self, "_ready_done_flag", False):
                    self._emit_log(
                        "INFO", "兜底：检测到「已准备」标记，本机已完成准备，"
                                "上报并等待其他玩家")
                    self._report_ready_done()
                else:
                    self._emit_log_throttled(
                        "INFO", "兜底：已准备，等待其他玩家",
                        key="ready_fallback_wait", interval=10.0)
                return None

            # 准备界面（有准备按钮）→ 点准备
            if screen == self.SCREEN_READY:
                if self._click_other_button("zhunbei", "准备",
                                            region_rect=self._ready_area()):
                    self._emit_log("INFO", "兜底：检测到准备界面，已点「准备」")
                    try:
                        if self.scheduler.mark_ready_done(self.robot.id):
                            self._clear_melds("新的大局开始，清空副露")
                            try:
                                self.scheduler.clear_discards()
                            except Exception:
                                pass
                    except Exception:
                        pass
                return None

            # 小局结算（继续游戏）→ 点继续游戏
            if screen == self.SCREEN_SETTLE_CONTINUE:
                if self._try_continue_button():
                    self._emit_log("INFO", "兜底：检测到继续游戏，已点击")
                    self._finish_continue()
                return None

            # 小局结算（结算）/ 大局结算 → 交给重开局流程
            #
            # **修复（实测 16:44 死循环）**：
            #   原来这里只在"不在重开局模式"时才 begin_restart，
            #   已经处于重开局模式时就什么都不做 → 无限循环空转。
            #   日志表现为「同意」反复找不到 → 兜底 → 只有日志、没有操作。
            #
            # 现在改成：**按当前阶段直接执行该阶段的动作**，
            # 界面上有什么按钮就点什么，而不是干等状态机推进。
            if screen in (self.SCREEN_SETTLE_JS,
                          self.SCREEN_BIGSETTLE_INVITE,
                          self.SCREEN_BIGSETTLE_NOINVITE):
                self._emit_log(
                    "INFO", "兜底：检测到结算界面 → 上报调查员确认阶段")
                # 阶段判定权归调查员（用户 12-03 bug2）
                try:
                    if not self.scheduler.is_restart_mode():
                        self._report_settle_fact()
                except Exception:
                    pass
                # **多设备视角**：本机没有可点按钮时，
                # 去看别的设备是不是有「邀请/同意」等着点。
                if not self._fallback_settle_action(screen):
                    self._handle_waiting_via_all_devices()
                return None

            # 准备界面（**无**准备按钮）→ 本机已准备好，在等别人。
            #
            # **不是"无需操作"**：结算/准备是多机器人协同流程，
            # 真正卡住的可能是**别的设备**上弹出的「邀请/同意」没人点。
            # 实测 09:22 / 09:36 都是这个情况：
            #   本机显示「准备界面（无准备按钮，待其他玩家加入）」，
            #   于是反复兜底 → 反复"无需操作" → 无限空转。
            #
            # 所以这里去检查**所有设备**，看谁那边有可点的按钮。
            if screen == self.SCREEN_WAITING:
                # 「无准备按钮」= **本机**这一步已完成（已点过）。
                # 按钮是各自的，不能因为别人点了就跳过自己的；
                # 但本机确实没有按钮时，按用户规则**上报完成**。
                try:
                    sch = self.scheduler
                    if (sch is not None and sch.is_restart_mode()
                            and sch.restart_phase() in ("", "continue")):
                        # 连续多次确认，避免弹窗未渲染就误报完成
                        if self._confirm_no_button_already_done():
                            self._emit_log(
                                "INFO", "本机无「继续游戏」按钮（多次确认已点过），"
                                        "上报本步完成")
                            self._finish_continue()
                            return None
                except Exception:
                    pass
                self._emit_log(
                    "INFO", "兜底：准备界面（无准备按钮），检查所有设备是否有邀请/同意")
                self._handle_waiting_via_all_devices()
                return None

            # 换三张界面 → 选三张同花色牌交换
            if screen == self.SCREEN_EXCHANGE:
                return self._step_exchange()

            # 定缺界面 → 选择并点击要打缺的花色
            if screen == self.SCREEN_DINGQUE:
                return self._step_dingque()

            # 游戏中 → 结束重开局流程，恢复正常问询。
            #
            # **必须显式结束重开局**（实测死循环）：
            #   机器人1 卡在 continue 阶段，界面其实已经是牌局中，
            #   兜底判定后只 return None，重开局模式仍然开着，
            #   下一轮又进 _step_restart → continue → 又失败 → 又兜底，
            #   10:48:20 ~ 10:48:56 空转了 36 秒、十几轮。
            if screen == self.SCREEN_PLAYING:
                self._emit_log(
                    "INFO",
                    "兜底：当前已在牌局中，结束重开局流程，恢复正常出牌问询")
                try:
                    self.scheduler.finish_restart("界面已回到牌局中")
                except Exception as ex:
                    logger.debug("[兜底] 结束重开局失败：%s", ex)
                # 顺带清掉继续游戏相关的残留状态
                self._continue_done = False
                self._reset_fail()
                return None

            # 等待其他玩家 / 大厅 / 未识别 → 不动作
            self._emit_log("INFO", "兜底：当前界面无需操作（%s）"
                           % self.SCREEN_NAMES.get(screen, screen))
            return None
        except Exception as ex:
            logger.debug("[兜底] 执行动作异常：%s", ex)
            return None


    def _step_inner(self) -> Optional[Decision]:
        """单步：识别 → 决策 → 执行。"""
        # **执行路径的日志**（用户 12-10）：与探测路径区分——
        # 这里是**抢到轮次、真的要动手**了。
        # **措辞按用户 12-21 规范**：「step 开始」只代表**问询到该机器人**
        # （收到问询通知），不代表一定轮到你出牌。
        self._emit_log("INFO", "step 开始（问询开始）")
        self._button_handled = False
        # 步骤级 dump 缓存已撤销（用户 12-04）：曾因作用域未结束导致
        # 跨 step 复用陈旧控件树 → 请出牌/碰检测不到。现在每次 dump 取新树。
        # **兜底保障**（用户 11-17）：任何流程之外，
        # 只要界面实际有结算类按钮就点，避免"流程误判退出 → 没人再叫它点"。
        try:
            if self._poco_settlement_guard():
                return None
        except Exception:
            pass
        # **跑得快（扑克）走独立流程**（用户 11-12）：
        # 与麻将完全不同——没有胡牌/副露/定缺，出牌是"提牌 + 点【出牌】"。
        # 必须在麻将识别之前分流，否则会去找手牌/副露而误判。
        if self._is_card_game():
            try:
                return self._pdk_step()
            except Exception as _e:
                logger.debug("[跑得快] 流程异常：%s", _e)
                return None
        snapshot = self._grab_snapshot()
        if snapshot is None:
            self._error_streak += 1
            if not self._has_frame():
                # 区分"识别失败"和"根本没有画面"：后者多半是模拟器没连接
                msg = "拿不到画面（模拟器未连接？）连续 %d 次" % self._error_streak
            else:
                msg = "未识别到牌局快照 (连续失败 %d)" % self._error_streak
            self._emit_log("WARN", msg)
            if self._error_streak >= self.max_error_streak:
                self.pause(msg)
                if _HAS_QT:
                    self.alert_signal.emit("recognition_fail", msg)
            return None
        self._error_streak = 0

        # **报听（报叫）——本小局还没报听就点掉**（用户 12-16 修复）
        #
        # 12-10 取消 `_step_probe` 后，点「报叫」的逻辑**只留在那个死方法里**
        # （`_step_probe` 生产代码中从未被调用），而真实流程 `_step_inner`
        # 只处理"已报听则不主动出牌"，**从不点报叫**。
        # → 实测 12:55/13:20 两台卡在「等待玩家报听中 / 报叫」界面，
        #   5.5 分钟刷 11.5 万条「暂未轮到我出牌」，只能等游戏超时
        #   「无人报听，进入对局」，白白丢掉听牌报听的机会。
        # **只在"报听阶段"才尝试报听**（用户 12-21）：
        #   报听是**开局阶段**（换三张之后、进入对局之前）闲家决定要不要报听；
        #   一旦进入 playing（对局中）就不该再每步去找报听按钮 ——
        #   实测 playing 阶段每步都在打
        #   「报听检查：need=True baoting_flag=False 报叫按钮=None」
        #   「报听检查：handler.try_baoting 返回 False」，
        #   纯属噪声（而且会白白多 dump 一次）。
        if (self._need_baoting() and not getattr(self, "_baoting", False)
                and self._in_baoting_phase()):
            try:
                if self._try_baoting():
                    self._turn_prompt_fail_count = 0
                    try:
                        self._release_turn(acted=True)
                        self.scheduler.notify_check()
                    except Exception:
                        pass
                    return None
            except Exception as _e:
                logger.debug("[报听] 点击异常：%s", _e)

        # 报听状态（荣昌麻将系列）：不主动出牌，由游戏自动出牌。
        #
        # **必须先查操作区的杠/胡**（用户 12-21 实测死锁）：
        #   原注释写"操作区的杠/胡由 _try_action_button 负责，不在此处"，
        #   但实际 `_step_inner` 这里**直接 return None**，而真正查杠/胡的
        #   `step_baoting` 只被死方法 `_step_probe` 调用 ——
        #   于是报听后屏幕上的【胡】【过】按钮**永远没人点**，
        #   倒计时归零 → 牌局死锁（实测 16:10–16:13 荣昌麻将 2 房
        #   第4/10局：机器人2 屏幕明明有【胡】(1507,669)，日志却每 5 秒
        #   只打"不主动出牌"，机器人1 一直"暂未轮到我出牌"）。
        if self._baoting_skip_discard():
            try:
                if self._try_action_button_with_retry():
                    self._turn_prompt_fail_count = 0
                    self._mark_activity()
                    self._emit_log(
                        "INFO", "报听：检测到操作并已执行，本轮结束")
                    return None
            except Exception as _e_bt:
                logger.debug("[报听] 操作检查异常：%s", _e_bt)
            self._emit_log_throttled(
                "INFO", "报听状态：不主动出牌（游戏自动出牌，仅检查杠/胡）",
                key="baoting_skip_inner", interval=5.0)
            return None

        # 碰/杠之后：必须先在新截的帧上看到「请出牌」才允许出牌
        if not self._wait_meld_turn():
            return None

        return self._decide_and_execute(snapshot)


    def _step_probe(self) -> Optional[Decision]:
        """首轮探测：先查操作区按钮，再查「请出牌」。

        顺序说明：碰/杠/胡 按钮出现时通常还没轮到出牌，
        所以先查操作区能更早响应这类操作。

        探测阶段用低频截图（默认 2 秒一次）：不是我的回合时没必要
        每 800ms 截一次全屏，频繁编码会占满 CPU 导致模拟器掉帧。
        """
        self._button_handled = False
        # 先做探测节流判断，**再**打印 "step 开始"。
        # 顺序反了会导致日志里连续出现多条 "step 开始" 却没有任何实际动作
        # （run 循环 800ms 一轮，而探测间隔是 2 秒，中间那几次都是空转）。
        if not self._probe_interval_ok():
            return None
        # 轻量取图：只截图，不做牌面匹配（探测阶段不需要认牌，省 CPU）
        #
        # **Poco 模式不依赖截图帧**（用户 11-12）：Poco 用控件树判断，
        # `_has_frame()` 依赖 scrcpy 截图，Poco 模式下可能恒为 False
        # → 每轮都在下面"让出轮次"，导致轮到谁也不探测、永远出不了牌。
        _poco_ok = bool(self._use_poco and self.poco_game is not None)
        if not _poco_ok:
            self._grab_snapshot(light=True)

        # **单步 dump 优化**（用户 12-07）：Poco 分支入口只 dump 一次控件树，
        # 后续探测环节（操作按钮/请出牌/手牌识别）复用这棵 root，省重复
        # 网络往返（每次 ~0.12s）。点击会改树，但点击后本轮即结束不往下走，
        # 所以复用只发生在"未点击"的同一次探测内，不会污染。不跨 step 缓存。
        _probe_root = None
        if _poco_ok:
            try:
                _probe_root = self.poco_game._dump()
            except Exception:
                _probe_root = None

        # 拿不到画面 = 绑定的模拟器没连接 / 截图不可用。
        # 以前这里直接往下走，导致没连模拟器的机器人每 2 秒抢一次轮次、
        # 刷一条"未检测到操作按钮"，把真正在跑的那个机器人拖慢（实测复现）。
        if not _poco_ok and not self._has_frame():
            self._emit_log_throttled(
                "WARN",
                "拿不到画面（模拟器未连接？），本轮让出轮次",
                key="no_frame", interval=15.0)
            try:
                self._release_turn(acted=False)
                if self.scheduler is not None:
                    self.scheduler.notify_check()
            except Exception:
                pass
            return None

        # **报听检查过渡态**（用户 12-07）：换三张完成后等庄家检测请出牌，
        # 期间所有机器人不发 "step 开始"，直到顺序设好。处理完本轮直接跳过。
        if getattr(self.scheduler, "_baoting_check_pending", False):
            self._handle_baoting_check_transition(_probe_root)
            try:
                self._release_turn(acted=False)
                if self.scheduler is not None:
                    self.scheduler.notify_check()
            except Exception:
                pass
            return None

        # **探测路径的日志**（用户 12-10）：与执行路径（_step_inner 的
        # "step 开始"）区分开——这里只是**探测首出牌者**，
        # 探测失败就是什么都没干，不该显示成"step 开始"。
        self._emit_log("INFO", "探测首出牌者（等轮到我出手）")
        snapshot = None
        self._error_streak = 0

        # **上报本机界面判定**（用户 12-01）：调查员没有设备，
        # 它的"视野"来自各机器人的上报 → 这里每轮都判一次并上报
        # （调查员据此汇总广播全局状态）。
        try:
            _sch_r = getattr(self, "scheduler", None)
            if _sch_r is not None and _sch_r.checker_only():
                _scr = self._detect_screen_now()
                if _scr and _scr != self.SCREEN_UNKNOWN:
                    _sch_r.report_screen(self.robot.id, _scr)
        except Exception:
            pass

        # **补报麻将身份**（用户 12-07）：触发点（换三张后/报叫后/定缺后）只被
        # "某个机器人"调用，覆盖不了所有机器人（如既非最后换三张、也非点报听的
        # 那个），导致身份收集不齐 → report_mj_role 等不齐 → 顺序从没设置。
        # 这里每局补报一次：进入对局阶段后，能看到庄家标记就上报自己身份。
        # 报听检测沿用：谁看到 BaoJiao2 就标 baoting，收齐后按有无报听选顺序。
        if (not getattr(self, "_mj_role_reported", False)
                and self._use_poco and self.poco_game is not None):
            try:
                self._mj_setup_play_order("探测补报")
                _sch_m = getattr(self, "scheduler", None)
                if (_sch_m is not None
                        and self.robot.id in getattr(_sch_m, "_mj_roles", {})):
                    self._mj_role_reported = True
                    self._emit_log(
                        "INFO", "已上报麻将身份（探测补报，身份=%s）"
                        % _sch_m._mj_roles.get(self.robot.id, "?"))
            except Exception as _e:
                logger.debug("[麻将顺序] 补报异常：%s", _e)

        # ⓪ 开局前置阶段检查（仅血战 3/4 人这类需要定缺/换三张的项目）。
        #    顺序（用户确认）：准备 → 换三张 → 定缺 → 胡/杠 → 请出牌。
        #    这里只处理前三个阶段，因为它们的界面特征与出牌阶段完全不同，
        #    必须在查操作按钮和「请出牌」之前拦住，否则会被当成"未检测到"。
        if self._has_pre_game_phase():
            handled = self._check_pre_game_phases()
            if handled:
                return None

        # ⓪.5 报听（荣昌麻将系列专属）
        #   a) 尚未报听：操作区有「报听(报叫)」按钮就点掉，然后继续正常流程
        #   b) 已报听：进入专门的回合处理
        #        —— 先查操作（杠/胡），没有就通知下家；
        #           有就执行，执行后再查一次，直到没有操作为止；
        #           全程不主动出牌（报听后游戏自动出牌）。
        # **诊断**（用户 12-16）：报听阶段卡死但零条报听日志，
        # 说明 _need_baoting() 为假。这里打印判定链定位原因。
        try:
            _nb = self._need_baoting()
            if not _nb:
                _rf = "?"
                try:
                    from robot.projects import (
                        get_handler as _gh2,
                        handler_implements as _hi2,
                        HandlerContext as _HCx2,
                    )
                    _h2 = _gh2(getattr(self.kb, "id", "") or "")
                    _rf = ("impl=%s val=%r"
                           % (_hi2(_h2, "rule_flag"),
                              _h2.rule_flag(_HCx2(self), "baoting")))
                except Exception as _e2:
                    _rf = "异常 %s" % _e2
                _rules = {}
                try:
                    _rules = self._effective_rules() or {}
                except Exception:
                    _rules = {}
                self._emit_log_throttled(
                    "WARN",
                    "报听未启用：need_baoting=False kb.id=%r %s "
                    "effective_rules.baoting=%r 规则键数=%d"
                    % (getattr(self.kb, "id", None), _rf,
                       _rules.get("baoting"), len(_rules)),
                    key="baoting_need_diag", interval=10.0)
        except Exception:
            pass

        if self._need_baoting():
            if not getattr(self, "_baoting", False):
                if self._try_baoting():
                    # 刚点了报听就结束本轮：报听是独立动作，
                    # 以前这里接着调 _try_action_button()，然后下面 ① 又调一次，
                    # 导致同一个「胡」按钮被连点两次（实测 19:10:47 两条）。
                    self._turn_prompt_fail_count = 0
                    try:
                        self._release_turn(acted=True)
                        self.scheduler.notify_check()
                    except Exception:
                        pass
                    return None
            else:
                return self._step_baoting()

        # ① 先查操作区：有没有 碰/杠/胡 按钮
        if self._try_action_button_with_retry(root=_probe_root):
            self._button_handled = True   # 本轮已处理按钮，避免后面重复查
            self._turn_prompt_fail_count = 0
            return None

        # ② 再查「请出牌」
        if not self._detect_turn_prompt_only(root=_probe_root):
            # 检测不到「请出牌」和操作按钮 →
            # **交检查员判断当前状态**（用户 15:54：取消 5 次检查）。
            #
            # 用户 16:23 补充："同一个玩家在无碰杠胡情况下，
            # **连续2次问询失败**，再派调查员来"。
            # 用户 16:56 明确计数模型：
            #   **全局轮次** —— 1轮 = 所有机器人都问询1次；
            #   同一轮内失败次数不变，下一轮才 +1；
            #   连续 2 轮 → 派检查员。
            # 这里用 scheduler 的全局轮次（不是每台各自计）。
            #
            # **准备界面不算问询失败**（用户 17:43）：
            #   准备界面本来就没有「请出牌」（那要轮到本家出牌才有），
            #   检测不到是正常等待，不该反复派检查员。
            try:
                _screen_now = self._detect_screen_now()
            except Exception:
                _screen_now = self.SCREEN_UNKNOWN
            if _screen_now in (self.SCREEN_READY_DONE, self.SCREEN_WAITING,
                              self.SCREEN_READY):
                try:
                    if self.scheduler is not None:
                        self.scheduler.note_ask_success(self.robot.id)
                except Exception:
                    pass
                self._emit_log_throttled(
                    "INFO", "准备界面无「请出牌」属正常等待，继续等待其他玩家",
                    key="ready_wait", interval=8.0)
                try:
                    self._release_turn(acted=False)
                    self._notify_siblings()
                except Exception:
                    pass
                return None

            # **一圈判定**（用户 12-01）：本圈（除出牌者外）还没
            # 全部问询过 → **先不请调查员**，让出轮次继续等。
            # 一圈转完了还没人检测到 → 才请调查员判定。
            try:
                _sch0 = self.scheduler
                if _sch0 is not None:
                    # **广播结算优先**（bug 修复 12-01）：调查员已广播
                    # "结算中" → **不再等一圈**，直接走结算流程。
                    # 否则一圈永远转不完（牌堆摸完/有人胡牌后没人
                    # 会再检测到「请出牌」）→ 全场卡死在问询阶段
                    # （实测 11:51 荣昌麻将牌堆摸完循环卡死）。
                    _ph_bc = self._global_phase()
                    if _ph_bc == getattr(_sch0, "PHASE_SETTLE", ""):
                        self._emit_log_throttled(
                            "INFO",
                            "调查员已广播「结算中」→ 暂停问询，按结算流程走",
                            key="settle_broadcast_skip", interval=8.0)
                        _sch0.note_ask_turn(self.robot.id)
                        return self._ask_checker_to_judge()
                    _last = _sch0.last_player()
                    _sch0.note_ask_turn(self.robot.id)
                    if not _sch0.ask_circle_complete(excluder=_last):
                        self._emit_log_throttled(
                            "INFO",
                            "未检测到操作按钮或「请出牌」，本圈尚未问询完"
                            "（等其余机器人问询后再判定）",
                            key="ask_circle_wait", interval=6.0)
                        try:
                            self._release_turn(acted=False)
                            self._notify_siblings()
                        except Exception:
                            pass
                        return None
            except Exception:
                pass

            try:
                _fails = self.scheduler.note_ask_fail(self.robot.id) \
                    if self.scheduler is not None else 1
            except Exception:
                _fails = 1
            if _fails >= 2:
                self._emit_log(
                    "INFO", "已连续 %d 轮问询未检测到操作按钮或「请出牌」，"
                            "且本圈已问询完，请检查员判断当前状态" % _fails)
            return self._ask_checker_to_judge()

        # ③ 检测到「请出牌」→ 必须补一次**完整识别**才能拿到手牌。
        #    上面用的是 light=True（只截图不识别），snapshot 还是 None；
        #    早期代码在这里直接 len(snapshot.hand) 会抛 AttributeError，
        #    又被 step() 的 except 静默吞掉 —— 表现为日志里连续两条
        #    "step 开始" 却什么都没发生，探测分支的出牌路径等于从未生效。
        # 「请出牌」检测到，重置多界面检查计数
        self._turn_prompt_fail_count = 0
        self._screen_check_loop = 0
        self._screen_check_attempts = 0
        self._screen_check_phase = 0
        snapshot = self._grab_snapshot(root=_probe_root)
        if snapshot is None:
            self._emit_log("WARN", "检测到「请出牌」但手牌识别失败，本轮跳过")
            return None

        # 碰/杠之后必须先看到「请出牌」才出牌。
        # 注意这条路径**不经过 _step_inner()**，所以要在这里单独拦一次，
        # 否则碰/杠标记会一直残留，20 秒后误报"仍未出现请出牌"（实测出现过）。
        if not self._wait_meld_turn():
            return None

        # 手牌必须是期望张数才轮到出牌：
        # 无副露 14 张（13+摸牌），碰/暗杠 -3、明杠 -2、补杠 0
        # Poco 模式：hand=13 原 + drawn=1（摸牌），须用 hand_with_drawn() 计入；
        # 识图模式：recognizer 的 hand 已含摸牌（drawn 只是末张标记），
        #           直接用 len(hand)，否则 hand_with_drawn 会双算成 15 张。
        try:
            if self._use_poco:
                hand_n = len(snapshot.hand_with_drawn())
            else:
                hand_n = len(snapshot.hand or [])
        except Exception:
            hand_n = len(snapshot.hand or [])
        # 回到牌局（看得到手牌）→ 允许下一小局再点番鸡
        if hand_n > 0:
            self._fanji_done = False
        expect = self._expected_hand_size()
        if hand_n != expect:
            # 张数对不上时先尝试按实测张数校正副露类型（识别错牌种的兜底），
            # 否则会永远"不决策"把整局卡死
            if self._fix_meld_by_hand_size(hand_n):
                expect = self._expected_hand_size()
        if hand_n != expect:
            # 连续 10 次张数对不上 → 本机状态已经不可信（副露记错/漏记），
            # 交给检查员入场排查（用户要求）。
            self._hand_mismatch_count = getattr(
                self, "_hand_mismatch_count", 0) + 1
            self._emit_log("INFO", "手牌 %d 张（应为 %d 张，%d 个副露），本轮不决策（连续 %d 次）" % (
                hand_n, expect, len(self._melds), self._hand_mismatch_count))
            if self._hand_mismatch_count >= 10:
                self._hand_mismatch_count = 0
                self._inspector_rescue(hand_n, expect)
            return None
        self._hand_mismatch_count = 0
        sch = self.scheduler
        # **取消探测**（用户 12-10）：不再由"第一个探测到的"抢首出牌者，
        # 首出牌者 = 问询顺序队首（按庄家位置，见 set_default_play_order）。
        try:
            if not sch.claim_first_actor(self.robot.id):
                # 不是队首 → 本轮让给它
                return None
        except Exception:
            pass
        # 报听状态（荣昌麻将系列）：已报听的机器人不主动出牌。
        # 报听后游戏会自动出牌，机器人只需在操作区检查杠/胡，
        # 若这里再去双击手牌，会和游戏自动出牌冲突、把牌打乱。
        if self._baoting_skip_discard():
            self._emit_log_throttled(
                "INFO", "报听状态：检测到「请出牌」但不主动出牌（游戏自动出牌，仅检查杠/胡）",
                key="baoting_skip", interval=5.0)
            try:
                self._release_turn(acted=False)
                self._notify_siblings()
            except Exception:
                pass
            return None

        self._emit_log("INFO", "本轮由我先出牌（检测到「请出牌」）")
        # 抢占成功 -> 立即执行本轮决策，完成后交棒给下一个
        try:
            return self._decide_and_execute(snapshot)
        finally:
            acted = bool(getattr(self, "_acted_this_step", False))
            self._release_turn(acted=acted)
            # **不在这里广播**（用户 12-23）：交棒由 `_step_body` 末尾负责
            #   （playing → `_notify_next_player()` 定向；非 playing → 广播）。
            #   这里再广播一次会清空 `_notify_target` → 定向门控失效 →
            #   所有台被唤醒、都能问询（实测 18:28:36 两台同时 step 开始）。


    def _step_checker_only(self) -> Optional[Decision]:
        """**调查员回合**（用户 12-01）：只判定界面 + 汇总广播，不操作。

        调查员没有绑定设备（Poco/截图都取不到画面），它的"视野"
        来自**各机器人上报的界面判定**：
          ① 汇总上报 → 广播全局状态（publish_global_phase）
          ② 不出牌/不碰杠胡/不吃（旁观者）
        """
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return None
        # **5 秒催报**（用户 12-23）：收到**第一个**上报后满 5 秒，
        #   仍有玩家没上报 → 向这些玩家定向通知"当前阶段为 X"；
        #   对方收到后立即切到该阶段、按当前界面执行并上报。
        #   例：15s 机器人1 上报、16s 机器人2、17s 机器人3，
        #       20s 机器人4 仍未上报 → 调查员通知机器人4「当前阶段=准备阶段」。
        try:
            _PH_NAMES = {"ready": "准备阶段", "exchange": "换三张阶段",
                         "dingque": "定缺阶段", "baoting": "报听检查阶段"}
            _ph_list = []
            if sch.in_baoting_phase():
                # **报听检查阶段**（用户 12-23 流程里的正式阶段）
                _ph_list = ["baoting"]
            elif sch.in_ready_phase():
                _ph_list = ["ready"]
            else:
                _cur_pre = str(sch.pre_phase() or "")
                if _cur_pre in ("exchange", "dingque"):
                    _ph_list = [_cur_pre]
            for _ph in _ph_list:
                for _rid in sch.phase_prompt_targets(_ph):
                    try:
                        sch.notify_check(_rid)
                    except Exception:
                        pass
                    sch.note_phase_prompt(_ph, _rid)
                    self._emit_log(
                        "INFO",
                        "调查员：%s 尚未上报 → 通知它当前阶段=%s"
                        % (_rid, _PH_NAMES.get(_ph, _ph)))
        except Exception as _e_pmt:
            logger.debug("[调查员] 催报异常：%s", _e_pmt)

        # **阶段级可观测性**（用户 12-24）：卡住时一眼看出"卡在哪个阶段、
        #   谁还没完成、界面是否一致、已经等了多少秒"。
        try:
            _cur = str(sch.pre_phase() or "") or "playing"
            # **结算走重开局流程，不经 `pre_phase`**（用户 12-24）：结算时
            #   `pre_phase` 还停在上一次（实测显示「exchange 未完成 1/2」），
            #   语义错了。结算中按 `restart_phase()` 显示，并统计「已加入/已准备」。
            if sch.is_restart_mode():
                _rp = str(sch.restart_phase() or "")
                _cur = ("settle:" + _rp) if _rp else "settle"
            _need = set(sch._participants())
            _reps = set()
            if _cur.startswith("settle"):
                try:
                    if _cur.endswith("agree") or _cur.endswith("again"):
                        # 大局结算：已点【再来一局】+ 已点【同意】
                        _reps = sch.joined_ids()
                    else:
                        # 继续游戏 / 准备：已点【继续游戏】+ 已点【准备】
                        _reps = (sch.joined_ids()
                                 | set(getattr(sch, "_continue_ready", set())
                                       or set())
                                 | set(getattr(sch, "_ready_done", set())
                                       or set()))
                except Exception:
                    _reps = set()
            else:
                _reps = (getattr(sch, "_stage_done_reports", {}) or {}).get(_cur, set())
            _done = set(_reps) & _need
            _unchk = set()
            try:
                _unchk = sch.stage_unchecked_ids(_cur)
            except Exception:
                pass
            _wts = 0.0
            try:
                _pts = float(getattr(sch, "_pre_phase_ts", 0.0) or 0.0)
                _wts = (time.time() - _pts) if _pts > 0 else 0.0
            except Exception:
                _wts = 0.0
                _wts = 0.0
            self._emit_log_throttled(
                "INFO",
                "【阶段】%s 已完成 %d/%d｜界面一致 %d/%d｜已等待 %.0fs｜未完成=%s"
                % (_cur, len(_done), len(_need),
                   len(_need) - len(_unchk), len(_need), max(0.0, _wts),
                   sorted(_need - _done) or "无"),
                key="stage_summary", interval=10.0)
        except Exception as _e_ss:
            logger.debug("[调查员] 阶段汇总异常：%s", _e_ss)
        # **准备状态汇总只在准备阶段打印**（用户 12-21）：
        #   「准备状态：已准备 N/M，还差 K 个」是**全场汇总**，
        #   由调查员统计各机器人上报后统一打印；
        #   各机器人只上报自己的准备状态，不自己数、不自己打。
        #   准备阶段 = 小局结算点继续游戏 / 再来一局点准备；
        #   **换三张、playing、大局结算阶段一律不打印**。
        try:
            if sch.in_ready_phase():
                _rc, _rt, _rp = sch.ready_summary()
                self._emit_log_throttled(
                    "INFO",
                    "准备状态：已准备 %d/%d%s"
                    % (_rc, _rt,
                       "（全体就绪）" if _rp <= 0 else "，还差 %d 个" % _rp),
                    key="ready_summary", interval=5.0)
        except Exception as _e_rs:
            logger.debug("[调查员] 准备状态汇总异常：%s", _e_rs)
        # **报听检查阶段进度 n/n**（用户 12-23：N = 对局人数，含庄家）
        try:
            if sch.in_baoting_phase():
                _bc, _bt, _bp = sch.baoting_summary()
                self._emit_log_throttled(
                    "INFO",
                    "报听检查阶段：已完成 %d/%d%s"
                    % (_bc, _bt,
                       "（全员完成）" if _bp <= 0 else "，还差 %d 个" % _bp),
                    key="baoting_summary", interval=5.0)
        except Exception as _e_bs:
            logger.debug("[调查员] 报听阶段汇总异常：%s", _e_bs)
        # **playing 阶段结束判定**（用户 12-21 规则①②）：
        #   ① 胡牌人数 = 参与对局人数 − 1
        #   ② 未胡牌玩家均被问询、但都无操作、无【请出牌】（牌堆摸完）
        #   满足任一条 → playing 结束，进入结算阶段。
        try:
            if ((not sch.is_restart_mode())
                    and sch.playing_finished(
                        deck_zero=self._deck_zero_hint())
                    # **准备阶段不再判定**（用户 12-24）：大局结算完成进入准备
                    #   后，残留的 _hu_players 仍会让 playing_finished 为真 →
                    #   begin_restart(force=True) 把全场拉回 settle（实测
                    #   10:02:32 大局完成 → 10:02:34 又回 settle，死循环）。
                    and str(sch.pre_phase() or "") != "ready"):
                _rsn = sch.playing_finished_reason()
                _dk = self._read_deck_count()
                self._emit_log(
                    "INFO",
                    "调查员：playing 阶段结束（%s）→ 进入结算阶段｜牌堆=%s"
                    % (_rsn, (_dk if _dk >= 0 else "未知")))
                try:
                    sch.begin_restart(self.robot.id, force=True)
                except Exception as _e_br:
                    logger.debug("[调查员] 进入结算异常：%s", _e_br)
                try:
                    sch.clear_playing_tracking()
                except Exception:
                    pass
        except Exception as _e_pf:
            logger.debug("[调查员] playing 结束判定异常：%s", _e_pf)
        try:
            _phase = self._consensus_phase_from_reports()
            _reports = {}
            try:
                _reports = sch.screen_reports()
            except Exception:
                _reports = {}
            if _phase:
                _changed = sch.publish_global_phase(_phase, self.robot.id)
                if _changed:
                    self._emit_log(
                        "INFO",
                        "调查员汇总各机器人上报 → 全域状态广播：%s"
                        % getattr(sch, "PHASE_NAMES", {}).get(_phase, _phase))
                # **调查员按结算类型分流**（用户 12-24）：
                #   上报里必须带结算类型（`settle_continue` / `settle_jiesuan`），
                #   调查员据此决定接下来怎么处理：
                #     · 继续游戏（小局结算）→ 通知**所有**玩家点【继续游戏】，
                #       点后上报，调查员记为**已准备**；全部已准备 → 下一阶段；
                #     · 结算（大局结算）→ 随机通知 **1 台** 点【结算】-【再来一局】，
                #       上报成功后记为**已加入**；再通知**其余**玩家点【同意】，
                #       点后上报记为已加入；全部已加入 → 准备阶段。
                if _phase == "settle":
                    _kind = ""
                    try:
                        _kind = sch.settle_kind()
                    except Exception as _e_sk:
                        logger.debug("[调查员] 取结算类型失败：%s", _e_sk)
                    if _kind == "continue":
                        # —— 小局结算：全体点【继续游戏】 ——
                        try:
                            sch.announce_stage("ready", "小局结算：全体点【继续游戏】")
                        except Exception:
                            pass
                        try:
                            sch.notify_check()          # 广播：每台都有自己的按钮
                        except Exception as _e_nc:
                            logger.debug("[调查员] 继续游戏广播异常：%s", _e_nc)
                        _rc, _rt, _rp = (0, 0, 0)
                        try:
                            _rc, _rt, _rp = sch.ready_summary()
                        except Exception:
                            pass
                        self._emit_log_throttled(
                            "INFO",
                            "调查员：收到【继续游戏】上报（小局结算）→ 通知所有对局玩家"
                            "点击【继续游戏】；已准备 %d/%d%s"
                            % (_rc, _rt, ("，还差 %d 个" % _rp) if _rp > 0 else ""),
                            key="checker_settle_continue", interval=5.0)
                    elif _kind == "jiesuan":
                        # —— 大局结算：1 台点【结算】-【再来一局】，其余点【同意】 ——
                        # **必须全员上报结算后才动作**（用户 12-24）：「对局结束时，需要
                        #   所有玩家上报后静默」——没收齐前调查员不挑发起者、不下发指令。
                        if not sch.all_reported_settle():
                            _rs = sch.reported_settle_ids()
                            _pn = len(sch._participants())
                            self._emit_log_throttled(
                                "INFO",
                                "调查员：等待全部玩家上报结算（%d/%d）" % (len(_rs), _pn),
                                key="settle_wait_all", interval=3.0)
                            return None
                        _actor = str(getattr(sch, "_settle_actor", "") or "")
                        if not _actor:
                            _actor = sch.pick_settle_actor()
                            if _actor:
                                try:
                                    # **钉住发起者并进入 settle 阶段**（用户 12-24）：
                                    #   被通知的那台据此执行「点【结算】→【再来一局】→上报」。
                                    sch.set_settle_actor(_actor)
                                except Exception as _e_sa:
                                    logger.debug("[调查员] 指定发起者失败：%s", _e_sa)
                                try:
                                    sch.notify_check(_actor)   # 定向：只通知它去点
                                except Exception as _e_na:
                                    logger.debug("[调查员] 通知结算发起者失败：%s", _e_na)
                                self._emit_log(
                                    "INFO",
                                    "调查员：收到【结算】上报（大局结算）→ 随机通知 %s 点击"
                                    "【结算】-【再来一局】" % _actor)
                        else:
                            # 已有发起者：通知其余玩家点【同意】
                            try:
                                sch.notify_check()
                            except Exception as _e_nc2:
                                logger.debug("[调查员] 同意广播异常：%s", _e_nc2)
                            _jc, _jt, _jp = (0, 0, 0)
                            try:
                                _jc, _jt, _jp = sch.joined_summary()
                            except Exception:
                                pass
                            self._emit_log_throttled(
                                "INFO",
                                "调查员：%s 已点【再来一局】→ 通知其余玩家点击【同意】；"
                                "已加入 %d/%d%s"
                                % (_actor, _jc, _jt, ("，还差 %d 个" % _jp) if _jp > 0 else ""),
                                key="checker_settle_agree", interval=5.0)
                    else:
                        # 类型还判不出（各台界面不一致）→ 广播让各台各自处理
                        try:
                            sch.notify_check()
                        except Exception as _e_nc3:
                            logger.debug("[调查员] 结算广播异常：%s", _e_nc3)
                        self._emit_log_throttled(
                            "INFO",
                            "调查员：收到结算上报（类型未定）→ 广播各台按界面处理",
                            key="checker_settle_unknown", interval=5.0)
                # **阶段判定权归调查员**（用户 12-03 bug2）：
                # 机器人上报"疑似结算"事实 → 调查员确认阶段为"结算中"，
                # 由**调查员**统一 begin_restart（机器人不再自行触发）。
                if (_phase == "settle"
                        and not sch.is_restart_mode()
                        # 准备阶段不再重进结算（用户 12-24）
                        and str(sch.pre_phase() or "") != "ready"):
                    # **"是否已过结算"守卫**（用户 12-04）：
                    #   重开局刚结束的瞬间，残留 settle 上报可能让上面
                    #   _consensus 仍判成 settle。但若已有机器人上报
                    #   exchange/dingque（前置阶段已开局），说明结算早结束了，
                    #   不能二次 begin_restart 把它们拉回 check（实测 14:14
                    #   机器人3 已点换三张确定却被拉回 check，错过换三张回合）。
                    _past_settle = False
                    try:
                        for _rep in (sch.screen_reports() or {}).values():
                            if _rep.get("screen") in ("exchange", "dingque"):
                                _past_settle = True
                                break
                    except Exception:
                        _past_settle = False
                    if _past_settle:
                        logger.info(
                            "[调查员] 已有机器人进入换三张/定缺（前置阶段已开局），"
                            "跳过二次 begin_restart（残留 settle 上报是上一局的）")
                    else:
                        self._emit_log(
                            "INFO",
                            "调查员确认：进入结算阶段 → 统一启动重开局流程")
                        try:
                            sch.begin_restart(self.robot.id)
                        except Exception as _e:
                            logger.debug("[调查员] begin_restart 失败：%s", _e)
                else:
                    # **稳定对局中保持安静**（用户 12-04）：
                    #   旧逻辑每 15 秒刷"调查员汇总：当前状态=游戏中"，
                    #   观感上是"调查员介入"正常对局。删掉它——阶段切换时
                    #   上面的"全域状态广播"（_changed 分支）已记录，
                    #   稳定对局中不再重复刷屏，让机器人自己问询。
                    #   （publish_global_phase 照常调用，_global_phase 仍刷新，
                    #    机器人兜底不受影响，只是不再每 15 秒打一条"游戏中"。）
                    pass
            else:
                # **还没人上报** → 提示调查员在等（用户 12-01：启动时
                # 非游戏中也要有日志，说明调查员在运行）
                self._emit_log_throttled(
                    "INFO",
                    "调查员已就绪，等待各机器人上报界面判定"
                    "（当前 %d 个上报）" % len(_reports),
                    key="checker_wait", interval=15.0)
            # **启动统一判定**（用户 12-03 启动检测调整）：
            #   各机器人上报启动界面 → 调查员按多数派判定全局阶段，
            #   给需要操作的机器人派待办（点自己的按钮）。
            try:
                if self._checker_judge_startup():
                    return None
            except Exception as _e:
                logger.debug("[调查员] 启动判定异常：%s", _e)
            # **流程图（用户 12-03）：调查员播报/推进/回退**
            #   · 前置阶段（ready/exchange/dingque）由调查员驱动：
            #     全员"动作完成"→ 推进下一阶段；任一"未检查到"→ 回退
            try:
                self._checker_drive_pre_phases()
            except Exception as _e:
                logger.debug("[调查员] 阶段驱动异常：%s", _e)
        except Exception as e:
            logger.debug("[调查员] 汇总广播异常：%s", e)
        return None

    # 阶段推进顺序（用户 12-03 流程图）：
    #   准备 → 换三张 → 定缺 → 游戏中
    # **注意：这是"最全"的默认顺序，实际要用 `_pre_phase_order()`**
    # （用户 12-21 实测：荣昌麻将无定缺，硬编码会把调查员推进到
    #   永远不存在的 dingque 阶段 → 机器人一直卡在前置阶段）。
    _PRE_PHASE_ORDER = ["ready", "exchange", "dingque"]

