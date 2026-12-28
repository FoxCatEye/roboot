# -*- coding: utf-8 -*-
"""Robot 与 RobotLoop。

Robot:
    - 描述一个"玩家机器人"（名称 / 项目 / 分配的模拟器）
    - 提供 create_loop() 工厂方法生成可运行的 RobotLoop

RobotLoop:
    - Qt 后台线程（QThread），驱动"识别 → 决策 → 执行"三段式循环
    - 提供多种快照来源（手动 push / 图像识别 / 回调）
    - 内置安全阀：dry_run 默认开启；识别失败累计 N 次自动暂停

架构：
    RobotLoop (QThread)  ─┬─  SnapshotSource (识别接口)
                          ├─  DecisionEngine  (AI 决策)
                          ├─  KnowledgeBase   (项目规则 / 策略)
                          ├─  EmulatorManager (点点击击)
                          └─  Signal → UI (log / decision / alert)
"""
import logging
import time
import threading
from typing import Optional, List, Dict, Any, Callable

from robot.paths import load_tiles
from robot.engine.state import GameSnapshot, Decision, Meld
from robot.engine.decision import DecisionEngine
from robot.knowledge_base import ProjectConfig, KnowledgeBase

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 快照来源
# ---------------------------------------------------------------------------

def make_snapshot_from_state_dict(d: Dict[str, Any]) -> GameSnapshot:
    """从 dict 构造 GameSnapshot。

    支持格式：
        {"hand": ["1筒", "2筒", ...], "drawn": "5筒", "discards": {...}, ...}
        {"hand": [18, 19, ...], ...}  # 直接 kind 列表
    """
    if isinstance(d.get("hand"), str):
        text = d["hand"]
        tiles = load_tiles()
        hand = tiles.parse_hands(text)
        drawn = None
        if d.get("drawn"):
            drawn_text = d["drawn"]
            drawn = tiles.parse_hands(drawn_text)[0] if drawn_text else None
        discards = {int(k): tiles.parse_hands(v) if isinstance(v, str) else list(v)
                    for k, v in (d.get("discards") or {}).items()}
        melds = {int(k): [(m[0], m[1]) if isinstance(m, (list, tuple)) else m for m in v]
                 for k, v in (d.get("melds") or {}).items()}
        return GameSnapshot(
            hand=hand, drawn=drawn, discards=discards, melds=melds,
            wall_remain=d.get("wall_remain"),
            seat=int(d.get("seat", 0)),
            round_index=int(d.get("round_index", 1)),
        )
    return GameSnapshot.from_dict(d)


class SimpleSnapshotProvider:
    """简单的快照提供者：外部 push 一个 GameSnapshot，Loop 消费掉就用下一次默认。

    适合"手动喂牌 → AI 决策"的首版调试路径。
    """

    def __init__(self, default=None):
        self._next: Optional[GameSnapshot] = default
        self._callbacks: List[Callable[[int, str], Optional[GameSnapshot]]] = []

    def push(self, snapshot: GameSnapshot) -> None:
        self._next = snapshot

    def add_fallback(self, cb: Callable[[int, str], Optional[GameSnapshot]]) -> None:
        self._callbacks.append(cb)

    def next(self, emulator_index: int, project_id: str) -> Optional[GameSnapshot]:
        if self._next is not None:
            snap = self._next
            self._next = None
            return snap
        for cb in self._callbacks:
            try:
                r = cb(emulator_index, project_id)
                if r is not None:
                    return r
            except Exception as e:
                logger.warning("fallback snapshot callback error: %s", e)
        return None


# ---------------------------------------------------------------------------
# Robot
# ---------------------------------------------------------------------------

class Robot:
    """单个玩家机器人。"""

    _counter = 0

    def __init__(self,
                 name: str,
                 project_config: ProjectConfig,
                 emulator_manager=None,
                 screenshot_service=None,
                 template_manager=None,
                 emulator_indexes: Optional[List[int]] = None,
                 dry_run: Optional[bool] = None,
                 **kwargs):
        self.id = kwargs.get("id") or "robot_%d" % (Robot._counter + 1)
        Robot._counter += 1
        self.name = name
        self.project = project_config
        self.emulator_indexes = list(emulator_indexes or [])
        self.emulator_manager = emulator_manager
        self.screenshot_service = screenshot_service
        self.template_manager = template_manager
        # **不再有试运行入口**（用户 12-01）：dry-run 机制保留为内部
        # 安全阀，但默认关闭（决策模式改为全局：人工确认 / 全自动）。
        self._dry_run = bool(dry_run) if dry_run is not None else False
        # 人工确认模式：每次出牌前弹窗等待确认/补充
        self.confirm_mode = bool(kwargs.get("confirm_mode", False))
        # **调查员**（用户 12-01）：手动指定、只判定不操作、不绑定设备
        self.is_checker_only = bool(kwargs.get("is_checker_only", False))

    def create_loop(self, loop_interval_ms: Optional[int] = None) -> "RobotLoop":
        return RobotLoop(
            robot=self,
            emulator_manager=self.emulator_manager,
            screenshot_service=self.screenshot_service,
            template_manager=self.template_manager,
            loop_interval_ms=loop_interval_ms or self.project.behavior.get("loop_interval_ms", 800),
            dry_run=self._dry_run,
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "project": self.project.id,
            "emulator_indexes": list(self.emulator_indexes),
            "dry_run": self._dry_run,
            "confirm_mode": self.confirm_mode,
        }


# ---------------------------------------------------------------------------
# RobotLoop
# ---------------------------------------------------------------------------

try:
    from PySide6.QtCore import QThread, Signal
    _HAS_QT = True
except Exception:
    _HAS_QT = False
    class _QThreadBase:
        def run(self):
            pass
    QThread = _QThreadBase

    class _SignalShim:
        def __init__(self, *args):
            pass
        def emit(self, *args):
            pass
    Signal = lambda *a, **k: _SignalShim()


class RobotLoop(QThread if _HAS_QT else _QThreadBase):
    """机器人主循环线程。"""

    if _HAS_QT:
        # 日志：(level, message)
        log_signal = Signal(str, str)
        # 一次决策完成后
        decision_signal = Signal(object)  # Decision 对象
        # 报警：识别失败 / 连续错误
        alert_signal = Signal(str, str)   # code, message
        # 状态变更
        status_signal = Signal(str)
        # 请求人工确认：(decision, snapshot)；主线程弹窗后用 apply_confirm 回填
        confirm_signal = Signal(object, object)
        # **幺地人统计确认**（用户 11-18）：(stat_dict, round_no)
        # 主线程弹窗展示统计结果，用户确认后 apply_ydr_confirm(True) 回填。
        ydr_confirm_signal = Signal(object, object)
        # **幺地人操作确认**（用户 11-20）：(action_info dict)
        # 人工确认模式下，operate/play 阶段弹窗确认后再执行
        ydr_action_signal = Signal(object)
        # **吃组合选择**（用户 11-20）：人工确认弹窗
        # (robot_name, opts_desc, want_pair) → 用户选组索引回传
        ydr_chow_choose_signal = Signal(object, object, object)
        # **X 关闭标记**（用户 11-20）：弹窗被 X 关闭 → 本轮不点
        # 任何按钮 + 自动停止
        ydr_x_closed = False

    def __init__(self,
                 robot: Robot,
                 emulator_manager=None,
                 screenshot_service=None,
                 template_manager=None,
                 loop_interval_ms: int = 800,
                 dry_run: bool = True,
                 recognizer=None,
                 snapshot_provider=None,
                 max_error_streak: int = 3):
        super().__init__()
        self.robot = robot
        self.emulator_manager = emulator_manager
        self.screenshot_service = screenshot_service
        self.template_manager = template_manager

        # 项目 & 引擎
        self.kb: ProjectConfig = robot.project
        self.tiles = load_tiles()
        self.decision_engine = DecisionEngine(tiles=self.tiles)
        self.rules = self.kb.build_rules(self.tiles)

        # 循环控制
        self.loop_interval_ms = loop_interval_ms
        self.dry_run = dry_run if dry_run is not None else robot._dry_run
        self._stop_requested = False
        # **优雅停止标记**（用户 11-19）：幺地人统计时，点停止后
        # 先打完当前局（全员点过）再真正停，避免记录不完整。
        self._stop_pending = False
        self._stop_pending_ts = 0.0
        self._stop_grace_seconds = 30.0
        self._paused = False
        self._pause_reason = ""
        self._error_streak = 0
        self.max_error_streak = max_error_streak

        # 识别器
        self.recognizer = recognizer
        if snapshot_provider is not None:
            self.snapshot_provider = snapshot_provider
        elif emulator_manager is not None and screenshot_service is not None:
            # 自动创建截图识别管线（模板从 robot/templates/ 加载）
            from robot.recognizer import MahjongRecognizer
            from robot.screenshot_provider import ScreenshotSnapshotProvider
            from core.cv_matcher import CVMatcher
            cv_matcher = CVMatcher(1920, 1080, threshold=0.5)
            recognizer = MahjongRecognizer(cv_matcher)
            # 区域定义：优先用「识别区域设置」(RegionStore)，
            # 回退到项目配置里的 ui_regions
            ui_regions = dict(self.kb.ui_regions or {}) if hasattr(self.kb, 'ui_regions') else {}
            try:
                from robot.region_store import RegionStore
                _st = RegionStore()
                _r = _st.get_rect("hand")
                if _r:
                    ui_regions["hand_area"] = list(_r)
                _r = _st.get_rect("turn_prompt")
                if _r:
                    ui_regions["turn_prompt_area"] = list(_r)
            except Exception as _e:
                logger.debug("读取识别区域设置失败：%s", _e)
            self.snapshot_provider = ScreenshotSnapshotProvider(
                emulator_manager=emulator_manager,
                screenshot_service=screenshot_service,
                recognizer=recognizer,
                emulator_indexes=self.robot.emulator_indexes,
                ui_regions=ui_regions,
            )
            self.recognizer = recognizer
            logger.info("已接入截图识别管线: 模拟器=%s", self.robot.emulator_indexes)
            try:
                logger.info("识别模板目录: %s (共 %d 张模板)",
                            recognizer.template_dir, len(recognizer._templates))
            except Exception:
                pass
        else:
            self.snapshot_provider = SimpleSnapshotProvider()

        # ------------------------------------------------------------------
        # Poco 模式（用户 11-09）：切到 Poco 模式后，识别/点击全走 Poco 控件树，
        # 不依赖截图识图。recog_mode 由 GUI「识别方式」下拉框持久化。
        # ------------------------------------------------------------------
        self._use_poco = False
        self.poco_game = None
        try:
            from config.app_config import get as _cfg_get
            _mode = str(_cfg_get("robot.recog_mode", "recog"))
            self._use_poco = (_mode == "poco")
        except Exception:
            self._use_poco = False
        if self._use_poco:
            # **Poco 模式探测节流更短**（用户 12-10）：2 秒节流是为
            # 识图模式设计的——每 800ms 截一次全屏会占满 CPU 导致掉帧。
            # Poco 模式读控件树（~0.12s 网络往返），不截图、不吃 CPU，
            # 沿用 2 秒会白白拖慢首出牌者确定和后续轮转。
            self.probe_interval = 0.3
        if self._use_poco:
            # Poco 连接由「模拟器连接」统一管理（用户 11-09 需求）：
            # 识别方式切换时必须手动连接，RobotLoop 启动不再自动
            # adb forward + connect（消除启动卡顿）。这里只从模拟器
            # 实例取共享连接，未连接则置 None（后续 step 会提示）。
            try:
                _serial = None
                _em_idxes = getattr(self.robot, "emulator_indexes", None) or []
                if _em_idxes and self.emulator_manager is not None:
                    _em_idx = _em_idxes[0]
                    _inst = self.emulator_manager.instances.get(_em_idx)
                    _serial = getattr(_inst, "serial", None) if _inst else None
                _pg = None
                if _serial and self.emulator_manager is not None:
                    _pg = self.emulator_manager.poco_get_game(_serial)
                if _pg is not None:
                    self.poco_game = _pg
                    logger.info("Poco 模式已启用，复用模拟器连接：%s", _serial)
                else:
                    self.poco_game = None
                    logger.warning(
                        "Poco 模式已启用，但模拟器 %s 的 Poco 未连接；"
                        "请先在「机器人区」点击 Poco 连接。", _serial)
            except Exception as e:
                logger.warning("PocoGameProvider 获取失败：%s", e)
                self.poco_game = None

        self.decision_history: List[Decision] = []
        self.max_history = 100

        # 人工确认（调试模式）：每次出牌前弹窗，等待用户确认
        self.confirm_mode = bool(getattr(robot, "confirm_mode", False))
        # 串行调度：执行区多机器人时轮流问询（上一个操作完才轮到下一个）
        self.scheduler = None
        # 本局自家副露记录（碰/杠）。只有实际做了碰/杠的机器人会记录；
        # 每多 1 个，期望手牌数 -3（14→11→8→5→2），且向听计算只需凑 4-n 组面子。
        # 有人胡牌、或重开局流程完成后必须清空（见 _clear_melds）。
        self._melds = []
        # 上一次点「碰/杠」时拿到的牌种（用于补杠判定与日志）
        self._pending_meld_kind = None
        # 最近一次识别的快照（碰/杠兜底取牌、判暗杠时要用）
        self._last_snapshot = None
        # 刚打出牌时的手牌签名与时间戳。
        # 打牌后画面不会立刻刷新（游戏动画 + scrcpy 5fps 推流延迟），
        # 若下一次识别拿到的是旧帧，手牌会和这里完全一样；
        # 此时必须跳过决策，否则会把同一张牌连续打出两次（实测复现过）。
        self._last_discard_sig = None
        self._last_discard_ts = 0.0
        # 碰/杠之后牌权立刻回到自己，但必须等「请出牌」提示出现才出牌。
        # 这里记录碰/杠发生的时间戳；meld_turn_timeout 秒内没等到就放弃强制
        # 等待，回到常规判断（防止识别不到提示把整局卡死）。
        self._must_discard_after_meld = 0.0
        self.meld_turn_timeout = 20.0
        # 碰/杠后有过渡动画（副露飞入、手牌重排、摸牌），与胡牌一样需要等画面稳定。
        # 在 meld_wait_prompt 秒内每 meld_sample_gap 秒重截一次找「请出牌」。
        self.meld_wait_prompt = 8.0
        self.meld_sample_gap = 0.6
        # 等待调度通知的上限（秒）：超过就主动唤醒各机器人，防止
        # "所有人都在等、没人发通知"的互等死锁（实测出现过 34 秒空转）
        self.check_wait_timeout = 3.0
        # 点「过」的冷却时间（秒）：点完画面不会立刻变，防止每轮都重复点
        self.guo_cooldown = 3.0
        self._last_guo_ts = 0.0
        # 点「杠/碰」的冷却时间（秒）：点击可能没成功，防止每轮都重复点
        # 15:27 实测：机器人连续 5 次点「杠」，副露从 1 涨到 5，实际杠没成功
        self.gang_pong_cooldown = 5.0
        self._last_gang_pong_ts = 0.0
        # 「继续游戏」没检测到时的重试：等 2 秒重查，最多 5 次
        self.continue_retries = 6
        # 结算弹窗在胡牌后约 1~2 秒才完全渲染出来，
        # 间隔取 1 秒可更快命中，避免"第一次检测不到、第二次才成功"的观感
        self.continue_retry_interval = 1.0
        # 血战到底：本家是否已胡牌（胡了就不再出牌，但本局继续）
        self._hu_done = False
        # 本局定缺的花色（0=万 1=条 2=筒）；None 表示未定缺
        self._dingque_suit = None
        # 最近一次杠的判定依据（供日志说明"为何是这个类型"）
        self._gang_reason = ""
        # 前置阶段完成标记（自己是否已完成该阶段）
        self._ready_done_flag = False
        self._exchange_done_flag = False
        # 换三张「确定」已点击次数（用户 12-16）：防连点打乱游戏状态机
        self._exchange_click_count = 0
        # 报听状态（荣昌麻将系列专属）：已点过「报听」，本小局内不再主动出牌
        # （游戏会自动出牌），只检查杠/胡；有人胡牌后重置。
        self._baoting = False
        self._baoting_done = False
        # **本局是否出现过「报听」按钮**（用户 12-21）：报听按钮点完就消失，
        # 只看当前画面会把"有报听且已点"误报成 (0,1) 非法状态。
        self._baoting_btn_seen = False
        # **麻将身份已上报**（用户 12-07）：探测阶段每局补报一次身份，
        # 不再只依赖触发点（换三张后/报叫后/定缺后），避免某些机器人
        # （既非最后换三张、也非点报听）落在缝隙里不上报 → 身份收集不齐。
        self._mj_role_reported = False
        # 启动后界面检测：首次 step 时执行一次，记录当前处于什么界面
        self._startup_detected = False
        # **启动判定已完成**标志（用户 12-03）：判定出 playing 后不再重复
        self._startup_judged = False
        self._startup_screen = None
        # 胡牌后等待结算弹窗出现的最长时间（秒）与采样间隔。
        # 胡牌动画 + scrcpy 推流延迟会让「刚胡牌」的截图仍是牌桌画面，
        # 必须等弹窗真正出现后再判定是「继续游戏」还是「结算」。
        self.check_wait_settle = 12.0
        self.check_sample_gap = 1.0
        # 已点「继续游戏」标记：点过后不再重复检查
        self._continue_done = False
        # 「请出牌」连续失败计数：超过 5 次后启动多界面检查
        self._turn_prompt_fail_count = 0
        # 本阶段是否已上报过（上报后只等待通知，不重复上报）
        self._stage_reported_once = False
        # **上报的是哪个阶段**（用户 12-21）：阶段一换就解除阻塞，
        # 否则会白等最多 30 秒（旧实现只有超时自愈）。
        self._stage_reported_for = ""
        # **重开局流程与画面不一致的计时**（用户 12-23）：界面已是牌局中
        # 但重开局仍停在 check/continue 超过 25 秒 → 强制结束重开局。
        # **静默看门狗**（用户 12-23）：最近一次 step 完成时刻
        self._last_step_ts = time.time()
        # **本局因胡牌结束 → 不通知下家问询**（用户 12-23 规则 2）
        self._hu_ended_game = False
        # **碰/杠后本机仍是当前玩家**（用户 12-23）：跳过等通知，直接出牌
        self._after_meld_turn = False
        # **重开局阶段看门狗**（用户 12-23）
        self._rs_phase_seen = ""
        self._rs_phase_ts = 0.0
        # 多界面检查阶段：0=小局结算, 1=大局结算, 2=准备界面, 3=请出牌
        self._screen_check_phase = 0
        # 多界面检查循环次数：最多 2 次
        self._screen_check_loop = 0
        # 当前阶段尝试次数：每个阶段最多 5 次
        self._screen_check_attempts = 0
        # 连续检测到相同手牌的次数（用于防止屏幕卡住时重复出牌）
        self._repeat_count = 0
        # 碰/杠点击后的「手牌区校验是否通过」结论（方案 A 记账放行依据）。
        # 只由 _click_effect_ok 里的**手牌区**证据置 True，全图 diff 不置。
        self._meld_hand_verified = False
        # 手牌张数对不上的连续次数（10 次触发检查员入场）
        self._hand_mismatch_count = 0
        # 是否处于「开局后的首次操作检查」：只有这一次才做双击确认
        self._first_action_check = False
        # 探测模式下最近一次识别到的按钮（名称 + 坐标），供两次比对
        self._probe_button_name = None
        self._probe_button_pos = (0, 0)
        # 开局首次操作检查的两次识别间隔（秒）。默认 1 秒：
        # 间隔太短会让两次采样落在同一段动画里，"两次一致"成为假阳性。
        self.first_action_check_gap = 1.0
        # 探测阶段截图节流间隔（秒）：不是我的回合时降低截图频率，
        # 减少 CPU 占用，避免模拟器掉帧
        self.probe_interval = 2.0
        self._last_probe_ts = 0.0
        self.confirm_timeout = 180.0
        self._confirm_event = threading.Event()
        # 幺地人统计确认的等待事件与结果（用户 11-18）
        self._ydr_confirm_event = threading.Event()
        self._ydr_confirm_ok = False
        # **有碰未碰标记**（用户 12-11，本小局持续有效）：
        # 出现过碰按钮但选择不碰 → 之后手中的对子只能组吃卯，不能碰。
        self._ydr_skipped_pong = False
        # **跑得快出牌连续失败计数**（用户 12-16）：同一组牌连续失败 3 次
        # 就停止重试，避免"提不起→补点→还提不起"的无日志死循环。
        self._pdk_fail_key = None
        self._pdk_fail_key_cnt = 0
        # **人工改选的牌**（用户 12-02 跑得快）：
        # None = 按推荐；list = [(suit, rank), ...] 用户手动选的牌
        self._ydr_confirm_choice = None
        self._confirm_kind = None
        self._awaiting_confirm = False

        # 人工决策库：命中相同手牌时优先采用用户指定的出牌
        try:
            from robot.decision_library import DecisionLibrary, kind_name as _kn
            self.decision_library = DecisionLibrary()
            self._kind_name_fn = _kn
        except Exception:
            self.decision_library = None
            self._kind_name_fn = None

        # 内部
        self._last_emit_time = 0.0

        logger.info("RobotLoop 就绪：%s @ %s, dry_run=%s",
                    robot.name, robot.project.id, self.dry_run)

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def start(self, *args, **kwargs):
        # 重置停止标志，允许 QThread 再次启动（否则 run() 立刻退出）
        self._stop_requested = False
        self._paused = False
        self._pause_reason = ""
        self._error_streak = 0
        if _HAS_QT:
            super().start(*args, **kwargs)
        else:
            # 无 Qt 环境时，直接在当前线程同步跑一次 step（供测试用）
            self._run_once()
        return self

    def request_graceful_stop(self, grace_seconds: float = 30.0) -> None:
        """请求**优雅停止**（用户 11-19）：打完当前局再停。

        与 `stop()` 的区别：
          · `stop()` 立即置 `_stop_requested` → 线程尽快退出
          · 本方法只置 `_stop_pending`，线程继续跑完当前局，
            由 `_ydr_step()` 判定"本局已全员点过"后再真正停止。

        Args:
            grace_seconds: 最长等待秒数，超时后强制走 `stop()`
        """
        import time as _t
        self._stop_pending = True
        self._stop_pending_ts = _t.time()
        self._stop_grace_seconds = float(grace_seconds or 30.0)
        try:
            self._emit_log(
                "INFO", "收到停止请求：打完当前局后停止（最长等 %.0f 秒）"
                % self._stop_grace_seconds)
        except Exception:
            pass

    def is_stop_pending(self) -> bool:
        """是否处于"等当前局打完再停"状态。"""
        return bool(getattr(self, "_stop_pending", False))

    def stop_pending_expired(self) -> bool:
        """优雅停止是否已超时（超过 grace_seconds）。"""
        if not getattr(self, "_stop_pending", False):
            return False
        import time as _t
        ts = float(getattr(self, "_stop_pending_ts", 0.0) or 0.0)
        if ts <= 0:
            return False
        return (_t.time() - ts) >= float(
            getattr(self, "_stop_grace_seconds", 30.0) or 30.0)

    def finish_graceful_stop(self, reason: str = "") -> None:
        """结束优雅停止：真正置 `_stop_requested`。"""
        self._stop_pending = False
        self._stop_requested = True
        try:
            self._emit_log("INFO", "优雅停止完成%s" % (
                ("：" + reason) if reason else ""))
        except Exception:
            pass

    def stop(self) -> None:
        self._stop_requested = True
        self._stop_pending = False
        # **唤醒人工确认等待**（用户 11-20 改为无限等待）：
        # 不唤醒的话工作线程会永久阻塞在等待弹窗上，停止不掉。
        try:
            if getattr(self, "_awaiting_confirm", False):
                self._confirm_kind = "x"      # 视为 X 关闭：本轮不执行
                self._confirm_event.set()
        except Exception:
            pass

    def is_running(self) -> bool:
        return self._stop_requested is False

    def pause(self, reason: str = "") -> None:
        self._paused = True
        self._pause_reason = reason
        if _HAS_QT:
            self.status_signal.emit("paused")

    def resume(self) -> None:
        self._paused = False
        self._pause_reason = ""
        if _HAS_QT:
            self.status_signal.emit("running")

    # ------------------------------------------------------------------
    # 主循环
    # ------------------------------------------------------------------

    def run(self) -> None:
        if not _HAS_QT:
            logger.warning("RobotLoop.run 在无 Qt 环境下不会被自动调用；请用 step() 或 start() 单步")
            return
        logger.info("[%s] RobotLoop 启动 (interval=%dms, dry_run=%s)",
                    self.robot.name, self.loop_interval_ms, self.dry_run)
        while not self._stop_requested:
            if self._paused:
                time.sleep(max(0.1, self.loop_interval_ms / 1000.0))
                continue
            try:
                self.step()
            except Exception as e:
                logger.exception("[%s] RobotLoop.step 异常", self.robot.name)
                self._error_streak += 1
                if _HAS_QT:
                    self.alert_signal.emit("step_error", str(e))
                    self.log_signal.emit("ERROR", "step 异常：%s" % e)
                if self._error_streak >= self.max_error_streak:
                    self.pause("连续 %d 次 step 异常，自动暂停" % self._error_streak)
                    break
            # **记录本轮 step 完成时刻**（用户 12-23 静默看门狗用）：
            # 卡在某次 step 里时这个时间戳就不再更新 → 看门狗能 dump 线程栈。
            self._last_step_ts = time.time()
            time.sleep(self.loop_interval_ms / 1000.0)
        logger.info("[%s] RobotLoop 结束", self.robot.name)

    # ------------------------------------------------------------------
    # 单步
    # ------------------------------------------------------------------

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

    def _pre_phase_order(self) -> list:
        """按**项目规则**生成本项目实际的前置阶段顺序（用户 12-21）。

        原来 `_PRE_PHASE_ORDER` 硬编码 `["ready","exchange","dingque"]`，
        但荣昌麻将 handler 明确 `HAS_DINGQUE = False`（有报听/无番鸡/
        无血战/**无定缺**）→ 调查员在 exchange 全员完成后仍推进
        dingque 阶段 → `_check_pre_game_phases()` 每步都在等一个
        永远不会出现的定缺界面 → 门控3 卡死、整局 0 出牌。

        实测日志：
            调查员：exchange 阶段全员完成 → 进入 dingque 阶段
            [机器人1][庄对] [门控3] 卡在前置阶段（准备/换三张/定缺）
        """
        order = ["ready"]
        try:
            if self._need_exchange():
                order.append("exchange")
        except Exception:
            order.append("exchange")
        try:
            if self._need_dingque():
                order.append("dingque")
        except Exception:
            pass
        # **报听检查是正式阶段**（用户 12-24）：
        #   流程「换三张 n/n → 报听检查 n/n → playing」，原来它是过渡态
        #   （`_baoting_check_pending`），不在阶段顺序里 → 没有 n/n 播报、
        #   没有统一推进，只能靠超时兜底。这里插到 exchange 之后。
        try:
            if self._need_baoting():
                order.insert(len(order) - (1 if "dingque" in order else 0),
                             "baoting")
        except Exception:
            pass
        return order

    def _deck_zero_hint(self) -> bool:
        """牌堆是否为 0（规则②硬条件）。

        优先用调度器记录的事实（机器人上报过），否则现读一台的牌堆数。
        读不到 → False（不判规则②）。
        """
        try:
            if self.scheduler.deck_zero_seen():
                return True
        except Exception:
            pass
        _dc = self._read_deck_count()
        if _dc >= 0:
            try:
                if _dc <= 0:
                    self.scheduler.mark_deck_zero()
            except Exception:
                pass
            return _dc <= 0
        return False

    def _read_deck_count(self) -> int:
        """读**任意一台有设备**机器人的牌堆剩余张数（用户 12-24）。

        规则②「牌堆摸完」的硬条件。读不到返回 -1（表示未知）。
        """
        try:
            for _r in list(self.scheduler.list_robots()):
                if getattr(_r, "is_checker_only", False):
                    continue
                _lp = getattr(_r, "_loop", None)
                if _lp is None:
                    continue
                _pg = getattr(_lp, "poco_game", None)
                if _pg is None:
                    continue
                _dc = _pg.deck_count()
                if _dc is not None:
                    return int(_dc)
        except Exception as e:
            logger.debug("[牌堆] 读取失败：%s", e)
        return -1

    def _checker_judge_startup(self) -> bool:
        """检查员**启动统一判定**（用户 12-03 启动检测调整）。

        收集全部执行区机器人的启动界面上报，按多数派判定全局阶段，
        再给需要操作的机器人派待办（点自己的按钮）。

        Returns: True 表示本轮已判定并派发（调用方应结束本轮）。
        """
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return False
        # **只判一次**（用户 10:23 修复）：判定出 playing（全员已在牌局、
        # 无需派任何待办）后，启动判定阶段结束，不再每轮重复刷屏。
        if getattr(self, "_startup_judged", False):
            return False
        try:
            reports = sch.screen_reports()
        except Exception:
            reports = {}
        # 只统计执行区机器人（调查员自己没有设备，不上报）
        exec_ids = set(getattr(sch, "_exec", []) or [])
        if not exec_ids:
            return False

        # 每台机器人的界面 → 全局阶段
        per_robot = {}
        counts = {}
        for rid in exec_ids:
            rep = reports.get(rid)
            if not rep:
                continue
            scr = rep.get("screen", "")
            ph = self._screen_to_phase(scr)
            if not ph:
                continue
            per_robot[rid] = (scr, ph)
            counts[ph] = counts.get(ph, 0) + 1
        if not counts:
            return False

        # 多数派（平票按 settle > prepare > playing）
        order = {"settle": 0, "prepare": 1, "playing": 2}
        # **各台界面不一致时取「最早阶段」**（用户 12-24）：
        #   实测 11:03:21 robot_1=准备界面 / robot_2=换三张 → 判成 prepare，
        #   随后被单台的 exchange 上报带走 → 阶段抖动。
        _stages = list(counts.keys())
        if len(_stages) > 1:
            stage = min(_stages, key=lambda s: order.get(s, 9))
            self._emit_log(
                "INFO",
                "调查员启动判定：各台阶段不一致 %s → 取最早阶段 %s"
                % (_stages, stage))
        else:
            stage = _stages[0]
        self._emit_log(
            "INFO",
            "调查员启动判定：全局阶段=%s（%s）"
            % (stage, "；".join(
                "%s=%s" % (rid, self.SCREEN_NAMES.get(scr, scr))
                for rid, (scr, _ph) in sorted(per_robot.items()))))

        # **启动判定只做一次**（用户 12-04 出入2）：
        #   旧逻辑只在 stage=='playing' 时置 _startup_judged=True，
        #   prepare/exchange 阶段永远到不了 playing -> 每轮重复判定刷屏
        #   （实测 14:41 "调查员启动判定"每秒一条），且本方法返回 True
        #   会提前 return，遮蔽 _checker_drive_pre_phases。现改为：
        #   第一次判定（无论阶段）后就置标志结束，之后阶段推进全交给
        #   _checker_drive_pre_phases（全员动作完成->推进/未检查到->回退）。
        self._startup_judged = True

        # playing = 全员已在牌局中，无需派任何待办
        if stage == "playing":
            # **调查员启动后第一件事：按初始问询顺序通知队首**（用户 12-24）
            #   「启动后，调查员未通知前，所有参与对局的机器人静默」
            try:
                _ord = sch.active_play_order() or list(exec_ids)
                if _ord:
                    sch.notify_check(_ord[0])
                    self._emit_log(
                        "INFO",
                        "调查员：牌局进行中 → 按初始问询顺序通知 %s 开始问询"
                        % _ord[0])
            except Exception as _e_as:
                logger.debug("[启动判定] 通知队首失败：%s", _e_as)
            return True

        # 按阶段派待办：给需要操作的机器人
        for rid in sorted(exec_ids):
            if rid not in per_robot:
                continue
            scr, _ph = per_robot[rid]
            label = self._startup_screen_to_task(scr)
            if label:
                try:
                    sch.push_robot_task(
                        rid, label, self._startup_device_index(rid),
                        "调查员判定：当前为%s阶段，需要点击「%s」"
                        % (stage, label))
                except Exception as _e:
                    logger.debug("[启动判定] 派待办失败：%s", _e)
        # **非 playing 阶段**：派完待办后广播唤醒，各台各自处理自己的界面
        try:
            sch.notify_check()
        except Exception as _e_bc:
            logger.debug("[启动判定] 广播唤醒失败：%s", _e_bc)
        return True

    def _startup_screen_to_task(self, screen: str) -> str:
        """启动界面 → 该机器人在此阶段应点的按钮（无需操作返回空）。"""
        return {
            "ready": "准备",
            "settle_continue": "继续游戏",
            "settle_jiesuan": "结算",
            "bigsettle_invite": "同意",
            "bigsettle_noinvite": "结算",
        }.get(screen, "")

    def _startup_device_index(self, robot_id: str):
        """取机器人绑定的首个模拟器索引（供待办带上下文）。"""
        try:
            rob = getattr(self.scheduler, "_robots", {}).get(robot_id)
            idxes = getattr(rob, "emulator_indexes", None) or []
            if idxes:
                return idxes[0]
        except Exception:
            pass
        return None

    def _checker_drive_pre_phases(self) -> None:
        """调查员驱动前置阶段：推进 / 回退 / 播报。"""
        sch = getattr(self, "scheduler", None)
        if sch is None or not hasattr(sch, "pre_phase"):
            return
        try:
            cur = str(sch.pre_phase() or "")
        except Exception:
            return
        # **按项目规则取阶段顺序**（用户 12-21）：荣昌无定缺，
        # 硬编码会把调查员推进到不存在的 dingque → 门控3 卡死。
        order = self._pre_phase_order()
        if not cur or cur not in order:
            return
        idx = order.index(cur)
        nxt = order[idx + 1] if idx + 1 < len(order) else ""

        # ① 任一机器人上报"未检查到" → 回退上一阶段
        try:
            if hasattr(sch, "should_rollback_by_reports") \
                    and sch.should_rollback_by_reports(cur):
                fn = getattr(sch, "rollback_pre_phase", None)
                if callable(fn):
                    prev = fn("有机器人未检查到 2 种状态")
                    if prev:
                        self._emit_log(
                            "WARN",
                            "调查员：%s 阶段有机器人未检查到 → 回退到 %s"
                            % (cur, prev))
                        try:
                            sch.clear_not_found()
                        except Exception:
                            pass
                return
        except Exception:
            pass

        # ② 全员"动作完成" → 推进下一阶段
        try:
            # **准备阶段才推进 ready→exchange**（用户 12-21）：
            #   非准备阶段（大局结算/playing）即使阶段上报凑齐也不推进。
            if cur == "ready" and not sch.in_ready_phase():
                return
            # **推进前要求「全员界面一致」**（用户 12-24 实测抖动）：
            #   只看「动作完成」会让单台抢先推进 → 另一台未检查到 → 回退 →
            #   来回摆（实测 11:03:23-24 exchange ↔ ready）。
            _scr_ok = True
            try:
                if hasattr(sch, "stage_screen_consistent"):
                    _scr_ok = sch.stage_screen_consistent(cur)
            except Exception:
                _scr_ok = True
            if (hasattr(sch, "stage_all_done") and sch.stage_all_done(cur)
                    and _scr_ok):
                if nxt:
                    if hasattr(sch, "advance_stage_if_done"):
                        # **推进前先取准备汇总**（用户 12-24 实测）：
                        #   `advance_stage_if_done()` 会清当前阶段上报/准备状态 →
                        #   推进后再读 `ready_summary()` 会打印成「全员已准备（0/2）」，自相矛盾。
                        _rc0, _rt0 = 0, 0
                        try:
                            if cur == "ready":
                                _rc0, _rt0, _ = sch.ready_summary()
                        except Exception:
                            pass
                        advanced = sch.advance_stage_if_done(
                            nxt, "全员动作完成")
                    else:
                        advanced = False
                    if advanced:
                        if cur == "ready":
                            # **准备阶段结束 → 通知所有玩家进入换三张阶段**
                            # （用户 12-21）：打印实际就绪人数，并清空准备
                            # 统计，实现「准备阶段结束不再判断准备状态」。
                            _rc, _rt = _rc0, _rt0   # 推进前已取值
                            self._emit_log(
                                "INFO",
                                "调查员：全员已准备（%d/%d）→ 通知所有玩家"
                                "进入换三张阶段" % (_rc, _rt))
                            try:
                                sch.reset_ready_state(
                                    "准备阶段结束，进入换三张阶段")
                            except Exception as _e_rr:
                                logger.debug("[调查员] 清准备统计异常：%s", _e_rr)
                        else:
                            self._emit_log(
                                "INFO",
                                "调查员：%s 阶段全员完成 → 进入 %s 阶段"
                                % (cur, nxt))
                        # 通知所有机器人开始检查新阶段（解除静默）
                        if hasattr(sch, "announce_stage"):
                            sch.announce_stage(nxt, "全员完成推进")
                        return
                else:
                    # **已是本项目最后一个前置阶段 → 结束前置阶段进入对局**
                    # （用户 12-21：原来写死"定缺"，荣昌无定缺时措辞也不对）
                    try:
                        if hasattr(sch, "set_pre_phase"):
                            sch.set_pre_phase("")
                        elif hasattr(sch, "end_pre_phase"):
                            sch.end_pre_phase()
                    except Exception:
                        pass
                    self._emit_log(
                        "INFO",
                        "调查员：%s 全员完成 → 前置阶段结束，进入对局" % cur)
                    # **牌局开始：定向通知庄家开始问询**（用户 12-21 规则）：
                    #   「牌局开始首次问询通知由调查员在报听检查结束后通知庄家，
                    #     对局中由上一个身份的玩家通知下一个玩家」
                    _dealer_id = ""
                    try:
                        _ord = list(getattr(sch, "_default_play_order", None)
                                    or [])
                        if _ord:
                            _dealer_id = _ord[0]
                    except Exception:
                        _dealer_id = ""
                    if _dealer_id:
                        try:
                            sch.notify_check(_dealer_id)
                            self._emit_log(
                                "INFO",
                                "调查员：报听检查结束 → 通知庄家 %s 开始问询"
                                % _dealer_id)
                        except Exception:
                            pass
                    if hasattr(sch, "announce_stage"):
                        sch.announce_stage("playing", "前置阶段结束")
                    return
        except Exception:
            pass

        # ③ 尚未播报过当前阶段 → 播报一次（每阶段只播一次，按播报时间戳判）
        try:
            ph, ts = sch.stage_announcement() if hasattr(
                sch, "stage_announcement") else ("", 0.0)
            if ph != cur:
                if hasattr(sch, "announce_stage"):
                    sch.announce_stage(cur, "调查员首次播报")
                self._emit_log(
                    "INFO", "调查员播报：%s 阶段开始，通知所有机器人检查状态"
                    % cur)
        except Exception:
            pass

    def step(self) -> Optional[Decision]:
        """单步：识别 → 决策 → 执行。

        串行问询：执行区有多个机器人时，只有轮到的那个机器人会**操作**，
        它完成操作后才把轮次交给下一个。

        启动后的首轮比较特殊：所有机器人都可以各自探测一次画面上的
        「请出牌」提示（探测不占轮次），先探测到的那个成为首个出牌者，
        并获得后续的操作优先权。
        """
        # **Poco dump 计数**（用户 12-10）：dump 是网络往返，一个 step
        # 里多次 dump 会累积成秒级耗时。step 开头重置、末尾报告。
        _pg = getattr(self, "poco_game", None)
        if _pg is not None:
            try:
                _pg._dump_count = 0
                _pg._dump_total_ms = 0
                # **step 内复用 dump**（用户 12-10）：同一 step 内多处
                # 各自 dump（实测 8~9 次）→ 复用第一次的树。
                # step 结束必须 end_step()，否则下一 step 用陈旧树。
                _pg.begin_step()
            except Exception:
                pass
        try:
            return self._step_body()
        finally:
            if _pg is not None:
                try:
                    _pg.end_step()
                except Exception:
                    pass

    def _is_playing_now(self) -> bool:
        """当前界面是否"对局中"（playing）。

        **决定问询方式**（用户 12-21 规则）：
          · playing → **定向问询**：每次只问询 1 台，由上一个身份的玩家
            通知下一个（庄→庄下→庄对→庄上→庄…）；
          · 非 playing（准备/换三张/定缺/结算/大厅）→ **广播**（原样），
            各台各自处理自己的界面。
        """
        try:
            if self._use_poco and self.poco_game is not None:
                return self.poco_game.detect_screen() == self.SCREEN_PLAYING
        except Exception:
            pass
        return False

    def _notify_next_player(self) -> str:
        """问询结束 → 按身份顺序**定向通知**下一个玩家问询。

        4 人：庄→庄下→庄对→庄上→庄…
        3 人/2 人按对应身份减少。
        非 playing 阶段不调用（保持广播原样）。
        """
        try:
            _sch_n = getattr(self, "scheduler", None)
            if _sch_n is None:
                return ""
            _nxt = _sch_n.next_player_by_role(self.robot.id)
            if _nxt:
                _sch_n.notify_check(_nxt)
                self._emit_log(
                    "INFO",
                    "step 结束，通知下家 %s 开始问询" % _nxt)
            return _nxt
        except Exception as _e_nx:
            logger.debug("[交棒] 通知下家异常：%s", _e_nx)
            return ""

    def _in_baoting_phase(self) -> bool:
        """当前是否处于**报听阶段**（换三张之后、进入对局之前）。

        判据（用户 12-21）：
        · 报听检查过渡态（`_baoting_check_pending`）→ 在报听阶段；
        · 前置阶段未结束（`pre_phase` ∈ ready/exchange/dingque）→ 在报听阶段；
        · 其余（**playing 对局中**、结算、大厅）→ **不在报听阶段**，
          不该再去找报听按钮。

        报听是**开局阶段**闲家的一次性决定；进入对局后每步再找报听按钮
        只是噪声（实测 playing 阶段每步都打「报听检查：need=True …
        报叫按钮=None」）。
        """
        try:
            _sch = getattr(self, "scheduler", None)
            if _sch is None:
                return False
            # **只认报听检查过渡态**（用户 12-23）：报听检查阶段严格位于
            #   「换三张之后、playing 之前」。原来把 pre_phase ∈
            #   ready/exchange/dingque 也算进来 → 「结算→继续游戏」会把
            #   pre_phase 设成 ready，于是结算阶段每步都在找报听按钮
            #   （实测 18:30:36 机器人1 在准备阶段反复「报听检查：need=True」）。
            # **报听检查是正式阶段**（用户 12-24）：`pre_phase == "baoting"`',
            #   或仍处于报听过渡态，都算在报听检查阶段。
            return bool(getattr(_sch, "_baoting_check_pending", False)) or (
                str(_sch.pre_phase() or "") == "baoting")
        except Exception:
            return False

    # **项目独立流程路由表**（用户 12-25）：6 个项目各自独立入口，
    #   `_step_body` 只做分发，不承载任何项目专属阶段/流程代码。
    _PROJECT_FLOW = {
        "pdk_paodekuai":       "_step_pdk_flow",
        "yaodiren":            "_step_ydr_flow",
        "qijiang_mahjong":     "_step_qijiang_flow",
        "rongchang_mahjong":   "_step_rongchang_flow",
        "rongchang_yaojibian": "_step_yaojibian_flow",
        "xuezhan_mahjong":     "_step_xuezhan_flow",
    }

    def _project_id(self) -> str:
        """当前机器人所属项目 ID。"""
        try:
            _pid = str(getattr(getattr(self.robot, "project", None),
                               "id", "") or "")
            if _pid:
                return _pid
            from config.app_config import get as _cfg_get
            return str(_cfg_get("robot.project_id", "") or "")
        except Exception:
            return ""

    def _step_pdk_flow(self) -> Optional[Decision]:
        """**跑得快独立全流程**（用户 12-25）：准备 → 出牌 → 结算，
        不调用任何麻将共用阶段。
        """
        try:
            if self._pdk_in_game():
                _lock = getattr(self.scheduler, "pdk_step_lock", None)
                if _lock is not None:
                    with _lock:
                        ret = self._pdk_step()
                else:
                    ret = self._pdk_step()
                self._notify_siblings()
                return ret
            # 非牌局中（准备 / 结算 / 邀请）→ 跑得快自己的界面处理
            return self._pdk_room_flow()
        except Exception as e:
            logger.warning("[跑得快] 独立流程异常：%s", e)
            return None

    def _pdk_room_flow(self) -> Optional[Decision]:
        """跑得快准备 / 结算 / 邀请（独立，不套麻将【继续游戏】）。"""
        try:
            _pg = getattr(self, "poco_game", None)
            if _pg is None:
                return None
            _root = _pg._dump()
            if not _root:
                return None
            return self._pdk_room_restore(_root)
        except Exception as e:
            logger.debug("[跑得快] 房间流程异常：%s", e)
            return None

    def _pdk_room_restore(self, root) -> Optional[Decision]:
        """跑得快大厅/茶室/房间恢复（独立实现，不依赖麻将阶段）。"""
        try:
            from robot.projects.pdk_room import PdkRoomRestore
            return PdkRoomRestore(self).handle(root)
        except Exception as e:
            logger.debug("[跑得快] 房间恢复异常：%s", e)
            return None

    def _step_ydr_flow(self) -> Optional[Decision]:
        """**幺地人独立全流程**（用户 12-25）：
        准备开始 → 长牌阶段 → 进入结算 → 准备开始，
        由 `_ydr_step()` 自行处理，不调用任何麻将阶段。
        """
        try:
            if not self._is_ydr() or not self._ydr_in_table():
                return None
            ret = self._ydr_step()
            self._notify_siblings()
            return ret
        except Exception as e:
            logger.warning("[幺地人] 独立流程异常：%s", e)
            return None

    def _step_qijiang_flow(self) -> Optional[Decision]:
        """**綦江麻将独立入口**（用户 12-25）：番鸡 + 换三张，无报听/定缺。"""
        return self._step_mahjong_flow("qijiang_mahjong")

    def _step_rongchang_flow(self) -> Optional[Decision]:
        """**荣昌麻将独立入口**（用户 12-25）：换三张 + 报听 + 计分决策。"""
        return self._step_mahjong_flow("rongchang_mahjong")

    def _step_yaojibian_flow(self) -> Optional[Decision]:
        """**荣昌幺鸡变独立入口**（用户 12-25）：幺鸡变牌 + 报听 + 计分。"""
        return self._step_mahjong_flow("rongchang_yaojibian")

    def _step_xuezhan_flow(self) -> Optional[Decision]:
        """**血战麻将独立入口**（用户 12-25）：换三张 + 定缺 + 血战到底。"""
        return self._step_mahjong_flow("xuezhan_mahjong")

    # 阶段 2（1.6.2+）将把 `_step_mahjong_flow` 的麻将阶段机
    # 按 4 项目复制并裁剪为 4 份完全独立实现，删除共用阶段方法。
    def _step_mahjong_flow(self, pid: str) -> Optional[Decision]:
        """麻将项目当前共用内核（**过渡态**，阶段 2 物理拆分）。"""
        return self._step_body_impl()

    def _step_body(self) -> Optional[Decision]:
        """**纯项目路由**（用户 12-25）：按项目 ID 分发到独立流程，
        不承载任何项目专属阶段/流程代码。未知项目不落共用流程。
        """
        _pid = self._project_id()
        _fn = self._PROJECT_FLOW.get(_pid)
        if _fn:
            return getattr(self, _fn)()
        if _pid:
            logger.warning("[项目路由] 未知项目 %s → 不执行任何流程", _pid)
        return None

    def _step_body_impl(self) -> Optional[Decision]:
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
                if self._is_ydr() and self._ydr_in_table():
                    try:
                        ret = self._ydr_step()
                    finally:
                        self._notify_siblings()
                    return ret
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
                        self._watchdog_tick(_scr_wd)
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
                                    self._emit_log(
                                        "INFO",
                                        "结算面板(%s) → 点【继续游戏】"
                                        % (self.poco_game.detect_screen(_gr)
                                           or "?"))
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
                if self._is_card_game() and self._use_poco                         and self.poco_game is not None:
                    try:
                        _pr = self.poco_game._dump()
                        if _pr:
                            _pscr = self.poco_game.detect_screen(_pr)
                            if _pscr in ("settle_continue", "settle_jiesuan",
                                         "bigsettle_invite",
                                         "bigsettle_noinvite"):
                                # **「再来一局」只让房主/结算方点**（用户 12-16）：
                                # 两台都点会互相把对方的邀请弹窗点掉，
                                # 双双掉回大厅。其余机器人只等「同意」。
                                _allow_again = True
                                try:
                                    # 结算方 → 退房主（执行区第一台），见
                                    # `projects/pdk.py` 里的同款说明：
                                    # 只认 `is_settle_actor()` 时若没进过重开局
                                    # 流程（`_settle_actor` 为 None），
                                    # 三台都判"我不是结算方"→ 没人点「再来一局」
                                    # → 一起卡在大局结算。
                                    if sch is not None:
                                        _owner = str(
                                            sch.pdk_room_owner() or "")
                                        _allow_again = bool(_owner) and (
                                            _owner == self.robot.id)
                                except Exception:
                                    _allow_again = True
                                _pact, _pc = self.poco_game.pdk_settle_action(
                                    _pr, allow_again=_allow_again)
                                if _pact and _pc:
                                    _pem = self._primary_emulator_index()
                                    if _pem is not None and self._click_at(
                                            _pem, _pc[0], _pc[1], times=1,
                                            device_coord=True):
                                        self._emit_log_throttled(
                                            "INFO",
                                            "跑得快：结算界面（%s）→ 点击「%s」"
                                            % (_pscr,
                                               {"continue": "继续游戏",
                                                "agree": "同意",
                                                "back": "返回（大局结束）",
                                                "again": "再来一局"}.get(
                                                    _pact, _pact)),
                                            key="pdk_settle_body",
                                            interval=5.0)
                                        try:
                                            sch.report_screen(
                                                self.robot.id, _pscr)
                                        except Exception:
                                            pass
                                        self._notify_siblings()
                                        return None
                                # **没点成 → 本机只等待，绝不落到麻将的
                                # `_step_settle`**（用户 12-17）：那里会把
                                # 「结算」映射成 `pdk_back` =「返回」，
                                # 一点就把机器人退出房间、两台立刻不同步。
                                self._emit_log_throttled(
                                    "INFO",
                                    "跑得快：结算界面（%s）暂无可点按钮 → 等待"
                                    % _pscr,
                                    key="pdk_settle_wait", interval=8.0)
                                self._notify_siblings()
                                return None
                    except Exception as _pe:
                        logger.debug("[跑得快] 结算按钮处理异常：%s", _pe)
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
                if self._is_card_game():
                    # 只在**牌局进行中**分流；准备/结算/邀请等界面
                    # 仍走麻将的通用流程（两边一致）。
                    if self._pdk_in_game():
                        # **跑得快需要串行**（用户 11-13）：
                        # 扑克问询由游戏驱动，三台会各自独立探测，
                        # 导致日志交错（"机器人1 问询期间出现其他机器人日志"）。
                        # 用 scheduler 的锁保证同一时刻只有一台在出牌流程里。
                        _lock = getattr(sch, "pdk_step_lock", None)
                        ret = None
                        if _lock is not None:
                            with _lock:
                                ret = self._pdk_step()
                        else:
                            ret = self._pdk_step()
                        self._notify_siblings()
                        return ret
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

    def _probe_interval_ok(self) -> bool:
        """探测阶段的截图节流：两次探测之间至少间隔 probe_interval 秒。"""
        import time as _t
        gap = float(getattr(self, "probe_interval", 0) or 0)
        if gap <= 0:
            return True
        last = getattr(self, "_last_probe_ts", 0.0)
        now = _t.time()
        if last and (now - last) < gap:
            return False
        self._last_probe_ts = now
        return True

    def _wait_for_check(self) -> bool:
        """等待调度通知（阻塞，不空转）。

        等待期间只在"进入等待"和"结束等待"各打印一次，避免每秒刷屏。

        **死锁自愈**：如果所有机器人都卡在这里，就没有任何一方会发通知，
        整盘棋会一起睡死（实测出现过 34 秒空转）。所以等够
        `check_wait_timeout` 秒后主动 notify 一次，把链子重新转起来。
        """
        sch = self.scheduler
        if sch is None:
            return True
        waiting = False
        waited = 0.0
        limit = float(getattr(self, "check_wait_timeout", 3.0) or 0)
        try:
            while True:
                # 用户反馈「点停止卡顿」：等待通知时若被停止，立即退出，
                # 让 run 循环顶检查 _stop_requested 后结束线程。
                if getattr(self, "_stop_requested", False):
                    self._emit_log("INFO", "检测到停止请求，退出等待通知")
                    return False
                got = sch.wait_for_check(self.robot.id, timeout=1.0)
                if got:
                    if waiting:
                        self._emit_log("INFO", "收到通知，开始检查画面")
                        waiting = False
                    return True
                if not waiting:
                    self._emit_log("INFO", "等待出牌通知，暂不检查画面")
                    waiting = True
                waited += 1.0
                if limit > 0 and waited >= limit:
                    waited = 0.0
                    # 只有"真的很久没人发通知"才自愈。正常情况下别的机器人
                    # 会不断 notify，这里就不该插一脚（否则 5fps 截图白烧 CPU）。
                    stalled = True
                    try:
                        last = getattr(sch, "last_notify_ts", None)
                        if callable(last):
                            stalled = (time.time() - float(last())) >= limit
                    except Exception:
                        stalled = True
                    if stalled:
                        n = getattr(self, "_heal_count", 0) + 1
                        self._heal_count = n
                        # 日志节流：第 1 次必打，之后每 6 次打一条，避免刷屏
                        if n == 1 or n % 6 == 0:
                            self._emit_log(
                                "WARN",
                                "等待通知超过 %.0f 秒无人操作，主动唤醒各机器人重查（第 %d 次）"
                                % (limit, n))
                        self._notify_siblings()
        except Exception:
            return True

    def _notify_siblings(self) -> None:
        """唤醒其他机器人检查画面（吞掉所有异常，绝不打断主流程）。

        **定向问询模式下只唤醒被通知的那台**（用户 12-21）：
        playing 阶段每次只问询 1 台，广播会破坏它 —— 实测
        `[机器人4] 等待通知超过 3 秒无人操作，主动唤醒各机器人重查`
        走的是广播 → `[机器人2] 也 step 开始` → 连续两个问询。
        非定向（准备/换三张/定缺/重开局等）保持广播（原样）。
        """
        sch = self.scheduler
        if sch is None:
            return
        try:
            _tgt = ""
            try:
                _tgt = sch.notify_target()
            except Exception:
                _tgt = ""
            if _tgt:
                sch.notify_check(_tgt)
            else:
                sch.notify_check()
        except Exception:
            pass

    def _has_frame(self) -> bool:
        """本机器人当前有没有可用画面。

        执行区里勾了两个机器人、但只连了一个模拟器时，没连的那个
        每次 step 都会"未检测到操作按钮或「请出牌」"，既误导又拖慢另一个。
        这里用 provider 的 `source_ok()` 把它区分出来。
        """
        chk = getattr(self.snapshot_provider, "source_ok", None)
        if self._use_poco:
            # Poco 模式：以 Poco 控件服务连接状态为"有帧"判据
            # （截图 provider 的 source_ok 不代表 Poco 已连接）
            return bool(self.poco_game is not None
                        and getattr(self.poco_game, "_connected", False))
        if not callable(chk):
            return True          # 老 provider / 模拟 provider，不做判断
        try:
            return bool(chk())
        except Exception:
            return True

    def _emit_log_throttled(self, level: str, message: str,
                            key: str = "", interval: float = 10.0) -> None:
        """同一个 key 在 interval 秒内只打一条日志（避免刷屏）。"""
        now = time.time()
        store = getattr(self, "_throttle_ts", None)
        if store is None:
            store = {}
            self._throttle_ts = store
        if now - float(store.get(key, 0.0)) < interval:
            return
        store[key] = now
        self._emit_log(level, message)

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

    def _finish_continue(self) -> None:
        """「继续游戏」点成功：记账，全部点完则新一局开始。
        
        15:16 修复：只有一部分机器人点了「继续游戏」时（比如 [2] 点了但 [1] 没点），
        不能在这里卡住等待——否则游戏已经切到结算界面，这个机器人还在等另一个。
        策略：全部点完才清副露开新局；部分点完则让流程自然落到「结算」兜底。
        """
        self._continue_done = True  # 标记已点，避免重复检查
        sch = self.scheduler
        # **① 小局结算点【继续游戏】= 准备阶段-已准备**（用户 12-21）：
        #   统一走 `_report_ready()`，同时 mark_ready + 上报阶段动作完成，
        #   否则调查员的 `stage_all_done("ready")` 永远凑不齐。
        #   汇总日志（已准备 N/M）由调查员统一打印，本机不自己数。
        # **上报里带上结算类型**（用户 12-24）：调查员据此分流——
        #   「继续游戏」= 小局结算 → 记为**已准备**；
        #   「结算」= 大局结算 → 记为**已加入**。
        try:
            if sch is not None:
                sch.report_screen(self.robot.id, "settle_continue")
        except Exception:
            pass
        try:
            self._report_ready("点【继续游戏】")
        except Exception as e:
            logger.debug("[准备状态] 上报失败：%s", e)
        # 「继续游戏」是**本机自己的按钮**：点到了只代表本机这一步完成，
        # 其他机器人的按钮要它们各自去点（用户 13:2x 纠正）。
        try:
            done = sch.mark_continue_done(self.robot.id)
        except Exception:
            done = True
        if done:
            # 全部机器人都点了「继续游戏」，新一局开始：清空副露与出牌记录
            self._clear_melds("重开局完成，新一局开始")
            try:
                sch.clear_discards()
            except Exception:
                pass
        # 不做 _notify_siblings()：让 step() 的 finally 统一发通知，
        # 这里多发会导致通知风暴 + 等待死锁（15:16 实测复现）

    def _player_count(self) -> int:
        """当前牌局人数 = 执行区启动的机器人数量。

        血战麻将按人数分档：2 人只用筒条，3/4 人筒条万且有定缺。
        以实际启动的机器人数为准，避免配置与实际不符。
        """
        try:
            sch = self.scheduler
            if sch is not None:
                n = len(sch.list_exec() or [])
                if n > 0:
                    return n
        except Exception:
            pass
        return 2

    def _effective_rules(self) -> dict:
        """当前实际生效的规则。

        **綦江麻将按「房数」取档**（用户选的 2房/3房），
        而不是按人数 —— 房数是用户在 UI 里选的（robot.qijiang_room_count），
        决定花色：2房=筒条、3房=条筒万。

        其它项目仍按人数取档（血战 3/4 人定缺等）。
        """
        try:
            _room = self._qijiang_room_count()
            if _room:
                r = self.kb.effective_rules(_room)
                if r:
                    return r
            return self.kb.effective_rules(self._player_count())
        except Exception:
            return {}

    def _qijiang_room_count(self) -> int:
        """綦江麻将的房数（2 或 3）；非綦江项目返回 0。

        来自全局配置 robot.qijiang_room_count（UI 里的下拉框写入），
        默认 3 房。
        """
        try:
            kb = getattr(self, "kb", None)
            if kb is None:
                return 0
            pid = str(getattr(kb, "id", "") or "")
            if pid != "qijiang_mahjong":
                return 0
        except Exception:
            return 0
        try:
            from config.app_config import get as _cfg_get
            room = int(_cfg_get("robot.qijiang_room_count", 3) or 3)
        except Exception:
            room = 3
        return room if room in (2, 3) else 3

    def _ensure_ready_phase(self) -> None:
        """点【准备】时确保处于准备阶段（用户 12-21）。

        只在 `pre_phase` 为空（新一局刚开始）时切到 `ready`；
        已经进入 `exchange` / `dingque` 时**不回退** ——
        否则点一下【准备】就把状态机打回准备阶段，换三张永远进不去。
        真正的重置统计由 `manager.enter_ready_phase()` 在每小局开始时做。
        """
        try:
            sch = self.scheduler
            cur = str(sch.pre_phase() or "")
            if cur == "":
                self._push_pre_phase("ready")
        except Exception as e:
            logger.debug("[前置阶段] ensure ready 失败：%s", e)

    def _ensure_exchange_phase(self) -> None:
        """换三张阶段入口（用户 12-21）。

        正常流程由**调查员**在全员已准备后播报进入；这里只做**兜底**：
        本机已看到换三张界面、但状态机还不在 `exchange`（通知丢失）时补上。
        已经在 `exchange` 就不重复 push —— 否则会反复重置阶段计时。
        """
        try:
            sch = self.scheduler
            if str(sch.pre_phase() or "") == "exchange":
                return
            self._push_pre_phase("exchange")
        except Exception as e:
            logger.debug("[前置阶段] ensure exchange 失败：%s", e)

    def _push_pre_phase(self, phase: str) -> None:
        """进入前置阶段（带回退栈，用户 11-17 流程图）。

        优先用 scheduler.push_pre_phase（会记录上一阶段供回退）；
        老版本 scheduler 没有该方法时退回 set_pre_phase。
        """
        try:
            sch = self.scheduler
            fn = getattr(sch, "push_pre_phase", None)
            if callable(fn):
                fn(phase)
                return
            sch.set_pre_phase(phase)
        except Exception as e:
            logger.debug("[前置阶段] push 失败：%s", e)

    def _check_phase_not_found(self, screen: str = "") -> str:
        """判断当前前置阶段的「2 种状态」是否都检查不到（用户 11-17 流程图）。

        Returns: "not_yet" / "done" / "not_found" / ""（不适用）
        """
        try:
            sch = self.scheduler
            if sch is None:
                return ""
            cur = str(sch.pre_phase() or "")
            poco = getattr(self, "poco_game", None)
            if poco is None or not getattr(self, "_use_poco", False):
                return ""
            # **重开局流程的阶段**（用户 11-17）：settle_ready / agree
            # 不在 pre_phase 里，而在 restart_phase，这里做一次映射。
            try:
                if sch.is_restart_mode():
                    _rp = str(sch.restart_phase() or "")
                    if _rp == "agree":
                        cur = "agree"
                    elif _rp == "ready":
                        # 重开局里的 ready 阶段 = 小局结算准备
                        cur = "settle_ready"
            except Exception:
                pass
            if cur == "exchange":
                return poco.exchange_state_code()
            if cur == "dingque":
                return poco.dingque_state_code()
            if cur == "ready":
                # **新大局准备阶段**（用户 11-17）：
                #   ① 显示【准备】按钮（未准备）
                #   ② 已准备界面
                if screen == self.SCREEN_READY:
                    return "not_yet"
                if screen in (self.SCREEN_READY_DONE, self.SCREEN_WAITING):
                    return "done"
                if screen in ("settle_continue", "settle_jiesuan",
                              "bigsettle_invite", "bigsettle_noinvite",
                              "playing", "exchange", "dingque", "lobby"):
                    return ""      # 已在别的明确界面，不算"未检查到"
                return "not_found"
            if cur == "settle_ready":
                # **小局结算准备阶段**（用户 11-17 明确）：
                #   ①【继续游戏】按钮（= 小局结算界面，未准备）
                #   ② 已准备界面
                # 两者都不存在 → not_found
                if screen == self.SCREEN_SETTLE_CONTINUE:
                    return "not_yet"
                if (poco.button_center("继续游戏") is not None
                        if hasattr(poco, "button_center") else False):
                    return "not_yet"
                if screen in (self.SCREEN_READY_DONE, self.SCREEN_WAITING):
                    return "done"
                if screen in ("playing", "exchange", "dingque", "ready",
                              "settle_jiesuan", "bigsettle_invite",
                              "bigsettle_noinvite", "lobby"):
                    return ""      # 已在别的明确界面
                return "not_found"
            if cur == "agree":
                # **大局结算加入状态**（用户 11-17 明确）：
                #   ① 小局结算界面，有【邀请】按钮（未加入）
                #   ② 显示【邀请好友】/【准备】按钮（已加入）
                # 两者都不存在 → not_found
                try:
                    if poco.button_center("同意") is not None:
                        return "not_yet"
                except Exception:
                    pass
                if screen == self.SCREEN_BIGSETTLE_INVITE:
                    return "not_yet"
                # 已加入：出现【邀请好友】或【准备】按钮
                try:
                    if (poco.button_center("准备") is not None
                            or poco.button_center("邀请好友") is not None):
                        return "done"
                except Exception:
                    pass
                if screen in (self.SCREEN_READY, self.SCREEN_READY_DONE,
                              self.SCREEN_WAITING):
                    return "done"
                if screen in ("playing", "exchange", "dingque",
                              "settle_continue", "settle_jiesuan",
                              "bigsettle_noinvite", "lobby"):
                    return ""      # 已在别的明确界面
                return "not_found"
            return ""
        except Exception:
            return ""

    def _report_phase_not_found(self, screen: str = "") -> None:
        """检查阶段状态，**两次都不匹配**才上报（用户 11-17）。

        触发条件（用户明确）：**2 次判断都不匹配，第 2 次在第一次的 0.5~1 秒后**。
        这样可以排除"界面还没渲染完"的瞬时误判。
        """
        try:
            if self._check_phase_not_found(screen) != "not_found":
                self._not_found_first_ts = 0.0
                return
            now = time.time()
            first = float(getattr(self, "_not_found_first_ts", 0.0) or 0.0)
            if not first:
                # 第 1 次不匹配 → 记时间，等 0.5~1 秒后再判一次
                self._not_found_first_ts = now
                return
            gap = now - first
            if gap < 0.5:
                return                      # 还没到 0.5 秒，继续等
            # 第 2 次判断（重新取界面，避免用旧值）
            scr2 = ""
            try:
                if self._use_poco and self.poco_game is not None:
                    scr2 = self.poco_game.detect_screen()
            except Exception:
                scr2 = ""
            if self._check_phase_not_found(scr2) != "not_found":
                self._not_found_first_ts = 0.0
                return                      # 第 2 次匹配上了 → 不报
            # **两次都不匹配** → 上报
            self._not_found_first_ts = 0.0
            sch = self.scheduler
            cur = str(sch.pre_phase() or "")
            n = sch.report_not_found(self.robot.id, cur)
            self._emit_log(
                "WARN",
                "阶段检查：%s 阶段连续 2 次未检查到 2 种状态"
                "（间隔 %.1f 秒）→ 上报检查员，需要回退（累计 %d 台）"
                % (cur or "-", gap, n))
        except Exception as e:
            logger.debug("[阶段检查] 上报异常：%s", e)

    def _maybe_rollback_pre_phase(self, screen: str = "") -> None:
        """调查员根据「未检查到」上报**统一回退**（用户 11-17 流程图）。

        只由调查员/检查员执行，避免多台各自回退造成重复。
        """
        try:
            sch = self.scheduler
            if sch is None:
                return
            cur = str(sch.pre_phase() or "")
            if not cur:
                return
            try:
                is_actor = (sch.is_checker(self.robot.id)
                            or sch.is_settle_actor(self.robot.id))
            except Exception:
                is_actor = False
            if not is_actor:
                return
            try:
                need = sch.should_rollback_by_reports(cur)
            except Exception:
                need = False
            if not need:
                return
            self._emit_log(
                "WARN",
                "调查员判定：%s 阶段有机器人连续 2 次未检查到状态 → 回退上一阶段"
                % cur)
            fn = getattr(sch, "rollback_pre_phase", None)
            if callable(fn):
                prev = fn("机器人上报未检查到")
                if prev:
                    self._emit_log("INFO", "已回退到前置阶段「%s」" % prev)
                    try:
                        sch.clear_not_found()
                    except Exception:
                        pass
                    self._ready_done_flag = False
                    self._exchange_done_flag = False
                    self._exchange_click_count = 0
        except Exception as e:
            logger.debug("[阶段检查] 回退判定异常：%s", e)

    def _has_pre_game_phase(self) -> bool:
        """当前项目是否存在"开局前置阶段"（准备/换三张/定缺）。

        只有血战 3/4 人这类需要定缺的项目才需要在探测阶段做这些检查；
        荣昌麻将等直接进入出牌的项目走原流程，不受影响。
        """
        try:
            if self._need_dingque():
                return True
            if self._need_exchange():
                return True
            # **准备阶段所有项目都有，必须能处理**（用户 12-21 实测卡死）：
            #   原来只在 `card_game`（跑得快）时才检测 ready，麻将直接
            #   `return False` → `_check_pre_game_phases()` 不被调用 →
            #   本机走到 `_acquire_turn()` 抢轮次 → 抢不到就 `return None`
            #   → **永远点不了【准备】**，其他台一直「还差 1 个」卡死。
            #   实测日志：
            #     [机器人1] 已准备，等待其他机器人（还差 3 个）
            #     [机器人3] 已准备，等待其他机器人（还差 2 个）
            #     [机器人2] 已准备，等待其他机器人（还差 1 个）
            #     [机器人4][庄下] [门控4] 抢轮次失败（队首不是本机）→ 本轮跳过
            #   准备/换三张/定缺是**每台机器人各自的界面**，与"轮到我
            #   出牌/探测"无关，不该受轮次限制。
            try:
                if self._use_poco and self.poco_game is not None:
                    if self.poco_game.detect_screen() in ("ready",
                                                          "ready_done"):
                        return True
            except Exception:
                pass
            return False
        except Exception:
            return False

    def _wait_deal_animation(self) -> None:
        """开局后等待发牌/飞牌动画播完（用户要求：等待 1s 动画播放）。

        为什么必须等：
          开局动画里牌在飞、牌面高光闪烁、有飘字，颜色检测会把这些
          当成金色圆形按钮，于是误判成「碰/杠」。实测 10:03:11 刚点完
          准备 3 秒就把开局动画认成「杠」，还记了一个假副露。
          等动画结束再截图，误判率大幅下降。
        """
        sec = float(getattr(self, "deal_animation_wait", 1.0) or 0)
        if sec > 0:
            try:
                self._emit_log_throttled(
                    "INFO", "开局动画播放中，等待 %.1f 秒后开始识别" % sec,
                    key="deal_anim_wait", interval=3.0)
                time.sleep(sec)
            except Exception:
                pass
        # 等待期间轮转队列可能过期，重置失败计数，让下一轮重新探测
        try:
            self._turn_prompt_fail_count = 0
            self._button_handled = False
            # 标记「开局后的首次操作检查」：这一次才做 2 次识别区重试。
            # 用完即清（见 _try_action_button_with_retry）。
            self._first_action_check = True
        except Exception:
            pass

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
                        self._wait_for_check()
                    return True
                if screen == self.SCREEN_READY:
                    if getattr(self, "_ready_done_flag", False):
                        self._emit_log_throttled(
                            "INFO", "前置阶段：已准备，等待其他机器人",
                            key="wait_ready", interval=5.0)
                        self._wait_for_check()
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
                    if self._need_dingque():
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
                    self._wait_for_check()
                return True

            # ①-b 准备界面（有准备按钮）→ 点它
            #    与其他阶段同理：所有人都点了准备才算完成
            if rec.match_other_template(shot, "zhunbei", threshold=0.7):
                if getattr(self, "_ready_done_flag", False):
                    # 自己已点过准备，等其他人
                    self._emit_log_throttled(
                        "INFO", "前置阶段：已准备，等待其他机器人",
                        key="wait_ready", interval=5.0)
                    self._wait_for_check()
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
                    self._wait_for_check()
                    return True
                self._emit_log("INFO", "前置阶段：换三张界面")
                self._step_exchange()
                return True

            # ③ 定缺（仅 3/4 人局）
            if self._need_dingque() and self._looks_like_dingque(shot):
                self._emit_log_throttled("INFO", "前置阶段：定缺界面",
                                         key="dingque_ui", interval=3.0)
                self._step_dingque()
                return True

            return False
        except Exception as ex:
            logger.debug("[前置阶段] 检查异常：%s", ex)
            return False

    def _rule_flag(self, name: str, default_fn):
        """项目 handler 的规则开关（带回落，用户 12-01 步骤 4a）。

        Args:
            name: fanji_flow / blood_battle / baoting / dingque / exchange_three
            default_fn: 无 handler 时的现有判定函数（零参，返回 bool）

        Returns: bool
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "rule_flag"):
                _r = _h.rule_flag(_HCtx(self), name)
                if _r is not None:
                    return bool(_r)
        except Exception as _e:
            logger.debug("[项目隔离] rule_flag(%s) 异常（回落）：%s", name, _e)
        try:
            return bool(default_fn())
        except Exception:
            return False

    def _need_exchange(self) -> bool:
        """当前是否需要「换三张」流程 —— **自动判断，不再需要勾选**（用户 11-16）。

        设计变更背景：
          原来靠全局复选框 `robot.exchange_three` 控制，没勾选时换三张界面
          会被判成「未识别」→ 机器人卡在那里（用户实测踩坑）。
          而**定缺**一直是按项目规则自动判断的，工作正常。
          所以这里统一成自动判断，消除"忘勾选"这个坑。

        判断顺序：
          ① **项目级禁用**：项目配置里 `exchange_three=False` 且
             没有 `exchange_three_available` → 该项目确实没有换三张，返回 False
          ② **界面证据优先**（最可靠）：
             · Poco：存在 `.../HuanSanZhang/State` 节点 → 就是换三张阶段
             · 识图：匹配到「换三张确定」模板 → 同上
          ③ 都没有界面证据时，按项目支持性兜底
             （`exchange_three_available`，供"界面还没出来"的早期阶段用）
        """
        try:
            # **扑克项目没有换三张**（用户 12-16）：直接返回，避免为找
            # 「换三张界面证据」而每步 dump 一次 Poco。
            try:
                if (self._effective_rules() or {}).get("card_game"):
                    return False
            except Exception:
                pass
            rules = self._effective_rules() or {}
            strat = getattr(self.kb, "strategy", {}) or {}

            # ① 项目级禁用（显式写 false 且未标记 available）
            _proj_on = bool(rules.get("exchange_three")
                            or strat.get("exchange_three"))
            _proj_avail = bool(rules.get("exchange_three_available")
                               or strat.get("exchange_three_available"))
            if not _proj_on and not _proj_avail:
                return False

            # ② 界面证据：Poco 侧看 HuanSanZhang/State 节点
            try:
                poco = getattr(self, "poco_game", None)
                if poco is not None and getattr(self, "_use_poco", False):
                    root = poco._dump()
                    if root and poco._find_by_path(
                            root, poco.PATHS["huan_sanzhang_state"]):
                        return True
                    if root and poco._find_by_path(
                            root, poco.PATHS["huan_sanzhang"]):
                        return True
            except Exception:
                pass

            # ③ 兜底：项目支持换三张（界面可能还没渲染出来）
            if _proj_avail or _proj_on:
                return True
            return False
        except Exception:
            return False

    def _looks_like_exchange(self, shot: str) -> bool:
        """判断画面是否为换三张界面。

        优先用用户提取的模版；没有模版时返回 False（不误判）。
        """
        try:
            rec = self._ensure_recognizer()
            if rec is None:
                return False
            # 首选用户提取的「换三张_确定」按钮（绑定 huansanzhangquyu 区域）：
            # 这个按钮出现即说明确实处于换三张界面，判据最可靠。
            for name in ("huansanzhang_queding", "huansanzhang",
                         "exchange", "exchange_three"):
                try:
                    if rec.match_other_template(shot, name, threshold=0.75):
                        return True
                except Exception:
                    continue
            return False
        except Exception:
            return False

    # ------------------------------------------------------------------
    # 麻将默认问询顺序（用户 12-01）
    # ------------------------------------------------------------------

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

    def _baoting_button_present(self) -> bool:
        """当前是否出现「报听」按钮（Poco 路径 BaoJiao2 可见且可点）。

        用户 12-21：闲家上报要带"是否有报听按钮"，用它作为 (has_btn) 判据。
        """
        try:
            if not (self._use_poco and self.poco_game is not None):
                return False
            root = self.poco_game._dump()
            if not root:
                return False
            _path = getattr(self.poco_game, "PATHS", {}).get("baojiao")
            if not _path:
                return False
            for _n in self.poco_game._find_by_path(root, _path) or []:
                _pl = _n.get("payload") or {}
                if _pl.get("visible", True) and _pl.get("clickable", True):
                    return True
        except Exception:
            return False
        return False

    def _detect_baoting_phase(self, root: Optional[dict] = None) -> bool:
        """检测当前是否有报听阶段（用户 12-07，荣昌麻将系列专属）。

        判据：操作区「报听」按钮 BaoJiao2 可见（路径
        `.../游戏/Operate/下方/BaoJiao2`）。换三张结束后调用，
        有则改用闲家优先问询顺序（只问闲家是否报听，庄家不问）。
        """
        if not (self._use_poco and self.poco_game is not None):
            return False
        try:
            root = root if root is not None else self.poco_game._dump()
            if not root:
                return False
            _path = getattr(self.poco_game, "PATHS", {}).get("baojiao")
            if not _path:
                return False
            _nodes = self.poco_game._find_by_path(root, _path)
            if not _nodes:
                return False
            for _n in _nodes:
                _pl = _n.get("payload") or {}
                if _pl.get("visible", True) and _pl.get("clickable", True):
                    return True
            return False
        except Exception as _e:
            logger.debug("[报听检测] 异常：%s", _e)
            return False

    def _mj_role_log_once(self, role: str) -> bool:
        """身份上报日志**按身份去重**（用户 12-17）。

        实测 19:36 綦江麻将：4 台机器人每秒各刷一条
        「麻将默认问询顺序已设置（启动时收齐身份，身份=dealer/up/up2/down）」。
        原因是 `scheduler.report_mj_role()` 只要记下身份就返回 True，
        而 `_default_play_order` 迟迟没被设上 → 调用方以为"刚设置成功"，
        每步都打一条。这里按身份变化去重，同一个身份只打一次。
        """
        _last = getattr(self, "_mj_role_logged", None)
        if _last == role:
            return False
        self._mj_role_logged = role
        return True

    def _watchdog_tick(self) -> None:

        # **注意：本方法已整体回退到 1.5.132 版本**（用户 12-21 验证后决定）。
        # 1.5.134~1.5.147 在这方法里堆了 4 倍代码（54→213 行），其中
        # 1.5.145 的「每 60 秒 reset_turn_queue()/clear_robot_tasks()/
        # end_stage()」会把轮转队列和阶段状态反复重置 ——
        # 荣昌麻将的对局推进完全依赖这两者，等于每 60 秒被打断一次，
        # 永远推不完一局（表现为"能跑一会儿然后卡住"）。
        # 现在整段回到 1.5.132（用户确认正常的版本）。
        # 1.5.139/1.5.140 的幺地人修复在 ydr_strategy.py / projects/yaodiren.py，
        # 与本方法无关，不受影响。
        """**卡循环自愈看门狗**（用户 12-18 需求）。

        判据：距最后一次真实点击（`_click_at` 成功）超过
          · 60 秒 → 一级自愈：结束重开局流程 + 复位所有兜底节流锁
            （`_continue_ts/_fanji_ts/_invite_ts/_ready_ts` 置 0），
            让结算/番鸡/邀请/准备兜底**立刻重新尝试**；
          · 180 秒 → 二级自愈：`self.stop()`，交给应用的自动重启机制
            重建 RobotLoop（状态机彻底重置）。
        每级只打一次日志，避免刷屏。
        """
        try:
            now = time.time()
            base = float(getattr(self, "_progress_ts", 0.0) or 0.0)
            if not base:
                self._progress_ts = now
                return
            idle = now - base
            if idle > 60.0 and not getattr(self, "_wd_lv1", False):
                self._wd_lv1 = True
                for _a in ("_continue_ts", "_fanji_ts", "_invite_ts",
                           "_ready_ts"):
                    try:
                        setattr(self, _a, 0.0)
                    except Exception:
                        pass
                try:
                    _sc = getattr(self, "scheduler", None)
                    if _sc is not None and _sc.is_restart_mode():
                        _sc.finish_restart("看门狗：卡循环一级自愈")
                except Exception:
                    pass
                # **按"启动时的流程"重新判断状态**（用户 12-18）：
                # 直接复用 `_step_startup_detect()` —— 和点【启动】后首次执行
                # 完全一样：截图 → 检测当前界面 → 按界面类型做对应动作
                # （对局中就恢复问询、准备界面就点准备、结算就点结算…），
                # 而不是只清状态机。
                try:
                    self._step_startup_detect()
                except Exception as _e_sd:
                    logger.debug("[看门狗] 启动检测复用异常：%s", _e_sd)
                self._emit_log(
                    "WARNING",
                    "看门狗：已 %d 秒无动作 → 一级自愈（重新检测界面状态）"
                    % int(idle))
            elif idle > 180.0:
                self._emit_log(
                    "WARNING",
                    "看门狗：已 %d 秒无动作 → 二级自愈（重启本机器人 loop）"
                    % int(idle))
                self.stop()
        except Exception as _e_wd:
            logger.debug("[看门狗] 异常：%s", _e_wd)

    def _qj_try_report(self, root) -> None:
        """綦江麻将：进入**小局结算界面** → 上报本家鸡牌数（用户 12-17）。

        · 同一小局结算期间**只报一次**（离开结算界面后复位）；
        · 达到设定局数（0 = 不限）→ 自动停止本机器人。
        """
        try:
            if str(getattr(self.kb, "id", "") or "") != "qijiang_mahjong":
                return
            sch = getattr(self, "scheduler", None)
            if sch is None or getattr(sch, "qj_recorder", None) is None:
                return
            poco = getattr(self, "poco_game", None)
            if poco is None or not root:
                return
            _scr = poco.detect_screen(root)
            if _scr not in ("settle_continue", "settle_jiesuan"):
                self._qj_in_settle = False
                return
            if getattr(self, "_qj_in_settle", False):
                return
            _ji = poco.qj_ji_count(root)
            if _ji is None or _ji < 0:
                return          # 结算面板还没渲染好 → 下一步再读
            self._qj_in_settle = True
            self._qj_round_no = int(getattr(self, "_qj_round_no", 0) or 0) + 1
            _hu = bool(poco.qj_is_hu(root))
            # **口径诊断**（用户 12-17）：把结算面板里鸡牌相关的结构压成一行，
            # 用来核对「State 到底挂在哪一层」「胡牌者的 HuCard 长什么样」。
            # 每小局每台只打一条，确认口径后删掉。
            try:
                self._emit_log(
                    "INFO", "綦江统计诊断：%s" % poco.qj_describe_panel(root))
            except Exception:
                pass
            sch.report_qj_ji(getattr(self.robot, "id", "") or "",
                             self._qj_round_no, int(_ji), _hu)
            self._emit_log(
                "INFO", "綦江统计：第 %d 局 鸡牌 %d 张%s"
                % (self._qj_round_no, int(_ji),
                   "（本家胡牌）" if _hu else ""))
            try:
                if sch.qj_stats_should_stop():
                    # **停止全部**（用户 12-18）：原来只 self.stop()，
                    # 其余机器人还在打 → 统计该结束了却继续开局。
                    # 改为请求 UI 执行【停止】（等价于点机器人区的停止按钮），
                    # 停止流程会顺带生成统计报表。
                    self._emit_log(
                        "WARN", "綦江统计：已达设定局数 → 停止全部机器人")
                    try:
                        sch.request_stop_all("綦江统计：已达设定局数")
                    except Exception:
                        self.stop()
            except Exception:
                pass
        except Exception as e:
            logger.debug("[綦江统计] 上报异常：%s", e)

    def _mj_setup_play_order(self, reason: str = "") -> bool:
        """设置麻将默认问询顺序（按庄家身份 + 人数）。

        流程：
          ① 读自己界面的庄家标记 → 判定身份
             （庄家 / 庄家下家 / 庄家对家 / 庄家上家）
          ② 上报给调度器；**收齐所有参与机器人的身份**后生成顺序：
             4 人：庄 → 下 → 对 → 上
             3 人：庄 → 下 → 上
             2 人：庄 → 对

        触发时机（用户 12-01）：
          · 荣昌类 → 报叫检查后
          · 有换三张无定缺 → 换三张后
          · 有定缺 → 定缺后
        """
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return False
        if not (self._use_poco and self.poco_game is not None):
            return False
        try:
            _root = self.poco_game._dump()
            if not _root:
                return False
            _role = self.poco_game.mj_banker_side(_root)
            if not _role:
                return False
            # 上报身份（用户 12-07）：报听有无改由庄家本机检测「请出牌」决定
            # （见 _handle_baoting_check_transition），此处只上报身份。
            _ok = sch.report_mj_role(self.robot.id, _role)
            if _ok and self._mj_role_log_once(_role):
                self._emit_log(
                    "INFO",
                    "麻将默认问询顺序已设置（%s，身份=%s）"
                    % (reason or "触发", _role))
            return bool(_ok)
        except Exception as e:
            logger.debug("[麻将顺序] 判定身份异常：%s", e)
            return False

    def _report_role_for_order(self) -> bool:
        """**启动时优先收齐身份**（用户 12-10）。

        取消探测后，首出牌者 = 问询顺序队首（按庄家位置排），
        因此身份必须先收齐。若启动时**已在对局中**（换三张/定缺等
        前置阶段已过），每台都应尽快上报自己的庄家身份。

        只在**顺序尚未就绪**时上报（避免重复刷日志）；身份收齐后
        `set_default_play_order` 会自动纠正队列。

        Returns: True 表示本轮已上报身份（调用方应让出本轮）
        """
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return False
        if not (self._use_poco and self.poco_game is not None):
            return False
        # **扑克没有「庄家位置」概念**（用户 12-16）：`mj_banker_side` 是麻将
        # 专属，跑得快调它只会白 dump 一次并打「麻将默认问询顺序已设置」这种
        # 误导日志。跑得快的问询由游戏驱动，不需要身份收齐。
        try:
            if (self._effective_rules() or {}).get("card_game"):
                return False
        except Exception:
            pass
        # 顺序已就绪 → 不用再报
        try:
            if getattr(sch, "_default_play_order", None):
                return False
            # **已放弃定顺序 → 不再阻塞对局**（用户 12-21 实测）：
            #   `_maybe_finalize_order()` 在「没识别到庄家身份」15 秒后置
            #   `_mj_order_gave_up=True` 并**不再生成顺序**，
            #   于是 `_default_play_order` 永远为空 → 本方法每步都返回 True
            #   → `_step_body` 每步 `return None` → 机器人永远不出牌，
            #   日志表现为「[门控2] 卡在问询顺序未就绪」每 5 秒刷一次，
            #   整局 0 出牌（实测 18:11–18:12、13:17 都是这个）。
            #   顺序只是"轮转顺序优化"，不该因为定不下来就整局停摆：
            #   放弃后就让 `acquire_turn` 退回 `_exec` 顺序照常打。
            if getattr(sch, "_mj_order_gave_up", False):
                return False
        except Exception:
            pass
        try:
            _root = self.poco_game._dump()
            if not _root:
                return False
            # **只在牌局界面才报**（能识别庄家标记 = 已在对局中）
            _role = self.poco_game.mj_banker_side(_root)
            if not _role:
                return False
            _ok = sch.report_mj_role(self.robot.id, _role)
            if _ok and self._mj_role_log_once(_role):
                self._emit_log(
                    "INFO",
                    "麻将默认问询顺序已设置（启动时收齐身份，身份=%s）"
                    % _role)
            return bool(_ok)
        except Exception as e:
            logger.debug("[麻将顺序] 启动上报身份异常：%s", e)
            return False

    def _step_exchange(self) -> Optional[Decision]:
        """换三张流程（麻将通用）。

        **已迁移**（步骤 4e/6）：完整实现在
        各项目文件内的 `step_exchange`（用户 12-02 方案A：已内联）。
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "step_exchange"):
                return _h.step_exchange(_HCtx(self))
        except Exception as _e:
            logger.warning("[换三张] handler 异常：%s", _e, exc_info=True)
        return None

    def _need_dingque(self) -> bool:
        """当前人数是否需要定缺流程（血战 3/4 人局）。

        **项目隔离（步骤 4b，用户 12-01）**：优先走 handler.rule_flag
        —— 血战麻将返回 None（交回按人数判断），其他项目明确 False。
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "rule_flag"):
                _r = _h.rule_flag(_HCtx(self), "dingque")
                if _r is not None:
                    return bool(_r)
        except Exception as _e:
            logger.debug("[项目隔离] rule_flag(dingque) 回落：%s", _e)
        try:
            if self.kb.has_dingque(self._player_count()):
                return True
            return bool(self._effective_rules().get("has_dingque"))
        except Exception:
            return False

    def _confirm_ready_ui(self, timeout: float = 8.0,
                           gap: float = 0.6) -> bool:
        """**确认画面已显示【已准备】**（用户 12-24 流程规范）。

        「玩家需要点击准备（会显示【已准备】）才算完成阶段」——
        点完按钮不等确认就上报，会出现"点了但没生效也算完成"。
        这里采样到 `ready_done` 界面才算数；无 Poco（单测/截图模式）不拦。
        """
        if not (getattr(self, "_use_poco", False)
                and getattr(self, "poco_game", None) is not None):
            return True
        tries = max(1, int(timeout / gap)) if gap > 0 else 1
        for i in range(tries):
            if getattr(self, "_stop_requested", False):
                return False
            try:
                if self.poco_game.detect_screen() == "ready_done":
                    return True
            except Exception:
                pass
            if (i + 1) < tries and gap > 0:
                time.sleep(gap)
        return False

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

    def _report_ready_done(self) -> bool:
        """本机已完成准备 → 上报给调度器，等其他玩家。

        Returns: True 表示已上报。
        """
        self._ready_done_flag = True
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return False
        all_done = False
        try:
            # **统一上报**（用户 12-21）：准备状态只在准备阶段统计，
            # 且必须同时上报"阶段动作完成"，否则调查员的
            # `stage_all_done("ready")` 永远凑不齐。
            self._report_ready("点【准备】")
            # **不再强行 set_pre_phase("ready")**（用户 17:43）：
            #   准备状态是全局的，强行拉起一个"ready"阶段会
            #   让状态机错乱（阶段可能已经结束、进入对局流程了）。
            #   mark_ready_done 现在无阶段也会记账。
            all_done = bool(sch.mark_ready_done(self.robot.id))
        except Exception as e:
            logger.debug("[已准备] 上报失败：%s", e)
            return False
        if all_done:
            self._clear_melds("新的大局开始，清空副露")
            try:
                sch.clear_discards()
            except Exception:
                pass
            self._emit_log_throttled(
                "INFO", "本机已准备完毕，等待调查员确认全员就绪",
                key="ready_all_done", interval=8.0)
        else:
            left = 0
            try:
                left = sch.pre_phase_pending()
            except Exception:
                pass
            self._emit_log_throttled(
                "INFO", "已准备，等待其他机器人（还差 %d 个）" % left,
                key="ready_wait_others", interval=8.0)
        return True

    def _match_ready_done(self, shot: str, threshold: float = 0.75) -> bool:
        """画面上是否有「已准备」标记。

        用户新增「已准备」模版（yizhunbei）：
            识别到它 = 该玩家**已完成准备，在等待其他玩家准备**。

        只在**准备区**范围内匹配：
            「已准备」是金色艺术字，与定缺选项、其他玩家头顶文字容易混；
            限定区域可大幅降低误判。准备区取不到时退回全图匹配。
        """
        try:
            rec = self._ensure_recognizer()
            if rec is None:
                return False
            # ① 模板**自带**的区域绑定（yizhunbei 区域）——
            #    「已准备」标记实际在桌面中央，不在准备区里
            try:
                if rec.match_other_template(shot, "yizhunbei",
                                            threshold=threshold):
                    return True
            except Exception:
                pass
            # ② 准备区（备用）
            region = None
            try:
                region = self._ready_area()
            except Exception:
                region = None
            if region:
                try:
                    if rec.match_other_template(shot, "yizhunbei",
                                                threshold=threshold,
                                                region_rect=region):
                        return True
                except TypeError:
                    pass
                except Exception:
                    pass
            # ③ 全图（最后兜底）
            try:
                return bool(rec.match_other_template(shot, "yizhunbei",
                                                      threshold=threshold))
            except Exception:
                return False
        except Exception:
            return False

    def _looks_like_dingque(self, shot: str) -> bool:
        """判断画面是否为定缺界面。

        定缺界面特征：屏幕中部或下部出现「万 / 条 / 筒」三个可点选项。

        防误判（用户实测）：准备界面里其他玩家的「已准备」也是金色艺术字，
        单个定缺模版很容易把它误命中。因此：
          1) 反向指示：画面能看到「已准备」(yizhunbei 模版) → 还在准备阶段，
             直接判 False；
          2) 三个定缺选项（万/条/筒）**至少命中 2 个**才算定缺界面，
             单个金色文字不足以证明。
        """
        try:
            rec = self._ensure_recognizer()
            if rec is None:
                return False
            # 1) 反向指示：「已准备」存在 → 准备阶段未结束
            try:
                if rec.match_other_template(shot, "yizhunbei", threshold=0.75):
                    return False
            except Exception:
                pass
            # 2) 核心判据：屏幕中部的定缺选项（万/条/筒）至少命中 2 个。
            #    这三个是牌面大图，与金色艺术字差异明显，且在准备界面实测 0 命中；
            #    定缺界面必然同时出现 3 个选项，命中 2 个即可确认。
            #    注意：不能用 dingquezhong（"定缺中"状态字）单独判定——
            #    它与其他玩家头顶的「已准备」同为金色艺术字、位置相同（用户实测误判点）。
            hits = 0
            for name in ("dingque_wan", "dingque_tiao", "dingque_tong"):
                try:
                    if rec.match_other_template(shot, name, threshold=0.75):
                        hits += 1
                except Exception:
                    continue
            if hits >= 2:
                return True
            # 3) 兜底：若用户提取了整体界面模版 dingque（含三个选项的大图），单独命中也算
            try:
                if rec.match_other_template(shot, "dingque", threshold=0.75):
                    return True
            except Exception:
                pass
            return False
        except Exception:
            return False

    def _dingque_expect_hand(self) -> int:
        """定缺时本家应有的手牌张数（发牌完成后）。

        麻将惯例：庄家 14 张、闲家 13 张。机器人无法可靠判断谁是庄家，
        统一以 13 为"发完"下限即可（定缺发生在首出牌之前）。
        """
        return 13

    def _que_suit(self):
        """本局定缺的花色索引（0=万 1=条 2=筒），未定缺返回 None。

        **中途启动的补救**（用户 11-16）：机器人若是游戏中途启动、
        错过了定缺阶段，`_dingque_suit` 一直是 None → 出牌时不会优先
        打缺牌（违反"定缺后必须先打完缺牌"的规则）。
        这时从**界面控件**补读一次并缓存：
            .../房间面板/Heads/下方/GameStates/States/Que  (texture='万'/'条'/'筒')
        """
        v = getattr(self, "_dingque_suit", None)
        if v in (0, 1, 2):
            return v
        # 内部状态为空 → 尝试从界面补读（仅一次成功就缓存）
        if not self._need_dingque():
            return None
        try:
            poco = getattr(self, "poco_game", None)
            if poco is None or not getattr(self, "_use_poco", False):
                return None
            q = poco.dingque_suit()
            if q in (0, 1, 2):
                self._dingque_suit = q
                # 标记是**补读**来的（不是本机的定缺操作）：
                # 这样 `_step_dingque` 仍会把它当作"已定缺"跳过点击
                # （界面上已有标记说明确实定过了），但日志能区分来源。
                self._dingque_recovered = True
                label = {0: "万", 1: "条", 2: "筒"}.get(q, "?")
                self._emit_log(
                    "INFO", "定缺：从界面补读到本机定缺「%s」（中途启动恢复）"
                    % label)
                return q
        except Exception as e:
            logger.debug("[定缺] 补读异常：%s", e)
        return None

    def _forced_que_discard(self, snapshot):
        """若手牌里还有定缺花色的牌，返回必须打出的牌（kind）。

        规则（用户确认）：定缺后出牌阶段，只要手中还有缺门牌，就必须先打缺牌，
        不能按向听最优去选。多张缺门牌时随机挑一张。

        Returns: 要打出的 kind，或 None（没有缺牌，走常规决策）
        """
        try:
            que = self._que_suit()
            if que is None:
                return None
            # 识图模式 hand 已含摸牌（drawn 是末张标记），用 hand 即可；
            # Poco 模式 hand=13+drawn=1，需 hand_with_drawn()。
            if self._use_poco:
                hand = list(getattr(snapshot, "hand_with_drawn", lambda: [])() or [])
            else:
                hand = list(getattr(snapshot, "hand", []) or [])
            if not hand:
                hand = list(getattr(snapshot, "hand", []) or [])
            if not hand:
                return None
            # 缺门牌 = kind // 9 == que
            que_tiles = [k for k in hand if 0 <= k < 27 and (k // 9) == que]
            if not que_tiles:
                return None
            import random as _random
            return _random.choice(que_tiles)
        except Exception as ex:
            logger.debug("[定缺] 判断缺牌异常：%s", ex)
            return None

    def _make_que_decision(self, snapshot, kind):
        """为「打缺牌」构造一条 Decision。"""
        try:
            from robot.engine.state import Decision
        except Exception:
            from robot.engine.state import Decision
        name = self._kind_name(kind)
        suit_name = {0: "万", 1: "条", 2: "筒"}.get(kind // 9, "?")
        return Decision(
            action="discard",
            recommended=int(kind),
            score=0.0,
            confidence=1.0,
            reasoning="定缺「%s」：手中仍有缺门牌，必须先打缺牌（打出 %s）"
                      % (suit_name, name),
            alternatives=[],
            metadata={"forced_by": "dingque", "que_suit": kind // 9},
        )

    def _choose_dingque(self) -> str:
        """选择要打缺的花色（wan/tiao/tong）。

        **已迁移**（步骤 4d/6）：血战麻将实现在
        `robot/projects/mj_xuezhan.py::choose_dingque_suit`。
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "choose_dingque_suit"):
                return _h.choose_dingque_suit(_HCtx(self))
        except Exception as _e:
            logger.warning("[定缺] handler 异常：%s", _e, exc_info=True)
        return None

    def _step_dingque(self) -> Optional[Decision]:
        """定缺流程（麻将通用）。

        **已迁移**（步骤 4e/6）：完整实现在
        各项目文件内的 `step_dingque`（用户 12-02 方案A：已内联）。
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "step_dingque"):
                return _h.step_dingque(_HCtx(self))
        except Exception as _e:
            logger.warning("[定缺] handler 异常：%s", _e, exc_info=True)
        return None

    def _is_blood_battle(self) -> bool:
        """当前局是否为血战到底（有人胡牌后本局继续）。

        取值必须走**按人数解析后的规则**（`_effective_rules`），
        这样荣昌麻将这类「2 人普通 / 3、4 人血战」的项目才能在切换人数时
        正确切换玩法；静态的 self.kb.rules 无法表达按人数分档。

        **项目隔离（步骤 4b，用户 12-01）**：优先走 handler.rule_flag
        —— 荣昌系按人数（3/4 人血战）、血战麻将恒血战、綦江不血战。
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "rule_flag"):
                _r = _h.rule_flag(_HCtx(self), "blood_battle")
                if _r is not None:
                    return bool(_r)
        except Exception as _e:
            logger.debug("[项目隔离] rule_flag(blood_battle) 回落：%s", _e)
        try:
            rules = self._effective_rules() or {}
            if rules.get("blood_battle") or rules.get("continue_after_hu"):
                return True
            # 兜底：项目级静态开关（老配置没有分档时仍可用）
            base = getattr(self.kb, "rules", {}) or {}
            return bool(base.get("blood_battle") or base.get("continue_after_hu"))
        except Exception:
            return False

    def _mark_activity(self) -> None:
        """记录一次实际动作（供调度器判断牌局是否在推进）。"""
        try:
            if self.scheduler is not None:
                self.scheduler.mark_activity(self.robot.id)
        except Exception:
            pass

    def _peers_active_recently(self, window: float = 12.0) -> bool:
        """其他机器人最近是否在正常操作（出牌/碰杠等）。

        用来区分两种"检测不到请出牌"：
          - 不是自己的回合，别人正在打  → 正常，继续等
          - 全场都卡住了                → 异常，需要多界面检查
        """
        try:
            sch = self.scheduler
            if sch is None:
                return False
            last = getattr(sch, "last_activity_ts", None)
            if callable(last):
                ts = float(last() or 0.0)
                if ts > 0 and (time.time() - ts) < window:
                    return True
            return False
        except Exception:
            return False

    def _check_screen_after_fail(self) -> Optional[Decision]:
        """【兼容入口】界面纠正 → 转发到检查员判定。

        15:54 起不再由「5 次计数」触发，改由 `_ask_checker_to_judge`
        统一处理（用户要求：取消 5 次检查，由检查员判断当前状态）。
        本方法保留以兼容其它可能的调用点。
        """
        return self._ask_checker_to_judge()

    def _check_screen_after_fail_legacy(self) -> Optional[Decision]:
        """「请出牌」连续失败后，判定当前界面并纠正。

        **已用检查员机制替换原来的"多界面检查"盲扫**（2026-11-04）。

        原来：把界面切成 4 阶段、每阶段试 5 次，共 20 次，
              期间还让出轮次给下一台机器检查 ——
              结果多台机器人互相推诿、无限循环（实测 13:10 日志）。

        现在：
          ① 先判定**本机**界面，判出来就直接按界面动手（最快路径）
          ② 本机判不出 → 若我是**检查员**，做一次全设备扫描定全局状态并广播
          ③ 不是检查员 → 采用检查员广播的全局状态
          ④ 仍然拿不到 → 让出轮次，不空转

        返回：通常 None（已处理 / 已让出）。
        """
        # ① 本机界面判定
        screen = self.SCREEN_UNKNOWN
        shot = ""
        try:
            self._grab_snapshot(light=True)
            getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
            if callable(getter):
                shot = getter() or ""
            if shot:
                screen = self.detect_current_screen(shot)
        except Exception as e:
            logger.debug("[界面纠正] 本机判定异常：%s", e)

        if screen not in (self.SCREEN_UNKNOWN, ""):
            name = self.SCREEN_NAMES.get(screen, screen)
            self._emit_log("INFO", "界面纠正：本机界面=%s，按界面处理" % name)
            # **进入小局结算 → 重置全局准备状态**（全体未准备）。
            # 用户状态循环：游戏中 → 小局结算 → 已准备 0/N → ...
            # 不能只在启动时重置 —— 打了一局结束后也要重置。
            try:
                if screen in (self.SCREEN_SETTLE_CONTINUE,
                              self.SCREEN_SETTLE_JS):
                    sch0 = getattr(self, "scheduler", None)
                    if sch0 is not None:
                        sch0.reset_ready_state("检测到小局结算界面")
            except Exception:
                pass
            # 广播全局状态，其他机器人不用再各自判定
            self._publish_phase_from_screen(screen)
            self._reset_screen_check_state()
            return self._act_by_screen(screen)

        # ①-b 流局预判：全场长时间静止且本机不是等待轮次 → 牌堆摸完
        #
        # 用户指出（13:10）：4 人局摸完牌堆只剩 2 家胡时本小局结束，
        # 此时**没有「继续游戏」按钮**，必须直接进结算。
        # 若不提前识别，会一直去找不存在的「继续游戏」→ 无限循环。
        if self._looks_like_deck_exhausted():
            sch = getattr(self, "scheduler", None)
            if sch is not None:
                try:
                    sch.mark_deck_exhausted(getattr(self.robot, "id", ""))
                    self._emit_log(
                        "INFO", "牌堆摸完流局：进入重开局流程"
                                "（流局后仍有「继续游戏」，由检查员按界面判定）")
                except Exception as e:
                    logger.debug("[流局] 上报失败：%s", e)
            self._reset_screen_check_state()
            return None

        # ② 本机判不出 → 检查员做全设备扫描（一次）
        if self._am_checker():
            self._emit_log("INFO", "界面纠正：本机界面未识别，以检查员身份扫描全部设备")
            try:
                devices = self._scan_all_devices()
            except Exception as e:
                logger.debug("[界面纠正] 全设备扫描异常：%s", e)
                devices = []
            if devices:
                summary = "；".join(
                    "[%s]%s" % (d["index"], d["screen_name"]) for d in devices)
                self._emit_log("INFO", "检查员全设备扫描：%s" % summary)
                phase = self._consensus_phase(devices)
                if phase:
                    sch = getattr(self, "scheduler", None)
                    if sch is not None:
                        try:
                            sch.publish_global_phase(
                                phase, getattr(self.robot, "id", ""))
                            self._emit_log(
                                "INFO", "全域状态广播：%s（检查员判定）"
                                % sch.PHASE_NAMES.get(phase, phase))
                        except Exception:
                            pass
                # 扫描结果里有可点按钮 → 就地处理
                if self._try_click_from_devices(devices):
                    self._reset_screen_check_state()
                    return None
            self._reset_screen_check_state()
            self._release_turn(acted=False)
            return None

        # ③ 不是检查员：采用检查员广播的全局状态
        ph = self._global_phase()
        if ph:
            sch = getattr(self, "scheduler", None)
            ph_name = sch.PHASE_NAMES.get(ph, ph) if sch is not None else ph
            self._emit_log(
                "INFO", "界面纠正：采用检查员广播的全局状态=%s，等待检查员处理"
                % ph_name)
            self._reset_screen_check_state()
            self._release_turn(acted=False)
            return None

        # ④ 没检查员也没广播 → 让出轮次，不空转
        self._emit_log_throttled(
            "INFO", "界面纠正：暂无法判定界面，交回检查员",
            key="screen_fail", interval=6.0)
        self._reset_screen_check_state()
        try:
            self._release_turn(acted=False)
            self.scheduler.notify_check()
        except Exception:
            pass
        return None

    def _ask_checker_to_judge(self) -> Optional[Decision]:
        """检测不到「请出牌」和操作按钮 → 交检查员判断当前状态。

        用户要求（15:54）：
            "取消5次检查，未检测到操作按钮或「请出牌」，
             请调查员判断当前状态，如果是游戏中，继续问询下家，
             如果进入小局结算，走小局结算流程"

        行为：
            · 本机是**检查员** → 判定界面：
                - 游戏中（等别人打牌） → 广播 PLAYING，继续问询下家
                - 结算类界面           → 走小局结算流程（重开局）
                - 准备类界面           → 走准备流程
            · 本机**不是**检查员 → 直接让出轮次，等检查员结论
                （采用检查员广播的全局状态）
        """
        # ① 非检查员 → 让出轮次，等检查员
        if not self._am_checker():
            phase = self._global_phase()
            sch = getattr(self, "scheduler", None)
            # **细分状态**（用户 12-01）：
            #   "游戏中·问询阶段" → 指定的出牌者 → 继续问询
            #   "游戏中·等待问询" → 其他机器人 → 让出轮次等待
            _ask_robot = ""
            try:
                _ask_robot = sch.global_ask_robot() if sch else ""
            except Exception:
                _ask_robot = ""
            if phase == getattr(sch, "PHASE_PLAYING_ASK", "") and _ask_robot:
                if _ask_robot == getattr(self.robot, "id", ""):
                    self._emit_log(
                        "INFO",
                        "调查员判定：游戏中 → 本机是问询阶段，继续问询")
                    try:
                        self._release_turn(acted=False)
                        self.scheduler.notify_check()
                    except Exception:
                        pass
                    return None
                self._emit_log(
                    "INFO",
                    "调查员判定：游戏中 → 本机等待问询（问询者 %s）"
                    % _ask_robot)
                try:
                    self._release_turn(acted=False)
                    self.scheduler.notify_check()
                except Exception:
                    pass
                return None
            if phase:
                ph_name = (sch.PHASE_NAMES.get(phase, phase)
                           if sch is not None else phase)
                # **广播"结算中" → 进入重开局流程**（用户 12-01 修复：
                # 3 人局有人胡牌后卡在小局结算界面）
                # 原来这里只是"采用状态后继续问询" → 永远不点
                # 【继续游戏】→ 卡死在结算界面。
                if phase == getattr(sch, "PHASE_SETTLE", ""):
                    self._emit_log(
                        "INFO",
                        "采用检查员广播的状态=结算中 → 进入重开局流程"
                        "（点本机「继续游戏」）")
                    try:
                        if not sch.is_restart_mode():
                            sch.begin_restart(self.robot.id)
                    except Exception:
                        pass
                    try:
                        self._release_turn(acted=False)
                        self.scheduler.notify_check()
                    except Exception:
                        pass
                    return None
                self._emit_log(
                    "INFO", "未检测到操作按钮或「请出牌」，"
                            "采用检查员广播的状态=%s，继续问询下家" % ph_name)
            else:
                self._emit_log(
                    "INFO", "未检测到操作按钮或「请出牌」，"
                            "由检查员判断当前状态，继续问询下家")
            try:
                self._release_turn(acted=False)
                self.scheduler.notify_check()
            except Exception:
                pass
            return None

        # ② 检查员 → 判定界面
        self._emit_log("INFO", "未检测到操作按钮或「请出牌」，"
                                "以检查员身份判断当前状态")
        screen = self._detect_screen_now()
        name = self.SCREEN_NAMES.get(screen, screen)
        self._emit_log("INFO", "检查员判定当前界面 = %s" % name)

        # ②-b 本机判不出 → 扫描**全部设备**确定全局状态
        if screen in (self.SCREEN_UNKNOWN, ""):
            try:
                devices = self._scan_all_devices()
            except Exception as e:
                logger.debug("[检查员] 全设备扫描异常：%s", e)
                devices = []
            if devices:
                summary = "；".join(
                    "[%s]%s" % (d["index"], d["screen_name"]) for d in devices)
                self._emit_log("INFO", "检查员全设备扫描：%s" % summary)
                # 用扫描结果里最"具体"的界面作为本机判定依据
                for d in devices:
                    if d["index"] == self._action_emulator_index():
                        screen = d.get("screen", self.SCREEN_UNKNOWN)
                        name = self.SCREEN_NAMES.get(screen, screen)
                        self._emit_log("INFO", "检查员采用本机(%s)扫描结果：%s"
                                       % (d["index"], name))
                        break
                phase = self._consensus_phase(devices)
                if phase:
                    sch0 = getattr(self, "scheduler", None)
                    if sch0 is not None:
                        try:
                            sch0.publish_global_phase(
                                phase, getattr(self.robot, "id", ""))
                            self._emit_log(
                                "INFO", "全域状态广播：%s（检查员判定）"
                                % sch0.PHASE_NAMES.get(phase, phase))
                        except Exception:
                            pass

        # 广播全局状态，其他机器人直接采用
        self._publish_phase_from_screen(screen)

        # 结算类 → 走小局结算流程
        if screen in (self.SCREEN_SETTLE_CONTINUE, self.SCREEN_SETTLE_JS,
                       self.SCREEN_BIGSETTLE_INVITE,
                       self.SCREEN_BIGSETTLE_NOINVITE):
            self._emit_log("INFO", "检查员判定为结算界面，走小局结算流程")
            try:
                if not self.scheduler.is_restart_mode():
                    self.scheduler.begin_restart(self.robot.id)
                # **不再 begin_stage("settle")**（用户 11-11 卡死修复）：
                # 结算流程（settle→again→agree→ready）由 restart_phase 状态机
                # 推进，各机器人**不上报** stage，stage 永远收不齐 →
                # 任何 _stage_reported_once=True 的机器人会永久卡在
                # 「已上报本步完成，等待检查员通知」空转（实测 16:31：
                # 机器人2 胡牌后彻底静默 40 分钟，机器人1 点完「再来一局」
                # 后无人点「同意」）。
                #
                # 旧 stage（如 continue）残留也要清掉，避免同样的空转。
                try:
                    if hasattr(self.scheduler, "end_stage"):
                        self.scheduler.end_stage()
                except Exception:
                    pass
            except Exception:
                pass
            return self._step_restart()

        # 准备类 → 走准备流程
        if screen in (self.SCREEN_READY, self.SCREEN_READY_DONE,
                       self.SCREEN_WAITING, self.SCREEN_DINGQUE,
                       self.SCREEN_EXCHANGE):
            self._emit_log("INFO", "检查员判定为准备界面，走准备流程")
            return self._act_by_screen(screen)

        # 游戏中（或未识别）→ 继续问询下家
        self._emit_log("INFO", "检查员判定为游戏中（或未识别），继续问询下家")
        # **清一圈记录**（bug 修复 12-03 实测 12:48）：
        # 检查员每次重新判定"游戏中"意味着上一圈已经空转完，
        # 旧记录继续留着只会让 ask_circle_complete 永远 False
        # → 全场"本圈尚未问询完"死循环（reset_ask_circle 此前
        #   定义了但从未被调用）。清掉让新圈重新计。
        try:
            if hasattr(self.scheduler, "reset_ask_circle"):
                self.scheduler.reset_ask_circle()
        except Exception:
            pass
        try:
            self._release_turn(acted=False)
            self.scheduler.notify_check()
        except Exception:
            pass
        return None

    def _reset_screen_check_state(self) -> None:
        """清理旧的"多界面检查"计数（保留字段以兼容旧测试）。"""
        self._screen_check_loop = 0
        self._screen_check_phase = 0
        self._screen_check_attempts = 0
        self._turn_prompt_fail_count = 0

    def _confirm_no_button_already_done(self, need: int = 3,
                                        gap: float = 1.0) -> bool:
        """确认本机这一步确实已完成（按钮已点过/界面已推进）。

        为什么要多次确认：
            弹窗从弹出到渲染完成有动画延迟，某一帧可能看不到按钮。
            一帧就上报"已完成"会漏点按钮。

        流程：连续 need 次判定为「无准备按钮」才返回 True；
              期间若某次看到「继续游戏」按钮 → 返回 False（应去点）。

        Returns: True = 本机这一步已完成，可上报。
        """
        try:
            for i in range(max(1, int(need))):
                if i:
                    time.sleep(gap)
                if self._try_continue_button(probe_only=True):
                    return False          # 按钮还在 → 没点过
                screen = self._detect_screen_now()
                if screen not in (self.SCREEN_WAITING, self.SCREEN_READY):
                    return False          # 界面变了 → 不是这种情况
            return True
        except Exception:
            return False

    def _detect_screen_now(self) -> str:
        """取一张新截图并判定当前界面类型（失败返回 unknown）。

        与 _screen_fallback 里内联的逻辑相同，抽出来供多处复用。
        """
        try:
            # Poco 模式：直接走 Poco 界面判断（无需截图）
            if self._use_poco and self.poco_game is not None:
                return self.detect_current_screen()
            self._grab_snapshot(light=True)
            getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
            shot = getter() if callable(getter) else ""
            if not shot:
                return self.SCREEN_UNKNOWN
            return self.detect_current_screen(shot)
        except Exception as e:
            logger.debug("[界面检测] 异常：%s", e)
            return self.SCREEN_UNKNOWN

    def _looks_like_deck_exhausted(self) -> bool:
        """判断本小局是否因「牌堆摸完」而结束。

        判定依据（全部满足）：
          ① 本机上次是出牌者（刚打过牌，等别人响应）
          ② 已连续失败多次（确实检测不到「请出牌」和操作按钮）
          ③ 其他机器人最近 window 秒内**没有动作**（全场静止）
             —— 正常等别人打牌时对方会很快出牌，不会静止
          ④ 不在重开局流程中（避免重复触发）

        注意：这是启发式判定，误判的代价可接受 ——
        即使误判成流局，也只是提前进结算流程，
        而结算界面本身有「继续游戏」时 _fallback_settle_action 仍会先点它。
        """
        try:
            sch = getattr(self, "scheduler", None)
            if sch is None:
                return False
            if sch.is_restart_mode():
                return False            # 已在重开局流程
            if getattr(sch, "is_deck_exhausted", lambda: False)():
                return False            # 已上报过
            # Poco：牌堆数为 0 是流局的强信号（用户 11-10：牌堆在
            # .../房间面板/桌面朝向/牌数）。牌堆为 0 且所有玩家问询
            # 无操作 → 本小局结束，进入小局结算。
            if self._use_poco and self.poco_game is not None:
                try:
                    dc = self.poco_game.deck_count()
                    if dc is not None and dc <= 0:
                        # **上报「牌堆为 0」事实**（用户 12-24）：规则②的硬条件，
                        #   调查员据此判定"牌堆摸完"。
                        try:
                            sch.mark_deck_zero(getattr(self.robot, "id", ""))
                        except Exception:
                            pass
                    if (dc is not None and dc <= 0
                            and not self._peers_active_recently(window=15.0)):
                        return True
                except Exception:
                    pass
            # 其他机器人最近有动作 → 说明牌局还在推进，不是流局
            if self._peers_active_recently(window=15.0):
                return False
            # **全场静止时长**判定（不再用失败次数 ——
            # 15:54 取消了「5 次检查」计数，失败次数不再增长）。
            # 用「最近一次通知时间」近似：连通知都停了说明真没人动。
            try:
                last_notify = float(sch.last_notify_ts() or 0.0)
            except Exception:
                last_notify = 0.0
            if last_notify > 0 and (time.time() - last_notify) < 12.0:
                return False            # 还在正常轮转，不是流局
            return True
        except Exception:
            return False

    def _am_checker(self) -> bool:
        """本机是否是当前检查员。

        检查员机制：重开局时随机指定一个机器人当检查员，
        由它判定界面类型后通知其他人（scheduler._checker）。
        没有检查员时，退化为"轮到的机器人自己判"。
        """
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return True          # 单机器人场景，自己就是检查员
        try:
            checker = getattr(sch, "_checker", None)
            if checker is None:
                return True      # 未指定检查员 → 谁轮到自己谁判
            return checker == getattr(self.robot, "id", None)
        except Exception:
            return True

    def _checker_has_no_device(self, sch) -> bool:
        """检查员是否**无绑定设备**（调查员）（用户 12-16）。

        调查员只汇总上报、不操作设备，所以它走的是
        `_step_checker_only`，**永远不会**执行 `_step_check_screen`
        里的「检查员分支」——而把 restart_phase 从 check 推到 settle
        的代码只在那里。结果：两台非检查员一直等结论、检查员从不给结论
        → 大局结算界面死锁（实测 12:26 第 8/8 局卡 5 分钟）。
        """
        try:
            cid = getattr(sch, "_checker", None)
            if not cid:
                return False
            r = (getattr(sch, "_robots", {}) or {}).get(cid)
            if r is None:
                return False
            return not list(getattr(r, "emulator_indexes", None) or [])
        except Exception:
            return False

    def _try_click_from_devices(self, devices) -> bool:
        """从全设备扫描结果里找可点按钮并点击（检查员执行）。

        Returns: True 表示点了某个按钮。
        """
        # 优先级：同意 > 继续游戏 > 再来一局 > 结算 > 准备
        order = (("tongyi", "同意"),
                 ("jixuyouxi", "继续游戏"),
                 ("zailiayiju", "再来一局"),
                 ("jiesuan", "结算"),
                 ("zhunbei", "准备"))
        for tpl, label in order:
            for d in devices:
                if label in d.get("buttons", ()):
                    self._emit_log(
                        "INFO", "检查员：设备 %s 有「%s」，代为点击"
                        % (d["index"], label))
                    if self._click_button_on_device(d, tpl, label):
                        return True
        return False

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

    def _pdk_ask_again_confirm(self) -> None:
        """其他机器人：找不到「同意」时，回问检查员是否点成功。"""
        try:
            sch = getattr(self, "scheduler", None)
            if sch is None:
                return
            # 已经有结果就不重复问
            _ready, _ok = sch.again_confirm_result()
            if _ready:
                if _ok:
                    self._emit_log_throttled(
                        "INFO", "检查员确认「再来一局」已点成功，重新检查邀请框",
                        key="again_confirmed_ok", interval=3.0)
                else:
                    self._emit_log_throttled(
                        "WARN", "检查员确认「再来一局」**未点成功**，"
                                "等它重新点击",
                        key="again_confirmed_fail", interval=3.0)
                return
            sch.request_again_confirm(getattr(self.robot, "id", ""))
        except Exception as e:
            logger.debug("[重开局] 请求确认异常：%s", e)

    def _pdk_handle_again_confirm(self) -> None:
        """检查员：处理其他机器人发来的「再来一局」确认请求。

        检查员自己看得出来「再来一局」是否点成功：
          · 界面上还有「再来一局」按钮 → 没点成功 → 重新点
          · 界面已进入邀请/等待 → 点成功 → 回复成功
        """
        try:
            sch = getattr(self, "scheduler", None)
            if sch is None:
                return
            who = sch.take_again_confirm_request()
            if who is None:
                return
            self._emit_log("INFO", "收到 %s 的确认请求，检查「再来一局」状态" % who)
            need_reclick = False
            try:
                if self._use_poco and self.poco_game is not None:
                    root = self.poco_game._dump()
                    # 还能定位到「再来一局」按钮 → 说明之前那次没点成功
                    if self.poco_game.button_center("再来一局", root=root) is not None:
                        need_reclick = True
                else:
                    # 识图模式：模板还能匹配到「再来一局」也算没成功
                    rec = getattr(self, "recognizer", None)
                    if rec is not None:
                        try:
                            getter = getattr(self.snapshot_provider,
                                             "get_last_screenshot", None)
                            shot = getter() if callable(getter) else ""
                        except Exception:
                            shot = ""
                        if shot and rec.match_other_template(
                                shot, "zailiayiju", threshold=0.70):
                            need_reclick = True
            except Exception:
                need_reclick = False

            if need_reclick:
                self._emit_log("WARN", "「再来一局」未点成功，重新点击")
                ok = self._click_other_button("zailiayiju", "再来一局")
                if ok:
                    self._reset_fail("again")
                    try:
                        # 重新通知大家点「同意」
                        sch.mark_again_done(self.robot.id)
                    except Exception:
                        pass
                    self._emit_log("INFO", "已重新点「再来一局」，再次通知大家点「同意」")
                sch.reply_again_confirm(bool(ok), getattr(self.robot, "id", ""))
            else:
                self._emit_log("INFO", "确认「再来一局」已点成功，通知大家重新检查邀请框")
                sch.reply_again_confirm(True, getattr(self.robot, "id", ""))
        except Exception as e:
            logger.debug("[重开局] 处理确认请求异常：%s", e)

    def _looks_like_playing_now(self) -> bool:
        """当前画面是否已经回到牌局中（有「请出牌」提示）。

        用于判断"重开局流程是否已经不需要继续了"：
        如果界面已经能检测到请出牌，说明这一局已经在打，
        再等/再点「继续游戏」都是错的。
        """
        # **跑得快用扑克判据**（用户 12-16）：
        # 麻将的「请出牌」文本检测对扑克完全无效，但每步仍会 dump 一次
        # Poco 并打一条「turn_tip 未命中」诊断 —— 实测 5 分钟 86 次无效
        # dump（每次 80~500ms）+ 86 条噪声日志，明显拖慢出牌节奏。
        try:
            if (self._is_card_game() and self._use_poco
                    and self.poco_game is not None):
                _r = self.poco_game._dump()
                if not _r or not self.poco_game.pdk_is_card_game(_r):
                    return False
                try:
                    return bool(self.poco_game.pdk_hand_cards(_r))
                except Exception:
                    return True
        except Exception:
            pass
        try:
            # **Poco 模式不依赖截图帧**（用户 11-12）：Poco 用控件树判断，
            # `_has_frame()` 依赖 scrcpy 截图，Poco 模式下可能恒为 False
            # → 这里恒返回 False，误判"还没回到牌局"，卡在重开局流程。
            _poco_ok = bool(self._use_poco and self.poco_game is not None)
            if not _poco_ok:
                self._grab_snapshot(light=True)
                if not self._has_frame():
                    return False
            return bool(self._detect_turn_prompt_only())
        except Exception:
            return False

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

    def _find_other_button(self, name: str, region_rect=None,
                           threshold: float = 0.7):
        """在最近一张截图里找「其他模版」里的按钮。

        Returns: (x, y, conf) 或 None
        """
        # Poco 模式：用 Poco 控件定位按钮
        if self._use_poco and self.poco_game is not None:
            try:
                btn = self._TEMPLATE_BTN.get(name, name)
                center = self.poco_game.button_center(btn)
                if center is None:
                    return None
                return (center[0], center[1], 1.0)
            except Exception:
                return None

        shot = ""
        getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
        if callable(getter):
            shot = getter() or ""
        if not shot:
            return None
        try:
            rec = self._ensure_recognizer()
            if rec is None:
                return None
            m = rec.match_other_template(shot, name, region_rect=region_rect,
                                         threshold=threshold)
            if not m:
                return None
            return (int(m.get("x", 0)), int(m.get("y", 0)),
                    float(m.get("conf", 0.0)))
        except Exception as e:
            logger.debug("匹配其他模版 %s 失败：%s", name, e)
            return None

    def _click_other_button(self, name: str, label: str = "",
                            region_rect=None, threshold: float = 0.7) -> bool:
        """找到「其他模版」里的按钮并单击一次。返回是否点到。

        threshold: 匹配阈值，默认 0.7。对易误判的按钮（如报听与胡同位置）
                   可传更高值收紧。
        """
        hit = self._find_other_button(name, region_rect=region_rect,
                                      threshold=threshold)
        if not hit:
            return False
        x, y, conf = hit
        label = label or name
        if self.dry_run:
            self._emit_log("INFO", "[dry-run] 检测到「%s」按钮 at (%d,%d)" % (label, x, y))
            return True
        em_index = self._action_emulator_index()
        if em_index is None:
            self._emit_log("WARN", "机器人未绑定模拟器，跳过点击「%s」" % label)
            return False
        if self._click_at(em_index, x, y, times=1,
                          device_coord=bool(self._use_poco
                                            and self.poco_game is not None)):
            self._acted_this_step = True
            self._emit_log("INFO", "单击「%s」按钮 at (%d,%d)（conf=%.2f）"
                           % (label, x, y, conf))
            return True
        self._emit_log("ERROR", "单击「%s」按钮失败" % label)
        return False

    def _settle_region(self) -> tuple:
        """结算流程按钮区域（下半屏 y∈[0.30,0.99]）。

        用户（11-10）：识图「结算」模板全屏匹配在小局结算界面 conf=1.00
        误中标题区 at (510,262)（y=0.24），导致误判大局结算、误点。
        结算弹窗按钮（继续游戏/结算/再来一局/同意）都在**下半屏**，
        限制匹配区域到 y∈[0.30,0.99]，防误中标题/信息区。

        注意：**不用 RegionStore.find_by_purpose("continue")**——用户配置的
        「继续游戏」按钮区域可能很窄（只框住继续游戏），不含「结算/再来一局/
        同意」按钮，会漏检。统一用下半屏宽区域。
        """
        return (0.02, 0.30, 0.98, 0.99)

    def _click_settle_button(self, name: str, label: str,
                             threshold: float = 0.7,
                             region_rect=None) -> bool:
        """点击结算流程按钮，并**校验是否真的生效**（失败自动重试一次）。

        为什么需要校验（实测 16:44）：
            「再来一局」是**上一界面渲染中途**被匹配到的残留，
            点击命令发出去了，但游戏当时还没弹出新弹窗 → 点击无效。
            表现为：日志显示"单击「再来一局」…conf=1.00"，
            但画面纹丝不动，后续所有人都在找「同意」而找不到 → 死循环。

        校验方式：点击前后对比**整个画面**（这里不是手牌区，
        因为结算界面没有手牌），变化明显即认为生效。

        **Poco 模式跳过校验**（用户 11-11）：Poco 点击是设备级 input，
        响应快但界面还有过渡动画，截图 diff 常为 0% → 误判「点击无效」
        → 重试 + 等待超时（实测 15:34：实际点「结算」成功，却被判无变化）。
        Poco 不走识图，点击命中即视为成功。
        """
        # Poco 模式：点击即成功，不做画面 diff 校验（用户 11-11）
        if self._use_poco and self.poco_game is not None:
            ok = self._click_other_button(name, label, region_rect=region_rect,
                                          threshold=threshold)
            return bool(ok)
        before = self._current_shot()
        if not self._click_other_button(name, label, region_rect=region_rect,
                                        threshold=threshold):
            return False
        # 等动画
        wait_s = self._op_wait_seconds()
        if wait_s > 0:
            time.sleep(wait_s)
        self._grab_snapshot(light=True)
        after = self._current_shot()
        ratio = self._image_diff_ratio(before, after)
        if ratio >= 0.01:
            return True
        # 画面没变化 → 多半是点到了残留/无效位置，重试一次
        self._emit_log(
            "WARN", "「%s」点击后画面无变化（%.2f%%），可能是旧界面残留，"
                    "等待界面就绪后重试一次" % (label, ratio * 100))
        self._wait_settle_ui(label)
        if self._click_other_button(name, label, region_rect=region_rect,
                                    threshold=threshold):
            if wait_s > 0:
                time.sleep(wait_s)
            self._grab_snapshot(light=True)
            ratio2 = self._image_diff_ratio(before, self._current_shot())
            if ratio2 >= 0.01:
                self._emit_log("INFO", "「%s」重试后生效" % label)
                return True
            self._emit_log("ERROR", "「%s」重试后画面仍无变化" % label)
        return False

    def _wait_settle_ui(self, expect_label: str,
                        timeout_s: float = 6.0) -> bool:
        """等待结算流程的下一个界面渲染出来。

        结算 → 再来一局 → 同意 → 准备 是**界面逐步弹出**的，
        前一步点完后必须等新界面出现，否则下一步会拿旧帧去匹配，
        匹配到的是残留内容（实测 16:44 的死循环根因）。

        Args:
            expect_label: 期望出现的按钮名（用于日志）
            timeout_s: 最长等待秒数

        Returns: True 表示等到了预期界面
        """
        # Poco 模式：不做识图模板轮询等待（用户 11-11「Poco 取消一切校验」）。
        # Poco 用控件树判界面，_try_continue_button/detect_screen 已足够；
        # 这里轮询 _find_other_button 走的是识图模板，Poco 模式下无意义，
        # 只会白等 6 秒（实测 15:34「等待「结算」界面超时（6.0 秒）」）。
        if self._use_poco and self.poco_game is not None:
            # 仅按 Poco 控件树快速确认一次界面已切换，最多等 2 秒
            deadline = time.time() + 2.0
            while time.time() < deadline:
                try:
                    if self.poco_game.detect_screen() != "unknown":
                        return True
                except Exception:
                    pass
                time.sleep(0.3)
            return True
        tpl = {"再来一局": "zailiayiju", "同意": "tongyi",
               "结算": "jiesuan", "准备": "zhunbei"}.get(expect_label)
        if not tpl:
            return False
        deadline = time.time() + float(timeout_s or 6.0)
        while time.time() < deadline:
            self._grab_snapshot(light=True)
            shot = self._current_shot()
            if shot:
                try:
                    if self._find_other_button(tpl, threshold=0.7):
                        return True
                except Exception:
                    pass
            time.sleep(0.4)
        self._emit_log(
            "WARN", "等待「%s」界面超时（%.1f 秒）" % (expect_label, timeout_s))
        return False

    def _ready_area(self):
        """准备区（zhunbeiquyu）的相对比例矩形。"""
        try:
            from robot.region_store import RegionStore
            r = RegionStore().get_rect("zhunbeiquyu")
            if r:
                return r
        except Exception:
            pass
        return None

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
                    self._wait_for_check()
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

    def _try_continue_button(self, probe_only: bool = False) -> bool:
        """检测「继续游戏」按钮并单击一次。

        Args:
            probe_only: True 时只检测不点击，且不会退而匹配「结算」按钮，
                        供检查员判断界面类型使用（避免误点结算）。

        结算界面的按钮顺序固定为（左→右）：
            申请解散 / 查看牌桌 / 分享一下 / 继续游戏
        所以必须**取同一排里最右边的那个**。以前用的是"取面积最大的色块"，
        实测会点到「查看牌桌」，把界面卡在牌桌详情上。
        """
        # Poco 模式：用 Poco 控件定位「继续游戏/结算」
        if self._use_poco:
            # Poco 模式但 poco_game 未连接 → **不静默回退识图**（用户 11-10：
            # 机器人1 Poco 连接失败，_try_continue_button 回退识图，识图「结算」
            # 模板在小局结算界面 conf=1.00 误匹配 → 误判大局结算、误点「结算」）。
            # 提示并放弃，让用户先确认 Poco 连接。
            if self.poco_game is None:
                self._emit_log("WARN",
                               "Poco 未连接（poco_game 为空），"
                               "无法定位结算按钮，请先连接模拟器 Poco")
                return False
            try:
                screen = self.poco_game.detect_screen()
                btn = None
                if screen == self.SCREEN_SETTLE_CONTINUE:
                    btn = "继续游戏"
                elif screen == self.SCREEN_SETTLE_JS:
                    # 有「结算」无「继续游戏」= 大局结算界面（2人局1人胡 /
                    # 3人局2人胡 / 牌张摸完）。probe_only 只探测「继续游戏」，
                    # 不能把「结算」当成「继续游戏」——否则 _step_check_screen
                    # 会误走小局结算流程（实际却去点「结算」，用户 19:35 实测：
                    # 机器人2 判「小局结算」却 Poco 点击「结算」at (510,262)）。
                    if probe_only:
                        return False
                    btn = "结算"
                elif screen == self.SCREEN_BIGSETTLE_NOINVITE:
                    # 大局结算（无邀请弹窗）：点「再来一局」（BtnNext）。
                    # Poco 节点名是 BtnNext、无文本"再来一局"（用户 11-10 路径），
                    # button_center("再来一局") 按 AllOverPanel 路径定位。
                    # probe_only 返回 False（无「继续游戏」），检查员判结算。
                    if probe_only:
                        return False
                    btn = "再来一局"
                elif not probe_only:
                    # **只在真的存在「继续游戏」时才点**（用户 11-17 实测修复）：
                    # 原来这里有个危险兜底 —— 找不到「继续游戏」就退而点「结算」。
                    # 后果（实测 11:57）：
                    #   界面是「大局结算 + 邀请弹窗」（该点「同意」），
                    #   但 _step_continue 阶段找不到「继续游戏」→ 退而点「结算」
                    #   → 界面被打乱，机器人1/2 都点了不该点的按钮。
                    # 现在：找不到「继续游戏」就直接返回 False，
                    # 让上层按实际界面类型（邀请弹窗→同意）处理。
                    c = self.poco_game.button_center("继续游戏")
                    if c:
                        btn = "继续游戏"
                if btn is None:
                    return False
                center = self.poco_game.button_center(btn)
                if center is None:
                    return False
                if probe_only:
                    return True
                em_index = self._primary_emulator_index()
                if em_index is None:
                    return False
                self._emit_log("INFO", "Poco 点击「%s」at (%d,%d)"
                               % (btn, center[0], center[1]))
                return self._click_at(em_index, center[0], center[1],
                                      times=1, device_coord=True)
            except Exception as e:
                logger.debug("Poco 继续游戏失败：%s", e)
                return False

        try:
            shot = ""
            getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
            if callable(getter):
                shot = getter() or ""
            if not shot:
                return False
            import cv2
            img = cv2.imread(shot)
            if img is None:
                return False
            H, W = img.shape[:2]
            from robot.region_store import RegionStore
            from robot.suit_classifier import find_continue_button, find_button_row

            st = RegionStore()
            # 优先用用户设置的「继续游戏 按钮」区域；
            # 没有单独区域时在整个下半屏找（结算弹窗一定在中下部）
            rects = [rg["rect"] for rg in st.find_by_purpose("continue")]
            if not rects:
                # 默认区域要**够宽**：真实结算界面「继续游戏」在 x≈1910/2340=0.82，
                # 以前写成 0.8 会把它直接裁在区域外，只能点到旁边的按钮。
                rects = [(0.02, 0.30, 0.98, 0.99)]

            pos = None
            count = 0
            row_names = ""
            template_name = ""
            # 1) 模板匹配：优先检测「继续游戏」模板（jixuyouxi）
            #    必须用 _ensure_recognizer()：直接 getattr 在识别器尚未创建时
            #    会返回 None，导致整段模板匹配被跳过、只能退化到色块检测
            #    （实测设备2 走色块、设备1 走模板，行为不一致）。
            recognizer = self._ensure_recognizer()
            if recognizer is not None:
                for rect in rects:
                    m = recognizer.match_other_template(shot, "jixuyouxi", region_rect=rect)
                    if m:
                        pos = (int(m["x"]), int(m["y"]))
                        template_name = "继续游戏"
                        count = 2
                        break
                # 2) 没找到「继续游戏」模板，检测「结算」模板（jiesuan）
                #    probe_only（检查员探测）时不走这一步：只想知道有没有「继续游戏」，
                #    否则会把结算按钮当成"点到了继续游戏"，导致误判 + 误点。
                if pos is None and not probe_only:
                    for rect in rects:
                        m = recognizer.match_other_template(shot, "jiesuan", region_rect=rect)
                        if m:
                            pos = (int(m["x"]), int(m["y"]))
                            template_name = "结算"
                            count = 1
                            break
            # 3) 模板匹配都没命中，用色块检测作为后备。
            #    **probe_only 时跳过**：色块检测在动画帧（自摸发光、发牌特效、
            #    手牌全亮）上会找到完全错误的位置（实测点到了 (1682,831)），
            #    而检查员据此判定"是继续游戏界面"，导致点错 + 流程跑偏。
            #    检查员的判定必须基于模板命中，宁可判不出来多等一会儿。
            if pos is None and not probe_only:
                # 色块检测兜底：但必须再确认一次"这个位置附近确实有按钮模版"，
                # 否则动画帧（自摸发光、手牌全亮）会给出完全错误的位置。
                for rect in rects:
                    ax1 = int(rect[0] * W); ay1 = int(rect[1] * H)
                    ax2 = int(rect[2] * W); ay2 = int(rect[3] * H)
                    hit = find_continue_button(img, (ax1, ay1, ax2, ay2))
                    if not hit:
                        continue
                    _cx, _cy = int(hit[0]), int(hit[1])
                    # 交叉验证：以命中点为中心，取一块比模版略大的区域再匹配一次
                    _tpl_ok = False
                    try:
                        _tpl_path = os.path.join(rec._others_dir(), "jixuyouxi.png")
                        if os.path.exists(_tpl_path):
                            _t = cv2.imread(_tpl_path)
                            if _t is not None:
                                _th, _tw = _t.shape[:2]
                                _pad = int(max(_tw, _th) * 0.6)
                                _vx1 = max(0, _cx - _tw // 2 - _pad)
                                _vy1 = max(0, _cy - _th // 2 - _pad)
                                _vx2 = min(W, _cx + _tw // 2 + _pad)
                                _vy2 = min(H, _cy + _th // 2 + _pad)
                                if _vx2 - _vx1 > _tw and _vy2 - _vy1 > _th:
                                    _m = rec._match_multiscale(
                                        shot, _tpl_path,
                                        [_vx1, _vy1, _vx2, _vy2])
                                    _tpl_ok = bool(_m and float(_m.get("conf", 0)) >= 0.7)
                    except Exception as _e:
                        logger.debug("色块交叉验证异常：%s", _e)
                        _tpl_ok = False
                    if not _tpl_ok:
                        logger.info("[继续游戏] 色块命中 (%d,%d) 但附近无按钮模版，判为动画误检，跳过",
                                    _cx, _cy)
                        continue
                    pos = (_cx, _cy)
                    count = hit[2]
                    template_name = "继续游戏(色块)"
                    try:
                        row = find_button_row(img, (ax1, ay1, ax2, ay2))
                        row_names = " ".join("%d" % b["cx"] for b in row)
                    except Exception:
                        row_names = ""
                    break
            if pos is None:
                return False

            if probe_only:
                self._emit_log("INFO", "检测到「%s」按钮（仅探测，不点击）" % template_name)
                return True
            if self.dry_run:
                self._emit_log("INFO", "[dry-run] 检测到「%s」按钮，不点击" % template_name)
                return True

            em_index = self._action_emulator_index()
            if em_index is None:
                self._emit_log("WARN", "机器人未绑定模拟器，跳过点击「%s」" % template_name)
                return True
            x, y = pos
            if count <= 1:
                # 正常情况下这一排有 4 个按钮，只认出 1 个说明区域框得不对，
                # 最右法则会失效（可能仍然是「查看牌桌」），这里提示用户检查
                self._emit_log(
                    "WARN", "结算界面只识别到 %d 个按钮，请检查「继续游戏」区域设置"
                            "（正常应有 4 个：申请解散/查看牌桌/分享一下/继续游戏）" % count)
            if self._click_at(em_index, x, y, times=1):
                self._emit_log(
                    "INFO", "单击「%s」按钮 at (%d,%d)"
                            "（同排 %d 个按钮，取最右；各按钮 x=%s）"
                            % (template_name, x, y, count, row_names or "-"))
                return True
            self._emit_log("ERROR", "单击「%s」按钮失败" % template_name)
            return True
        except Exception as e:
            logger.debug("继续游戏按钮检测异常：%s", e)
            return False

    # ------------------------------------------------------------------
    # 启动后界面状态检测
    # ------------------------------------------------------------------
    # 界面类型常量
    SCREEN_UNKNOWN = "unknown"          # 未识别
    SCREEN_READY = "ready"              # 准备界面，有「准备」按钮
    SCREEN_READY_DONE = "ready_done"    # 准备界面，有「已准备」标记（本机已准备，等别人）
    SCREEN_WAITING = "waiting"          # 准备界面，无准备按钮（待其他玩家加入）
    SCREEN_PLAYING = "playing"          # 游戏中，有一方「请出牌」
    SCREEN_SETTLE_CONTINUE = "settle_continue"   # 小局结算：有「继续游戏」
    SCREEN_SETTLE_JS = "settle_jiesuan"          # 小局结算：有「结算」
    SCREEN_BIGSETTLE_INVITE = "bigsettle_invite"     # 大局结算：有邀请弹窗
    SCREEN_BIGSETTLE_NOINVITE = "bigsettle_noinvite" # 大局结算：无邀请弹窗
    SCREEN_LOBBY = "lobby"              # 游戏大厅（房间列表，不在牌局内）
    SCREEN_DINGQUE = "dingque"          # 定缺界面（选择要打缺的花色）
    SCREEN_EXCHANGE = "exchange"        # 换三张界面（仅血战 3/4 人且勾选了该规则）

    SCREEN_NAMES = {
        "ready": "准备界面（有准备按钮）",
        "ready_done": "准备界面（已准备，等待其他玩家）",
        "waiting": "准备界面（无准备按钮，待其他玩家加入）",
        "playing": "游戏中（有一方请出牌）",
        "settle_continue": "小局结算（继续游戏）",
        "settle_jiesuan": "小局结算（结算）",
        "bigsettle_invite": "大局结算（有邀请弹窗）",
        "bigsettle_noinvite": "大局结算（无邀请弹窗）",
        "lobby": "游戏大厅（未进入牌局）",
        "dingque": "定缺（选择要打缺的花色）",
        "exchange": "换三张（选择三张同花色牌交换）",
        "unknown": "未识别",
    }

    def detect_current_screen(self, shot: str = "",
                              poco_root: dict = None) -> str:
        """检测当前模拟器处于哪个界面。

        判定顺序（从强特征到弱特征）：
            1) 有「继续游戏」按钮  → 小局结算-继续游戏
            2) 有「结算」按钮      → 小局结算-结算
            3) 有「再来一局」      → 大局结算
               - 有「同意」按钮（邀请弹窗）→ 大局结算-有邀请
               - 否则                     → 大局结算-无邀请
            4) 有「准备」按钮      → 准备界面-有准备按钮
            5) 有「请出牌」提示    → 游戏中
            6) 都没有：
               - 手牌区能识别到牌  → 准备界面-无准备按钮（待其他玩家加入）
               - 否则              → 未识别

        Returns: SCREEN_* 常量之一
        """
        # Poco 模式：用 Poco 控件树判断界面（替代截图模板匹配）
        if self._use_poco and self.poco_game is not None:
            try:
                # **方案A**（用户 11-16）：优先复用调用方给的 dump 结果，
                # 避免同一 step 内重复 dump（每次约 200KB / 0.3s）
                _scr = self.poco_game.detect_screen(poco_root)
                # **换三张 / 定缺 必须遵守开关**（用户 11-11）：Poco 侧
                # detect_screen 只要看到 HuanSanZhang / DingQue 节点就返回
                # exchange/dingque，但全局复选框没勾选时这两个界面不会出现，
                # 若照搬会误判。与识图模式（`_need_exchange`/`_need_dingque`
                # 前置判断）保持一致。
                #
                # **修正**（用户 11-16）：原来没勾选就直接判 `unknown`，
                # 导致"换三张界面 → 启动检测：当前界面 = 未识别"，
                # 完全不告诉用户发生了什么。
                # 现在：未勾选时**仍识别为 exchange/dingque**，
                # 但打日志说明「未启用，将跳过该流程」，由上层决定不处理。
                if _scr == "exchange" and not self._need_exchange():
                    self._emit_log_throttled(
                        "WARN",
                        "检测到【换三张】界面，但「换三张」未启用 → 跳过换牌",
                        key="exchange_disabled", interval=10.0)
                    return _scr
                if _scr == "dingque" and not self._need_dingque():
                    self._emit_log_throttled(
                        "WARN",
                        "检测到【定缺】界面，但当前项目/人数不需要定缺 → 跳过",
                        key="dingque_disabled", interval=10.0)
                    return _scr
                return _scr
            except Exception as e:
                logger.debug("Poco detect_screen 失败：%s", e)
                return self.SCREEN_UNKNOWN

        try:
            if not shot:
                getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
                if callable(getter):
                    shot = getter() or ""
            if not shot:
                return self.SCREEN_UNKNOWN

            rec = self._ensure_recognizer()
            if rec is None:
                return self.SCREEN_UNKNOWN

            # 1) 继续游戏 / 2) 结算
            # 区域限制 _settle_region()（用户 11-10）：识图「结算」模板全屏
            # 匹配在小局结算界面误中标题区 at (510,262)（y=0.24）→ 误判大局结算。
            # 结算按钮都在下半屏，限制到 y∈[0.30,0.99] 防误中。
            _sreg = self._settle_region()
            if rec.match_other_template(shot, "jixuyouxi",
                                        region_rect=_sreg, threshold=0.7):
                return self.SCREEN_SETTLE_CONTINUE
            if rec.match_other_template(shot, "jiesuan",
                                        region_rect=_sreg, threshold=0.7):
                return self.SCREEN_SETTLE_JS

            # 3) 大局结算：再来一局
            if rec.match_other_template(shot, "zailiayiju",
                                        region_rect=_sreg, threshold=0.7):
                if rec.match_other_template(shot, "tongyi",
                                            region_rect=_sreg, threshold=0.7):
                    return self.SCREEN_BIGSETTLE_INVITE
                return self.SCREEN_BIGSETTLE_NOINVITE

            # 4) 准备界面
            if rec.match_other_template(shot, "zhunbei",
                                        region_rect=_sreg, threshold=0.7):
                return self.SCREEN_READY

            # 4-b) 「已准备」标记 → 本机已完成准备，在等其他人
            #
            # 用户新增了「已准备」模版（yizhunbei）：
            # 识别到它就代表**该玩家已完成准备，在等待其他玩家准备**。
            # 这是 PREPARE 状态下的第三种界面表现（用户 12:42 定义）：
            #   待玩家加入（邀请）/ 有准备按钮 / **等待其他玩家准备** / 有同意按钮
            if self._match_ready_done(shot):
                return self.SCREEN_READY_DONE

            # 4.5) 换三张界面：仅血战 3/4 人且勾选了「换三张」规则时才检测
            if self._need_exchange() and self._looks_like_exchange(shot):
                return self.SCREEN_EXCHANGE

            # 4.6) 定缺界面：仅在当前人数需要定缺时才检测
            if self._need_dingque() and self._looks_like_dingque(shot):
                return self.SCREEN_DINGQUE

            # 5) 游戏中：请出牌
            if self._detect_turn_prompt_only():
                return self.SCREEN_PLAYING

            # 6) 兜底：既没有按钮、也没有「请出牌」。
            #
            # **关键**：拿不出"准备"的正面证据时，**不能**判成准备界面。
            # 用户（14:48）：手牌 13 张 ≠ 准备界面 ——
            #   发牌后未摸牌也是 13 张，那是"等待摸牌/等待操作"。
            #   所以手牌数量不能用来判定准备界面。
            try:
                import cv2
                img = cv2.imread(shot)
                if img is None:
                    return self.SCREEN_UNKNOWN
                brightness = float(img.mean())
                # 黑屏（截图失败/切换中）直接判未识别
                if brightness < 25:
                    return self.SCREEN_UNKNOWN
                # 游戏大厅：底部有一条「所有游戏 / 刷新 / 快速加入」操作栏，
                # 表现为屏幕最下方 8% 区域有大面积暖色（金色）色块。
                # 注意：_looks_like_lobby 是 @staticmethod，
                # **不能**用 self.xxx(img) 调用 —— 那会传两个参数，
                # 抛 TypeError 后被下面的 except 吞掉，
                # 导致整个兜底分支失效、界面永远判「未识别」。
                # 这是个长期存在的隐藏 bug（实测 14:48 才发现）。
                if RobotLoop._looks_like_lobby(img):
                    return self.SCREEN_LOBBY
                # **对局中（非本家回合）**：牌桌中央有骰盘/牌河。
                # 必须在 SCREEN_WAITING 之前判断 ——
                # 否则"别人打牌我方等待"会被误判成"准备界面"，
                # 机器人就不去打牌了（实测 14:48）。
                if RobotLoop._looks_like_in_game(img):
                    return self.SCREEN_PLAYING
                # 剩下的都是"对局中但牌桌特征不明显"的画面
                # （如刚发完牌、骰盘还没渲染出来）。
                # **能识别出手牌 → 判为游戏中（等待操作）**，
                # 而不是准备界面 —— 13 张牌是发牌后的正常手牌数。
                if self._hand_recognizable(shot):
                    return self.SCREEN_PLAYING
                # 连手牌都认不出，且没有准备相关证据 → 未识别
                return self.SCREEN_UNKNOWN
            except Exception as e:
                logger.debug("[界面检测] 兜底异常：%s", e)
                return self.SCREEN_UNKNOWN
        except Exception as ex:
            logger.debug("[界面检测] 异常：%s", ex)
            return self.SCREEN_UNKNOWN

    def _is_in_game_phase(self) -> bool:
        """当前是否处于**对局中**（游戏中 / 等待操作 / 等待摸牌）。

        用于「游戏中不检查准备状态」这条规则：
        准备状态只在结算→准备流程里有效，
        已经在打牌了就别再看准备状态了（用户 14:48）。
        """
        try:
            shot = ""
            getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
            if callable(getter):
                shot = getter() or ""
            if not shot:
                return False
            screen = self.detect_current_screen(shot)
            return screen == self.SCREEN_PLAYING
        except Exception:
            return False

    def _hand_recognizable(self, shot: str) -> bool:
        """画面里能否识别出手牌。

        用于区分：
            · 对局中（发牌后未摸牌，13 张）→ 能识别 → 判游戏中
            · 准备界面（手牌背面/未发牌）→ 认不出 → 不判游戏中
        """
        try:
            rec = self._ensure_recognizer()
            if rec is None:
                return False
            area = None
            try:
                from robot.region_store import RegionStore
                area = list(RegionStore().get_rect("hand"))
            except Exception:
                area = None
            if not area:
                return False
            r = rec.recognize(shot, ui_regions={"hand_area": area}, n_melds=0)
            return bool(r is not None and len(r.hand) >= 10)
        except Exception:
            return False

    @staticmethod
    def _looks_like_in_game(img) -> bool:
        """判断是否处于**对局中**（可能是非本家回合）。

        背景（14:48 实测）：
            对局中但不是本家回合时，画面上**没有「请出牌」提示**，
            detect_current_screen 的弱兜底会把它判成
            「准备界面（无准备按钮）」→ 机器人以为在等玩家加入，
            实际该打牌。

        判据：**中央骰盘**（带「北/南/东/西」的方块）。
        它只在牌局开始后出现：
            对局中   → 有（无论牌河是否为空 —— 牌河空了骰盘还在）
            准备界面 → 没有（桌面是空的，等玩家加入）

        骰盘特征：红边框 + 绿色的东南西北字。
        实测 3 张对局中截图，绿色占比 5.8%~20.1%。
        """
        try:
            import cv2 as _cv2
            import numpy as _np
            if img is None:
                return False
            h, w = img.shape[:2]
            # 中央骰盘区域（避开底部手牌区与四周玩家信息）
            x1, x2 = int(w * 0.42), int(w * 0.58)
            y1, y2 = int(h * 0.28), int(h * 0.54)
            region = img[y1:y2, x1:x2]
            if region.size == 0:
                return False

            hsv = _cv2.cvtColor(region, _cv2.COLOR_BGR2HSV)
            # 绿色：东南西北四个字（骰盘唯一稳定的绿色来源）
            green = _cv2.inRange(hsv, (40, 90, 80), (85, 255, 255))
            # 红色：骰盘边框
            red = _cv2.inRange(hsv, (0, 120, 90), (12, 255, 255))
            g = float(green.mean())
            r = float(red.mean())
            # 绿色字是判据（>3%），红色边框作辅助（>1%）
            return g > 3.0 or r > 8.0
        except Exception as ex:
            logger.debug("[界面检测] 对局中判定异常：%s", ex)
            return False

    def _looks_like_lobby(img) -> bool:
        """判断是否处于游戏大厅（房间列表界面）。

        大厅底部有「所有游戏 / 刷新 / 快速加入」操作栏：一条贯穿左右的
        暖色（偏金黄）长条。牌局内没有这种特征。
        """
        try:
            import cv2 as _cv2
            h, w = img.shape[:2]
            band = img[int(h * 0.92):h, :]
            if band.size == 0:
                return False
            hsv = _cv2.cvtColor(band, _cv2.COLOR_BGR2HSV)
            hue = hsv[:, :, 0]
            sat = hsv[:, :, 1]
            val = hsv[:, :, 2]
            # 金色/橙色：H 约 10~35（OpenCV H 范围 0~179），饱和度和亮度都较高
            warm = ((hue >= 8) & (hue <= 38) & (sat > 90) & (val > 120))
            ratio = float(warm.mean())
            return ratio > 0.25
        except Exception as ex:
            logger.debug("[界面检测] 大厅判定异常：%s", ex)
            return False

    # ------------------------------------------------------------------
    # 通用兜底：连续 2 次识别失败 → 全屏判定当前画面 → 按状态决策
    # ------------------------------------------------------------------

    # **失败重试上限**（用户 11-13）：连续失败超过这个次数就自动重启机器人
    _AUTO_RESTART_FAIL_LIMIT = 20

    def _discard_retry_limit(self) -> int:
        """出牌失败重试次数（取「通用设置 → 出牌重试次数(机器人)」）。

        配置键 `ui.discard_retry_count`（默认 3）。
        用户 11-13：这一项原来只在脚本回放里用，机器人是硬编码的，
        现在机器人也读同一份配置（通用设置里已补上入口）。
        """
        try:
            from config.app_config import get as _cfg_get
            v = int(_cfg_get("ui.discard_retry_count", 3) or 3)
            return max(1, v)
        except Exception:
            return 3

    def _bump_fail(self, action: str) -> bool:
        """记录一次操作识别失败，返回是否已连续失败到需要全屏兜底。

        Args:
            action: 操作名（如 "continue" / "ready" / "settle" / "discard"），
                    不同操作分别计数，互不干扰。
        """
        try:
            store = getattr(self, "_fail_counts", None)
            if store is None:
                store = {}
                self._fail_counts = store
            store[action] = int(store.get(action, 0)) + 1
            # 出牌失败阈值可配（通用设置 → 出牌重试次数(机器人)），
            # 其他动作仍按 2 次触发全屏兜底。
            _limit = (self._discard_retry_limit()
                      if action == "discard" else 2)
            # **累计连续失败总数**（用户 11-13）：
            # 任意动作失败都算一次；成功操作会走 `_reset_fail` 清零。
            self._fail_total = int(getattr(self, "_fail_total", 0)) + 1
            if self._fail_total >= self._AUTO_RESTART_FAIL_LIMIT:
                self._trigger_auto_restart(action)
            return store[action] >= _limit
        except Exception:
            return False

    def _trigger_auto_restart(self, action: str = "") -> None:
        """连续失败达到上限 → 请求 UI 自动重启本机器人（停止→启动）。

        用户需求（11-13）：「失败重试超过 20 次时，直接重新启动机器人
        （类似点击应用-机器人区的【停止→启动】）」。
        """
        try:
            if getattr(self, "_auto_restart_fired", False):
                return
            self._auto_restart_fired = True
            self._fail_total = 0
            msg = ("连续失败 %d 次（最后一次：%s），自动重启机器人"
                   % (self._AUTO_RESTART_FAIL_LIMIT, action or "-"))
            self._emit_log("WARN", msg)
            if _HAS_QT:
                try:
                    self.alert_signal.emit("auto_restart", msg)
                except Exception:
                    pass
            logger.warning("[自动重启] %s：%s", self.robot.name, msg)
        except Exception as e:
            logger.debug("[自动重启] 触发异常：%s", e)

    def _reset_fail(self, action: str = "") -> None:
        """重置失败计数。action 为空时清空全部。"""
        try:
            # **成功操作 → 连续失败计数清零**（用户 11-13）：
            # 只有"连续"失败才该重启，中间成功过就重新计时。
            self._fail_total = 0
            self._auto_restart_fired = False
            store = getattr(self, "_fail_counts", None)
            if store is None:
                return
            if action:
                store.pop(action, None)
            else:
                store.clear()
        except Exception:
            pass

    def _screen_fallback(self, action: str) -> Optional[Decision]:
        """连续 2 次识别失败后的统一兜底。

        全屏重新截图 → 判定当前处于什么界面 → 按状态执行对应动作。
        这样不管卡在哪个环节（继续游戏、准备、结算、出牌……），
        都能自动纠正到正确的下一步。

        Returns: 通常返回 None（已处理），调用方据此结束本轮。
        """
        self._reset_fail(action)
        # Poco 模式但 poco_game 未连接 → 不静默回退识图判定（用户 11-10：
        # 识图 detect_screen 全屏「结算」模板在小局结算界面误匹配 → 误判）。
        if self._use_poco and self.poco_game is None:
            self._emit_log("WARN",
                           "Poco 未连接，跳过识图兜底（等待 Poco 连接）")
            return None
        try:
            self._grab_snapshot(light=True)
            shot = ""
            getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
            if callable(getter):
                shot = getter() or ""
            if not shot:
                return None
            screen = self.detect_current_screen(shot)
            name = self.SCREEN_NAMES.get(screen, screen)
            self._emit_log("WARN",
                           "「%s」连续 2 次未识别到，全屏判定当前界面：%s"
                           % (self._ACTION_NAMES.get(action, action), name))

            # 本机判定出来了 → 广播全局状态，其他机器人不用各自全屏判定。
            # 用户要求（12:42）：一个机器人判出状态，其他必然同状态。
            if screen not in (self.SCREEN_UNKNOWN, ""):
                self._publish_phase_from_screen(screen)
            else:
                # 本机判不出来 → 看看有没有别人广播过，用它引导自己
                ph = self._global_phase()
                if ph:
                    sch = getattr(self, "scheduler", None)
                    ph_name = (sch.PHASE_NAMES.get(ph, ph)
                               if sch is not None else ph)
                    self._emit_log(
                        "INFO",
                        "本机界面未识别，采用其他机器人广播的全局状态：%s"
                        "（将按该状态重新确认本机界面）" % ph_name)
            return self._act_by_screen(screen)
        except Exception as ex:
            logger.debug("[兜底] 全屏判定异常：%s", ex)
            return None

    _ACTION_NAMES = {
        "continue": "继续游戏",
        "ready": "准备",
        "settle": "结算",
        "again": "再来一局",
        "agree": "同意",
        "discard": "出牌",
        "action_button": "操作按钮",
        "dingque": "定缺",
        "exchange": "换三张",
    }

    def _fallback_settle_action(self, screen: str) -> bool:
        """结算界面兜底：按当前阶段直接动手，别干等状态机。

        Returns: True 表示本机执行了动作；False 表示本机没有可点的按钮
                 （调用方应转去做「全设备检查」）。

        场景（实测 16:44）：
            机器人1 处于「同意」阶段，但界面上根本没有「同意」按钮
            （因为点「再来一局」没生效，邀请框没弹出来），
            于是反复"找不到同意 → 兜底 → 只有日志 → 空转"。

        这里根据**界面上实际有什么**来决定动作：
            · 有「再来一局」→ 说明该点它（结算方）
            · 有「同意」      → 点它（非结算方）
            · 有「结算」      → 点它（还在小局结算）
            · 有「继续游戏」  → 点它
            · 都没有          → 什么都不做，等下一轮
        """
        try:
            sch = self.scheduler
            phase = ""
            try:
                phase = sch.restart_phase()
            except Exception:
                phase = ""
            shot = self._current_shot()
            if not shot:
                return False

            # **先探测界面上有哪些按钮，再决定点哪个**。
            # 不能"点了没生效就退而点下一个"——那会在「再来一局」明明
            # 存在却没点中的情况下，误去点不存在的「同意」。
            # 判定标准：按钮**存在**才点，点了没生效就重试/等待，不换目标。
            for tpl, label, mark in (
                    ("zailiayiju", "再来一局", "mark_again_done"),
                    ("tongyi", "同意", "mark_agree_done"),
                    ("jiesuan", "结算", "mark_settle_done")):
                try:
                    present = bool(self._find_other_button(
                        tpl, region_rect=self._settle_region(), threshold=0.7))
                except Exception:
                    present = False
                if not present:
                    continue
                # 按钮在界面上：点它（内部带校验重试）
                if self._click_settle_button(tpl, label,
                                             region_rect=self._settle_region()):
                    self._emit_log("INFO", "兜底：已点「%s」" % label)
                    # 优先用强制推进（兜底时阶段可能已对不上），
                    # 失败再退回常规 mark_*
                    try:
                        adv = sch.force_advance_by_button(self.robot.id, tpl)
                    except Exception:
                        adv = False
                    if not adv:
                        try:
                            getattr(sch, mark)(self.robot.id)
                        except Exception:
                            pass
                    if label == "再来一局":
                        self._wait_settle_ui("同意")
                    elif label == "结算":
                        self._wait_settle_ui("再来一局")
                    return True
                # 点了但没生效 → 等界面就绪后下一轮再试，不换目标
                self._emit_log(
                    "INFO", "兜底：「%s」已点击但画面无变化，等待界面就绪"
                    % label)
                self._wait_settle_ui(label)
                return True

            self._emit_log(
                "INFO", "兜底：结算界面暂无可点按钮（当前阶段 %s），"
                        "转全设备检查" % (phase or "未知"))
            return False
        except Exception as e:
            logger.debug("[兜底] 结算界面动作失败：%s", e)

    # ---- 界面(14种) → 全局状态(3种) 映射 ----
    # 用户定义：
    #   PLAYING  游戏中：请出牌 / 无请出牌
    #   SETTLE   结算：小局结算（未准备-有继续游戏、已准备-点过继续游戏）、
    #                  大局结算（小局结算-有结算按钮、大局结算-再来一局按钮）
    #   PREPARE  准备：待玩家加入（邀请）、房间已满未准备（有准备按钮）、
    #                  等待其他玩家准备（无按钮）、待同意加入房间（有同意按钮）
    _SCREEN_TO_PHASE = {
        "playing": "playing",
        "settle_continue": "settle",
        "settle_jiesuan": "settle",
        "bigsettle_invite": "settle",
        "bigsettle_noinvite": "settle",
        "ready": "prepare",
        "ready_done": "prepare",      # 已准备，等其他玩家（PREPARE 的第三种表现）
        "waiting": "prepare",
        "dingque": "prepare",
        "exchange": "prepare",
        "lobby": "prepare",
        "unknown": "",
    }

    def _screen_to_phase(self, screen: str) -> str:
        """把本机界面类型映射到全局状态（3 种之一）。无法判定返回空。"""
        return self._SCREEN_TO_PHASE.get(screen, "")

    def _consensus_phase_from_reports(self, max_age: float = 60.0) -> str:
        """**从各机器人上报里汇总全场共识**（用户 12-01）。

        规则同 `_consensus_phase`：多数派；平票按
        settle > prepare > playing（结算阶段更具体，错判代价更低）。
        只有**参与对局的机器人**（_exec）的上报才计入——调查员
        自己没有设备，不上报。

        **时效过滤**（bug 修复 12-01）：只采信 `max_age` 秒内的上报。
        **max_age 由 10 秒放宽到 60 秒**（用户 12-21 实测卡死）：机器人只在
        界面**变化**时上报，调查员按 15 秒节流轮询；10 秒 TTL 会让
        「14:29:11 上报、14:29:22 轮询」时全部过期 → `_phase` 为空 →
        调查员无限「等待各机器人上报界面判定（当前 2 个上报）」。
        上报是按机器人覆盖写的，界面一变就会刷新，60 秒 TTL 不会误用旧状态。
        原来不过滤时效 → 过期的"游戏中"上报被当成当前状态广播
        → 机器人1/2 一直"采用广播状态=游戏中，继续问询"→ 死循环
        （实测 14:23 准备了却广播游戏中）。
        """
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return ""
        try:
            _reports = sch.screen_reports()
        except Exception:
            return ""
        try:
            # **用"参与对局者"而不是 _exec**（用户 12-21）：实测 机器人1
            # zone=standby（不在 _exec）但确实在对局中，它的上报被过滤掉 →
            # 只剩 1 台参与汇总，稍有延迟就没有共识 → 调查员一直等。
            _pf = getattr(sch, "_participants", None)
            _exec = set(_pf() if callable(_pf) else
                        (getattr(sch, "_exec", None) or []))
        except Exception:
            try:
                _exec = set(getattr(sch, "_exec", None) or [])
            except Exception:
                _exec = set()
        _now = time.time()
        _counts = {}
        for _rid, _rep in (_reports or {}).items():
            if _exec and _rid not in _exec:
                continue          # 非对局者（调查员）不计入
            # **时效过滤**：过期上报不参与汇总
            try:
                _ts = float(_rep.get("ts") or 0)
                if _ts and (_now - _ts) > max_age:
                    continue
            except Exception:
                pass
            _ph = self._screen_to_phase(_rep.get("screen", ""))
            if _ph:
                _counts[_ph] = _counts.get(_ph, 0) + 1
        if not _counts:
            # **兜底：TTL 过滤后没剩任何上报时，改用不过期的汇总**
            # （用户 12-21）：机器人只在界面变化时上报，长时间停留同一界面
            # 会让所有上报都超过 max_age → 调查员永远等不到共识 → 卡死。
            # 这里退回"不过期"的汇总：只要还有上报就产出阶段，
            # 真正换界面时机器人会覆盖写上报，不会误用旧状态。
            try:
                for _rid, _rep in (_reports or {}).items():
                    if _exec and _rid not in _exec:
                        continue
                    _ph2 = self._screen_to_phase(_rep.get("screen", ""))
                    if _ph2:
                        _counts[_ph2] = _counts.get(_ph2, 0) + 1
            except Exception:
                pass
        if not _counts:
            return ""
        _order = {"settle": 0, "prepare": 1, "playing": 2}
        return sorted(_counts.items(),
                      key=lambda kv: (-kv[1], _order.get(kv[0], 9)))[0][0]

    def _publish_phase_from_screen(self, screen: str) -> None:
        """本机判定出界面后，把对应的全局状态广播给其他机器人。

        **谁先判定谁广播**：用户要求"当其中一个机器人检测到一种状态，
        那么其他机器人也必是该状态"。这样其他机器人不用重复全屏判定。

        **指定调查员时**（用户 12-01）：改为**上报给调查员**，
        由调查员汇总各机器人上报后广播（调查员没有自己的设备，
        只能靠上报获得全场视野）。
        """
        phase = self._screen_to_phase(screen)
        if not phase:
            return
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return

        # **有调查员** → 上报，由调查员汇总广播
        try:
            _ck = sch.checker_only() if hasattr(sch, "checker_only") else ""
        except Exception:
            _ck = ""
        if _ck:
            try:
                sch.report_screen(self.robot.id, screen)
            except Exception:
                pass
            # 调查员自己也要广播（它可能就是判定者）
            if _ck == getattr(self.robot, "id", ""):
                _ph = self._consensus_phase_from_reports()
                if _ph:
                    try:
                        sch.publish_global_phase(_ph, self.robot.id)
                    except Exception:
                        pass
            return
        # **状态修正**：重开局的 CONTINUE 阶段里，
        # 「准备界面（无准备按钮）」不是 PREPARE，而是 SETTLE 状态下
        # 「已点过继续游戏」的表现（用户 12:42 三态定义）。
        # 若广播成 PREPARE，会把全场带偏到准备流程（实测 13:19 日志）。
        try:
            if (screen == self.SCREEN_WAITING
                    and sch.is_restart_mode()
                    and sch.restart_phase() in ("", "continue")):
                phase = sch.PHASE_SETTLE
        except Exception:
            pass
        try:
            changed = sch.publish_global_phase(
                phase, getattr(self.robot, "id", ""))
            if changed:
                self._emit_log(
                    "INFO", "全局状态广播：%s（由本机判定）"
                    % sch.PHASE_NAMES.get(phase, phase))
        except Exception as e:
            logger.debug("[全局状态] 广播失败：%s", e)

    def _global_phase(self):
        """读取其他机器人广播的全局状态，返回 phase 或 None。"""
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return None
        try:
            return sch.get_global_phase()
        except Exception:
            return None

    def _scan_all_devices(self) -> list:
        """检查**所有**已连接设备的画面，汇总各自的界面与可点按钮。

        结算/准备是多机器人协同流程，只看本机会误判：
        实测 09:22 机器人2 显示「准备界面（无准备按钮）」，
        说明它已准备好在等别人 —— 但真正卡住的是**别的设备**上
        弹出的「邀请/同意」没人点。

        Returns: [{"index", "serial", "screen", "screen_name", "buttons"}, ...]
            buttons 是在该设备上检测到的可点按钮名集合
        """
        # Poco 模式：只扫描本机（Poco 连接只指向本机 serial），
        # 其他设备在 Poco 模式下无法单独取控件树。
        if self._use_poco and self.poco_game is not None:
            out = []
            em = self.emulator_manager
            try:
                idx = self._primary_emulator_index()
                inst = em.instances.get(idx) if em else None
                if inst is None:
                    return out
                # **方案A**：dump 一次，界面识别与操作检测共用
                _root = self.poco_game._dump()
                screen = self.poco_game.detect_screen(_root)
                buttons = set()
                try:
                    act = self.poco_game.detect_action(_root)
                    if act == "hu":
                        buttons.add("胡")
                    elif act == "gang":
                        buttons.add("杠")
                    elif act == "pong":
                        buttons.add("碰")
                    elif act == "chi":
                        buttons.add("吃")
                except Exception:
                    pass
                if screen == self.SCREEN_SETTLE_CONTINUE:
                    buttons.add("继续游戏")
                elif screen == self.SCREEN_SETTLE_JS:
                    buttons.add("结算")
                elif screen == self.SCREEN_BIGSETTLE_INVITE:
                    buttons.add("同意")
                elif screen == self.SCREEN_BIGSETTLE_NOINVITE:
                    buttons.add("再来一局")
                elif screen == self.SCREEN_READY:
                    buttons.add("准备")
                out.append({
                    "index": idx, "serial": getattr(inst, "serial", None),
                    "screen": screen,
                    "screen_name": self.SCREEN_NAMES.get(screen, screen),
                    "buttons": buttons,
                })
                return out
            except Exception as e:
                logger.debug("Poco 全设备扫描失败：%s", e)
                return out

        out = []
        em = self.emulator_manager
        if em is None:
            return out
        try:
            indexes = sorted(em.instances.keys())
        except Exception:
            return out
        ss = getattr(self, "screenshot_service", None)
        if ss is None:
            return out

        n_ok = 0
        for idx in indexes:
            try:
                inst = em.instances.get(idx)
                if inst is None or not getattr(inst, "connected", False):
                    continue
                serial = getattr(inst, "serial", None)
                if not serial:
                    continue
                # 切换区域上下文（真机/模拟器用不同的区域文件）
                try:
                    from robot.region_store import set_context_serial
                    set_context_serial(serial)
                except Exception:
                    pass
                shot = ss.take_screenshot(serial)
                if not shot:
                    continue
                screen = self.detect_current_screen(shot)
                buttons = self._detect_buttons_in_shot(shot)
                # owner：该设备属于哪个机器人（用于精确通知）
                owner = None
                try:
                    owner = self.scheduler.get_owner(idx)
                except Exception:
                    owner = None
                out.append({
                    "index": idx,
                    "serial": serial,
                    "screen": screen,
                    "screen_name": self.SCREEN_NAMES.get(screen, screen),
                    "buttons": buttons,
                    "shot": shot,
                    "owner": owner,
                })
                n_ok += 1
            except Exception as e:
                logger.debug("[全设备检查] 设备 %s 异常：%s", idx, e)
        logger.info("[全设备检查] 完成，检查 %d 台，成功 %d 台", len(indexes), n_ok)
        return out

    def _detect_buttons_in_shot(self, shot) -> set:
        """在一张截图上检测可点按钮（碰/杠/胡/结算/再来一局/同意/准备/继续游戏）。"""
        found = set()
        try:
            rec = self._ensure_recognizer()
            if rec is None:
                return found
            checks = (
                ("hu", "胡"), ("gang", "杠"), ("pong", "碰"), ("chi", "吃"),
                ("jiesuan", "结算"), ("zailiayiju", "再来一局"),
                ("tongyi", "同意"), ("zhunbei", "准备"),
                ("jixuyouxi", "继续游戏"),
            )
            for name, label in checks:
                try:
                    if rec.match_other_template(shot, name, threshold=0.7):
                        found.add(label)
                except Exception:
                    continue
        except Exception as e:
            logger.debug("[全设备检查] 按钮检测异常：%s", e)
        return found

    def _handle_waiting_via_all_devices(self) -> None:
        """检查所有设备，处理"别人在等本机"的按钮（邀请/同意等）。

        实测 09:22 / 09:36 的死循环根因：
            本机兜底判定为「准备界面（无准备按钮）」→ 认为"无需操作"，
            但实际是**别的设备**上弹着「邀请/同意」没人点。
            单机视角永远看不到它 → 无限空转。
        """
        try:
            devices = self._scan_all_devices()
        except Exception as e:
            logger.debug("[全设备检查] 异常：%s", e)
            return
        if not devices:
            self._emit_log("INFO", "兜底：没有可检查的已连接设备")
            return

        # 汇总展示，便于排查
        summary = "；".join(
            "[%s]%s%s" % (d["index"], d["screen_name"],
                            ("(" + "、".join(sorted(d["buttons"])) + ")")
                            if d["buttons"] else "")
            for d in devices)
        self._emit_log("INFO", "全设备检查：%s" % summary)

        # ① 「同意」优先：别人弹了邀请，等本机响应
        for d in devices:
            if "同意" in d["buttons"]:
                self._emit_log("INFO", "全设备检查：设备 %s 有「同意」按钮" % d["index"])
                self._click_button_on_device(d, "tongyi", "同意")
                return

        # ② 「再来一局」/「结算」：本机该点的
        for d in devices:
            for tpl, label in (("zailiayiju", "再来一局"), ("jiesuan", "结算")):
                if label in d["buttons"]:
                    self._emit_log("INFO", "全设备检查：设备 %s 有「%s」按钮"
                                   % (d["index"], label))
                    self._click_button_on_device(d, tpl, label)
                    return

        # ③ 「继续游戏」
        for d in devices:
            if "继续游戏" in d["buttons"]:
                self._emit_log("INFO", "全设备检查：设备 %s 有「继续游戏」按钮" % d["index"])
                self._click_button_on_device(d, "jixuyouxi", "继续游戏")
                return

        # ④ 都没有可点按钮 → **广播全局状态**，让其他机器人不用再各自全屏判定。
        #
        # 用户要求（12:42）：全局状态只有 3 种，一个机器人判出后其他必然相同，
        # 差别只在"状态下的具体界面"。所以这里把状态广播出去，
        # 其他机器人收到后只需在自己画面上确认有无按钮即可。
        phase = self._consensus_phase(devices)
        if phase:
            sch = getattr(self, "scheduler", None)
            if sch is not None:
                try:
                    changed = sch.publish_global_phase(
                        phase, getattr(self.robot, "id", ""))
                    if changed:
                        self._emit_log(
                            "INFO", "全域状态广播：%s（本机为检查员）"
                            % sch.PHASE_NAMES.get(phase, phase))
                except Exception as e:
                    logger.debug("[全局状态] 广播失败：%s", e)
            self._emit_log(
                "INFO", "全设备检查：%d 台设备均无可点按钮，"
                        "全局状态=%s（各机按此状态自行确认界面）"
                        % (len(devices),
                           (sch.PHASE_NAMES.get(phase, phase)
                            if sch is not None else phase)))
        else:
            self._emit_log(
                "INFO", "全设备检查：所有设备均无可点按钮（都在等待其他玩家）")

    def _consensus_phase(self, devices) -> str:
        """从多设备扫描结果推导**全场共识**的全局状态。

        规则（用户 12:42 定义）：
            一个机器人判出某状态，其他必然同状态。
            所以取"多数派"，平票时按优先级 settle > prepare > playing
            （结算阶段更具体，错判代价更低）。
        """
        counts = {}
        for d in devices:
            ph = self._screen_to_phase(d.get("screen", ""))
            if ph:
                counts[ph] = counts.get(ph, 0) + 1
        if not counts:
            return ""
        order = {"settle": 0, "prepare": 1, "playing": 2}
        return sorted(counts.items(),
                      key=lambda kv: (-kv[1], order.get(kv[0], 9)))[0][0]

    def _distribute_by_device_state(self) -> None:
        """扫描全部设备，按状态**精确分发**：
            · 已准备界面 → 标记该机器人完成（准备状态 = N/M）
            · 有按钮      → 只通知这台设备对应的机器人去点

        用户需求（16:12）："检查员通知需要完成操作的机器人，而不是全部问询"。

        不做全设备扫描时静默跳过（不打扰正常流程）。
        """
        try:
            devices = self._scan_all_devices()
        except Exception as e:
            logger.debug("[精确分发] 全设备扫描异常：%s", e)
            return
        if not devices:
            return
        try:
            # 全部用 .get()，缺字段不能崩（之前用 d["screen_name"] 直接下标，
            # 缺字段会 KeyError → 被外层 except 吞掉 → 整个分发静默失效）
            parts = []
            for d in devices:
                try:
                    _bt = sorted(d.get("buttons") or [])
                    parts.append("[%s]%s%s"
                                 % (d.get("index", "?"),
                                    d.get("screen_name") or d.get("screen", "?"),
                                    ("(" + "、".join(_bt) + ")") if _bt else ""))
                except Exception:
                    continue
            if parts:
                self._emit_log("INFO", "检查员全设备扫描：%s" % "；".join(parts))

            try:
                dist = self._notify_needed_robots(devices)
            except Exception as e:
                logger.debug("[精确分发] 分类失败：%s", e)
                return
            done_list = dist.get("done") or []
            need_list = dist.get("need") or []
            sch = getattr(self, "scheduler", None)
            if sch is None:
                return
            # ① 已准备的 → 直接标记完成
            marked = []
            for owner, _d in done_list:
                try:
                    sch.mark_ready(owner)
                    marked.append(owner)
                except Exception as e:
                    logger.debug("[精确分发] 标记 %s 完成失败：%s", owner, e)
            if marked:
                try:
                    self._emit_log(
                        "INFO", "准备状态：已准备 %d/%d（%s 已完成，无需操作）"
                        % (sch.ready_count(), sch.ready_total(),
                           "、".join(marked)))
                except Exception:
                    pass
            # ② 需要操作的 → 只通知它们
            if need_list:
                try:
                    names = "、".join("%s(%s)" % (o, lb) for o, lb, _ in need_list)
                    self._emit_log(
                        "INFO", "检查员：只通知 %d 个机器人完成操作：%s"
                        % (len(need_list), names))
                except Exception:
                    pass
                for owner, label, d in need_list:
                    try:
                        self._notify_robot_to_operate(owner, label, d)
                    except Exception as e:
                        logger.debug("[精确分发] 通知 %s 失败：%s", owner, e)
        except Exception as e:
            logger.warning("[精确分发] 异常：%s", e)

    def _notify_robot_to_operate(self, owner: str, label: str,
                                 device) -> None:
        """通知指定机器人去点自己的按钮。

        通知内容通过 scheduler 的 per-robot 待办队列传递，
        目标机器人下一轮取走并执行。

        用户需求（16:56）：通知要**明确**——
            "机器人收到检查员通知，当前为小局结算界面，需要点击继续游戏"
        所以带上上下文说明，而不是只说"点某个按钮"。
        """
        sch = getattr(self, "scheduler", None)
        if sch is None or not hasattr(sch, "push_robot_task"):
            return
        try:
            _ctx = ""
            _screen = (device or {}).get("screen_name") or ""
            if label == "继续游戏":
                _ctx = ("当前为%s，需要点击「继续游戏」"
                        % (_screen or "小局结算界面"))
            elif label == "准备":
                _ctx = ("当前为%s，需要点击「准备」"
                        % (_screen or "准备界面"))
            else:
                _ctx = ("当前为%s，需要点击「%s」"
                        % (_screen or "当前界面", label))
            sch.push_robot_task(owner, label, (device or {}).get("index"), _ctx)
            self._emit_log("INFO", "已通知机器人 %s：%s" % (owner, _ctx))
        except Exception as e:
            logger.debug("[精确分发] 通知 %s 失败：%s", owner, e)

    def _notify_needed_robots(self, devices) -> dict:
        """按设备状态**精确通知**需要操作的机器人。

        用户需求（16:12）：
            "检查到3个已准备，1个在小局结算，那么准备状态应该是3/4，
             直接通知未准备那个机器人点击继续游戏/准备，而不是再重新检查。
             检查员通知需要完成操作的机器人，而不是全部问询"

        分类：
            · 界面是「已准备 / 等待其他玩家」 → 该机器人**已完成**
              → 直接记账完成，不再找按钮
            · 有「继续游戏」/「准备」按钮 → 该机器人**需要操作**
              → 通知它去点自己的按钮

        Returns: {"done": [robot_id...], "need": [(robot_id, label)...], "unknown": [...]}
        """
        result = {"done": [], "need": [], "unknown": []}
        for d in devices or []:
            owner = d.get("owner")
            screen = d.get("screen", "")
            buttons = d.get("buttons", set()) or set()
            if not owner:
                # 找不到归属设备 → 交给 owner 的机器人自己判断
                result["unknown"].append(d)
                continue
            if "继续游戏" in buttons:
                result["need"].append((owner, "继续游戏", d))
            elif "准备" in buttons:
                result["need"].append((owner, "准备", d))
            elif screen in (self.SCREEN_READY_DONE, self.SCREEN_WAITING):
                # 已准备 / 等待其他玩家 → 本机这一步已完成
                result["done"].append((owner, d))
            else:
                result["unknown"].append(d)
        return result

    def _apply_ready_distribution(self, devices) -> None:
        """把「已准备」的机器人直接标记为完成，通知需要的机器人操作。

        用户需求（16:12）：准备状态应该直接是 3/4 这种准确值，
        而不是让全体再重新检查一遍。
        """
        dist = self._notify_needed_robots(devices)
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return
        done_list = dist.get("done") or []
        need_list = dist.get("need") or []

        # ① 已完成的 → 直接记账
        for owner, d in done_list:
            try:
                sch.mark_ready(owner)
                if hasattr(sch, "mark_continue_done"):
                    # 已准备界面说明「继续游戏」这一步已经过了
                    pass
            except Exception as e:
                logger.debug("[准备分发] 标记 %s 完成失败：%s", owner, e)
        if done_list:
            self._emit_log(
                "INFO", "检查员：%d 个机器人已准备（%s），无需再操作"
                % (len(done_list), "、".join(o for o, _ in done_list)))

        # ② 需要操作的 → 通知它们
        if need_list:
            names = "、".join("%s(%s)" % (o, lb) for o, lb, _ in need_list)
            self._emit_log("INFO", "检查员：通知 %d 个机器人完成操作：%s"
                           % (len(need_list), names))

    # Poco 模式：模板名 → 界面按钮中文名（_click_button_on_device 用）
    _TEMPLATE_BTN = {
        "jixuyouxi": "继续游戏", "tongyi": "同意",
        "zhunbei": "准备", "zailiayiju": "再来一局",
        "jiesuan": "结算", "yizhunbei": "已准备",
    }

    def _click_button_on_device(self, device, template_name: str,
                                label: str) -> bool:
        """在指定设备上点击某个按钮。

        注意：点击要落到**那台设备**上，所以走 em.click(index, ...)，
        而不是当前机器人自己的设备。
        """
        # Poco 模式：用 Poco 控件定位/点击按钮（替代模板匹配）
        if self._use_poco and self.poco_game is not None:
            try:
                em = self.emulator_manager
                if em is None:
                    return False
                idx = device.get("index")
                inst = em.instances.get(idx)
                if inst is None or not getattr(inst, "connected", False):
                    return False
                name = self._TEMPLATE_BTN.get(template_name, label)
                center = self.poco_game.button_center(name)
                if center is None:
                    return False
                x, y = center
                sw = int(getattr(self.poco_game, "_screen_w", 0) or 0)
                sh = int(getattr(self.poco_game, "_screen_h", 0) or 0)
                dev_w, dev_h = 0, 0
                try:
                    dev_w, dev_h = em.get_screen_size(idx)
                except Exception:
                    pass
                dx, dy = x, y
                if sw > 0 and dev_w > 0 and (dev_w != sw or dev_h != sh):
                    il = int(getattr(inst, "app_inset_left", 0) or 0)
                    it = int(getattr(inst, "app_inset_top", 0) or 0)
                    dx = int(round(x * (dev_w - il) / float(sw))) + il
                    dy = int(round(y * (dev_h - it) / float(sh))) + it
                display_id = 0
                try:
                    display_id = em.get_display_id(idx)
                except Exception:
                    display_id = 0
                em.click(idx, dx, dy, display_id, False,
                         screen_w=dev_w or sw, screen_h=dev_h or sh)
                self._emit_log("INFO", "Poco 点击「%s」at (%d,%d)"
                               % (label, dx, dy))
                try:
                    sch = self.scheduler
                    owner = None
                    try:
                        owner = sch.get_owner(idx)
                    except Exception:
                        owner = None
                    rid = owner or self.robot.id
                    if owner and owner != self.robot.id:
                        self._emit_log(
                            "INFO", "设备 %s 属于机器人 %s，代为点击「%s」"
                            % (idx, owner, label))
                    if template_name == "tongyi":
                        sch.mark_agree_done(rid)
                    elif template_name == "zailiayiju":
                        sch.mark_again_done(rid)
                    elif template_name == "jiesuan":
                        sch.mark_settle_done(rid)
                except Exception:
                    pass
                return True
            except Exception as e:
                logger.debug("[Poco] 点击 %s 失败：%s", label, e)
                return False

        try:
            em = self.emulator_manager
            if em is None:
                return False
            idx = device.get("index")
            inst = em.instances.get(idx)
            if inst is None or not getattr(inst, "connected", False):
                return False
            shot = device.get("shot")
            if not shot:
                return False
            rec = self._ensure_recognizer()
            if rec is None:
                return False
            m = rec.match_other_template(shot, template_name, threshold=0.7)
            if not m:
                return False
            x, y = int(m.get("x", 0)), int(m.get("y", 0))
            # 换算到设备坐标（截图尺寸 → 设备物理分辨率）
            dx, dy = x, y
            try:
                import cv2
                img = cv2.imread(shot)
                sw, sh = (img.shape[1], img.shape[0]) if img is not None else (0, 0)
            except Exception:
                sw, sh = 0, 0
            dev_w, dev_h = 0, 0
            try:
                dev_w, dev_h = em.get_screen_size(idx)
            except Exception:
                pass
            if sw > 0 and dev_w > 0 and (dev_w != sw or dev_h != sh):
                il = int(getattr(inst, "app_inset_left", 0) or 0)
                it = int(getattr(inst, "app_inset_top", 0) or 0)
                dx = int(round(x * (dev_w - il) / float(sw))) + il
                dy = int(round(y * (dev_h - it) / float(sh))) + it
            display_id = None
            try:
                display_id = em.get_display_id(idx)
            except Exception:
                display_id = 0
            em.click(idx, dx, dy, display_id, False,
                     screen_w=dev_w or sw, screen_h=dev_h or sh)
            self._emit_log("INFO", "已在设备 %s 点击「%s」at (%d,%d)"
                           % (idx, label, dx, dy))
            # 推进状态机
            #
            # **必须记到"那台设备所属的机器人"名下**，不是本机：
            # 在别人的设备上点「同意」，如果记成本机同意了，
            # 状态机会以为本机已完成、而那台设备还没同意 → 判定错乱。
            try:
                sch = self.scheduler
                owner = None
                try:
                    owner = sch.get_owner(idx)
                except Exception:
                    owner = None
                rid = owner or self.robot.id
                if owner and owner != self.robot.id:
                    self._emit_log(
                        "INFO", "设备 %s 属于机器人 %s，代为点击「%s」"
                        % (idx, owner, label))
                if template_name == "tongyi":
                    sch.mark_agree_done(rid)
                elif template_name == "zailiayiju":
                    sch.mark_again_done(rid)
                elif template_name == "jiesuan":
                    sch.mark_settle_done(rid)
            except Exception:
                pass
            return True
        except Exception as e:
            logger.debug("[全设备检查] 点击 %s 失败：%s", label, e)
            return False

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

    def _log_detected_screen(self, screen: str) -> None:
        """把检测结果输出到日志（带中文名）。"""
        name = self.SCREEN_NAMES.get(screen, screen)
        # **降为 debug**（用户 12-24）：启动时每台都打一行「启动检测：
        #   当前界面 = 游戏中（有一方请出牌）」，而调查员随后会统一打印
        #   「调查员启动判定：全局阶段=playing（robot_1=…；robot_2=…）」，
        #   单台的这两行纯属噪声。
        logger.debug("启动检测：当前界面 = %s", name)

    def _step_startup_detect(self) -> Optional[Decision]:
        """启动后首次执行：截图、检测当前界面，并按界面类型做对应动作。

        之前只记录不操作，导致「准备界面（有准备按钮）」也要等
        5 次「未检测到请出牌」失败、再走多界面检查到第 3 阶段才点准备。
        现在检测完直接按类型处理，省掉十几秒空转。
        """
        # **Poco 模式不依赖截图帧**（用户 11-12）：Poco 用控件树判断界面，
        # `_has_frame()` 依赖 scrcpy 截图；Poco 模式下若恒为 False，
        # 启动检测会直接 return，机器人从此不参与任何流程。
        _poco_ok = bool(self._use_poco and self.poco_game is not None)
        if not _poco_ok:
            self._grab_snapshot(light=True)
            if not self._has_frame():
                self._emit_log_throttled(
                    "WARN", "启动检测：拿不到画面（模拟器未连接？）",
                    key="startup_no_frame", interval=10.0)
                return None
        shot = ""
        getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
        if callable(getter):
            shot = getter() or ""
        screen = self.detect_current_screen(shot)
        self._log_detected_screen(screen)
        self._startup_screen = screen
        self._startup_detected = True

        # **上报本机界面状态给调查员**（用户 12-03 启动检测调整）：
        #   绑定设备的机器人把自身界面状态告诉调查员，
        #   由调查员统一判定后通知对应机器人执行。
        #   机器人只负责决策和点击，阶段由调查员确定。
        #   本机不再自行判断界面类型并直接执行动作。
        try:
            if self.scheduler is not None:
                self.scheduler.report_screen(self.robot.id, screen)
        except Exception as ex:
            logger.debug("[界面检测] 上报调查员失败：%s", ex)
        # **降为 debug**（用户 12-24）：启动时每台都打一行「已上报启动界面
        #   状态…给调查员」，汇总由调查员统一打印，单台重复没有信息量。
        logger.debug("已上报启动界面状态（%s）给调查员，等待统一判定",
                     self.SCREEN_NAMES.get(screen, screen))
        return None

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

    def _resolve_zimo(self, buttons, W: int, H: int) -> None:
        """把「自摸」按钮认成「胡」。

        「自摸」是金色大按钮（带感叹号），颜色上和「碰/杠」完全一样，
        颜色检测只会按 x 顺序把它叫成 pong/gang。若不纠正：
          - 最好情况：点了它（位置对了能胡），但日志显示"单击「碰」"
          - 最坏情况：被当成杠/碰**记进副露**，之后手牌数全错
        稳定判据：它总是**紧贴在「过」的左边**、且与「过」同一水平线。
        """
        guo = buttons.get("guo")
        if not guo:
            return
        gx, gy = guo
        tol_y = max(30.0, H * 0.06)
        max_dx = max(150.0, W * 0.2)
        for key in ("gang", "pong"):
            pos = buttons.get(key)
            if not pos:
                continue
            cx, cy = pos
            if abs(cy - gy) <= tol_y and 0 < (gx - cx) <= max_dx:
                buttons.pop(key, None)
                buttons["hu"] = (cx, cy)
                self._emit_log(
                    "INFO", "识别到「自摸」按钮（金色，紧贴「过」左侧）→ 按胡牌处理")

    # ------------------------------------------------------------------
    # 报听（荣昌麻将系列专属）
    # ------------------------------------------------------------------

    def _need_baoting(self) -> bool:
        """当前项目是否启用报听流程（荣昌麻将系列专属）。

        **项目隔离（步骤 4b，用户 12-01）**：优先走 handler.rule_flag
        —— 只由荣昌系（荣昌麻将 / 荣昌幺鸡变）返回 True。
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "rule_flag"):
                _r = _h.rule_flag(_HCtx(self), "baoting")
                if _r is not None:
                    return bool(_r)
        except Exception as _e:
            logger.debug("[项目隔离] rule_flag(baoting) 回落：%s", _e)
        try:
            rules = self._effective_rules() or {}
            if rules.get("baoting"):
                return True
            # 兼容：也允许写在 strategy 里
            strat = getattr(self.kb, "strategy", {}) or {}
            return bool(strat.get("baoting"))
        except Exception:
            return False

    def _try_baoting(self) -> bool:
        """检查操作区有无「报听(报叫)」按钮，有则点击。

        Returns: True 表示已点击（或已处于报听状态）。
        """
        if not self._need_baoting():
            return False
        if getattr(self, "_baoting", False):
            return True                 # 已报听，无需重复
        # **诊断**（用户 12-16）：报听阶段卡死时看不出断在哪一步。
        # 实测两台停在「等待玩家报听中 / 报叫」界面却零条报听日志。
        try:
            _probe = None
            if self._use_poco and self.poco_game is not None:
                _probe = self.poco_game.button_center("baojiao")
            self._emit_log_throttled(
                "INFO",
                "报听检查：need=True baoting_flag=False 报叫按钮=%s"
                % (_probe,),
                key="baoting_probe", interval=8.0)
        except Exception:
            pass
        # **项目隔离（步骤 4c，用户 01-01）**：优先走 handler.try_baoting
        # （荣昌系两个项目各自实现，用户 12-02 方案A 已内联）
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "try_baoting"):
                _r = _h.try_baoting(_HCtx(self))
                try:
                    self._emit_log_throttled(
                        "INFO", "报听检查：handler.try_baoting 返回 %r" % (_r,),
                        key="baoting_handler_ret", interval=8.0)
                except Exception:
                    pass
                if _r is not None:
                    return bool(_r)
        except Exception as _e:
            logger.debug("[项目隔离] try_baoting 回落：%s", _e)
        try:
            # 阈值收紧到 0.80：报听按钮与「胡」位置极近（实测报听命中 (1303,553)、
            # 胡命中 (1305,547)，几乎同一点），0.7 阈值下容易把「胡」误判成报听，
            # 误点后会把本该胡的牌报听掉。
            hit = self._find_other_button("baojiao", threshold=0.80)
            if not hit:
                return False
            bx, by, bconf = hit
            # 位置互斥校验：若同一位置也能匹配到「胡」「碰」「杠」，
            # 说明是这些按钮被误认成报听，宁可不点。
            for other, label in (("hu", "胡"), ("peng", "碰"), ("gang", "杠")):
                try:
                    om = self._find_other_button(other, threshold=0.75)
                except Exception:
                    om = None
                if not om:
                    continue
                ox, oy, oconf = om
                if abs(ox - bx) <= 40 and abs(oy - by) <= 40:
                    self._emit_log_throttled(
                        "WARN",
                        "报听候选 (%.2f) 与「%s」(%.2f) 位置重合，判为误判，跳过"
                        % (bconf, label, oconf),
                        key="baoting_conflict", interval=10.0)
                    return False
            if self._click_other_button("baojiao", "报听",
                                        threshold=0.80):
                self._baoting = True
                self._baoting_done = True
                self._reset_fail("baoting")
                self._emit_log(
                    "INFO",
                    "已点击「报听」按钮 → 本小局进入报听状态：只检查杠/胡，不再主动出牌")
                # **设置麻将默认问询顺序**（用户 12-01）：报叫检查后
                self._mj_setup_play_order("报叫后")
                return True
        except Exception as ex:
            logger.debug("[报听] 点击异常：%s", ex)
        return False

    def _step_baoting(self) -> Optional[Decision]:
        """报听状态下的回合处理（荣昌麻将系列）。

        **已迁移**（步骤 4e/6）：完整实现在
        各项目文件内的 `step_baoting`（用户 12-02 方案A：已内联）。
        未注册 handler → None（由调用方现有分支处理）。
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "step_baoting"):
                return _h.step_baoting(_HCtx(self))
        except Exception as _e:
            logger.warning("[报听] handler 异常：%s", _e, exc_info=True)
        return None

    def _reset_baoting(self, reason: str = "") -> None:
        """重置报听状态（本小局结束／有人胡牌）。

        报听是"本小局内有效"的状态，对局结束必须清掉，
        否则下一小局会误以为还在报听，导致整局不出牌。
        同时清掉所有其他机器人的报听标记（有人胡牌，全场本局结束）。
        """
        try:
            if getattr(self, "_baoting", False) or getattr(self, "_baoting_done", False):
                self._emit_log("INFO", "报听状态已重置（%s）" % (reason or "本小局结束"))
        except Exception:
            pass
        self._baoting = False
        self._baoting_done = False
        # **本局是否出现过报听按钮**也要清（用户 12-21）：新小局重新判定，
        # 否则上一局的"有报听"会带到本局，上报成 (1,1) 却其实没有报听。
        self._baoting_btn_seen = False
        try:
            for rob in self.scheduler.list_robots():
                loop = getattr(rob, "_loop", None)
                if loop is not None and loop is not self:
                    loop._baoting = False
                    loop._baoting_done = False
                    loop._baoting_btn_seen = False
        except Exception:
            pass

    def _baoting_skip_discard(self) -> bool:
        """报听状态下，是否应跳过主动出牌。

        报听（报叫）后游戏会自动出牌，机器人只需检查杠/胡，
        不能再去双击手牌（否则会打乱游戏自动出牌的节奏）。
        """
        return bool(getattr(self, "_baoting", False)) and self._need_baoting()

    def _action_rect(self, W: int, H: int):
        """操作识别区域：始终只扫「识别区」（caozuoqu）。

        用户要求（2026-11-03 修订）：只做识别区识别，不再有全屏兜底。
        全屏会把牌桌背景、手牌、飘字都纳入匹配范围，误判率明显更高
        （实测开局动画的牌面高光被全屏匹配当成「杠」）。
        """
        if getattr(self, "_action_scan_fullscreen", False):
            return None
        try:
            from robot.region_store import RegionStore
            rect = RegionStore().get_rect("caozuoqu")
            if rect:
                return (int(rect[0] * W), int(rect[1] * H),
                        int(rect[2] * W), int(rect[3] * H))
        except Exception:
            pass
        return None

    def _try_action_button_with_retry(self, root: Optional[dict] = None) -> bool:
        """操作识别（用户 2026-11-03 修订：开局首次双击确认）。

        root（用户 12-07）：探测阶段复用的控件树。第一次采样用传入 root 省
        一次 dump；sleep 后的第二次采样传 root=None 重新 dump，保证两次
        采样真正独立（防动画期假阳性）。

        规则：
          · **只在开局后的首次操作检查**做两次识别，且两次都只扫识别区
          · 第一次识别失败 → **直接进入下一流程**（不试第二次）
          · 第一次成功 → 再做第二次识别，**两次都成功才算通过**并点击
          · 其他时候按原逻辑（单次识别，不重试）

        为什么只在开局首次做双击确认：
          开局刚发完牌，画面还在播放动画/重排，动画里的牌面高光、飘字
          会被颜色检测当成金色圆形按钮，导致「没有碰却点了碰」。
          两次独立采样要求名称一致 + 位置接近（60px 内），
          动画残影在两次采样中通常对不上，可有效剔除。
          正常对局画面静止，单次识别足够，没必要多花时间。
        """
        if not getattr(self, "_first_action_check", False):
            # 非开局首次：保持昨天的单次逻辑
            self._action_scan_fullscreen = False
            try:
                return self._try_action_button(root=root)
            finally:
                self._action_scan_fullscreen = False

        # 开局首次：**双击确认**
        #
        # 用户要求（2026-11-03）：两次识别都成功才算通过；
        # 第一次失败就直接进入下一流程（不再试第二次）。
        #
        # 语义是"两次独立采样都看到同一个按钮"→ 可信；
        # 这是针对开局动画误判的防抖：动画里牌面高光/飘字可能被认成
        # 金色按钮，但它在两次采样中位置/名称往往不一致，两次比对即可剔除。
        self._first_action_check = False      # 只生效一次
        self._action_scan_fullscreen = False
        try:
            # ① 第一次识别（只探测，不点击）
            _p1 = self._try_action_button(probe_only=True, root=root)
        except Exception as e:
            logger.debug("[操作识别] 开局首次第 1 次异常：%s", e)
            _p1 = False

        if not _p1:
            # 第一次就没看到按钮 → **直接进入下一流程**（用户要求不重试）。
            # 这里不请检查员：没按钮是正常情况（还没轮到自己、无操作可做）。
            self._emit_log(
                "INFO", "开局首次操作检查：第 1 次未识别到按钮，直接进入下一流程")
            return False

        _n1 = getattr(self, "_probe_button_name", None)
        _x1, _y1 = getattr(self, "_probe_button_pos", (0, 0))

        # ② 第一次成功 → 等 1 秒再独立采样第二次，比对是否为同一个按钮
        #
        # 间隔 1 秒的原因（用户要求）：开局动画期间画面变化很快，
        # 0.3 秒的间隔两次采样可能落在同一段动画里，"两次一致"就成了
        # 假阳性；间隔 1 秒能跨过动画帧，让两次采样真正独立。
        _gap = float(getattr(self, "first_action_check_gap", 1.0) or 1.0)
        if _gap > 0:
            time.sleep(_gap)
        self._action_scan_fullscreen = False
        try:
            _p2 = self._try_action_button(probe_only=True)
        except Exception as e:
            logger.debug("[操作识别] 开局首次第 2 次异常：%s", e)
            _p2 = False

        _n2 = getattr(self, "_probe_button_name", None)
        _x2, _y2 = getattr(self, "_probe_button_pos", (0, 0))

        # 两次都命中、且是同一个按钮（名称一致 + 位置接近）才算通过
        _same = (_p2 and _n1 is not None and _n2 == _n1
                 and abs(int(_x2) - int(_x1)) <= 60
                 and abs(int(_y2) - int(_y1)) <= 60)
        if not _same:
            self._emit_log(
                "WARN",
                "开局首次操作检查：两次识别不一致（第1次=%s@(%d,%d)，第2次=%s@(%d,%d)），"
                "判为动画误判，不点击"
                % (_n1 or "无", _x1, _y1, _n2 or "无", _x2, _y2))
            # 两次对不上，说明画面还不稳定 → 请检查员确认当前界面
            self._inspector_no_action()
            return False

        self._emit_log(
            "INFO",
            "开局首次操作检查：两次均识别到「%s」@(%d,%d)，确认后点击"
            % (_n1, _x1, _y1))

        # ③ 确认通过 → 真正执行点击（走完整流程，含限流/校验/记账）
        self._action_scan_fullscreen = False
        try:
            return self._try_action_button()
        except Exception as e:
            logger.debug("[操作识别] 开局首次确认后点击异常：%s", e)
            return False

    def _try_action_button(self, probe_only: bool = False,
                           root: Optional[dict] = None) -> bool:
        """检查操作区是否有 碰/杠/胡 按钮，有则单击一次（优先级 胡 > 杠 > 碰）。

        root（用户 12-07）：探测阶段复用的控件树。传入则复用省一次 dump，
        不传则内部自己 _dump()（重试第二次采样、点击前都传 None 保独立性）。

        Args:
            probe_only: True 时只识别、不点击，也不占用限流时间戳。
                        供「开局首次双击确认」使用：两次独立识别都看到
                        同一个按钮才认为真实存在（防开局动画误判）。

        Returns: True 表示检测到按钮（probe_only）或已点击按钮
        """
        # Poco 模式：用 Poco 控件识别/点击操作按钮
        if self._use_poco and self.poco_game is not None:
            try:
                # **方案A**（用户 11-16）：dump 一次，detect_action 和
                # action_button_center 共用 —— 原来各调一次 `_dump()`
                # （每次约 200KB / 0.14~0.97s），纯浪费且拖慢模拟器。
                # **单步 dump 优化**（用户 12-07）：探测阶段传 root 复用，
                # 重试第二次采样/点击前传 None 重新 dump 保独立性。
                _root = root if root is not None else self.poco_game._dump()
                if not _root:
                    return False
                action = self.poco_game.detect_action(_root)
                if action in (None, "discard"):
                    return False
                if probe_only:
                    return True
                center = self.poco_game.action_button_center(action, _root)
                if center is None:
                    return False
                em_index = self._primary_emulator_index()
                if em_index is None:
                    return False
                # 限流：点击后冷却，防止重复点
                now = time.time()
                if now - self._last_gang_pong_ts < self.gang_pong_cooldown:
                    return True
                self._last_gang_pong_ts = now
                # **措辞按用户 12-21 规范**：「检测到操作按钮（碰），点击碰」
                # （放在点击**之前**，避免和后面的"Poco 点击操作按钮"、
                #  以及"记录副露"混在一起读成"又检测到一次碰牌"）
                _lbl = {"hu": "胡", "pong": "碰", "gang": "杠",
                        "chi": "吃"}.get(action, str(action))
                self._emit_log("INFO", "检测到操作按钮（%s），点击%s"
                               % (_lbl, _lbl))
                self._emit_log("INFO", "Poco 点击操作按钮：%s at %s"
                               % (action, center))
                # **记录本次操作按钮**（用户 12-21 日志规范）：
                self._last_action_btn = action
                self._last_action_label = {
                    "hu": "胡", "pong": "碰", "gang": "杠", "chi": "吃",
                }.get(action, action)
                ok = self._click_at(em_index, center[0], center[1],
                                    times=1, device_coord=True)
                if ok and action in ("pong", "gang"):
                    self._record_poco_meld(action)
                    # **碰/杠后仍是本机回合**（用户 12-23）：
                    #   原来只保留轮次、不标记状态 → 下一步仍走
                    #   `_wait_for_check()` 等别人通知，白等 2~3 秒
                    #   才靠死锁自愈醒来（实测 16:09:16 碰 → 16:09:21
                    #   才开始出牌决策）。
                    self._after_meld_turn = True
                    self._keep_turn_after_meld = True
                elif ok and action == "hu":
                    # 胡牌成功：本机已胡，不再参与出牌/碰/杠（血战到底继续，
                    # 非血战本局结束）。否则胡牌后仍会识别手牌（用户反馈）。
                    self._hu_done = True
                    self._baoting = False
                    self._baoting_done = False
                    self._reset_fail()
                    self._emit_log("INFO", "Poco 胡牌成功，本机已胡（不再参与出牌/碰杠）")
                    try:
                        if self.scheduler is not None:
                            # 记录本家已胡（全局），供血战剩余人数判定
                            self.scheduler.mark_hu_done(self.robot.id)
                            # **playing→结算 判定规则①**（用户 12-21）：
                            #   胡牌人数 = 参与对局人数 − 1 → playing 结束。
                            try:
                                self.scheduler.mark_hu(self.robot.id)
                            except Exception:
                                pass
                            # **规则 2（用户 12-23）**：有玩家胡牌 → 先检查对局是否结束
                            #   （胡牌玩家数 ≥ 总人数 − 1）。结束了就**直接进结算流程**、
                            #   上报调查员，**不再通知下家问询**。
                            try:
                                # 只看规则①（胡牌人数）；规则②需要牌堆为 0，
                                # 由调查员统一判定（用户 12-24）
                                if self.scheduler.playing_finished(
                                        deck_zero=False):
                                    self._hu_ended_game = True
                                    self._emit_log(
                                        "INFO",
                                        "胡牌玩家已达 %d 家（对局 %d 家）→ 对局结束，"
                                        "直接进入结算流程，不通知下家问询"
                                        % (len(getattr(self.scheduler,
                                                       "_hu_players", set())),
                                           len(self.scheduler._participants())))
                                    try:
                                        self.scheduler.begin_restart(
                                            self.robot.id, force=True)
                                    except Exception as _e_br:
                                        logger.debug("[结算] begin_restart 异常：%s",
                                                     _e_br)
                                    try:
                                        # 上报调查员：本局已进入结算
                                        self.scheduler.report_screen(
                                            self.robot.id, "settle_jiesuan")
                                    except Exception as _e_rs:
                                        logger.debug("[结算] 上报异常：%s", _e_rs)
                            except Exception as _e_fin:
                                logger.debug("[结算] 对局结束判定异常：%s", _e_fin)
                            # 血战：剩余未胡 >= 2 → 继续对局；
                            # 否则（2人局/非血战，只剩 1 家）本局结束。
                            # Poco 模式此前只设 _hu_done + release_turn，
                            # 没清报听/副露/出牌记录，也没通知其他机器人，
                            # 导致机器人2 仍判定「游戏中（有一方请出牌）」
                            # （用户日志 11-10 22:31）。
                            cb = False
                            try:
                                # **只有血战项目才可能继续对局**（用户 12-01）：
                                # 綦江麻将 blood_battle=False，但
                                # should_continue_blood_battle() 只看
                                # "剩余未胡 >= 2" → 4 人局胡了 1 家还剩 3 家
                                # → 误判 True → 走"血战继续对局"分支 →
                                # 不点番鸡、不进重开局 → 全场卡死。
                                if self._is_blood_battle():
                                    # **项目隔离（步骤 4d）**：优先走 handler
                                    _hb = self._handler_call(
                                        "should_continue_blood_battle", None)
                                    if _hb is not None:
                                        cb = bool(_hb)
                                    else:
                                        cb = self.scheduler.should_continue_blood_battle()
                            except Exception:
                                cb = False
                            if not cb:
                                # **番鸡流程**（綦江麻将，用户 12-01）：
                                #   胡牌 → 点「番鸡」→ 播动画 3 秒 → 进小局结算
                                # 必须在"本局结束/清副露"之前做（动画期间
                                # 画面还是胡牌后的状态）。
                                # 原来只在识图路径有（Poco 路径漏了）。
                                if self._has_fanji_flow():
                                    try:
                                        if self._run_fanji_flow():
                                            self._emit_log(
                                                "INFO",
                                                "番鸡完成（Poco 路径），进入小局结算")
                                    except Exception as ex:
                                        logger.debug("[番鸡] 流程异常：%s", ex)
                                # 本局结束清理（镜像识图模式 L4946-4959）：
                                # 重置报听、清空本家副露与出牌记录，
                                # 清空所有其他机器人副露（本局结束，全员清零）。
                                self._reset_baoting("有人胡牌，本局结束")
                                self._clear_melds("有人胡牌，本局结束")
                                # **退出「对局结束等待态」**（用户 12-24 实测）：
                                #   等待态 = 「清副露后上报界面、静默，等调查员派结算」，
                                #   只适用于**还没进结算流程**的短暂窗口。现在调查员
                                #   马上要 begin_restart 派结算 → 必须退出等待态，
                                #   否则各台继续静默 → 结算流程无人执行
                                #   （实测 14:11:15 机器人2 静默到 14:18:04 才退出）。
                                try:
                                    for rob in self.scheduler.list_robots():
                                        loop = getattr(rob, '_loop', None)
                                        if loop is not None and loop is not self:
                                            loop._clear_melds("有人胡牌，本局结束")
                                            # **各台也退出等待态**（用户 12-24）
                                            loop._settle_waiting = False
                                except Exception:
                                    pass
                                self._settle_waiting = False
                                try:
                                    self.scheduler.clear_discards()
                                except Exception:
                                    pass
                                # 进入重开局流程（停止所有问询，所有人点
                                # 「继续游戏」后重开）——镜像识图 L4992-4996。
                                try:
                                    self.scheduler.begin_restart(self.robot.id)
                                except Exception:
                                    pass
                            self.scheduler.release_turn(self.robot.id, acted=True)
                            # 不广播：playing 定向问询中，广播会唤醒所有台造成混乱
                    except Exception:
                        pass
                    # 诊断（用户 11-11）：胡牌处理结束后打一条，便于区分
                    # 「卡在胡牌处理里」还是「后续 step 已进去但阶段没推进」。
                    self._emit_log("INFO", "胡牌处理完成，等待重开局流程")
                return ok
            except Exception as e:
                logger.debug("Poco 操作按钮失败：%s", e)
                return False

        try:
            shot = ""
            getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
            if callable(getter):
                shot = getter() or ""
            if not shot:
                return False
            import cv2
            img = cv2.imread(shot)
            if img is None:
                return False
            H, W = img.shape[:2]

            matched = {}          # 模板匹配结果（更精确）
            color_hits = {}       # 颜色检测结果（能发现模板里没有的按钮）

            # 0) 用用户提取的按钮模版做精确匹配
            try:
                from robot.suit_classifier import load_button_templates, match_button_templates
                btn_tpls = load_button_templates()
                if btn_tpls:
                    # 在 caozuoqu 区域内匹配
                    _ar = self._action_rect(W, H)
                    if _ar:
                        bx1, by1, bx2, by2 = _ar
                    else:
                        bx1, by1, bx2, by2 = 0, 0, W, H
                    matched = match_button_templates(img, (bx1, by1, bx2, by2),
                                                     btn_tpls, threshold=0.7)
            except Exception:
                matched = {}

            # 0-b **分层判定：others/ 高精度模板为权威，buttons/ 仅作补充**。
            #
            # 实测（16:23，1920x888 截图，画面上只有「碰」和「过」）：
            #   buttons/ 目录：hu 0.616（误）、gang 0.601（误）、pong 0.821、guo 0.898
            #   others/ 目录：peng 0.990（正确）
            #
            # buttons/ 的 hu/gang 模板会把「碰」误命中，
            # 而优先级是「胡 > 杠 > 碰」→ 必然点错（实测点了「胡」）。
            # 根因之一：1.2.29 把多尺度阈值放宽到 0.58，让 0.60~0.62 的
            # 低分误命中通过了。
            #
            # 规则：
            #   ① others/ 命中 → **权威**，同名覆盖 buttons/ 的结果
            #   ② others/ 没命中 → buttons/ 的结果要过更高门槛
            #   ③ 「胡」额外要求 others/hu 命中，或 buttons/hu ≥ 0.9
            #      （误点「胡」= 宣告本家已胡，代价远大于误点「碰」）
            try:
                _others_hit = {}
                for _t in ("hu", "gang", "pong", "chi"):
                    try:
                        _m = rec.match_other_template(shot, _t, threshold=0.7)
                    except Exception:
                        _m = None
                    if _m:
                        _others_hit[_t] = (int(_m["x"]), int(_m["y"]),
                                           float(_m.get("conf", 0.0)))

                # ① others/ 权威覆盖
                for _k, _v in _others_hit.items():
                    matched[_k] = _v

                # ② buttons/ 的补充命中要过门槛（碰/杠/胡 更严）
                _strict = {"hu": 0.90, "gang": 0.82, "pong": 0.82, "chi": 0.82}
                for _k in ("hu", "gang", "pong", "chi"):
                    if _k in _others_hit:
                        continue          # others 已权威判定
                    _v = matched.get(_k)
                    if _v is None:
                        continue
                    if float(_v[2]) < _strict.get(_k, 0.82):
                        logger.info(
                            "[按钮] 丢弃 %s 的低分命中（conf=%.2f < %.2f，"
                            "others/%s 未命中，疑似误判）",
                            _k, float(_v[2]), _strict.get(_k, 0.82), _k)
                        matched.pop(_k, None)
            except Exception as e:
                logger.debug("[按钮] others 模板复核失败：%s", e)

            # 1) 颜色特征检测 —— **必须总是执行**。
            #    以前写成 `if not buttons:`（模板一个都没命中才走颜色），
            #    结果模板里只要有「过」，自摸/胡这种模板里没有的按钮就永远检不出来：
            #    实测 19:31:59 起连续 18 次「单击「过」按钮」，把自摸机会全放掉了。
            try:
                from robot.region_store import RegionStore
                from robot.suit_classifier import find_action_buttons
                st = RegionStore()
                for purpose in ("hu", "gang", "pong", "chi"):
                    for rg in st.find_by_purpose(purpose):
                        rect = rg["rect"]
                        ax1 = int(rect[0] * W); ay1 = int(rect[1] * H)
                        ax2 = int(rect[2] * W); ay2 = int(rect[3] * H)
                        found = find_action_buttons(img, (ax1, ay1, ax2, ay2))
                        for key, (cx, cy, _a) in found.items():
                            color_hits[key] = (cx, cy, _a)
                if not color_hits:
                    # 没有单独的操作按钮区域时，在 caozuoqu 大区域内按颜色自动找
                    # 第 3 次重试改为全屏（用户要求），_action_rect 会返回 None
                    _ar2 = self._action_rect(W, H)
                    rect = None if _ar2 is None else [
                        _ar2[0] / float(W), _ar2[1] / float(H),
                        _ar2[2] / float(W), _ar2[3] / float(H)]
                    if rect:
                        x1 = int(rect[0] * W); y1 = int(rect[1] * H)
                        x2 = int(rect[2] * W); y2 = int(rect[3] * H)
                        found = find_action_buttons(img, (x1, y1, x2, y2))
                        for key, (cx, cy, _a) in found.items():
                            nm = {"hu": "hu", "gang": "gang",
                                  "pong": "pong", "chi": "chi",
                                  "guo": "guo"}.get(key)
                            if nm:
                                color_hits[nm] = (cx, cy, _a)
            except Exception as e:
                logger.debug("按钮颜色检测异常：%s", e)

            # 颜色检测的兜底过滤：发牌/摸牌的过渡动画里，牌面高光和飘字
            # 会被误判成金色按钮（「杠」），实测出现"没有杠按钮却点了杠"。
            # 规则：颜色检测出的按钮若**没有**对应模板命中，要求它足够"像按钮"：
            #   面积不能太小、宽高比接近按钮（横向椭圆/圆角矩形）、
            #   且颜色检测结果里同时出现的按钮数量不宜过多。
            if color_hits and not matched:
                # 用 find_all_buttons 拿到形状信息做更严格的过滤：
                # 真实操作按钮在 1920x888 下约 165x169（接近方形，面积 ~22000）；
                # 发牌动画的牌面高光/飘字则是细长条（如 58x110、106x121），
                # 宽高比明显偏离方形，且面积小一个量级。
                _kept = {}
                try:
                    from robot.suit_classifier import find_all_buttons as _fab
                    from robot.region_store import RegionStore as _RS
                    _ar3 = self._action_rect(W, H)
                    _shape = {}
                    if True:
                        _x1, _y1, _x2, _y2 = (_ar3 if _ar3 else (0, 0, W, H))
                        for _c in _fab(img, (_x1, _y1, _x2, _y2)):
                            _nm = {"hu": "hu", "gang": "gang", "pong": "pong",
                                   "chi": "chi", "guo": "guo"}.get(_c.get("name"))
                            if _nm:
                                _shape[_nm] = _c
                    # 先算本次所有候选里最大的面积，用于"明显偏小"的相对判断
                    _max_area = 0.0
                    for _c in _shape.values():
                        _max_area = max(_max_area, float(_c.get("area", 0)))
                    for k, v in color_hits.items():
                        c = _shape.get(k)
                        if c is None:
                            continue
                        area = float(c.get("area", 0))
                        cw = float(c.get("w", 0) or 0)
                        ch = float(c.get("h", 0) or 0)
                        if area < 3000:
                            logger.debug("[按钮] 丢弃 %s：面积 %.0f 过小", k, area)
                            continue
                        # 相对面积：真实操作按钮彼此尺寸接近（同为 ~160x170）。
                        # 若某候选面积不到最大者的 35%，多半是动画残影/飘字。
                        # 「过」按钮天生比胡/碰小（约 1/3），阈值取 0.20 兼顾；
                        # 发牌动画的残影通常更小（<15%）。
                        if _max_area > 0 and area < _max_area * 0.20:
                            logger.debug("[按钮] 丢弃 %s：面积 %.0f 远小于最大候选 %.0f",
                                         k, area, _max_area)
                            continue
                        if cw > 0 and ch > 0:
                            ratio = cw / ch
                            # 正常按钮接近方形：0.75 ~ 1.6
                            if not (0.75 <= ratio <= 1.6):
                                logger.debug("[按钮] 丢弃 %s：形状 %dx%d 宽高比 %.2f 不像按钮",
                                             k, int(cw), int(ch), ratio)
                                continue
                        _kept[k] = v
                except Exception as _e:
                    logger.debug("[按钮] 形状过滤异常：%s", _e)
                    _kept = dict(color_hits)
                # 单按钮孤证不可信：真实操作按钮出现时通常成组（胡/碰/过 同排），
                # 且尺寸接近。发牌动画常只产生一个孤立色块（如 106x121 的"杠"）。
                # 因此：只剩 1 个候选、且它明显小于同屏最大候选时，判为动画残影。
                if len(_kept) == 1:
                    _only_k = next(iter(_kept))
                    _oc = None
                    for _c in _shape.values():
                        if {"hu": "hu", "gang": "gang", "pong": "pong",
                            "chi": "chi", "guo": "guo"}.get(_c.get("name")) == _only_k:
                            _oc = _c
                            break
                    _oa = float((_oc or {}).get("area", 0))
                    if _max_area > 0 and _oa < _max_area * 0.5:
                        logger.info("[按钮] 丢弃孤立小候选 %s（面积 %.0f，最大 %.0f），"
                                    "判为过渡动画残影", _only_k, _oa, _max_area)
                        _kept = {}

                if len(_kept) != len(color_hits):
                    logger.info("[按钮] 过渡动画误检过滤：%s -> %s",
                                list(color_hits.keys()), list(_kept.keys()) or "空")
                color_hits = _kept

            # 合并：模板命中优先（更精确），颜色检测补全模板缺的按钮
            # **注意**：模板匹配返回 (cx, cy, conf) 3 元组，颜色检测返回 (cx, cy) 2 元组。
            # 以前直接 `dict(color_hits); update(matched)` 把 3 元组混进去，
            # 后面 `x, y = pos` 会抛 ValueError → 被外层 except 吞掉 → 返回 False。
            # 实测：有胡牌按钮但日志显示"未检测到操作按钮"，就是这个 bug。
            buttons = {}
            for k, v in color_hits.items():
                buttons[k] = (int(v[0]), int(v[1]))
            for k, v in matched.items():
                buttons[k] = (int(v[0]), int(v[1]))

            if not buttons:
                return False

            # 注意：「自摸」按钮是**红色**（和「胡」一样），颜色检测直接识别为 "hu"。
            # 以前的 `_resolve_zimo` 把金色按钮改判为 "hu"，但金色是「碰/杠」，
            # 不是「自摸」——导致误把碰当自摸点了。现在直接禁用该逻辑。
            # self._resolve_zimo(buttons, W, H)  # 已禁用：自摸本身就是红色

            # 优先级：胡 > 杠 > 碰 > 吃 > 继续游戏
            # **「过」按钮完全忽略**（用户明确要求：过按钮不要）：
            #   实测机器人 2/3 在 17:10:37~17:11:12 机械点了十几次「过」，
            #   自己一直没能正常出牌，最后手牌识别只剩 4 张。
            #   「过」= 放弃碰/杠/胡，不点游戏也会自动跳过该次机会，
            #   点它反而打断出牌流程，因此直接从候选里剔除。
            buttons.pop("guo", None)
            _name_map = {"hu": "胡", "gang": "杠", "pong": "碰",
                         "chi": "吃", "continue": "继续游戏"}
            name = None
            pos = None
            for key in ("hu", "gang", "pong", "chi", "continue"):
                if key in buttons:
                    name = _name_map.get(key, key)
                    pos = buttons[key]
                    break
            if pos is None:
                return False

            # 颜色检测的固有限制：暗杠和碰颜色完全一样，
            # 单个金色按钮会被默认命名成「碰」（BUTTON_GOLD_SINGLE="pong"），
            # 实测把暗杠识别成碰 → 记账失败 → 手牌 11 张卡死。
            # 这里用手牌反证：若是「碰」，手里必须有 2 张同牌可碰；
            # 若是「杠」，手里必须有 4 张同牌（暗杠）/ 3 张 + 牌源（直杠）
            # / 1 张 + 已碰（补杠）。
            if name == "碰":
                # **优先用模板复核**（用户 15:12：碰/杠有模版可区分，
                # 不该直接用手牌反证）。
                _tpl_ans = self._resolve_pong_gang_by_template(matched)
                if _tpl_ans:
                    name = _tpl_ans
                    self._emit_log(
                        "INFO", "金色单按钮经模板复核判为「%s」"
                        "（模板可区分碰/杠，不走手牌反证）" % name)
                else:
                    _promoted = self._maybe_promote_pong_to_gang(buttons, matched)
                    if _promoted:
                        name = "杠"
                        self._emit_log(
                            "INFO",
                            "模板无结论，按手牌反证判为「杠」而非「碰」")

            if probe_only:
                # 只探测：记下这次识别到的按钮名，供第二次比对，不点击、不限流
                self._probe_button_name = name
                self._probe_button_pos = pos
                return True

            if self.dry_run:
                self._emit_log("INFO", "[dry-run] 检测到「%s」按钮，不点击" % name)
                return True

            # 「杠/碰」限流：防止同一个按钮被反复点（点了没生效时下一轮又看到）。
            # **按按钮类型分别计时**：原来杠和碰共用同一个时间戳，
            # 导致刚点完杠、5 秒内看到碰也点不了（实测 13:11:54 点了杠，
            # 紧接着的碰被冷却挡住，副露没记上）。
            if name in ("杠", "碰"):
                now = time.time()
                gap = float(getattr(self, "gang_pong_cooldown", 5.0) or 0)
                ts_map = getattr(self, "_meld_click_ts", None)
                if ts_map is None:
                    ts_map = {}
                    self._meld_click_ts = ts_map
                last = float(ts_map.get(name, 0.0) or 0.0)
                if gap > 0 and (now - last) < gap:
                    return False
                ts_map[name] = now

            em_index = self._action_emulator_index()
            if em_index is None:
                self._emit_log("WARN", "机器人未绑定模拟器，跳过点击「%s」按钮" % name)
                return True
            x, y = pos
            # 点击前先记下手牌，供"前后差集"反推碰/杠的牌种。
            # 碰同样适用：碰会让手里 2 张该牌消失，差集能算出牌种。
            if name in ("杠", "碰"):
                try:
                    _s = getattr(self, "_last_snapshot", None)
                    self._gang_hand_before = list(getattr(_s, "hand", None) or [])
                except Exception:
                    self._gang_hand_before = []
                self._gang_hand_after = []
            # 碰/杠/胡：点击 + 校验（对比前后界面，失败自动重试一次）。
            # 碰/杠的判据是"手牌差集"：点击后手牌必须减少（少4/3/1张），
            # 这比单纯图像 diff 更准，也直接给出了杠的类型依据。
            _before_btn = {"shot": self._current_shot()}
            if name in ("杠", "碰"):
                _before_btn["hand_before"] = list(
                    getattr(getattr(self, "_last_snapshot", None), "hand", None) or [])
            _ok_btn, _reason_btn, _retried_btn = self._click_with_verify(
                name, em_index, x, y, times=1, before=_before_btn)
            if _ok_btn:
                self._acted_this_step = True
                self._mark_activity()
                self._emit_log("INFO", "单击「%s」按钮 at (%d,%d)（校验通过：%s）"
                               % (name, x, y, _reason_btn))
                if _retried_btn:
                    self._emit_log("INFO", "「%s」是重试后才生效的" % name)
                # 碰/杠：把校验时抓到的"操作后手牌"作为差集依据
                if name in ("杠", "碰"):
                    try:
                        if getattr(self, "_gang_hand_before", None) is None:
                            self._gang_hand_before = _before_btn.get(
                                "hand_before", [])
                        _snap_after = self._verify_snapshot()
                        if _snap_after is not None:
                            self._gang_hand_after = list(
                                getattr(_snap_after, "hand", None) or [])
                    except Exception as _e:
                        logger.debug("[碰/杠] 操作后手牌识别失败：%s", _e)
                # 杠：点击后立刻说明这次判定的类型与依据（用户要求）
                if name == "杠":
                    try:
                        _k0 = self._meld_tile_kind()
                        _gt0, _gk0 = self._gang_plan(_k0)
                        _tn0 = {"an": "暗杠", "ming": "直杠（明杠）",
                                "bu": "补杠"}.get(_gt0, _gt0)
                        self._emit_log(
                            "INFO",
                            "杠类型判定：%s｜依据：%s"
                            % (_tn0, getattr(self, "_gang_reason", "") or "（无）"))
                    except Exception as _e:
                        logger.debug("[杠] 类型判定日志异常：%s", _e)
                if name == "胡":
                    # 血战麻将（血战到底）：有人胡牌后本局**不结束**，
                    # 其余玩家继续打到只剩一家。此时不能清副露、也不能
                    # 让全体进入重开局流程，否则会把还在打的玩家强行拉走。
                    # 血战到底（用户确认的规则）：
                    #   有人胡牌后，若**剩余未胡玩家 >= 2** 就继续对局；
                    #   否则（只剩 1 家）本局结束，走重开局流程。
                    # 注意：必须先把本家记为"已胡"，再算剩余人数。
                    continue_battle = False
                    try:
                        self.scheduler.mark_hu_done(self.robot.id)
                    except Exception:
                        pass
                    if self._is_blood_battle():
                        try:
                            # **项目隔离（步骤 4d）**：优先走 handler
                            _hb2 = self._handler_call(
                                "should_continue_blood_battle", None)
                            if _hb2 is not None:
                                continue_battle = bool(_hb2)
                            else:
                                continue_battle =                                     self.scheduler.should_continue_blood_battle()
                        except Exception as ex:
                            logger.debug("[血战] 判定继续对局失败：%s", ex)
                            continue_battle = False

                    if continue_battle:
                        alive = 0
                        try:
                            alive = self.scheduler.alive_players()
                        except Exception:
                            pass
                        self._emit_log(
                            "INFO",
                            "血战到底：本家已胡牌，剩余 %d 家继续对局，等待其他玩家" % alive)
                        self._hu_done = True
                        # **胡牌也打断问询顺序**（用户 16:23）
                        try:
                            if self.scheduler is not None:
                                self.scheduler.record_meld_interrupt(self.robot.id)
                        except Exception:
                            pass
                        # 报听只负责到胡牌前：本机已胡，清掉标记，
                        # 免得残留到下一小局导致开局就"只检查杠胡不出牌"。
                        # 别人的报听仍有效（他们要接着打），不动。
                        self._baoting = False
                        self._baoting_done = False
                        self._reset_fail()
                        # 自己已胡，不再参与出牌，但仍需让出轮次给别人
                        try:
                            self.scheduler.release_turn(self.robot.id, acted=True)
                            # 不广播：playing 定向问询中，避免唤醒所有台
                        except Exception:
                            pass
                        return True
                    if self._is_blood_battle():
                        self._emit_log(
                            "INFO",
                            "血战到底：本家胡牌后剩余已不足 2 家，本局结束")

                    # **番鸡流程**（綦江麻将）：
                    #   胡牌 → 点「番鸡」按钮 → 播番鸡动画 3 秒
                    #   （动画期间可主动点击屏幕关闭）→ 进入小局结算界面
                    # 必须在"本局结束/清副露"之前做，因为动画期间
                    # 画面还是胡牌后的状态。
                    if self._has_fanji_flow():
                        try:
                            if self._run_fanji_flow():
                                # 番鸡成功 = 胡牌已结算，本局结束：
                                # 同样标记已胡，防止后续再点「胡」按钮
                                # （实测 19:01:23 机器人1 在结算界面又点胡）。
                                try:
                                    self._hu_done = True
                                    if self.scheduler is not None:
                                        self.scheduler.mark_hu_done(self.robot.id)
                                except Exception:
                                    pass
                                # 进入重开局流程（结算→继续游戏→准备）：
                                # 若不 begin_restart，机器人1 番鸡后
                                # restart_mode 仍为 False，下一轮 step 会
                                # 走正常流程再识别到「胡」按钮并点击
                                # （实测 19:01:22-23）。
                                try:
                                    if self.scheduler is not None:
                                        self.scheduler.begin_restart(self.robot.id)
                                except Exception:
                                    pass
                                return True
                        except Exception as ex:
                            logger.debug("[番鸡] 流程异常：%s", ex)

                    # **非血战（倒倒胡/綦江）也标记已胡**（修复 19:01 实机）：
                    # 胡牌即本局结束，之后机器人不应再识别到「胡」按钮并点击。
                    # 若不设 _hu_done，机器人会在结算界面/游戏结束后仍点胡，
                    # 误触发新一轮重开局（实测 19:01:23 机器人1 点胡 942,543）。
                    try:
                        self._hu_done = True
                        if self.scheduler is not None:
                            self.scheduler.mark_hu_done(self.robot.id)
                    except Exception:
                        pass

                    # 点了「胡」：本局结束，重置报听状态（本小局结束）
                    self._reset_baoting("有人胡牌，本局结束")
                    # 本局结束，清空副露记录与出牌记录
                    self._clear_melds("有人胡牌，本局结束")
                    # 清空所有其他机器人的副露（有人胡牌，本局结束，全员清零）
                    try:
                        for rob in self.scheduler.list_robots():
                            loop = getattr(rob, '_loop', None)
                            if loop is not None and loop is not self:
                                loop._clear_melds("有人胡牌，本局结束")
                                # **各台退出「对局结束等待态」**（用户 12-24）：
                                #   结算流程马上开始 → 不能继续静默等待
                                loop._settle_waiting = False
                    except Exception:
                        pass
                    # 本机也退出等待态（结算流程马上开始）
                    self._settle_waiting = False
                    try:
                        self.scheduler.clear_discards()
                    except Exception:
                        pass
                    # **阶段判定权归调查员**（用户 12-03 bug2）：
                    # 本机只上报"疑似小局结束"事实，是否进入重开局
                    # 由调查员确认阶段后统一启动。本机不再自行
                    # begin_restart（否则 3 人局血战 1 人胡也会误进结算）。
                    try:
                        self._report_settle_fact()
                    except Exception:
                        pass
                else:
                    # 碰/杠：记录次数与牌种（只有做这个操作的机器人记）
                    if name in ("碰", "杠"):
                        try:
                            kind = self._meld_tile_kind()
                            # 防误判（用户实测 10:24:50：刚点完准备 1 秒就
                            # 「单击碰」并记账「牌种未知，期望手牌 11 张」，
                            # 实际并没有碰）：
                            #   碰、直杠（明杠）必然基于「上家刚打出的牌」，
                            #   找不到牌源 → 判为动画误判，不记账。
                            #   但**暗杠不需要牌源**（用的是自己手里 4 张），
                            #   补杠也不需要（用的是已碰出去的牌），
                            #   所以这里必须先按手牌判断杠的类型，再决定是否拒绝。
                            if name == "杠":
                                # 先判定杠的类型与牌种。
                                #
                                # **差集结果优先**（实测 13:11:50 的 bug）：
                                #   差集已经正确算出"直杠 筒8"，但下面仍用
                                #   "上家弃牌 kind is None" 去拒绝记账，
                                #   导致本该记的杠被丢掉、期望手牌对不上、
                                #   整局卡在「手牌 11 张（应为 14 张）」。
                                #   差集是直接观察到手牌少了哪张，比牌源可靠得多，
                                #   可信时直接采用，不再走牌源校验。
                                _gtype0, _gk0 = self._gang_plan(kind)
                                _diff_trusted = ("前后差集" in getattr(
                                    self, "_gang_reason", ""))
                                if _gk0 is not None and _diff_trusted:
                                    # 差集可信用：直接按它记账
                                    kind = _gk0
                                    self._emit_log(
                                        "INFO",
                                        "杠牌种由前后差集确定：%s（不再依赖牌源）"
                                        % self._kind_name(_gk0))
                                else:
                                    # 差集不可用：退回牌源校验
                                    _self_contained = (_gtype0 in ("an", "bu"))
                                    if (kind is None and not _self_contained
                                            and self._meld_needs_source(name)):
                                        # 用户方案 A：手牌区校验已通过 = 杠确实生效，
                                        # 只是牌种/牌源没识别到。此时拒绝记账会让
                                        # 期望手牌张数永久对不上、整局卡死，
                                        # 因此按"牌种未知"记账放行。
                                        if getattr(self, "_meld_hand_verified", False):
                                            self._emit_log(
                                                "INFO",
                                                "「杠」手牌区校验已通过但牌种未识别，"
                                                "按未知牌种记账（不再拒绝，避免手牌张数卡死）")
                                        else:
                                            self._emit_log_throttled(
                                                "WARN",
                                                "检测到「杠」按钮但没有可杠的牌（疑似动画误判），"
                                                "本次不记录副露",
                                                key="meld_no_source", interval=10.0)
                                            return True
                                    kind = _gk0
                            elif name == "碰":
                                # 碰：差集优先（碰会让手里 2 张该牌消失）。
                                # 差集拿不到时才退回牌源校验。
                                _pk_diff = self._gang_kind_by_hand_diff()
                                if _pk_diff is not None:
                                    kind = _pk_diff
                                    self._emit_log(
                                        "INFO",
                                        "碰牌种由前后差集确定：%s（不再依赖牌源）"
                                        % self._kind_name(_pk_diff))
                                elif kind is None and self._meld_needs_source(name):
                                    # 用户方案 A（实测 20:24:58 的 bug）：
                                    #   点「碰」后**手牌区校验已通过**（手牌真的
                                    #   少了牌，14→11），说明碰确实生效了，
                                    #   只是牌种没认出来。此时若仍按"无牌源"拒绝
                                    #   记账，就会手牌 11 张 / 期望 14 张永久卡死。
                                    #   因此：手牌区校验通过 → 按"牌种未知"记账，
                                    #   让 expected_hand_size 跟上实测张数。
                                    #   注意只认**手牌区**证据，不认全图 diff
                                    #   （用户明确要求），避免把动画误判成生效。
                                    if getattr(self, "_meld_hand_verified", False):
                                        self._emit_log(
                                            "INFO",
                                            "「碰」手牌区校验已通过但牌种未识别，"
                                            "按未知牌种记账（不再拒绝，避免手牌张数卡死）")
                                    else:
                                        self._emit_log_throttled(
                                            "WARN",
                                            "检测到「碰」按钮但没有可碰的牌（疑似动画误判），"
                                            "本次不记录副露",
                                            key="meld_no_source", interval=10.0)
                                        return True
                            if name == "碰":
                                self._record_meld("pong", kind)
                            else:
                                # 杠要先判断种类，牌种也跟着种类走
                                # （暗杠/补杠的牌不是上家打的那张）
                                gtype, tkind = self._gang_plan(kind)
                                # 只有「杠前后手牌差集」得出的牌种才可信
                                _trusted = "前后差集" in getattr(
                                    self, "_gang_reason", "")
                                if gtype == "bu" and self._record_bu_gang(
                                        tkind, trusted=_trusted):
                                    pass          # 补杠：副露数不变
                                else:
                                    self._record_meld("gang", tkind, gtype)
                        except Exception as e:
                            logger.debug("副露记账失败：%s", e)
                        # 碰/杠之后牌权立刻回到自己（不摸牌），但必须**看到自己
                        # 画面上的「请出牌」提示**才能动手：碰/杠不摸牌，游戏没有
                        # 别的信号，拿旧帧硬出牌会打错牌。见 _wait_meld_turn()。
                        self._must_discard_after_meld = time.time()
                        # 碰/杠后本家保留轮次（出牌），不交棒下家（见 _step）
                        self._keep_turn_after_meld = True
                        self._emit_log("INFO", "碰/杠完成，等待「请出牌」提示后出牌")
                        # 不广播：碰/杠后牌权仍在本机，广播会唤醒其他机器人
                        # 导致问询混乱（用户 12-23 实测）
                    # 碰/杠之后**不再重置首出牌者**（用户 12-10）：
                    # 取消探测后首出牌者 = 问询顺序队首，重置会导致
                    # 重新按探测逻辑定位首出牌者（探测已取消）。
                    try:
                        self.scheduler.notify_check()
                    except Exception:
                        pass
                return True
            # 校验失败（已自动重试过一次）：记录并让出本轮，下轮重新决策。
            # 不在这里盲目再点 —— 可能就是画面上有残影/按钮已消失。
            self._emit_log(
                "ERROR",
                "「%s」点击后校验未通过（%s），本轮放弃" % (name, _reason_btn))
            try:
                self.scheduler.notify_check()
            except Exception:
                pass
            return True
        except Exception as e:
            logger.debug("操作按钮检测异常：%s", e)
            return False

    def _detect_turn_prompt_only(self, root: Optional[dict] = None) -> bool:
        """只检测「请出牌」提示（不识别手牌，开销小）。

        root（用户 12-07）：探测阶段复用的控件树，省一次 dump。"""
        # Poco 模式：用 Poco 控件判断「请出牌」
        if self._use_poco and self.poco_game is not None:
            try:
                return bool(self.poco_game.is_turn_prompt(root))
            except Exception:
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
            m = rec.find_turn_prompt(shot, self._turn_prompt_area())
            return bool(m)
        except Exception:
            return False

    def _wait_meld_turn(self) -> bool:
        """碰/杠之后等自己的「请出牌」提示。返回 False 表示本轮先不出牌。

        规则：碰/杠不摸牌，牌权直接回到自己（手牌 -3 / 明杠 -2），
        但只有画面上出现「请出牌」提示，才能确认真的轮到自己。
        没看到提示就出牌，等于拿旧帧瞎打。

        **碰/杠同样有过渡动画**（副露牌飞入、手牌重排、摸牌动画），
        与胡牌后的结算弹窗一样存在 1~2 秒渲染延迟。只截一次图很容易拿到
        动画中途的画面，导致"明明轮到自己却一直不出牌"。
        因此这里做与胡牌一致的多次采样：在 meld_wait_prompt 秒内每
        meld_sample_gap 秒重截一次，命中「请出牌」立即放行。

        等待期间会通知其他机器人一起刷新画面（碰/杠改变了全场可见牌）。
        """
        ts = getattr(self, "_must_discard_after_meld", 0.0)
        if not ts:
            return True

        wait_s = float(getattr(self, "meld_wait_prompt", 8.0) or 0)
        gap = float(getattr(self, "meld_sample_gap", 0.6) or 0)
        tries = max(1, int(wait_s / gap)) if gap > 0 else 1

        for i in range(tries):
            # 停止卡顿修复：碰/杠后等「请出牌」的采样循环响应停止请求，
            # 否则线程最多卡在这里 wait_s 秒（默认 8 秒）。
            if getattr(self, "_stop_requested", False):
                self._emit_log("INFO", "检测到停止请求，退出碰/杠后等请出牌")
                return False
            # 首次直接用当前帧判断；后续重截，避免拿到动画中途的旧画面
            if i > 0:
                if gap > 0:
                    time.sleep(gap)
                self._grab_snapshot(light=True)
            if self._detect_turn_prompt_only():
                self._must_discard_after_meld = 0.0
                self._emit_log("INFO", "碰/杠后检测到「请出牌」，开始出牌决策")
                return True

        timeout = float(getattr(self, "meld_turn_timeout", 20.0) or 0)
        if timeout > 0 and (time.time() - ts) > timeout:
            # 超时放行：再等下去整局会卡死，交给后面的常规判断兜底
            self._must_discard_after_meld = 0.0
            self._emit_log("WARN", "碰/杠后 %.0f 秒仍未出现「请出牌」，恢复正常判断"
                           % timeout)
            return True

        self._emit_log(
            "INFO", "碰/杠后尚未出现「请出牌」（已采样 %d 次），本轮不出牌，继续等待" % tries)
        # 不广播：碰/杠后牌权仍在本机，广播会唤醒所有机器人造成问询混乱
        # （用户 12-23：17:19:17 机器人1 与机器人3 同时 step 开始）
        return False

    def _acquire_turn(self) -> bool:
        """申请轮次。未轮到时返回 False（跳过本轮检测）。"""
        sch = self.scheduler
        if sch is None:
            return True
        try:
            got = sch.acquire_turn(self.robot.id, timeout=0.3)
        except Exception:
            return True
        if not got:
            # 轮转由 acquire_turn 队列严格保证（一次一家 active，
            # 出牌后 release_turn 移交下家）。未轮到者只是**静默等待**，
            # 不参与识别/操作，也不输出 INFO 等待日志——否则会与另一台
            # 机器人的识别/出牌日志交错，造成「流程交错」观感
            # （用户 11-10：机器人2 识别手牌期间机器人1 输出
            #  「等待其他机器人操作完成，本轮跳过」）。
            if not getattr(self, "_turn_wait_logged", False):
                self._turn_wait_logged = True
                logger.debug("[%s] 等待其他机器人操作完成，本轮跳过",
                             getattr(self.robot, "name", self.robot.id))
        else:
            self._turn_wait_logged = False
        return got

    def _release_turn(self, acted: bool = False) -> None:
        """释放轮次，让下一个机器人开始检测。"""
        sch = self.scheduler
        if sch is None:
            return
        try:
            sch.release_turn(self.robot.id, acted=acted)
        except Exception:
            pass

    # ================== 跑得快（扑克）==================
    # ================== 幺地人（长牌，用户 11-17）==================

    def _is_ydr(self) -> bool:
        """当前项目是否幺地人（长牌）。"""
        try:
            pid = ""
            proj = getattr(self.robot, "project", None)
            pid = str(getattr(proj, "id", "") or "")
            if not pid:
                from config.app_config import get as _cfg_get
                pid = str(_cfg_get("robot.project_id", "") or "")
            return pid == "yaodiren"
        except Exception:
            return False

    def _handler_call(self, method: str, default):
        """调用项目 handler 的可选方法（v1.4.171 修复：重构时被误删）。

        Args:
            method: handler 方法名（如 should_continue_blood_battle）
            default: handler 未实现/异常时的回落 ——
                     None 表示"调用方自己回落到旧逻辑"；
                     传 callable 则调用之。

        Returns: handler 返回值，或 default() 的结果。
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, method):
                _r = getattr(_h, method)(_HCtx(self))
                return _r
        except Exception as _e:
            logger.debug("[项目隔离] handler.%s 异常（回落）：%s",
                         method, _e)
        try:
            if callable(default):
                return default()
        except Exception as _e:
            logger.debug("[项目隔离] default 回落异常：%s", _e)
        return None

    def _report_settle_fact(self) -> None:
        """上报"疑似小局结束"事实给调查员（用户 12-03 bug2）。

        机器人只负责决策和点击；阶段由调查员确定。
        上报本机界面判定（screen_reports），调查员据此确认阶段，
        决定是否 begin_restart 进入重开局流程。
        """
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return
        try:
            scr = ""
            if self._use_poco and self.poco_game is not None:
                try:
                    scr = self.poco_game.detect_screen()
                except Exception:
                    scr = ""
            if scr:
                sch.report_screen(self.robot.id, scr)
        except Exception as e:
            logger.debug("[上报结算事实] 失败：%s", e)
        self._emit_log_throttled(
            "INFO", "已上报画面事实（疑似小局结束），等待调查员确认阶段",
            key="settle_fact", interval=8.0)

    def _ydr_handler_call(self, method: str, default):
        """调项目 handler 的幺地人判定方法（带回落，用户 12-01）。

        Returns: handler 结果；handler 未实现/异常 → default。
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, method):
                _res = getattr(_h, method)(_HCtx(self))
                if _res is not None:
                    return _res
        except Exception as _e:
            logger.debug("[项目隔离] %s 异常（回落）：%s", method, _e)
        return default

    def _ydr_in_table(self) -> bool:
        """当前是否在幺地人牌桌（Poco 有 YDRRoomPanel）。"""
        try:
            poco = getattr(self, "poco_game", None)
            if poco is None or not getattr(self, "_use_poco", False):
                return False
            return bool(poco.ydr_is_table())
        except Exception:
            return False

    def _ydr_recorder(self):
        """取共享的统计记录器（挂在 manager 上，三台共用）。

        **注意**（用户 11-18 实测修复）：RobotLoop 上没有  属性！
        它有 （模拟器管理器），而统计数据挂在
        （robot.manager）上。原来用 getattr(self, "manager")
        恒为 None → 记录器永远取不到 → 手牌一次都没记录（报表空白）。
        这里通过 emulator_manager 反向拿到 RobotManager，
        并加全局单例兜底。
        """
        try:
            # **项目隔离重构（步骤 3c，用户 12-01）**：优先走 handler
            try:
                from robot.projects import (
                    get_handler as _gh, handler_implements as _hi,
                    HandlerContext as _HCtx,
                )
                _h = _gh(getattr(self.kb, "id", "") or "")
                if _hi(_h, "get_recorder"):
                    _r = _h.get_recorder(_HCtx(self))
                    if _r is not None:
                        return _r
            except Exception as _e:
                logger.debug("[项目隔离] get_recorder 异常（回落）：%s", _e)
            # ① 取 RobotManager 模块级单例（`_LAST_MANAGER`）
            from robot import manager as _mgr_mod
            g = getattr(_mgr_mod, "_LAST_MANAGER", None)
            if g is not None:
                rec = getattr(g, "ydr_recorder", None)
                if rec is not None:
                    return rec
            # ② 通过 emulator_manager 上的反向引用（若有）
            em = getattr(self, "emulator_manager", None)
            for attr in ("robot_manager", "owner", "_owner"):
                g = getattr(em, attr, None)
                if g is not None and getattr(g, "ydr_recorder", None) is not None:
                    return g.ydr_recorder
            # ③ 兜底：self.manager（若将来加了）
            mgr = getattr(self, "manager", None)
            if mgr is not None:
                return getattr(mgr, "ydr_recorder", None)
            return None
        except Exception:
            return None

    def _ydr_step(self):
        """幺地人单步：准备 → 记录手牌 → 过 → 下一局。

        流程（用户 11-17）：
            未开局 → 点【准备】 → 开局
            → 记录手牌（发牌后/点过前，每局每台只记一次）
            → 全员已记录 → 点【过】 → 全员点过 → 第2局
        """
        try:
            poco = getattr(self, "poco_game", None)
            if poco is None:
                return None
            root = poco._dump()
            if not root:
                return None

            # **GPS「距离显示」弹窗 → 先关掉**（用户 12-16）
            # 它盖住牌桌 → 界面未识别、点击全部落到弹窗上 → 机器人卡死。
            try:
                _gc = poco.gps_popup_close_center(root)
            except Exception:
                _gc = None
            if _gc is not None:
                _em = self._primary_emulator_index()
                if _em is not None and self._click_at(
                        _em, _gc[0], _gc[1], times=1, device_coord=True):
                    self._emit_log_throttled(
                        "INFO", "幺地人：关闭 GPS「距离显示」弹窗",
                        key="ydr_gps_close", interval=5.0)
                return None

            rec = self._ydr_recorder()
            stats_on = self._ydr_stats_enabled()
            # **有碰未碰标记跨局清除**（用户 12-11）：局号变化 = 新小局
            try:
                _rn = int(getattr(rec, "round_no", 1) or 1) if rec else 1
                if getattr(self, "_ydr_skipped_pong_round", None) != _rn:
                    self._ydr_skipped_pong_round = _rn
                    self._ydr_skipped_pong = False
                    self._ydr_kou_declined = False   # 新局重置扣牌拒绝标记
                    self._ydr_kou_retry = 0          # 新局重置扣牌重试计数
                    self._ydr_kou_last_key = None    # 新局重置扣牌坨数判重
                    # **新局清身份/发牌缓存**（用户 12-16）：上一局庄家标记会滞留
                    #   到新局发牌完成，日志前缀与决策都要重新判，不能沿用
                    self._ydr_reset_deal_state()
            except Exception:
                pass

            # **优雅停止判定**（用户 11-19）：点停止后先打完当前局。
            #   条件：已请求优雅停止 且 （本局已全员点过 或 已超时）
            #   → 真正停止（置 _stop_requested），不再开新局。
            if self.is_stop_pending():
                _can_stop = False
                _reason = ""
                if self.stop_pending_expired():
                    _can_stop = True
                    _reason = "等待超时"
                elif rec is not None and stats_on:
                    # 本局是否已全员点过（意味着可以进下一局）
                    try:
                        if rec.all_guo():
                            _can_stop = True
                            _reason = "当前局已打完"
                    except Exception:
                        pass
                else:
                    # 没在统计 → 立即停
                    _can_stop = True
                    _reason = "未在统计"
                if _can_stop:
                    self.finish_graceful_stop(_reason)
                    return None
                # 还没打完 → 继续走正常流程（不点准备，避免开新局）
                self._emit_log_throttled(
                    "INFO", "幺地人：等待当前局打完（已点过 %d/%d）"
                    % (rec.guo_count() if rec is not None else 0,
                       rec.total_players if rec is not None else 0),
                    key="ydr_graceful_wait", interval=3.0)
                # **不允许点【准备】**：否则会开新局
                # 仍允许记录手牌与点【过】，让本局正常结束
                if poco.ydr_has_ready(root):
                    return None

            # **优雅停止期间禁止点【准备】**（用户 11-19）：
            # 点准备会开新局，导致"停止后还在记录新对局"。
            if self.is_stop_pending() and poco.ydr_has_ready(root):
                self._emit_log_throttled(
                    "INFO", "幺地人：已请求停止，不点【准备】（避免开新局）",
                    key="ydr_noready_on_stop", interval=5.0)
                return None

            # ================= 阶段状态机（用户 11-19 流程图）=================
            # 阶段：qi(起牌) → tou(偷牌) → play(出牌) → settle(结算) → ready
            try:
                _phase = poco.ydr_phase(root)
            except Exception:
                _phase = ""

            # **阶段回退检测**（用户 11-20 流程图要求）：
            # 同一阶段持续过久（说明卡住/未进入下一阶段）→ 记日志并重新触发。
            self._ydr_track_phase(_phase)

            # **诊断**（用户 12-09）：吃按钮存在却点过 → 定位卡在哪
            _diag_btns = None
            _diag_hand_n = 0
            try:
                _diag_btns = {k: v for k, v in
                              (poco.ydr_operate_buttons(root) or {}).items() if v}
                _diag_hand_n = len(poco.ydr_hand_cards(root) or [])
            except Exception:
                pass
            _diag_handled = False
            if _phase and self._ydr_handle_phase(_phase, root, poco, rec, stats_on):
                _diag_handled = True
                return None

            # ① 准备阶段：有【准备】按钮就点
            if poco.ydr_has_ready(root):
                # **点【准备】前先关 GPS 弹窗**（用户 11-20）：
                # 大局结算重开局 → 所有玩家进入房间 → 会弹 GPS 授权框，
                # 它挡住【准备】按钮 → 必须先关掉。
                if self._pdk_close_gps():
                    self._emit_log(
                        "INFO", "幺地人：已关闭 GPS 弹窗，继续点击【准备】")
                    # 关闭后界面变化 → 重新取控件树
                    root = poco._dump()
                    c = poco.ydr_ready_center(root)
                    if c is None:
                        return None
                else:
                    c = poco.ydr_ready_center(root)
                if c is None:
                    return None
                if self._ydr_click(c, "准备"):
                    self._emit_log("INFO", "幺地人：已点击【准备】")
                    if rec is not None and stats_on:
                        try:
                            rec.mark_ready(self.robot.id)
                        except Exception:
                            pass
                return None

            # ② 记录手牌（每局每台只记一次）
            #
            # **发牌完成判据 = 有【过】按钮**（用户 11-18 调整）：
            #   原来用「手牌 >= 20 张 + 连续两次一致」，但手牌张数受
            #   动画/瞬态影响不够准确。
            #   幺地人发牌结束后玩家才能操作（起/过/扣），
            #   【过】按钮出现即代表进入了可操作阶段 → 视为发牌完成。
            _has_guo_now = poco.ydr_has_guo(root)
            if rec is not None and stats_on and _has_guo_now:
                try:
                    hand = poco.ydr_hand_cards(root)
                    cur = rec.records.get(rec.round_no, {})
                    if hand and self.robot.id not in cur:
                        from robot.stats import ydr_analyzer as _A
                        _zhuang = self._ydr_is_zhuang(root)
                        st = _A.analyze(hand, is_zhuang=_zhuang)
                        _rec_ok = None
                        try:
                            from robot.projects import (
                                get_handler as _gh2,
                                handler_implements as _hi2,
                                HandlerContext as _HC2,
                            )
                            _h2 = _gh2(getattr(self.kb, "id", "") or "")
                            if _hi2(_h2, "record_hand"):
                                _res2 = _h2.record_hand(_HC2(self), hand, st)
                                if _res2 is not None:
                                    _rec_ok = bool(_res2[0])
                        except Exception:
                            _rec_ok = None
                        if _rec_ok is None:
                            _rec_ok = rec.record_hand(self.robot.id, hand, st)
                        if _rec_ok:
                            self._emit_log(
                                "INFO",
                                "幺地人统计：第%d局 发牌完成(识别到【过】按钮) "
                                "%d张 记录手牌（%s）%s"
                                % (rec.round_no, len(hand),
                                   "庄家·需34坨" if _zhuang else "闲家·需33坨",
                                   _A.describe(hand, _zhuang)))
                    elif not hand:
                        self._emit_log_throttled(
                            "WARN", "幺地人统计：有【过】按钮但读不到手牌",
                            key="ydr_no_hand", interval=5.0)
                except Exception as e:
                    logger.debug("[幺地人统计] 记录手牌异常：%s", e)

            # ③ 过：有【过】按钮才点（依次询问，需计数判断全员）
            if _has_guo_now:
                c = poco.ydr_guo_center(root)
                if c is None:
                    return None
                # **人工确认模式：点【过】前必须确认统计结果**（用户 11-18）
                #   每次点过都弹（用户要求），关窗不算确认 → 继续等。
                if self.confirm_mode and stats_on:
                    try:
                        from robot.stats import ydr_analyzer as _A2
                        _h = poco.ydr_hand_cards(root)
                        # 发牌完成判据已改为「有【过】按钮」（用户 11-18），
                        # 这里不再检查手牌张数，能读到牌就弹确认。
                        if _h:
                            _z = self._ydr_is_zhuang(root)
                            _st = _A2.analyze(_h, is_zhuang=_z)
                            _rn = rec.round_no if rec is not None else 1
                            _mx = rec.max_rounds if rec is not None else 20
                            self._emit_log(
                                "INFO", "幺地人：等待人工确认（第%d局 %s）"
                                % (_rn, _A2.describe(_h, _z)))
                            if not self._ydr_wait_confirm(_st, _rn):
                                self._emit_log(
                                    "INFO", "幺地人：人工未确认，本轮不点【过】")
                                return None
                            self._emit_log("INFO", "幺地人：人工已确认，继续点【过】")
                    except Exception as e:
                        logger.debug("[幺地人] 人工确认异常：%s", e)
                # **本局已点过就不再重复点**（用户 11-18）：
                # 实测同一机器人 1 秒内点了 3 次【过】（界面还没反应过来），
                # 造成大量无效点击和日志。本局已计过"过"就直接跳过。
                _already = False
                if rec is not None and stats_on:
                    try:
                        _already = self.robot.id in (
                            getattr(rec, "_guo", {}).get(rec.round_no, set()))
                    except Exception:
                        _already = False
                if _already:
                    self._emit_log_throttled(
                        "INFO", "幺地人：本局已点过【过】，等待其他玩家",
                        key="ydr_guo_done", interval=5.0)
                    return None
                # **诊断**（用户 12-09）：走到这里说明 phase 未处理 operate，
                # 记录 phase + 当时按钮 + 手牌数，定位"能吃却点过"
                try:
                    self._emit_log(
                        "WARN",
                        "幺地人【诊断/点过】phase=%r 按钮=%s 手牌%d张 "
                        "handle_phase未处理 → 走兜底点过"
                        % (_phase, sorted(_diag_btns.keys()) if _diag_btns else [],
                           _diag_hand_n))
                except Exception:
                    pass
                if self._ydr_click(c, "过"):
                    self._emit_log("INFO", "幺地人：已点击【过】")
                    if rec is not None and stats_on:
                        try:
                            all_guo = rec.on_guo(self.robot.id)
                            self._emit_log(
                                "INFO", "幺地人统计：%s" % rec.summary_line())
                            # **卡局兜底**（用户 11-19）：某局超过 120 秒仍未收齐
                            # （某台掉线/读不到手牌/没点过）→ 强制推进，避免死锁。
                            if not all_guo:
                                try:
                                    if rec.round_stalled(120.0):
                                        self._emit_log(
                                            "WARN",
                                            "幺地人统计：第%d局超过120秒未收齐"
                                            "（%d/%d 台已点过）→ 强制进入下一局"
                                            % (rec.round_no, rec.guo_count(),
                                               rec.total_players))
                                        all_guo = True
                                except Exception:
                                    pass
                            if all_guo:
                                # **优雅停止期间：本局打完就停，不推进局号**
                                # （用户 11-19 修复：原来这里无条件 next_round()
                                #   进新局 → 造成"点停止后还在记录新对局"）
                                if self.is_stop_pending():
                                    self._emit_log(
                                        "INFO",
                                        "幺地人统计：第%d局已打完 → 立即停止"
                                        "（不再进入新局）" % rec.round_no)
                                    self.finish_graceful_stop("当前局已打完")
                                    return None
                                if rec.next_round():
                                    self._emit_log(
                                        "INFO", "幺地人统计：全员已点过 → 进入第 %d 局"
                                        % rec.round_no)
                                else:
                                    self._emit_log(
                                        "INFO", "幺地人统计：已达局数上限，生成报表")
                                    self._ydr_finish_report()
                        except Exception as e:
                            logger.debug("[幺地人统计] 过计数异常：%s", e)
                return None
            return None
        except Exception as e:
            logger.debug("[幺地人] step 异常：%s", e)
            return None

    def _ydr_track_phase(self, phase: str) -> None:
        """阶段回退检测（用户 11-20）。

        记录"当前阶段 + 进入时刻"。若某阶段持续超过阈值仍未推进，
        说明卡住（例如点了准备但没进起牌、起牌结束但没进偷牌）。

        处理方式：
          · 记 WARN 日志（便于排查）
          · 重置计时，下一轮继续尝试动作（相当于重新触发）
        """
        import time as _t
        now = _t.time()
        last = getattr(self, "_ydr_last_phase", None)
        ts = float(getattr(self, "_ydr_phase_ts", 0.0) or 0.0)
        if phase != last:
            self._ydr_last_phase = phase
            self._ydr_phase_ts = now
            return
        if ts <= 0:
            self._ydr_phase_ts = now
            return
        # 各阶段的合理等待上限（秒）
        _limits = {"ready": 60.0, "qi": 30.0, "tou": 30.0,
                   "play": 60.0, "settle_over": 30.0, "settle_all": 30.0}
        limit = _limits.get(phase, 60.0)
        stuck = now - ts
        if stuck >= limit:
            self._emit_log(
                "WARN", "幺地人阶段回退：停留在【%s】已 %.0f 秒（上限 %.0f），"
                "重新触发动作" % (phase, stuck, limit))
            # 重置计时 → 让后续轮次重新尝试动作
            self._ydr_phase_ts = now

    def _ydr_can_qi(self, root, poco):
        """算法判定是否可以起牌（用户 11-20）。

        起牌条件：
          ① 总卯 >= 7
          ② 坨数 >= 闲33 / 庄34
          ③ 番数 >= 1
        注：散牌可以有（用户明确"19张成卯+剩1张散牌仍可起"）。

        Returns: (can_qi: bool, detail: str)
        """
        try:
            hand = poco.ydr_hand_cards(root)
            if not hand:
                return False, "读不到手牌"
            is_zhuang = self._ydr_is_zhuang(root)
            from robot.stats import ydr_analyzer as _A
            s = _A.analyze(hand, is_zhuang=is_zhuang)
            detail = ("%s 卯%d/7 坨%d/%d 番%d/1 散牌%d"
                      % ("庄" if is_zhuang else "闲",
                         int(s.get("mao", 0) or 0),
                         int(s.get("tuo", 0) or 0),
                         int(s.get("need_tuo", 33) or 33),
                         int(s.get("fan", 0) or 0),
                         int(s.get("leftover_count", 0) or 0)))
            return bool(s.get("can_play", 0)), detail
        except Exception as e:
            return False, "判定异常：%s" % e

    def _ydr_can_tou(self, root, poco):
        """算法判定是否可以偷牌（用户 11-20 / 12-11）。

        规则：
          · 手上有 **4 张或 5 张相同** 的牌 → 有偷牌候选
          · **且理论坨卯达标**（用户 12-11：不可打 → 不能偷，只能过）
            口径与起牌一致：`analyze` 的 `can_play`
            （卯≥7 且 坨≥闲33/庄34 且 番≥1）

        Returns: (can_tou: bool, detail: str)
        """
        try:
            hand = poco.ydr_hand_cards(root)
            if not hand:
                return False, "读不到手牌"
            from robot.stats import ydr_cards as _C
            cnt = _C.counts_of(_C.hand_to_tex(hand))
            hits = [(t, n) for t, n in cnt.items() if n >= 4]
            if not hits:
                return False, "无可偷（需≥4张相同）"
            desc = ", ".join("%s×%d" % (_C.card_name(t), n)
                             for t, n in hits)
            # **理论坨卯达标校验**（用户 12-11）
            try:
                is_zhuang = bool(self._ydr_is_zhuang(root))
                from robot.stats import ydr_analyzer as _A
                s = _A.analyze(hand, is_zhuang=is_zhuang)
                if not s.get("can_play", 0):
                    return False, ("有%s，但不可打（%s 卯%d/7 坨%d/%d 番%d/1）"
                                   "→ 不能偷，只能过"
                                   % (desc, "庄" if is_zhuang else "闲",
                                      int(s.get("mao", 0) or 0),
                                      int(s.get("tuo", 0) or 0),
                                      int(s.get("need_tuo", 33) or 33),
                                      int(s.get("fan", 0) or 0)))
            except Exception as e:
                logger.debug("[偷牌] 坨卯判定异常，按可偷处理：%s", e)
            return True, "可偷：%s" % desc
        except Exception as e:
            return False, "判定异常：%s" % e

    def _ydr_handle_phase(self, phase: str, root, poco, rec,
                          stats_on: bool) -> bool:
        """按阶段执行动作（用户 11-20 流程图）。

        **已迁移**（步骤 3e/6，用户 01-01）：完整实现在
        `robot/projects/yaodiren.py::YaodirenHandler.handle_phase`。
        此处只做委托 —— 未注册 handler 时返回 False（不处理本阶段）。

        Returns: True 表示本步已处理（调用方应结束 step）
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "handle_phase"):
                _r = _h.handle_phase(_HCtx(self), phase, root, poco, rec,
                                     stats_on)
                if _r is not None:
                    return bool(_r)
        except Exception as _e:
            logger.warning("[幺地人] handle_phase 异常：%s", _e, exc_info=True)
        return False


    def _ydr_stats_enabled(self) -> bool:
        try:
            from config.app_config import get as _cfg_get
            return bool(_cfg_get("robot.stats_enabled", False))
        except Exception:
            return False

    def _ydr_is_zhuang(self, root: Optional[dict] = None) -> bool:
        """本机是否庄家（用户 11-17）——影响坨数门槛 34 / 33。

        数据来源：`.../gameview/identity/down/button/banker/normal`
        有节点即庄家。读不到时回退到内部标记 `_ydr_zhuang`（默认闲家）。

        **新小局发牌期间不可信**（用户 12-16）：小局结算→新局发牌动画期间，
        该节点仍是**上一局**的庄家标记，发牌完成后才更新（实测滞后 5~9 秒）。
        调用方应先用 `_ydr_deal_settled()` 确认发牌已完成，再据此决策。
        """
        try:
            poco = getattr(self, "poco_game", None)
            if poco is not None and getattr(self, "_use_poco", False):
                if hasattr(poco, "ydr_is_banker"):
                    if root is not None:
                        _v = bool(poco.ydr_is_banker(root))
                    else:
                        _v = bool(poco.ydr_is_banker())
                    # 记录最近一次**真读**结果，读取失败时才有意义的兜底值
                    self._ydr_zhuang = _v
                    return _v
        except Exception:
            pass
        try:
            return bool(getattr(self, "_ydr_zhuang", False))
        except Exception:
            return False

    #: 手牌「稳定」判定窗口（秒）——发牌动画期间手牌每拍都在变
    YDR_DEAL_STABLE_SEC = 1.0
    #: 发牌等待上限（秒）——超过就放行，避免手牌读数抖动导致永不决策
    YDR_DEAL_MAX_WAIT = 8.0
    #: 同一按钮连续点击无反应的上限——达到就判定「游戏置灰」并改点【过】
    YDR_BTN_MAX_TRY = 3

    def _ydr_deal_settled(self, hand) -> bool:
        """新小局发牌是否已完成（手牌连续 YDR_DEAL_STABLE_SEC 秒不再变化）。

        **背景（用户 12-16 实测）**：小局结算→新局起牌之间有一段发牌动画，
        这期间 Poco 读到的是**半副手牌**，且庄家标记仍是**上一局**的。

        实测日志（机器人2）：
            17:36:09 起牌 不可起（庄 卯9/7 坨35/34 番0/1 散牌3）→ 已点过
            17:36:17 起牌 可起  （闲 卯8/7 坨46/33 番1/1 散牌5）→ 已点起
        7 秒内手牌（散牌3→5、卯9→8）和庄家（庄→闲）同时变了——
        17:36:09 那次用的是半副牌 + 上一局庄家，门槛 34 也是错的。

        发牌没完成就决策「起/过」，会拿错牌、错门槛做出错误决策。
        Returns: True 表示手牌已稳定，可以决策。
        """
        try:
            sig = tuple(sorted(hand or []))
        except Exception:
            try:
                sig = tuple(sorted(str(x) for x in (hand or [])))
            except Exception:
                sig = None
        if not sig:
            return False
        now = time.time()
        old = getattr(self, "_ydr_deal_sig", None)
        old_ts = float(getattr(self, "_ydr_deal_sig_ts", 0.0) or 0.0)
        first_ts = float(getattr(self, "_ydr_deal_first_ts", 0.0) or 0.0)
        if not first_ts:
            self._ydr_deal_first_ts = now
            first_ts = now
        if sig != old:
            self._ydr_deal_sig = sig
            self._ydr_deal_sig_ts = now
            return False
        if (now - old_ts) >= self.YDR_DEAL_STABLE_SEC:
            return True
        # 安全阀：等太久还没稳定（读数抖动/动画卡住）→ 放行，避免全程不敢决策
        return (now - first_ts) >= self.YDR_DEAL_MAX_WAIT

    def _ydr_reset_deal_state(self) -> None:
        """新小局：清掉发牌稳定判定 + 身份标签缓存（局号变化时调用）。"""
        self._ydr_deal_sig = None
        self._ydr_deal_sig_ts = 0.0
        self._ydr_deal_first_ts = 0.0
        self._pos_label_cache = None
        self._pos_label_ts = 0.0
        self._ydr_retry = {}

    def _ydr_retry_note(self, key: str, sig: str) -> int:
        """记录「同一动作 + 同一状态」被重复触发的次数（用户 12-16）。

        **背景**：Poco 读不出按钮的置灰态（`_ydr_btn_state` 只能靠 texture
        猜，实测恒返回 enabled=True），于是「算法判定可起」+「游戏里【起】是
        灰的」会让机器人每秒点一次【起】。实测 17:38:48→18:20:32 连点 42 分钟，
        手牌一张没动、小局彻底卡死。

        改为行为闭环：点完界面没变化就会以同一个 sig 再进来一次，据此计数；
        达到 YDR_BTN_MAX_TRY 即判定该按钮被游戏置灰，调用方改点【过】破局。

        **只在 `_ydr_click` 真的把点击送出去（返回 True）之后才调用**：
        adb 未连接时点击直接返回 False、界面当然不会变，那不是「按钮置灰」
        （用户 12-17 实测：adb 断连 1 分钟里计数涨到 71，重连后误判置灰）。
        """
        try:
            st = getattr(self, "_ydr_retry", None)
            if not isinstance(st, dict):
                st = {}
                self._ydr_retry = st
            old = st.get(key)
            n = (old[1] + 1) if (old and old[0] == sig) else 1
            st[key] = (sig, n)
            return int(n)
        except Exception:
            return 1

    def _ydr_retry_peek(self, key: str, sig: str) -> int:
        """查看同一 key + 同一 sig 已累计的无效点击次数（只读，不 +1）。

        达到 YDR_BTN_MAX_TRY 后调用方改点【过】；计数由 `_ydr_retry_note`
        在点击真正送出后累加，故 adb 断连/点击失败不会误触发置灰判定。
        """
        try:
            st = getattr(self, "_ydr_retry", None)
            if isinstance(st, dict):
                old = st.get(key)
                if old and old[0] == sig:
                    return int(old[1])
        except Exception:
            pass
        return 0

    def _ydr_retry_clear(self, key: str) -> None:
        """清掉某个动作的重试计数（已改点其它按钮 / 界面已推进）。"""
        try:
            st = getattr(self, "_ydr_retry", None)
            if isinstance(st, dict):
                st.pop(key, None)
        except Exception:
            pass

    def _ydr_click(self, center, label: str) -> bool:
        """点击幺地人按钮（设备坐标直点）。"""
        try:
            em_index = self._primary_emulator_index()
            if em_index is None:
                return False
            return bool(self._click_at(em_index, center[0], center[1],
                                       times=1, device_coord=True))
        except Exception as e:
            logger.debug("[幺地人] 点击「%s」异常：%s", label, e)
            return False

    def _ydr_finish_report(self) -> None:
        """生成统计报表并打开浏览器。"""
        try:
            # **项目隔离重构（步骤 3c，用户 12-01）**：优先走 handler
            saved = None
            try:
                from robot.projects import (
                    get_handler as _gh3, handler_implements as _hi3,
                    HandlerContext as _HC3,
                )
                _h3 = _gh3(getattr(self.kb, "id", "") or "")
                if _hi3(_h3, "finish_report"):
                    saved = _h3.finish_report(_HC3(self))
            except Exception as _e:
                logger.debug("[项目隔离] finish_report 异常（回落）：%s", _e)
            if saved is None:
                rec = self._ydr_recorder()
                if rec is None:
                    return
                from robot.stats import report_html as _R
                rec.finish()
                path = _R.default_report_path()
                saved = _R.save_html(rec, path)
            if saved:
                self._emit_log("INFO", "幺地人统计报表已生成：%s" % saved)
                _R.open_in_browser(saved)
            # **通知 UI 停止全部机器人**（用户 11-18）：
            # 达到局数上限后应自动停止，而不是继续跑。
            # 用 alert_signal 传 "ydr_finished"，由 UI 执行 _on_stop_all()。
            try:
                self.alert_signal.emit(
                    "ydr_finished",
                    "幺地人统计已达 %d 局上限，自动停止" % getattr(rec, "max_rounds", 0))
            except Exception:
                pass
        except Exception as e:
            logger.debug("[幺地人统计] 生成报表异常：%s", e)

    def _is_card_game(self) -> bool:
        """当前项目是否扑克类（跑得快）；同时同步 AAA 炸弹规则开关。"""
        try:
            rules = self._effective_rules() or {}
            is_card = bool(rules.get("card_game"))
            if is_card:
                # **AAA 为炸弹规则**（用户 11-13）：按项目配置/全局开关同步
                try:
                    from robot.engine import pdk_cards as _pdk
                    from config.app_config import get as _cfg_get
                    _on = bool(_cfg_get("robot.pdk_aaa_bomb",
                                        rules.get("aaa_as_bomb", False)))
                    _pdk.set_aaa_bomb(_on)
                    # 三带二「带2单」接牌兼容开关（游戏 bug 临时方案）
                    _t2 = bool(_cfg_get(
                        "robot.pdk_triple2_2sing_accept_pair",
                        rules.get("triple2_2sing_accept_pair", False)))
                    _pdk.set_triple2_2sing_accept_pair(_t2)
                except Exception:
                    pass
            return is_card
        except Exception:
            return False

    def _pdk_close_gps(self) -> bool:
        """关闭 GPS 授权弹窗（用户 11-12）。

        再来一局 → 所有玩家同意 → 进房后会弹 GPS 授权框，
        路径 `画布/面板区/IPGPSPanel/4/内容区/Close`。
        它会挡住「准备」按钮，**所有玩家都必须先点掉**。

        Returns: True 表示点掉了（或本来就没有）。
        """
        try:
            poco = getattr(self, "poco_game", None)
            if poco is None or not getattr(self, "_use_poco", False):
                return False
            root = poco._dump()
            if not root:
                return False
            c = poco.button_center("gps_close", root=root)
            if c is None:
                return False
            em_index = self._primary_emulator_index()
            if em_index is None:
                return False
            self._emit_log("INFO", "检测到 GPS 弹窗，点关闭 at %s" % (c,))
            ok = self._click_at(em_index, c[0], c[1], times=1,
                                device_coord=True)
            if ok:
                time.sleep(0.4)
            return bool(ok)
        except Exception as e:
            logger.debug("[GPS] 关闭异常：%s", e)
            return False

    def _gps_popup_present(self) -> bool:
        """当前是否存在 GPS 授权弹窗（仅 Poco 模式可判断）。"""
        try:
            poco = getattr(self, "poco_game", None)
            if poco is None or not getattr(self, "_use_poco", False):
                return False
            root = poco._dump()
            if not root:
                return False
            return bool(poco._find_by_path(root, poco.PATHS["gps_close"]))
        except Exception:
            return False

    def _pdk_in_game(self) -> bool:
        """当前是否处于跑得快的**牌局中**（有 PPDKRoomPanel 且有手牌）。

        准备/结算/邀请界面走麻将通用流程，不进扑克出牌流程。
        """
        try:
            poco = getattr(self, "poco_game", None)
            if poco is None or not getattr(self, "_use_poco", False):
                return False
            root = poco._dump()
            if not root:
                return False
            if not poco.pdk_is_card_game(root):
                return False
            # **本局已结束**（某家手牌出完）→ 不进扑克出牌流程，
            # 交给重开局/结算流程处理（用户需求2）
            try:
                sch = getattr(self, "scheduler", None)
                if sch is not None and sch.pdk_is_finished():
                    return False
            except Exception:
                pass
            # 结算/邀请弹窗优先（这些界面即使有 PPDK 也要走麻将流程）
            try:
                scr = poco.detect_screen()
            except Exception:
                scr = ""
            if scr in ("settle_continue", "settle_jiesuan",
                       "bigsettle_invite", "bigsettle_noinvite",
                       "ready", "ready_done"):
                return False
            return True
        except Exception:
            return False

    def _pdk_step(self) -> Optional[Decision]:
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
        # **项目隔离（步骤 5b，用户 01-01）**：优先走 handler
        # （跑得快流程主体已迁至 robot/projects/pdk.py）
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            # **只有跑得快项目才走 handler**：其他项目没有 step 实现，
            # 不能因为 handler 存在就跳过下面的原逻辑。
            if _hi(_h, "step"):
                return _h.step(_HCtx(self))
        except Exception as _e:
            logger.debug("[项目隔离] pdk step 回落：%s", _e)

        poco = getattr(self, "poco_game", None)
        if poco is None or not getattr(self, "_use_poco", False):
            # 跑得快目前只支持 Poco 模式
            self._emit_log_throttled(
                "WARN", "跑得快目前仅支持 Poco 模式，请切换识别方式并连接",
                key="pdk_poco_only", interval=15.0)
            return None
        try:
            root = poco._dump()
            if not root:
                return None
            if not poco.pdk_is_card_game(root):
                return None
            # ① 是否轮到本机
            if not poco.pdk_is_my_turn(root):
                self._emit_log_throttled(
                    "INFO", "跑得快：等待其他玩家出牌（本机未被问询）",
                    key="pdk_wait", interval=6.0)
                self._release_turn(acted=False)
                self._notify_siblings()
                return None

            cards = poco.pdk_hand_cards(root)
            if not cards:
                self._emit_log_throttled(
                    "WARN", "跑得快：手牌识别为 0 张，稍后重试",
                    key="pdk_no_hand", interval=3.0)
                return None
            # **三种问询状态**（用户 11-12 提供的完整定义）：
            #   lead   首出玩家        → only_ShowCards：只能出牌
            #   follow 接牌-可接       → show_Normal  ：可出牌/不要/提示
            #   cannot 接牌-不可接     → only_Pass    ：**只能点「要不起」**
            _st = poco.pdk_state(root)
            _st_name = {"lead": "首出", "follow": "接牌-可接",
                        "cannot": "接牌-不可接"}.get(_st, _st)
            self._emit_log(
                "INFO", "跑得快：轮到本机（%s），手牌 %d 张：%s"
                % (_st_name, len(cards),
                   " ".join(self._pdk_card_name(s, r)
                            for s, r, _t, _c in cards)))

            # 接牌-不可接 → 直接点「要不起」，不必再算牌
            if _st == "cannot":
                cb = poco.pdk_cannot_button(root)
                em_index = self._primary_emulator_index()
                if cb is None or em_index is None:
                    self._emit_log_throttled(
                        "WARN", "跑得快：不可接但未找到「要不起」按钮，稍后重试",
                        key="pdk_no_cannot", interval=4.0)
                    return None
                self._emit_log("INFO", "跑得快：本机接不上，点「要不起」")
                if self._click_at(em_index, cb[0], cb[1], times=1,
                                  device_coord=True):
                    self._acted_this_step = True
                    self._pdk_clear_pending()
                    self.scheduler.notify_check()
                return None

            # ② 决定要出的牌
            #
            # **接牌依据改为读桌面控件里的实际出牌**（用户 11-13）：
            # 不再依赖"机器人自己记录的上一手"——那可能漏记/错记
            # （重连、别人代出、状态不同步都会导致判断错）。
            # 桌面控件是唯一可信来源。
            #
            # 判断顺序（用户指定）：
            #   · 3 人局：先看**左家**，左家没出再看**右家**
            #   · 2 人局：看**对家**（down）
            last = self._pdk_last_from_desk(root)
            if last is not None:
                self._emit_log(
                    "INFO", "跑得快：桌面识别到上家出牌 %s，据此接牌"
                    % self._pdk_play_desc(last))
            else:
                self._emit_log_throttled(
                    "INFO", "跑得快：桌面无上家出牌 → 本机首出",
                    key="pdk_desk_empty", interval=4.0)
            picks = self._pdk_choose_play(cards, last)
            if not picks:
                # 接不上 → 点【不要】
                pb = poco.pdk_pass_button(root)
                if pb is None:
                    self._emit_log_throttled(
                        "WARN", "跑得快：需要「不要」但按钮未找到，稍后重试",
                        key="pdk_no_pass", interval=4.0)
                    return None
                em_index = self._primary_emulator_index()
                if em_index is None:
                    return None
                self._emit_log(
                    "INFO", "跑得快：接不上上家的牌，点「不要」")
                if self._click_at(em_index, pb[0], pb[1], times=1,
                                  device_coord=True):
                    self._acted_this_step = True
                    self._pdk_clear_pending()
                    self.scheduler.notify_check()
                return None

            # ③ 逐张点击提起
            # **先清掉残留提起**（用户 11-13）：上一轮失败可能留下已提起的牌，
            # 若不清掉，本轮的"提起"会把它们点回去 → 出牌必然失败。
            try:
                _pre = poco.pdk_raised_cards(root)
                if _pre:
                    self._emit_log(
                        "INFO", "跑得快：清理上次残留的提起 %s"
                        % " ".join(self._pdk_card_name(s, r)
                                   for s, r, _t, _c in _pre))
                    _pos = {}
                    for suit, rank, _tex, pos in cards:
                        _pos.setdefault((suit, rank), pos)
                    _em = self._primary_emulator_index()
                    for suit, rank, _t, _c in _pre:
                        pp = _pos.get((suit, rank))
                        if pp and _em is not None:
                            self._click_at(_em, pp[0], pp[1], times=1,
                                           device_coord=True)
                            time.sleep(0.12)
            except Exception:
                pass

            self._emit_log(
                "INFO", "跑得快：准备出 %s"
                % " ".join(self._pdk_card_name(s, r) for s, r in picks))
            self._pdk_toggle_cards(picks, cards, raise_up=True)

            # ④ 点【出牌】并验证
            ok = self._pdk_click_play()
            if ok:
                # 出牌成功 → 清空连续失败计数（用户 12-16 死循环保护）
                self._pdk_fail_key = None
                self._pdk_fail_key_cnt = 0
                self._emit_log("INFO", "跑得快：出牌成功，问询下家")
                self._acted_this_step = True
                self._pdk_record_play(picks)
                # **手牌出完 → 本局结束**（用户 11-12 需求2：
                # 「跑得快对局结束标志：1 家手牌出完」）。
                # 原来出完牌只是继续问询下家，没人判定结束 →
                # 三台一直在牌局里空转（实测 12:41 机器人2 出完 7♦ 后
                # 只有它自己察觉进了结算，其他机还在问询）。
                self._pdk_check_finished(len(cards) - len(picks))
                self._notify_siblings()
            else:
                # **出牌未生效 → 检查当前实际提起的牌**（用户 11-13）：
                # 可能提到非候选牌（漏点/错点/上一次残留提起）。
                # 用控件树的 y 坐标差异精确识别哪些牌被提起了：
                #   未提起 y=0.8385，已提起 y=0.8051（实测）
                self._pdk_diagnose_raised(picks, cards)
                self._bump_fail("pdk_play")
            return None
        except Exception as e:
            logger.debug("[跑得快] 出牌流程异常：%s", e)
            return None

    @staticmethod
    def _pdk_card_name(suit: str, rank: int) -> str:
        """(suit, rank) → 可读名字。

        注意 rank 是**牌力值**：2 的牌力是 15，显示成「2」；
        A 的牌力 14 显示「A」。之前漏了 15→"2" 的映射，
        日志里出现了「15♠」（实测 17:44）。
        """
        suit_ch = {"S": "♠", "H": "♥", "D": "♦", "C": "♣"}.get(suit, suit)
        rank_ch = {15: "2", 14: "A", 13: "K", 12: "Q", 11: "J",
                   10: "10"}.get(rank, str(rank))
        return "%s%s" % (rank_ch, suit_ch)

    def _pdk_check_finished(self, left_after: int) -> None:
        """出牌后检查本局是否结束（用户 11-12 需求2）。

        跑得快的结束标志：**任意一家手牌出完**。

        Args:
            left_after: 本次出牌后我方剩余手牌数
        """
        try:
            if left_after > 0:
                return
            self._emit_log(
                "INFO", "跑得快：本机手牌已出完 → 本局结束，通知全场停止出牌")
            # **新一局 → 清空牌型禁用表**（用户 12-17）
            try:
                self._pdk_clear_banned("新一局")
            except Exception:
                pass
            # 新一局 → 清空手牌数上报（下家张数重新开始记）
            try:
                _sch_hc = getattr(self, "scheduler", None)
                if _sch_hc is not None:
                    _sch_hc.pdk_clear_hand_counts()
            except Exception:
                pass
            sch = getattr(self, "scheduler", None)
            if sch is not None:
                # 标记本局结束：让所有机器人停止出牌问询，转结算流程
                try:
                    sch.pdk_mark_finished(getattr(self.robot, "id", ""))
                except Exception:
                    pass
                try:
                    # **跑得快不要进重开局状态机**（用户 12-17）：
                    # `begin_restart()` 会把 phase 设成 `check`，等一个
                    # **没有设备的调查员**来判界面类型；跑得快没这条链路
                    # → 三台永远空转在「阶段=check」，新一局开打了也不管
                    # （实测 17:21 卡死 8 分钟）。麻将仍走老流程。
                    if not self._is_card_game() and not sch.is_restart_mode():
                        sch.begin_restart(self.robot.id)
                except Exception:
                    pass
                try:
                    sch.notify_check()
                except Exception:
                    pass
        except Exception as e:
            logger.debug("[跑得快] 结束判定异常：%s", e)

    def _pdk_player_count(self) -> int:
        """本局**实际参与对局**的人数（用户 12-16）。

        = 绑定了模拟器的机器人数（不含待命区/调查员）。
        原来用 `scheduler._exec` 长度 —— 那是"执行区机器人数"，
        调查员/待命区会混进来 → 2 人局被当成 3 人局。
        """
        try:
            _mgr = getattr(self.scheduler, "manager", None) or \
                getattr(self, "manager", None)
            _pc = 0
            if _mgr is not None:
                for _r in (getattr(_mgr, "_robots", {}) or {}).values():
                    if getattr(_r, "emulator_indexes", None):
                        _pc += 1
            if not _pc:
                _pc = len(list(getattr(self.scheduler, "_exec", []) or []))
            return int(_pc) or 3
        except Exception:
            return 3

    def _pdk_last_from_desk(self, root=None):
        """从**桌面控件**读取上家出的牌，返回 Play 对象；无则 None（首出）。

        用户规则（11-13）：接牌不看机器人自己的决策记录，
        而是读控件里实际上桌的牌：
          · 3 人局：先看**左家**（desktop/left/single），没出再看**右家**
          · 2 人局：看 **right**（唯一对手）
        以 `poco_game_provider.pdk_last_play_on_desk()` 的实现为准
        （`order = ["right"] if 人数<=2 else ["left","right"]`）。
        **旧注释写的「2 人局看对家 down」是错的**：down 是本家位，
        读它只会读到自己的牌（用户 12-17 更正）。
        """
        try:
            from robot.engine import pdk_cards as _pdk
            poco = getattr(self, "poco_game", None)
            if poco is None:
                return None
            if root is None:
                root = poco._dump()
            if not root:
                return None
            # 人数：实际参与对局的机器人数（用户 12-16）
            _pc = self._pdk_player_count()
            side, cards = poco.pdk_last_play_on_desk(
                root, player_count=max(2, _pc))
            if not cards:
                return None
            play = _pdk.identify([(s, r) for s, r, _t in cards])
            if play is None:
                self._emit_log_throttled(
                    "WARN", "跑得快：桌面 %s 的牌无法识别成合法牌型：%s"
                    % (side, [(s, r) for s, r, _t in cards]),
                    key="pdk_desk_bad", interval=4.0)
                return None
            return play
        except Exception as e:
            logger.debug("[跑得快] 读桌面出牌异常：%s", e)
            return None

    def _pdk_play_desc(self, play) -> str:
        """Play 的可读描述（异常安全）。"""
        try:
            from robot.engine import pdk_cards as _pdk
            return _pdk.describe(play)
        except Exception:
            return str(play)

    # ---- 跑得快：牌型禁用表（用户 12-17，防「同一手反复重试」死循环）----
    #
    # 背景：triple1 曾出现 11 次尝试 0 次成功 —— 游戏直接拒绝，
    # 表现为「点击没生效」，每轮都重新选中同一个非法牌型 → 整局卡死。
    # 规则（对齐参考实现 `AI_robot/_me.py:327-330`、`_run.py:502-511`）：
    #   · 同一牌型连续失败 **2** 次 → 本次对局内禁用该牌型；
    #   · 出牌成功 → 失败计数清零；
    #   · **首出（自由出牌）/ 新一局 → 清空禁用表**（否则会死锁）。
    _PDK_BAN_LIMIT = 2

    def _pdk_banned(self):
        """当前被禁用的牌型集合。"""
        try:
            return set(getattr(self, "_pdk_banned_kinds", None) or ())
        except Exception:
            return set()

    def _pdk_note_play_ok(self) -> None:
        """出牌成功 → 连续失败计数清零。"""
        self._pdk_fail_kind = None
        self._pdk_fail_n = 0

    def _pdk_note_play_fail(self, kind: str) -> None:
        """出牌失败 → 同一牌型连续 2 次即禁用该牌型。"""
        if not kind:
            return
        try:
            if getattr(self, "_pdk_fail_kind", None) == kind:
                self._pdk_fail_n = int(getattr(self, "_pdk_fail_n", 0)) + 1
            else:
                self._pdk_fail_kind, self._pdk_fail_n = kind, 1
            if self._pdk_fail_n >= self._PDK_BAN_LIMIT:
                _b = set(getattr(self, "_pdk_banned_kinds", None) or ())
                _b.add(kind)
                self._pdk_banned_kinds = _b
                self._pdk_fail_kind, self._pdk_fail_n = None, 0
                from robot.engine.pdk_cards import KIND_NAMES
                self._emit_log(
                    "WARN",
                    "跑得快：牌型「%s」连续失败 %d 次 → 本次禁用，换别的出法"
                    % (KIND_NAMES.get(kind, kind), self._PDK_BAN_LIMIT))
        except Exception:
            pass

    def _pdk_clear_banned(self, reason: str = "") -> None:
        """清空禁用表（首出 / 新一局时调用）。"""
        try:
            if getattr(self, "_pdk_banned_kinds", None):
                self._emit_log(
                    "INFO", "跑得快：清空牌型禁用表（%s）"
                    % (reason or "首出"))
        except Exception:
            pass
        self._pdk_banned_kinds = set()
        self._pdk_fail_kind = None
        self._pdk_fail_n = 0

    def _pdk_note_next_side(self, last_side, next_side) -> None:
        """记录「上家在哪一侧 → 下家在哪一侧」，**变化时**打 [学习] 日志。

        座位顺序不固定（房间重排/掉线重进都会换位），所以下家不能硬编码成
        right：上家在 left 时下家在 right，反之亦然。这里只做「变化可见」，
        方便日志核对（对齐参考实现 `AI_robot/_run.py:395-417` 的 [学习] 行）。
        """
        if not last_side:
            return
        _key = "%s>%s" % (last_side, next_side or "")
        if getattr(self, "_pdk_side_key", None) == _key:
            return
        self._pdk_side_key = _key
        try:
            # 注意：上家在哪一侧**本来就会随着"谁刚出牌"来回变**
            # （上家是 left 时下家就是 right，反之亦然），这不是"座位刷新"。
            # 原来写成【学习】+（座位已刷新）会被误读成下家判定在横跳，
            # 这里改成中性措辞并加节流（用户 12-17）。
            self._emit_log_throttled(
                "INFO",
                "跑得快：桌面判位 上家=%s 侧 → 下家=%s 侧"
                % (last_side, next_side or "?"),
                key="pdk_side_note", interval=15.0)
        except Exception:
            pass

    def _pdk_choose_play(self, cards, last):
        """选择要出的牌（**最小代价策略**，用户 11-13 第①②点）。

        Args:
            cards: [(suit, rank, tex, (x,y)), ...]（rank 已是牌力值，2=15）
            last: 上一手的 Play 对象，或 None（本机首出）

        Returns: [(suit, rank), ...]；返回空表示接不上（需点「不要」）

        算法（`robot/engine/pdk_strategy.py`）：
          1. `enumerate_moves()` 枚举所有合法出牌组合（按牌型模板）
          2. `evaluate()` 给每个候选打分，选**代价最低**的：
             · 出牌后剩余手牌的**手数**越少越好（核心）
             · 一次走的张数越多越好
             · 能压过的牌里**点数越小越好**（保留大牌）
             · 拆散顺子/连对/三张 → 惩罚
             · 残局（对手剩牌 ≤2）→ 反而要出大牌压死，别被关门
        """
        # **首出（自由出牌）→ 清空牌型禁用表**（用户 12-17）：
        # 否则某个牌型在上一段接牌里被禁用后，首出时还禁着就可能无牌可出
        # 而卡死。只在「上一手不是首出」→「这次是首出」的跃迁时清一次，
        # 避免首出失败时被反复清表 → 又回到死循环。
        if last is None and not getattr(self, "_pdk_was_lead", False):
            self._pdk_clear_banned("首出")
        self._pdk_was_lead = (last is None)
        # **项目隔离（步骤 5a，用户 01-01）**：优先走 handler
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "choose_play"):
                _r = _h.choose_play(_HCtx(self), cards, last)
                if _r is not None:
                    return _r
        except Exception as _e:
            logger.debug("[项目隔离] choose_play 回落：%s", _e)
        try:
            from robot.engine import pdk_cards as _pdk
            from robot.engine import pdk_strategy as _strat
            from robot.engine import pdk_moves as _mv
            if not cards:
                return []
            hand = [(c[0], c[1]) for c in cards]

            # 评估上下文：对手剩牌数 + 记牌器（第③④点）
            ctx = {"my_count": len(hand), "banned": self._pdk_banned()}
            try:
                poco = getattr(self, "poco_game", None)
                if poco is not None:
                    root = poco._dump()
                    cnt = poco.pdk_opponent_counts(root) or {}
                    opp = [v for k, v in cnt.items() if k != "down"]
                    if opp:
                        ctx["opp_min_count"] = min(opp)
                    # 下家剩牌数（用户 12-02）：下家 = right
                    # **2 人局回退**（用户 12-16）：2 人局时下家同时也是
                    # 上家（唯一对手），其剩牌数可能只显示在 left 上 →
                    # 原来只读 right，取不到就不设 next_count →
                    # 「下家剩1张必出最大」硬规则失效 → 打出小牌放对手走。
                    try:
                        _n_right = cnt.get("right")
                        _n_left = cnt.get("left")
                        _pc_n = self._pdk_player_count()
                        if _n_right is not None and int(_n_right) > 0:
                            ctx["next_count"] = int(_n_right)
                        elif _pc_n <= 2 and _n_left is not None:
                            ctx["next_count"] = int(_n_left)
                            if int(_n_left) <= 1:
                                self._emit_log_throttled(
                                    "INFO",
                                    "跑得快：2人局下家(=上家)剩%d张 "
                                    "→ 按硬规则必须出最大"
                                    % int(_n_left),
                                    key="pdk_next_bidan", interval=3.0)
                        elif _n_right is not None:
                            ctx["next_count"] = int(_n_right)
                    except Exception:
                        pass
                    # 记牌器 = 另外两家的手牌分布（各自视角）
                    rec = poco.pdk_recorder(root) or {}
                    if rec:
                        ctx["recorder"] = rec
                        try:
                            from robot.engine.pdk_phase import (
                                describe_recorder, game_phase, PHASE_NAMES)
                            ph = game_phase(len(hand), ctx.get("opp_min_count"))
                            self._emit_log(
                                "INFO", "跑得快：阶段=%s 我方%d张 对手最少%d张 "
                                "剩牌数[l=%s r=%s d=%s] 下家next_count=%s 记牌器[%s]"
                                % (PHASE_NAMES.get(ph, ph), len(hand),
                                   ctx.get("opp_min_count", -1),
                                   cnt.get("left"), cnt.get("right"),
                                   cnt.get("down"),
                                   ctx.get("next_count", "未设"),
                                   describe_recorder(rec)))
                        except Exception:
                            pass
            except Exception:
                pass

            play = _strat.choose_move(hand, last, ctx)
            if play is None:
                return []
            # 记录候选与决策依据（便于排查）
            try:
                top = _strat.rank_moves(hand, last, ctx, top=3)
                if top:
                    self._emit_log(
                        "INFO", "跑得快：候选 %s；选定 %s（%s）"
                        % (_mv.summarize([m for _s, m in top]),
                           _pdk.describe(play),
                           "首出" if last is None
                           else "压过 " + _pdk.describe(last)))
            except Exception:
                self._emit_log(
                    "INFO", "跑得快：选定 %s" % _pdk.describe(play))
            return [(c["suit"], c["rank"]) for c in play.cards]
        except Exception as e:
            logger.debug("[跑得快] 选牌异常：%s", e)
            return []

    def _pdk_toggle_cards(self, picks, cards, raise_up=True) -> int:
        """点击牌面以提起/放回（提起=点一下，再点一下取消）。

        **返回成功点击的张数**（用户 12-16）：原来返回 None 且
        `pos is None` 时静默 `continue` → 调用方无法判断"到底点没点"，
        导致「提不起 → 补点 → 还提不起」的无日志死循环。
        """
        n_ok = 0
        try:
            em_index = self._primary_emulator_index()
            if em_index is None:
                self._emit_log_throttled(
                    "ERROR", "跑得快：无可用模拟器索引，无法提牌",
                    key="pdk_no_em", interval=8.0)
                return 0
            want = {(s, r) for s, r in picks}
            n_pos_none = 0
            for suit, rank, _tex, pos in cards:
                if (suit, rank) not in want:
                    continue
                if pos is None:
                    n_pos_none += 1
                    continue
                if self._click_at(em_index, pos[0], pos[1], times=1,
                                  device_coord=True):
                    n_ok += 1
                time.sleep(0.12)
            if n_pos_none:
                self._emit_log_throttled(
                    "WARN",
                    "跑得快：%d 张候选牌无坐标（屏幕尺寸未知/控件未渲染）"
                    % n_pos_none,
                    key="pdk_pos_none", interval=8.0)
        except Exception as e:
            logger.debug("[跑得快] 提牌异常：%s", e)
        return n_ok

    def _pdk_diagnose_raised(self, picks, cards) -> None:
        """出牌未生效时，检查**当前实际提起了哪些牌**（用户 11-13）。

        目的：出牌失败通常是提牌有误 —— 可能
          · 漏点了候选牌
          · 多点了非候选牌
          · 上一次失败残留的提起没清干净

        处理：按实际提起状态**精确纠正**
          · 候选外的牌 → 点一下放回
          · 候选内但没提起的 → 补点提起
        然后下一轮重新尝试出牌。

        Args:
            picks: 本次**应该**出的牌 [(suit, rank), ...]
            cards: 出牌前的手牌快照（含坐标）
        """
        try:
            poco = getattr(self, "poco_game", None)
            em_index = self._primary_emulator_index()
            if poco is None or em_index is None:
                return
            root = poco._dump()
            raised = poco.pdk_raised_cards(root) or []
            want = set((s, r) for s, r in picks)
            got = set((s, r) for s, r, _t, _c in raised)
            if not got and not want:
                return

            extra = got - want          # 提起了不该提的
            missing = want - got        # 该提的没提
            nm = self._pdk_card_name

            # **检测失灵时不要乱点**（用户 12-17）：手牌 ≤2 张又没读到任何
            # 提起状态 → 分不清该"补点"还是该"放回"，此时再点一下只会把
            # 已经提起的牌放回去（实测 16:09 机器人1 手牌 A♥ K♣ 就是这样
            # 越修越坏）。宁可这一轮不纠正，交给下面的连败保护收尾。
            if not got and len(cards) <= 2:
                self._emit_log_throttled(
                    "WARN",
                    "跑得快：手牌仅 %d 张，提起状态无法判定 → 本轮不纠正"
                    % len(cards),
                    key="pdk_raised_blind", interval=8.0)
                return

            # **死循环保护**（用户 12-16）：同一组候选牌连续失败 N 次
            # 说明点击/检测本身坏了（如模拟器没连 adb → 点击静默失败，
            # 或"提起状态正确但出牌未生效"），再重试也只会刷屏。
            # 放在所有分支之前 —— 保证任何一种失败路径都会被拦住。
            _key = tuple(sorted(want))
            _cnt = int(getattr(self, "_pdk_fail_key_cnt", 0) or 0)
            if getattr(self, "_pdk_fail_key", None) == _key:
                _cnt += 1
            else:
                _cnt = 1
            self._pdk_fail_key = _key
            self._pdk_fail_key_cnt = _cnt
            if _cnt >= 3:
                self._emit_log(
                    "ERROR",
                    "跑得快：同一组牌 %s 连续 %d 次出牌失败（提起状态=%s，"
                    "缺失=%s），停止重试——请检查模拟器是否已连接 adb / "
                    "点击是否生效 / 该牌型是否被规则拒绝"
                    % (" ".join(nm(s, r) for s, r in picks), _cnt,
                       " ".join(nm(s, r) for s, r, _t, _c in raised) or "无",
                       " ".join(nm(s, r) for s, r in missing) or "无"))
                self._pdk_fail_key = None
                self._pdk_fail_key_cnt = 0
                # 取消所有提起，避免残留
                self._pdk_toggle_cards(
                    [(s, r) for s, r, _t, _c in raised], cards,
                    raise_up=False)
                # **恢复动作**：点「要不起/不要」让回合推进，
                # 否则下一轮还会重复同一组牌 → 只是把死循环放慢。
                try:
                    _pb = poco.pdk_cannot_button(root) or \
                        poco.pdk_pass_button(root)
                    if _pb is not None and self._click_at(
                            em_index, _pb[0], _pb[1], times=1,
                            device_coord=True):
                        self._emit_log(
                            "INFO", "跑得快：已点「要不起」释放本轮")
                        self._pdk_clear_pending()
                        self.scheduler.notify_check()
                except Exception:
                    pass
                return

            if not extra and not missing:
                # 提起状态完全正确，但仍出不去 → 多半是牌型不被游戏接受
                self._emit_log(
                    "WARN", "跑得快：提起状态正确但出牌未生效，"
                            "可能牌型不符合规则（%s），取消提起后重新决策"
                            "（第 %d 次）"
                    % (" ".join(nm(s, r) for s, r in picks), _cnt))
                self._pdk_toggle_cards(picks, cards, raise_up=False)
                return

            if extra:
                self._emit_log(
                    "WARN", "跑得快：发现提起了**非候选牌** %s，已点回"
                    % " ".join(nm(s, r) for s, r in extra))
            if missing:
                self._emit_log(
                    "WARN", "跑得快：候选牌 %s 未提起，补点提起（第 %d 次）"
                    % (" ".join(nm(s, r) for s, r in missing), _cnt))

            # 坐标索引：从出牌前快照里取
            pos_map = {}
            for suit, rank, _tex, pos in cards:
                pos_map.setdefault((suit, rank), pos)

            # ① 多余的提起 → 点一下放回
            for key in extra:
                pos = pos_map.get(key)
                if pos is None:
                    continue
                self._click_at(em_index, pos[0], pos[1], times=1,
                               device_coord=True)
                time.sleep(0.12)

            # ② 缺少的提起 → 补点提起
            for key in missing:
                pos = pos_map.get(key)
                if pos is None:
                    continue
                self._click_at(em_index, pos[0], pos[1], times=1,
                               device_coord=True)
                time.sleep(0.12)
        except Exception as e:
            logger.debug("[跑得快] 提牌诊断异常：%s", e)

    def _pdk_select_and_play(self, picks, cards) -> bool:
        """提牌 → 点【出牌】→ 失败则**重读状态按新坐标重试一次**。

        逐条对齐 `AI_robot/_run.py` 的 `select_and_play()`（3/3 批移植）：
        把原来散在 `projects/pdk.py` 里的「提牌 / 点出牌 / 失败重试」
        收敛成**一个入口**，避免各处重复且顺序不一致。

        失败重试为什么必须重读控件树：连续出牌时上一手的落牌动画还没结束、
        牌桌布局还在动 → 提牌点到的是**旧坐标** → 没提起 → 出牌无效。

        Returns: 是否出牌成功
        """
        try:
            self._pdk_toggle_cards(picks, cards, raise_up=True)
            if self._pdk_click_play():
                return True
            # 等一拍，让落牌动画结束、布局稳定
            time.sleep(1.2)
            poco = getattr(self, "poco_game", None)
            if poco is None:
                return False
            root2 = poco._dump()
            cards2 = poco.pdk_hand_cards(root2) or []
            st2 = poco.pdk_state(root2)
            if not cards2 or st2 not in ("lead", "follow"):
                return False
            # 先把上一手残留的提起放回去，避免叠加成"多选"
            try:
                raised = poco.pdk_raised_cards(root2) or []
                if raised:
                    self._pdk_toggle_cards(
                        [(s, r) for s, r, _t, _c in raised], cards2,
                        raise_up=False)
                    time.sleep(0.2)
            except Exception:
                pass
            self._emit_log_throttled(
                "INFO", "跑得快：出牌未生效 → 重读状态后按新坐标重试一次",
                key="pdk_retry_fresh", interval=4.0)
            self._pdk_toggle_cards(picks, cards2, raise_up=True)
            return bool(self._pdk_click_play())
        except Exception as e:
            logger.debug("[跑得快] 提牌/出牌异常：%s", e)
            return False

    def _pdk_click_play(self) -> bool:
        """点【出牌】并验证是否成功（出牌按钮消失即成功）。"""
        try:
            poco = getattr(self, "poco_game", None)
            em_index = self._primary_emulator_index()
            if poco is None or em_index is None:
                return False
            root = poco._dump()
            pb = poco.pdk_play_button(root)
            if pb is None:
                self._emit_log("WARN", "跑得快：未找到「出牌」按钮")
                return False
            # **记录点击有没有真的送出去**（用户 12-17）：
            # 设备未连接 adb 时 `_click_at()` 直接返回 False（点击根本没发出），
            # 这跟「点击发出去了但游戏拒绝这手牌」是两回事 —— 前者不能计入
            # 牌型禁用表，否则 adb 一抖动就把单张/对子/三张全禁掉。
            self._pdk_click_sent = bool(self._click_at(
                em_index, pb[0], pb[1], times=1, device_coord=True))
            time.sleep(0.5)
            # 验证：出牌按钮是否消失
            for _ in range(4):
                r2 = poco._dump()
                if poco.pdk_play_button(r2) is None:
                    return True
                time.sleep(0.4)
            return False
        except Exception as e:
            logger.debug("[跑得快] 点出牌异常：%s", e)
            return False

    def _pdk_last_play(self):
        """取**全场最近一手牌**（Play 对象），用于判断本机能否接牌。

        **必须从 scheduler 取**（用户 11-12）：扑克接牌是跨机器人的，
        上家出完牌后下家要能拿到"上一手是什么牌型"。
        原来存在 RobotLoop 自己的属性上，各机互不可见 →
        三台都判「首出」乱出牌（实测 17:44）。

        · 返回 None  → 本轮所有人都「不要」，本机首出（任意合法牌型）
        · 返回 Play  → 接牌，必须同型且更大（或炸弹）
        """
        try:
            sch = getattr(self, "scheduler", None)
            if sch is None:
                return None
            return sch.pdk_last_play()
        except Exception:
            return None

    def _pdk_record_play(self, picks) -> None:
        """记录本机打出的牌型到**全局**，供下家判断接牌。"""
        try:
            from robot.engine import pdk_cards as _pdk
            play = _pdk.identify([(s, r) for s, r in picks])
            if play is None:
                self._emit_log("WARN", "跑得快：出牌牌型无法识别，跳过记录")
                return
            sch = getattr(self, "scheduler", None)
            if sch is not None:
                sch.pdk_set_last_play(play, getattr(self.robot, "id", ""))
                sch.pdk_reset_pass()
            self._emit_log("INFO", "跑得快：本机出牌 %s（已通知全场）"
                           % _pdk.describe(play))
        except Exception as e:
            logger.debug("[跑得快] 记录出牌异常：%s", e)

    def _pdk_clear_pending(self) -> None:
        """点「不要」后：累计一次「不要」，上一手牌保持不变。"""
        try:
            sch = getattr(self, "scheduler", None)
            if sch is not None:
                # 带上 robot_id：调度器用它**学习下家**
                # （X 出牌后第一个点「不要」的人就是 X 的下家，用户 12-17）
                n = sch.pdk_add_pass(getattr(self.robot, "id", "") or "")
                self._emit_log(
                    "INFO", "跑得快：本机「不要」（本轮已连续 %d 次不要）" % n)
        except Exception:
            pass

    def _poco_settlement_guard(self) -> bool:
        """**兜底保障**：界面实际存在结算类按钮就直接点（用户 11-17）。

        为什么要这个（实测 13:05 卡死）：
          机器人2 在 check 阶段误判"已是牌局中"→ 结束重开局流程，
          之后没有任何流程再叫它点「继续游戏」→ 界面停在结算面板 2 分钟，
          而检查员（机器人1）一直在等它。

        本方法在任何流程之外做一次最低成本的检查：
          若 Poco 控件树里**实际能定位到**结算类按钮，就点它。
          识别不到就什么都不做（严格遵守"识别到才点"）。

        Returns: True 表示本轮已处理（调用方应结束 step）
        """
        if not (self._use_poco and self.poco_game is not None):
            return False
        try:
            poco = self.poco_game
            root = poco._dump()
            if not root:
                return False
            scr = poco.detect_screen(root)
            # 只处理明确是结算类的界面
            if scr == self.SCREEN_SETTLE_CONTINUE:
                if poco.button_center("继续游戏", root=root) is not None:
                    # **走兜底说明重开局状态机没生效**（用户 12-21）：
                    #   `is_restart_mode()` 为 False（多半是某台
                    #   `_looks_like_playing_now()` 误判"已回牌局"提前
                    #   `finish_restart`）→ 若只单机点击，其他台各自兜底、
                    #   阶段无人推进，就会反复出现「兜底：界面有继续游戏按钮」。
                    #   这里强行重入状态机（force 绕过 8 秒防抖），
                    #   让 `_step_restart()` 按阶段接管后续推进。
                    try:
                        if not self.scheduler.is_restart_mode():
                            self.scheduler.begin_restart(
                                self.robot.id, force=True)
                            self._emit_log(
                                "INFO",
                                "兜底：重开局状态机已退出但界面仍是结算 → "
                                "重新进入重开局流程")
                    except Exception as _e_re:
                        logger.debug("[兜底] 重入重开局异常：%s", _e_re)
                    self._emit_log(
                        "INFO", "兜底：界面有「继续游戏」按钮 → 点击")
                    if self._click_other_button("jixuyouxi", "继续游戏"):
                        self._continue_done = True
                        try:
                            self.scheduler.mark_continue_done(self.robot.id)
                        except Exception:
                            pass
                        return True
            elif scr == self.SCREEN_BIGSETTLE_INVITE:
                if poco.button_center("同意", root=root) is not None:
                    self._emit_log("INFO", "兜底：界面有「同意」按钮 → 点击")
                    if self._click_other_button("tongyi", "同意"):
                        try:
                            self.scheduler.mark_agree_done(self.robot.id)
                        except Exception:
                            pass
                        return True
            elif scr == self.SCREEN_SETTLE_JIESUAN:
                # **大局结算（「结算」按钮）**（用户 12-16 实测 14:10 卡死）
                #
                # 原来这里只处理「继续游戏」「同意」，**漏了「结算」** →
                # 机器人把大局结算界面当成牌局：把结算面板里展示的胡牌
                # 读成「5 副露 0 张手牌」（条6x3 x5），于是每步都判
                # 「手牌 0 张，本轮不决策」→ 死循环刷屏，谁也不点【结算】。
                # 三台同时卡在「您赢了 / 结算」界面 5 分钟以上。
                #
                # 正确做法不是各台乱点，而是走既有重开局流程：
                #   ① 上报界面（调查员汇总用）
                #   ② 不在重开局模式就先 begin_restart
                #   ③ 检查员无设备（调查员）时由本机推进 check→settle
                #      （v1.5.71 的 _checker_has_no_device 逻辑）
                #   ④ 本轮直接结束，别再当牌局识别
                if poco.button_center("结算", root=root) is not None:
                    sch = getattr(self, "scheduler", None)
                    try:
                        if sch is not None:
                            sch.report_screen(self.robot.id, scr)
                            if not sch.is_restart_mode():
                                sch.begin_restart(self.robot.id)
                            if self._checker_has_no_device(sch):
                                sch.checker_found_settle(self.robot.id)
                    except Exception as _e:
                        logger.debug("[兜底] 推进结算流程失败：%s", _e)
                    self._emit_log_throttled(
                        "INFO",
                        "兜底：界面有「结算」按钮 → 上报并推进重开局流程",
                        key="settle_guard_jiesuan", interval=8.0)
                    return True
            return False
        except Exception as e:
            logger.debug("[兜底] 结算界面检查异常：%s", e)
            return False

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

    def _expected_meld_count_for(self, hand_n: int) -> int:
        """由实测手牌张数反推应有的副露组数。

        副露对手牌的影响（用户确认的规则）：
            碰   −3
            暗杠 −3   （4 张摊开，再从牌堆补摸 1 张）
            明杠 −2   （用别人打出的牌杠）
            补杠  0   （在原来碰的牌上补第 4 张：副露组数不变、手牌也不变）

        每组副露大致让手牌少 3 张（明杠少 2 张）。
        这里用「14 - 实测张数」反推组数，取最接近的整数。
        """
        try:
            delta = max(0, 14 - int(hand_n))
            return max(0, int(round(delta / 3.0)))
        except Exception:
            return len(self._melds)

    def _check_stage_progress(self) -> None:
        """检查全局阶段等待进度（用户 16:40）。

        ① 已收齐 → 通知全部机器人进入下一阶段
        ② 2 秒未上报 → 通知对应机器人（催一次，不重复催）
        """
        sch = getattr(self, "scheduler", None)
        if sch is None or not hasattr(sch, "stage_name"):
            return
        try:
            name = sch.stage_name()
            if not name:
                return
            # ① 已收齐 → **只有检查员**宣布（用户 17:19 第 3 点）
            #    其余机器人只等通知，不要每台都打印一次 + notify
            if sch.stage_all_reported():
                if self._am_checker():
                    self._emit_log(
                        "INFO", "阶段 %s 已收齐（%d/%d），检查员通知全部机器人"
                                "进入下一阶段"
                        % (name, sch.ready_total(), sch.ready_total()))
                    # **收齐 → 进入对局流程**（用户 17:19 第 1 点）
                    self._enter_game_flow_after_stage(name)
                    try:
                        sch.notify_check()
                    except Exception:
                        pass
                else:
                    self._emit_log_throttled(
                        "INFO", "阶段 %s 已收齐，等待检查员通知进入下一阶段"
                        % name, key="stage_done_wait", interval=8.0)
                return
            # ② 超时未上报 → 通知对应机器人
            #
            # 推送的是**明确动作**（用户 16:56），不是"检查是否完成"——
            # 后者不是可执行动作，机器人收到必然失败、白跑一趟。
            stale = sch.stage_stale(timeout=2.0)
            if stale:
                _act, _ctx = self._stage_expected_action(name)
                self._emit_log(
                    "INFO", "阶段 %s：%d 个机器人 2 秒未上报，通知它们：%s"
                    % (name, len(stale), _ctx))
                for rid in stale:
                    try:
                        sch.push_robot_task(rid, _act, None, _ctx)
                    except Exception:
                        pass
        except Exception as e:
            logger.debug("[阶段等待] 检查进度失败：%s", e)

    def _enter_game_flow_after_stage(self, stage_name: str) -> None:
        """阶段收齐 → 进入对局流程（游戏中）。

        用户需求（17:19 第 1 点）："全体就绪后，应该进入对局流程（游戏中）"。

        做法：
            · 结束重开局流程（恢复问询）
            · 清空「已上报」标记（下一阶段可重新上报）
            · 广播全局状态 = 游戏中
            · 清空本机的「已上报」标记，允许后续重新上报
        """
        try:
            sch = getattr(self, "scheduler", None)
            if sch is not None:
                # 结束重开局流程 → 恢复正常问询
                try:
                    if sch.is_restart_mode():
                        sch.finish_restart("阶段 %s 收齐，进入对局流程" % stage_name)
                except Exception as e:
                    logger.debug("[阶段等待] 结束重开局失败：%s", e)
                # 阶段结束 → 清空阶段状态
                try:
                    if hasattr(sch, "end_stage"):
                        sch.end_stage()
                except Exception:
                    pass
                # **广播全局状态 = 游戏中（细分）**（用户 12-01）：
                #   出牌者（上次成功出牌的人）→ "游戏中·问询阶段"
                #   其他机器人                 → "游戏中·等待问询"
                try:
                    _asker = ""
                    try:
                        _asker = sch.last_player() or ""
                    except Exception:
                        _asker = ""
                    if _asker:
                        sch.publish_global_phase(
                            sch.PHASE_PLAYING_ASK, _asker)
                        self._emit_log(
                            "INFO",
                            "调查员判定：游戏中 → %s 问询阶段，"
                            "其余机器人等待问询" % _asker)
                    else:
                        sch.publish_global_phase(
                            sch.PHASE_PLAYING,
                            getattr(self.robot, "id", ""))
                except Exception:
                    pass
            # 本机解除「已上报」限制（下一阶段可再上报）
            self._stage_reported_once = False
            try:
                self._continue_done = False
            except Exception:
                pass
            self._emit_log("INFO", "阶段 %s 收齐，进入对局流程（游戏中）"
                           % stage_name)
        except Exception as e:
            logger.debug("[阶段等待] 进入对局流程失败：%s", e)

    def _stage_expected_action(self, stage_name: str):
        """阶段对应的**明确动作**（用户 16:56）。

        Returns: (按钮名, 说明)
        """
        if stage_name == "settle":
            return ("继续游戏", "当前为小局结算界面，需要点击「继续游戏」")
        if stage_name == "ready":
            return ("准备", "当前为准备界面，需要点击「准备」")
        if stage_name == "agree":
            return ("同意", "当前有待同意的邀请，需要点击「同意」")
        return ("继续游戏", "当前为结算界面，需要点击「继续游戏」")

    def _run_pending_task(self) -> bool:
        """执行检查员指派的待办（点自己的按钮）。

        用户需求（16:12）："直接通知未准备那个机器人点击继续游戏/准备，
        而不是再重新检查"。

        Returns: True 表示本轮已处理待办（调用方应结束本轮）。
        """
        sch = getattr(self, "scheduler", None)
        if sch is None or not hasattr(sch, "take_robot_task"):
            return False
        try:
            task = sch.take_robot_task(self.robot.id)
        except Exception:
            return False
        if not task:
            return False
        context = ""
        try:
            if len(task) >= 3:
                label, _dev_idx, context = task[0], task[1], task[2]
            else:
                label, _dev_idx = task[0], task[1]
        except Exception:
            return False

        if context:
            self._emit_log("INFO", "收到检查员通知：%s，需要点击「%s」"
                           % (context, label))
        else:
            self._emit_log("INFO", "收到检查员通知，执行待办：点「%s」" % label)
        tpl_map = {"继续游戏": "jixuyouxi", "准备": "zhunbei",
                   "同意": "tongyi", "再来一局": "zailiayiju",
                   "结算": "jiesuan"}
        tpl = tpl_map.get(label, label)
        ok = False
        try:
            if label == "继续游戏":
                self._grab_snapshot(light=True)
                if self._has_frame() and self._try_continue_button():
                    self._reset_fail("continue")
                    self._finish_continue()
                    ok = True
            elif label == "准备":
                if self._click_other_button("zhunbei", "准备",
                                            region_rect=self._ready_area()):
                    self._ready_done_flag = True
                    try:
                        self.scheduler.mark_ready(self.robot.id)
                        self._ensure_ready_phase()
                        self.scheduler.mark_ready_done(self.robot.id)
                    except Exception:
                        pass
                    ok = True
            else:
                ok = self._click_other_button(tpl, label)
        except Exception as e:
            logger.debug("[待办] 执行「%s」失败：%s", label, e)
        if ok:
            # **上报阶段完成**（用户 16:56：点击继续游戏 → 上报已准备状态）
            try:
                if hasattr(self.scheduler, "report_stage_done"):
                    all_done = self.scheduler.report_stage_done(self.robot.id)
                    self._emit_log(
                        "INFO", "已上报本步完成（%s），本阶段已上报 %d 个"
                        % (label,
                           len(getattr(self.scheduler, "_stage_reported", None) or [])))
                    if all_done:
                        self._emit_log("INFO", "本阶段全部机器人已上报，进入下一阶段")
            except Exception as e:
                logger.debug("[待办] 上报失败：%s", e)
            return True
        self._emit_log("WARN", "待办「%s」未能完成，转入常规流程" % label)
        return False

    def _apply_meld_correction(self) -> bool:
        """处理检查员发来的副露校正通知。

        按用户规则（15:13）重新判断副露类型：
            · 应有组数 **> 操作前组数** → 新增的那组是
              【碰 / 直杠 / 暗杠】，按手牌里同牌张数判断：
                  4 张同牌 → 暗杠
                  3 张同牌 → 直杠
                  2 张同牌 → 碰
            · 应有组数 **== 操作前组数** → 说明是把已碰的牌补成杠
              → 【补杠】（副露组数不变，手牌不变）

        Returns: True 表示做了修正。
        """
        sch = getattr(self, "scheduler", None)
        if sch is None or not hasattr(sch, "take_meld_correction"):
            return False
        try:
            item = sch.take_meld_correction(self.robot.id)
        except Exception:
            return False
        if not item:
            return False
        try:
            expect_count = int(item[0])
        except Exception:
            return False

        cur_count = len(self._melds)
        try:
            hand = list(
                getattr(getattr(self, "_last_snapshot", None), "hand", None) or [])
        except Exception:
            hand = []

        if expect_count > cur_count:
            # 副露组数**增加** → 新增的是碰/直杠/暗杠
            n_new = expect_count - cur_count
            self._emit_log(
                "INFO", "收到检查员副露校正：副露应为 %d 组（现有 %d 组），"
                        "新增 %d 组，重新判断是碰/直杠/暗杠"
                % (expect_count, cur_count, n_new))
            kinds = self._guess_meld_kinds(hand, n_new)
            for kd in kinds:
                self._melds.append(kd)
            self._emit_log(
                "INFO", "副露已按检查员通知补全为 %d 组：%s"
                % (len(self._melds),
                   "、".join("%s%s" % (m.type,
                                        ("/" + str(m.gang_type)) if m.gang_type else "")
                             for m in self._melds)))
            return True

        if expect_count == cur_count and cur_count > 0:
            # 副露组数**没变** → 把已碰的牌补成杠
            self._emit_log(
                "INFO", "收到检查员副露校正：副露组数不变（%d 组），"
                        "判定为补杠" % cur_count)
            last = self._melds[-1]
            try:
                last.type = "gang"
                last.gang_type = "bu"
                self._emit_log("INFO", "最后一个副露改判为补杠")
            except Exception as e:
                logger.debug("[副露校正] 改判补杠失败：%s", e)
            return True

        self._emit_log(
            "INFO", "收到检查员副露校正：应为 %d 组，现有 %d 组，"
                    "暂不调整" % (expect_count, cur_count))
        return False

    def _guess_meld_kinds(self, hand, n_new: int):
        """根据手牌推测新增的 n_new 组副露是什么类型。

        按手牌里同牌张数判断（用户规则）：
            4 张同牌 → 暗杠
            3 张同牌 → 直杠
            2 张同牌 → 碰
        """
        from collections import Counter
        out = []
        try:
            cnt = Counter(hand)
        except Exception:
            cnt = {}
        # 优先用同牌张数多的
        cands = sorted(cnt.items(), key=lambda kv: -kv[1])
        for i in range(max(0, int(n_new))):
            kind = None
            mtype = "pong"
            for kd, n in cands:
                if n >= 4:
                    kind, mtype = kd, "an"
                    break
                if n >= 3:
                    kind, mtype = kd, "ming"
                    break
                if n >= 2:
                    kind, mtype = kd, "pong"
                    break
            if kind is None:
                # 推不出来 → 用已碰牌源兜底
                try:
                    kind = self._meld_tile_kind()
                except Exception:
                    kind = None
                mtype = "pong"
            if kind is None:
                continue
            try:
                m = Meld(type=mtype, kind=kind)
            except Exception:
                continue
            out.append(m)
        return out

    def _fix_meld_by_hand_size(self, hand_n: int) -> bool:
        """用实测手牌张数反推最后一个副露的真实类型，修正成功返回 True。

        副露对手牌的影响（用户确认的规则）：
            碰   −3
            暗杠 −3   （4 张摊开，再从牌堆补摸 1 张）
            明杠 −2   （用别人打出的牌杠）
            补杠  0   **在原来碰的牌上补第 4 张：副露组数不变、手牌也不变**

        副露牌种/类型靠识别判断，识别一错就会让 `expected_hand_size()` 差好几张，
        表现为日志里反复 `手牌 N 张（应为 M 张），本轮不决策`，整局卡死
        （实测 18:58 那次从 18:58:43 卡到 18:59:10）。
        这里按 `14 - hand_n` 反推"总 delta 应该是多少"，再回头修正类型。
        """
        if not self._melds:
            return False
        last = self._melds[-1]
        if last.type != "gang":
            return False

        try:
            need = max(0, 14 - int(hand_n))       # 实测反推需要的总 delta
        except Exception:
            return False
        cur = -sum(m.hand_delta() for m in self._melds)  # 当前记录的总 delta
        if cur == need:
            return False

        # 摘掉最后这条杠之后的总 delta，再分别试三种可能：
        #   判为暗杠 → +3（4 张出去 + 补摸 1 张）
        #   判为明杠 → +2（手上 3 张出去 + 补摸 1 张）
        #   判为补杠 → +0，它是替换原来的碰，副露组数不变、手牌也不变
        base = cur - last.hand_delta()
        if need == base + 3 and last.gang_type != "an":
            last.gang_type = "an"
            action = "暗杠（-3）"
        elif need == base + 2 and last.gang_type != "ming":
            last.gang_type = "ming"
            action = "明杠（-2）"
        elif need == base:
            # 实测比"新增一组副露"多 3 张 → 这个杠根本不新增副露：
            # 补杠是在原来碰的牌上补第 4 张，副露组数与手牌都不变。
            if not self._merge_as_bu_gang():
                return False
            action = "补杠（并入原碰，副露组数不变）"
        else:
            return False

        self._emit_log(
            "WARN", "副露类型按实测手牌校正为 %s，期望手牌 %d 张（实测 %d 张）"
                    % (action, self._expected_hand_size(), hand_n))
        return True

    def _merge_as_bu_gang(self) -> bool:
        """把最后一条杠并入前面那次碰（补杠：副露组数必须保持不变）。"""
        from robot.engine.state import Meld
        if len(self._melds) < 2:
            return False
        last = self._melds[-1]
        idx = None
        # 优先找同牌的碰
        for i in range(len(self._melds) - 2, -1, -1):
            if self._melds[i].type == "pong" and self._melds[i].kind == last.kind:
                idx = i
                break
        # 牌种识别错了就退而取最近的那次碰（补杠必然基于某次碰）
        if idx is None:
            for i in range(len(self._melds) - 2, -1, -1):
                if self._melds[i].type == "pong":
                    idx = i
                    break
        if idx is None:
            return False
        kind = self._melds[idx].kind
        self._melds[idx] = Meld(type="gang", kind=kind, gang_type="bu")
        self._melds.pop()          # 移除刚刚新增的那条杠
        self._emit_log(
            "INFO", "副露合并：%s 的碰升级为补杠（副露仍 %d 组）"
                    % (self._kind_name(kind), len(self._melds)))
        return True

    def _decide_and_execute(self, snapshot) -> Optional[Decision]:
        """决策 + 执行（前半段已完成截图）。"""
        # **计时**（用户 12-10）：覆盖"识别 → 决策 → 执行"全链路
        _t_all = time.time()
        try:
            # 识图模式 hand 已含摸牌，Poco 模式用 hand_with_drawn()
            if self._use_poco:
                hand_n = len(snapshot.hand_with_drawn())
            else:
                hand_n = len(snapshot.hand or [])
        except Exception:
            hand_n = len(snapshot.hand or [])
        # 识别结果：牌名 + 花色可信度（花色由图案结构判定，不依赖模板）。
        # 用户方案（11-10）：显示副露 + 手牌明细：
        #   识别到 2 副露，11 张手牌：副露：3万×3 5筒×3 手牌：1筒 2筒 3筒...
        _fix = list(getattr(snapshot, "fix_melds", None) or [])
        if not _fix:
            # 识图模式副露在内部 _melds（Meld 列表：kind + type）
            for _m in getattr(self, "_melds", None) or []:
                _k = getattr(_m, "kind", None)
                if _k is None:
                    continue
                _t = getattr(_m, "type", "")
                _fix.append((_k, 4 if _t == "gang" else 3))
        _fix_txt = " ".join(
            "%s×%d" % (self._kind_name(k), c) for k, c in _fix) if _fix else "无"
        self._emit_log("INFO", "识别到 %d 副露，%d 张手牌：副露：%s 手牌：%s" % (
            len(_fix), hand_n, _fix_txt, self._describe_hand(snapshot)))

        # ① 先查操作区：有没有 碰/杠/胡 按钮（有则直接单击处理）
        #    探测阶段已处理过就跳过，避免重复检测
        if not getattr(self, "_button_handled", False):
            if self._try_action_button_with_retry():
                self._button_handled = True
                # **操作按钮的日志在 `_try_action_button()` 内点按钮前打**
                # （「检测到操作按钮（碰），点击碰」），这里不再重复打，
                # 否则读起来像"又检测到一次碰牌"（用户 12-21 指出）。
                return None
            # 没有操作按钮 → 按规范继续检测【请出牌】
            self._emit_log_throttled(
                "INFO", "未检测到操作按钮，检测【请出牌】",
                key="ask_no_action_btn", interval=3.0)

        # ② 只有达到期望张数才轮到出牌（碰/暗杠 -3、明杠 -2、补杠 0）。
        expect = self._expected_hand_size()
        if hand_n != expect:
            # **手牌区读不到（0 张）→ 多半已回到「准备」界面**（用户 12-17 实测）
            # 綦江小局结束后停在准备界面（屏幕上有【第1/8局】、hand 路径 0 命中），
            # 三台都判「手牌 0 张（应为 13 张）」→ 空转 5 分钟、0 次点击。
            # 这里直接点【准备】进入下一局，不再走 mismatch 计数。
            if hand_n == 0:
                try:
                    _c = (self.poco_game.button_center("准备")
                          if self.poco_game is not None else None)
                    _em0 = self._primary_emulator_index()
                    if _c is not None and _em0 is not None:
                        if self._click_at(_em0, _c[0], _c[1], times=1,
                                          device_coord=True):
                            self._emit_log(
                                "INFO",
                                "手牌区不可见 → 点【准备】进入下一局")
                            self._hand_mismatch_count = 0
                            return None
                except Exception as _e_rd:
                    logger.debug("[准备] 点击异常：%s", _e_rd)
            if self._fix_meld_by_hand_size(hand_n):
                expect = self._expected_hand_size()
        if hand_n != expect:
            self._hand_mismatch_count = getattr(
                self, "_hand_mismatch_count", 0) + 1
            self._emit_log("INFO", "手牌 %d 张（应为 %d 张，%d 个副露），本轮不决策（连续 %d 次）" % (
                hand_n, expect, len(self._melds), self._hand_mismatch_count))
            # **释放问询权**（实测 09:44 反馈）：手牌数不符时本机出不了牌，
            # 不应一直持有问询权 —— 否则另一个机器人永远无法被问询，
            # 整局卡死。这里释放轮次并通知检查员，让下一个机器人接上。
            try:
                self._release_turn(acted=False)
                sch0 = getattr(self, "scheduler", None)
                if sch0 is not None:
                    sch0.notify_check()
            except Exception:
                pass
            if self._hand_mismatch_count >= 10:
                self._hand_mismatch_count = 0
                self._inspector_rescue(hand_n, expect)
            return None
        self._hand_mismatch_count = 0

        # ③ 刚打完牌、画面还没刷新时不能重复决策。
        #    scrcpy 是 5fps 推流 + 游戏有出牌动画，打完牌立刻截图往往还是旧帧，
        #    手牌会与打牌前完全一致。此时再决策就会把同一张牌再打一次（实测复现）。
        #    14:00 实测：机器人 [2] 屏幕卡住，9 秒内重复打出同一张 6条 共 7 次！
        #    修复：超时从 3 秒延长到 10 秒，并加重复计数防止死循环。
        #
        #    **Poco 模式跳过此校验**（用户 11-10）：Poco 直接读实时控件，
        #    打牌后手牌立即刷新（出牌牌张 -1），不像 scrcpy 推流那样残留旧帧；
        #    且 `_click_with_verify` 已用「出牌牌张是否 -1」前后对比防重复。
        #    这里若仍按整手牌序列比对，摸牌后手牌可能恰好等于上轮出牌前手牌
        #    （打出的牌 == 摸入的牌、牌序相同），会误判「画面未刷新」跳过出牌。
        if (not self._use_poco
                and self._last_discard_sig is not None
                and tuple(snapshot.hand) == self._last_discard_sig
                and (time.time() - self._last_discard_ts) < 10.0):
            # 记录重复次数，超过 5 次则强制跳过更长时间
            self._repeat_count = getattr(self, "_repeat_count", 0) + 1
            skip_msg = "手牌与上次出牌前完全相同（画面未刷新），本轮跳过以免重复出牌"
            if self._repeat_count >= 5:
                skip_msg += "（已连续 %d 次，屏幕可能卡住）" % self._repeat_count
            self._emit_log("INFO", skip_msg)
            return None
        else:
            # 手牌变化了，重置重复计数
            self._repeat_count = 0

        # 只有轮到我方出牌时才需要决策。
        # 非我方回合直接跳过 —— 不做决策、不弹确认框（否则多个机器人会同时弹框）。
        _t_mt2 = time.time()
        my_turn = self._is_my_turn(snapshot)
        _mt2_ms = int((time.time() - _t_mt2) * 1000)
        if not my_turn:
            # **措辞按用户 12-21 规范**：
            #   问询顺序 = 先操作按钮 → 再请出牌 → 都没有 → 通知下家。
            self._emit_log(
                "INFO",
                "未检测到【请出牌】，step结束，通知下家开始问询")
            # 不是本机出牌回合 → 碰/杠后的标记复位
            self._after_meld_turn = False
            # **playing→结算 判定规则②**（用户 12-21）：
            #   未胡牌玩家均被问询、且都无操作、无【请出牌】 → 牌堆摸完
            #   → playing 阶段结束，进入结算阶段。
            try:
                self.scheduler.mark_asked_no_action(self.robot.id)
            except Exception:
                pass
            return None
        self._emit_log("INFO", "检测到【请出牌】，轮到我出牌，开始出牌")
        # **计时**（用户 12-10）：_is_my_turn 在这里也调了一次
        if _mt2_ms >= 100:
            self._emit_log(
                "INFO", "[耗时] _is_my_turn(决策前) 用时 %d ms" % _mt2_ms)

        # 检测到的是碰/杠/胡/吃按钮（而非「请出牌」）：
        # 当前决策引擎只处理出牌与胡牌，这里先明确记录，避免误按出牌逻辑处理
        pending = getattr(self, "_pending_action", None)
        if pending and pending != "discard":
            self._emit_log(
                "INFO", "检测到「%s」按钮（非出牌回合），本轮不出牌；"
                        "如需自动碰/杠/胡请扩展决策引擎" % pending)
            return None

        # 定缺规则优先：手中还有缺门牌时，必须先打缺牌，不能按最优向听选牌。
        # 实测需求：定缺万、手中有 10 张条 + 3 张万 + 1 张筒，必须打万，
        # 有多张万时随机选一张。
        forced = self._forced_que_discard(snapshot)
        _que_forced = forced is not None
        # **计时**（用户 12-10）：定位"识别到手牌 → 打出"之间的耗时
        _t_dec = time.time()
        if _que_forced:
            decision = self._make_que_decision(snapshot, forced)
        else:
            # **荣昌计分上下文**（用户 12-24）：牌堆剩余 + 是否庄家
            #   → 决策引擎据此判断"低分胡可以放弃"（牌堆 >= 20 且庄家）
            _rc_ctx = {}
            try:
                _rc_ctx["deck_count"] = self._read_deck_count()
                _rc_ctx["is_dealer"] = (
                    str((getattr(self.scheduler, "_mj_roles", {}) or {})
                        .get(self.robot.id, "")) == "dealer")
                _rc_ctx["rc_score"] = True
                # **项目隔离**（用户 12-25）：荣昌计分仅荣昌两项目启用
                _rc_ctx["project_id"] = self._project_id()
            except Exception:
                _rc_ctx = {}
            decision = self.decision_engine.decide(
                snapshot, self.rules, self.kb.strategy, _rc_ctx)
        _dec_ms = int((time.time() - _t_dec) * 1000)
        if _dec_ms >= 300:
            self._emit_log(
                "INFO", "[耗时] 决策引擎 decide 用时 %d ms" % _dec_ms)

        # 1) 人工决策库命中：直接采用用户曾经指定的出牌
        #    **打缺牌时不走决策库**（用户 11-11）：定缺后"手中有缺牌必须优先
        #    打缺牌"是强制规则，决策库/人工偏好不能覆盖它，否则定了缺也不打。
        if not _que_forced:
            self._apply_library_decision(decision, snapshot)

        self.decision_history.append(decision)
        if len(self.decision_history) > self.max_history:
            self.decision_history = self.decision_history[-self.max_history:]
        self._emit_decision_log(decision)

        # 2) 人工确认：弹窗等待用户确认或补充
        if self.confirm_mode:
            manual = self._wait_confirm(decision, snapshot)
            if manual == "x":
                # **X 关闭**（用户 11-20，与幺地人一致）：
                # 本轮不执行任何出牌 + 已触发停止
                self._emit_log(
                    "INFO", "麻将【决策确认】X 关闭 → 本轮不出牌")
                return decision
            if manual is not None:
                auto_kind = decision.recommended
                self._override_decision(decision, manual, snapshot)
                self._record_manual(decision, snapshot, auto_kind, manual)

        if _HAS_QT:
            self.decision_signal.emit(decision)
        self._execute(decision, snapshot, my_turn=my_turn)
        # **计时**（用户 12-10）：全链路总耗时（识别→决策→执行）
        _all_ms = int((time.time() - _t_all) * 1000)
        if _all_ms >= 500:
            _pg2 = getattr(self, "poco_game", None)
            _dc = getattr(_pg2, "_dump_count", 0) if _pg2 else 0
            _dt = getattr(_pg2, "_dump_total_ms", 0) if _pg2 else 0
            self._emit_log(
                "INFO", "[耗时] 识别→决策→执行 全链路 %d ms"
                "（Poco dump %d 次 / %d ms）" % (_all_ms, _dc, _dt))
        return decision

    # ------------------------------------------------------------------
    # 人工确认 / 决策库
    # ------------------------------------------------------------------

    def _apply_library_decision(self, decision, snapshot) -> None:
        """决策库命中时，把推荐牌替换为人工指定的牌。"""
        if not self.decision_library:
            return
        if decision.action != "discard":
            return
        hand = list(snapshot.hand or [])
        if len(hand) != 14:
            return
        try:
            kind = self.decision_library.lookup(self.kb.id, hand)
        except Exception:
            return
        if kind is None or kind == decision.recommended:
            return
        self._override_decision(decision, kind, snapshot, source="决策库")

    def _override_decision(self, decision, kind: int, snapshot,
                           source: str = "人工") -> None:
        """把决策的推荐牌改成指定牌，并更新说明。"""
        old_kind = decision.recommended
        decision.recommended = kind
        try:
            name = self._kind_name(kind)
        except Exception:
            name = str(kind)
        old_name = ""
        try:
            old_name = self._kind_name(old_kind) if old_kind is not None else ""
        except Exception:
            old_name = str(old_kind)
        base = decision.reasoning or ""
        decision.reasoning = "%s（%s 改为 %s，原建议 %s）" % (
            base, source, name, old_name or "无")
        decision.metadata = dict(getattr(decision, "metadata", {}) or {})
        decision.metadata["override_source"] = source
        decision.metadata["auto_kind"] = old_kind
        self._emit_log("INFO", "决策修正：按%s改为打出 %s（原建议 %s）"
                       % (source, name, old_name or "无"))

    def _wait_confirm(self, decision, snapshot):
        """阻塞等待主线程弹窗结果。返回人工指定的 kind 或 None。"""
        if decision.action != "discard" or decision.recommended is None:
            return None
        if not _HAS_QT:
            return None
        self._confirm_kind = None
        self._awaiting_confirm = True
        self._confirm_event.clear()
        # 让弹窗能核对"手牌里是否有这张"
        decision.metadata = dict(getattr(decision, "metadata", {}) or {})
        decision.metadata["hand"] = list(snapshot.hand or [])
        try:
            self.confirm_signal.emit(decision, snapshot)
        except Exception as e:
            self._awaiting_confirm = False
            logger.warning("确认信号发送失败：%s", e)
            return None

        # **一直等待**（用户 11-20）：人工确认弹窗超时不再自动执行，
        # 改为无限等待，直到用户确认 / 补充出牌 / X 关闭。
        # （幺地人确认同样是无超时等待。）
        self._confirm_event.wait()
        self._awaiting_confirm = False
        return self._confirm_kind

    def _ydr_wait_confirm(self, stat: dict, round_no: int) -> bool:
        """幺地人统计确认（用户 11-18）——**阻塞等待，无超时**。

        人工确认模式下，点【过】之前调用：弹窗展示统计结果，
        用户点「确认并点过」才返回 True；关窗视为未确认，继续等。

        注意：与麻将的 `_wait_confirm` 不同，这里**不设超时**
        （用户明确要求「必须确认才动」）。
        """
        if not _HAS_QT:
            return True          # 无 Qt 环境不阻断（测试/调试）
        self._ydr_confirm_ok = False
        self._ydr_confirm_event.clear()
        try:
            self.ydr_confirm_signal.emit(dict(stat or {}), int(round_no))
        except Exception as e:
            logger.warning("[幺地人] 确认信号发送失败：%s", e)
            return False
        # 循环等待直到确认（关窗不算确认）
        while not self._stop_requested:
            got = self._ydr_confirm_event.wait(timeout=1.0)
            if got:
                return bool(self._ydr_confirm_ok)
            # 每秒检查一次停止请求，避免停止时卡死
        return False

    def apply_ydr_confirm(self, ok: bool = True, choice=None) -> None:
        """主线程弹窗结束后调用，唤醒工作线程。

        Args:
            ok:     是否确认执行
            choice: **用户手动选的牌** [(suit, rank), ...]
                    （None = 按机器人推荐；用户 12-02 跑得快自定义出牌）
        """
        self._ydr_confirm_ok = bool(ok)
        self._ydr_confirm_choice = choice
        self._ydr_confirm_event.set()

    def invalidate_ydr_actions(self) -> None:
        """**操作权失效**（用户 11-20）：上家操作成功（吃/碰/杀/吐）
        后，本机器人的待确认操作全部失效：
          · 操作确认等待 → 唤醒（按取消处理，不点过）
          · 吃组合选择等待 → 唤醒（不点组合）
        （系统会自动取消操作按钮，本机这轮不再点任何按钮）"""
        self._ydr_confirm_ok = False
        try:
            self._ydr_confirm_event.set()
        except Exception:
            pass
        try:
            self._ydr_chow_choice = -1       # 唤醒吃组合等待（取消）
        except Exception:
            pass

    def _ydr_wait_chow_choose(self, opts, want_pair) -> int:
        """吃组合人工确认：跨线程请求 UI 弹窗，等用户选组索引。

        Returns: 组索引（0起）；-1 = 取消/X 关闭；-2 = 超时。
        """
        import time as _t
        self._ydr_chow_choice = -2
        logger.info("[幺地人] 【dbg】请求吃组合确认弹窗（%d 组）" % len(opts))
        try:
            self.ydr_chow_choose_signal.emit(
                getattr(self.robot, "name", "机器人"), opts, want_pair)
            logger.info("[幺地人] 【dbg】信号已发射")
        except Exception as e:
            logger.warning("[幺地人] 吃组合确认信号失败：%s", e)
            return -2
        _deadline = _t.time() + 120
        while _t.time() < _deadline:
            if getattr(self, "_ydr_chow_choice", -2) != -2:
                break
            _t.sleep(0.3)
        _r = getattr(self, "_ydr_chow_choice", -2)
        if _r == -1:
            # **操作权失效**（上家已操作成功）→ 本轮不点任何按钮
            logger.info("[幺地人] 吃组合等待被失效（上家操作成功）")
            return -3
        return _r

    def _ydr_wait_action_confirm(self, action_info: dict) -> bool:
        """操作确认（用户 11-20）：阻塞等待，无超时。

        Args:
            action_info: {"action": "chi"/"pong"/.../"discard",
                          "card": tex, "reason": str,
                          "hand": [...], "phase": str}
        Returns: True=确认执行 / False=取消（改点过/不出）
                 用户手动选牌时，结果同时写入 self._ydr_confirm_choice
        """
        if not _HAS_QT:
            return True
        self._ydr_confirm_ok = False
        self._ydr_confirm_choice = None
        self._ydr_confirm_event.clear()
        try:
            self.ydr_action_signal.emit(dict(action_info))
        except Exception as e:
            logger.warning("[幺地人] 操作确认信号失败：%s", e)
            return False
        while not self._stop_requested:
            if self._ydr_confirm_event.wait(timeout=1.0):
                return bool(self._ydr_confirm_ok)
        return False

    def _record_manual(self, decision, snapshot, auto_kind, manual_kind) -> None:
        """把人工补充决策写入决策库（下次遇到同一局面自动采用）。"""
        if not self.decision_library:
            return
        try:
            self.decision_library.record(
                project_id=self.kb.id,
                hand=list(snapshot.hand or []),
                auto_kind=auto_kind,
                manual_kind=manual_kind,
                note="人工确认时补充",
                auto_action=decision.action,
            )
            self._emit_log("INFO", "已记入决策库：该局面改为打出 %s"
                           % self._kind_name(manual_kind))
        except Exception as e:
            logger.warning("决策库记录失败：%s", e)

    def apply_confirm(self, kind=None) -> None:
        """主线程弹窗结束后调用，唤醒工作线程。kind=None 表示按机器人决策。"""
        self._confirm_kind = kind
        self._confirm_event.set()

    def is_awaiting_confirm(self) -> bool:
        return self._awaiting_confirm

    def _run_once(self) -> None:
        """无 Qt 环境下单步调试入口。"""
        self.step()

    # ------------------------------------------------------------------
    # 快照获取
    # ------------------------------------------------------------------

    def _grab_snapshot(self, light: bool = False,
                       root: Optional[dict] = None) -> Optional[GameSnapshot]:
        """取快照。light=True 时只截图不识别（探测回合用，省 CPU）。

        root（用户 12-07）：探测阶段复用的控件树，传给 get_snapshot 省 dump。

        会把本局副露数量传给识别层，让它在手牌区最左侧把碰/杠的牌剔除。
        """
        # Poco 模式：用 Poco 控件树构造快照（不截图识别）
        if self._use_poco and self.poco_game is not None:
            try:
                snap = self.poco_game.get_snapshot(root)
                if snap is None:
                    return None
                if not snap.hand and not getattr(self, "_poco_hand_diag_done", False):
                    self._poco_hand_diag_done = True
                    diag = self.poco_game.debug_hand_nodes()
                    self._emit_log("WARN", "Poco 手牌识别为 0 张，诊断：\n%s"
                                   % diag)
                snap.my_melds = list(self._melds)
                self._last_snapshot = snap
                # Poco 副露自动校正：FixCard 副露组数与 _melds 对齐
                self._sync_poco_melds()
                snap.my_melds = list(self._melds)
                return snap
            except Exception as e:
                logger.debug("Poco 快照失败：%s", e)
                return None

        n_melds = len(self._melds)
        try:
            snap = self.snapshot_provider.next(
                emulator_index=self._primary_emulator_index(),
                project_id=self.kb.id,
                light=light,
                n_melds=n_melds,
            )
        except TypeError:
            # 兼容旧 provider（无 light / n_melds 参数）
            try:
                snap = self.snapshot_provider.next(
                    emulator_index=self._primary_emulator_index(),
                    project_id=self.kb.id,
                    light=light,
                )
            except TypeError:
                snap = self.snapshot_provider.next(
                    emulator_index=self._primary_emulator_index(),
                    project_id=self.kb.id,
                )
        # 注入本局自家副露：识别层不负责记这个，由 RobotLoop 在碰/杠成功后记账。
        # 决策引擎据此推算期望手牌数（14-3n）和向听目标面子数（4-n）。
        if snap is not None:
            try:
                snap.my_melds = list(self._melds)
                self._last_snapshot = snap
            except Exception:
                pass
        return snap

    # ------------------------------------------------------------------
    # 副露（碰/杠）记账
    # ------------------------------------------------------------------

    def _inspector_no_action(self) -> None:
        """操作识别异常（两次采样不一致）→ 请检查员入场调查当前界面。

        用户要求：两次识别必须都成功且一致才算通过；
        不一致说明多半是开局动画残影，此时请检查员确认当前界面，
        并把结论告知本机，便于判断该继续等还是转入其它流程。
        """
        screen_name = "未识别"
        try:
            self._grab_snapshot(light=True)
            shot = self._current_shot()
            if shot:
                screen = self.detect_current_screen(shot)
                screen_name = self.SCREEN_NAMES.get(screen, screen)
        except Exception as e:
            logger.debug("[检查员] 操作识别失败后界面判定异常：%s", e)

        self._emit_log(
            "WARN", "检查员入场结论：操作识别失败，当前界面 = %s" % screen_name)

        lname = screen_name or ""
        if "结算" in lname or "准备" in lname:
            self._emit_log("INFO", "检查员入场：界面为 %s，转入界面纠正流程" % screen_name)
            try:
                self._screen_fallback("出牌")
            except Exception as e:
                logger.debug("[检查员] 界面纠正失败：%s", e)
            return
        if "大厅" in lname:
            self._emit_log("WARN", "检查员入场：界面在游戏大厅，可能已掉出牌局")
            return
        # 牌局中但三次都没认到按钮 → 多半是开局动画导致的误判，等一会儿再来
        self._emit_log(
            "INFO", "检查员入场：界面为 %s，牌局正常，等动画结束后重试" % screen_name)
        try:
            time.sleep(1.0)
        except Exception:
            pass

    def _inspector_rescue(self, hand_n: int, expect: int) -> None:
        """检查员入场：手牌张数连续 10 次对不上时，由检查员排查并告知本机。

        用户要求（20:25 反馈）：
            当一个机器人连续 10 次检查失败，由检查员入场，
            检查当前界面情况，告知对应的机器人。

        做法：
          1. 本机先按实测张数强行校正副露记录（能校正就直接修好）。
          2. 校正不了 → 通知检查员（调度器指定的 checker）代为确认界面，
             并把结论回灌给本机。
          3. 仍无法确定 → 清空副露记录（回到"无副露"基准），
             让下一轮重新从 14 张起算，避免永久卡死。
        """
        self._emit_log(
            "WARN",
            "检查员入场：手牌 %d 张 / 期望 %d 张已连续 10 次不符，开始排查"
            % (hand_n, expect))

        # ① 先试按实测张数校正（最快的自愈路径）
        try:
            if self._fix_meld_by_hand_size(hand_n):
                self._emit_log(
                    "INFO",
                    "检查员入场结论：副露已按实测张数校正，期望手牌现为 %d 张"
                    % self._expected_hand_size())
                return
        except Exception as e:
            logger.debug("[检查员] 校正副露失败：%s", e)

        # ② 抓一帧，让检查员（或本机）判定当前界面
        screen_name = "未识别"
        try:
            self._grab_snapshot(light=True)
            shot = self._current_shot()
            if shot:
                screen = self.detect_current_screen(shot)
                screen_name = self.SCREEN_NAMES.get(screen, screen)
        except Exception as e:
            logger.debug("[检查员] 界面判定失败：%s", e)

        self._emit_log(
            "WARN", "检查员入场结论：当前界面 = %s（手牌 %d 张 / 期望 %d 张，%d 个副露）"
            % (screen_name, hand_n, expect, len(self._melds)))

        # ③ 界面不是牌局中 → 走重开局/界面纠正流程
        if screen_name and ("结算" in screen_name or "准备" in screen_name):
            self._emit_log("INFO", "检查员入场：界面为 %s，转入界面纠正流程" % screen_name)
            try:
                self._screen_fallback("出牌")
            except Exception as e:
                logger.debug("[检查员] 界面纠正失败：%s", e)
            return

        # ④ 仍是牌局中但副露记录不可信 →
        #    **通知本机应有的副露组数**，由本机自己判断是碰/直杠/暗杠/补杠。
        #
        # 用户要求（15:13）：
        #   "需要告诉对应机器人当前副露该是多少，而不是将副露清空。
        #    对应机器人收到检查员消息后，重新判断当前操作：
        #     副露相对于操作前增加 → 判断是碰/直杠/暗杠；
        #     副露相对于操作前不变 → 则是补杠"
        #
        # 直接清空副露会让机器人回到 14 张基准，
        # 但它实际已经碰/杠过 → 永远对不上 → 永久卡死（实测 15:13）。
        try:
            if hand_n <= 0:
                # **读不到手牌 → 不下发校正**（用户 12-23）：结算/换三张/
                #   过渡帧里手牌识别为 0，`_expected_meld_count_for(0)` 会算出
                #   垃圾值（实测「副露应为 5 组（现有 0 组）」），下发后全场
                #   副露记录被污染。
                self._emit_log_throttled(
                    "WARN", "读不到手牌（0 张），暂不下发副露校正",
                    key="meld_fix_no_hand", interval=10.0)
                return
            _expect_melds = self._expected_meld_count_for(hand_n)
            sch = getattr(self, "scheduler", None)
            if sch is not None and hasattr(sch, "publish_meld_correction"):
                sch.publish_meld_correction(
                    self.robot.id, _expect_melds,
                    "实测手牌 %d 张，应有 %d 组副露" % (hand_n, _expect_melds))
                self._emit_log(
                    "WARN",
                    "检查员入场：副露记录不可信（实测 %d 张），"
                    "通知本机副露应为 %d 组，由本机重判碰/直杠/暗杠/补杠"
                    % (hand_n, _expect_melds))
            else:
                # 没有调度器（单机器人）→ 退化为原来的清空
                self._emit_log(
                    "WARN",
                    "检查员入场：副露记录不可信（实测 %d 张），清空副露记录以解除卡死"
                    % hand_n)
                self._clear_melds("检查员入场：副露记录与实测手牌不符")
        except Exception as e:
            logger.debug("[检查员] 通知副露校正失败：%s", e)
            try:
                self._clear_melds("检查员入场：副露记录与实测手牌不符")
            except Exception:
                pass

    def _clear_melds(self, reason: str = "") -> None:
        """清空副露记录（有人胡牌 / 重开局 / 新一局开始时调用）。"""
        if self._melds:
            self._emit_log("INFO", "清空副露记录（%d 个）%s" % (
                len(self._melds), ("：" + reason) if reason else ""))
        # **对局结束等待态**（用户 12-24）：
        #   「所有玩家清空副露后，上报界面类型，然后静默，调查员汇总后按流程走」
        #   清副露的原因带「有人胡牌/本局结束」→ 进入等待态（只上报、不判断）；
        #   新一局开始 → 退出等待态，恢复正常问询。
        try:
            if ("有人胡牌" in reason) or ("本局结束" in reason):
                self._settle_waiting = True
            elif ("新一局开始" in reason or "新的大局开始" in reason
                  or "重开局完成" in reason):
                self._settle_waiting = False
        except Exception:
            pass
        self._melds = []
        self._pending_meld_kind = None
        # 副露清空后，"碰/杠后等请出牌"的标记也必须一起清掉
        self._must_discard_after_meld = 0.0
        # 「新一局开始」→ 置位开局首次操作检查标记，让首轮做 2 次识别区重试。
        # 放在这里而不是每个调用点，是因为新局开始的入口有 6 处以上
        # （准备完成 / 继续游戏 / 多界面兜底 …），逐个加必然漏。
        if "新一局开始" in reason or "新的大局开始" in reason:
            self._first_action_check = True
            # **新大局 → 重新判断庄家**（用户 12-01）：
            # 清空身份上报 + 默认问询顺序，下一次触发点会重新判定。
            if "新的大局开始" in reason:
                try:
                    if self.scheduler is not None:
                        self.scheduler.clear_mj_roles()
                        self.scheduler.clear_default_play_order()
                        # **报听阶段状态一并清**（用户 12-07）：新大局重新检测
                        self.scheduler.clear_baoting_phase()
                except Exception:
                    pass
            # **补报标志一并清**（用户 12-07）：新大局重新上报身份
            self._mj_role_reported = False
            # **重置全局准备状态**（用户 11-30 死锁修复）：
            # _ready_state/_ready_done 永久累积 → 上一局的 True 让
            # mark_ready 立刻判定"全部已准备"，但其他机器人的
            # _ready_done_flag 没重置 → 仍等在准备界面 → 全场死锁。
            # **只在"新的大局开始"才重置准备状态**（用户 12-19 实测死循环）：
            # 「全部准备完成，新一局开始」这条路径也会调 _clear_melds()，
            # 若这里无条件重置 → 刚准备好的状态立刻被清空 → 三台又去点【准备】
            # → 再"全部准备完成" → 无限循环（实测 140 次重置/分钟、点击 94 次/分）。
            # **不再在这里重置准备状态**（用户 12-19 实测死循环 131 次/分）：
            # 多个调用点（含"全部准备完成"路径 robot_main.py:4338）都用
            # reason="新的大局开始，清空副露" 调 _clear_melds()，只要在这里重置，
            # 就会出现：全部准备完成 → 清准备状态 → 又点【准备】 → 全部准备完成
            # → 无限循环。
            # 合法的重置时机只有两处，已各自调用：
            #   · 检测到小局结算界面（robot_main.py:2905）
            #   · 胡牌进入重开局流程（manager.begin_restart）
            # **新一局 → 清空出牌顺序**（用户 16:23）：
            # 顺序是"本小局"观察到的，下一局要重新积累。
            try:
                if self.scheduler is not None:
                    self.scheduler.reset_play_order()
            except Exception:
                pass
            # 新一局 → 重置"已上报"标记，允许再次上报
            self._stage_reported_once = False
            self._continue_done = False
        # 新一局开始，血战"已胡"状态也要重置（本机 + 调度器全局记录）
        self._hu_done = False
        try:
            if self.scheduler is not None:
                self.scheduler.reset_hu_done()
        except Exception:
            pass
        # 定缺状态也要重置（下一局重新定缺）
        self._dingque_suit = None
        self._ready_done_flag = False
        self._exchange_done_flag = False
        self._exchange_click_count = 0
        # 跑得快：新一局开始 → 清除「本局结束」标记 + 上一手牌 + 不要计数
        try:
            if self.scheduler is not None:
                self.scheduler.pdk_reset_finished()
                self.scheduler.pdk_set_last_play(None, "")
                self.scheduler.pdk_reset_pass()
        except Exception:
            pass
        # 报听状态每小局重置（对局结束重新开始）
        self._baoting = False
        self._baoting_done = False
        # 新一局开始，重置「继续游戏」标记
        self._continue_done = False
        self._repeat_count = 0

    def _sync_poco_melds(self) -> None:
        """Poco 副露自动校正：FixCard 副露组数与 _melds 对齐。

        副露牌在 Hand/下方/FixCard 下（组名 1/2/...），牌面纹理
        `结算-玩家-<花色><点数>`，可直接 Poco 识别。用户要求：
        「副露不用手动记了，可以直接 poco 识别」——这里用 FixCard
        副露组数校正 _melds（漏记补、多记删），期望手牌随之正确。
        """
        snap = getattr(self, "_last_snapshot", None)
        if snap is None:
            return
        # **方案A（用户 11-10）**：结算界面牌桌被面板覆盖，快照里的
        # 手牌/副露是**空的占位**（settle_covered=True），不能拿来校正——
        # 否则 need=0 会把本局真实副露全部删掉（14:55 实测副露 3→0）。
        if getattr(snap, "settle_covered", False):
            return
        fm = getattr(snap, "fix_melds", None)
        if fm is None:
            return
        need = len(fm)
        have = len(self._melds)
        if need == have:
            return
        if need > have:
            from robot.engine.state import Meld
            for kind, count in fm[have:]:
                self._melds.append(Meld(type="pong", kind=kind))
            self._emit_log(
                "INFO",
                "Poco 副露校正：FixCard 识别到 %d 组，补记副露 %d→%d"
                % (need, have, need))
        else:
            del self._melds[need:]
            self._emit_log(
                "INFO",
                "Poco 副露校正：FixCard %d 组，校正副露数 %d→%d"
                % (need, have, need))

    def _record_poco_meld(self, action: str) -> None:
        """Poco 点击碰/杠后记录副露（FixCard 牌种优先，手牌差集回退）。

        Poco 模式碰/杠后手牌 13→11（碰）/→10（杠），
        用 _gang_hand_before/after 差集反推碰/杠的牌种，再记副露，
        否则期望手牌仍按 0 副露算（14 张），整局卡「手牌 11 张」。

        **修复（用户 11-10 日志：上家打 5条，差集却判成 6条）**：
            杠的牌种优先从 FixCard 副露牌面纹理 `结算-玩家-<花色><点数>`
            直接读（Poco 控件可见，比手牌差集可靠）；差集仅作回退。
            判定依据「与上家打出的牌一致」是自证错误——`_gang_plan`
            的 fallback_kind 被误传为差集牌种，恒等成立，与真实上家弃牌无关。

        **修复（用户 11-10 日志：记录副露第2个 → FixCard 校正 2→1）**：
            这里用 `poco_game.get_snapshot()` 而非 `_grab_snapshot()`，
            避免触发 `_sync_poco_melds()`——杠动画期间 FixCard 组数
            未更新（仍 1 组），会把刚记的副露校正删掉（2→1），随后
            `_record_meld` 又加杠，造成重复/错乱。
        """
        try:
            before = list(getattr(self._last_snapshot, "hand", []) or [])
            self._gang_hand_before = before
            time.sleep(1.0)  # 等副露动画、手牌重排
            snap = None
            try:
                snap = self.poco_game.get_snapshot()
            except Exception:
                snap = None
            after = list(getattr(snap, "hand", []) or []) if snap else []
            self._gang_hand_after = after
            # FixCard 牌种优先：最后一组副露 = 刚碰/杠的（直接可读）。
            fix_kind = None
            fm = getattr(snap, "fix_melds", None) if snap else None
            if fm:
                fix_kind = fm[-1][0]
            kind = self._gang_kind_by_hand_diff()
            if fix_kind is not None:
                kind = fix_kind
            if action == "pong":
                self._record_meld("pong", kind)
            else:
                gtype = ""
                gk = kind
                try:
                    # fallback_kind 的语义是「上家刚打出的那张牌」
                    # （_gang_plan 用它与差集牌种比对来写判定依据）。
                    # 必须传真实上家弃牌，不能传差集/FixCard 牌种——
                    # 否则比较恒等成立，「与上家打出的牌一致」是自证错误
                    # （用户 11-10：上家打 5条，判定依据却写条6 一致）。
                    fallback = None
                    try:
                        fallback = self._meld_tile_kind()
                    except Exception:
                        fallback = None
                    if fallback is None:
                        fallback = kind
                    gtype, _gk = self._gang_plan(fallback)
                    # FixCard 读到牌种时覆盖 _gang_plan 返回的差集牌种
                    gk = _gk if fix_kind is None else fix_kind
                except Exception:
                    gtype = ""
                    gk = kind if fix_kind is None else fix_kind
                self._record_meld("gang", gk, gtype or "")
            # 碰/杠后牌权回到自己（不摸牌），须等「请出牌」提示再出牌
            self._must_discard_after_meld = time.time()
            # 碰/杠后本家保留轮次（出牌），不交棒下家（见 _step）
            self._keep_turn_after_meld = True
            self._emit_log("INFO", "碰/杠完成，等待「请出牌」提示后出牌")
        except Exception as e:
            logger.debug("Poco 副露记录失败：%s", e)

    def _record_meld(self, mtype: str, kind, gang_type: str = "") -> None:
        """记录一次碰/杠。

        Args:
            mtype: "pong" / "gang"
            kind: 牌种；None 表示没拿到具体牌（仍记次数，手牌数照减）
        """
        from robot.engine.state import Meld
        self._melds.append(Meld(type=mtype, kind=(-1 if kind is None else int(kind)),
                                gang_type=gang_type))
        n = len(self._melds)
        expect = self._expected_hand_size()
        if mtype == "gang":
            # 杠要说明类型 + 判定依据，便于排查"直杠被判成暗杠"这类问题
            type_name = {"an": "暗杠", "ming": "直杠（明杠）", "bu": "补杠"}.get(
                gang_type or "", "杠(类型未知)")
            reason = getattr(self, "_gang_reason", "") or "（无判定依据）"
            self._emit_log(
                "INFO",
                "记录副露：%s %s（第 %d 个，期望手牌 %d 张）｜判定依据：%s"
                % (type_name,
                   self._kind_name(kind) if kind is not None else "牌种未知",
                   n, expect, reason))
        else:
            self._emit_log("INFO", "记录副露：碰 %s（第 %d 个，期望手牌 %d 张）" % (
                self._kind_name(kind) if kind is not None else "牌种未知",
                n, expect))
        # **碰/杠打断问询顺序**（用户 16:23）：
        #   "某个玩家碰杠胡，可以打断，从该玩家开始问询"
        try:
            if self.scheduler is not None:
                self.scheduler.record_meld_interrupt(self.robot.id)
        except Exception:
            pass

    def _kind_name(self, kind) -> str:
        try:
            if kind is None:
                return "?"
            return self._kind_name_fn(kind)
        except Exception:
            return str(kind)

    def _expected_hand_size(self) -> int:
        """本局期望手牌张数：基准(摸牌14/等别人13) - 副露累计差值，最少 2。

        差值按操作类型不同：碰 -3、暗杠 -3、明杠 -2、补杠 0（见 Meld.hand_delta）。
        摸牌轮（请出牌提示 / 已识别到摸牌张）基准 14，
        等别人出牌（非自己摸牌轮）基准 13。
        """
        snap = getattr(self, "_last_snapshot", None)
        drawn = getattr(snap, "drawn", None) if snap else None
        if drawn is not None:
            base = 14
        else:
            try:
                base = 14 if self._detect_turn_prompt_only() else 13
            except Exception:
                base = 13
        total = 0
        for m in self._melds:
            try:
                total += m.hand_delta()
            except Exception:
                total += 3
        return max(2, base - total)

    def _meld_needs_source(self, name: str) -> bool:
        """判断该操作是否必须有"可用的牌源"才可信。

        - 碰：必须有上家打出的牌，否则不成立
        - 杠：明杠（直杠）需要牌源；暗杠/补杠靠自己的牌，不依赖牌源，
          但那种情况 _meld_tile_kind 通常能取到自家手牌，不会返回 None
        因此这里统一要求：找不到牌源就判为动画误判，不记账。
        """
        return name in ("碰", "杠")

    def _meld_tile_kind(self):
        """碰/杠时确定碰的是哪张牌。

        顺序：① 调度器记录的"上一家打出的牌"（最可靠）
              ② 兜底：从最近一次快照的牌河里取别人最后打出的牌
        拿不到就返回 None（仍然记录次数，手牌数照减）。
        """
        # ① 共享记录优先
        try:
            if self.scheduler is not None:
                hit = self.scheduler.last_discard(exclude=self.robot.id)
                if hit:
                    return hit[1]
        except Exception:
            pass
        # ② 识别牌河兜底
        try:
            snap = getattr(self, "_last_snapshot", None)
            if snap is not None and snap.discards:
                my_seat = int(getattr(snap, "seat", 0))
                best = None
                for seat, kinds in snap.discards.items():
                    if int(seat) == my_seat or not kinds:
                        continue
                    best = kinds[-1]
                return best
        except Exception:
            pass
        return None

    def _gang_kind_by_hand_diff(self):
        """通过「杠前 / 杠后手牌差集」反推杠的牌种（用户推荐的方法）。

        原理：杠必然让某张牌从手牌里消失（碰/暗杠/直杠/补杠都一样），
        把杠前后两次识别的手牌做多重集差，减少的那张就是杠的牌种。

        优点：不依赖"碰的牌种识别成功"，也不依赖牌源，
        只要前后两次手牌都识别到就能得出正确答案。

        Returns: kind 或 None（拿不到足够信息）
        """
        before = list(getattr(self, "_gang_hand_before", None) or [])
        after = list(getattr(self, "_gang_hand_after", None) or [])
        if not before or not after:
            return None
        from collections import Counter
        cb, ca = Counter(before), Counter(after)
        # 减少的牌（before 里有、after 里少了）
        removed = []
        for k, n in cb.items():
            d = n - ca.get(k, 0)
            if d > 0:
                removed.extend([k] * d)
        if not removed:
            return None
        if len(removed) == 1:
            return removed[0]
        # 多张减少：取减少最多的那种（暗杠会少 4 张同牌，
        # 直杠/碰少 3 张，补杠少 1 张；同种牌减少量最大者即答案）
        cnt = Counter(removed)
        best = max(cnt.items(), key=lambda x: x[1])
        return best[0]

    # ------------------------------------------------------------------
    # 点击效果校验（用户方案：点击后对比前后界面，判断是否真的生效）
    # ------------------------------------------------------------------

    def _hand_region_diff(self, shot_before: str, shot_after: str):
        """轻量比对：只看手牌区有没有变化，**不做整副手牌识别**。

        这就是校验耗时的大头 —— 原来调 _grab_snapshot() 要跑一遍 27 张
        模板匹配（2~3 秒），而"有没有变化"根本不需要认牌。
        改成逐列差分后耗时降到几十毫秒。
        """
        if not shot_before or not shot_after:
            return None
        try:
            rec = self._ensure_recognizer()
            if rec is None or not hasattr(rec, "diff_hand_region"):
                return None
            regions = {}
            try:
                regions = self.kb.ui_regions or {}
            except Exception:
                regions = {}
            return rec.diff_hand_region(shot_before, shot_after, regions)
        except Exception as ex:
            logger.debug("[校验] 手牌区比对失败：%s", ex)
            return None

    def _resolve_pong_gang_by_template(self, matched):
        """用模板区分「碰」/「杠」。

        背景（用户 15:12）：
            碰和杠的按钮颜色一样，但**有模板可以区分**。
            以前颜色检测把金色单按钮叫成「碰」后，直接用手牌反证，
            而反证在补杠场景会判错（用户日志：牌源是 6条、
            手里碰的是 5条，条件不成立却被判成补杠）。

        判据：
            · 只有「杠」命中、「碰」没命中  → 杠
            · 只有「碰」命中、「杠」没命中  → 碰
            · 两个都命中 → 比 conf，差距明显（≥0.05）时取高的
            · 都没命中 / 差距太小 → 返回 None（交给手牌反证兜底）

        Returns: "碰" / "杠" / None
        """
        try:
            m = matched or {}
            c_pong = float(m.get("pong", (0, 0, 0.0))[2])
            c_gang = float(m.get("gang", (0, 0, 0.0))[2])
            has_pong = "pong" in m
            has_gang = "gang" in m
            if has_gang and not has_pong:
                return "杠"
            if has_pong and not has_gang:
                return "碰"
            if has_gang and has_pong:
                if c_gang - c_pong >= 0.05:
                    return "杠"
                if c_pong - c_gang >= 0.05:
                    return "碰"
            return None
        except Exception as ex:
            logger.debug("[碰/杠] 模板复核失败：%s", ex)
            return None

    # ------------------------------------------------------------------
    # 番鸡流程（綦江麻将）
    # ------------------------------------------------------------------

    def _has_fanji_flow(self) -> bool:
        """当前项目是否需要走「番鸡」流程（rules.fanji_flow = true）。

        **项目隔离（步骤 4b，用户 12-01）**：优先走 handler.rule_flag
        —— 只由綦江麻将的 handler 返回 True，其他麻将项目互不影响。
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "rule_flag"):
                _r = _h.rule_flag(_HCtx(self), "fanji_flow")
                if _r is not None:
                    return bool(_r)
        except Exception as _e:
            logger.debug("[项目隔离] rule_flag(fanji_flow) 回落：%s", _e)
        try:
            rules = self.rules
            if rules is not None and bool(getattr(rules, "fanji_flow", False)):
                return True
        except Exception:
            pass
        try:
            kb = getattr(self, "kb", None)
            if kb is None:
                return False
            r = (getattr(kb, "rules", {}) or {})
            return bool(r.get("fanji_flow", False))
        except Exception:
            return False

    def _run_fanji_flow(self) -> bool:
        """番鸡流程（綦江麻将）。

        **已迁移**（步骤 4c/6）：完整实现在
        `robot/projects/mj_qijiang.py::QijiangMahjongHandler.run_fanji_flow`。
        非綦江项目 / 未注册 handler → False（跳过番鸡，走正常胡牌流程）。
        """
        try:
            from robot.projects import (
                get_handler as _gh, handler_implements as _hi,
                HandlerContext as _HCtx,
            )
            _h = _gh(getattr(self.kb, "id", "") or "")
            if _hi(_h, "run_fanji_flow"):
                _r = _h.run_fanji_flow(_HCtx(self))
                if _r is not None:
                    return bool(_r)
        except Exception as _e:
            logger.warning("[番鸡] handler 异常：%s", _e, exc_info=True)
        return False

    def _wait_fanji_animation(self, max_seconds: float = 3.0) -> bool:
        """等待番鸡动画播完；用户主动点击屏幕可提前结束。

        Returns: True 正常播完，False 被用户点击提前关闭。
        """
        import time as _time
        deadline = _time.time() + max(0.5, float(max_seconds))
        self._fanji_last_frame = None
        while _time.time() < deadline:
            _time.sleep(0.3)
            try:
                shot = self._current_shot()
                if not shot:
                    continue
                import cv2 as _cv2
                img = _cv2.imread(shot)
                if img is None:
                    continue
                prev = getattr(self, "_fanji_last_frame", None)
                if prev is not None and prev.shape == img.shape:
                    d = _cv2.absdiff(prev, img).max(axis=2)
                    if float((d > 30).mean()) > 0.02:
                        self._emit_log("INFO", "番鸡：检测到点击，动画提前结束")
                        return False
                self._fanji_last_frame = img.copy()
            except Exception:
                continue
        return True

    def _maybe_promote_pong_to_gang(self, buttons, matched):
        """颜色检测把金色按钮叫成「碰」时，用手牌反证它其实是不是「杠」。

        背景：暗杠与碰的按钮颜色/形状完全一致，颜色检测无法区分，
        `BUTTON_GOLD_SINGLE = "pong"` 让单个金色按钮一律叫「碰」。
        实测把暗杠识别成碰 → 记账走碰的分支（需要牌源）→ 失败 →
        手牌 11 张卡死。

        判据（用手牌反证）：
            · 手牌里有 4 张同牌                → 暗杠
            · 手牌里 3 张 + 有上家弃牌         → 直杠
            · 已有碰 + 手牌里还有 1 张该牌      → 补杠
        三条都不满足 → 确实是碰（需要手里 2 张）。

        Returns: True 表示应改判为「杠」
        """
        try:
            # 模板命中了「杠」就不用了，交给模板
            if "gang" in (matched or {}):
                return False
            hand = list(
                getattr(getattr(self, "_last_snapshot", None), "hand", None) or [])
            if not hand:
                return False
            from collections import Counter
            cnt = Counter(hand)
            # ① 手牌 4 张同牌 → 暗杠
            if any(n >= 4 for n in cnt.values()):
                return True
            # ② 已有碰 + 手里还有 1 张该牌 → 补杠
            #
            # **必须校验牌源一致**（用户 15:12）：
            #   补杠是对**已碰的那张牌**再补一张，
            #   所以手里多出来的那张必须**就是已碰的牌**。
            #   以前只看"有碰 + 有 1 张"就判补杠，会把
            #   "牌源是 6条、手里碰的是 5条"这种情形错判成补杠。
            for m in self._melds:
                if m.type == "pong" and m.kind not in (None, -1):
                    if cnt.get(m.kind, 0) >= 1:
                        # 还要看牌源：若能取到牌源，必须与已碰的牌一致
                        try:
                            src = self._meld_tile_kind()
                        except Exception:
                            src = None
                        if src is None or src == m.kind:
                            return True
            # ③ 手牌 3 张同牌 + 有上家弃牌 → 直杠
            src = None
            try:
                src = self._meld_tile_kind()
            except Exception:
                src = None
            if src is not None and cnt.get(src, 0) >= 3:
                return True
            # ④ 手牌里有 2 张同牌 → 才是真碰
            return False
        except Exception as ex:
            logger.debug("[碰/杠] 反证失败：%s", ex)
            return False

    def _verify_snapshot(self):
        """抓一次"轻量快照"（只截图，不做牌面识别）作为点击后状态。

        原来这里用 _grab_snapshot() 做完整识别，单次 2~3 秒，
        是点击后 4~5 秒延迟的主因。校验只需要"画面变没变"，
        轻量截图即可；真正的牌面识别由后续正常流程负责。
        """
        try:
            self._grab_snapshot(light=True)
            return getattr(self, "_last_snapshot", None)
        except Exception as ex:
            logger.debug("[校验] 轻量抓图失败：%s", ex)
            return None

    def _image_diff_ratio(self, shot_a: str, shot_b: str) -> float:
        """两张截图的差异比例（0~1）。用于兜底判断"画面有没有变化"。

        只做粗粒度比较：缩到 160x90 灰度后算平均绝对差 / 255。
        不做精确比对 —— 目标是"变了没有"，不是"变成什么"。
        """
        try:
            import cv2
            a = cv2.imread(shot_a)
            b = cv2.imread(shot_b)
            if a is None or b is None:
                return 0.0
            sa = cv2.resize(a, (160, 90))
            sb = cv2.resize(b, (160, 90))
            ga = cv2.cvtColor(sa, cv2.COLOR_BGR2GRAY).astype("int16")
            gb = cv2.cvtColor(sb, cv2.COLOR_BGR2GRAY).astype("int16")
            diff = abs(ga - gb)
            return float(diff.mean()) / 255.0
        except Exception as ex:
            logger.debug("[校验] 图像比对失败：%s", ex)
            return 0.0

    def _current_shot(self) -> str:
        """取最近一张截图的路径。"""
        try:
            getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
            if callable(getter):
                return getter() or ""
        except Exception:
            pass
        return ""

    def _click_effect_ok(self, name: str, before: dict, after_snap) -> tuple:
        """判断点击是否真的生效（业务判据为主，图像 diff 兜底）。

        Args:
            name: 操作名（"碰"/"杠"/"胡"/"出牌"）
            before: 点击前记录的信息
            after_snap: 点击后抓到的快照

        Returns: (ok: bool, reason: str)
        """
        # 手牌区校验结论（供碰/杠记账使用，见 _meld_hand_verified）。
        # **只认手牌区**：用户明确要求"图像校验只在手牌区校验，不是全图校验"。
        # 全图 diff 会把摸牌动画、牌河变化、按钮闪烁都算成"生效"，不可信。
        self._meld_hand_verified = False

        # **Poco 模式跳过一切校验**（用户 11-11）：Poco 直接读实时控件、
        # 点击走设备级 input，命中即生效。截图 diff / 手牌差集在 Poco 模式下
        # 既慢又不可靠（点击后界面还在过渡 → 误判"无变化" → 重试 + 超时）。
        if self._use_poco and self.poco_game is not None:
            if name in ("碰", "杠"):
                self._meld_hand_verified = True
            return (True, "Poco 模式不校验（控件点击即生效）")

        # ---- ⓪ 轻量判据：只看手牌区有没有变化（不跑整副手牌识别）----
        # 用户方案：先找不同，没必要每次重认 14 张（省 2~3 秒）。
        # 位置差异 → 说明操作生效；具体牌种由后续正常识别/差集负责。
        _diff = self._hand_region_diff(before.get("shot", ""),
                                       self._current_shot())
        if _diff is not None and _diff.get("changed"):
            _spans = _diff.get("spans") or []
            if name in ("碰", "杠"):
                self._meld_hand_verified = True
            return (True, "手牌区有 %d 处变化（变化列占比 %.1f%%）"
                    % (len(_spans), float(_diff.get("ratio", 0)) * 100))

        # ---- ① 碰/杠：手牌必须有变化（差集非空）----
        if name in ("碰", "杠"):
            n, kind = self._gang_hand_diff_detail()
            if n > 0:
                # 差集是"手牌真的少了牌"，同样属于手牌区证据
                self._meld_hand_verified = True
                return (True, "手牌减少了 %d 张 %s"
                        % (n, self._kind_name(kind)))
            # 差集拿不到（识别失败）时退回整图 diff
            ratio = self._image_diff_ratio(before.get("shot", ""),
                                           self._current_shot())
            if ratio >= 0.02:
                return (True, "画面变化 %.1f%%（差集不可用，按图像判断）"
                        % (ratio * 100))
            return (False, "手牌未变化、画面几乎无变化（差集不可用）")

        # ---- ② 出牌：出的那张牌应少 1 张 ----
        if name == "出牌":
            hand_n_before = int(before.get("hand_n", 0) or 0)
            hand_after = list(getattr(after_snap, "hand", None) or [])
            # 用户方案（11-10）：**仅 Poco 模式**优先查「出牌牌张 -1」
            # （出的那张牌少了 1 张），比"手牌总数减少"更准：出牌后摸牌
            # 补回（总数不变）或牌河牌误认导致手牌数虚高时，总数判据会
            # 误判失败，但出的那张牌一定少 1 张。
            # 识图模式**保持原逻辑**（手牌总数减少）——用户要求不改识图行为。
            if self._use_poco:
                dk = before.get("discard_kind")
                dc = int(before.get("discard_count", 0) or 0)
                if dk is not None and dc > 0:
                    ac = sum(1 for h in hand_after if h == dk)
                    if ac < dc:
                        return (True, "出牌 %s：手牌 %d → %d 张"
                                % (self._kind_name(dk), dc, ac))
            # 兜底：手牌总数减少（识图主判据 + Poco 兜底）
            if hand_n_before and len(hand_after) < hand_n_before:
                return (True, "手牌 %d → %d 张"
                        % (hand_n_before, len(hand_after)))
            # 画面上牌河/手牌一定会有变化
            ratio = self._image_diff_ratio(before.get("shot", ""),
                                           self._current_shot())
            if ratio >= 0.02:
                return (True, "画面变化 %.1f%%" % (ratio * 100))
            return (False, "手牌与画面均无变化")

        # ---- ③ 胡：应出现结算相关界面（调用方另行处理），这里只做宽松判定 ----
        if name == "胡":
            ratio = self._image_diff_ratio(before.get("shot", ""),
                                           self._current_shot())
            if ratio >= 0.03:
                return (True, "画面变化 %.1f%%" % (ratio * 100))
            return (False, "画面无明显变化")

        # ---- 其它：只做图像 diff 兜底 ----
        ratio = self._image_diff_ratio(before.get("shot", ""),
                                       self._current_shot())
        return (ratio >= 0.02, "画面变化 %.1f%%" % (ratio * 100))

    def _click_with_verify(self, name: str, em_index: int, x: int, y: int,
                          times: int = 1, before: dict = None,
                          device_coord: bool = False) -> tuple:
        """点击 + 校验是否生效，失败自动**重试一次**（用户确认的方案）。

        Args:
            name: 操作名，决定用哪条判据
            before: 点击前记录的信息（必须含 shot，出牌还要含 hand_n）

        Returns: (ok: bool, reason: str, retried: bool)
        """
        before = before or {}
        if not before.get("shot"):
            before["shot"] = self._current_shot()

        # ---- 第一次点击 ----
        if not self._click_at(em_index, x, y, times=times,
                              device_coord=device_coord):
            return (False, "点击命令执行失败", False)

        # 等动画结束（通用等待秒数）
        wait_s = self._op_wait_seconds()
        if name == "出牌":
            # 出牌动画（手牌飞向牌河）通常比碰/杠慢：点击后牌可能还
            # 在飞出途中就校验，手牌数未减 1 会误判"出牌失败"并重试
            # （用户反馈：出牌后校验时间太短，牌还没打出就校验）。
            wait_s += self._discard_verify_wait()
        # **Poco 模式出牌：无需等待**（用户 11-10 方案A）——
        # Poco 点击准确（实时控件直点），牌张 0.5s 即打出；点击后
        # `_click_with_verify` 跳过校验（见下）直接返回。这里若仍
        # 等 wait_s（1s 通用 + 1s 出牌 = 2s），只会推迟「双击打出」
        # 日志 2-3s（用户观察：牌张立即打出但日志 2-3s 后）。
        if self._use_poco and name == "出牌":
            wait_s = 0.0
        if wait_s > 0:
            time.sleep(wait_s)

        # Poco 模式不校验（用户 11-10）：Poco 点击准确（设备像素直点），
        # 校验多余且易误判（出牌动画长/摸牌补回/牌河误认）。点击 + 等待
        # 生效后直接返回成功，不跑 _click_effect_ok。
        if self._use_poco:
            return (True, "Poco 模式跳过校验", False)

        if name == "出牌":
            # 出牌校验需要**真实手牌数**：_verify_snapshot 的 light=True
            # 只截图不识别 → _last_snapshot 不更新，after_snap.hand 仍是
            # 出牌前旧值（14 张），判据"手牌应少 1 张"永远不成立，误判
            # "手牌与画面均无变化"（用户 15:55 出牌 5条 实际成功但校验失败）。
            # 出牌用完整识别，确保 hand 反映点击后（牌打出 → 13 张）。
            #
            # 但出牌动画可能比 wait_s 长（用户 16:08 出牌 7条 实际成功，
            # 校验时 Poco 树/截图仍 14 张）→ 轮询等手牌真正减少，避免误判。
            _hb = int(before.get("hand_n", 0) or 0)
            after_snap = self._grab_snapshot(light=False)
            _deadline = time.time() + 4.0
            while time.time() < _deadline:
                _h = (list(getattr(after_snap, "hand", None) or [])
                      if after_snap is not None else [])
                if _hb and len(_h) < _hb:
                    break
                time.sleep(0.7)
                after_snap = self._grab_snapshot(light=False)
        else:
            after_snap = self._verify_snapshot()
        ok, reason = self._click_effect_ok(name, before, after_snap)
        if ok:
            return (True, reason, False)

        # ---- 第一次没生效：重试一次 ----
        self._emit_log(
            "WARN",
            "「%s」点击后校验未通过（%s），重试一次" % (name, reason))
        if not self._click_at(em_index, x, y, times=times,
                              device_coord=device_coord):
            return (False, "重试点击命令执行失败", True)

        if wait_s > 0:
            time.sleep(wait_s)

        if name == "出牌":
            # 同第一次：轮询等手牌真正减少（覆盖出牌动画长/树滞后）
            _hb = int(before.get("hand_n", 0) or 0)
            after_snap2 = self._grab_snapshot(light=False)
            _deadline = time.time() + 4.0
            while time.time() < _deadline:
                _h = (list(getattr(after_snap2, "hand", None) or [])
                      if after_snap2 is not None else [])
                if _hb and len(_h) < _hb:
                    break
                time.sleep(0.7)
                after_snap2 = self._grab_snapshot(light=False)
        else:
            after_snap2 = self._verify_snapshot()
        ok2, reason2 = self._click_effect_ok(name, before, after_snap2)
        if ok2:
            self._emit_log("INFO", "「%s」重试后校验通过（%s）" % (name, reason2))
            return (True, reason2, True)

        self._emit_log(
            "ERROR",
            "「%s」重试后仍未生效（%s），本轮放弃" % (name, reason2))
        return (False, reason2, True)

    def _op_wait_seconds(self) -> float:
        """碰/杠/胡等操作后的等待秒数，取「通用设置 → 通用等待秒数」。

        配置键：`ui.default_wait_seconds`（默认 1 秒）。
        作用：点击碰/杠/胡后，画面会有过渡动画（副露飞入、手牌重排、摸牌），
        立刻截图会拿到动画中途的画面，导致识别错乱。
        统一等这么久再开始检测下一画面。
        """
        try:
            from config.app_config import get as _cfg_get
            v = float(_cfg_get("ui.default_wait_seconds", 1) or 1)
            return max(0.0, v)
        except Exception:
            return 1.0

    def _discard_verify_wait(self) -> float:
        """出牌校验前的额外等待秒数（在通用等待秒数之上叠加）。

        配置键：`ui.discard_verify_wait`（默认 1 秒）。
        作用：出牌动画（手牌飞向牌河）通常比碰/杠慢，若按通用等待
        立刻校验，牌还在飞出途中、手牌数未减 1，会误判"出牌失败"
        并触发不必要的重试。叠加本等待让校验发生在牌真正打出之后。
        """
        try:
            from config.app_config import get as _cfg_get
            v = float(_cfg_get("ui.discard_verify_wait", 1.0) or 1.0)
            return max(0.0, v)
        except Exception:
            return 1.0

    def _gang_hand_diff_detail(self):
        """计算杠前/杠后手牌差集，返回 (减少张数, 牌种)。

        按用户给定规则，减少张数直接决定杠的类型：
            少 4 张 → 暗杠
            少 3 张 → 直杠（明杠）
            少 1 张 → 补杠

        Returns: (n, kind)；拿不到差集时返回 (0, None)
        """
        before = list(getattr(self, "_gang_hand_before", None) or [])
        after = list(getattr(self, "_gang_hand_after", None) or [])
        if not before or not after:
            return (0, None)
        from collections import Counter
        cb, ca = Counter(before), Counter(after)
        # 每种牌减少的数量
        diff = {}
        for k, n in cb.items():
            d = n - ca.get(k, 0)
            if d > 0:
                diff[k] = d
        if not diff:
            return (0, None)
        # 取减少量最大的那种（正常只会减少一种牌）
        kind = max(diff.items(), key=lambda x: x[1])[0]
        return (diff[kind], kind)

    def _gang_type_by_meld_shape(self):
        """按副露区形态判定杠的类型（用户权威规则）。

        判据（见 robot/meld_shape.py）：
            下面 3 张背面 → 暗杠
            下面 3 张正面 → 明杠 / 补杠

        Returns: "an" / "ming" / None（拿不到副露区或不可判定）
        """
        try:
            from robot.meld_shape import find_meld_rect, classify_meld_stack
            img = None
            try:
                shot = self._current_shot()
                if shot:
                    import cv2
                    img = cv2.imread(shot)
            except Exception:
                img = None
            if img is None:
                return None
            regions = {}
            try:
                regions = self.kb.ui_regions or {}
            except Exception:
                regions = {}
            rect = find_meld_rect(regions)
            if rect is None:
                return None
            return classify_meld_stack(img, rect)
        except Exception as e:
            logger.debug("[副露形态] 判定失败：%s", e)
            return None

    def _gang_plan(self, fallback_kind):
        """判断这次杠的种类，并确定它**到底是哪张牌**。

        Returns: (gang_type, kind)
            gang_type: "bu" 补杠 / "an" 暗杠 / "ming" 明杠

        **绝不能拿 fallback_kind 去判暗杠**：fallback_kind 来自
        `_meld_tile_kind()`，它是"上家刚打出的那张牌"；而暗杠用的是自己手里
        的 4 张，两者毫无关系。旧代码写的是 `hand.count(fallback_kind) >= 4`，
        这个条件几乎永远不成立 → 暗杠 100% 被判成明杠 → 期望手牌多算 1 张
        （9 而不是 8）→ 识别到 8 张就永远"本轮不决策"，整局卡死。
        实测复现：18:58:35 的杠从 18:58:43 一路卡到 18:59:10（手动停止）。

        顺带修掉另一个隐患：暗杠的副露牌种以前记的是**上家打出的牌**，
        听数/决策会全部算错。
        """
        hand = []
        try:
            snap = getattr(self, "_last_snapshot", None)
            hand = list(getattr(snap, "hand", None) or [])
        except Exception:
            hand = []

        # ⓪ 最高优先：副露（碰牌区）形态 —— 用户 2026-11-03 给出的权威规则
        #
        #   暗杠        ：碰牌区一垒 = 上面 1 张【正面】+ 下面 3 张【背面】
        #   直杠 / 补杠 ：碰牌区一垒 = 上面 1 张【正面】+ 下面 3 张【正面】
        #
        #   所以「下面 3 张是背面还是正面」直接区分暗杠与明杠/补杠；
        #   明杠与补杠形态相同，再用"之前是否碰过该牌"区分。
        #   这是画面上的直接证据，比手牌差集更可靠，拿得到就以它为准。
        _shape_type = self._gang_type_by_meld_shape()
        if _shape_type is not None:
            _sk = self._gang_hand_diff_detail()[1]
            if _sk is None:
                try:
                    _sk = self._meld_tile_kind()
                except Exception:
                    _sk = None
            if _shape_type == "an":
                self._gang_reason = (
                    "暗杠：碰牌区该垒为「1 张正面 + 3 张背面」（牌面形态）")
                return ("an", _sk)
            # 形态是"3 张正面" → 直杠 或 补杠
            _ponged = any(m.type == "pong" and (_sk is None or m.kind == _sk)
                          for m in self._melds)
            if _ponged:
                self._gang_reason = (
                    "补杠：碰牌区该垒为「1 张正面 + 3 张正面」，"
                    "且之前已碰出该牌（牌面形态）")
                return ("bu", _sk)
            self._gang_reason = (
                "直杠（明杠）：碰牌区该垒为「1 张正面 + 3 张正面」，"
                "之前未碰过该牌（牌面形态）")
            return ("ming", _sk)

        # ⓪ 铁律：按「杠前 / 杠后手牌差集」判定类型与牌种（用户给定的规则）。
        #
        #   杠前记录手牌 → 点击杠 → 杠后记录手牌 → 比对差集
        #
        #   少 4 张同类 → 暗杠
        #       例：杠前 1筒x4 + 其他10张(共14)，杠后 其他10张 + 1张新牌
        #   少 3 张同类 → 直杠（明杠），且这 3 张的牌种应与上家刚打出的牌一致
        #       例：杠前 1筒x3 + 其他10张(共13)，杠后 其他10张 + 1张新牌
        #   少 1 张同类 → 补杠
        #       例：杠前 1筒x1 + 其他10张，且碰牌区已有 1筒，杠后 其他10张 + 1张新牌
        #
        # 差集是"直接看到手牌少了哪几张"，比牌源可靠，拿得到就以它为准。
        _diff_n, _diff_kind = self._gang_hand_diff_detail()
        if _diff_n > 0 and _diff_kind is not None:
            if _diff_n >= 4:
                self._gang_reason = (
                    "暗杠：杠后手牌少了 4 张 %s（杠前有 4 张，前后差集）"
                    % self._kind_name(_diff_kind))
                return ("an", _diff_kind)
            if _diff_n == 3:
                # 直杠：需与上家刚打出的牌一致（不一致也按直杠处理，但日志说明）
                if fallback_kind is not None and int(fallback_kind) == int(_diff_kind):
                    self._gang_reason = (
                        "直杠：杠后手牌少了 3 张 %s，与上家打出的牌一致（前后差集）"
                        % self._kind_name(_diff_kind))
                else:
                    self._gang_reason = (
                        "直杠：杠后手牌少了 3 张 %s（上家弃牌=%s，未对上但不影响判定）"
                        % (self._kind_name(_diff_kind),
                           self._kind_name(fallback_kind)
                           if fallback_kind is not None else "未识别"))
                return ("ming", _diff_kind)
            if _diff_n == 1:
                # 补杠：碰牌区应已有同种牌
                _ponged = any(m.type == "pong" and m.kind == _diff_kind
                              for m in self._melds)
                if _ponged:
                    self._gang_reason = (
                        "补杠：杠后手牌少了 1 张 %s，且碰牌区已有该牌（前后差集）"
                        % self._kind_name(_diff_kind))
                else:
                    self._gang_reason = (
                        "补杠：杠后手牌少了 1 张 %s（碰牌区未见同种牌，按少1张判补杠）"
                        % self._kind_name(_diff_kind))
                return ("bu", _diff_kind)
        # ① 补杠：之前碰过某种牌，自己手里还握着它的第 4 张
        #
        # 牌数守恒（用户确认的核心规则）：
        #   一种牌总共只有 4 张。碰占 3 张摊成副露，
        #   **碰完之后全世界只剩 1 张**，它只可能在自己手牌 / 牌墙 / 别人手里。
        #   所以：
        #     · 自己手牌有 1 张该牌  → 可以补杠
        #     · 自己手牌没有该牌    → 补不了（那张在别处）
        #
        # **只在"碰的牌种已知"时才能判补杠**：
        #   若碰的牌种未知（记录为 -1），就无从得知手牌里那张孤牌
        #   是不是被碰的牌 —— 手牌有 1 张只说明"自己手上只有 1 张"，
        #   剩下 3 张完全可能在牌墙或别人手里，跟这次的碰毫无关系。
        #   用户明确指出这种推断是错的，因此这里遇到牌种未知一律跳过，
        #   交给「杠前后手牌差集」（路径⓪）去解决 —— 那条路径直接看
        #   哪张牌从手牌消失了，不依赖碰的牌种。
        for m in list(self._melds):
            if m.type != "pong":
                continue
            if m.kind in (None, -1):
                # 牌种未知：不做任何推断（会在日志里说明）
                continue
            if hand.count(m.kind) >= 1:
                self._gang_reason = (
                    "补杠：已碰出 %s，自己手牌中还有第 4 张"
                    % self._kind_name(m.kind))
                return ("bu", m.kind)
        # ② 暗杠：手里某张牌攒够 4 张，暗杠的牌种就是它
        for k in sorted(set(hand)):
            if hand.count(k) >= 4:
                self._gang_reason = (
                    "暗杠：手牌中有 4 张 %s" % self._kind_name(k))
                return ("an", k)

        # ③ 明杠（直杠/点杠）：手里 3 张 + 上家打出的第 4 张
        if fallback_kind is not None:
            n_hand = hand.count(fallback_kind)
            if n_hand >= 1:
                self._gang_reason = (
                    "直杠：手牌中有 %d 张 %s，加上家打出的第 %d 张"
                    % (n_hand, self._kind_name(fallback_kind), n_hand + 1))
            else:
                # 手牌里一张都没有：多半是识别抖动/牌种误报，如实说明
                self._gang_reason = (
                    "直杠：上家打出 %s（手牌中未识别到同种牌，可能有识别偏差）"
                    % self._kind_name(fallback_kind))
            # ③ 正常直杠：牌源已知（上家打出 fallback_kind），判明杠。
            return ("ming", fallback_kind)
        else:
            # 用户规则（23:06）：直杠判定「缺一不可」——无 4 张同牌、
            # 无已碰的牌、**取到上家打出的牌**三条件必须同时满足。
            # 这里 fallback_kind 为 None（未取到上家打出的牌），不满足直杠条件，
            # 不能硬判为直杠；形态/差集也拿不到，按「杠(类型未知)」记账，
            # 避免错误判定。手牌张数仍按 gang -3 计算，不会卡死。
            self._gang_reason = (
                "杠类型无法确认：未取到上家打出的牌、手牌无 4 张同牌、无已碰的牌，"
                "按「杠(类型未知)」记账（不硬判直杠）")
            return ("", fallback_kind)

    def _gang_type(self, kind) -> str:
        """判断这次杠属于哪种：bu=补杠 / an=暗杠 / ming=明杠。"""
        return self._gang_plan(kind)[0]

    def _record_bu_gang(self, kind, trusted: bool = False) -> bool:
        """补杠：把已有的碰升级为杠，副露面数不变、手牌数也不变。

        Args:
            kind: 补杠的牌种
            trusted: kind 是否**可信**。只有来自「杠前后手牌差集」的结果才算可信——
                     那是直接观察到的"哪张牌从手牌消失"，
                     可以放心用来填充牌种未知的碰。
                     其它来源（上家弃牌等）不可信：手牌里那张孤牌到底是不是
                     被碰的牌完全无从得知（用户指正过这个错误推断）。

        匹配规则：
          · 碰的牌种已知 → 必须与 kind 相同才算同一次补杠
          · 碰的牌种未知(-1) → 仅当 trusted=True 时用 kind 反填，
            否则拒绝（宁可这次不记账，也不能记错牌种）
        """
        from robot.engine.state import Meld
        # 先找牌种已知且匹配的碰
        for i, m in enumerate(self._melds):
            if m.type != "pong":
                continue
            if m.kind in (None, -1):
                continue
            if kind is None or m.kind == kind:
                self._melds[i] = Meld(type="gang", kind=m.kind, gang_type="bu")
                self._emit_log(
                    "INFO",
                    "记录副露：补杠 %s（碰升级为杠，副露仍 %d 个，期望手牌 %d 张）"
                    % (self._kind_name(m.kind), len(self._melds),
                       self._expected_hand_size()))
                return True
        # 牌种未知的碰：仅在 kind 可信时反填
        if not trusted or kind is None:
            return False
        for i, m in enumerate(self._melds):
            if m.type != "pong":
                continue
            if m.kind not in (None, -1):
                continue
            self._melds[i] = Meld(type="gang", kind=int(kind), gang_type="bu")
            self._emit_log(
                "INFO",
                "记录副露：补杠 %s（原碰牌种未知，由杠前后手牌差集确定；"
                "碰升级为杠，副露仍 %d 个，期望手牌 %d 张）"
                % (self._kind_name(int(kind)), len(self._melds),
                   self._expected_hand_size()))
            return True
        return False

    def _primary_emulator_index(self) -> int:
        return self.robot.emulator_indexes[0] if self.robot.emulator_indexes else 0

    def _action_emulator_index(self):
        """返回应执行点击的模拟器索引。

        优先使用"实际识别出牌面"的那个模拟器，保证坐标与 display 一致；
        没有绑定任何模拟器时返回 None（此时不应点击，避免误操作）。
        """
        bound = list(self.robot.emulator_indexes or [])
        if not bound:
            # 未绑定模拟器的机器人不应操作任何画面
            return None
        getter = getattr(self.snapshot_provider, "get_last_index", None)
        if callable(getter):
            try:
                idx = getter()
                if idx is not None and idx in bound:
                    return idx
            except Exception:
                pass
        return bound[0]

    # ------------------------------------------------------------------
    # 执行
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 出牌时机判定
    # ------------------------------------------------------------------

    def _is_my_turn(self, snapshot: GameSnapshot) -> bool:
        """判断是否轮到该机器人出牌。

        **核心判据：画面上是否出现「请出牌」提示。**

        理由：多个机器人同时运行时，别人回合的画面里手牌同样可能是 13/14 张，
        用张数判断会让没轮到的机器人也参与决策（表现为同时弹出多个确认框）。
        只有「请出牌」提示出现，才说明真正轮到该机器人。

        检测顺序：
            1. 用户学习的提示模版（robot/templates/mahjong/others/ 中描述含"出牌"）
            2. 内置黄色提示文字检测（不依赖模版）
        """
        action = self._detect_action_opportunity()
        self._pending_action = action
        return action is not None

    def _detect_action_opportunity(self):
        """判断当前画面需要机器人做什么。

        返回：
            "discard"        -> 出现「请出牌」，轮到我出牌
            "pong"/"gang"/"hu"/"chi" -> 未出现「请出牌」，但出现了对应操作按钮
            None             -> 无事可做
        """
        # Poco 模式：用 Poco 控件判断请出牌/操作按钮
        if self._use_poco and self.poco_game is not None:
            try:
                return self.poco_game.detect_action()
            except Exception:
                return None

        shot = ""
        try:
            getter = getattr(self.snapshot_provider, "get_last_screenshot", None)
            if callable(getter):
                shot = getter() or ""
        except Exception:
            shot = ""
        if not shot:
            return None

        # 1) 主判据：「请出牌」提示
        try:
            rec = self._ensure_recognizer()
            if rec is not None:
                m = rec.find_turn_prompt(shot, self._turn_prompt_area())
                if m:
                    self._emit_log(
                        "INFO", "检测到「请出牌」提示：%s (conf=%.2f, 位置=%s)"
                        % (m.get("template", ""), m.get("conf", 0.0),
                           (m.get("x"), m.get("y"))))
                    return "discard"
        except Exception as e:
            logger.debug("出牌提示检测异常：%s", e)

        # 2) 没有「请出牌」时，检查碰/杠/胡按钮区域是否出现按钮
        try:
            from robot.region_store import RegionStore
            store = RegionStore()
            for purpose, action in (("hu", "hu"), ("gang", "gang"),
                                    ("pong", "pong"), ("chi", "chi")):
                for region in store.find_by_purpose(purpose):
                    thr = float(region.get("edge_threshold") or 0.085)
                    if self._region_has_content(shot, region["rect"],
                                                edge_threshold=thr):
                        self._emit_log(
                            "INFO", "检测到操作按钮「%s」：区域 %s %s"
                            % (region.get("name", purpose), region["key"],
                               region.get("desc", "")))
                        return action
        except Exception as e:
            logger.debug("操作按钮检测异常：%s", e)

        return None

    def _region_has_content(self, screenshot_path: str, rect,
                            std_threshold: float = 20.0,
                            edge_threshold: float = 0.085,
                            force: bool = False) -> bool:
        """判断指定区域内是否出现"有内容"的按钮。

        实测：牌桌空白区域的灰度标准差也可能很高（绿色渐变背景），
        所以主要看**边缘密度**——按钮/文字出现时边缘显著增多。
            空白桌面 : edge ≈ 0.06 ~ 0.073
            有按钮/字: edge ≈ 0.10 ~ 0.20
        阈值可在区域配置里用 edge_threshold 字段覆盖。
        """
        try:
            import cv2
            img = cv2.imread(screenshot_path)
            if img is None:
                return False
            h, w = img.shape[:2]
            # rect 为相对比例 [x1, y1, x2, y2]，换算成像素并夹取到画面内
            px1 = max(0, min(w, int(round(rect[0] * w))))
            py1 = max(0, min(h, int(round(rect[1] * h))))
            px2 = max(0, min(w, int(round(rect[2] * w))))
            py2 = max(0, min(h, int(round(rect[3] * h))))
            x1, x2 = sorted([px1, px2])
            y1, y2 = sorted([py1, py2])
            if x2 - x1 < 4 or y2 - y1 < 4:
                return False
            crop = img[y1:y2, x1:x2]
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            std = float(gray.std())
            edges = cv2.Canny(gray, 60, 160)
            edge_ratio = float((edges > 0).mean())
            has = (std >= std_threshold and edge_ratio >= edge_threshold)
            logger.debug("区域内容检测: std=%.1f edge=%.4f (阈值 edge>=%.3f) -> %s",
                         std, edge_ratio, edge_threshold, has)
            if force:
                logger.info("区域内容检测: std=%.1f edge=%.4f 阈值=%.3f -> %s",
                            std, edge_ratio, edge_threshold, has)
            return has
        except Exception as e:
            logger.debug("区域内容检测异常：%s", e)
            return False

    def _ensure_recognizer(self):
        """确保识别器可用（提示检测不依赖截图管线）。"""
        if getattr(self, "recognizer", None) is not None:
            return self.recognizer
        try:
            from robot.recognizer import MahjongRecognizer
            from core.cv_matcher import CVMatcher
            self.recognizer = MahjongRecognizer(
                CVMatcher(1920, 1080, threshold=0.5))
            logger.info("已创建用于提示检测的识别器")
        except Exception as e:
            logger.warning("创建识别器失败：%s", e)
            self.recognizer = None
        return self.recognizer

    def _turn_prompt_area(self):
        """取「请出牌」提示的搜索区域（相对比例）。"""
        try:
            from robot.region_store import RegionStore
            r = RegionStore().get("turn_prompt")
            if r and r.get("rect"):
                return list(r["rect"])
        except Exception:
            pass
        try:
            return (self.kb.ui_regions or {}).get("turn_prompt_area")
        except Exception:
            return None

    def _find_tile_center(self, snapshot: GameSnapshot, kind: int):
        """在识别结果中找到指定牌种的中心坐标（截图坐标系）。

        若该牌种正是"刚摸到的牌"，优先取最右边那张（符合"打掉刚摸的牌"）。
        """
        # Poco 模式：用 Poco 控件定位手牌
        if self._use_poco and self.poco_game is not None:
            try:
                return self.poco_game.find_tile_center(kind)
            except Exception:
                return None

        boxes = getattr(snapshot, "hand_boxes", None) or []
        kinds = list(snapshot.hand or [])
        matches = []
        for i, k in enumerate(kinds):
            if k != kind or i >= len(boxes):
                continue
            x1, y1, x2, y2 = boxes[i]
            matches.append(((x1 + x2) // 2, (y1 + y2) // 2, i))
        if not matches:
            return None
        matches.sort(key=lambda t: t[2])  # 按从左到右
        if snapshot.drawn is not None and kind == snapshot.drawn:
            cx, cy, _ = matches[-1]   # 刚摸的牌在最右
        else:
            cx, cy, _ = matches[0]
        return (cx, cy)

    def _resolve_display_id(self, em_index: int):
        """解析游戏所在 display。

        MuMu 多标签模式下，游戏常在 display>0，而桌面在 display 0。
        若 display_id 为空时直接 input，事件会落到 display 0（桌面），
        表现就是"一打牌就切到桌面"。这里必须先解析出来。
        """
        em = self.emulator_manager
        inst = em.instances.get(em_index)
        if inst is None:
            return None
        if inst.display_id is not None:
            return inst.display_id
        did = None
        try:
            did = em.get_display_id(em_index)
        except Exception as e:
            logger.debug("get_display_id 失败：%s", e)
        if did is None:
            try:
                did = em.refresh_display_id(em_index)
            except Exception as e:
                logger.debug("refresh_display_id 失败：%s", e)
        inst.display_id = did
        return did

    def _double_click(self, em_index: int, x: int, y: int) -> bool:
        """双击（打牌需要双击才生效）。"""
        return self._click_at(em_index, x, y, times=2)

    def _click_at(self, em_index: int, x: int, y: int, times: int = 1,
                  device_coord: bool = False) -> bool:
        """在坐标 (x, y) 处点击 times 次。

        device_coord=False：输入是**截图坐标**，内部做截图→设备换算
        （识图模式 / 颜色检测定位，截图分辨率可能被 scrcpy 缩放）。
        device_coord=True：输入**已是设备像素坐标**（Poco 控件定位，
        `PocoGameProvider._node_center` 已用设备 2340x1080 基准换算），
        直接使用，**不再二次换算**——否则 Poco 坐标会被当作截图坐标
        再放大一次，落到屏幕底部（实测：准备按钮 (1170,827) 被放大成
        (1426,1006) 点到了底部）。
        """
        times = max(1, int(times))
        # 记录"最后一次真正有动作"的时间（看门狗用）
        try:
            self._progress_ts = time.time()
        except Exception:
            pass
        # **已请求停止 → 不再点击**（用户 12-17）：
        # 「优雅停止超时，强制停止剩余 N 个机器人」之后 3 秒还能看到
        # 「幺地人：已点击【过】」（实测 19:27:20 强制停止 → 19:27:23 仍在点）。
        # 停止是"当前这一步做完才退"，加这道闸就能立刻收手。
        if getattr(self, "_stop_requested", False):
            return False
        em = self.emulator_manager
        if em is None:
            return False
        # **点击前失效 step 的 dump 缓存**（用户 12-10）：点击会改变界面，
        # 缓存的树随即陈旧 → 必须重新 dump（否则后续判断基于旧树）。
        try:
            _pgx = getattr(self, "poco_game", None)
            if _pgx is not None:
                _pgx.invalidate_step_root()
        except Exception:
            pass
        inst = em.instances.get(em_index)
        if inst is None or not inst.connected:
            # **静默失败改为告警**（用户 12-16）：原来这里直接 return False
            # 没有任何日志 → 模拟器没连 adb（只连了 Poco）时，所有点击
            # 静默失败，调用方以为"点过了"→ 反复重试形成无日志死循环
            # （实测：跑得快 5♥ 提不起，115 次「补点提起」刷屏）。
            try:
                self._emit_log_throttled(
                    "ERROR",
                    "点击失败：模拟器 %s 未连接 adb（inst=%s connected=%s）"
                    "→ 请先在模拟器列表点「连接」" % (
                        em_index, inst is not None,
                        bool(getattr(inst, "connected", False))),
                    key="click_no_inst_%s" % em_index, interval=8.0)
            except Exception:
                pass
            return False

        # 关键：先解析游戏所在 display，避免点击落到 display 0（桌面）
        display_id = self._resolve_display_id(em_index)
        if display_id is None:
            self._emit_log("ERROR",
                           "无法确定模拟器 %d 的游戏 display，已放弃点击"
                           "（避免误点到桌面）" % em_index)
            return False

        # 通道选择：
        #   - **真机**：不用 sendevent！
        #     真机 /dev/input/eventX 属 root:input，shell 写会 Permission denied
        #     （Android 11+ 收紧，实测确认）。真机的双击由
        #     emulator_manager.click(times=2) 内部走 input motionevent 连发。
        #   - 模拟器 display != 0：用 sendevent（多屏更可靠）
        #   - 其它：普通 input
        _is_phone = bool(getattr(inst, "is_phone", False))
        use_sendevent = False
        touch_dev = None
        if not _is_phone:
            try:
                touch_dev = em.get_touch_device(em_index)
            except Exception as e:
                logger.debug("取触摸设备失败：%s", e)
            if touch_dev and display_id != 0:
                xmax = getattr(inst, "touch_x_max", 0) or 0
                ymax = getattr(inst, "touch_y_max", 0) or 0
                if not (xmax and ymax):
                    try:
                        xmax, ymax = em.adb.get_touch_ranges(
                            getattr(inst, "serial", None), touch_dev)
                        inst.touch_x_max, inst.touch_y_max = xmax, ymax
                    except Exception:
                        pass
                use_sendevent = bool(xmax and ymax)
        channel = "sendevent" if use_sendevent else (
            "input -d %s" % display_id if display_id != 0 else "input")
        logger.info("%s: emu=%d display=%s channel=%s pos=(%d,%d)",
                    "双击" if times >= 2 else "单击", em_index, display_id,
                    channel, x, y)
        # 截图分辨率（scrcpy 会缩放画面，截图坐标 != 设备坐标）
        # **device_coord=True 时不需要**（用户 12-16）：Poco 控件定位已经
        # 返回设备像素，不做截图→设备换算 → 这里白读截图（还刷屏
        # "使用默认截图分辨率 1920x888"，实测 40 秒 153 条）。
        sw, sh = 0, 0
        if not device_coord:
            try:
                getter = getattr(self.snapshot_provider, "get_last_size", None)
                if callable(getter):
                    size = getter() or (0, 0)
                    if size and size[0] > 0 and size[1] > 0:
                        sw, sh = int(size[0]), int(size[1])
            except Exception:
                pass

            # 如果 get_last_size 失败，从截图文件获取分辨率
            if sw <= 0 or sh <= 0:
                try:
                    getter = getattr(self.snapshot_provider,
                                     "get_last_screenshot", None)
                    if callable(getter):
                        shot = getter() or ""
                        if shot:
                            import cv2
                            img = cv2.imread(shot)
                            if img is not None:
                                sh, sw = img.shape[:2]
                                logger.info("从截图文件获取分辨率: %dx%d",
                                            sw, sh)
                except Exception:
                    pass

            # 如果仍然获取不到，使用默认分辨率 1920x888
            if sw <= 0 or sh <= 0:
                sw, sh = 1920, 888
                logger.warning("使用默认截图分辨率 1920x888")

        # 坐标换算：截图坐标系 -> 设备物理坐标系
        dx, dy = x, y
        dev_w, dev_h = 0, 0
        try:
            dev_w, dev_h = em.get_screen_size(em_index)
        except Exception:
            dev_w, dev_h = 0, 0

        # 如果获取不到设备分辨率，使用默认值
        if dev_w <= 0 or dev_h <= 0:
            dev_w, dev_h = 2340, 1080
            logger.warning("使用默认设备分辨率 2340x1080")

        # 截图是横屏（scrcpy landscape），设备 wm size 却报竖屏（1080x2340）——
        # 游戏实际渲染是横屏 2340x1080，必须交换成横屏，否则
        # dx=x*1080/1920、dy=y*2340/888 会把点击放大错位，点到手牌区外
        # 导致出牌点击"画面无变化"（实测 11:41 机器人1 双击 2条 未生效）。
        if sw > sh and dev_h > dev_w:
            _old_wh = (dev_w, dev_h)
            dev_w, dev_h = dev_h, dev_w
            logger.info("坐标换算: 截图横屏 %dx%d / 设备竖屏 %dx%d -> 交换为 %dx%d",
                        sw, sh, _old_wh[0], _old_wh[1], dev_w, dev_h)

        # 真机：应用渲染区比整屏窄（挖孔/导航栏），需要扣除 inset
        inset_left = int(getattr(inst, "app_inset_left", 0) or 0)
        inset_top = int(getattr(inst, "app_inset_top", 0) or 0)
        app_w = max(1, dev_w - inset_left)
        app_h = max(1, dev_h - inset_top)

        if device_coord:
            # Poco 控件定位已返回**设备像素**坐标，直接使用，
            # 不做截图→设备换算（否则会二次放大，点到屏幕底部）。
            dx, dy = x, y
        elif (dev_w != sw or dev_h != sh) or inset_left or inset_top:
            if inset_left or inset_top:
                # 截图是"应用区"的画面，设备坐标要加回被挖孔占掉的部分
                dx = int(round(x * app_w / float(sw))) + inset_left
                dy = int(round(y * app_h / float(sh))) + inset_top
                logger.info("坐标换算(真机): 截图(%d,%d)/%dx%d -> 应用区 + 挖孔(%d,%d)"
                            " -> 设备(%d,%d)/%dx%d",
                            x, y, sw, sh, inset_left, inset_top, dx, dy, dev_w, dev_h)
            else:
                dx = int(round(x * dev_w / float(sw)))
                dy = int(round(y * dev_h / float(sh)))
                logger.info("坐标换算: 截图(%d,%d)/%dx%d -> 设备(%d,%d)/%dx%d",
                            x, y, sw, sh, dx, dy, dev_w, dev_h)
        # 注意：**不要**在这里把 sw/sh 改成设备分辨率。
        #   em.click 的 sendevent 分支自己用 inst.touch_x_max 换算，
        #   而把 sw/sh 改成设备尺寸会让非 sendevent 分支拿到错误的缩放基准。
        try:
            # 一次性把 times 交给 em.click：
            # 真机双击它内部用 input motionevent 连发（input tap 太慢，
            # 两次间隔 0.529 秒 > 安卓双击阈值 0.3 秒 → 不认双击）。
            # device_coord=True 时 sw/sh 未探测（保持 0）→ 传设备分辨率兜底，
            # 避免下游拿 0 当缩放基准。
            em.click(em_index, dx, dy, display_id, use_sendevent,
                     screen_w=sw or dev_w, screen_h=sh or dev_h,
                     times=times)
        except Exception as e:
            logger.warning("点击失败：%s", e)
            return False
        return True

    def _execute(self, decision: Decision, snapshot: GameSnapshot,
                 my_turn: Optional[bool] = None) -> None:
        self._acted_this_step = False
        # **计时**（用户 12-10）：定位"识别到手牌 → 点击"之间的耗时
        _t_exec = time.time()
        if decision.action == "discard" and decision.recommended is not None:
            # 只有轮到自己出牌（14 张手牌或出现"请出牌"）才真正打出
            if my_turn is None:
                _t_mt = time.time()
                my_turn = self._is_my_turn(snapshot)
                _mt_ms = int((time.time() - _t_mt) * 1000)
                if _mt_ms >= 200:
                    self._emit_log(
                        "INFO", "[耗时] _is_my_turn 用时 %d ms" % _mt_ms)
            if not my_turn:
                _hn = (len(snapshot.hand_with_drawn()) if self._use_poco
                       else len(snapshot.hand or []))
                self._emit_log("INFO", "暂未轮到我出牌（手牌 %d 张），跳过打牌"
                               % _hn)
                return
            name = self.tiles.kind_name(decision.recommended)
            if self.dry_run:
                self._emit_log("INFO", "[dry-run] 只记录不点击：打出 %s" % name)
                return
            em_index = self._action_emulator_index()
            if em_index is None:
                self._emit_log("WARN", "机器人未绑定模拟器，已跳过点击")
                return
            _t_fc = time.time()
            center = self._find_tile_center(snapshot, decision.recommended)
            _fc_ms = int((time.time() - _t_fc) * 1000)
            if _fc_ms >= 200:
                self._emit_log(
                    "INFO", "[耗时] 找牌面坐标用时 %d ms" % _fc_ms)
            if center is None:
                self._emit_log("WARN", "未找到 %s 的牌面坐标，无法点击" % name)
                # 连续 2 次找不到牌面坐标 → 全屏判定当前界面
                if self._bump_fail("discard"):
                    return self._screen_fallback("discard")
                return
            x, y = center
            # 出牌：点击 + 校验（对比前后界面，失败重试一次）
            _before = {
                "shot": self._current_shot(),
                "hand_n": len(getattr(snapshot, "hand", None) or []),
                # 用户方案（11-10）：出牌校验改查「出牌牌张是否 -1」，
                # 比"手牌总数减少"更准：出牌后摸牌补回（14 张）或牌河/副露
                # 干扰时，总数可能不变，但出的那张牌一定少 1 张。
                "discard_kind": decision.recommended,
                "discard_count": (snapshot.hand_with_drawn()
                                  if hasattr(snapshot, "hand_with_drawn")
                                  else (getattr(snapshot, "hand", None) or [])
                                  ).count(decision.recommended),
            }
            _t_click = time.time()
            _ok, _reason, _retried = self._click_with_verify(
                "出牌", em_index, x, y, times=2, before=_before,
                device_coord=bool(self._use_poco
                                  and self.poco_game is not None))
            _click_ms = int((time.time() - _t_click) * 1000)
            if _click_ms >= 300:
                self._emit_log(
                    "INFO", "[耗时] 点击出牌用时 %d ms" % _click_ms)
            if _ok:
                self._acted_this_step = True
                self._mark_activity()
                self._emit_log("INFO", "双击打出 %s at (%d,%d) display=%s（校验通过：%s）"
                               % (name, x, y, getattr(
                                   self.emulator_manager.instances.get(em_index),
                                   "display_id", "?"), _reason))
                if _retried:
                    self._emit_log("INFO", "出牌是重试后才生效的（首次可能被动画遮挡）")
                # **措辞按用户 12-21 规范**：
                #   「打出5筒，step结束，通知下家开始问询」
                self._emit_log(
                    "INFO", "打出%s，step结束，通知下家开始问询" % name)
                # 出牌完成 → 碰/杠后的"仍是本机回合"标记复位
                self._after_meld_turn = False
                # 记录出牌：别的机器人碰/杠时要从这里拿"上一家打出的牌"
                try:
                    if self.scheduler is not None:
                        self.scheduler.record_discard(self.robot.id,
                                                      decision.recommended)
                        # **记录出牌顺序**（用户 16:23）：
                        # 后续问询按实际出牌轮转顺序走，
                        # 避免每次从固定顺序开始、反复错开。
                        self.scheduler.record_play_order(self.robot.id)
                        self.scheduler.note_ask_success(self.robot.id)
                except Exception:
                    pass
                # 记住打牌前的手牌签名，用来识别"画面还没刷新"的旧帧
                self._last_discard_sig = tuple(snapshot.hand)
                self._last_discard_ts = time.time()
                # 给游戏动画和 5fps 推流一点时间，避免下一轮立刻读到旧帧
                time.sleep(0.6)
            else:
                self._emit_log("ERROR", "双击打出 %s 失败" % name)
            return

        if self.dry_run:
            self._emit_log("INFO", "[dry-run] 只记录不点击：%s" % decision.action)
            return
        if decision.action in ("win", "pass", "pong", "gang", "chi"):
            self._acted_this_step = True
            self._emit_log("INFO", "点击操作按钮：%s" % decision.action)
        else:
            self._emit_log("INFO", "无操作（idle）")

    # ------------------------------------------------------------------
    # 日志辅助
    # ------------------------------------------------------------------

    def _describe_hand(self, snapshot) -> str:
        """把手牌拼成可读文本：牌名 + 花色标记。

        花色由图案结构特征判定（不依赖模板），标记为 ✓ 表示判定明确；
        牌名后的 ? 表示该牌种还没有对应的模版（点数待学习）。
        """
        try:
            from robot.paths import load_tiles
            T = load_tiles()
        except Exception:
            T = None
        parts = []
        suits = list(getattr(snapshot, "hand_suits", []) or [])
        confs = list(getattr(snapshot, "hand_suit_confident", []) or [])
        # 含摸牌张：Poco 模式摸牌张在 drawn，须一并展示；
        # 识图模式 hand 已含摸牌（drawn 是末张标记），直接用 hand 防双算。
        try:
            if self._use_poco:
                hand = list(snapshot.hand_with_drawn())
            else:
                hand = list(snapshot.hand or [])
        except Exception:
            hand = list(snapshot.hand or [])
        for i, k in enumerate(hand):
            name = T.kind_name(k) if T else str(k)
            mark = ""
            if i < len(suits) and suits[i] is not None:
                mark = "✓" if (i < len(confs) and confs[i]) else "?"
            parts.append(name + mark)
        return " ".join(parts)

    def _emit_decision_log(self, decision) -> None:
        """输出详细决策依据：打出哪张、为什么、候选对比。"""
        lines = []
        if decision.action == "discard" and decision.recommended is not None:
            name = self._kind_name(decision.recommended)
            lines.append("决策：打出 %s" % name)
            if decision.reasoning:
                lines.append("  原因：%s" % decision.reasoning)
            alts = list(getattr(decision, "alternatives", None) or [])
            if alts:
                lines.append("  候选对比（★= 本次选择）：")
                for a in alts[:6]:
                    mark = "★" if a.kind == decision.recommended else " "
                    flag = " 禁用" if False else ""
                    lines.append(
                        "    %s %-5s 向听%-2d 进张%-3d 已见%-2d 评分%.1f"
                        % (mark, getattr(a, "name", "?"), a.shanten,
                           a.draw_total, a.safety, a.score))
        else:
            lines.append("决策：%s%s" % (
                decision.action,
                (" - " + decision.reasoning) if decision.reasoning else ""))
        self._emit_log("INFO", chr(10).join(lines))

    def _kind_name(self, kind: int) -> str:
        if kind is None:
            return "无"
        try:
            from robot.decision_library import kind_name
            return kind_name(kind)
        except Exception:
            return str(kind)

    # ------------------------------------------------------------------
    # 位置标签（用户 01-01：日志前缀加机器人位置）
    # ------------------------------------------------------------------

    #: 位置缓存有效期（秒）——位置在一局内不变，隔几秒刷新一次即可
    POS_CACHE_TTL = 5.0

    def _position_label(self) -> str:
        """本机相对庄家的位置标签（用于日志前缀）。

        麻将（mj_banker_side）：dealer→庄家 / down→庄下 / up→庄对 / up2→庄上
        幺地人（ydr_banker_side）：down→庄家 / left→庄下 / right→庄上
        识图模式或未识别 → ""（不加标签）

        结果缓存 POS_CACHE_TTL 秒，避免每行日志都 dump 控件树。
        """
        now = time.time()
        _cached = getattr(self, "_pos_label_cache", None)
        _ts = float(getattr(self, "_pos_label_ts", 0.0) or 0.0)
        if _cached is not None and (now - _ts) < self.POS_CACHE_TTL:
            return _cached
        label = ""
        try:
            poco = getattr(self, "poco_game", None)
            if poco is not None and getattr(self, "_use_poco", False):
                # 麻将：按庄家方位
                if hasattr(poco, "mj_banker_side"):
                    try:
                        side = poco.mj_banker_side()
                    except Exception:
                        side = ""
                    label = {
                        "dealer": "庄家",
                        "down": "庄下",
                        "up": "庄对",
                        "up2": "庄上",
                    }.get(side, "")
                # 幺地人（麻将认不出时才试）
                if not label and hasattr(poco, "ydr_banker_side"):
                    try:
                        side2 = poco.ydr_banker_side()
                    except Exception:
                        side2 = ""
                    label = {
                        "down": "庄家",
                        "left": "庄下",
                        "right": "庄上",
                    }.get(side2, "")
        except Exception:
            label = ""
        self._pos_label_cache = label
        self._pos_label_ts = now
        return label

    def _log_prefix(self) -> str:
        """日志前缀：`[机器人1][庄家]`（位置未识别时只有 `[机器人1]`）。"""
        name = getattr(self.robot, "name", "?")
        pos = self._position_label()
        return "[%s][%s]" % (name, pos) if pos else "[%s]" % name

    def _emit_log(self, level: str, message: str) -> None:
        flat = message.replace(chr(10), " | ")
        # **日志前缀带位置**（用户 01-01）：[机器人1][庄家] ...
        getattr(logger, level.lower(), logger.info)("%s %s",
                                                    self._log_prefix(), flat)
        if _HAS_QT:
            self.log_signal.emit(level, message)

