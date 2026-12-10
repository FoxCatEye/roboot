from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QToolTip, QSystemTrayIcon, QMenu,
    QApplication
)
from PySide6.QtCore import QTimer, QRect, QEvent
from PySide6.QtGui import QCursor, QIcon, QAction
import os
import sys
from ui.functional_panel import FunctionalPanel
from ui.script_dialog import ScriptDialog
from ui.task_dialog import TaskDialog
from config import themes
from ui.tips import show_tip
import logging

logger = logging.getLogger(__name__)

class MainWindow(QMainWindow):
    APP_TITLE = "自动化测试工具"

    def __init__(self, emulator_manager, template_manager, script_engine,
                 screenshot_service, cv_matcher, task_engine=None):
        super().__init__()
        self.em = emulator_manager
        self.tm = template_manager
        self.se = script_engine
        self.ss = screenshot_service
        self.cv = cv_matcher
        self.te = task_engine
        self._closing = False          # 关闭流程幂等标记（见 closeEvent）
        self.APP_TITLE = self._build_app_title()
        self.setWindowTitle(self.APP_TITLE)
        self.setMinimumSize(1536, 864)
        self.resize(1536, 864)
        themes.apply_theme(QApplication.instance(), themes.current_theme())

        self._init_ui()
        self._refresh_all()
        self._setup_tray_icon()

    @staticmethod
    def _build_app_title():
        """读取 VERSION 生成主窗口标题，如：自动化测试工具 v1.2.4"""
        version = ""
        candidates = []
        try:
            if getattr(sys, 'frozen', False):
                candidates.append(os.path.join(os.path.dirname(sys.executable), "VERSION"))
            else:
                candidates.append(os.path.join(
                    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "VERSION"))
        except Exception:
            pass
        for p in candidates:
            try:
                if os.path.exists(p):
                    version = open(p, "r", encoding="utf-8").read().strip()
                    break
            except Exception:
                continue
        base = "自动化测试工具"
        if version:
            return f"{base} v{version}"
        return base

    def _setup_tray_icon(self):
        import sys
        # PyInstaller onedir 模式下 sys._MEIPASS 语义可能与 onefile 不同（指向 _internal/），
        # 且部分构建可能未设置。做候选路径列表，按优先级取第一个存在的文件。
        if getattr(sys, 'frozen', False):
            candidates = []
            meipass = getattr(sys, '_MEIPASS', None)
            if meipass:
                candidates.append(os.path.join(meipass, "assets", "app_icon.png"))
                candidates.append(os.path.join(meipass, "_internal", "assets", "app_icon.png"))
            exe_dir = os.path.dirname(sys.executable)
            candidates.append(os.path.join(exe_dir, "assets", "app_icon.png"))
            candidates.append(os.path.join(exe_dir, "_internal", "assets", "app_icon.png"))
            icon_path = None
            for c in candidates:
                try:
                    if os.path.exists(c):
                        icon_path = c
                        break
                except Exception:
                    continue
            if icon_path is None:
                # 都找不到时，QIcon 会返回 null icon，_setup 直接 return 不装托盘
                icon_path = candidates[0] if candidates else "app_icon.png"
        else:
            icon_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "app_icon.png")
        tray_icon = QIcon(icon_path)
        if tray_icon.isNull():
            return

        self.tray = QSystemTrayIcon(tray_icon, self)
        self.tray.setToolTip("自动化测试工具")
        self.tray.activated.connect(self._on_tray_activated)

        menu = QMenu()
        show_action = QAction("显示主窗口", self)
        show_action.triggered.connect(self.showNormal)
        show_action.triggered.connect(self.activateWindow)
        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self.close)
        menu.addAction(show_action)
        menu.addSeparator()
        menu.addAction(quit_action)

        self.tray.setContextMenu(menu)
        self.tray.show()

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            if self.isMinimized() or not self.isVisible():
                self.showNormal()
                self.activateWindow()

    def closeEvent(self, event):
        """关闭窗口前必须把机器人线程**停干净**。

        崩溃根因（Windows 事件日志）：
          故障模块 Qt6Core.dll，异常代码 0xc0000409（__fastfail / qFatal 断言）
          以前这里只隐藏托盘就 close，没有停止 RobotLoop（QThread）。
          窗口销毁后线程仍在跑，继续 log_signal.emit(...) 发往已销毁的控件，
          Qt 内部断言失败 → 整个进程被 qFatal 终止（无 Python Traceback）。

        处理顺序：
          1. 请求所有机器人停止
          2. **等待线程真正退出**（带超时，避免卡死界面）
          3. 停掉定时器，解除信号连接
          4. 最后才真正关闭窗口
        """
        if getattr(self, "_closing", False):
            event.accept()
            return
        self._closing = True

        # 1) 请求停止
        try:
            if getattr(self, "_robot_manager", None) is not None:
                self._robot_manager.stop_all()
        except Exception:
            pass

        # 2) 等线程真正结束（QThread.wait）
        try:
            mgr = getattr(self, "_robot_manager", None)
            if mgr is not None:
                for r in mgr.list_robots():
                    loop = getattr(r, "_loop", None)
                    if loop is None:
                        continue
                    try:
                        if loop.isRunning():
                            if not loop.wait(3000):      # 最多等 3 秒
                                loop.terminate()          # 兜底强杀
                                loop.wait(1000)
                    except Exception:
                        pass
        except Exception:
            pass

        # 3) 停掉面板的定时刷新，避免关闭过程中再访问已销毁控件
        try:
            panel = getattr(self, "_robot_panel", None)
            timer = getattr(panel, "_timer", None) if panel is not None else None
            if timer is not None:
                timer.stop()
        except Exception:
            pass

        if hasattr(self, 'tray'):
            self.tray.hide()
        super().closeEvent(event)

    def _init_ui(self):
        self.func_panel = FunctionalPanel(
            self.em, self.tm, self.se, self.ss, self.cv
        )
        if self.te:
            self.func_panel.set_task_engine(self.te)
        self.func_panel.refresh_requested.connect(self._refresh_all)
        self.func_panel.connect_requested.connect(self._on_connect)
        self.func_panel.disconnect_requested.connect(self._on_disconnect)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.func_panel)
        self.setCentralWidget(container)
        self.statusBar().showMessage("就绪")

        # 机器人第 5 列（特性开关，默认关闭；出错不影响主流程）
        self._robot_panel = None
        self._robot_manager = None
        self._robot_log_area = None
        try:
            from config.app_config import get as _cfg_get
            if _cfg_get("ui.show_robot_panel", False):
                self._attach_robot_panel()
        except Exception as e:
            self.statusBar().showMessage("机器人面板未启用：%s" % e, 3000)

    def _attach_robot_panel(self):
        """把 RobotPanel 与「每个机器人的决策日志区」挂到顶部 splitter 右侧。

        布局（从左到右）：
            模拟器 [| 模板 | 脚本任务] | 机器人管理 | 决策日志区
        其中模板/脚本任务列由 ui.show_template_panel / ui.show_script_task_panel 控制。
        每新增一个机器人，右侧日志区就多出一块该机器人的专属决策日志面板。
        """
        from robot.manager import RobotManager
        from robot.ui.robot_panel import RobotPanel
        from robot.ui.robot_log_panel import RobotLogArea

        mgr = RobotManager(
            emulator_manager=self.em,
            screenshot_service=self.ss,
            template_manager=self.tm,
        )
        panel = RobotPanel(self, manager=mgr)
        log_area = RobotLogArea(self)
        self._robot_manager = mgr
        self._robot_panel = panel
        self._robot_log_area = log_area

        # 机器人新增/删除 → 右侧日志区同步增删
        panel.robot_added.connect(lambda r: log_area.ensure_panel(r))
        panel.robot_removed.connect(lambda rid: log_area.remove_panel(rid))
        # 日志与决策 → 路由到该机器人的专属面板
        panel.log_line.connect(lambda rid, lvl, msg: log_area.append(rid, lvl, msg))
        panel.decision_made.connect(lambda rid, d: log_area.append_decision(rid, d))
        # 运行过程日志 → 主界面「执行日志」（决策日志不在此列，见 RobotPanel._on_robot_log）
        panel.log_message.connect(self._append_exec_log)
        # 人工确认：机器人线程阻塞等待，主线程弹窗后回填
        panel.confirm_requested.connect(self._on_confirm_requested)
        # **幺地人统计确认**（用户 11-18）
        panel.ydr_confirm_requested.connect(self._on_ydr_confirm_requested)
        # **幺地人操作确认**（用户 11-20）
        panel.ydr_action_requested.connect(self._on_ydr_action_requested)
        # **吃组合选择**（用户 11-20）
        panel.ydr_chow_choose_requested.connect(self._on_ydr_chow_choose)

        splitter = getattr(self.func_panel, "_top_splitter", None)
        if splitter is not None:
            before = splitter.count()
            splitter.addWidget(panel)
            # **执行日志**（用户 12-01：与决策日志位置对换）
            #   → 决策日志区移到垂直 splitter 底部
            _exec_log = getattr(self.func_panel, "_exec_log_widget", None)
            if _exec_log is not None:
                splitter.addWidget(_exec_log)
            try:
                idx_robot = before
                idx_log = before + 1
                splitter.setStretchFactor(idx_robot, 2)
                splitter.setStretchFactor(idx_log, 3)
                sizes = list(splitter.sizes())
                while len(sizes) < splitter.count():
                    sizes.append(200)
                # 模拟器列收紧，机器人列 320，日志列吃剩余
                total = sum(sizes) or 1200
                sizes[0] = max(160, int(total * 0.22))
                sizes[idx_robot] = max(240, int(total * 0.28))
                rest = max(260, total - sizes[0] - sizes[idx_robot])
                sizes[idx_log] = rest
                splitter.setSizes(sizes)
            except Exception:
                pass
            # **决策日志区** → 垂直 splitter 底部（替换占位）
            try:
                _vs = getattr(self.func_panel, "_v_splitter", None)
                _ph = getattr(self.func_panel, "_bottom_placeholder", None)
                if _vs is not None and _ph is not None:
                    _i = _vs.indexOf(_ph)
                    if _i >= 0:
                        _vs.insertWidget(_i, log_area)
                        _ph.setParent(None)
            except Exception:
                pass
        else:
            # splitter 尚未建立时降级：作为容器右侧子组件
            layout = self.centralWidget().layout()
            if layout is not None:
                layout.addWidget(panel)
                layout.addWidget(log_area)

        # 已存在的机器人（如从配置恢复）先建好面板
        for robot in mgr.list_robots():
            log_area.ensure_panel(robot)

        self.statusBar().showMessage("机器人面板已启用", 2000)

    def _ydr_act_sort_key(self, item) -> tuple:
        """确认队列排序键（用户 11-20）：
        ① 操作优先级（出牌确认 prio=-1 即摸牌后出牌，最先；
           胡0 > 吐1 > 杀2 > 碰3 > 吃4）
        ② 同级：摸牌者优先（from_draw=True 前）；
           都是别人打牌的问询 → 座位序（robot 列表顺序，
           出牌者下家优先由游戏规则保证——按 robot 序升序）。"""
        ai = item[1]
        robot = item[0]
        robots = getattr(getattr(self, "_robot_manager", None),
                         "robots", []) or []
        try:
            _seat = robots.index(robot)
        except ValueError:
            _seat = 99
        # **同级按被操作牌位置**（用户 12-09）：loc0 > loc3 > loc1
        _loc_rank = {"loc0": 0, "loc3": 1, "loc1": 2}.get(
            ai.get("eaten_loc", ""), 3)
        return (ai.get("prio", 9),
                0 if ai.get("from_draw") else 1,
                _loc_rank,
                _seat)

    def _on_ydr_action_requested(self, robot, action_info) -> None:
        """幺地人操作确认（用户 11-20）：展示决策，确认/取消。

        **多机器人协调**（用户 11-20）：多个确认同时到达时按
        （操作优先级，摸牌优先，座位序）串行弹窗；一个操作型确认
        （吃/碰/杀/吐）被确认执行后，其余排队中的操作型确认
        **通知失效**（操作权已被上家拿走，系统自动取消按钮），
        不再弹窗。
        """
        # 入队（队列在实例上，跨多次信号累积）
        if not hasattr(self, "_ydr_act_queue"):
            self._ydr_act_queue = []
        self._ydr_act_queue.append((robot, action_info))
        # 已有弹窗在跑（重入保护）
        if getattr(self, "_ydr_act_active", False):
            # **抢占判定**（用户 12-10）：新确认优先级更高 → 关掉当前弹窗，
            # 让它重新排队。worker 仍在 _ydr_wait_action_confirm 等待
            #（我们没答复它），稍后会重新弹窗。
            try:
                _box = getattr(self, "_ydr_act_box", None)
                _cur_ai = getattr(self, "_ydr_act_current_ai", None)
                _cur_robot = getattr(self, "_ydr_act_current", None)
                if _box is not None and _cur_ai is not None:
                    # **排除同一机器人**（用户 12-10）：同一机器人的两个
                    # 确认属于同一决策链，不能抢占自己（会导致 worker
                    # 状态混乱、选碰却点过）。
                    if _cur_robot is robot:
                        return
                    _new_key = self._ydr_act_sort_key((robot, action_info))
                    _cur_key = self._ydr_act_sort_key((_cur_robot, _cur_ai))
                    if _new_key < _cur_key:
                        self._ydr_act_preempted = True
                        logger.info(
                            "[幺地人] %s 的 %s(prio=%s) 优先级高于当前 "
                            "%s 的 %s(prio=%s) → 抢占弹窗",
                            getattr(robot, "name", ""),
                            action_info.get("action", ""),
                            action_info.get("prio", "?"),
                            getattr(_cur_robot, "name", ""),
                            _cur_ai.get("action", ""),
                            _cur_ai.get("prio", "?"))
                        _box.done(9999)     # 关闭当前弹窗（非取消）
            except Exception as _e:
                logger.debug("[幺地人] 抢占判定异常：%s", _e)
            return
        # **收集窗口**（用户 12-09）：第一个确认到达后不立即弹窗，
        # 先等 0.5s 让其他机器人的确认入队，再统一排序。
        # 原因：机器人3摸牌可碰(prio=3)、机器人2可吃(prio=4)，
        # 但吃的决策可能先到 400ms → 立即弹窗会导致吃先弹，
        # 违反"碰牌权>吃牌权且碰后不弹吃"的规则。
        if getattr(self, "_ydr_act_collecting", False):
            return
        self._ydr_act_collecting = True
        try:
            self.statusBar().showMessage(
                "正在汇总各机器人操作决策（碰 > 吃 > 杀/吐 优先级排序）…")
        except Exception:
            pass
        _COLLECT_MS = 500      # 用户指定 0.5s
        QTimer.singleShot(_COLLECT_MS, self._ydr_act_start_processing)
        return

    def _ydr_act_start_processing(self) -> None:
        """收集窗口结束 → 开始按优先级串行弹窗（用户 12-09）。"""
        self._ydr_act_collecting = False
        try:
            self.statusBar().clearMessage()
        except Exception:
            pass
        if getattr(self, "_ydr_act_active", False):
            return
        self._ydr_act_active = True
        try:
            while self._ydr_act_queue:
                self._ydr_act_queue.sort(key=self._ydr_act_sort_key)
                _robot, _ai = self._ydr_act_queue.pop(0)
                # **记录当前弹窗机器人**（用户 12-09）：失效通知时跳过它
                self._ydr_act_current = _robot
                self._ydr_act_current_ai = _ai
                _act = _ai.get("action", "")
                _is_op = _act in ("chi", "pong", "sha", "tu")
                _loop = getattr(_robot, "_loop", None)
                _ok = self._ydr_act_show_dialog(_robot, _ai)
                # **被抢占**（用户 12-10）：当前弹窗被更高优先级顶掉 →
                # 放回队列重新排序，不改变 worker 等待状态。
                if getattr(self, "_ydr_act_preempted", False):
                    self._ydr_act_preempted = False
                    self._ydr_act_queue.insert(0, (_robot, _ai))
                    continue
                if _ok and _is_op:
                    # **通知所有其他机器人操作权失效**（用户 11-20）：
                    # 上家碰/吃成功后，下家的问询作废（系统自动取消
                    # 操作按钮）——包括正在等待"吃组合选择"的机器人。
                    _others = []
                    try:
                        _all_robots = list(
                            self._robot_manager.list_robots())
                    except Exception:
                        _all_robots = []
                    for _r in _all_robots:
                        if _r is _robot:
                            continue
                        _others.append(_r)
                    for r2, ai2 in list(self._ydr_act_queue):
                        if r2 not in _others:
                            _others.append(r2)
                    # **方案A**（用户 12-09）：只对【未弹窗】的机器人失效。
                    # 正在等人工确认的弹窗不受影响（用户还在看，不能强制取消）。
                    _cur = getattr(self, "_ydr_act_current", None)
                    for r2 in _others:
                        _loop2 = getattr(r2, "_loop", None)
                        if _loop2 is None:
                            continue
                        if r2 is _cur:
                            # 当前正在弹窗的机器人 → 不失效
                            logger.info(
                                "[幺地人] %s 正在人工确认中，跳过失效通知",
                                getattr(r2, "name", ""))
                            continue
                        try:
                            _loop2.invalidate_ydr_actions()
                        except Exception:
                            pass
                        # **关闭该机器人正在显示的吃组合弹窗**
                        try:
                            _r2_box = getattr(_r2, "_chow_box", None)
                            if _r2_box is not None:
                                _r2_box.done(1)
                        except Exception:
                            pass
                    # 队列中其他机器人的所有确认移除（已失效）
                    # **含 guo**（用户 12-10）：操作权被上家拿走后，
                    # 其他机器人的任何确认（含 guo/过）都作废。
                    # 原来只清 chi/pong/sha/tu，导致抢占放回的 guo 残留
                    # → 机器人3碰后仍弹机器人1的吃。
                    self._ydr_act_queue = [
                        (r2, ai2) for (r2, ai2) in self._ydr_act_queue
                        if r2 is _robot
                    ]
                    logger.info(
                        "[幺地人] %s 执行 %s → 其他机器人操作权失效"
                        % (getattr(_robot, "name", ""), _act))
                elif not _ok:
                    # 取消 → 该机器人点过（apply False 已通知）
                    pass
        finally:
            self._ydr_act_active = False
            self._ydr_act_current = None
            self._ydr_act_current_ai = None
            self._ydr_act_box = None
        # **残留队列**（用户 12-09）：循环期间新到的确认可能还在队列里，
        # 重新走一次收集窗口（避免它们一直滞留）。
        if getattr(self, "_ydr_act_queue", None):
            self._ydr_act_collecting = True
            try:
                self.statusBar().showMessage(
                    "正在汇总各机器人操作决策（碰 > 吃 > 杀/吐 优先级排序）…")
            except Exception:
                pass
            QTimer.singleShot(500, self._ydr_act_start_processing)

    def _ydr_act_show_dialog(self, robot, action_info) -> bool:
        """显示单个操作确认弹窗，返回是否确认执行。"""
        loop = getattr(robot, "_loop", None)
        ok = False
        # **跑得快：列出所有合法牌型供人工改选**（用户 12-02）
        #   与幺地人/麻将不同，跑得快需要"选牌型"而非"确认单张"，
        #   所以单独走 PdkPlayDialog，并把选中的牌回传给工作线程。
        _pdk_moves = action_info.get("pdk_moves")
        if _pdk_moves:
            _choice = None
            try:
                try:
                    self.activateWindow()
                    self.raise_()
                except Exception:
                    pass
                from robot.ui.pdk_prompt import ask_pdk_play
                _res = ask_pdk_play(
                    getattr(robot, "name", ""),
                    action_info.get("pdk_hand") or [],
                    _pdk_moves,
                    int(action_info.get("pdk_best_index") or 0),
                    action_info.get("reason", ""),
                    action_info.get("last_desc", ""),
                    action_info.get("pdk_explain"),
                    self,
                )
                if _res == "x":
                    # X 关闭 → 本轮不出牌 + 触发停止（与麻将一致）
                    ok = False
                    _choice = None
                    try:
                        _panel = getattr(self, "_robot_panel", None)
                        if _panel is not None:
                            _panel._on_stop_all()
                        else:
                            self._robot_manager.stop_all()
                    except Exception:
                        pass
                elif _res is None:
                    # 用户点「确认推荐」→ 按推荐出牌
                    ok = True
                    _choice = None
                else:
                    # 用户手动选了牌型
                    ok = True
                    _choice = list(_res)
            except Exception as e:
                logger.warning("[跑得快] 牌型选择弹窗异常：%s", e)
                ok = True
                _choice = None
            finally:
                if loop is not None:
                    try:
                        loop.apply_ydr_confirm(bool(ok), _choice)
                    except Exception as e:
                        logger.warning("[跑得快] 选择回传失败：%s", e)
            return bool(ok)
        try:
            try:
                self.activateWindow()
                self.raise_()
            except Exception:
                pass
            from PySide6.QtWidgets import QMessageBox
            from robot.stats import ydr_cards as _YC
            action = action_info.get("action", "")
            reason = action_info.get("reason", "")
            card = action_info.get("card", "")
            phase = action_info.get("phase", "")
            eaten = action_info.get("eaten", "")
            hand = action_info.get("hand") or []
            if action == "discard":
                title = "出牌确认 - %s" % getattr(robot, "name", "")
                # card_text 优先（用户 12-02：跑得快等非幺地人项目
                # 传入已格式化牌名，如 "Q♠ Q♥ Q♣ 4♠ 4♣"）
                _ct = action_info.get("card_text")
                if _ct:
                    _disp = str(_ct)
                elif str(card).isdigit():
                    _disp = _YC.card_name(int(card))
                else:
                    _disp = str(card)
                txt = ("建议打出：%s\n理由：%s\n\n手牌 %d 张") % (_disp, reason, len(hand))
            else:
                title = "操作确认 - %s" % getattr(robot, "name", "")
                _e = ("\n被操作牌：%s" % _YC.card_name(int(eaten))
                      if str(eaten).isdigit() else "")
                txt = "建议操作：%s\n理由：%s%s\n\n手牌 %d 张" % (
                    action, reason, _e, len(hand))
            box = QMessageBox(self)
            box.setWindowTitle(title)
            box.setText(txt)
            _yes = box.addButton("确认执行", QMessageBox.YesRole)
            box.addButton("取消（点过/不出）", QMessageBox.NoRole)
            box.setIcon(QMessageBox.Information)
            # **X 关闭判定**（用户 11-20）：closeEvent 拦截
            # （addButton 后 X 会误触取消按钮）
            box._closed_by_x = False
            _orig_ce = getattr(box, "closeEvent", None)

            def _ce(ev, b=box, _orig=_orig_ce):
                b._closed_by_x = True
                if callable(_orig):
                    _orig(ev)

            box.closeEvent = _ce
            # **记录弹窗对象**（用户 12-10）：供高优先级抢占时关闭
            self._ydr_act_box = box
            try:
                box.exec()
            finally:
                self._ydr_act_box = None
            if getattr(box, "_closed_by_x", False):
                # **X 关闭**（用户 11-20）：只关弹窗、本轮不点任何
                # 按钮、触发机器人区停止按钮（panel._on_stop_all）
                logger.info("[幺地人] 操作确认弹窗被 X 关闭 → 触发停止")
                try:
                    getattr(robot, "_loop", None).ydr_x_closed = True
                except Exception:
                    pass
                try:
                    _panel = getattr(self, "_robot_panel", None)
                    if _panel is not None:
                        _panel._on_stop_all()
                    else:
                        self._robot_manager.stop_all()
                except Exception:
                    pass
                return False
            return bool(box.clickedButton() is _yes)
        except Exception as e:
            logger.warning("[幺地人] 操作确认弹窗异常：%s", e)
            return False
        finally:
            # **被抢占**（用户 12-10）：不唤醒 worker（它要继续等重新弹窗）
            if getattr(self, "_ydr_act_preempted", False):
                logger.info(
                    "[幺地人] %s 被抢占，worker 继续等待",
                    getattr(robot, "name", ""))
            elif loop is not None:
                try:
                    loop.apply_ydr_confirm(bool(ok), None)
                except Exception as e:
                    logger.warning("[幺地人] 操作确认回传失败：%s", e)

    def _on_ydr_chow_choose(self, robot, name, opts, want_pair) -> None:
        """吃牌二级选择人工确认（用户 11-20）：
        多组合时弹窗列出全部选项（标★推荐组），用户选第几组。
        取消 → 回传 -1（回到吃、过界面，本轮不点组合）。
        X 关闭 → 回传 -1（本轮不点任何按钮 + 自动停止）。"""
        logger.info("[幺地人] 【dbg】吃组合确认弹窗到达（%s，%d 组）"
                    % (name, len(opts or [])))
        loop = getattr(robot, "_loop", None)
        _idx = -1
        _is_x = False
        try:
            try:
                self.activateWindow()
                self.raise_()
            except Exception:
                pass
            from PySide6.QtWidgets import QMessageBox
            from robot.stats import ydr_cards as _YC
            _name = name or getattr(robot, "name", "")
            # 推荐组 = 决策层组合（want_pair）与选项匹配
            _want_set = sorted(int(x) for x in (want_pair or [])
                               if str(x).isdigit())
            box = QMessageBox(self)
            box.setWindowTitle("吃牌选择 - %s" % _name)
            _lines = ["被吃牌后的组合选项，共 %d 种：" % len(opts)]
            for i, o in enumerate(opts):
                _cards_list = [int(x) for x in (o.get("cards") or [])
                               if str(x).isdigit()]
                _cards = "+".join(_YC.card_name(x) for x in _cards_list)
                _mark = ""
                if _want_set and sorted(_cards_list) == _want_set:
                    _mark = "  ★推荐"
                _lines.append("  第%d组：%s（%d坨）%s" % (
                    i + 1, _cards, o.get("tuo", 0), _mark))
            box.setText("\n".join(_lines))
            box.setIcon(QMessageBox.Information)
            _btns = []
            for i in range(len(opts)):
                _btns.append(box.addButton("第%d组" % (i + 1),
                                           QMessageBox.YesRole))
            _cancel = box.addButton("取消（回到吃/过界面）",
                                    QMessageBox.NoRole)
            box._closed_by_x = False
            _orig_ce = getattr(box, "closeEvent", None)

            def _ce(ev, b=box, _orig=_orig_ce):
                b._closed_by_x = True
                if callable(_orig):
                    _orig(ev)

            box.closeEvent = _ce
            # **记录弹窗**（操作权失效时可自动关闭）
            self._ydr_chow_box = box
            try:
                robot._chow_box = box
            except Exception:
                pass
            try:
                box.exec()
            finally:
                self._ydr_chow_box = None
                try:
                    robot._chow_box = None
                except Exception:
                    pass
            _clicked = box.clickedButton()
            if getattr(box, "_closed_by_x", False):
                # **X 关闭**（用户 11-20）：本轮不点任何按钮 + 停止
                _is_x = True
                _idx = -1
            elif _clicked is _cancel or _clicked not in _btns:
                _idx = -1          # 取消：回到吃/过界面，不点组合
            else:
                _idx = _btns.index(_clicked)
        except Exception as e:
            logger.warning("[幺地人] 吃组合确认弹窗异常：%s", e)
            _idx = -1
        finally:
            if _is_x:
                try:
                    loop.ydr_x_closed = True
                except Exception:
                    pass
                logger.info("[幺地人] 吃组合弹窗被 X 关闭 → 触发停止")
                try:
                    _panel = getattr(self, "_robot_panel", None)
                    if _panel is not None:
                        _panel._on_stop_all()
                    else:
                        self._robot_manager.stop_all()
                except Exception:
                    pass
            if loop is not None:
                try:
                    loop._ydr_chow_choice = _idx
                except Exception as e:
                    logger.warning("[幺地人] 吃组合回传失败：%s", e)

    def _on_ydr_confirm_requested(self, robot, stat, round_no) -> None:
        """幺地人统计确认（用户 11-18）：弹窗展示统计，确认后才点【过】。"""
        loop = getattr(robot, "_loop", None)
        ok = False
        try:
            try:
                self.activateWindow()
                self.raise_()
            except Exception:
                pass
            from robot.ui.ydr_confirm import ask_ydr_confirm
            mx = 20
            try:
                rec = getattr(self._robot_manager, "ydr_recorder", None)
                if rec is not None:
                    mx = int(getattr(rec, "max_rounds", 20) or 20)
            except Exception:
                pass
            ok = ask_ydr_confirm(
                getattr(robot, "name", "机器人"), stat or {},
                int(round_no or 1), mx, self)
            if not ok and getattr(loop, "ydr_x_closed", False):
                # **X 关闭**（用户 11-20）：自动停止
                logger.info("[幺地人] 统计确认弹窗被 X 关闭 → 触发停止")
                try:
                    _panel = getattr(self, "_robot_panel", None)
                    if _panel is not None:
                        _panel._on_stop_all()
                    else:
                        self._robot_manager.stop_all()
                except Exception:
                    pass
        except Exception as e:
            logger.warning("[幺地人] 统计确认弹窗异常：%s", e)
            ok = False
        finally:
            if loop is not None:
                try:
                    loop.apply_ydr_confirm(bool(ok))
                except Exception as e:
                    logger.warning("[幺地人] 回传确认结果失败：%s", e)

    def _on_confirm_requested(self, robot, decision, snapshot) -> None:
        """收到确认请求：入队，逐个弹框（避免多个机器人的弹框叠加）。"""
        if not hasattr(self, "_confirm_queue"):
            self._confirm_queue = []
            self._confirm_busy = False
        self._confirm_queue.append((robot, decision, snapshot))
        self._pump_confirm_queue()

    def _pump_confirm_queue(self) -> None:
        """串行处理确认请求：一次只弹一个框。"""
        if getattr(self, "_confirm_busy", False) or not self._confirm_queue:
            return
        self._confirm_busy = True
        robot, decision, snapshot = self._confirm_queue.pop(0)
        loop = getattr(robot, "_loop", None)
        kind = None
        try:
            try:
                self.activateWindow()
                self.raise_()
            except Exception:
                pass
            from robot.ui.decision_prompt import ask_decision
            kind = ask_decision(robot.name, decision, self)
        except Exception as e:
            logger.warning("决策确认弹窗异常：%s", e)
            kind = None
        finally:
            if kind == "x":
                # **X 关闭**（用户 11-20，与幺地人一致）：
                # 本轮不执行任何出牌 + 触发机器人区停止按钮
                logger.info("[麻将] 决策确认弹窗被 X 关闭 → 触发停止")
                try:
                    _panel = getattr(self, "_robot_panel", None)
                    if _panel is not None:
                        _panel._on_stop_all()
                    else:
                        self._robot_manager.stop_all()
                except Exception:
                    pass
                try:
                    if loop is not None:
                        loop.apply_confirm("x")
                except Exception:
                    pass
            elif loop is not None:
                try:
                    loop.apply_confirm(kind)
                except Exception as e:
                    logger.warning("回传确认结果失败：%s", e)
            self._confirm_busy = False
            pending = len(self._confirm_queue)
            if pending:
                self.statusBar().showMessage("还有 %d 个机器人等待确认" % pending, 3000)
            QTimer.singleShot(0, self._pump_confirm_queue)

    def _append_exec_log(self, level: str, msg: str) -> None:
        """把机器人面板的日志写进主界面「执行日志」。"""
        try:
            self.func_panel.append_log(msg, level or "info")
        except Exception:
            pass

    def _refresh_all(self):
        self.statusBar().showMessage("刷新中...")
        instances = self.em.refresh()
        self.func_panel.update_emulator_list(instances)
        self.func_panel.update_template_list()
        self.func_panel.update_script_list()
        self.func_panel.update_task_list()
        # 注意：不再自动预热 scrcpy。
        # 按 4 点架构，scrcpy/Poco 识别方式连接由机器人区「连接」按钮手动控制，
        # 模拟器 ADB 连接/刷新不再触发 scrcpy 快速截图连接。
        msg = f"刷新成功：共{len(instances)}个实例, {len(self.em.get_connected())}个已连接"
        self.statusBar().showMessage(msg)
        QToolTip.showText(QCursor.pos(), msg, self, QRect(), 2000)

    def _on_connect(self, idx):
        self.statusBar().showMessage(f"连接模拟器 {idx}...")
        ok = self.em.connect(idx)
        if ok:
            self.statusBar().showMessage(f"模拟器 {idx} 已连接")
            self._refresh_all()
        else:
            self.statusBar().showMessage("连接失败")
            show_tip(self, "连接失败")

    def _on_disconnect(self, idx):
        self.em.disconnect(idx)
        self._refresh_all()
        self.statusBar().showMessage(f"模拟器 {idx} 已断开")

    def _on_add_script(self, script_type="normal"):
        try:
            dlg = ScriptDialog(self.se, self.em, self.tm, script_type=script_type, parent=self)
            dlg.script_saved.connect(lambda: self.func_panel.update_script_list())
            dlg.exec()
        except Exception as e:
            import traceback
            traceback.print_exc()
            show_tip(self, f"打开脚本对话框失败:\n{e}")

    def _on_add_task(self):
        try:
            dlg = TaskDialog(self.se, self.te, parent=self)
            dlg.task_saved.connect(lambda: self.func_panel.update_task_list())
            dlg.exec()
        except Exception as e:
            import traceback
            traceback.print_exc()
            show_tip(self, f"打开任务对话框失败:\n{e}")
