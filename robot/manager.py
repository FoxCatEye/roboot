# -*- coding: utf-8 -*-
"""RobotManager：多机器人集中管理。

职责：
    - 维护 Robot 注册表
    - 分配/释放模拟器给机器人
    - 批量启停
"""
import json
import logging
import os
import sys
import threading
import random
import time
import traceback
from typing import Dict, List, Optional

from robot.knowledge_base import KnowledgeBase, ProjectConfig
from robot.robot_main import Robot

logger = logging.getLogger(__name__)

# **模块级单例**（用户 11-18）：RobotLoop 上没有 manager 属性，
# 但有 emulator_manager。为了让 RobotLoop 能拿到共享的统计记录器，
# 这里把最近创建的 RobotManager 注册为模块级引用。
_LAST_MANAGER = None

# 重开局流程的各个阶段（见 RobotManager.restart_phase）
PHASE_CHECK = "check"         # 胡牌后：随机 1 个机器人检查是「继续游戏」还是「结算」
PHASE_CONTINUE = "continue"   # 小局结算：各机器人点「继续游戏」
PHASE_SETTLE = "settle"       # 大局结算：指定机器人点「结算」
PHASE_AGAIN = "again"         # 大局结算：点「再来一局」
PHASE_AGREE = "agree"         # 其余机器人点「同意」
PHASE_READY = "ready"         # 全体在准备区点「准备」


_ROLE_CN = {"dealer": "庄家", "down": "庄下", "up": "庄对", "up2": "庄上"}


class RobotManager:
    """管理多个 Robot 实例与它们绑定的模拟器。"""

    # 机器人列表备份：主配置被意外清空时用于恢复
    BACKUP_PATH = os.environ.get("ROBOT_BACKUP_PATH") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "config", "robot_list_backup.json")

    def __init__(self,
                 knowledge_base: Optional[KnowledgeBase] = None,
                 emulator_manager=None,
                 screenshot_service=None,
                 template_manager=None):
        # 注册为模块级单例（供 RobotLoop 取共享统计记录器）
        global _LAST_MANAGER
        _LAST_MANAGER = self

        self.kb = knowledge_base or KnowledgeBase()
        self.emulator_manager = emulator_manager
        self.screenshot_service = screenshot_service
        self.template_manager = template_manager
        self._robots: Dict[str, Robot] = {}
        self._emulator_owner: Dict[int, str] = {}  # emulator_index -> robot_id
        self._loaded = False

        # 分区：待命区（未加入执行）与执行区（待启动/运行中）
        self._standby: List[str] = []   # robot_id 顺序
        self._exec: List[str] = []

        # 串行调度：执行区有多个机器人时，轮流问询
        self._turn_lock = threading.Condition()
        self._turn_queue: List[str] = []   # 轮转顺序
        self._turn_owner: Optional[str] = None
        self._first_actor: Optional[str] = None  # 本轮首个出牌者
        # 通知式调度：其他机器人阻塞等待"该我检查了"的信号，不空转
        self._notify_cv = threading.Condition()
        self._notify_gen = 0                      # 通知代数
        self._notify_seen: Dict[str, int] = {}    # 各机器人已消费的通知代数
        # **定向问询目标**（用户 12-21）：非空时只有它能被问询，
        # 其余机器人这轮不问询（playing 阶段每次只问询 1 台）。
        self._notify_target = ""
        # 最近一次发通知的时间。用于识别"全场没人动"的互等死锁：
        # 机器人等待超时后会先看这个时间戳，只有真的很久没人动才自愈唤醒。
        self._last_notify_ts = time.time()
        # 最近一次"有机器人实际动作"的时间（出牌/碰杠/胡/点按钮）。
        # 用来区分"不是自己的回合"和"全场卡死"。
        self._last_activity_ts = 0.0
        # 重开局（有人点了「胡」后）：停止问询，等所有人点「继续游戏」
        self._restart_mode = False
        self._restart_remaining = set()           # 还没点「继续游戏」的机器人
        # 多阶段重开局流程（continue → settle → again → agree → ready）
        self._restart_phase = ""
        self._checker = None                      # 胡牌后随机选出的「检查员」
        self._phase_started_ts = 0.0              # 当前重开局阶段的开始时间（超时兜底用）
        self._settle_actor = None                 # 负责点「结算 / 再来一局」的机器人
        self._agree_done = set()                  # 已点「同意」的机器人
        # 「再来一局」点击确认机制（用户 11-13）：
        #   其他机器人找不到「同意」时回问检查员是否点成功
        self._again_confirm_pending = False       # 是否有待处理的确认请求
        self._again_confirm_asker = ""            # 谁发起的请求
        self._again_confirm_ready = False         # 检查员是否已回复
        self._again_confirm_ok = False            # 回复结果：是否点成功
        self._again_confirm_by = ""               # 谁回复的
        self._again_confirm_gen = 0
        # 血战到底：本小局内已胡牌的机器人集合。
        # 判定"是否继续对局"要靠它：有 1 家胡牌后，
        # 若「剩余未胡玩家 >= 2」就继续打，否则本局结束。
        self._hu_done_ids = set()
        # 流局标记：牌堆摸完导致本小局结束（4 人局只剩 <2 家未胡）。
        # 这种结束**没有「继续游戏」按钮**，必须直接进结算流程，
        # 不能走 CONTINUE 阶段（用户 13:10 指出）。
        self._deck_exhausted = False
        # 已有机器人报告"本机这一步已完成"（点到按钮，或本机已无该按钮）。
        # 仅作观测用：「继续游戏」是**各自**的按钮，不能据此清空剩余集合。
        self._continue_any_clicked = False
        self._ready_done = set()                  # 已点「准备」的机器人
        # ---- 全局准备状态标识 ----
        # 进入小局结算界面时全体置为"未准备"；
        # 点击「继续游戏」或「准备」后置为"已准备"；
        # 已准备人数 == 机器人数 → 全体就绪，进入对局流程检查。
        self._ready_state: Dict[str, bool] = {}   # robot_id -> 是否已准备
        # 检查员 → 机器人的副露校正通知
        # {robot_id: (应有的副露组数, 时间戳)}
        # 机器人取走后即失效（避免重复套用）。
        self._meld_correction: Dict[str, tuple] = {}
        # per-robot 待办队列：检查员 → 需要操作的机器人
        # {robot_id: [(label, device_index), ...]}
        self._robot_tasks: Dict[str, list] = {}
        # 本小局观察到的**出牌顺序**（用户 16:23）：
        # 机器人1→2→3→4→1… 后续问询就按这个顺序走。
        self._play_order: List[str] = []
        # **麻将默认问询顺序**（用户 12-01）：按庄家身份 + 人数生成，
        # 大局内不变（只有"碰杠胡打断"才临时插队）。
        self._default_play_order: List[str] = []
        # 麻将身份上报：robot_id → dealer/down/up/up2（用户 12-01）
        self._mj_roles: Dict[str, str] = {}
        # **报听阶段**（用户 12-07）：荣昌麻将换三张后检测到报听阶段时，
        # 问询顺序改为闲家优先（只问闲家是否报听，庄家不问）。
        # 闲家全部问完 = 报听结束 → 恢复正常顺序（庄家优先）进入出牌。
        self._baoting_phase_active = False
        self._baoting_xianjia: set = set()   # 报听阶段需问询的闲家 robot_id
        self._baoting_asked: set = set()     # 已完成报听说问询的闲家
        self._baoting_role_names: dict = {}  # robot_id -> 庄下/庄对/庄上（问询日志用）
        # **报听检查过渡态**（用户 12-07）：换三张完成后等庄家检测请出牌，
        # 期间所有机器人不发 "step 开始"，直到双条件（结果+身份收齐）满足设顺序。
        self._baoting_check_pending = False
        self._baoting_has: bool = None       # True=有报听 False=无 None=未定
        # **闲家报听上报**（用户 12-21）：robot_id -> (是否有报听按钮, 是否已点击)
        self._baoting_reports: Dict[str, tuple] = {}
        self._baoting_done = False           # 所有闲家是否已通过
        self._baoting_dealer = ""            # 庄家 robot_id（上报时带入）
        # **playing 阶段统计**（用户 12-21 playing→结算 判定）：
        #   _hu_players       本局已胡牌的机器人
        #   _no_action_asked  本局被问询过且无操作、无【请出牌】的机器人
        self._hu_players: set = set()
        self._no_action_asked: set = set()
        # 「被问询且无操作」的**时刻**（规则②要求同一圈，用户 12-24）
        self._no_action_asked_ts: dict = {}
        # 「牌堆为 0」的事实（规则②的硬条件，用户 12-24）
        self._deck_zero_seen: bool = False
        self._deck_zero_ts: float = 0.0
        self._deck_zero_by: str = ""
        # 规则②「无操作」记录的有效窗口（秒）
        self._no_action_window: float = 20.0
        # **大局完成计数**（用户 12-21 验收口径：连续 10 个大局）
        self._big_settle_n = 0
        # **调查员**（用户 12-01）：手动指定、只判定不操作、不绑定设备
        self._checker_only = ""
        # 各机器人上报的界面判定（调查员汇总用）
        self._screen_reports: Dict[str, dict] = {}
        # 跑得快：全场最近一手牌（Play 对象）+ 出自谁 + 连续「不要」次数
        self._pdk_last_play = None
        self._pdk_last_by = ""
        self._pdk_pass_count = 0
        self._pdk_finished = False
        self._pdk_finished_by = ""
        # 标记「本局结束」时的**局号**（用户 12-29）：用于识别陈旧标记
        #   （已点过「继续游戏」、画面已到下一局，但 _pdk_finished 还留着）。
        self._pdk_finished_round = None
        self._pdk_turn_gen = 0
        # **全局**问询失败轮次（用户 16:56）：
        #   1 轮 = 所有机器人都问询 1 次；
        #   同一轮内失败次数不变，下一轮才 +1；
        #   连续 2 轮 → 派检查员。
        self._ask_round = 0                       # 当前失败轮次（全局）
        self._ask_round_seen = set()              # 本轮已问询过的机器人
        # ---- 全局阶段等待（用户 16:40）----
        # 检查员广播全局状态后，等各机器人上报；
        # 收齐才进入下一阶段；2 秒未上报的再通知一次。
        self._stage_name = ""                   # 当前阶段名
        self._stage_reported = set()             # 已上报的机器人
        self._stage_expected = set()             # 应上报的机器人
        self._stage_started_ts = 0.0             # 阶段开始时间
        self._stage_notified = set()             # 已经催过的（避免重复催）
        # 最近一次「出牌成功 / 碰杠胡」的时间戳。
        # 问询失败计数只在**全场静止**时累积（用户 16:40）。
        self._global_action_ts = 0.0
        # 开局前置阶段计数：定缺 / 换三张
        self._dingque_done = set()                # 已定缺的机器人
        self._exchange_done = set()               # 已换三张的机器人
        self._pre_phase = ""                      # 当前前置阶段：""/ready/dingque/exchange
        # **幺地人统计记录器**（用户 11-17）：三台机器人共享同一个实例，
        # 因为「局数」「过计数」是全场维度的，不能每台各记各的。
        self.ydr_recorder = None
        # **报表已生成标记**（用户 11-18）：保证 _ydr_stats_end 幂等
        self._ydr_stats_reported = False
        # **綦江麻将鸡牌统计记录器**（用户 12-17）：全场共享一个实例，
        # 按「小局 × 机器人」记账，停止后生成网页报表。
        self.qj_recorder = None
        self._qj_stats_reported = False
        # ---- 全局状态（3 种）广播 ----
        # 用户定义：全局状态只有 PLAYING / SETTLE / PREPARE 三种，
        # 同一状态下各机器人的**具体界面**可能不同（有的有按钮，有的没有）。
        # 任何一个机器人判定出全局状态后广播，其他人直接采用，
        # 不必各自全屏判定（省时间，也避免各自判错）。
        self._global_phase = ""                   # ""/playing/settle/prepare
        self._global_phase_ts = 0.0               # 广播时刻
        self._global_phase_by = ""                # 谁判定的
        # **问询者**（用户 12-01）：游戏中·问询阶段 的机器人
        self._global_ask_robot = ""
        # 出牌记录：供别的机器人碰/杠时取"上一家打出的牌"。
        # {robot_id: [kind, ...]}，只保留最近若干张，本局结束清空。
        self._discard_log: Dict[str, List[int]] = {}
        self._last_discard: Optional[tuple] = None   # (robot_id, kind, ts)
        self._discard_lock = threading.Lock()

    # ------------------------------------------------------------------
    # 出牌记录（供碰/杠取牌）
    # ------------------------------------------------------------------

    def record_discard(self, robot_id: str, kind: int) -> None:
        """记录某机器人打出了一张牌（碰/杠时用来判断"碰的是哪张"）。"""
        if kind is None:
            return
        with self._discard_lock:
            lst = self._discard_log.setdefault(robot_id, [])
            lst.append(int(kind))
            if len(lst) > 40:          # 只留最近 40 张，避免无限增长
                del lst[:-40]
            self._last_discard = (robot_id, int(kind), time.time())

    def last_discard(self, exclude: Optional[str] = None):
        """取最近一次别人打出的牌。返回 (robot_id, kind)；没有则 None。

        Args:
            exclude: 要排除的机器人（通常传自己，避免"碰自己打的牌"）
        """
        with self._discard_lock:
            if self._last_discard is None:
                return None
            rid, kind, _ts = self._last_discard
            if exclude is not None and rid == exclude:
                return None
            return (rid, kind)

    def clear_discards(self) -> None:
        """清空出牌记录（对局结束/重开局时调用）。"""
        with self._discard_lock:
            self._discard_log = {}
            self._last_discard = None

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 血战到底：已胡牌跟踪 / 是否继续对局
    # ------------------------------------------------------------------

    def mark_hu_done(self, robot_id: str) -> None:
        """记录某机器人在本小局内已胡牌（血战到底用）。"""
        with self._notify_cv:
            self._hu_done_ids.add(robot_id)
        logger.info("血战：%s 已胡牌，本小局已胡 %d 家", robot_id, len(self._hu_done_ids))

    def hu_done_ids(self) -> set:
        """本小局已胡牌的机器人 id 集合。"""
        return set(getattr(self, "_hu_done_ids", set()))

    def alive_players(self) -> int:
        """本小局还没胡牌的玩家数（即"仍在打"的人数）。"""
        need = set(self._exec)
        return len(need - getattr(self, "_hu_done_ids", set()))

    def should_continue_blood_battle(self) -> bool:
        """血战到底：本家胡牌后，是否应继续对局。

        规则（用户确认）：有人胡牌后，若**剩余未胡玩家 >= 2** 就继续，
        否则本局结束（只剩 1 家没胡，没有对手了）。
        """
        return self.alive_players() >= 2

    def reset_hu_done(self) -> None:
        """新一局开始：清空已胡记录。"""
        with self._notify_cv:
            self._hu_done_ids = set()

    def list_robots(self) -> List[Robot]:
        return list(self._robots.values())

    # ------------------------------------------------------------------
    # 待命区 / 执行区
    # ------------------------------------------------------------------

    def list_standby(self) -> List[Robot]:
        """待命区机器人（尚未加入执行区）。"""
        out = []
        for rid in self._standby:
            r = self._robots.get(rid)
            if r is not None:
                out.append(r)
        return out

    def list_exec(self) -> List[Robot]:
        """执行区机器人。"""
        out = []
        for rid in self._exec:
            r = self._robots.get(rid)
            if r is not None:
                out.append(r)
        return out

    def move_to_exec(self, robot_id: str) -> bool:
        """把机器人从待命区移到执行区。

        **未绑定设备的机器人不进执行区**（用户 12-01）：
        调度器按 `_exec` 判"全体"——未绑定的机器人留在执行区会让
        「全部已准备 / 全部已同意 / 全体点完」永远凑不齐
        （4 台只绑 3 台 → 3 人对局 → 胡牌后不进重开局流程）。
        """
        if robot_id not in self._robots:
            return False
        r = self._robots[robot_id]
        _idxs = list(getattr(r, "emulator_indexes", None) or [])
        if not _idxs:
            return False
        try:
            _em = getattr(self, "emulator_manager", None)
            # **只在设备列表非空时**才据此判断（用户 12-01）：
            # 列表还没刷新（空）时不能把所有机器人都判成未绑定
            if _em is not None and _em.instances and                     _em.instances.get(_idxs[0]) is None:
                return False      # 未绑定/设备不在列表
        except Exception:
            pass
        if robot_id in self._exec:
            return True
        if robot_id in self._standby:
            self._standby.remove(robot_id)
        self._exec.append(robot_id)
        self._rebuild_turn_queue()
        return True

    def move_to_standby(self, robot_id: str) -> bool:
        """把机器人从执行区移回待命区。"""
        if robot_id not in self._robots:
            return False
        if robot_id in self._exec:
            self._exec.remove(robot_id)
        if robot_id not in self._standby:
            self._standby.append(robot_id)
        self._rebuild_turn_queue()
        return True

    def zone_of(self, robot_id: str) -> str:
        if robot_id in self._exec:
            return "exec"
        if robot_id in self._standby:
            return "standby"
        return "none"

    # ------------------------------------------------------------------
    # 串行调度（执行区多机器人时轮流问询）
    # ------------------------------------------------------------------

    def _rebuild_turn_queue(self) -> None:
        with self._turn_lock:
            self._turn_queue = list(self._exec)
            if self._turn_owner is not None and self._turn_owner not in self._turn_queue:
                self._turn_owner = None
            self._turn_lock.notify_all()

    def reset_turn_queue(self) -> None:
        """启动时重置轮转顺序，并发出初始通知让队首开始探测。"""
        with self._turn_lock:
            self._turn_queue = list(self._exec)
            # **启动/新局 → 复位"问询已启动"**（用户 12-24）：
            #   调查员通知之前，所有机器人静默。
            self._ask_started = False
            self._turn_owner = None
            self._first_actor = None
            # 重置重开局流程状态（防止上一轮残留导致新一轮卡在 restart 流程）
            self._restart_mode = False
            self._restart_remaining = set()
            self._restart_phase = ""
            self._settle_actor = None
            self._agree_done = set()
            self._ready_done = set()
            # 初始通知：没有它所有机器人都会卡在等待里（死锁）
            self._notify_gen += 1
            self._turn_lock.notify_all()
        # 唤醒等待中的机器人
        with self._notify_cv:
            self._notify_target = ""   # 阶段切换 → 清定向目标
            # **胡牌后结算流程已启动**（用户 12-24 实测 60 分钟卡换三张）：
            #   胡牌瞬间画面还带牌桌动画，其他台会误判"界面已是牌局中"而
            #   `finish_restart()` 把刚建立的结算流程掐断 → 后续游戏真的进入
            #   换三张界面时调度器已不在结算流程 → 全场停在阶段=check。
            #   置位后禁止 `finish_restart()` 退出，直到结算流程真正完成。
            self._hu_settle_pending = True
            self._notify_cv.notify_all()

    # ------------------------------------------------------------------
    # 首出牌机器人判定
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 通知式调度
    # ------------------------------------------------------------------

    def wait_for_check(self, robot_id: str, timeout: float = 2.0) -> bool:
        """阻塞等待"该我检查了"的通知。

        没有通知就一直等着（不空转轮询）。
        Returns: True 表示收到通知，可以去检查画面。
        """
        with self._notify_cv:
            # **定向问询**（用户 12-21）：本轮定向给别人 → 我不该问询。
            # playing 阶段每次只问询 1 台，由上一个通知下一个；
            # 没接到通知的机器人这轮完全不问询。
            _tgt = str(getattr(self, "_notify_target", "") or "")
            if _tgt and _tgt != robot_id:
                return False
            seen = self._notify_seen.get(robot_id, 0)
            if self._notify_gen > seen:
                self._notify_seen[robot_id] = self._notify_gen
                return True
            self._notify_cv.wait(timeout)
            if self._notify_gen > self._notify_seen.get(robot_id, 0):
                self._notify_seen[robot_id] = self._notify_gen
                return True
            return False

    # ------------------------------------------------------------------
    # 检查员 → 机器人：副露校正通知
    # ------------------------------------------------------------------

    def publish_meld_correction(self, robot_id: str, meld_count: int,
                                reason: str = "") -> None:
        """检查员告知某机器人：你的副露应该是 meld_count 组。

        用户需求（15:13）：不要直接清空副露，
        而是告诉对方"应该是几组"，让对方自己判断是碰/直杠/暗杠/补杠。
        """
        with self._notify_cv:
            self._meld_correction[robot_id] = (int(meld_count), time.time())
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("检查员通知机器人 %s：副露应为 %d 组%s",
                    robot_id, meld_count, ("：" + reason) if reason else "")

    def take_meld_correction(self, robot_id: str):
        """取走本机的副露校正通知。取走即失效（只应用一次）。

        Returns: (meld_count, reason) 或 None
        """
        with self._notify_cv:
            item = self._meld_correction.pop(robot_id, None)
            if item is None:
                return None
            count, _ts = item
            return (int(count), "检查员通知")

    def has_meld_correction(self, robot_id: str) -> bool:
        """是否有待处理的副露校正通知。"""
        return robot_id in self._meld_correction

    # ------------------------------------------------------------------
    # per-robot 待办队列（检查员 → 需要操作的机器人）
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 出牌顺序感知的问询调度（用户 16:23）
    # ------------------------------------------------------------------

    def record_play_order(self, robot_id: str) -> None:
        """记录一次正常出牌（无碰/杠/胡）的顺序。

        出牌顺序即麻将的**出牌轮转顺序**，后续问询按它走，
        避免每次都从固定顺序开始、反复错开。
        """
        if not robot_id:
            return
        with self._turn_lock:
            # 连续同一人出牌（摸牌后打出）只在末尾保留一个
            if self._play_order and self._play_order[-1] == robot_id:
                return
            self._play_order.append(robot_id)
            # **新一圈**（用户 12-01）：出牌后重新计"一圈已问询"
            self._ask_circle_seen = set()
            self.mark_global_action()
            # 只保留最近若干条，避免无限增长
            if len(self._play_order) > 32:
                del self._play_order[:-32]
            # **麻将默认问询顺序优先**（用户 12-01）：大局内默认顺序
            # 不变——实际出牌顺序**不覆盖**它（只有"碰杠胡打断"才
            # 临时插队，见 interrupt_play_order）。
            if getattr(self, "_default_play_order", None):
                return
            self._reorder_turn_queue_locked()

    # ------------------------------------------------------------------
    # 跑得快（扑克）：全局共享的「上一手牌」
    #
    # 为什么必须全局共享（用户 11-12 实测）：扑克的接牌是**跨机器人**的，
    # 上家出完牌后，下家必须能拿到"上一手是什么牌型"才能判断能否接。
    # 原来把它存在 RobotLoop 自己的属性上（_pdk_last_play_cache），
    # 各机器人互不可见 → 三台都判定为「首出」，全部乱出牌
    # （实测 17:44 机器人1/2/3 同时首出）。
    # ------------------------------------------------------------------

    def pdk_mark_finished(self, robot_id: str = "",
                          round_no=None) -> None:
        """标记跑得快本局结束（某家手牌出完）。

        用户需求（11-12）：「跑得快对局结束标志：1 家手牌出完」。
        标记后所有机器人停止出牌问询，转入结算流程。

        round_no（用户 12-29）：记下**标记时的局号**，用于识别陈旧标记
        （点过「继续游戏」、画面已到下一局，但标记还留着）。
        """
        with self._turn_lock:
            self._pdk_finished = True
            self._pdk_finished_by = robot_id or ""
            self._pdk_finished_round = round_no
            self._turn_lock.notify_all()
        logger.info("[跑得快] 本局结束（%s 手牌出完）", robot_id or "-")

    def pdk_is_finished(self) -> bool:
        """跑得快本局是否已结束。"""
        with self._turn_lock:
            return bool(getattr(self, "_pdk_finished", False))

    def pdk_reset_finished(self) -> None:
        """新一局开始 → 清除结束标记。"""
        with self._turn_lock:
            self._pdk_finished = False
            self._pdk_finished_by = ""
            self._pdk_finished_round = None

    def pdk_finished_round(self):
        """标记「本局结束」时的局号（未标记返回 None）。"""
        with self._turn_lock:
            return getattr(self, "_pdk_finished_round", None)

    # ---- 跑得快：房间号（掉回大厅/茶馆后自动回房用，用户 12-17）----
    #
    # 只有房主建房，其余用房间号加入 —— 房间号必须全场共享，
    # 否则每台都各自建一间、永远开不了局。
    def pdk_room_id(self) -> str:
        """全场共享的房间号（房主建房后写入）。"""
        with self._turn_lock:
            return str(getattr(self, "_pdk_room_id", "") or "")

    def pdk_set_room_id(self, rid: str, by_robot: str = "") -> None:
        """记录房间号（房主建房成功后调用）。"""
        _rid = str(rid or "").strip()
        if not _rid:
            return
        with self._turn_lock:
            if str(getattr(self, "_pdk_room_id", "") or "") == _rid:
                return
            self._pdk_room_id = _rid
            # 换房间 → 座位可能整体重排，之前学到的下家映射作废
            self._pdk_next = {}
            self._pdk_hands = {}
        logger.info("[跑得快] 房间号 = %s（%s 建房）", _rid, by_robot or "-")

    def pdk_clear_room_id(self) -> None:
        """清空房间号（新房间/回大厅时）。"""
        with self._turn_lock:
            self._pdk_room_id = ""

    def pdk_room_owner(self) -> str:
        """谁负责建房：优先结算方（房主），否则执行区第一台。"""
        _a = str(getattr(self, "_settle_actor", "") or "")
        if _a:
            return _a
        try:
            _pool = sorted(self._exec)
        except Exception:
            _pool = []
        return _pool[0] if _pool else ""

    # ---- 跑得快：动态学习下家（用户 12-17）----
    #
    # 座位顺序**不固定**：房间重排、有人掉线重进都会换位，
    # 硬编码「下家 = right」会指错人 —— 实测把 15 张的那台当成下家，
    # 漏掉真正报单的对手 → 出小牌被游戏直接拒绝。
    #
    # 学的方法（对齐参考实现 `AI_robot/_run.py:395-417`）：
    #   **X 出牌成功后，下一个被问询（follow/cannot）的机器人就是 X 的下家。**
    def pdk_turn_gen(self) -> int:
        """问询轮次号（每有一手牌上桌 +1），用于「同一轮只学一次」。"""
        with self._turn_lock:
            return int(getattr(self, "_pdk_turn_gen", 0))

    def pdk_next_of(self, player: str) -> str:
        """学到的 `player` 的下家 robot_id；未知返回 ""。"""
        with self._turn_lock:
            _m = getattr(self, "_pdk_next", None) or {}
            return str(_m.get(str(player or ""), "") or "")

    def pdk_learn_next(self, player: str, nxt: str) -> bool:
        """记录「player 的下家 = nxt」。返回 True 表示学到了新信息。"""
        _p, _n = str(player or ""), str(nxt or "")
        if not _p or not _n or _p == _n:
            return False
        with self._turn_lock:
            _m = getattr(self, "_pdk_next", None)
            if _m is None:
                _m = {}
                self._pdk_next = _m
            _old = str(_m.get(_p, "") or "")
            if _old == _n:
                return False
            _m[_p] = _n
        if _old:
            logger.info("[跑得快][学习] %s 的下家 %s → %s（座位已刷新）",
                        _p, _old, _n)
        else:
            logger.info("[跑得快][学习] %s 的下家 = %s", _p, _n)
        return True

    def pdk_clear_next(self) -> None:
        """清空下家映射（换房间时座位可能整体重排）。"""
        with self._turn_lock:
            self._pdk_next = {}

    def pdk_set_hand_count(self, robot_id: str, n: int) -> None:
        """上报本机剩余手牌数（供别人算「下家剩几张」用）。

        参考实现是一个进程同时握着两家的手牌；本应用每台只看得见自己，
        所以要让「学到的下家」真正可用，必须把张数上报到调度器。
        """
        try:
            _rid = str(robot_id or "")
            if not _rid:
                return
            with self._turn_lock:
                _m = getattr(self, "_pdk_hands", None)
                if _m is None:
                    _m = {}
                    self._pdk_hands = _m
                _m[_rid] = int(n)
        except Exception:
            pass

    def pdk_hand_count(self, robot_id: str):
        """取某台上报的手牌数；没上报过返回 None。"""
        with self._turn_lock:
            _m = getattr(self, "_pdk_hands", None) or {}
            return _m.get(str(robot_id or ""))

    def pdk_clear_hand_counts(self) -> None:
        """清空手牌数上报（新一局/换房间）。"""
        with self._turn_lock:
            self._pdk_hands = {}

    @property
    def pdk_step_lock(self):
        """跑得快出牌流程的串行锁（用户 11-13）。

        扑克问询由游戏驱动，三台机器人会各自独立探测 →
        同一时刻都在执行出牌流程，日志交错、操作互相干扰
        （实测「机器人1 问询期间出现其他机器人日志」）。
        用一把全局锁保证同一时刻只有一台在跑出牌逻辑。
        """
        lock = getattr(self, "_pdk_step_lock_obj", None)
        if lock is None:
            import threading as _th
            lock = _th.Lock()
            self._pdk_step_lock_obj = lock
        return lock

    def pdk_set_last_play(self, play, by_robot: str = "") -> None:
        """记录全场**最近一手牌**（Play 对象），供所有机器人判断接牌。"""
        _learn = ("", "")
        with self._turn_lock:
            self._pdk_last_play = play
            self._pdk_last_by = by_robot or ""
            self._pdk_turn_gen = int(getattr(self, "_pdk_turn_gen", 0)) + 1
            # **动态学习下家**（用户 12-17）：X 出牌后，**第一个行动的人**
            # （先出手 or 先点「不要」）就是 X 的下家。
            # 这里是「上一个人出的牌还没人响应，另一个机器人就出牌了」的情形。
            _prev = str(getattr(self, "_pdk_pending_from", "") or "")
            if _prev and by_robot and _prev != by_robot:
                _learn = (_prev, by_robot)
            self._pdk_pending_from = by_robot or ""
            self._turn_lock.notify_all()
        if _learn[0]:
            self.pdk_learn_next(_learn[0], _learn[1])
        logger.info("[跑得快] 最近一手牌由 %s 打出：%s",
                    by_robot or "-", play)

    def pdk_last_play(self):
        """取全场最近一手牌（Play 对象）；None 表示当前是首出。"""
        with self._turn_lock:
            return getattr(self, "_pdk_last_play", None)

    def pdk_last_player(self) -> str:
        """最近一手牌是哪台机器人打的。"""
        with self._turn_lock:
            return str(getattr(self, "_pdk_last_by", "") or "")

    def pdk_pass_count(self) -> int:
        """本轮连续「不要」的次数（用于判断是否轮转回上一手出牌者）。"""
        with self._turn_lock:
            return int(getattr(self, "_pdk_pass_count", 0) or 0)

    def pdk_add_pass(self, by_robot: str = "") -> int:
        """累计一次「不要」，返回累计次数。

        `by_robot` 用来**学习下家**（用户 12-17）：X 出牌后，第一个点
        「不要」的人就是 X 的下家。游戏是按座位顺序逐个问询的，所以
        「上一手之后第一个行动的人」一定就是出牌者的下家 —— 这比看
        `pdk_state()==follow` 可靠得多（三台并发读控件树时，
        非本回合的残留操作区节点会让没被问询的机器人也报 follow，
        实测出现过「robot_3 的下家」在两台之间反复横跳）。
        """
        _learn = ("", "")
        n = 0
        with self._turn_lock:
            self._pdk_pass_count = int(
                getattr(self, "_pdk_pass_count", 0) or 0) + 1
            n = self._pdk_pass_count
            _prev = str(getattr(self, "_pdk_pending_from", "") or "")
            if _prev and by_robot and _prev != by_robot:
                _learn = (_prev, by_robot)
                self._pdk_pending_from = ""      # 这一轮已经学完
        if _learn[0]:
            self.pdk_learn_next(_learn[0], _learn[1])
        return n

    def pdk_reset_pass(self) -> None:
        """有人出牌 → 重置「不要」计数（新一轮开始）。"""
        with self._turn_lock:
            self._pdk_pass_count = 0

    def record_meld_interrupt(self, robot_id: str) -> None:
        """有人碰/杠/胡 → **打断**出牌顺序，从该机器人开始问询。

        用户需求（16:23）："某个玩家碰杠胡，可以打断，从该玩家开始问询"。
        """
        if not robot_id:
            return
        with self._turn_lock:
            # **新一圈**（用户 12-01）：碰杠胡也是牌局推进 → 重置一圈
            self._ask_circle_seen = set()
            # 从顺序里摘掉该机器人，再插到最前
            if robot_id in self._play_order:
                self._play_order.remove(robot_id)
            self._play_order.insert(0, robot_id)
            self.mark_global_action()
            # **麻将默认问询顺序已定 → 禁止按 _play_order 重排轮转队列**
            # （用户 12-23：庄对的下家必须是庄上，4 人严格
            #  庄→庄下→庄对→庄上→庄）。碰/杠/胡打断时只把该机器人
            #  提到队首、其余保持身份顺序，绝不能让循环节分析把
            #  _default_play_order 冲掉（实测 16:24:45 碰牌后队列变成
            #  [robot_2,robot_1,robot_3,robot_4]，庄对 robot_1 的下家
            #  错成庄下 robot_2 而非庄上 robot_3）。
            if not getattr(self, "_default_play_order", None):
                self._reorder_turn_queue_locked()
            # **打断必须真的从该机器人开始**（用户 16:23 / 11-12）：
            # `_reorder_turn_queue_locked` 是按循环节重排的，会把队首还原成
            # 循环起点，插队效果丢失（实测 r2 碰杠后队首仍是 r1）。
            # 这里直接把该机器人提到队首，其余保持相对顺序。
            if robot_id in self._turn_queue:
                rest = [r for r in self._turn_queue if r != robot_id]
                self._turn_queue = [robot_id] + rest
                self._turn_lock.notify_all()
        logger.info("机器人 %s 碰/杠/胡，打断问询顺序，从它开始",
                    robot_id)

    def _reorder_turn_queue_locked(self) -> None:
        """按实际出牌顺序，把问询队列排成**稳定的循环**（需持有 _turn_lock）。

        用户需求（11-12）：
          「所有机器人都问询成功（有请出牌）、无碰杠胡时，调整基础问询顺序。」
          例：实际轮转是 1 → 3 → 2 → 1（...），
              则基础问询顺序固定为 **1 → 3 → 2** 循环。

        **关键约束**（用户 11-12 实测踩坑）：
          刚出过牌的机器人**不能排在队首**。出牌后牌权已交给下一家，
          它若仍在队首会立刻再次探测 → 本机已无「请出牌」→ 让出轮次
          → 队列又转回它 → 三台互相让、谁也出不了牌（日志里的死循环）。

        实现：
          ① 从 `_play_order` 提取最短循环节，得到理想顺序；
          ② 把**最后出牌者**移到队尾（轮次交给下一位）；
          ③ 未参与出牌的机器人补在后面。
        """
        if not self._play_order:
            return
        order = [r for r in self._play_order if r in self._exec]
        if not order:
            return
        # ① 提取循环节（最短重复周期；至少 2 个完整周期才认定）
        cycle = None
        n = len(order)
        for p in range(1, n + 1):
            if n < p * 2:
                break
            tail = order[-p:]
            prev = order[-p * 2:-p]
            if tail == prev:
                cycle = tail
                break
        if cycle:
            seen = set()
            base = []
            for rid in cycle:
                if rid not in seen:
                    seen.add(rid)
                    base.append(rid)
        else:
            # ② 未成循环：按"最近一次出现"排序（旧行为）
            last_idx = {}
            for i, rid in enumerate(order):
                last_idx[rid] = i
            base = sorted((r for r in self._exec if r in last_idx),
                          key=lambda r: last_idx[r])
        # ③ **最后出牌者不能占队首**：牌权已交给下一家。
        #    即使只有一个出牌者（base 只有 1 个），也要把它排到
        #    其余未出牌机器人之后，否则它立刻再次探测 → 本机已无
        #    「请出牌」→ 让出轮次 → 队列又转回它 → 死循环空转。
        _last = order[-1]
        _others = [r for r in self._exec if r != _last]
        if _last in base:
            base = [r for r in base if r != _last]
        base = base + _others if not base else base + [
            r for r in _others if r not in base]
        # 把最后出牌者放到最末尾
        if _last not in base:
            base.append(_last)
        new_q = base
        if new_q and new_q != self._turn_queue:
            self._turn_queue = new_q
            self._turn_lock.notify_all()
        # **诊断**（用户 16:00）：robot_3(庄家) 没被问询出牌。
        # 打印重排后的轮转队列 + _play_order + _exec，定位庄家为何被排除。
        import logging as _lg
        _lg.getLogger(__name__).info(
            "[诊断/轮转] 重排队列=%s | _play_order=%s | _exec=%s",
            new_q, self._play_order[-8:], list(self._exec))

    # ------------------------------------------------------------------
    # 麻将默认问询顺序（用户 12-01）
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 调查员（用户 12-01）：手动指定、只判定不操作
    # ------------------------------------------------------------------

    def set_checker(self, robot_id: str) -> bool:
        """**手动指定调查员**（用户 12-01）：全局只能有 1 台。

        调查员**不绑定设备**（设备已被参与者占用），只做两件事：
          ① 汇总各机器人上报的界面判定 → 广播全局状态
          ② 阶段收齐后宣布进入下一阶段
        它**不出牌/不碰杠胡**（旁观者）。

        Args:
            robot_id: 调查员机器人 id（空串 = 取消指定）

        Returns: True 表示设置成功。
        """
        with self._notify_cv:
            if not robot_id:
                self._checker = None
                self._checker_only = ""
                self._notify_gen += 1
                self._notify_cv.notify_all()
                return True
            r = self._robots.get(robot_id)
            if r is None:
                return False
            # **全局只能有 1 台** → 取消其他机器人的调查员身份
            for _rid, _rob in self._robots.items():
                if _rid != robot_id and getattr(_rob, "is_checker_only", False):
                    _rob.is_checker_only = False
            r.is_checker_only = True
            # **指定调查员 → 必须释放设备占用**（用户 12-17）：
            # 调查员不绑定设备，但原来只把 `robot.emulator_indexes` 清空，
            # `_emulator_owner[idx]` 仍指着它 → 之后别的机器人切到这台设备
            # 一律报「模拟器 [-1] 已被其他机器人占用」（实测 19:05:16）。
            try:
                if list(getattr(r, "emulator_indexes", None) or []):
                    self.set_robot_emulators(robot_id, [])
            except Exception as e:
                logger.warning("释放调查员 %s 的设备占用失败：%s", robot_id, e)
            self._checker = robot_id
            self._checker_only = robot_id
            # 调查员不参与对局 → 移出执行区
            if robot_id in self._exec:
                self._exec.remove(robot_id)
            if robot_id not in self._standby:
                self._standby.append(robot_id)
            self._rebuild_turn_queue()
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("调查员已指定：%s（只判定不操作）", robot_id)
        return True

    def checker_only(self) -> str:
        """当前调查员 robot_id（空串 = 无）。"""
        return getattr(self, "_checker_only", "") or ""

    def is_checker_only(self, robot_id: str) -> bool:
        """该机器人是否是调查员（旁观者）。"""
        return bool(getattr(self, "_checker_only", "")) and \
            self._checker_only == robot_id

    def report_screen(self, robot_id: str, screen: str,
                      buttons=None) -> None:
        """**各机器人上报本机界面判定**（用户 12-01）。

        调查员据此汇总全场状态（替代"调查员单机全设备扫描"——
        Poco 模式下调查员扫不到别的设备）。

        Args:
            robot_id: 上报者
            screen: 界面标识（如 "settle_continue"）
            buttons: 该界面上的可点按钮集合（可选）
        """
        if not robot_id or not screen:
            return
        with self._notify_cv:
            self._screen_reports[robot_id] = {
                "screen": screen,
                "buttons": set(buttons or ()),
                "ts": time.time(),
            }
            self._notify_gen += 1
            self._notify_cv.notify_all()

    def screen_reports(self) -> Dict[str, dict]:
        """各机器人最近一次上报（robot_id → 报告）。"""
        return dict(self._screen_reports)

    def clear_screen_reports(self) -> None:
        """清空上报（新一局/新大局时）。"""
        with self._notify_cv:
            self._screen_reports = {}

    def _reset_baoting_for_new_round(self) -> None:
        """**新一局（庄家轮换）→ 报听状态作废**（用户 12-30 实测 11:05）。

        1.6.11 的「身份变化 → 清空顺序重算」只清了 `_default_play_order`
        和 `_mj_roles`，**没清报听状态**：
          · `_baoting_done=True` / `_baoting_has=True` 还是上一局的；
          · `_maybe_finalize_order` 每次都走「有人报听 → set_baoting_play_order」
            → 只设 `_turn_queue`（报听闲家优先），**永远不设 `_default_play_order`**；
          · 门控2 `_order_ok = bool(_default_play_order)` 恒 False →
            每步刷「有人报听，进入报听问询」+「卡在问询顺序未就绪」→ 死循环。
        所以清顺序时必须一并把报听状态清掉，让 `_maybe_finalize_order`
        走「无人报听 → set_default_play_order」把顺序建起来。
        """
        try:
            self._baoting_check_pending = False
            self._baoting_has = None
            self._baoting_done = False
            self._baoting_reports = {}
            self._baoting_dealer = ""
            self._baoting_phase_active = False
            self._baoting_xianjia = set()
            self._baoting_asked = set()
            self._baoting_role_names = {}
        except Exception:
            pass

    def report_mj_role(self, robot_id: str, role: str) -> bool:
        """上报本机的麻将身份（庄家/下家/对家/上家）。

        身份收齐 + 报听检测结果都就绪后，由 _maybe_finalize_order 设顺序
        （用户 12-07：报听有无由庄家本机检测请出牌决定，不再走 BaoJiao2）。

        Args:
            robot_id: 机器人 id
            role: "dealer"/"down"/"up"/"up2"（见 mj_banker_side）

        Returns: True 表示身份已记录。
        """
        if not robot_id or not role:
            return False
        with self._turn_lock:
            _old_role = self._mj_roles.get(robot_id, "")
            self._mj_roles[robot_id] = role
            # **庄家轮换 → 旧问询顺序作废**（用户 12-29 实测）：每小局庄家轮换，
            #   所有机器人相对位置都变了；旧顺序（庄家→庄下→庄对→庄上）失效。
            if _old_role and _old_role != role:
                self._default_play_order = []
                self._mj_roles = {robot_id: role}
                self._mj_order_gave_up = False
                self._mj_roles_ts = 0.0
                self._mj_dealer_ts = 0.0
                # **报听状态一并清**（用户 12-30 实测 11:05）：否则荣昌系
                #   会一直走「有人报听」分支，`_default_play_order` 永远建不起来。
                self._reset_baoting_for_new_round()
                logger.info("[顺序] %s 身份变化 %s → %s → 清空重算",
                            robot_id, _old_role, role)
            # **顺序是用不完整身份建的 → 补报后重算**（用户 12-29 实测）：
            #   庄家轮换后只收到 3 个身份就先定了顺序（第 4 台被追加到末尾，
            #   位置不对）→ 第 4 台补报身份时清空重算一次。
            try:
                if getattr(self, "_default_play_order", None):
                    _parts_p = self._participants()
                    if _parts_p and (set(_parts_p) - set(self._mj_roles.keys())):
                        self._default_play_order = []
                        self._mj_order_gave_up = False
                        self._mj_roles_ts = 0.0
                        self._mj_dealer_ts = 0.0
                        logger.info("[顺序] 身份补报（%s=%s）→ 清空重算",
                                    robot_id, role)
            except Exception:
                pass
            # **参与者/身份变化 → 旧问询顺序作废**（用户 12-29 实测 4 人局）：
            #   2 人局时定的 `_default_play_order`（robot_2 → robot_1）在切到
            #   4 人局后不会重算 → 新加入的 robot_3 / robot_4 永远
            #   「本机非问询目标」→ 真机（手机）看着像"识别不了"。
            try:
                _dflt = list(getattr(self, "_default_play_order", None) or [])
                if _dflt and robot_id not in _dflt:
                    self._default_play_order = []
                    logger.info(
                        "[顺序] 新成员 %s（%s）加入 → 清空旧顺序（%d 人）重算",
                        robot_id, role, len(_dflt))
            except Exception:
                pass
        self._maybe_finalize_order()
        return True

    def start_silent_watchdog(self) -> None:
        """启动**静默看门狗**（用户 12-23）。

        某台机器人超过 45 秒没走完一次 step（`_last_step_ts` 不再更新），
        就把它所在线程的调用栈打进日志 —— 用于定位"完全静默、零日志"
        的阻塞点（实测 11:36–11:37 机器人2 全程无日志，只能靠栈定位）。
        同一台 60 秒内最多报一次。栈压成一行，便于日志过滤。
        """
        if getattr(self, "_silent_wd_thread", None) is not None:
            return

        def _loop() -> None:
            _last = {}
            while True:
                time.sleep(15.0)
                try:
                    frames = sys._current_frames()
                except Exception:
                    continue
                for rid, rob in list(self._robots.items()):
                    lp = getattr(rob, "_loop", None)
                    if lp is None:
                        continue
                    try:
                        if not lp.isRunning():
                            continue
                    except Exception:
                        continue
                    ts = float(getattr(lp, "_last_step_ts", 0.0) or 0.0)
                    if not ts:
                        continue
                    age = time.time() - ts
                    if age < 45.0:
                        continue
                    if time.time() - _last.get(rid, 0.0) < 60.0:
                        continue
                    _last[rid] = time.time()
                    f = frames.get(lp.ident)
                    if f is None:
                        stack = "(取不到线程栈)"
                    else:
                        stack = " << ".join(
                            "%s:%s" % (fr.f_code.co_filename.split(
                                "new-robot")[-1], fr.f_lineno)
                            for fr in traceback.extract_stack(f)[-6:])
                    logger.warning(
                        "[静默看门狗] %s 已 %.0f 秒未完成 step，栈：%s",
                        rob.name, age, stack)

        t = threading.Thread(target=_loop, name="silent-watchdog",
                             daemon=True)
        t.start()
        self._silent_wd_thread = t
        logger.info("静默看门狗已启动（45 秒无 step 即打印线程栈）")

    def note_phase_first_report(self, phase: str) -> None:
        """记录某阶段**第一个**上报时刻（用户 12-23）。

        调查员据此在 5 秒后向仍未上报的玩家定向通知"当前阶段"。
        """
        if not phase:
            return
        try:
            with self._notify_cv:
                d = getattr(self, "_phase_first_report", None)
                if not isinstance(d, dict):
                    d = {}
                    self._phase_first_report = d
                d.setdefault(phase, time.time())
        except Exception:
            pass

    def phase_reported_set(self, phase: str) -> set:
        """某阶段**已上报**的机器人集合。

        准备阶段以 `_ready_state`（`mark_ready` 记录，`_report_ready` 走的就是
        这条）为准，并并入 `_ready_done`；换三张/定缺看 `_stage_done_reports`。
        """
        if phase == "ready":
            _ok = set(rid for rid, v in (getattr(
                self, "_ready_state", {}) or {}).items() if v)
            return _ok | set(getattr(self, "_ready_done", set()) or set())
        if phase == "baoting":
            # 报听检查阶段：N = 对局人数（含庄家上报身份）
            return self.baoting_done_ids()
        reps = getattr(self, "_stage_done_reports", None) or {}
        try:
            return set(reps.get(phase, set()) or set())
        except Exception:
            return set()

    def phase_prompt_targets(self, phase: str, wait: float = 5.0) -> list:
        """第一个上报满 wait 秒后，仍未上报、且尚未被催过的参与者。"""
        try:
            with self._notify_cv:
                d = getattr(self, "_phase_first_report", None) or {}
                ts = float(d.get(phase, 0.0) or 0.0)
                if not ts or (time.time() - ts) < wait:
                    return []
                need = (set(self._participants())
                        - self.phase_reported_set(phase))
                pr = getattr(self, "_phase_prompted", None)
                if not isinstance(pr, dict):
                    pr = {}
                    self._phase_prompted = pr
                asked = pr.setdefault(phase, set())
                return sorted(need - asked)
        except Exception:
            return []

    def note_phase_prompt(self, phase: str, robot_id: str) -> None:
        """记录已向某台推送"当前阶段"通知，并挂一条待它自取的通知。"""
        try:
            with self._notify_cv:
                pr = getattr(self, "_phase_prompted", None)
                if not isinstance(pr, dict):
                    pr = {}
                    self._phase_prompted = pr
                pr.setdefault(phase, set()).add(robot_id)
                q = getattr(self, "_phase_prompt_for", None)
                if not isinstance(q, dict):
                    q = {}
                    self._phase_prompt_for = q
                q[robot_id] = phase
        except Exception:
            pass

    def take_phase_prompt(self, robot_id: str) -> str:
        """取出（并清除）推给本机的"当前阶段"通知；无则返回空串。"""
        try:
            with self._notify_cv:
                q = getattr(self, "_phase_prompt_for", None) or {}
                return str(q.pop(robot_id, "") or "")
        except Exception:
            return ""

    def begin_baoting_check(self) -> None:
        """换三张全部完成 → 进入报听检查过渡态（用户 12-07）。

        过渡态期间所有机器人不发 "step 开始"，等庄家本机检测请出牌 +
        身份收齐后，由 _maybe_finalize_order 设顺序并结束过渡态。
        """
        with self._turn_lock:
            self._baoting_check_pending = True
            self._baoting_has = None
            # 进入时间（超时兜底用，用户 12-16）
            self._baoting_check_ts = time.time()
            # **闲家上报表**（用户 12-21）：
            #   robot_id -> (是否有报听按钮, 是否已点击)
            self._baoting_reports = {}
            self._baoting_done = False
            # 庄家 robot_id（由 report_baoting_result 带入，闲家集合用它算）
            self._baoting_dealer = ""
        logger.info("全部换三张完成，进入报听检查")

    def report_baoting_result(self, has_baoting: bool,
                              dealer_id: str = "") -> None:
        """庄家本机检测「请出牌」结果广播（用户 12-07，方案A）。

        Args:
            has_baoting: True=庄家无请出牌（有报听阶段）；
                         False=庄家有请出牌（无报听阶段）。
            dealer_id: **上报者（庄家）的 robot_id**（用户 12-21）。
                闲家集合 = 执行区 − 庄家。原来只能靠 `_mj_roles` 里的
                `dealer` 反推，但 `_mj_roles` 会被新大局 `clear_mj_roles()`
                清空、且对局中 `mj_banker_side()` 经常读不到庄家 →
                闲家集合恒为空 → `_ok=bool(空)=False` → 过渡态永不放行
                （实测「闲家上报 (1,1) 但 pending 一直 True」）。
                现在由庄家上报时直接带上自己的 id，不再靠猜。
        """
        with self._turn_lock:
            self._baoting_has = has_baoting
            if dealer_id:
                self._baoting_dealer = dealer_id
            if not has_baoting:
                # **① 庄家有请出牌 → 本局无闲家可报听**（用户 12-21 规则）：
                #   不进入报听检查，直接结束过渡态，庄家开始出牌。
                self._baoting_check_pending = False
                self._baoting_done = True
            elif self.baoting_all_done():
                # **庄家最后一个上报**（用户 12-23 严格收齐）：
                #   庄家一报，n/n（含庄家）就齐了 → 立刻结束报听检查阶段。
                self._baoting_check_pending = False
                self._baoting_done = True
        if not has_baoting:
            logger.info("报听检查：庄家有请出牌 → 本局无闲家可报听，庄家直接出牌")
        self._maybe_finalize_order()

    def _baoting_xianjia_ids(self) -> list:
        """参与本局的所有闲家 robot_id（参与者 − 庄家）。

        参与者 = `_mj_roles` 已上报身份的 ∪ `_exec` 执行区。
        庄家来源按优先级：
          ① `_baoting_dealer` —— 庄家上报报听结果时自带 id，**最可信**；
          ② `_mj_roles` 里的 `dealer`。

        **两处历史坑**（用户 12-21 实测「闲家上报 (0,0) 但 pending 一直 True」）：
        1. 原来只认 `_mj_roles` 的 dealer —— 对局中 `mj_banker_side()` 常读不到
           庄家、`_mj_roles` 还会被 `clear_mj_roles()` 清空 → 集合恒空。
        2. 后来改成"`_baoting_dealer` 不在 `_exec` 里就作废"——
           而 `_exec` 可能只含 1 台（恢复配置时执行区只剩 1 台的老问题）
           → 庄家 id 被丢弃 → 集合又恒空。
        现在：**庄家 id 不再依赖 `_exec` 校验**，参与者取两者并集。
        """
        try:
            _dealer = str(getattr(self, "_baoting_dealer", "") or "")
            if not _dealer:
                for rid, role in (self._mj_roles or {}).items():
                    if role == "dealer":
                        _dealer = rid
                        break
            if not _dealer:
                return []
            _all = (set((self._mj_roles or {}).keys())
                    | set(self._exec or [])
                    | set(getattr(self, "_baoting_reports", {}) or {}))
            _all.discard(_dealer)
            return sorted(_all)
        except Exception:
            return []

    def mark_hu(self, robot_id: str) -> None:
        """记录本局**已胡牌**的机器人（用户 12-21 playing→结算 判定规则①）。"""
        if not robot_id:
            return
        try:
            with self._turn_lock:
                self._hu_players.add(robot_id)
        except Exception:
            pass

    def mark_asked_no_action(self, robot_id: str) -> None:
        """记录本局**被问询过、且无操作、无【请出牌】**的机器人
        （用户 12-21 判定规则②：牌堆摸完）。

        同时记录**时刻**（用户 12-24）：规则②要求是"同一圈"的结论，
        超出窗口的旧记录不算数（否则早先某一轮的空问询会一直算数）。
        """
        if not robot_id:
            return
        try:
            with self._turn_lock:
                self._no_action_asked.add(robot_id)
                self._no_action_asked_ts[robot_id] = time.time()
        except Exception:
            pass

    def mark_deck_zero(self, robot_id: str = "") -> bool:
        """上报「牌堆为 0」**事实**（用户 12-24）。

        规则②「未胡牌玩家均被问询但无操作」**必须**牌堆真为 0 才成立；
        读不到牌堆就不判规则②（宁可等，也不误判进结算）。
        """
        with self._turn_lock:
            self._deck_zero_seen = True
            self._deck_zero_ts = time.time()
            self._deck_zero_by = robot_id or ""
        return True

    def deck_zero_seen(self, within: float = 20.0) -> bool:
        """是否**近期**有机器人报过「牌堆为 0」。"""
        try:
            if not getattr(self, "_deck_zero_seen", False):
                return False
            _ts = float(getattr(self, "_deck_zero_ts", 0.0) or 0.0)
            if within > 0 and _ts > 0 and (time.time() - _ts) > within:
                return False
            return True
        except Exception:
            return False

    def no_action_fresh_ids(self, window: float = 20.0) -> set:
        """**窗口内**被问询过且无操作的机器人集合（规则②用）。"""
        _out = set()
        _now = time.time()
        try:
            for _rid, _ts in (getattr(self, "_no_action_asked_ts", {})
                              or {}).items():
                if _ts > 0 and (window <= 0 or (_now - _ts) <= window):
                    _out.add(_rid)
        except Exception:
            return set()
        return _out

    def note_big_settle(self) -> int:
        """记一次**大局结算**（用户 12-21 验收口径）。

        Returns: 本进程累计完成的大局数。

        用途：连续 10 个大局的稳定性验收，日志里直接打
        「【统计】第 N 个大局完成」，不靠猜。
        """
        try:
            with self._turn_lock:
                self._big_settle_n = int(
                    getattr(self, "_big_settle_n", 0) or 0) + 1
                return self._big_settle_n
        except Exception:
            return 0

    def big_settle_count(self) -> int:
        """本进程累计完成的大局数。"""
        return int(getattr(self, "_big_settle_n", 0) or 0)

    def clear_playing_tracking(self) -> None:
        """新一局 → 清空 playing 阶段的胡牌/无操作统计。"""
        try:
            with self._turn_lock:
                self._hu_players = set()
                self._no_action_asked = set()
        except Exception:
            pass

    def playing_finished(self, deck_zero: bool = False) -> bool:
        """**playing 阶段是否已结束**（用户 12-21 规则）。

        ① **胡牌人数 = 参与对局人数 − 1** → 结束。
           例：胡牌人数 3、对局人数 4 → 胡到 3 家即 playing 结束、进入结算；
           对局人数 2 → 胡 1 家即结束。
        ② **未胡牌玩家均被问询、但都无操作、无【请出牌】** → 牌堆摸完 →
           playing 结束、进入结算。

        Args:
            deck_zero: 是否**牌堆真为 0**。规则②的**硬条件**（用户 12-24
                实测误判 815 次）：原来只要"都问询过且无操作"就算摸完，
                而定向问询下轮次没到本台时也会被记进去 → 正常对局被误判
                进结算。读不到牌堆（False）时**只**按规则①判定。

        口径：参与人数用 `_participants()`（有设备且非调查员），
        与 `_hu_players` / `_no_action_asked` 一致（用户 12-24）。
        """
        try:
            with self._turn_lock:
                _part = len(self._participants())
                if not _part:
                    return False
                _hu = len(self._hu_players)
                if _hu >= _part - 1:
                    return True
                _wei = _part - _hu
                if _wei <= 0:
                    return False
                if not deck_zero:
                    return False
                # **未胡牌玩家**（胡牌的不算）必须都被问询过且无操作
                _alive = set(self._participants()) - set(self._hu_players)
                _noact = self.no_action_fresh_ids(self._no_action_window)
                return bool(_alive) and _alive.issubset(_noact)
        except Exception:
            return False

    def playing_finished_reason(self) -> str:
        """playing 结束的原因（用于日志）。"""
        try:
            with self._turn_lock:
                _part = len(self._exec or [])
                _hu = len(self._hu_players)
                if _part and _hu >= _part - 1:
                    return "胡牌 %d 家（对局 %d 家）→ 胡牌人数=参与人数-1" % (
                        _hu, _part)
                return "未胡牌玩家均已问询且无操作无【请出牌】→ 牌堆摸完"
        except Exception:
            return ""

    def note_baoting_dealer(self, dealer_id: str) -> None:
        """补记庄家 robot_id（幂等）。

        `report_baoting_result()` 只会在**第一次**（`_baoting_has is None`）
        被调用；如果庄家早就上报过，`_baoting_dealer` 可能还是空的，
        闲家集合就永远算不出来 → 过渡态卡死。所以庄家每轮都可以补记一次。
        """
        if not dealer_id:
            return
        try:
            with self._turn_lock:
                self._baoting_dealer = dealer_id
        except Exception:
            pass

    def report_baoting_state(self, robot_id: str,
                             has_btn: bool, clicked: bool) -> None:
        """**闲家上报**（用户 12-21 规则③）：(是否有报听按钮, 是否已点击)。

        · 无报听玩家：只有 (0,0) 一种，即通过；
        · 有报听玩家：必须 (1,1) 才通过；(1,0) 表示有按钮但没点 → 不通过，
          推送待办通知该机器人去点。
        · **(0,1) 归一化为 (1,1)**：报听按钮点完就消失，机器人只能看到
          "已点击但当前没按钮"，按用户规则这是"有报听且已点"。
        全部闲家通过 → 结束过渡态，庄家开始出牌。
        """
        # **归一化**：能点过报听就一定出现过报听按钮 → (0,1) 视作 (1,1)
        if clicked and not has_btn:
            has_btn = True
        with self._turn_lock:
            self._baoting_reports[robot_id] = (bool(has_btn), bool(clicked))
            _xj = self._baoting_xianjia_ids()
            _pending_click = []
            for rid in _xj:
                rep = self._baoting_reports.get(rid)
                if rep is None:
                    continue
                hb, ck = rep
                if hb and not ck:          # 有报听按钮却没点 → 未通过
                    _pending_click.append(rid)
            # **严格收齐（用户 12-23）**：报听检查阶段 n/n（N=对局人数，
            #   含庄家上报身份）全部完成才结束；不再用"只看闲家"的口径。
            _ok = self.baoting_all_done()
            if _ok:
                self._baoting_check_pending = False
                self._baoting_done = True
            _snapshot = dict(self._baoting_reports)
            _n = len(_xj)
        if _ok:
            logger.info("报听检查：所有闲家已通过 %s → 庄家开始出牌", _snapshot)
        else:
            # **诊断**（用户 12-21）：卡住时必须能一眼看到"该等谁"。
            # 实测多次死锁都是闲家集合算错/为空导致，光看 (0,0) 看不出来。
            logger.info(
                "报听检查：闲家上报 %s（%d/%d），待点击=%s | "
                "庄家=%s 执行区=%s 已上报身份=%s",
                _snapshot, len(_snapshot), _n, _pending_click,
                getattr(self, "_baoting_dealer", "") or "(未知)",
                list(self._exec or []),
                dict(self._mj_roles or {}))
            for rid in _pending_click:
                try:
                    self.push_robot_task(
                        rid, "报听", None,
                        "报听检查：你有「报听」按钮但还没点，请点击")
                except Exception:
                    pass
        self._maybe_finalize_order()

    def baoting_need_click(self, robot_id: str) -> bool:
        """该闲家是否"有报听按钮但还没点"。"""
        rep = (getattr(self, "_baoting_reports", None) or {}).get(robot_id)
        return bool(rep and rep[0] and not rep[1])

    def baoting_all_passed(self) -> bool:
        """所有闲家是否都已通过报听检查。"""
        return bool(getattr(self, "_baoting_done", False))

    def baoting_done_ids(self) -> set:
        """报听检查阶段**已完成**的机器人（用户 12-23 规则 3）。

        完成口径 = **对局人数 N**（不是只数闲家）：
          · 庄家：上报了「有无请出牌」（`_baoting_has is not None`）即完成；
          · 闲家：上报 `(有报听, 已点击)` 且 `有报听→必须已点击` 即完成。
        """
        _done = set()
        try:
            if getattr(self, "_baoting_has", None) is not None:
                _d = str(getattr(self, "_baoting_dealer", "") or "")
                if _d:
                    _done.add(_d)
            for rid, rep in (getattr(self, "_baoting_reports", None)
                             or {}).items():
                hb, ck = rep
                if (not hb) or ck:
                    _done.add(rid)
        except Exception:
            pass
        return _done

    def baoting_summary(self) -> tuple:
        """报听检查阶段汇总 (已完成, 对局人数, 还差几个)。"""
        _need = set(self._participants())
        _done = self.baoting_done_ids() & _need
        return (len(_done), len(_need), len(_need - _done))

    def baoting_all_done(self) -> bool:
        """报听检查阶段是否**全员完成**（N = 对局人数）。"""
        try:
            _need = set(self._participants())
            if not _need:
                return False
            return _need.issubset(self.baoting_done_ids())
        except Exception:
            return False

    def in_baoting_phase(self) -> bool:
        """当前是否处于**报听检查阶段**（用户 12-23 流程里的正式阶段）。"""
        return bool(getattr(self, "_baoting_check_pending", False))

    def _maybe_finalize_order(self) -> None:
        """身份收齐后设顺序（用户 12-07）。

        两种流程：
          · 荣昌系（_baoting_check_pending=True）：还需报听结果就绪，
            双条件（报听结果 + 身份收齐）满足 → 按结果设闲家优先/庄家优先顺序。
          · 非荣昌系（_baoting_check_pending=False）：身份收齐即设庄家优先顺序。
        """
        with self._turn_lock:
            # **已经定过就不要再算**（用户 12-17 实测 20:14）：
            # 身份齐了但 `set_default_play_order()` 因"没识别到庄家"返回 False
            # → `_default_play_order` 永远是空 → 每次上报都重算一遍，
            # 每秒刷 5 条「无人报听，进入对局」，牌局一动不动。
            if getattr(self, "_default_play_order", None):
                # **参与者变了 → 顺序作废重算**（用户 12-29 实测 4 人局）：
                #   2 人局时定的 `_default_play_order` 在切到 4 人局后不会重算
                #   → 新加入的 robot_3 / robot_4 永远「本机非问询目标」
                #   → 真机（手机）看着像"识别不了"。
                try:
                    _parts = self._participants()
                    if _parts and set(self._default_play_order) != set(_parts):
                        _n0 = len(self._default_play_order)
                        self._default_play_order = []
                        # **身份也重新收**（人数/座位/庄家都可能变了）
                        self._mj_roles = {}
                        self._mj_order_gave_up = False
                        self._mj_roles_ts = 0.0
                        self._mj_dealer_ts = 0.0
                        # 报听状态一并清（同身份变化分支）
                        self._reset_baoting_for_new_round()
                        logger.info(
                            "[顺序] 参与者变化（%d 人 → %d 人）→ 清空重算",
                            _n0, len(_parts))
                    else:
                        return
                except Exception:
                    return
            if getattr(self, "_mj_order_gave_up", False):
                return
            _need = set(self._exec)
            _have = set(self._mj_roles.keys()) & _need
            if len(_need) == 0:
                return
            # **已知庄家就别死等 `_exec` 收齐**（用户 12-17 实测 20:28）：
            # 这局 `_exec` 里只有 robot_2（另外两台在待命区），
            # 于是 `_have < _need` 判断失真 —— 第一次就拿着
            # `{'robot_2': 'down'}` 去生成顺序 → 没有 dealer → 放弃，
            # 牌局一动不动。现在：只要**已知庄家**，最多再等 2 秒收一下
            # 其他身份就生成顺序（缺席的会按"有设备的机器人"补到末尾）。
            _has_dealer = "dealer" in set(self._mj_roles.values())
            if not _has_dealer:
                # **没庄家就别急着生成**（否则必然 return False 直接放弃）
                _ts0 = float(getattr(self, "_mj_roles_ts", 0.0) or 0.0)
                if not _ts0:
                    self._mj_roles_ts = time.time()
                elif (time.time() - _ts0) > 15.0:
                    self._mj_order_gave_up = True
                    logger.warning(
                        "等庄家身份超时 15s → 本局不再重试问询顺序"
                        "（已上报：%s）", dict(self._mj_roles))
                return
            self._mj_roles_ts = 0.0
            _dts = float(getattr(self, "_mj_dealer_ts", 0.0) or 0.0)
            if not _dts:
                self._mj_dealer_ts = time.time()
                _dts = self._mj_dealer_ts
            _dealer_wait_ok = (time.time() - _dts) > 2.0
            if _have < _need and not _dealer_wait_ok:
                # **等身份超时要能放弃**（用户 12-17）：若 `_exec` 里有一台
                # 永远不上报（没连上 / 界面判不到），原来这里会永远 return，
                # 上层每步重复上报、牌局零推进。超过 15 秒就放弃并点名。
                _ts0 = float(getattr(self, "_mj_roles_ts", 0.0) or 0.0)
                if not _ts0:
                    self._mj_roles_ts = time.time()
                elif (time.time() - _ts0) > 15.0:
                    self._mj_order_gave_up = True
                    logger.warning(
                        "等身份上报超时 15s（缺 %s）→ 本局不再重试问询顺序",
                        sorted(_need - _have))
                return
            self._mj_roles_ts = 0.0
            _pending = getattr(self, "_baoting_check_pending", False)
            _has = getattr(self, "_baoting_has", None)
            if _pending and _has is None:
                # **超时兜底**（用户 12-16）：庄家可能因为
                # 界面判定不到 / 那一台没连上，永远不上报 →
                # _default_play_order 设不了 → _report_role_for_order
                # 无限重复上报（实测 13:45–13:50 跑了 1033 次，零出牌）。
                # 超过 12 秒还没结果 → 按「无人报听」继续，宁可少一次报听
                # 也不能整局卡死。
                _ts = float(getattr(self, "_baoting_check_ts", 0.0) or 0.0)
                if not _ts:
                    # **超时兜底的计时器可能压根没启动**（用户 12-17 实测）：
                    # `_baoting_check_pending` 为真但 `_baoting_check_ts` 是 0
                    # （没走过 `begin_baoting_check()`）→ 原来 `if _ts and ...`
                    # 永远不成立 → 这里每步 `return` → 顺序永远设不上，
                    # 上层每秒刷「麻将默认问询顺序已设置」（19:36 綦江麻将）。
                    # 第一次进来就补一个起始时间戳，让 12 秒兜底真正生效。
                    self._baoting_check_ts = time.time()
                    logger.info("报听检查缺少起始时间戳 → 补记，%d 秒后兜底",
                                12)
                if _ts and (time.time() - _ts) > 12.0:
                    self._baoting_check_pending = False
                    _pending = False
                    _has = False
                    logger.warning(
                        "报听检查超时 12s 未收到庄家结果 → 按「无人报听」继续")
                else:
                    return  # 荣昌流程：等庄家请出牌检测结果
            # 非荣昌（无过渡态）直接设；荣昌结果已定按结果设
            if _pending:
                # **有人报听 → 必须等所有闲家上报通过**（用户 12-21 规则③④）：
                #   庄家上报"本局进入报听检查"后，过渡态保持不结束，
                #   直到所有闲家上报 (0,0) / (1,1) 都通过 ——
                #   由 `report_baoting_state()` 结束时序态。
                if bool(_has) and not getattr(self, "_baoting_done", False):
                    return
                _has_baoting = bool(_has)
                self._baoting_check_pending = False
            elif getattr(self, "_baoting_done", False):
                # 过渡态已由闲家上报全部通过而结束 → 按庄家上报结果设顺序
                _has_baoting = bool(_has)
            else:
                _has_baoting = False
            _roles = dict(self._mj_roles)
        # 锁外设顺序（set_*_play_order 会重新拿 _turn_lock）
        if _has_baoting:
            logger.info("有人报听，进入报听问询")
            _ok = self.set_baoting_play_order(_roles)
        else:
            logger.info("无人报听，进入对局")
            _ok = self.set_default_play_order(_roles)
        if not _ok:
            # 只报一次，别刷屏；并把上报到的身份打出来，方便定位
            # （典型：没人识别成 dealer → 顺序永远设不上）。
            with self._turn_lock:
                self._mj_order_gave_up = True
            logger.warning(
                "身份已收齐但生成问询顺序失败（多半是没人识别到庄家）"
                "→ 本局不再重试。上报到的身份：%s", _roles)

    def clear_mj_roles(self) -> None:
        """新开大局 → 清空身份上报（重新判断庄家）。"""
        with self._turn_lock:
            self._mj_roles = {}
            # 新的大局 → 允许重新尝试生成顺序（1.5.105）
            self._mj_order_gave_up = False

    def set_default_play_order(self, role_map: Dict[str, str]) -> bool:
        """设置**麻将默认问询顺序**（按庄家身份 + 人数）。

        role_map: {robot_id: 身份}，身份取值：
          "dealer" = 庄家
          "down"   = 庄家下家
          "up"     = 庄家对家
          "up2"    = 庄家上家

        生成的循环（用户 12-01 确认）：
          4 人：庄 → 下 → 对 → 上
          3 人：庄 → 下 → 上
          2 人：庄 → 对

        说明：3 人局里"庄家上家"就是"庄家对家"的位置（对家=上家），
        所以 3 人顺序是 庄 → 下 → 上。

        Returns: True 表示设置成功。
        """
        if not role_map:
            return False
        _by_role = {}
        # 只有"确实登记过机器人"时才按 id 过滤；单测里 manager 可能是空的
        # （老测试直接用假 id），这时不过滤，保持旧行为。
        _known = set(self._robots.keys())
        for _rid, _role in role_map.items():
            # **不要用 `_exec` 过滤上报身份**（用户 12-17 实测 20:18）：
            # 机器人1 明明是 `dealer`，但它当时不在 `_exec`（在待命区）→
            # 被这里滤掉 → `_by_role` 里没有 dealer → 直接 return False →
            # 顺序永远设不上（日志：「身份已收齐但生成问询顺序失败……
            # 上报到的身份：{'robot_1': 'dealer', 'robot_2': 'down'}」）。
            # 上报上来的都是真实存在的机器人，只要它还在 _robots 里就算数。
            if not _known or _rid in _known:
                _by_role[_role] = _rid
        if "dealer" not in _by_role:
            return False
        # 人数按**实际上报身份的人数**算（`_exec` 可能只含一部分机器人）
        _n = len(_by_role) or len(self._exec)
        if _n >= 4:
            _seq = ["dealer", "down", "up", "up2"]
        elif _n == 3:
            _seq = ["dealer", "down", "up2"]
        elif _n == 2:
            _seq = ["dealer", "up"]
        else:
            _seq = ["dealer"]
        _order = []
        for _role in _seq:
            _rid = _by_role.get(_role)
            if _rid:
                _order.append(_rid)
        # 身份没识别全的（角色没匹配上）→ 按 _exec 顺序补到末尾
        # 同样要把"上报过身份但不在 _exec"的机器人补进来（见上面的说明）
        # **再加"有设备、参与对局"的机器人**（用户 12-17）：`_exec` 可能只含
        # 一两台（其余在待命区），漏掉的话那台永远轮不到出牌。
        _pool = list(role_map.keys()) + list(self._exec)
        try:
            for _r in self._robots.values():
                if (getattr(_r, "emulator_indexes", None)
                        and not getattr(_r, "is_checker_only", False)):
                    _pool.append(_r.id)
        except Exception:
            pass
        for _rid in _pool:
            if _rid not in _order and (not _known or _rid in _known):
                _order.append(_rid)
        if not _order:
            return False
        with self._turn_lock:
            self._default_play_order = list(_order)
            self._play_order = list(_order)
            self._turn_queue = list(_order)
            self._turn_owner = None
            self._turn_lock.notify_all()
        logger.info("麻将默认问询顺序已设置（%d 人）：%s",
                    _n, " → ".join(_order))
        return True

    def set_baoting_play_order(self, role_map: Dict[str, str]) -> bool:
        """设置**报听阶段问询顺序**（用户 12-07）：闲家优先，庄家不参与。

        报听阶段只问询闲家是否有报听（庄家不问报听）。
        闲家顺序：4人 下→对→上；3人 下→上；2人 对。
        全部闲家问完 = 报听结束 → 恢复正常顺序（庄家优先，
        见 release_turn 里的 note_baoting_asked 标记逻辑）。

        Returns: True 表示设置成功。
        """
        if not role_map:
            return False
        _by_role = {}
        for _rid, _role in role_map.items():
            if _rid in self._exec:
                _by_role[_role] = _rid
        if "dealer" not in _by_role:
            return False
        _dealer = _by_role.get("dealer")
        _n = len(self._exec)
        if _n >= 4:
            _seq = ["down", "up", "up2"]
        elif _n == 3:
            _seq = ["down", "up2"]
        elif _n == 2:
            _seq = ["up"]
        else:
            _seq = []
        _order = []
        _xianjia = set()
        for _role in _seq:
            _rid = _by_role.get(_role)
            if _rid:
                _order.append(_rid)
                _xianjia.add(_rid)
        # 补齐未匹配身份的（排除庄家，报听阶段不问庄家）
        for _rid in self._exec:
            if _rid not in _order and _rid != _dealer:
                _order.append(_rid)
                _xianjia.add(_rid)
        if not _order:
            return False
        # 问询日志用：robot_id -> 庄下/庄对/庄上（_ROLE_CN）
        _role_names = {}
        for _rid in _order:
            for _r, _rn in _ROLE_CN.items():
                if _by_role.get(_r) == _rid:
                    _role_names[_rid] = _rn
                    break
        with self._turn_lock:
            self._baoting_phase_active = True
            self._baoting_xianjia = _xianjia
            self._baoting_asked = set()
            self._baoting_role_names = _role_names
            self._turn_queue = list(_order)
            self._turn_owner = None
            self._turn_lock.notify_all()
        logger.info("有人报听，进入报听问询（闲家优先，庄家不问）：%s",
                    " → ".join(_order))
        return True

    def clear_baoting_phase(self) -> None:
        """新开大局 → 清除报听阶段状态（重新检测，用户 12-07）。"""
        with self._turn_lock:
            self._baoting_phase_active = False
            self._baoting_xianjia = set()
            self._baoting_asked = set()
            self._baoting_role_names = {}
            self._baoting_check_pending = False
            self._baoting_has = None

    def clear_default_play_order(self) -> None:
        """新开大局 → 清除默认顺序（重新判断庄家）。"""
        with self._turn_lock:
            self._default_play_order = []
            self._play_order = []
            self._turn_queue = list(self._exec)
            self._turn_owner = None
            self._turn_lock.notify_all()

    def reset_play_order(self) -> None:
        """新一局开始 → 清空出牌顺序（回到固定顺序）。

        **保留麻将默认问询顺序**（用户 12-01）：默认顺序是**大局级**
        的——"每个大局的默认问询顺序不变，新开大局需重新判断庄家"。
        新大局用 `clear_default_play_order()` 清。
        """
        with self._turn_lock:
            self._play_order = []
            self._ask_round = 0
            self._ask_round_seen = set()
            # 默认顺序存在 → 队列保持默认顺序
            _dflt = list(getattr(self, "_default_play_order", None) or [])
            if _dflt:
                self._turn_queue = _dflt
            else:
                self._turn_queue = list(self._exec)
            self._turn_owner = None
            self._turn_lock.notify_all()

    # ------------------------------------------------------------------
    # 全局阶段等待（用户 16:40）
    # ------------------------------------------------------------------

    def begin_stage(self, name: str, expected=None) -> None:
        """开始一个等待阶段（等待各机器人上报完成）。"""
        with self._notify_cv:
            self._stage_name = name
            self._stage_reported = set()
            self._stage_expected = set(expected) if expected else set(self._exec)
            self._stage_started_ts = time.time()
            self._stage_notified = set()
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("开始等待阶段：%s（应上报 %d 个）",
                    name or "(无)", len(self._stage_expected))

    def report_stage_done(self, robot_id: str) -> bool:
        """机器人上报本阶段完成。

        Returns: True 表示**已收齐**，可以进入下一阶段。
        """
        with self._notify_cv:
            if robot_id:
                self._stage_reported.add(robot_id)
            all_done = bool(self._stage_expected) and \
                not (self._stage_expected - self._stage_reported)
            self._notify_gen += 1
            self._notify_cv.notify_all()
            if all_done:
                logger.info("阶段 %s 已收齐 %d/%d，进入下一阶段",
                            self._stage_name,
                            len(self._stage_reported), len(self._stage_expected))
            return all_done

    def stage_pending(self) -> int:
        """还差几个没上报。"""
        return len(self._stage_expected - self._stage_reported)

    def stage_all_reported(self) -> bool:
        """是否已收齐。"""
        if not self._stage_expected:
            return True
        return not (self._stage_expected - self._stage_reported)

    def stage_age(self) -> float:
        """当前阶段已等待的秒数（无阶段返回 0）。

        用户（11-11）：stage 超过一定时间仍未收齐，说明有机器人永远不会
        上报（胡牌/掉线/流程已切到结算），调用方据此**自愈清理**，
        避免永久空转（实测 16:31 机器人2 胡牌后静默 40 分钟）。
        """
        started = float(getattr(self, "_stage_started_ts", 0.0) or 0.0)
        if not started:
            return 0.0
        try:
            return max(0.0, time.time() - started)
        except Exception:
            return 0.0

    def stage_stale(self, timeout: float = 2.0):
        """超时（默认 2 秒）仍未上报的机器人。

        Returns: [robot_id, ...]（已催过的不会重复返回）
        """
        with self._notify_cv:
            if not self._stage_expected or not self._stage_started_ts:
                return []
            if (time.time() - self._stage_started_ts) < timeout:
                return []
            missing = self._stage_expected - self._stage_reported
            stale = [r for r in missing if r not in self._stage_notified]
            for r in stale:
                self._stage_notified.add(r)
            return stale

    def stage_name(self) -> str:
        return self._stage_name

    def end_stage(self) -> None:
        """结束当前阶段。"""
        with self._notify_cv:
            self._stage_name = ""
            self._stage_reported = set()
            self._stage_expected = set()
            self._stage_started_ts = 0.0
            self._stage_notified = set()

    def mark_global_action(self) -> None:
        """标记一次全局动作（出牌成功 / 碰杠胡）。

        有动作 → 全场在推进 → 问询失败计数应清零。
        """
        self._global_action_ts = time.time()

    def global_quiet_seconds(self) -> float:
        """距上次全局动作过去了多少秒（没动作过返回很大值）。"""
        ts = float(getattr(self, "_global_action_ts", 0.0) or 0.0)
        if ts <= 0:
            return 9999.0
        return time.time() - ts

    # ------------------------------------------------------------------
    # 一圈判定（用户 12-01）
    # ------------------------------------------------------------------

    def last_player(self) -> str:
        """上一次成功出牌的机器人 id（空串 = 无）。"""
        with self._turn_lock:
            if not self._play_order:
                return ""
            return self._play_order[-1]

    def note_ask_turn(self, robot_id: str) -> None:
        """记录本机器人**本圈已问询过**（用户 12-01）。

        "一圈" = 从上一次成功出牌开始，到其他机器人各问询过一次。
        """
        if not robot_id:
            return
        with self._turn_lock:
            self._ask_circle_seen.add(robot_id)

    def ask_circle_complete(self, excluder: str = "") -> bool:
        """**一圈是否转完**（用户 12-01）。

        判定：除 `excluder`（出牌者）之外的所有参与机器人，
        都已在本圈问询过一次。

        Returns: True 表示一圈已转完（此时才该请调查员判定）。
        """
        try:
            _exec = set(self._exec)
        except Exception:
            _exec = set()
        if not _exec:
            return False
        if excluder:
            _exec.discard(excluder)
        if not _exec:
            # 没有需要问询的（只有出牌者/都已胡牌）→ 等同于转完
            return True
        with self._turn_lock:
            _seen = set(self._ask_circle_seen)
        return _exec.issubset(_seen)

    def reset_ask_circle(self) -> None:
        """新一轮（有人出牌/新一局）→ 清空一圈记录。"""
        with self._turn_lock:
            self._ask_circle_seen = set()

    def global_ask_robot(self) -> str:
        """当前"问询阶段"的机器人 id（空串 = 无/等待问询）。"""
        with self._notify_cv:
            return getattr(self, "_global_ask_robot", "") or ""

    def note_ask_fail(self, robot_id: str) -> int:
        """记录一次问询失败，返回**全局失败轮次**。

        用户模型（16:56）：
            机器人1 失败 → 次数=1
            机器人2 失败 → 不变（本轮已有玩家记录，1轮=所有机器人都问1次）
            机器人3 失败 → 不变
            机器人4 失败 → 不变
            机器人1 再失败 → 次数+1（进入第二轮）→ 派检查员

        实现：
            · 该机器人**本轮已问过** → 上一轮就问过 → 新一轮 → 轮次+1
            · 否则 → 本轮首次问询，轮次保持
            · 轮次为 0 → 置 1（第一次有人失败）

        **只在全场静止时累积**（用户 16:40）：
            期间有人出牌/碰杠胡 → 清零（牌局在推进，
            检测不到「请出牌」是正常的）。
        """
        if not robot_id:
            return 0
        with self._turn_lock:
            # 全场有动作 → 清零（不算失败）。
            # 窗口取 5 秒：刚有人出牌/碰杠胡，说明牌局在推进，
            # 本机没检测到「请出牌」是正常的，不该算问询失败。
            if self.global_quiet_seconds() < 5.0:
                self._ask_round = 0
                self._ask_round_seen = set()
                return 0
            # 该机器人本轮已问过 → 进入新一轮
            if robot_id in self._ask_round_seen:
                self._ask_round += 1
                self._ask_round_seen = set()
            self._ask_round_seen.add(robot_id)
            if self._ask_round == 0:
                self._ask_round = 1
            return self._ask_round

    def note_ask_success(self, robot_id: str = "") -> None:
        """问询成功 → **全局**重置失败轮次。

        用户描述："机器人3 检查成功（失败次数重置为0）"，
        之后"机器人4 失败（失败次数=1）" —— 说明是全局重置。
        """
        with self._turn_lock:
            self._ask_round = 0
            self._ask_round_seen = set()

    def ask_fail_count(self, robot_id: str = "") -> int:
        """当前全局失败轮次。"""
        return int(self._ask_round)

    def ask_round_seen(self):
        """本轮已问询过的机器人集合。"""
        return set(self._ask_round_seen)

    def push_robot_task(self, robot_id: str, label: str,
                        device_index: int = None,
                        context: str = "") -> None:
        """给指定机器人排一个待办（要点的按钮）。

        用户需求（16:12）：检查员只通知**需要完成操作**的机器人。
        用户需求（16:56）：通知内容要**明确**——"当前为小局结算界面，
        需要点击继续游戏"，而不是"检查是否完成"这种无法执行的说法。

        Args:
            label: 要点的按钮名（"继续游戏" / "准备" / ...）
            context: 上下文说明（当前界面），会带进机器人的日志
        """
        if not robot_id:
            return
        with self._notify_cv:
            self._robot_tasks.setdefault(robot_id, []).append(
                (label, device_index, context))
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("通知机器人 %s：%s（设备 %s）",
                    robot_id, label or "(无动作)", device_index)

    def take_robot_task(self, robot_id: str):
        """取走本机的待办（取走即失效）。

        Returns: (label, device_index, context) 或 None
        """
        with self._notify_cv:
            lst = self._robot_tasks.get(robot_id)
            if not lst:
                return None
            return lst.pop(0)

    def peek_robot_task(self, robot_id: str):
        """查看本机待办但不取走。"""
        lst = self._robot_tasks.get(robot_id) or []
        return lst[0] if lst else None

    def clear_robot_tasks(self, robot_id: str = None) -> None:
        """清空待办（新一局/流程切换时）。"""
        with self._notify_cv:
            if robot_id:
                self._robot_tasks.pop(robot_id, None)
            else:
                self._robot_tasks.clear()

    _SETTLE_CONTINUE = ("settle_continue",)
    _SETTLE_JIESUAN = ("settle_jiesuan", "bigsettle_invite", "bigsettle_noinvite")

    def settle_kind(self, within: float = 8.0) -> str:
        """**结算类型**（用户 12-24）：`"continue"` / `"jiesuan"` / `""`。

        调查员必须知道是哪一种结算，才能分流：
          · 继续游戏（小局结算）→ 通知**所有**玩家点【继续游戏】，记为**已准备**；
          · 结算（大局结算）→ 随机通知 **1 台** 点【结算】-【再来一局】记为已加入，
            再通知**其余**玩家点【同意】，全部已加入 → 准备阶段。
        按多数派取（各台上报的界面可能短暂不一致）。
        """
        _c = _j = 0
        _now = time.time()
        try:
            for _rep in (self._screen_reports or {}).values():
                if not isinstance(_rep, dict):
                    continue
                # **只用新鲜上报**（用户 12-24）：实测 17:06:50 机器人已经回到
                #   牌局中（自己打日志「界面已是牌局中，结束重开局流程」），
                #   但 `_screen_reports` 里还留着几秒前对局结束时的
                #   `settle_jiesuan` → 调查员据此误判「大局结算」并随机通知
                #   一台去点【结算】。过期上报必须丢弃。
                try:
                    _ts = float(_rep.get("ts", 0.0) or 0.0)
                except Exception:
                    _ts = 0.0
                if within > 0 and (not _ts or (_now - _ts) > within):
                    continue
                _scr = str(_rep.get("screen", "") or "")
                if _scr in self._SETTLE_CONTINUE:
                    _c += 1
                elif _scr in self._SETTLE_JIESUAN:
                    _j += 1
        except Exception:
            return ""
        if _c > _j:
            return "continue"
        if _j > _c:
            return "jiesuan"
        return ""

    def reported_settle_ids(self, within: float = 8.0) -> set:
        """**已上报结算**的玩家（只看新鲜上报，用户 12-24）。"""
        _out = set()
        _now = time.time()
        try:
            for _rid, _rep in (self._screen_reports or {}).items():
                if not isinstance(_rep, dict):
                    continue
                try:
                    _ts = float(_rep.get("ts", 0.0) or 0.0)
                except Exception:
                    _ts = 0.0
                if within > 0 and (not _ts or (_now - _ts) > within):
                    continue
                _scr = str(_rep.get("screen", "") or "")
                if (_scr in self._SETTLE_CONTINUE
                        or _scr in self._SETTLE_JIESUAN):
                    _out.add(_rid)
        except Exception:
            return set()
        return _out

    def all_reported_settle(self, within: float = 8.0) -> bool:
        """**所有对局玩家都已上报结算**（用户 12-24）。

        「对局结束时，需要所有玩家上报后静默」——没收齐之前调查员不动作，
        更不能反复挑发起者（实测 17:06:46–50 连挑 robot_1/robot_2 各两次）。
        """
        try:
            _need = set(self._participants())
            if not _need:
                return False
            return _need.issubset(self.reported_settle_ids(within))
        except Exception:
            return False

    def set_settle_actor(self, robot_id: str) -> None:
        """**调查员指定发起者**（用户 12-24）：随机通知的那 1 台。

        直接进入 `settle` 阶段并把发起者钉住，被通知的机器人据此
        执行「点【结算】→【再来一局】→ 上报」，其余玩家等【同意】。
        """
        with self._notify_cv:
            self._restart_mode = True
            self._restart_phase = PHASE_SETTLE
            self._settle_actor = robot_id or None
            self._restart_remaining = set(self._participants())
            self._agree_done = set()
            self._notify_target = robot_id or ""
            self._notify_target_ts = time.time()
            self._ask_started = True
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("调查员指定结算发起者：%s（进入 settle 阶段）", robot_id)

    def joined_ids(self) -> set:
        """大局结算里**已加入**的玩家（点了【再来一局】或【同意】）。"""
        _s = set(getattr(self, "_agree_done", set()) or set())
        _a = str(getattr(self, "_settle_actor", "") or "")
        if _a:
            _s.add(_a)
        return _s

    def joined_summary(self) -> tuple:
        """大局结算「已加入」汇总 (已加入, 对局人数, 还差几个)。"""
        _need = set(self._participants())
        _done = self.joined_ids() & _need
        return (len(_done), len(_need), len(_need - _done))

    def pick_settle_actor(self, exclude=()) -> str:
        """大局结算：**随机挑 1 个**还没加入的玩家去点【结算】-【再来一局】。"""
        import random as _rnd
        try:
            _need = [r for r in self._participants()
                     if r not in set(exclude or ())]
            _left = [r for r in _need if r not in self.joined_ids()]
            if not _left:
                _left = _need
            return _rnd.choice(_left) if _left else ""
        except Exception:
            return ""

    def notify_check(self, target: str = "") -> None:
        """通知机器人开始问询。

        Args:
            target: **定向问询目标**（用户 12-21 规则）：
                · 空 = 广播（前置阶段准备/换三张/定缺、重开局流程用，
                  各台各自处理自己的界面）；
                · 非空 = **只有它能被问询**，其余机器人这轮不���询
                  （playing 阶段用：每次只问询 1 台，由上一个通知下一个）。
        """
        with self._notify_cv:
            # **广播永不清空定向目标**（用户 12-24 实测）：
            #   原来靠 `playing_hint()`（任一台上报 playing）判断，但
            #   `_screen_reports` 经常是空的（调查员日志「当前 0 个上报」）
            #   → 误判非 playing → 广播清空目标 → `_step_body` 定向门控失效
            #   → 两台反复同时问询（实测 09:51:40–46 机器人2/机器人4 乒乓）。
            #   现在：广播只负责**唤醒**，目标只在阶段切换时显式清空
            #   （`clear_notify_target()`：准备/换三张/结算/新局开始）。
            if target:
                self._notify_target_ts = time.time()
                self._notify_target = target
            # **问询已启动**（用户 12-24）：启动后调查员未通知前，
            #   所有参与对局的机器人必须**静默**（不自我问询、不操作）。
            # **广播 ≠ 定向通知**（用户 12-24）：启动静默门控用
            #   `ask_started() or broadcast_seen()`，广播单独记，
            #   避免广播把 playing 的定向语义一起打开。
            if target:
                self._ask_started = True
            else:
                self._broadcast_seen = True
            self._notify_gen += 1
            self._last_notify_ts = time.time()
            self._notify_cv.notify_all()

    def playing_hint(self) -> bool:
        """粗略判断当前是否 playing（用各台最近上报的界面）。

        广播时据此决定是否保留定向目标：playing 保留（定向问询生效），
        其余阶段清空（各台各自处理自己的界面）。
        """
        try:
            for _rep in (self._screen_reports or {}).values():
                if isinstance(_rep, dict) and _rep.get("screen") == "playing":
                    return True
        except Exception:
            pass
        return False

    def notify_target_stale(self, sec: float = 8.0) -> bool:
        """定向目标是否**长时间没有推进**（用户 12-24）。

        定向问询下若目标那台没动作（胡牌后不再出牌 / 掉线 / 卡住），
        其余台会在静默门控里无限等待（实测 10:14:51 交棒 robot_4 后
        全场 3 分钟零业务日志）。超过 sec 秒即视为失效，由调用方清空目标。
        """
        try:
            _tgt = str(getattr(self, "_notify_target", "") or "")
            if not _tgt:
                return False
            _ts = float(getattr(self, "_notify_target_ts", 0.0) or 0.0)
            return bool(_ts) and (time.time() - _ts) > sec
        except Exception:
            return False

    def clear_notify_target(self) -> None:
        """显式清空定向目标（换三张/结算/大厅等非 playing 阶段用）。"""
        with self._notify_cv:
            self._notify_target = ""
            self._notify_gen += 1
            self._notify_cv.notify_all()

    def ask_started(self) -> bool:
        """问询是否已由调查员启动（用户 12-24）。

        启动后、调查员通知前 → False，所有参与对局的机器人**静默**
        （不自我问询、不操作），等调查员按初始顺序通知。
        """
        return bool(getattr(self, "_ask_started", False))

    def broadcast_seen(self) -> bool:
        """是否已经收到过调查员的广播通知（用户 12-24）。"""
        return bool(getattr(self, "_broadcast_seen", False))

    def notify_target(self) -> str:
        """当前定向问询的目标 robot_id（空 = 本轮广播）。"""
        return str(getattr(self, "_notify_target", "") or "")

    def active_play_order(self) -> list:
        """**当前有效问询顺序**：默认身份顺序里**去掉已胡牌的玩家**
        （用户 12-24）。

        规则：谁胡牌，直接从顺序里去掉。例：4 人
        庄 → 庄下 → 庄对 → 庄上 → 庄…，庄下胡牌后变成
        庄 → 庄对 → 庄上 → 庄…
        """
        try:
            _order = list(getattr(self, "_default_play_order", None) or [])
            if not _order:
                _order = list(self._exec or [])
            _hu = set(getattr(self, "_hu_done_ids", set()) or set())
            _out = [r for r in _order if r not in _hu]
            return _out
        except Exception:
            return []

    def next_player_by_role(self, robot_id: str) -> str:
        """按**身份顺序**（庄→下→对→上）的下一个玩家（用户 12-24）。

        4 人：庄 → 庄下 → 庄对 → 庄上 → 庄…
        3 人：庄 → 庄下 → 庄上（少"对"）
        2 人：庄 → 庄对（少"下"、"上"）

        **已胡牌的玩家不在顺序里**（`active_play_order()` 已剔除）：
        胡牌后不再出牌/不再问询，交棒给它就是静默死锁
        （实测 10:14:51 机器人2 交棒给已胡的 robot_4，全场 3 分钟无日志）。
        """
        try:
            _order = self.active_play_order()
            if not _order or robot_id not in _order:
                return ""
            _i = _order.index(robot_id)
            return _order[(_i + 1) % len(_order)]
        except Exception:
            return ""

    def mark_activity(self, robot_id: str = "") -> None:
        """记录一次"有机器人实际动作"（出牌/碰杠/胡/点按钮）。

        **同时重置「无操作问询」统计**（用户 12-23 规则 4）：
        playing 结束条件②是「所有未胡玩家被问询且无操作」，而规则明确
        「**如果中间有 1 次有操作，重新计算**」——所以任何实际动作都要把
        `_no_action_asked` 清零，否则会把很久以前的旧记录攒够，提前判
        「牌堆摸完」进结算。
        """
        self._last_activity_ts = time.time()
        try:
            with self._turn_lock:
                self._no_action_asked = set()
                # **时间戳表也要清**（用户 12-24）：否则 `no_action_fresh_ids()`
                #   仍能读到旧记录 → "有操作就重新计算"失效。
                self._no_action_asked_ts = {}
        except Exception:
            pass

    def last_activity_ts(self) -> float:
        """最近一次实际动作的时间戳（0 表示还没有过动作）。"""
        return float(getattr(self, "_last_activity_ts", 0.0) or 0.0)

    def last_notify_ts(self) -> float:
        """最近一次发通知的时间戳（供机器人判断是否真的全场卡住）。"""
        return float(getattr(self, "_last_notify_ts", 0.0))

    # ------------------------------------------------------------------
    # 重开局流程（有人点「胡」后）
    # ------------------------------------------------------------------

    def begin_restart(self, robot_id: str, force: bool = False) -> None:
        """有机器人点了「胡」：进入重开局状态，停止所有问询。

        所有机器人改为检测并点击「继续游戏」，全部点完后恢复问询。

        Args:
            force: **绕过 8 秒防抖**（用户 12-21）。兜底保障
                （`_poco_settlement_guard`）发现界面还是结算、
                但重开局状态机已退出时，需要强行重入状态机，
                否则各台各自兜底点击、阶段无人推进。
        """
        with self._notify_cv:
            self._notify_target = ""   # 阶段切换 → 清定向目标
            # **结算阶段清掉前置阶段**（用户 12-24）：进入结算时 `pre_phase`
            #   还停在上一次（实测结算时汇总显示「exchange 未完成 1/2」，
            #   语义错误，且会让阶段机以为还在换三张）。
            self._pre_phase = ""
            try:
                _sdr = getattr(self, "_stage_done_reports", None)
                if isinstance(_sdr, dict):
                    _sdr.pop("exchange", None)
                    _sdr.pop("ready", None)
            except Exception:
                pass
            if self._restart_mode:
                return
            # **防抖**（用户 12-17 实测 23:19）：刚结束重开局流程后立刻又被
            # begin_restart 拉进来 → `reset_ready_state()` 每 0.35 秒重置一次
            # 准备状态 → 机器人2 永远停在「检测到已准备」，牌局零点击
            # （5 分钟 1700 次重置）。8 秒内不允许重新进入。
            _fts = float(getattr(self, "_restart_finished_ts", 0.0) or 0.0)
            if _fts and (time.time() - _fts) < 8.0 and not force:
                _n = int(getattr(self, "_restart_skip_n", 0)) + 1
                self._restart_skip_n = _n
                if _n <= 3:
                    logger.info("[重开局] 刚结束 %.1fs，忽略本次 begin_restart(%s)",
                                time.time() - _fts, robot_id)
                return
            self._restart_mode = True
            self._restart_phase = PHASE_CHECK
            # **新一局 → 清空 playing 阶段统计**（用户 12-21 规则①②）：
            #   胡牌人数、无操作问询数都是"本局"的。
            self._hu_players = set()
            self._no_action_asked = set()
            # 重开局时**所有玩家都重新开始**（用户 12-01）——
            # 已胡牌的玩家也要点【继续游戏】，不排除。
            # **只算真正有设备的参战机器人**（用户 12-23）：
            #   原来用 `_exec`，而调查员（无设备、只判定）也可能在里面，
            #   或调用方把自己 add 进去 → 「等待 5 个机器人点继续游戏」
            #   而实际只有 4 台有画面 → `mark_continue_done` 永远凑不齐。
            self._restart_remaining = set(self._participants())
            self._settle_actor = None
            self._agree_done = set()
            # 新一轮重开局 → 清空「再来一局」确认状态（用户 11-13）
            self._again_confirm_pending = False
            self._again_confirm_asker = ""
            self._again_confirm_ready = False
            self._again_confirm_ok = False
            self._again_confirm_by = ""
            self._continue_any_clicked = False
            self._ready_done = set()
            # **调查员就是检查员**（用户 12-04 出入3）：
            #   旧逻辑从执行区随机选一个当检查员。现固定用调查员
            #   （_checker_only，robot_4，不绑定设备）当检查员。
            #   调查员靠各机器人上报判定界面类型，不靠自己设备
            #   （它没设备，走 _step_checker_only 靠上报汇总）。
            _co = getattr(self, "_checker_only", "") or ""
            if _co:
                self._checker = _co
            else:
                # 没指定调查员时退回随机选（兼容未配置调查员的场景）
                pool = sorted(self._exec)
                self._checker = pool[random.randint(0, len(pool) - 1)] if pool else robot_id
            if robot_id and robot_id in self._participants():
                self._restart_remaining.add(robot_id)
            self._notify_gen += 1
            self._notify_cv.notify_all()
        with self._turn_lock:
            self._turn_owner = None
            self._turn_lock.notify_all()
        # 修复：重置所有机器人的 _continue_done 标志，
        # 否则上一局的残留状态会让机器人跳过重试直接等待，导致死锁。
        for rid in list(self._exec):
            rob = self._robots.get(rid)
            if rob is not None:
                # _continue_done 是 RobotLoop 的属性，不是 Robot 的；
                # 必须在 loop 实例上重置，否则上一局残留 True 会让机器人
                # 跳过点击直接进入等待分支，导致另一个机器人永远等不到
                loop = getattr(rob, '_loop', None)
                if loop is not None:
                    loop._continue_done = False
        logger.info("机器人 %s 点了「胡」，进入重开局流程，等待 %d 个机器人点「继续游戏」",
                    robot_id, len(self._restart_remaining))
        # 修复：胡牌后进入重开局流程时清空上一局的"准备状态"残留。
        # _ready_state 记录各机器人是否已点「继续游戏/准备」；胡牌后本局结束，
        # 上一局标记（如机器人2 已点准备 = True）若不重置，all_ready() 会把
        # 残留当作本局已准备，导致"机器人2 还没点继续游戏"时就被误判为
        # 全体已准备（2/2），提前结束重开局流程（用户实测 10:54）。
        #
        # **用户 12-21**：改为 `enter_ready_phase()` —— 除重置准备状态，
        # 还要把前置阶段切到 `ready`、清准备阶段的动作上报，
        # 实现「下次进入准备阶段时重新统计上报状态」。
        try:
            self.enter_ready_phase()
        except Exception:
            pass


    # ---- 全局状态（3 种）----
    # 与 RobotLoop.SCREEN_* 的区别：
    #   SCREEN_* 是**本机界面**的细分类（14 种）
    #   PHASE_*  是**全场共同**的粗状态（3 种）
    PHASE_PLAYING = "playing"      # 游戏中（请出牌 / 无请出牌）
    # **游戏中细分**（用户 12-01）：调查员判定后广播到人
    PHASE_PLAYING_ASK = "playing_ask"    # 游戏中·问询阶段（该出牌者）
    PHASE_PLAYING_WAIT = "playing_wait"  # 游戏中·等待问询（其他机器人）
    PHASE_SETTLE = "settle"        # 结算（小局结算 / 大局结算的各种表现）
    PHASE_PREPARE = "prepare"      # 准备（邀请 / 准备按钮 / 无按钮 / 同意）

    PHASE_NAMES = {
        "playing_ask": "游戏中·问询阶段",
        "playing_wait": "游戏中·等待问询",
        "playing": "游戏中",
        "settle": "结算中",
        "prepare": "准备中",
        "baoting": "报听检查",
    }

    def publish_global_phase(self, phase: str, by_robot: str = "") -> bool:
        """广播全局状态。所有机器人共享，谁判定谁广播。

        Args:
            phase: PHASE_PLAYING / PHASE_SETTLE / PHASE_PREPARE
            by_robot: 判定者（检查员）robot_id

        Returns: True 表示状态发生变化（值得记日志）
        """
        if phase not in (self.PHASE_PLAYING, self.PHASE_SETTLE,
                         self.PHASE_PREPARE, self.PHASE_PLAYING_ASK,
                         self.PHASE_PLAYING_WAIT):
            return False
        with self._notify_cv:
            # **阶段广播防抖**（用户 12-24 实测）：各台界面不同步时，
            #   单台的瞬时判定会让全局阶段在「结算/游戏中/准备中」之间
            #   来回刷（实测 11:40:06-12 十几秒刷了 6 次）。
            #   新阶段必须**持续 STABLE 秒**才真正切换。
            STABLE = float(getattr(self, "_global_phase_stable", 2.0) or 0.0)
            changed = False
            if phase == self._global_phase:
                self._global_phase_pending = ""
                self._global_phase_ts = time.time()
            else:
                _pend = getattr(self, "_global_phase_pending", "")
                _pts = float(getattr(self, "_global_phase_pending_ts", 0.0) or 0.0)
                if STABLE <= 0:
                    # 防抖关闭（单测/调试）→ 立即切换
                    self._global_phase = phase
                    self._global_phase_ts = time.time()
                    self._global_phase_pending = ""
                    self._global_phase_by = by_robot or ""
                    return True
                if _pend != phase:
                    self._global_phase_pending = phase
                    self._global_phase_pending_ts = time.time()
                    return False          # 先记待定，不切换
                if (time.time() - _pts) < STABLE:
                    return False          # 还不够稳定
                self._global_phase_pending = ""
                changed = True
                self._global_phase = phase
                self._global_phase_ts = time.time()
            self._global_phase_by = by_robot or ""
            # **问询者**（用户 12-01）：该机器人是"问询阶段"，
            # 其他机器人是"等待问询"
            if phase in (self.PHASE_PLAYING_ASK, self.PHASE_PLAYING_WAIT):
                self._global_ask_robot = by_robot or ""
            else:
                self._global_ask_robot = ""
            if changed:
                self._notify_gen += 1
                self._notify_cv.notify_all()
            return changed

    def get_global_phase(self, max_age: float = 8.0):
        """读取全局状态。超过 max_age 秒视为过期，返回 None。

        为什么要时效：一次误判不能永久污染全场。过期后各机器人
        重新按自己画面判定，避免长时间跑偏。
        """
        with self._notify_cv:
            if not self._global_phase:
                return None
            if time.time() - self._global_phase_ts > max_age:
                return None
            return self._global_phase

    def get_global_phase_info(self):
        """返回 (phase, by_robot, age_seconds)。无状态时 phase 为空。"""
        with self._notify_cv:
            if not self._global_phase:
                return ("", "", 0.0)
            return (self._global_phase, self._global_phase_by,
                    time.time() - self._global_phase_ts)

    def clear_global_phase(self) -> None:
        """清除全局状态（新一局开始时调用）。"""
        with self._notify_cv:
            self._global_phase = ""
            self._global_phase_ts = 0.0
            self._global_phase_by = ""

    def is_restart_mode(self) -> bool:
        """是否处于重开局状态（该点「继续游戏」而不是问询出牌）。"""
        return self._restart_mode

    def mark_continue_done(self, robot_id: str) -> bool:
        """标记某机器人已点「继续游戏」。

        Returns: True 表示所有机器人都已完成，可以恢复问询。
        """
        with self._notify_cv:
            self._restart_remaining.discard(robot_id)
            # **点【继续游戏】= 已准备**（用户 12-24）：
            #   「继续游戏：…点击后上报，调查员记为已准备」
            try:
                # 两套都要记：`ready_summary()` 读 `_ready_state`，
                # 阶段收齐读 `_ready_done`。
                # **继续游戏单独记桶**（用户 12-24）：与「准备阶段点【准备】」
                #   分开存，避免两套"已准备"串数；展示与收齐时再合并。
                self._continue_ready.add(robot_id)
                self._ready_state[robot_id] = True
            except Exception:
                pass
            done = not self._restart_remaining
            if done:
                # 成功路径：小局结算的「继续游戏」全部点完，流程到此结束
                self._restart_mode = False
                self._restart_phase = ""
                self._checker = None
                self._settle_actor = None
                self._deck_exhausted = False
                self._continue_any_clicked = False
            self._notify_gen += 1
            self._notify_cv.notify_all()
        if done:
            with self._turn_lock:
                self._turn_queue = list(self._exec)
                self._first_actor = None
                self._turn_owner = None
                self._turn_lock.notify_all()
            # 新一局开始：**所有**机器人的"已胡"状态都要重置。
            # 背景：胡牌方走检查员路径时（_step_check_screen）不会调用
            # _clear_melds("…新一局开始…")，本机 _hu_done 残留 True，
            # 导致 step() 每轮都走"已胡旁观"分支（release_turn + return None，
            # 无日志），永远不参与新一局；对面机器人在等它出牌权时卡死
            # （实测 15:57 机器人1 卡死 28 秒 / 10:54 机器人2 同款）。
            # 这里在"全员点完继续游戏"这一刻统一清场，覆盖所有路径。
            # 实测 18:55：全员点完走的是本分支（done=True），但这里以前
            # 只清 restart 字段，不清等待阶段 —— 检查员 begin_stage("settle")
            # 残留 _stage_name="settle"，走「已准备界面上报路径」的机器人
            # （_stage_reported_once=True）每轮 step 在开头命中
            # 「已上报本步完成，等待检查员通知」直接 return，永远不参与
            # 新一局出牌问询（1.2.48 只修了 finish_restart 路径，漏了这里）。
            with self._notify_cv:
                self._stage_name = ""
                self._stage_reported = set()
                self._stage_expected = set()
                self._stage_started_ts = 0.0
                self._stage_notified = set()
            # **新一局：清空出牌顺序**（用户 12-01 测试发现）
            # 全员点完【继续游戏】= 新一局开始 → 上一局的出牌顺序必须清，
            # 否则新局的问询顺序会带着上一局的残留。
            self._play_order = []
            # **新一局：重置全局准备状态**（用户 11-30 死锁修复）
            # 否则 _ready_state 保留上一局的 True → mark_ready 立刻
            # 判定"全部已准备"，但其他机器人的 _ready_done_flag 没重置
            # → 它们仍等在准备界面 → 全场死锁。
            _need0 = self._participants()
            self._ready_state = {rid: False for rid in _need0}
            self._ready_done = set()
            for rid in list(self._exec):
                rob = self._robots.get(rid)
                if rob is None:
                    continue
                loop = getattr(rob, '_loop', None)
                if loop is None:
                    continue
                try:
                    loop._stage_reported_once = False
                    loop._continue_done = False
                    loop._hu_done = False
                    # 本机"已准备"标记也要清（新一局要重新点准备）
                    loop._ready_done_flag = False
                    # 新一局：清空**每个**机器人的副露记录。
                    # 背景（用户 23:06）：_clear_melds 只在「本机」点完继续游戏
                    # 且 done=True 时由 robot_main 调用；先点完的机器人 done=False
                    # 从不清空 -> _melds 残留上一局副露 -> 新局第 1 次杠记成
                    # 「第 2 个」，期望手牌算成 8 张（14-3x2）而非 11 张，整局卡死。
                    # 这里统一清所有 loop，覆盖先点完/后点完的全部机器人。
                    if hasattr(loop, "_clear_melds"):
                        loop._clear_melds("重开局完成，新一局开始")
                except Exception:
                    pass
            try:
                self.reset_hu_done()
            except Exception:
                pass
            logger.info("所有机器人已点「继续游戏」，恢复问询流程")
        return done

    def continue_any_clicked(self) -> bool:
        """是否已有机器人报告"本机这一步已完成"。

        注意语义（用户 13:2x 纠正）：
            「继续游戏」是**每个机器人自己的按钮**，不是全局的。
            所以这个标记**不代表**其他机器人可以跳过 ——
            只用于观测，**不得**用它清空 _restart_remaining。
        """
        return self._continue_any_clicked

    def clear_continue_clicked(self) -> None:
        """新一局开始时清除标记。"""
        with self._notify_cv:
            self._continue_any_clicked = False

    def continue_stalled(self, robot_id: str, timeout: float = 25.0) -> bool:
        """continue 阶段是否已卡住（超过 timeout 秒仍未全员点完）。

        某个机器人可能始终识别不到「继续游戏」（画面不同步/弹窗未弹出），
        若一直等下去调度器会永久停在 continue 阶段，全场空转。
        超时后由调用方决定：通常转去结算兜底流程，或直接结束重开局。

        Returns: True 表示已超时，可强制推进流程。
        """
        with self._notify_cv:
            if self._restart_phase != PHASE_CONTINUE:
                return False
            started = float(getattr(self, "_phase_started_ts", 0.0) or 0.0)
            if started <= 0:
                self._phase_started_ts = time.time()
                return False
            return (time.time() - started) > float(timeout)

    def restart_pending(self) -> int:
        """还有多少机器人没点「继续游戏」。"""
        return len(self._restart_remaining)

    # ------------------------------------------------------------------
    # 重开局多阶段流程
    #   continue → （失败）settle → again → agree → ready → 结束
    # ------------------------------------------------------------------

    def restart_phase(self) -> str:
        """当前阶段："" 表示不在重开局流程。

        continue：小局结算，各机器人点「继续游戏」
        settle  ：没找到「继续游戏」，由 settle_actor 点「结算」
        again   ：由 settle_actor 点「再来一局」
        agree   ：其余机器人点「同意」
        ready   ：全体在准备区点「准备」
        """
        return self._restart_phase

    def settle_actor(self):
        """负责点「结算 / 再来一局」的机器人 id（没有则为 None）。"""
        return self._settle_actor

    # ------------------------------------------------------------------
    # 幺地人大局结束流程（1.4.80 版，用户 11-20 恢复）
    #   【进入结算】→ 调查员随机选 1 个机器人 → 点【进入结算】
    #   → 点【再来一局】→ 其他机器人点【同意】
    # ------------------------------------------------------------------

    def begin_ydr_big_settle(self, robot_id: str) -> str:
        """进入幺地人大局结算：随机选 1 个机器人作为执行者。

        Returns: 被选中的机器人 id（空串表示无人）
        """
        with self._notify_cv:
            self._ydr_big_actor = ""
            pool = list(self._exec)
            if pool:
                self._ydr_big_actor = pool[random.randint(0, len(pool) - 1)]
            self._ydr_big_done = set()
            self._notify_gen += 1
            self._notify_cv.notify_all()
            logger.info("幺地人大局结算：执行者 = %s",
                        self._ydr_big_actor or "(无)")
            return self._ydr_big_actor

    def ydr_big_actor(self) -> str:
        """幺地人大局结算执行者 id。"""
        return getattr(self, "_ydr_big_actor", "") or ""

    def is_ydr_big_actor(self, robot_id: str) -> bool:
        return bool(self._ydr_big_actor) and \
            self._ydr_big_actor == robot_id

    def mark_ydr_big_done(self, robot_id: str) -> bool:
        """执行者点完【再来一局】→ 其他机器人可点【同意】。"""
        with self._notify_cv:
            self._ydr_big_done.add(robot_id)
            self._notify_gen += 1
            self._notify_cv.notify_all()
            logger.info("幺地人大局结算：%s 已点「再来一局」", robot_id)
            return True

    def ydr_big_ready(self) -> bool:
        """执行者是否已点完【再来一局】（→ 其他机器人可点【同意】）。"""
        return bool(getattr(self, "_ydr_big_actor", "")) and \
            bool(getattr(self, "_ydr_big_done", None))

    def is_settle_actor(self, robot_id: str) -> bool:
        return self._settle_actor == robot_id

    def checker(self):
        """胡牌后随机选出的「检查员」机器人 id。"""
        return self._checker

    def is_checker(self, robot_id: str) -> bool:
        return self._checker == robot_id

    def checker_found_continue(self, robot_id: str) -> str:
        """检查员判定为【继续游戏】界面 → 全体进入 continue 阶段各点一次。

        Returns: 切换后的阶段。
        """
        with self._notify_cv:
            if self._restart_phase != PHASE_CHECK:
                return self._restart_phase
            self._restart_phase = PHASE_CONTINUE
            self._restart_remaining = set(self._participants())
            self._phase_started_ts = time.time()
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("检查员 %s 判定为【继续游戏】，通知全体点击「继续游戏」", robot_id)
        return PHASE_CONTINUE

    def checker_found_settle(self, robot_id: str) -> str:
        """检查员判定为【结算】界面 → 通知全体，随机选一台当结算方。

        用户需求（11-12）：
          「对局结束时所有机器人停止问询，**随机**选 1 个机器人判断：
            继续游戏 → 通知所有机器人当前状态为小局结算；
            结算 → 该机器人点【结算】→【再来一局】→ 通知其他机器人点【同意】」

        **判断员（检查员）也可以是结算方**（用户 11-12 明确）：
        从**全部执行区**里随机选，不做角色排除。括号里的"不是结算方"
        指的是"随机选、不预先指定"，而非"必须与判断员不同"。

        Returns: 切换后的阶段。
        """
        with self._notify_cv:
            if self._restart_phase != PHASE_CHECK:
                return self._restart_phase
            self._restart_phase = PHASE_SETTLE
            pool = sorted(self._exec) or [robot_id]
            self._settle_actor = random.choice(pool)
            self._restart_remaining = set()
            self._agree_done = set()
            self._ready_done = set()
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("检查员 %s 判定为【结算】→ 通知全体；"
                    "随机选中 %s 点「结算」→「再来一局」，"
                    "点完再通知其余机器人点「同意」",
                    robot_id, self._settle_actor)
        return PHASE_SETTLE

    def mark_deck_exhausted(self, robot_id: str = "") -> str:
        """标记「牌堆摸完」流局，进入重开局流程。

        血战到底：4 人局摸完牌堆若只剩 <2 家未胡，本小局结束。

        **重要**（用户 13:2x 澄清）：
            流局后游戏会进入**小局结算界面，且带「继续游戏」按钮**。
            所以这里**不能跳过 CONTINUE 阶段**，也不能直接设成 SETTLE。

        正确做法：
            只做「进入重开局流程 + 打流局标记」，
            **阶段保持 CHECK**，交给检查员按实际界面判定：
              · 看到「继续游戏」→ 走 CONTINUE（正常流局路径）
              · 看到「结算」    → 走 SETTLE（大局也结束了）

        Returns: 当前阶段（通常为 check）。
        """
        with self._notify_cv:
            self._deck_exhausted = True
            if not self._restart_mode:
                self._restart_mode = True
                self._restart_remaining = set(self._participants())
                pool = sorted(self._exec)
                self._checker = (pool[0] if pool else robot_id)
                self._restart_phase = PHASE_CHECK
                self._phase_started_ts = time.time()
                self._settle_actor = None
                self._agree_done = set()
                self._ready_done = set()
                self._notify_gen += 1
                self._notify_cv.notify_all()
        logger.info("牌堆摸完流局（报告者 %s）→ 进入重开局流程，"
                    "由检查员 %s 判定界面（流局后仍有「继续游戏」）",
                    robot_id, self._checker)
        return self._restart_phase

    def is_deck_exhausted(self) -> bool:
        """本小局是否因牌堆摸完而结束。"""
        return self._deck_exhausted

    def clear_deck_exhausted(self) -> None:
        """新一局开始时清除流局标记。"""
        with self._notify_cv:
            self._deck_exhausted = False

    def continue_failed(self, robot_id: str) -> str:
        """「继续游戏」反复找不到 → 兜底转入结算流程。

        可从 check 阶段（检查员误判兜底）或 continue 阶段（有人始终点不到）调用。
        注意不能直接转调 checker_found_settle：它只接受 PHASE_CHECK，
        在 continue 阶段会原样返回、兜底失效（实测状态机验证时发现）。
        """
        with self._notify_cv:
            if self._restart_phase not in (PHASE_CHECK, PHASE_CONTINUE):
                return self._restart_phase
            self._restart_phase = PHASE_SETTLE
            # 有检查员就用检查员，否则用最先报告的那个机器人
            self._settle_actor = self._checker or robot_id
            self._restart_remaining = set()
            self._agree_done = set()
            self._ready_done = set()
            self._phase_started_ts = time.time()
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("「继续游戏」流程失败，转入结算兜底：由 %s 点「结算」", self._settle_actor)
        return PHASE_SETTLE

    def mark_settle_done(self, robot_id: str) -> bool:
        """点完「结算」→ 进入「再来一局」阶段。"""
        with self._notify_cv:
            if self._restart_phase != PHASE_SETTLE:
                return False
            self._restart_phase = PHASE_AGAIN
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("机器人 %s 已点「结算」，进入再来一局阶段", robot_id)
        return True

    def mark_again_done(self, robot_id: str) -> bool:
        """点完「再来一局」→ 其余机器人开始点「同意」。

        **允许从 `settle` 直接跳到 `agree`**（用户 12-30 实测）：
        界面是 `bigsettle_noinvite` / `bigsettle_invite` 时，`_step_settle`
        的 `_skip_settle` 为 True → **不点「结算」、直接点「再来一局」** →
        `mark_settle_done()` 从未被调用 → `_restart_phase` 还是 `settle` →
        这里 `phase != PHASE_AGAIN` 返回 False → **状态机永远停在 settle**
        （日志里「重开局流程：阶段=settle」刷屏，agree/ready/continue 全靠兜底）。
        现在 `settle` 也接受：等价于「结算已做过」。
        """
        with self._notify_cv:
            if self._restart_phase not in (PHASE_SETTLE, PHASE_AGAIN):
                return False
            self._restart_phase = PHASE_AGREE
            # **发起者也计入完成**（用户 12-23 规则 6）：大局结算阶段 n/n =
            #   「点【结算】-【再来一局】的 1 人」+「点【同意】的 n-1 人」，
            #   原来把发起者排除 → n/n 永远差 1。
            self._agree_done = {robot_id} if robot_id else set()
            # **记录 agree 起始时间**（用户 11-17）：供"创建房间失败"判定超时
            self._agree_started_ts = time.time()
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("机器人 %s 已点「再来一局」，等待其余机器人点「同意」", robot_id)
        return True

    # ------------------------------------------------------------------
    # 「再来一局」点击确认机制（用户 11-13）
    #
    # 场景：检查员点完「再来一局」后通知大家点「同意」，
    # 但其他机器人可能**找不到「同意」按钮**（邀请框还没弹出来，
    # 或者检查员那次其实没点成功）。
    #
    # 处理：点不到「同意」的机器人**回问检查员**要一个确认：
    #   · 检查员确认成功 → 大家重新检查邀请框（再等等就会弹）
    #   · 检查员确认失败 → 检查员**重新点**「再来一局」，然后重新通知
    # ------------------------------------------------------------------

    def request_again_confirm(self, asker: str = "") -> bool:
        """其他机器人请求检查员确认「再来一局」是否点成功。

        Returns: True 表示请求已登记（同一次只会登记一次，避免刷屏）
        """
        with self._notify_cv:
            if self._again_confirm_pending:
                return False
            self._again_confirm_pending = True
            self._again_confirm_asker = asker or ""
            self._again_confirm_gen = int(
                getattr(self, "_again_confirm_gen", 0)) + 1
            self._notify_cv.notify_all()
        logger.info("[重开局] %s 请求确认「再来一局」是否点成功", asker or "-")
        return True

    def take_again_confirm_request(self):
        """检查员取走待处理的确认请求（取走即清空）。

        Returns: 请求方 robot_id，没有请求返回 None
        """
        with self._notify_cv:
            if not self._again_confirm_pending:
                return None
            who = self._again_confirm_asker
            self._again_confirm_pending = False
            self._again_confirm_asker = ""
            return who or "?"

    def reply_again_confirm(self, ok: bool, actor: str = "") -> None:
        """检查员回复确认结果。

        Args:
            ok: True=「再来一局」已点成功；False=没点成功（需要重点）
        """
        with self._notify_cv:
            self._again_confirm_ok = bool(ok)
            self._again_confirm_by = actor or ""
            self._again_confirm_ready = True
            self._again_confirm_gen = int(
                getattr(self, "_again_confirm_gen", 0)) + 1
            self._notify_cv.notify_all()
        logger.info("[重开局] 确认结果：再来一局%s（%s）",
                    "已点成功" if ok else "未点成功，需重新点击", actor or "-")

    def again_confirm_result(self):
        """其他机器人读取确认结果。

        Returns: (ready, ok)
            ready=False → 还没有结果
            ready=True, ok=True  → 已点成功，重新检查邀请框
            ready=True, ok=False → 没点成功，等检查员重新点击
        """
        with self._notify_cv:
            return (bool(getattr(self, "_again_confirm_ready", False)),
                    bool(getattr(self, "_again_confirm_ok", False)))

    def wait_again_confirm(self, timeout: float = 3.0):
        """等待检查员确认结果（带超时）。

        Returns: (ready, ok)
        """
        with self._notify_cv:
            if not getattr(self, "_again_confirm_ready", False):
                self._notify_cv.wait(timeout)
            return (bool(getattr(self, "_again_confirm_ready", False)),
                    bool(getattr(self, "_again_confirm_ok", False)))

    def clear_again_confirm(self) -> None:
        """新一轮重开局 → 清空确认状态。"""
        with self._notify_cv:
            self._again_confirm_pending = False
            self._again_confirm_asker = ""
            self._again_confirm_ready = False
            self._again_confirm_ok = False
            self._again_confirm_by = ""

    # ------------------------------------------------------------------
    # 创建房间失败 → 回退到 check（用户 11-17 流程图）
    #
    # 流程要求：「任意机器人未检查到 2 种情况，视为创建房间失败，
    #            调查员回退判断大局是否结束检查」
    #
    # 2 种情况指：① 大局结算界面有邀请按钮（未加入）
    #             ② 显示【邀请好友】/【准备】按钮（已加入）
    # 都检测不到 → 房间创建失败 → 回退 check，让检查员重新判定。
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 「未检查到 2 种状态」上报机制（用户 11-17 流程图）
    #
    # 机器人检查当前阶段状态，若**两种特征都不存在** → 上报"需要回退"。
    # 调查员收齐后**统一执行回退**（用户确认：不由各机自行回退）。
    # ------------------------------------------------------------------

    def report_not_found(self, robot_id: str, phase: str = "") -> int:
        """某机器人上报：当前阶段「未检查到 2 种状态」。

        Returns: 已上报台数
        """
        with self._notify_cv:
            if not hasattr(self, "_not_found_reports"):
                self._not_found_reports = {}
            p = phase or (getattr(self, "_pre_phase", "") or "")
            s = self._not_found_reports.setdefault(p, set())
            s.add(robot_id)
            n = len(s)
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.warning("[阶段检查] %s 上报：阶段 %s 未检查到 2 种状态（累计 %d 台）",
                       robot_id, p or "-", n)
        return n

    def clear_not_found(self, phase: str = "") -> None:
        """清空未检查到上报（进入新阶段/回退后调用）。"""
        with self._notify_cv:
            if not hasattr(self, "_not_found_reports"):
                self._not_found_reports = {}
            if phase:
                self._not_found_reports.pop(phase, None)
            else:
                self._not_found_reports.clear()

    def not_found_count(self, phase: str = "") -> int:
        """当前阶段已上报"未检查到"的台数。"""
        with self._notify_cv:
            reps = getattr(self, "_not_found_reports", {}) or {}
            p = phase or (getattr(self, "_pre_phase", "") or "")
            return len(reps.get(p, set()))

    def should_rollback_by_reports(self, phase: str = "") -> bool:
        """是否应因"未检查到上报"而回退。

        条件：**任意一台**上报未检查到即回退
        （流程原文：「任意机器人未检查到 2 种情况，视为…失败」）。
        """
        # **回退收紧为「多数台未检查到」**（用户 12-24 实测抖动）：
        #   原来「任意 1 台未检查到即回退」→ 单台慢半拍就回退，
        #   紧接着别的台又报完成 → 又推进 → 阶段来回摆
        #   （实测 11:03:23-24 exchange ↔ ready 各一次）。
        _need = len(set(self._participants()))
        _nf = self.not_found_count(phase)
        if _need <= 0:
            return _nf >= 1
        return _nf > (_need / 2.0)

    def begin_agree_watch(self) -> None:
        """进入 agree 阶段时记录起始时间（供失败回退判定）。"""
        with self._notify_cv:
            self._agree_started_ts = time.time()

    def agree_failed(self, timeout: float = 12.0) -> bool:
        """agree 阶段是否已超时（可能创建房间失败）。

        Returns: True 表示该回退了
        """
        with self._notify_cv:
            if self._restart_phase != PHASE_AGREE:
                return False
            started = float(getattr(self, "_agree_started_ts", 0.0) or 0.0)
            if started <= 0:
                self._agree_started_ts = time.time()
                return False
            return (time.time() - started) > float(timeout)

    def rollback_to_check(self, reason: str = "") -> str:
        """回退到 check 阶段，由检查员重新判定（创建房间失败时用）。

        Returns: 回退后的阶段
        """
        with self._notify_cv:
            if not self._restart_mode:
                return ""
            self._restart_phase = PHASE_CHECK
            self._restart_remaining = set(self._participants())
            self._agree_done = set()
            self._settle_actor = None
            self._phase_started_ts = time.time()
            self._agree_started_ts = 0.0
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.warning("[重开局] 创建房间失败（%s）→ 回退到 check 重新判定",
                       reason or "-")
        return PHASE_CHECK

    def force_advance_by_button(self, robot_id: str, button: str) -> bool:
        """兜底点击某个结算按钮后，**强制**把状态机推进到对应阶段。

        背景（实测 16:44）：
            正常流程里 mark_* 只在特定阶段才生效（防止乱推进）。
            但兜底点击是"看到什么点什么"，此时阶段可能已经对不上了，
            mark_* 会返回 False → 状态机与画面脱节 → 后续全员卡死。

        Args:
            robot_id: 点击的机器人 id
            button: "zailiayiju" / "tongyi" / "jiesuan"

        Returns: True 表示状态机已推进
        """
        with self._notify_cv:
            if button == "zailiayiju":
                # 「再来一局」→ 同意阶段
                #
                # **允许从任意结算阶段推进**：兜底场景下阶段可能已错位
                # （实测 16:44 卡片在 agree 阶段，但界面上的「再来一局」
                #  才刚出现 —— 说明状态机落后于画面）。
                # 这里不限制来源阶段，只要界面上点了「再来一局」就推进。
                if self._restart_phase == PHASE_AGREE:
                    # 已经在同意阶段，说明状态机其实对得上，
                    # 只是当时点「再来一局」没生效 —— 保持阶段不变即可。
                    self._notify_gen += 1
                    self._notify_cv.notify_all()
                    return False
                self._restart_phase = PHASE_AGREE
                self._agree_done = set()
                self._notify_gen += 1
                self._notify_cv.notify_all()
                logger.info("兜底：机器人 %s 已点「再来一局」，进入同意阶段",
                            robot_id)
                return True
            if button == "tongyi":
                # 「同意」→ 全部同意则进准备阶段
                self._agree_done.add(robot_id)
                need = set(self._exec) - ({self._settle_actor}
                                          if self._settle_actor else set())
                if need - self._agree_done:
                    self._notify_gen += 1
                    self._notify_cv.notify_all()
                    return False
                self._restart_phase = PHASE_READY
                self._ready_done = set()
                self._notify_gen += 1
                self._notify_cv.notify_all()
                logger.info("兜底：其余机器人已全部「同意」，进入准备阶段")
                return True
            if button == "jiesuan":
                # 「结算」→ 再来一局阶段
                #
                # 正常流程里 mark_settle_done() 负责推进，这里是兜底。
                # PHASE_SETTLE 说明已经在"等点结算"阶段 → 推进到 again；
                # PHASE_CHECK / PHASE_CONTINUE 说明还没开始结算流程 → 也推进。
                if self._restart_phase in (PHASE_CHECK, PHASE_CONTINUE,
                                           PHASE_SETTLE):
                    self._restart_phase = PHASE_AGAIN
                    self._notify_gen += 1
                    self._notify_cv.notify_all()
                    logger.info("兜底：机器人 %s 已点「结算」，进入再来一局阶段",
                                robot_id)
                    return True
                return False
            return False

    def mark_agree_done(self, robot_id: str) -> bool:
        """某机器人点了「同意」。

        Returns: True 表示除 settle_actor 外的机器人都已同意，进入准备阶段。
        """
        with self._notify_cv:
            # **先点【同意】也要记上**（用户 12-24）：实测 17:18:36 机器人2
            #   先点了【同意】（此时阶段还是 settle），17:18:38 机器人1 才点
            #   【再来一局】把阶段推到 agree → 前者被拒 → 「已加入 1/2」漏 1 台。
            #   所以只要有结算流程在跑就记录意图，阶段只决定"何时推进"。
            if self._restart_phase not in (PHASE_SETTLE, PHASE_AGAIN,
                                           PHASE_AGREE):
                return False
            if robot_id == self._settle_actor:
                return False          # 发起者不需要点【同意】
            self._agree_done.add(robot_id)
            self._agree_done.add(robot_id)
            need = set(self._exec) - ({self._settle_actor} if self._settle_actor else set())
            if need - self._agree_done:
                self._notify_gen += 1
                self._notify_cv.notify_all()
                return False
            self._restart_phase = PHASE_READY
            # **已加入清空**（用户 12-24）：本轮结算结束，下一轮重新统计。
            self._agree_done = set()
            # **同意齐了 → 清掉旧的界面上报**（用户 12-24）：画面已经变成
            #   准备界面，残留的 settle 上报会让调查员误判「又有结算」→
            #   `begin_restart(force=True)` 把全场拉回 settle（实测
            #   10:02:32 大局完成 → 10:02:34 又回 settle，死循环）。
            try:
                self._screen_reports = {}
            except Exception:
                pass
            self._ready_done = set()
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("其余机器人已全部「同意」，进入准备阶段")
        return True

    # ------------------------------------------------------------------
    # 开局前置阶段计数：定缺 / 换三张
    #   与「准备」一样，必须**所有机器人**都完成才进入下一阶段
    # ------------------------------------------------------------------

    def pre_phase(self) -> str:
        """当前前置阶段：""/ready/dingque/exchange。"""
        return getattr(self, "_pre_phase", "")

    def push_pre_phase(self, phase: str) -> None:
        """进入新的前置阶段，同时把当前阶段记入「上一阶段」栈。

        用户 11-17 流程图要求：阶段「未进入」时**回退上一阶段**。
        要回退就必须知道上一阶段是什么，所以这里维护一个栈。
        """
        with self._notify_cv:
            cur = getattr(self, "_pre_phase", "") or ""
            if cur and cur != phase:
                stack = getattr(self, "_pre_phase_stack", None)
                if stack is None:
                    stack = []
                    self._pre_phase_stack = stack
                # 避免连续重复（同阶段重复 push 无意义）
                if not stack or stack[-1] != cur:
                    stack.append(cur)
                    if len(stack) > 8:
                        stack.pop(0)
            self._pre_phase = phase
            self._phase_started_ts = time.time()
            # 进入新阶段 → 清掉该阶段的"未检查到"上报（用户 11-17）
            try:
                reps = getattr(self, "_not_found_reports", None)
                if isinstance(reps, dict):
                    reps.pop(phase, None)
            except Exception:
                pass
            # 新阶段开始 → 清"已完成"上报（用户 12-03 流程图）
            try:
                done_reps = getattr(self, "_stage_done_reports", None)
                if isinstance(done_reps, dict):
                    done_reps.pop(phase, None)
            except Exception:
                pass
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("[前置阶段] 进入 %s", phase)

    # ------------------------------------------------------------------
    # 阶段播报（用户 12-03 流程图：调查员驱动 + 机器人静默）
    # ------------------------------------------------------------------

    def announce_stage(self, phase: str, reason: str = "") -> None:
        """调查员播报进入阶段 phase，通知所有机器人开始检查。

        流程图（用户 12-03）：
          · 准备阶段结束，进入换三张流程，调查员确认进入换三张流程
          · 机器人收到通知才检查本机状态（未做→点→上报 / 已做→上报 /
            未检查到→上报回退）
          · 没收到通知前**静默**（不自主轮询探测）
        """
        with self._notify_cv:
            self._notify_target = ""   # 阶段切换 → 清定向目标
            self._stage_announcement = (phase, time.time())
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("[阶段播报] 进入 %s%s",
                    phase, ("（%s）" % reason) if reason else "")

    def stage_announcement(self) -> tuple:
        """当前阶段播报 (phase, ts)；无播报返回 ("", 0)。"""
        with self._notify_cv:
            ann = getattr(self, "_stage_announcement", None)
            if not ann:
                return ("", 0.0)
            return (str(ann[0] or ""), float(ann[1] or 0.0))

    def stage_done_count(self, phase: str = "") -> int:
        """当前阶段已上报"完成"的台数。"""
        with self._notify_cv:
            reps = getattr(self, "_stage_done_reports", None)
            if not isinstance(reps, dict):
                return 0
            p = phase or (getattr(self, "_pre_phase", "") or "")
            return len(reps.get(p, set()))

    def stage_all_done(self, phase: str = "") -> bool:
        """当前阶段是否所有参与机器人都已上报完成。

        **口径用 `_participants()`**（用户 12-21）：与 `mark_ready` 一致，
        避免 `_exec` 漏算导致阶段永远凑不齐。
        """
        with self._notify_cv:
            # **报听检查是正式阶段**（用户 12-24）：收齐口径用
            #   `baoting_all_done()`（含庄家身份上报 + 闲家上报）。
            if phase == "baoting":
                return self.baoting_all_done()
            need = set(self._participants())
            reps = getattr(self, "_stage_done_reports", None)
            if not isinstance(reps, dict):
                reps = {}
                self._stage_done_reports = reps
            p = phase or (getattr(self, "_pre_phase", "") or "")
            done = reps.get(p, set())
            return bool(need) and need.issubset(done)

    def report_stage_action_done(self, robot_id: str, phase: str = "") -> None:
        """机器人上报"本阶段动作已完成"（点过按钮 / 本来就已做）。

        与 report_stage_done（等待阶段收齐）不同：这里按前置阶段名
        分桶记录，供调查员判断"全部已做 → 推进下一阶段"。
        """
        with self._notify_cv:
            if not hasattr(self, "_stage_done_reports"):
                self._stage_done_reports = {}
            p = phase or (getattr(self, "_pre_phase", "") or "")
            s = self._stage_done_reports.setdefault(p, set())
            s.add(robot_id)
            # **记录该阶段第一个上报时刻**（用户 12-23）：调查员据此在 5 秒后
            # 向仍未上报的玩家定向通知"当前阶段"。
            self.note_phase_first_report(p)
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("[阶段检查] %s 上报：%s 阶段动作完成（%d/%d）",
                    robot_id, p or "-", self.stage_done_count(p),
                    len(self._exec or []))

    _STAGE_SCREENS = {
        "ready": ("ready", "ready_done", "waiting", "lobby",
                  "settle_continue"),
        "exchange": ("exchange",),
        "dingque": ("dingque",),
        "baoting": ("playing", "baoting"),
    }

    def _fresh_screen_map(self, within: float = 8.0) -> dict:
        """各机器人**新鲜**界面判定 {rid: screen}（丢弃过期上报）。"""
        _out = {}
        _now = time.time()
        try:
            for _rid, _rep in (self._screen_reports or {}).items():
                if not isinstance(_rep, dict):
                    continue
                try:
                    _ts = float(_rep.get("ts", 0.0) or 0.0)
                except Exception:
                    _ts = 0.0
                if within > 0 and (not _ts or (_now - _ts) > within):
                    continue
                _out[_rid] = str(_rep.get("screen", "") or "")
        except Exception:
            return {}
        return _out

    def stage_unchecked_ids(self, phase: str = "",
                            within: float = 8.0) -> set:
        """**界面不在当前阶段**的参与者（用户 12-24）。

        用于两件事：① 推进前要求「全员界面一致」；② 回退判定只在多数台
        不在该阶段时才触发（单台慢半拍不再造成阶段来回摆）。
        """
        _p = phase or (getattr(self, "_pre_phase", "") or "")
        _allowed = self._STAGE_SCREENS.get(_p, ())
        if not _allowed:
            return set()
        _scr = self._fresh_screen_map(within)
        _need = set(self._participants())
        # **没有新鲜上报 ≠ 界面不一致**：过期/缺失按"未知"处理，不算未检查到，
        #   否则某台短暂没上报就会假回退；推进仍由 `stage_all_done()`
        #   （动作完成）把关，不会漏掉它。
        return set(r for r in _need
                   if (_scr.get(r, "") and
                       _scr.get(r, "") not in _allowed))

    def stage_screen_consistent(self, phase: str = "",
                                within: float = 8.0) -> bool:
        """**全员界面是否都落在当前阶段**（推进前置条件）。"""
        _p = phase or (getattr(self, "_pre_phase", "") or "")
        _allowed = self._STAGE_SCREENS.get(_p, ())
        if not _allowed:
            return True
        return not self.stage_unchecked_ids(_p, within)

    def advance_stage_if_done(self, next_phase: str, reason: str = "") -> bool:
        """调查员：当前阶段全部已做 → 推进到 next_phase（重新播报）。

        Returns: True 表示确实推进了。
        """
        with self._notify_cv:
            cur = getattr(self, "_pre_phase", "") or ""
            reps = getattr(self._stage_done_reports if hasattr(
                self, "_stage_done_reports") else "_x", "get", lambda *_: None)
        # 全部已做才推进
        if not self.stage_all_done():
            return False
        # 推进前清当前阶段的完成上报（用户 12-03 流程图）
        with self._notify_cv:
            cur2 = getattr(self, "_pre_phase", "") or ""
            try:
                reps = getattr(self, "_stage_done_reports", None)
                if isinstance(reps, dict):
                    reps.pop(cur2, None)
            except Exception:
                pass
        self.push_pre_phase(next_phase)
        with self._notify_cv:
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("[阶段播报] %s 全员完成 → 推进到 %s%s",
                    cur or "-", next_phase,
                    ("（%s）" % reason) if reason else "")
        return True

    def rollback_pre_phase(self, reason: str = "") -> str:
        """回退到上一个前置阶段（用户 11-17 流程图）。

        Returns: 回退到的阶段名；没有可回退的返回 ""
        """
        with self._notify_cv:
            stack = getattr(self, "_pre_phase_stack", None) or []
            cur = getattr(self, "_pre_phase", "") or ""
            if not stack:
                logger.warning("[前置阶段] %s 无可回退阶段（当前 %s）",
                               reason or "回退请求", cur)
                return ""
            prev = stack.pop()
            self._pre_phase = prev
            self._phase_started_ts = time.time()
            # 回退后清"已完成"上报：机器人要重新检查（用户 12-03 流程图）
            try:
                reps = getattr(self, "_stage_done_reports", None)
                if isinstance(reps, dict):
                    reps.pop(cur, None)
            except Exception:
                pass
            # 回退后要清掉该阶段的完成记录，让各机重新做一遍
            try:
                if prev == "ready":
                    self._ready_done = set()
                elif prev == "exchange":
                    self._exchange_done = set()
                elif prev == "dingque":
                    self._dingque_done = set()
            except Exception:
                pass
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.warning("[前置阶段] 回退：%s → %s（原因：%s）",
                       cur, prev, reason or "-")
        return prev

    def pre_phase_age(self) -> float:
        """当前前置阶段已持续时间（秒）。"""
        started = float(getattr(self, "_phase_started_ts", 0.0) or 0.0)
        if not started:
            return 0.0
        return max(0.0, time.time() - started)

    def set_pre_phase(self, phase: str) -> None:
        """设置当前前置阶段，切换时清空对应的完成集合。"""
        with self._notify_cv:
            # **进入前置阶段（准备/换三张/报听）→ 结算已结束，解除保护**
            if str(phase or "") in ("ready", "exchange", "baoting", "dingque"):
                self._hu_settle_pending = False
            self._notify_target = ""   # 阶段切换 → 清定向目标
            if self._pre_phase == phase:
                return
            self._pre_phase = phase
            if phase == "dingque":
                self._dingque_done = set()
            elif phase == "exchange":
                self._exchange_done = set()
            elif phase == "ready":
                self._ready_done = set()
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("进入前置阶段：%s（等待 %d 个机器人）", phase or "(无)", len(self._exec))

    def mark_dingque_done(self, robot_id: str) -> bool:
        """某机器人已完成定缺。

        Returns: True 表示所有机器人都已定缺，可以进入下一阶段。
        """
        with self._notify_cv:
            self._dingque_done.add(robot_id)
            need = self._participants() or {robot_id}
            left = need - self._dingque_done
            if left:
                self._notify_gen += 1
                self._notify_cv.notify_all()
                logger.info("机器人 %s 已定缺，还差 %d 个：%s",
                            robot_id, len(left), sorted(left))
                return False
            self._pre_phase = ""
        logger.info("所有机器人已定缺（%d 个），进入下一阶段", len(need))
        return True

    def mark_exchange_done(self, robot_id: str) -> bool:
        """某机器人已完成换三张。

        Returns: True 表示所有机器人都已完成，可以进入下一阶段。
        """
        with self._notify_cv:
            self._exchange_done.add(robot_id)
            need = self._participants() or {robot_id}
            left = need - self._exchange_done
            if left:
                self._notify_gen += 1
                self._notify_cv.notify_all()
                logger.info("机器人 %s 已换三张，还差 %d 个：%s",
                            robot_id, len(left), sorted(left))
                return False
            self._pre_phase = ""
        logger.info("所有机器人已换三张（%d 个），进入下一阶段", len(need))
        return True

    # ------------------------------------------------------------------
    # 全局准备状态标识
    # ------------------------------------------------------------------

    def _participants(self) -> set:
        """**参与对局的机器人**（用户 12-17）。

        判据：**绑定了设备、且不是调查员**。`_exec` 可能只含一部分机器人
        （其余在待命区），用它判"全体是否已准备"会失真 —— 实测 23:04：
        `_exec={robot_2}` → 「全部已准备（1/1）」→ 重置 → 无限循环，牌局不动。
        """
        try:
            ids = {r.id for r in self._robots.values()
                   if getattr(r, "emulator_indexes", None)
                   and not getattr(r, "is_checker_only", False)}
        except Exception:
            ids = set()
        return ids or set(self._exec)

    def reset_ready_state(self, reason: str = "") -> None:
        """进入小局结算界面 → 所有玩家准备状态置为**未准备**。

        用户需求：只要有机器人检测到进入小局结算界面，
        全场就该统一为"未准备"，然后各机各自点自己的按钮。
        """
        with self._notify_cv:
            _need0 = self._participants()
            self._ready_state = {rid: False for rid in _need0}
            self._ready_done = set()
            self._exchange_done = set()
            self._dingque_done = set()
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("准备状态重置为未准备（%d 个机器人）%s",
                    len(_need0), ("：" + reason) if reason else "")

    def mark_ready(self, robot_id: str) -> bool:
        """标记某机器人**已准备**（点了「继续游戏」或「准备」）。

        Returns: True 表示全体都已就绪（已准备人数 == 机器人数）。
        """
        with self._notify_cv:
            self._ready_state[robot_id] = True
            # **记录准备阶段第一个上报时刻**（用户 12-23）
            self.note_phase_first_report("ready")
            need = self._participants() or {robot_id}
            done = set(rid for rid, ok in self._ready_state.items() if ok)
            left = need - done
            if left:
                self._notify_gen += 1
                self._notify_cv.notify_all()
                logger.info("机器人 %s 已准备，还差 %d 个：%s",
                            robot_id, len(left), sorted(left))
                return False
            self._notify_gen += 1
            self._notify_cv.notify_all()
        logger.info("全部机器人已准备（%d/%d），进入对局流程检查",
                    len(done), len(need))
        return True

    def is_ready(self, robot_id: str) -> bool:
        """某机器人是否已准备。"""
        return bool(self._ready_state.get(robot_id, False))

    def ready_count(self) -> int:
        """已准备人数（只算参与对局的机器人）。"""
        need = self._participants()
        return sum(1 for rid, ok in self._ready_state.items()
                   if ok and rid in need)

    def ready_total(self) -> int:
        """参与对局人数。

        **口径统一为 `_participants()`**（用户 12-21）：原来用 `_exec`，
        而 `mark_ready()` 用的是 `_participants()`（有设备且非调查员）——
        两边不一致时「已准备 N/M」会算错，且永远凑不齐。
        """
        return len(self._participants())

    def ready_summary(self) -> tuple:
        """准备阶段汇总 (已准备, 总数, 还差几个)，供调查员统一打印。"""
        need = self._participants()
        # **两套"已准备"分桶、展示时合并**（用户 12-24）：
        #   _ready_done/_ready_state = 准备阶段点【准备】；
        #   _continue_ready          = 结算(继续游戏)点【继续游戏】。
        #   原来 mark_continue_done 直接写 _ready_done → 两套串数。
        _cont = set(getattr(self, "_continue_ready", set()) or set())
        _ready = set(r for r, ok in (getattr(self, "_ready_state", {}) or {}).items()
                     if ok and r in need)
        _ready |= set(getattr(self, "_ready_done", set()) or set()) & need
        done = _ready | (_cont & need)
        return (len(done), len(need), len(need - done))

    def in_ready_phase(self) -> bool:
        """当前是否处于**准备阶段**（用户 12-21 状态机）。

        准备阶段 = 小局结算点【继续游戏】 → 再来一局点【准备】 → 全员已准备。
          · `_restart_mode` 且 `_restart_phase == "continue"`（小局结算，
            各机点【继续游戏】）→ 是
          · 非重开局时 `_pre_phase == "ready"`（准备界面，各机点【准备】）→ 是
          · 大局结算（settle / again / agree）、换三张（exchange）、
            定缺（dingque）、playing（`_pre_phase` 为空）→ **不是**

        准备状态**只在准备阶段**才有意义；换三张一开始就不再判断。
        """
        try:
            if self._restart_mode:
                return self._restart_phase == PHASE_CONTINUE
            return str(getattr(self, "_pre_phase", "") or "") == "ready"
        except Exception:
            return False

    def enter_ready_phase(self) -> None:
        """进入**新一轮准备阶段**：重新统计上报状态（用户 12-21）。

        每小局开始（`begin_restart`）调一次：
          · 准备状态全部置为未准备（上一轮的 True 不能残留）
          · 清空准备阶段的动作上报（`_stage_done_reports["ready"]`）
          · 把前置阶段切到 `ready`，让调查员的阶段机重新播报

        幂等：已经在 ready 阶段时重复调用只做重置，不会来回切阶段。
        """
        try:
            with self._notify_cv:
                need = self._participants()
                self._ready_state = {rid: False for rid in need}
                self._ready_done = set()
                self._continue_ready = set()   # 继续游戏桶也要清（用户 12-24）
                # **新一轮的换三张/定缺也要清零**（用户 12-23）：
                #   否则上一局的 `_exchange_done` 残留 → 本局只要 1 台点确定
                #   就判「全部机器人完成」，换三张被跳过。
                self._exchange_done = set()
                self._dingque_done = set()
                # **新一轮准备阶段 → 重置催报状态**（用户 12-23）：
                #   上一轮的"第一个上报时刻"和"已催过谁"都要清，
                #   否则新一局不会重新催未上报的玩家。
                try:
                    _d = getattr(self, "_phase_first_report", None)
                    if isinstance(_d, dict):
                        _d.pop("ready", None)
                    _pr = getattr(self, "_phase_prompted", None)
                    if isinstance(_pr, dict):
                        _pr.pop("ready", None)
                except Exception:
                    pass
                try:
                    if isinstance(getattr(self, "_stage_done_reports", None),
                                  dict):
                        self._stage_done_reports.pop("ready", None)
                except Exception:
                    pass
                if str(getattr(self, "_pre_phase", "") or "") != "ready":
                    self._pre_phase = "ready"
                    self._pre_phase_stack = list(
                        getattr(self, "_pre_phase_stack", None) or [])
                self._notify_gen += 1
                self._notify_cv.notify_all()
            logger.info("进入准备阶段（重新统计 %d 台）", len(need))
        except Exception as e:
            logger.warning("进入准备阶段异常：%s", e)

    def all_ready(self) -> bool:
        """是否全体都已准备（已准备人数 == 机器人数，且总数 > 0）。

        **重开局时所有玩家都重新开始**（用户 12-01）——已胡牌的玩家
        也要参与准备，不排除。
        """
        need = self._participants()
        if not need:
            return False
        done = set(rid for rid, ok in self._ready_state.items() if ok)
        return not (need - done)

    def ready_pending(self) -> int:
        """还有几个没准备。"""
        need = self._participants()
        done = set(rid for rid, ok in self._ready_state.items() if ok)
        return len(need - done)

    def pre_phase_pending(self) -> int:
        """当前前置阶段还剩几个机器人未完成。"""
        p = getattr(self, "_pre_phase", "")
        if p == "dingque":
            return len(set(self._exec) - self._dingque_done)
        if p == "exchange":
            return len(set(self._exec) - self._exchange_done)
        if p == "ready":
            return len(set(self._exec) - self._ready_done)
        # 没有阶段时，准备状态依然有意义（用户 17:43）
        if self._ready_done:
            return len(set(self._exec) - self._ready_done)
        return 0

    def mark_ready_done(self, robot_id: str) -> bool:
        """某机器人点了「准备」。

        两种场景共用：
          1) 重开局流程里的 ready 阶段（_restart_phase == PHASE_READY）
          2) 独立的前置准备阶段（_pre_phase == "ready"）

        Returns: True 表示所有机器人都准备好了。
        """
        import time as _diag_t
        _t0 = _diag_t.time()
        logger.info("[诊断] mark_ready_done 入口：%s（waiting _notify_cv）", robot_id)
        with self._notify_cv:
            _t1 = _diag_t.time()
            if _t1 - _t0 > 0.3:
                logger.warning("[诊断] mark_ready_done：%s 抢 _notify_cv 锁耗时 %.2fs"
                               "（锁被别的线程长期持有？）", robot_id, _t1 - _t0)
            in_restart = (self._restart_phase == PHASE_READY)
            in_pre = (getattr(self, "_pre_phase", "") == "ready")
            # **没有阶段时也要记账**（用户 17:43）：
            #   准备状态是全局的，不该绑死在某个阶段上。
            #   否则阶段一结束（如进入对局流程），后续 mark_ready_done
            #   全部失效 → "还差 N 个"永远不变。
            if not (in_restart or in_pre):
                if robot_id not in self._ready_done:
                    self._ready_done.add(robot_id)
                    # **必须唤醒**（bug 修复 12-03 实测 12:48）：
                    # 之前这里只加 gen 不 notify，等在 _wait_for_check
                    # 里的机器人（如刚上报完的它自己）不会被唤醒，
                    # 睡到被别的通知偶尔路过才醒（实测静默 37 秒）。
                    self._notify_gen += 1
                    self._notify_cv.notify_all()
                    # 记账同时开新一圈：准备完成 = 对局开始的起点，
                    # 上一局的圈记录必须清掉，否则 ask_circle_complete
                    # 用旧残留判定，永远"本圈尚未问询完"。
                    self._ask_circle_seen = set()
                return len(self._ready_done) >= len(set(self._exec))
            self._ready_done.add(robot_id)
            need = self._participants() or {robot_id}
            if need - self._ready_done:
                self._notify_gen += 1
                self._notify_cv.notify_all()
                logger.info("[诊断] mark_ready_done：%s 返回 False（还差 %d 个），耗时 %.2fs",
                            robot_id, len(need - self._ready_done), _diag_t.time() - _t0)
                return False
            # **全员就绪 = 新一局开始 → 恢复问询顺序**（用户 12-24）：
            #   胡牌玩家已被 `active_play_order()` 从顺序里剔除，
            #   新一局必须清空已胡记录，否则顺序永远缺人。
            try:
                self.reset_hu_done()
            except Exception:
                pass
            # 全员完成
            if in_pre:
                self._pre_phase = ""
        logger.info("[诊断] mark_ready_done：%s 全员就绪，耗时 %.2fs",
                    robot_id, _diag_t.time() - _t0)
        if in_restart:
            with self._notify_cv:
                self._finish_restart_locked()
            logger.info("所有机器人已「准备」，重开局流程结束，恢复首次出牌探测")
        else:
            logger.info("所有机器人已「准备」（前置阶段），进入下一阶段")
        return True

    def finish_restart(self, reason: str = "") -> None:
        """主动结束重开局流程（外部调用，内部加锁）。

        使用场景：兜底检测发现界面其实已经回到牌局中（有「请出牌」），
        说明这一局已经在打了，不该再卡在"点继续游戏"的阶段。
        不结束的话会死循环：continue → 检测不到按钮 → 兜底 → 又进 continue。
        """
        if not self._restart_mode:
            return
        # **胡牌结算流程中禁止被"界面像牌局"掐断**（用户 12-24）
        if getattr(self, "_hu_settle_pending", False):
            logger.info("[结算保护] 胡牌结算流程进行中，忽略 finish_restart(%s)",
                        reason or "外部结束")
            return
        with self._notify_cv:
            self._finish_restart_locked()
            # 记录结束时刻 → 供 begin_restart 防抖使用（见 begin_restart）
            self._restart_finished_ts = time.time()
            self._restart_skip_n = 0
        logger.info("重开局流程已结束（%s），恢复出牌问询", reason or "外部结束")

    def _finish_restart_locked(self) -> None:
        """结束重开局流程并重置调度（调用方需持有 _notify_cv）。"""
        # 供 begin_restart 防抖使用（用户 12-17）
        try:
            self._restart_finished_ts = time.time()
            self._restart_skip_n = 0
        except Exception:
            pass
        import time as _diag_t
        _t0 = _diag_t.time()
        logger.info("[诊断] _finish_restart_locked 入口（已持 _notify_cv，"
                    "即将抢 _turn_lock）")
        self._restart_phase = ""
        # 重开局结束 → 清定向目标（下一阶段各台各自处理）
        self._notify_target = ""
        self._restart_mode = False
        self._hu_settle_pending = False   # 结算流程真正完成，解除保护
        self._restart_remaining = set()
        self._checker = None
        self._settle_actor = None
        self._agree_done = set()
        self._ready_done = set()
        # **清掉等待阶段**（实测 20:27 死循环）：
        # 机器人1 走 all_ready 分支 finish_restart 后没调 end_stage，
        # 残留的 settle 阶段没收齐（机器人2 2 秒后才收到通知），
        # `stage_name()` 一直非空 → 已上报的机器人1 卡在
        # 「已上报本步完成，等待检查员通知」。
        # 重开局结束 = 阶段结束，这里一并清空。
        self._stage_name = ""
        self._stage_reported = set()
        self._stage_expected = set()
        self._stage_started_ts = 0.0
        self._stage_notified = set()
        # **清空界面上报**（用户 10:33 修复）：
        #   重开局完成 = 上一局彻底结束。各机器人残留的 settle 上报
        #   （max_age=10s 内仍有效）会让调查员又判成"settle" ->
        #   再次 begin_restart -> 无限循环。这里一并清空，
        #   让调查员等各机器人在新局重新上报后再判定。
        #   注意：本方法已持有 _notify_cv，不能调 clear_screen_reports()
        #   （会重入死锁），直接清字典。
        self._screen_reports = {}
        self._notify_gen += 1
        self._notify_cv.notify_all()
        with self._turn_lock:
            self._turn_queue = list(self._exec)
            self._first_actor = None
            self._turn_owner = None
            self._turn_lock.notify_all()
        _t1 = _diag_t.time()
        if _t1 - _t0 > 0.3:
            logger.warning("[诊断] _finish_restart_locked：抢 _turn_lock 耗时 %.2fs"
                           "（锁顺序反转/被长期持有？）", _t1 - _t0)
        # 修复：重开局结束 = 新一局开始，清掉所有机器人 loop 上的
        # 「已上报本步完成」标记。否则机器人2 上报「继续游戏」后
        # _stage_reported_once 一直 True，每次 step 在开头直接 return
        # （等检查员），永远不参与新一局的出牌问询，只剩机器人1
        # 检查员连续判断「问询下家」却永远轮不到机器人2（实测 13:35）。
        for rid in list(self._exec):
            rob = self._robots.get(rid)
            if rob is None:
                continue
            loop = getattr(rob, '_loop', None)
            if loop is None:
                continue
            try:
                loop._stage_reported_once = False
                loop._continue_done = False
            except Exception:
                pass

    def is_probe_turn(self, robot_id: str) -> bool:
        """当前是否轮到该机器人做"首出牌"探测（只有队列首位可以）。"""
        with self._turn_lock:
            if not self._turn_queue:
                return robot_id in self._exec
            return self._turn_queue[0] == robot_id

    def claim_first_actor(self, robot_id: str) -> bool:
        """首出牌者 = **问询顺序队首**（用户 12-10，取消探测）。

        原实现：启动后各家轮流探测「请出牌」，**第一个探测到的**成为
        首个出牌者（`claim_first_actor` 抢 `_first_actor` 标记）。
        这与"按庄家位置决定问询顺序"（`set_default_play_order`）重复，
        且依据错误（探测时机 vs 庄家位置）。

        现实现：首出牌者直接取 `_turn_queue[0]`——该队列已由
        `set_default_play_order` 按庄家身份排好（庄 → 下 → 对 → 上）。
        身份未收齐时队列还是 `_exec` 顺序，收齐后自动纠正。

        Returns: True 表示本机器人是首个出牌者
        """
        with self._turn_lock:
            if not self._turn_queue:
                return False
            _head = self._turn_queue[0]
            if self._first_actor is None:
                self._first_actor = _head
                self._turn_lock.notify_all()
                return _head == robot_id
            return self._first_actor == robot_id

    def first_actor(self) -> Optional[str]:
        """当前首出牌者。

        **用户 12-10**：取消探测后，首出牌者 = 问询顺序队首
        （`set_default_play_order` 按庄家位置排好），不再由探测争抢。
        """
        with self._turn_lock:
            if self._first_actor is not None:
                return self._first_actor
            if self._turn_queue:
                return self._turn_queue[0]
            return None

    def clear_first_actor(self) -> None:
        """新一轮（大家都跳过）时清除首出牌者标记。"""
        with self._turn_lock:
            self._first_actor = None

    def acquire_turn(self, robot_id: str, timeout: float = 0.5) -> bool:
        """等待轮到自己。

        执行区只有 1 个机器人时直接放行；多个时按队列轮转，
        上一个机器人完成操作后才轮到下一个。
        """
        with self._turn_lock:
            if len(self._exec) <= 1:
                self._turn_owner = robot_id
                return True
            if robot_id not in self._exec:
                return True
            deadline = time.time() + timeout
            while True:
                if not self._turn_queue:
                    self._turn_queue = list(self._exec)
                if self._turn_queue[0] == robot_id:
                    self._turn_owner = robot_id
                    return True
                remaining = deadline - time.time()
                if remaining <= 0:
                    return False
                self._turn_lock.wait(min(remaining, 0.2))

    def release_turn(self, robot_id: str, acted: bool = False) -> None:
        """当前机器人操作完毕，把轮次交给下一个。

        acted=True 表示刚刚真的执行了操作（出牌/点击）。
        此时若本轮已确定首个出牌者，则清除标记、恢复正常轮转，
        让下一个机器人接着问询。
        """
        # **报听阶段**（用户 12-07）：闲家完成报听说问询后标记；
        # 全部闲家问完 = 报听结束 → 恢复正常顺序（庄家优先）。
        _restore = False
        _roles = None
        with self._turn_lock:
            if self._turn_owner == robot_id:
                self._turn_owner = None
            if robot_id in self._turn_queue:
                self._turn_queue.remove(robot_id)
                self._turn_queue.append(robot_id)
            if acted and self._first_actor == robot_id:
                self._first_actor = None
            if (getattr(self, "_baoting_phase_active", False)
                    and robot_id in self._baoting_xianjia
                    and robot_id not in self._baoting_asked):
                self._baoting_asked.add(robot_id)
                # 问询日志（用户 12-07）：问询庄下/庄对/庄上
                _rn = self._baoting_role_names.get(robot_id, "")
                if _rn:
                    logger.info("问询%s", _rn)
                if self._baoting_asked >= self._baoting_xianjia:
                    # 全部闲家问完 → 报听问询结束 → 进入对局（庄家优先）
                    self._baoting_phase_active = False
                    self._baoting_asked = set()
                    self._baoting_xianjia = set()
                    self._baoting_role_names = {}
                    _roles = dict(self._mj_roles)
                    _restore = True
                    logger.info("报听问询结束，进入对局")
            self._turn_lock.notify_all()
        # 锁外恢复，避免重入 _turn_lock
        if _restore and _roles:
            self.set_default_play_order(_roles)

    def list_project_ids(self) -> List[str]:
        return self.kb.list_ids()

    def get_project(self, project_id: str) -> Optional[ProjectConfig]:
        return self.kb.get(project_id)

    def get_robot(self, robot_id: str) -> Optional[Robot]:
        return self._robots.get(robot_id)

    def assigned_emulators(self, robot_id: str) -> List[int]:
        r = self._robots.get(robot_id)
        return list(r.emulator_indexes) if r else []

    def get_owner(self, emulator_index: int) -> Optional[str]:
        return self._emulator_owner.get(emulator_index)

    # ------------------------------------------------------------------
    # 创建 / 删除
    # ------------------------------------------------------------------

    def add_robot(self,
                  name: str,
                  project_id: str,
                  emulator_indexes: Optional[List[int]] = None,
                  dry_run: bool = False,
                  auto_start: bool = False,
                  confirm_mode: bool = True,
                  ) -> Robot:
        """新增机器人。

        Args:
            name: 机器人显示名
            project_id: 知识库项目 id（必须存在于 self.kb）
            emulator_indexes: 分配给它的模拟器索引
            dry_run: 是否只记录不点击（新机器人默认 False，配合 confirm_mode 走人工确认）
            auto_start: 是否立刻启动 RobotLoop
            confirm_mode: 出牌前是否弹窗确认（默认 True）

        Returns:
            新创建的 Robot 对象（未启动的循环通过 robot.create_loop().start() 启动）
        """
        cfg = self.kb.get(project_id)
        if cfg is None:
            raise ValueError("项目 %s 不存在于知识库" % project_id)
        # 校验分配
        emulator_indexes = list(emulator_indexes or [])
        for idx in emulator_indexes:
            if self._emulator_owner.get(idx) and self._emulator_owner[idx] != "":
                raise ValueError("模拟器 %d 已被其他机器人占用" % idx)
        robot = Robot(
            name=name,
            project_config=cfg,
            emulator_manager=self.emulator_manager,
            screenshot_service=self.screenshot_service,
            template_manager=self.template_manager,
            emulator_indexes=emulator_indexes,
            dry_run=dry_run,
            confirm_mode=confirm_mode,
        )
        self._robots[robot.id] = robot
        self._standby.append(robot.id)
        for idx in emulator_indexes:
            self._emulator_owner[idx] = robot.id
        if auto_start:
            try:
                loop = robot.create_loop()
                robot._loop = loop
                loop.start()
            except Exception as e:
                logger.error("自动启动失败：%s", e)
        logger.info("新增机器人：%s @ %s, emulators=%s", name, project_id, emulator_indexes)
        self.save()
        return robot

    def remove_robot(self, robot_id: str) -> bool:
        r = self._robots.get(robot_id)
        if r is None:
            return False
        # 停止 loop（同步等待退出，避免残留线程访问已删除的对象）
        loop = getattr(r, "_loop", None)
        if loop is not None:
            try:
                loop.stop()
                try:
                    if hasattr(loop, "isRunning") and loop.isRunning():
                        if not loop.wait(8000):
                            loop.terminate()
                            loop.wait(2000)
                except Exception:
                    pass
            except Exception:
                pass
        # 释放分配
        for idx in r.emulator_indexes:
            self._emulator_owner.pop(idx, None)
        del self._robots[robot_id]
        if robot_id in self._standby:
            self._standby.remove(robot_id)
        if robot_id in self._exec:
            self._exec.remove(robot_id)
        self._rebuild_turn_queue()
        logger.info("移除机器人：%s", robot_id)
        self.save()
        return True

    # ------------------------------------------------------------------
    # 持久化
    # ------------------------------------------------------------------

    def to_list(self) -> List[dict]:
        """导出为可 JSON 序列化的列表。"""
        return [
            {
                "id": r.id,
                "name": r.name,
                "project_id": r.project.id,
                "emulator_indexes": list(r.emulator_indexes),
                "dry_run": bool(r._dry_run),
                # **调查员**（用户 12-01）
                "is_checker_only": bool(getattr(r, "is_checker_only", False)),
                "confirm_mode": bool(getattr(r, "confirm_mode", False)),
                "zone": self.zone_of(r.id),
            }
            for r in self._robots.values()
        ]

    def save(self) -> None:
        """把当前所有机器人写入 app_config.json（ui.robot_list）。"""
        # **测试环境保护**（用户 12-17 事故复盘，1.5.101）：
        # 单测里 `RobotManager(...) + add_robot(...) + save()` 会把**真实**
        # config/app_config.json 覆盖掉 —— 实测把用户配好的 4 台机器人
        # 换成了测试里临时建的 A/B。新测试已在文件头用 APP_CONFIG_PATH 隔离，
        # 这里再加一道兜底：看起来是在跑测试脚本就**不写真实配置**。
        try:
            if os.environ.get("PYTEST_CURRENT_TEST"):
                logger.warning("测试环境下跳过 save()，不写真实配置")
                return
            _argv0 = os.path.basename(sys.argv[0] or "") if sys.argv else ""
            if "test" in _argv0.lower():
                logger.warning("疑似测试脚本（%s）→ 跳过 save()，不写真实配置",
                               _argv0)
                return
        except Exception:
            pass
        try:
            from config.app_config import set_val
            data = self.to_list()
            self._write_backup(data)
            set_val("ui.robot_list", data)
            logger.debug("已保存 %d 个机器人", len(self._robots))
        except Exception as e:
            logger.warning("保存机器人列表失败：%s", e)

    def load(self) -> int:
        """从 app_config.json 恢复机器人列表，返回恢复数量。"""
        if self._loaded:
            return len(self._robots)
        self._loaded = True
        try:
            from config.app_config import get
            data = get("ui.robot_list") or []
        except Exception as e:
            logger.warning("读取机器人列表失败：%s", e)
            return 0

        # 主配置为空但有备份 -> 自动恢复，避免误清空导致机器人全部丢失
        if not data:
            backup = self._read_backup()
            if backup:
                logger.warning("机器人主配置为空，已从备份恢复 %d 个", len(backup))
                data = backup
                try:
                    from config.app_config import set_val
                    set_val("ui.robot_list", data)
                except Exception:
                    pass

        count = 0
        max_no = 0
        for item in data:
            try:
                pid = item.get("project_id")
                cfg = self.kb.get(pid) if pid else None
                if cfg is None:
                    logger.warning("跳过机器人 %s：项目 %s 不存在", item.get("name"), pid)
                    continue
                rid = item.get("id") or ""
                # 恢复 id 计数器，避免新建时 id 冲突
                if rid.startswith("robot_"):
                    try:
                        max_no = max(max_no, int(rid.rsplit("_", 1)[-1]))
                    except Exception:
                        pass
                from robot.robot_main import Robot as _R
                r = _R(
                    name=item.get("name") or "机器人",
                    project_config=cfg,
                    emulator_manager=self.emulator_manager,
                    screenshot_service=self.screenshot_service,
                    template_manager=self.template_manager,
                    emulator_indexes=item.get("emulator_indexes") or [],
                    # **旧值迁移**（用户 12-01）：历史配置里的 dry_run
                    # 一律视为 False（不再有试运行模式）
                    dry_run=False,
                    confirm_mode=item.get("confirm_mode", False),
                    id=rid or None,
                    is_checker_only=bool(item.get("is_checker_only", False)),
                )
                self._robots[r.id] = r
                zone = (item.get("zone") or "standby")
                # **恢复时只判断"有没有填模拟器索引"**（用户 12-01 修复）：
                #   不能查 emulator_manager.instances —— 恢复配置时
                #   设备列表可能还没刷新（instances 为空）→ 会把所有
                #   机器人都判成"未绑定"→ 全进待命区 → 执行区只剩 1 台
                #   → 「全部已准备 1/1」「全体点完」提前触发 → 另两台
                #   永远停在 check 阶段（实测 15:48 卡死）。
                #   真正的"未绑定"检查放在**启动时**（_on_start_all）。
                _r_idxs = list(getattr(r, "emulator_indexes", None) or [])
                if zone == "exec" and _r_idxs:
                    self._exec.append(r.id)
                else:
                    self._standby.append(r.id)
                for idx in r.emulator_indexes:
                    self._emulator_owner[idx] = r.id
                # **恢复调查员身份**（用户 12-01）：只恢复 robot 标志
                # 不够——manager._checker_only 没设 → is_checker_only()
                # 返回 False → 调查员被当普通机器人跑（没设备 → 一直
                # 报"拿不到画面"）。这里同步登记到 manager。
                if bool(getattr(r, "is_checker_only", False)):
                    try:
                        self._checker_only = r.id
                        self._checker = r.id
                    except Exception:
                        pass
                count += 1
            except Exception as e:
                logger.warning("恢复机器人失败：%s", e)

        # 同步 Robot 的 id 计数器
        try:
            from robot.robot_main import Robot as _R2
            if max_no > _R2._counter:
                _R2._counter = max_no
        except Exception:
            pass

        logger.info("已恢复 %d 个机器人", count)
        return count

    # ------------------------------------------------------------------
    # 运行时切换（模拟器 / 模式）
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 备份 / 恢复
    # ------------------------------------------------------------------

    def _write_backup(self, data: list) -> None:
        """写机器人列表备份。空列表不覆盖已有备份（空不算有效状态）。"""
        if not data:
            return
        try:
            parent = os.path.dirname(self.BACKUP_PATH)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = self.BACKUP_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.BACKUP_PATH)
        except Exception as e:
            logger.warning("机器人列表备份失败：%s", e)

    def _read_backup(self) -> list:
        """读取备份；不存在或损坏返回空列表。"""
        try:
            with open(self.BACKUP_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, list) else []
        except Exception:
            return []

    def set_robot_emulators(self, robot_id: str, emulator_indexes: List[int]) -> bool:
        """重设机器人绑定的模拟器（会先释放旧的）。返回是否成功。"""
        r = self._robots.get(robot_id)
        if r is None:
            return False
        indexes = list(emulator_indexes or [])
        # 占用校验
        for idx in indexes:
            owner = self._emulator_owner.get(idx)
            if owner and owner != robot_id:
                # **幽灵占用自愈**（用户 12-17）：
                # owner 指向的机器人其实**已经不再绑定**这个设备时，
                # 那个占用记录就是脏的 —— 典型场景：机器人3 先绑真机，
                # 再被指定为调查员（`robot.emulator_indexes = []` 绕过了
                # 这里的释放逻辑）→ `_emulator_owner[-1]` 永远指着 robot_3 →
                # 之后任何机器人切到真机都报「模拟器 [-1] 已被其他机器人占用」
                # （实测 19:05:16 / 19:06:03）。
                _o = self._robots.get(owner)
                _o_idx = list(getattr(_o, "emulator_indexes", None) or [])
                if _o is None or idx not in _o_idx:
                    self._emulator_owner.pop(idx, None)
                    logger.warning(
                        "模拟器 [%s] 原占用者 %s 已不再绑定该设备 → 释放占用",
                        idx, owner)
                else:
                    return False
        # 释放旧的
        for idx in list(r.emulator_indexes):
            self._emulator_owner.pop(idx, None)
        r.emulator_indexes = indexes
        for idx in indexes:
            self._emulator_owner[idx] = robot_id
        return True

    def set_robot_dry_run(self, robot_id: str, dry_run: bool) -> bool:
        """切换机器人模式（dry-run / 全自动）。"""
        r = self._robots.get(robot_id)
        if r is None:
            return False
        r._dry_run = bool(dry_run)
        # 同步到已创建的 loop
        loop = getattr(r, "_loop", None)
        if loop is not None:
            loop.dry_run = bool(dry_run)
        return True

    def set_robot_confirm_mode(self, robot_id: str, confirm: bool) -> bool:
        """切换"人工确认"模式（每次出牌前弹窗）。"""
        r = self._robots.get(robot_id)
        if r is None:
            return False
        r.confirm_mode = bool(confirm)
        loop = getattr(r, "_loop", None)
        if loop is not None:
            loop.confirm_mode = bool(confirm)
        return True

    # ------------------------------------------------------------------
    # 分配
    # ------------------------------------------------------------------

    def assign_emulator(self, robot_id: str, emulator_index: int) -> bool:
        r = self._robots.get(robot_id)
        if r is None:
            return False
        owner = self._emulator_owner.get(emulator_index)
        if owner and owner != robot_id:
            return False
        if emulator_index not in r.emulator_indexes:
            r.emulator_indexes.append(emulator_index)
        self._emulator_owner[emulator_index] = robot_id
        return True

    def unassign_emulator(self, robot_id: str, emulator_index: int) -> bool:
        r = self._robots.get(robot_id)
        if r is None:
            return False
        if emulator_index in r.emulator_indexes:
            r.emulator_indexes.remove(emulator_index)
        self._emulator_owner.pop(emulator_index, None)
        return True

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 幺地人统计（用户 11-17）
    # ------------------------------------------------------------------

    def _ydr_stats_begin(self) -> None:
        """启动时初始化幺地人统计记录器。

        只有**项目是幺地人 且 勾选了统计**才初始化。
        同时重置"已生成报表"标记，允许新一轮统计再生成报表。
        """
        # 新一轮统计开始 → 允许再次生成报表
        self._ydr_stats_reported = False
        try:
            from config.app_config import get as _cfg_get
            pid = str(_cfg_get("robot.project_id", "") or "")
            if pid != "yaodiren":
                self.ydr_recorder = None
                return
            if not bool(_cfg_get("robot.stats_enabled", False)):
                self.ydr_recorder = None
                return
            # **0 表示无上限**（用户 11-18）
            _raw = _cfg_get("robot.stats_rounds", 0)
            try:
                rounds = max(0, int(_raw if _raw is not None else 0))
            except Exception:
                rounds = 0
            ids = []
            for r in self._robots.values():
                try:
                    ids.append(str(getattr(r, "id", "")))
                except Exception:
                    pass
            ids = [x for x in ids if x]
            if not ids:
                self.ydr_recorder = None
                return
            from robot.stats.recorder import YdrRecorder
            self.ydr_recorder = YdrRecorder(max_rounds=rounds)
            self.ydr_recorder.start(ids, rounds)
            logger.info("[幺地人统计] 记录器已启动：%d 台，%s", len(ids),
                        ("%d 局" % rounds) if rounds > 0 else "不限局数")
        except Exception as e:
            logger.warning("[幺地人统计] 启动失败：%s", e)
            self.ydr_recorder = None

    def _ydr_stats_end(self) -> None:
        """停止时生成报表并打开浏览器（**幂等，只执行一次**）。

        用户 11-18 实测：停止时生成了 2 个报表网页。
        原因是有两条触发路径（UI 的 _on_stop_all 和 manager.stop_all），
        而本方法没有幂等保护 → 每调一次就多一个带时间戳的新文件。

        现在用 `_ydr_stats_reported` 标记保证整个生命周期只生成一次；
        重新启动时 `_ydr_stats_begin()` 会把它清掉。
        """
        rec = getattr(self, "ydr_recorder", None)
        if rec is None:
            return
        # **幂等保护**：已生成过就不再重复
        if getattr(self, "_ydr_stats_reported", False):
            logger.debug("[幺地人统计] 报表已生成过，跳过重复调用")
            return
        self._ydr_stats_reported = True
        try:
            from robot.stats import report_html as _R
            rec.finish()
            path = _R.default_report_path()
            saved = _R.save_html(rec, path)
            if saved:
                logger.info("[幺地人统计] 报表已生成：%s", saved)
                _R.open_in_browser(saved)
        except Exception as e:
            logger.warning("[幺地人统计] 生成报表失败：%s", e)
            # 失败时清掉标记，允许下次重试
            self._ydr_stats_reported = False

    # ------------------------------------------------------------------
    # 綦江麻将：鸡牌统计（用户 12-17）
    # ------------------------------------------------------------------

    def _qj_stats_begin(self) -> None:
        """启动时初始化綦江鸡牌统计（只有**项目=綦江 且 勾选统计**才启用）。

        上限：`robot.qj_stats_rounds`，**0 = 不设上限**（直到手动停止）。
        """
        self._qj_stats_reported = False
        try:
            from config.app_config import get as _cfg_get
            pid = str(_cfg_get("robot.project_id", "") or "")
            if pid != "qijiang_mahjong":
                self.qj_recorder = None
                return
            if not bool(_cfg_get("robot.qj_stats_enabled", False)):
                self.qj_recorder = None
                return
            _raw = _cfg_get("robot.qj_stats_rounds", 0)
            try:
                rounds = max(0, int(_raw if _raw is not None else 0))
            except Exception:
                rounds = 0
            from robot.stats.qj_stats import QjStatsRecorder
            ids = [r.id for r in self._robots.values()
                   if getattr(r, "emulator_indexes", None)
                   and not getattr(r, "is_checker_only", False)]
            self.qj_recorder = QjStatsRecorder(max_rounds=rounds)
            self.qj_recorder.start(ids, rounds)
            logger.info("[綦江统计] 已开始：%d 台 / 上限=%s",
                        len(ids), rounds or "不限")
        except Exception as e:
            logger.warning("[綦江统计] 初始化失败：%s", e)
            self.qj_recorder = None

    def report_qj_ji(self, robot_id: str, round_no: int, ji: int,
                     is_hu: bool = False) -> bool:
        """某台机器人上报本小局的鸡牌数（调查员记账）。"""
        rec = getattr(self, "qj_recorder", None)
        if rec is None or not robot_id:
            return False
        ok = rec.record(robot_id, int(round_no), int(ji), bool(is_hu))
        if ok:
            logger.info("[綦江统计] %s 第%d局 鸡牌=%d%s",
                        robot_id, int(round_no), int(ji),
                        "（胡）" if is_hu else "")
        return ok

    def request_stop_all(self, reason: str = "") -> None:
        """**请求停止全部机器人**（用户 12-18）。

        统计达到设定局数时，机器人不该只停自己（其余还在打），
        而要等同于用户点【停止】——由 UI 的刷新定时器消费这个请求。
        """
        self._stop_all_req = reason or "停止全部"

    def take_stop_all_request(self) -> str:
        """取出（并清空）停止全部请求；没有则返回空串。"""
        r = getattr(self, "_stop_all_req", "") or ""
        self._stop_all_req = ""
        return r

    def qj_stats_should_stop(self) -> bool:
        rec = getattr(self, "qj_recorder", None)
        return bool(rec is not None and rec.should_stop())

    def _qj_stats_end(self) -> None:
        """停止时生成綦江鸡牌统计网页报表（幂等）。"""
        rec = getattr(self, "qj_recorder", None)
        if rec is None:
            return
        if getattr(self, "_qj_stats_reported", False):
            logger.debug("[綦江统计] 报表已生成过，跳过重复调用")
            return
        self._qj_stats_reported = True
        try:
            from robot.stats import qj_stats as _Q
            rec.finish()
            rec.save_json(_Q.default_report_path().replace(".html", ".json"))
            # 表头用机器人名称（用户 12-18）
            _names = {}
            try:
                for _rid, _rob in self._robots.items():
                    _names[_rid] = getattr(_rob, "name", "") or _rid
            except Exception:
                pass
            path = _Q.save_html(rec, _Q.default_report_path(), names=_names)
            if path:
                logger.info("[綦江统计] 报表已生成：%s", path)
                _Q.open_in_browser(path)
            else:
                self._qj_stats_reported = False
        except Exception as e:
            logger.warning("[綦江统计] 生成报表失败：%s", e)
            self._qj_stats_reported = False

    def start_all(self) -> int:
        # **幺地人统计：启动时初始化记录器**（用户 11-17）
        self._ydr_stats_begin()
        # 綦江麻将鸡牌统计（用户 12-17）
        self._qj_stats_begin()
        count = 0
        for r in self._robots.values():
            # **未绑定设备的机器人不参与对局**（用户 12-01）。
            # 判别依据是"设备管理器里有没有这个索引"——
            # 真机是**负数索引**（-1、-2…），不能按符号过滤。
            _idxs = list(getattr(r, "emulator_indexes", None) or [])
            if not _idxs:
                continue
            try:
                _em = getattr(self, "emulator_manager", None)
                if _em is not None and _em.instances.get(_idxs[0]) is None:
                    continue
            except Exception:
                pass
            if getattr(r, "_loop", None) is None:
                loop = r.create_loop()
                r._loop = loop
                loop.start()
                count += 1
        return count

    def stop_all(self) -> int:
        # **幺地人统计：停止时生成报表**（用户 11-17）
        count = 0
        for r in self._robots.values():
            loop = getattr(r, "_loop", None)
            if loop is not None:
                try:
                    loop.stop()
                    # 同步等线程退出：否则「停止 → 立刻启动」会造出两个
                    # 并行 RobotLoop 共用同一份 Qt 对象 → qFatal 崩溃。
                    try:
                        if hasattr(loop, "isRunning") and loop.isRunning():
                            if not loop.wait(8000):
                                loop.terminate()
                                loop.wait(2000)
                    except Exception:
                        pass
                    count += 1
                except Exception:
                    pass
        # 注意：统计收尾统一由 UI 层（robot_panel._on_stop_all）负责，
        # 这里不再调用 _ydr_stats_end()，避免重复生成报表（用户 11-18）。
        # 本方法保留，供程序退出时兜底停止线程。
        return count
