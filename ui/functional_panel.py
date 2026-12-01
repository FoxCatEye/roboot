import re
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QComboBox,
    QMessageBox, QSplitter, QFrame, QTreeWidget, QTreeWidgetItem,
    QTreeWidgetItemIterator,
    QMenu, QPlainTextEdit, QInputDialog, QHeaderView, QToolTip,
    QSizePolicy, QApplication, QDialog, QTabWidget
)
from PySide6.QtCore import Qt, Signal, QThread, QDateTime, QTimer, QSize
from PySide6.QtGui import QColor, QBrush, QFont, QTextCursor, QCursor
import logging
from config import themes
from ui.tips import show_tip

logger = logging.getLogger(__name__)


def _find_header_frame(card):
    for child in card.children():
        if isinstance(child, QFrame):
            return child
    return None


class ScriptRunThread(QThread):
    progress = Signal(int, int, str)
    finished_run = Signal(list)

    def __init__(self, script, se, em, ss, cv):
        super().__init__()
        self.script = script
        self.se = se
        self.em = em
        self.ss = ss
        self.cv = cv
        self._stop = False

    def request_stop(self):
        self._stop = True

    def _should_stop(self):
        return self._stop

    def run(self):
        def callback(step_idx, total, msg):
            self.progress.emit(step_idx + 1, total, msg)
        results = self.se.execute_script(
            self.script, self.em, self.ss, self.cv, callback,
            should_stop=self._should_stop
        )
        self.finished_run.emit(results)


class TaskRunThread(QThread):
    progress = Signal(int, int, str)
    finished_run = Signal(list)

    def __init__(self, scripts, se, em, ss, cv):
        super().__init__()
        self.scripts = scripts
        self.se = se
        self.em = em
        self.ss = ss
        self.cv = cv
        self._stop = False

    def request_stop(self):
        self._stop = True

    def _should_stop(self):
        return self._stop

    def run(self):
        all_results = []
        stopped = False
        for si, script in enumerate(self.scripts):
            if self._stop:
                stopped = True
                break
            self.progress.emit(si + 1, len(self.scripts), f"执行脚本: {script.name}")

            def callback(step_idx, total, msg, _sn=script.name):
                self.progress.emit(step_idx + 1, total, f"[{_sn}] {msg}")

            results = self.se.execute_script(
                script, self.em, self.ss, self.cv, callback,
                should_stop=self._should_stop
            )
            all_results.extend(results)
            if any(not r["ok"] for r in results) or self._stop:
                break
        self.finished_run.emit(all_results)


def _make_section_card(title_text, content_widget, accent_color="#6c5ce7"):
    frame = QFrame()
    frame.setObjectName("SectionCard")
    frame_layout = QVBoxLayout(frame)
    frame_layout.setContentsMargins(0, 0, 0, 0)
    frame_layout.setSpacing(0)

    header = QFrame()
    header.setObjectName("SectionHeader")
    header.setStyleSheet(f"QFrame#SectionHeader {{ border-bottom: 2px solid {accent_color}; }}")
    header_layout = QHBoxLayout(header)
    header_layout.setContentsMargins(12, 8, 8, 6)
    header_layout.setSpacing(6)

    dot = QLabel()
    dot.setFixedSize(8, 8)
    dot.setStyleSheet(f"background: {accent_color}; border-radius: 4px;")

    title = QLabel(title_text)
    title.setObjectName("SectionTitle")

    header_layout.addWidget(dot)
    header_layout.addWidget(title)
    header_layout.addStretch()

    body = QWidget()
    body.setObjectName("SectionBody")
    body_layout = QVBoxLayout(body)
    body_layout.setContentsMargins(8, 6, 8, 8)
    body_layout.setSpacing(6)
    body_layout.addWidget(content_widget)

    frame_layout.addWidget(header)
    frame_layout.addWidget(body)
    return frame


def _make_btn(text, btn_type="normal"):
    btn = QPushButton(text)
    if btn_type == "primary":
        btn.setObjectName("PrimaryBtn")
    elif btn_type == "success":
        btn.setObjectName("SuccessBtn")
    elif btn_type == "danger":
        btn.setObjectName("DangerBtn")
    return btn


class FunctionalPanel(QWidget):
    refresh_requested = Signal()
    connect_requested = Signal(int)
    disconnect_requested = Signal(int)
    _log_message = Signal(str, str)  # (msg, level) 跨线程写日志用

    def __init__(self, emulator_manager, template_manager, script_engine,
                 screenshot_service, cv_matcher, parent=None):
        super().__init__(parent)
        self.em = emulator_manager
        self.tm = template_manager
        self.se = script_engine
        self.ss = screenshot_service
        self.cv = cv_matcher
        self.te = None
        self._run_thread = None
        self._task_run_thread = None
        self._top_splitter = None
        self._v_splitter = None
        self._splitter_saved_applied = False
        self._splitter_v_saved_applied = False
        self._restoring_tpl = False
        self._init_ui()
        # 跨线程日志：后台线程 emit 信号 → 主线程槽 append_log
        self._log_message.connect(self.append_log)
        try:
            self.tm.sync_folder_map()  # 启动时建立/修复 类型↔文件夹 关联
        except Exception:
            pass
        # scrcpy 就绪等后台线程消息 → 安全写入执行日志（Qt 控件需主线程操作）
        try:
            self.ss.set_log_callback(self._append_log_threadsafe)
        except Exception:
            pass

    def _append_log_threadsafe(self, msg, level="info"):
        """线程安全版 append_log：从后台线程 emit 信号，主线程槽内更新控件。"""
        try:
            self._log_message.emit(msg, level)
        except Exception:
            pass

    def set_task_engine(self, te):
        self.te = te

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(6)

        top_splitter = QSplitter(Qt.Horizontal)
        # 模拟器列（始终显示）
        top_splitter.addWidget(self._create_emulator_section())

        # 模板列 / 脚本任务列（特性开关，默认暂时隐藏）
        try:
            from config.app_config import get as _cfg_get
            show_tpl = _cfg_get("ui.show_template_panel", False)
            show_st = _cfg_get("ui.show_script_task_panel", False)
        except Exception:
            show_tpl = False
            show_st = False

        self._template_section = None
        self._script_task_section = None
        if show_tpl:
            self._template_section = self._create_template_section()
            top_splitter.addWidget(self._template_section)
        if show_st:
            self._script_task_section = self._create_script_task_section()
            top_splitter.addWidget(self._script_task_section)

        top_splitter.setStretchFactor(0, 1)
        # 首次默认等分
        self._top_splitter = top_splitter
        QTimer.singleShot(0, self._apply_default_splitter_sizes)

        # **执行日志区**（用户 12-01：与决策日志位置对换）
        #   → 原本在垂直 splitter 底部，现在由 main_window 放到
        #     水平 splitter 右侧（与机器人区并排）；
        #     垂直 splitter 底部改放决策日志区。
        # 这里只创建并保存控件，不加入任何 splitter（由 main_window 挂载）
        self._exec_log_widget = self._create_log_section()

        v_splitter = QSplitter(Qt.Vertical)
        v_splitter.addWidget(top_splitter)
        # 底部占位（决策日志区由 main_window 挂到这里）
        self._bottom_placeholder = QWidget()
        self._bottom_placeholder.setObjectName("BottomPlaceholder")
        v_splitter.addWidget(self._bottom_placeholder)
        v_splitter.setStretchFactor(0, 4)
        v_splitter.setStretchFactor(1, 1)
        self._v_splitter = v_splitter
        v_splitter.setSizes([500, 150])
        # 监听尺寸变化，关闭时已存盘；启动时按上次记录还原
        top_splitter.splitterMoved.connect(self._on_top_splitter_moved)
        v_splitter.splitterMoved.connect(self._on_v_splitter_moved)
        QTimer.singleShot(0, self._apply_saved_splitter_sizes)

        main_layout.addWidget(v_splitter)

    def _load_saved_tpl_expanded(self):
        """从 app_config.json 读取上次保存的模板树展开 key 列表。
        返回 list 或 None（None 表示首次启动，没有记录可恢复）。"""
        try:
            from config.app_config import get
            v = get("ui.template_tree_expanded")
            if isinstance(v, list):
                return v
        except Exception:
            pass
        return None

    def _save_tpl_expanded(self, expanded_list):
        """把当前模板树展开 key 列表保存到 app_config.json。"""
        try:
            from config.app_config import set_val
            set_val("ui.template_tree_expanded", list(expanded_list))
        except Exception:
            pass

    def _collect_tpl_expanded(self):
        """收集当前模板树所有展开节点的 key 列表（[(type, (cat1..cat4)), ...]）。"""
        out = []
        it = QTreeWidgetItemIterator(self.tpl_tree)
        while it.value():
            item = it.value()
            if item.isExpanded():
                d = item.data(0, Qt.UserRole) or {}
                key = (d.get("type"), tuple(d.get(k, "") for k in ("cat1", "cat2", "cat3", "cat4")))
                out.append([key[0], list(key[1])])
            it += 1
        return out

    def _on_tpl_item_expanded(self, item):
        if getattr(self, "_restoring_tpl", False):
            return
        self._save_tpl_expanded(self._collect_tpl_expanded())

    def _on_tpl_item_collapsed(self, item):
        if getattr(self, "_restoring_tpl", False):
            return
        self._save_tpl_expanded(self._collect_tpl_expanded())

    def _apply_default_splitter_sizes(self):
        """首次打开：水平 4 等分（忽略 stretchFactor 的非等分），垂直 4:1"""
        if not self._top_splitter or not self._v_splitter:
            return
        w = self._top_splitter.width()
        if w <= 0:
            w = max(800, self.width() or 1536)
        n = self._top_splitter.count()
        if n > 0 and not self._splitter_saved_applied:
            each = max(80, w // n)
            sizes = [each] * n
            sizes[0] = max(80, w - each * (n - 1))
            self._top_splitter.setSizes(sizes)
        if not self._splitter_v_saved_applied:
            total = self._v_splitter.height() or 600
            self._v_splitter.setSizes([int(total * 4 / 5), int(total / 5)])

    def _apply_saved_splitter_sizes(self):
        """从配置读取并还原上次关闭时的尺寸"""
        import base64
        from config.app_config import get
        self._splitter_saved_applied = True
        self._splitter_v_saved_applied = True
        h = get("ui.splitter_state")
        v = get("ui.splitter_v_state")
        try:
            if h:
                state = base64.b64decode(h)
                # 仅当保存的列数与当前列数一致时才恢复，避免列数变化后布局错乱
                saved_n = get("ui.splitter_columns")
                if saved_n is not None and int(saved_n) == self._top_splitter.count():
                    self._top_splitter.restoreState(state)
                else:
                    self._top_splitter.setSizes(
                        [max(80, self._top_splitter.width() // max(1, self._top_splitter.count()))]
                        * self._top_splitter.count()
                    )
            if v:
                self._v_splitter.restoreState(base64.b64decode(v))
        except Exception:
            pass

    def _on_top_splitter_moved(self, *args):
        import base64
        from config.app_config import set_val
        try:
            set_val("ui.splitter_state",
                    base64.b64encode(bytes(self._top_splitter.saveState())).decode("ascii"))
            set_val("ui.splitter_columns", self._top_splitter.count())
        except Exception:
            pass

    def _on_v_splitter_moved(self, *args):
        import base64
        from config.app_config import set_val
        try:
            set_val("ui.splitter_v_state",
                    base64.b64encode(bytes(self._v_splitter.saveState())).decode("ascii"))
        except Exception:
            pass

    def _create_emulator_section(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.addStretch()
        self.refresh_btn = _make_btn("刷新", "normal")
        self.refresh_btn.clicked.connect(self.refresh_requested.emit)
        top_row.addWidget(self.refresh_btn)
        # **通用设置移到右上角，用锯齿图标**（用户 01-01）
        # 原来"启动APP"按钮取消（用户要求）
        # **通用设置**（用户 01-01）：右上角按钮
        #   注：用 "⚙" 锯齿图标在某些字体下会被裁剪/显示异常，
        #   改用短文字 "设置" 更稳妥（宽度自适应，不会被压）。
        self.general_settings_btn = _make_btn("设置", "normal")
        self.general_settings_btn.setToolTip(
            "通用设置（通用等待秒数 / 出牌重试次数）")
        self.general_settings_btn.clicked.connect(self._open_general_settings)
        top_row.addWidget(self.general_settings_btn)
        layout.addLayout(top_row)

        self.emu_list = QListWidget()
        self.emu_list.setSpacing(2)
        self.emu_list.setUniformItemSizes(False)
        layout.addWidget(self.emu_list)

        # **【启动APP】按钮已取消**（用户 01-01）

        card = _make_section_card("模拟器", widget, "#00b894")
        card.setMinimumWidth(180)
        return card

    def _create_template_section(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.tpl_tree = QTreeWidget()
        self.tpl_tree.setHeaderHidden(True)
        self.tpl_tree.setColumnCount(2)
        self.tpl_tree.setRootIsDecorated(True)
        self.tpl_tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tpl_tree.customContextMenuRequested.connect(self._on_template_context_menu)
        self.tpl_tree.header().setStretchLastSection(False)
        self.tpl_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tpl_tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tpl_tree.header().setMinimumSectionSize(28)
        self.tpl_tree.setColumnWidth(1, 28)
        # 展开/折叠状态持久化：用户操作后立即写盘
        self.tpl_tree.itemExpanded.connect(self._on_tpl_item_expanded)
        self.tpl_tree.itemCollapsed.connect(self._on_tpl_item_collapsed)
        layout.addWidget(self.tpl_tree)

        card = _make_section_card("模板", widget, "#6c5ce7")

        # 右上角刷新按钮
        header_frame = _find_header_frame(card)
        if header_frame is not None:
            hl = header_frame.layout()
            self.tpl_refresh_btn = QPushButton("刷新")
            self.tpl_refresh_btn.setObjectName("SmallBtn")
            self.tpl_refresh_btn.setToolTip("刷新本地模板文件及文件夹")
            self.tpl_refresh_btn.clicked.connect(self._on_tpl_refresh)
            hl.addWidget(self.tpl_refresh_btn)
            self.role_region_btn = QPushButton("识别区域")
            self.role_region_btn.setObjectName("SmallBtn")
            self.role_region_btn.setToolTip("设置识别区域（框选庄/闲标识所在位置，供 bind_role 步骤使用）")
            self.role_region_btn.clicked.connect(self._open_role_region_dialog)
            hl.addWidget(self.role_region_btn)

        return card

    def _open_role_region_dialog(self):
        from ui.role_region_dialog import RoleRegionDialog
        dlg = RoleRegionDialog(self.tm, self.ss, self.em, parent=self)
        dlg.exec()

    def _open_general_settings(self):
        from ui.general_settings_dialog import GeneralSettingsDialog
        dlg = GeneralSettingsDialog(parent=self, script_engine=self.se)
        dlg.exec()
        self._apply_theme_and_refresh()

    def _on_theme_changed(self, idx):
        key = self.theme_combo.itemData(idx)
        if not key:
            return
        try:
            themes.set_theme(key)
            themes.apply_theme(QApplication.instance(), key)
        except Exception:
            pass
        self._apply_theme_and_refresh()

    def _apply_theme_and_refresh(self):
        """主题变化后重建列表（setItemWidget/树项前景色不会自动重绘，需重建以套用新主题）。"""
        try:
            instances = list(self.em.instances.values())
            if instances:
                self.update_emulator_list(instances)
        except Exception:
            pass
        try:
            self._refresh_templates()
        except Exception:
            pass
        try:
            self._refresh_scripts()
        except Exception:
            pass

    def _on_tpl_refresh(self):
        try:
            self.tm.sync_folder_map()  # 先同步类型↔文件夹关联
            result = self.tm.scan_local_templates()
            self._refresh_templates()
            msg = f"刷新成功：新增{result['added']}个, 清理失效{result['removed']}个"
            if result.get("skipped"):
                msg += f", 无法归类{result['skipped']}个(需在类型1/类型2目录下)"
        except Exception as e:
            msg = f"刷新失败: {e}"
        QToolTip.showText(QCursor.pos(), msg, self)
        QTimer.singleShot(2000, lambda: QToolTip.hideText())

    def _create_script_task_section(self):
        """脚本任务合并区：上半=脚本，下半=任务，共享新增/编辑/删除/执行按钮。"""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        # 垂直分割器：上半脚本，下半任务
        splitter = QSplitter(Qt.Vertical)
        splitter.setChildrenCollapsible(False)

        # 上半：脚本
        script_container = QWidget()
        script_layout = QVBoxLayout(script_container)
        script_layout.setContentsMargins(0, 0, 0, 0)
        script_layout.setSpacing(2)
        script_header = QLabel("▼ 脚本")
        script_header.setStyleSheet("font-weight: bold; color: #e17055; padding: 2px 4px; font-size: 12px;")
        script_layout.addWidget(script_header)
        self.script_tree = QTreeWidget()
        self.script_tree.setHeaderHidden(True)
        self.script_tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.script_tree.customContextMenuRequested.connect(self._on_script_context_menu)
        script_layout.addWidget(self.script_tree)
        splitter.addWidget(script_container)

        # 下半：任务
        task_container = QWidget()
        task_layout = QVBoxLayout(task_container)
        task_layout.setContentsMargins(0, 0, 0, 0)
        task_layout.setSpacing(2)
        task_header = QLabel("▼ 任务")
        task_header.setStyleSheet("font-weight: bold; color: #fdcb6e; padding: 2px 4px; font-size: 12px;")
        task_layout.addWidget(task_header)
        self.task_list = QListWidget()
        task_layout.addWidget(self.task_list)
        splitter.addWidget(task_container)

        splitter.setSizes([250, 150])
        layout.addWidget(splitter, 1)

        # 底部按钮行：新增/编辑/删除/执行（对当前选中的脚本或任务操作）
        btn_row = QHBoxLayout()
        self.add_st_btn = _make_btn("新增", "primary")
        self.add_st_btn.clicked.connect(self._on_add_st)
        self.edit_st_btn = _make_btn("编辑", "normal")
        self.edit_st_btn.clicked.connect(self._edit_st_selected)
        self.del_st_btn = _make_btn("删除", "danger")
        self.del_st_btn.clicked.connect(self._delete_st_selected)
        self.run_st_btn = _make_btn("执行", "success")
        self.run_st_btn.clicked.connect(self._run_st_selected)
        btn_row.addWidget(self.add_st_btn)
        btn_row.addWidget(self.edit_st_btn)
        btn_row.addWidget(self.del_st_btn)
        btn_row.addWidget(self.run_st_btn)
        layout.addLayout(btn_row)

        return _make_section_card("脚本任务", widget, "#e17055")

    def _create_log_section(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        lbl = QLabel("执行日志")
        lbl.setStyleSheet(f"color: {themes.color('table_note2')}; font-size: 11px; font-weight: bold;")
        header_row.addWidget(lbl)
        header_row.addStretch()
        # **复制按钮**（用户 12-01）：在「清空」左侧，复制最近 20 条
        copy_btn = _make_btn("复制", "normal")
        copy_btn.setFixedWidth(60)
        copy_btn.setToolTip("复制本窗口最近的 20 条日志到剪贴板")
        # 同理：clicked 带 bool 参数 → 用 lambda 固定传 20
        copy_btn.clicked.connect(lambda _=False: self._copy_recent_logs(20))
        header_row.addWidget(copy_btn)
        clear_btn = _make_btn("清空", "normal")
        clear_btn.setFixedWidth(60)
        clear_btn.clicked.connect(lambda: self.log_edit.clear())
        header_row.addWidget(clear_btn)
        # 界面主题下拉（选择后立即生效）
        self.theme_combo = QComboBox()
        for key, name in themes.list_themes():
            self.theme_combo.addItem(name, key)
        cur = themes.current_theme()
        idx = self.theme_combo.findData(cur)
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)
        self.theme_combo.setFixedWidth(110)
        self.theme_combo.setToolTip("界面主题（立即生效并保存）")
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        header_row.addWidget(self.theme_combo)
        layout.addLayout(header_row)

        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setObjectName("LogView")
        layout.addWidget(self.log_edit)
        return widget

    def _copy_recent_logs(self, n: int = 20) -> None:
        """复制执行日志窗口**最近 n 条**到剪贴板（用户 12-01）。"""
        try:
            from PySide6.QtWidgets import QApplication
            txt = self.log_edit.toPlainText()
            rows = [x for x in txt.splitlines() if x.strip()]
            # 排除复制提示本身（提示照写，但不进复制内容）
            rows = [x for x in rows
                    if "已复制最近" not in x or "日志到剪贴板" not in x]
            recent = rows[-n:] if rows else ["（无日志）"]
            QApplication.clipboard().setText("\n".join(recent))
            self.append_log("已复制最近 %d 条日志到剪贴板" % len(recent))
        except Exception:
            pass

    def append_log(self, msg, level="info"):
        ts = QDateTime.currentDateTime().toString("HH:mm:ss")
        # 识别失败/未识别等 → 红色（优先于机器人颜色）
        fail_keywords = ["识别失败", "未识别", "识别不到", "匹配失败", "拿不到画面", "失败"]
        is_fail = level == "error" or any(k in msg for k in fail_keywords)
        if is_fail:
            color = "#c0392b"
        else:
            # 不同机器人使用不同颜色区分。
            #
            # 旧实现只按「日志开头的数字」取色（正则 \[(?:设备)?(\d+)\]），
            # 机器人一旦改名（日志前缀变成 [机器人2]）就匹配不上，
            # 全部退化成默认灰色 —— 用户实测改名后颜色丢失。
            # 现在改为：
            #   1) 数字形式 [1] / [设备1]  → 按序号取色（保持原有配色习惯）
            #   2) 名字形式 [机器人2] / [主号] → 用名字哈希稳定取色
            #      （同一名字永远同色，改名后依然有颜色）
            _ROBOT_PALETTE = [
                "#2f6fbf",   # 蓝
                "#0a8a5a",   # 绿
                "#8e44ad",   # 紫
                "#d35400",   # 橙
                "#008b8b",   # 青
                "#c2185b",   # 玫红
                "#7d6608",   # 橄榄
                "#1a5276",   # 深蓝
            ]
            import re
            color = "#555"
            mm = re.match(r"\s*\[([^\]]+)\]", msg)
            if mm:
                tag = mm.group(1).strip()
                dm = re.match(r"^(?:设备)?(\d+)$", tag)
                if dm:
                    # 旧格式：数字序号
                    idx = int(dm.group(1)) - 1
                    if 0 <= idx < len(_ROBOT_PALETTE):
                        color = _ROBOT_PALETTE[idx]
                else:
                    # 名字格式：按名字哈希稳定分配
                    h = 0
                    for ch in tag:
                        h = (h * 131 + ord(ch)) & 0xFFFFFFFF
                    color = _ROBOT_PALETTE[h % len(_ROBOT_PALETTE)]
            elif level in ("success",):
                color = "#0a8a5a"
            elif level == "warn":
                color = "#b8860b"
        import html as html_mod
        msg_escaped = html_mod.escape(msg)
        html = (f'<span style="color:#888">[{ts}]</span> '
                f'<span style="color:{color}">{msg_escaped}</span>')
        self.log_edit.appendHtml(html)
        self.log_edit.moveCursor(QTextCursor.MoveOperation.End)

    # ---- update methods ----

    def update_emulator_list(self, instances):
        from PySide6.QtWidgets import QHBoxLayout, QSizePolicy
        self.emu_list.clear()
        # 只显示当前运行中的模拟器
        running = [inst for inst in instances if inst.state == "start_finished"]
        for inst in running:
            row = QWidget()
            row.setStyleSheet("background: transparent;")
            h = QHBoxLayout(row)
            h.setContentsMargins(6, 8, 6, 8)
            h.setSpacing(6)

            # **未授权/离线**（用户 11-30：新设备首次连接时 adb 状态
            # 是 unauthorized → 手机弹「允许 USB 调试」待确认）
            _adb_state = getattr(inst, "adb_state", "") or ""
            if _adb_state and _adb_state != "device":
                status_text = "⚠ 未授权（请在手机上确认 USB 调试）"
                color = themes.color("emu_disconn")
            elif inst.connected:
                status_text = "● 已连接"
                color = themes.color("emu_conn")
            else:
                status_text = "○ 未连接"
                color = themes.color("emu_disconn")

            if getattr(inst, "is_phone", False):
                # 真机：明确标识 + serial 尾号（负数索引不直观）
                _tail = (inst.serial or "")[-6:]
                info = QLabel(f"[真机] {inst.name} ({_tail})  {status_text}")
            else:
                info = QLabel(f"[{inst.index}] {inst.name}  {status_text}")
            info.setStyleSheet(f"color: {color}; background: transparent; padding: 4px 0;")
            info.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            info.setMinimumWidth(120)
            h.addWidget(info, 1)

            btn = QPushButton("断开" if inst.connected else "连接")
            if inst.connected:
                btn.setObjectName("DangerBtn")
                btn.setStyleSheet(
                    f"QPushButton{{color:{themes.color('btn_disconnect_fg')};"
                    f"background:transparent;border:1px solid {themes.color('btn_disconnect_border')};"
                    f"border-radius:5px;padding:5px 10px;font-size:12px;}}"
                    f"QPushButton:hover{{background:{themes.color('btn_hover')};}}")
            else:
                btn.setObjectName("ConnectBtn")
                btn.setStyleSheet(
                    f"QPushButton{{color:{themes.color('btn_connect_fg')};"
                    f"background:{themes.color('btn_connect_bg')};"
                    f"border:1px solid {themes.color('btn_connect_border')};"
                    f"border-radius:5px;padding:5px 10px;font-size:12px;font-weight:bold;}}"
                    f"QPushButton:hover{{border-color:{themes.color('btn_connect_fg')};}}")
            btn.setMinimumHeight(32)
            btn.setProperty("emu_index", inst.index)
            btn.clicked.connect(self._on_row_connect_btn)
            h.addWidget(btn, 0)

            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 56))
            item.setData(Qt.UserRole, inst.index)
            self.emu_list.addItem(item)
            self.emu_list.setItemWidget(item, row)

    def _on_row_connect_btn(self):
        btn = self.sender()
        if not btn:
            return
        idx = btn.property("emu_index")
        if idx is None:
            return
        if btn.text() == "连接":
            self.connect_requested.emit(int(idx))
        else:
            self.disconnect_requested.emit(int(idx))

    def update_template_list(self):
        self._refresh_templates()

    def _make_plus_btn(self, tooltip):
        btn = QPushButton("+")
        btn.setObjectName("SmallBtn")
        btn.setFixedSize(24, 20)
        btn.setToolTip(tooltip)
        return btn

    def _refresh_templates(self, *args):
        if not hasattr(self, "tpl_tree") or self.tpl_tree is None:
            return
        # 读取持久化的展开状态（上次关闭时保存）。
        # 若没有记录（首次启动），不展开任何节点。
        # 不再用"刷新前临时记录"——因为 setExpanded 触发 itemExpanded 信号后
        # 会立即调 _save_tpl_expanded 覆盖原值，需断开信号避免写脏。
        saved = self._load_saved_tpl_expanded()  # list of [type, [cat1..cat4]] 或 None
        if saved is not None:
            expanded = set()
            for item in saved:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    t, cats = item[0], tuple(item[1])
                    expanded.add((t, cats))
        else:
            expanded = set()
        selected_key = None
        cur = self.tpl_tree.currentItem()
        if cur:
            d = cur.data(0, Qt.UserRole) or {}
            selected_key = (d.get("type"), tuple(d.get(k, "") for k in ("cat1", "cat2", "cat3", "cat4")))

        self.tpl_tree.clear()
        cat1_list = self.tm.get_all_category1()
        for cat1 in cat1_list:
            cat1_item = QTreeWidgetItem(self.tpl_tree, [cat1, ""])
            cat1_item.setData(0, Qt.UserRole, {"type": "cat1", "cat1": cat1})
            fnt = cat1_item.font(0)
            fnt.setBold(True)
            cat1_item.setFont(0, fnt)
            cat1_item.setForeground(0, QBrush(QColor(themes.color("tree_cat1"))))
            btn1 = self._make_plus_btn("新增类型2")
            btn1.clicked.connect(lambda _, c=cat1: self._add_category2_from_tree(c))
            self.tpl_tree.setItemWidget(cat1_item, 1, btn1)

            cat2_list = self.tm.get_all_category2(cat1)
            templates = self.tm.list_templates(category1=cat1)
            if not cat2_list and not templates:
                continue
            for cat2 in cat2_list:
                cat2_item = QTreeWidgetItem(cat1_item, [cat2, ""])
                cat2_item.setData(0, Qt.UserRole, {"type": "cat2", "cat1": cat1, "cat2": cat2})
                cat2_item.setForeground(0, QBrush(QColor(themes.color("tree_cat2"))))
                btn2 = self._make_plus_btn("新增类型3")
                btn2.clicked.connect(lambda _, c1=cat1, c2=cat2: self._add_category3_from_tree(c1, c2))
                self.tpl_tree.setItemWidget(cat2_item, 1, btn2)

                cat3_list = self.tm.get_all_category3(cat1, cat2)
                tpls_no_cat3 = [t for t in templates if t.get("category2") == cat2 and not t.get("category3")]
                for t in tpls_no_cat3:
                    self._add_template_node(cat2_item, t)
                for cat3 in cat3_list:
                    cat3_item = QTreeWidgetItem(cat2_item, [cat3, ""])
                    cat3_item.setData(0, Qt.UserRole, {"type": "cat3", "cat1": cat1, "cat2": cat2, "cat3": cat3})
                    cat3_item.setForeground(0, QBrush(QColor(themes.color("tree_cat3"))))
                    btn3 = self._make_plus_btn("新增类型4")
                    btn3.clicked.connect(lambda _, c1=cat1, c2=cat2, c3=cat3: self._add_category4_from_tree(c1, c2, c3))
                    self.tpl_tree.setItemWidget(cat3_item, 1, btn3)

                    cat4_list = self.tm.get_all_category4(cat1, cat2, cat3)
                    tpls_no_cat4 = [t for t in templates if t.get("category2") == cat2 and t.get("category3") == cat3 and not t.get("category4")]
                    for t in tpls_no_cat4:
                        self._add_template_node(cat3_item, t)
                    for cat4 in cat4_list:
                        cat4_item = QTreeWidgetItem(cat3_item, [cat4, ""])
                        cat4_item.setData(0, Qt.UserRole, {"type": "cat4", "cat1": cat1, "cat2": cat2, "cat3": cat3, "cat4": cat4})
                        cat4_item.setForeground(0, QBrush(QColor(themes.color("tree_cat4"))))
                        tpls_cat4 = [t for t in templates if t.get("category2") == cat2 and t.get("category3") == cat3 and t.get("category4") == cat4]
                        for t in tpls_cat4:
                            self._add_template_node(cat4_item, t)

        placeholder = QTreeWidgetItem(self.tpl_tree, ["", ""])
        placeholder.setData(0, Qt.UserRole, {"type": "add_cat1"})
        fnt = placeholder.font(0)
        fnt.setBold(True)
        placeholder.setFont(0, fnt)
        add_cat1_btn = QPushButton("+  新增类型1")
        add_cat1_btn.setObjectName("SmallBtn")
        add_cat1_btn.setFixedHeight(22)
        add_cat1_btn.setToolTip("新增类型1")
        add_cat1_btn.clicked.connect(self._add_category1)
        self.tpl_tree.setItemWidget(placeholder, 0, add_cat1_btn)
        # 恢复持久化的展开状态。期间触发 itemExpanded 会覆盖 saved，
        # 用 _restoring_tpl 标志让 itemExpanded 处理函数跳过写盘。
        if expanded:
            self._restoring_tpl = True
            try:
                it2 = QTreeWidgetItemIterator(self.tpl_tree)
                while it2.value():
                    item = it2.value()
                    data = item.data(0, Qt.UserRole) or {}
                    key = (data.get("type"), tuple(data.get(k, "") for k in ("cat1", "cat2", "cat3", "cat4")))
                    if key in expanded:
                        item.setExpanded(True)
                    if selected_key and key == selected_key:
                        self.tpl_tree.setCurrentItem(item)
                    it2 += 1
            finally:
                self._restoring_tpl = False
        else:
            self.tpl_tree.collapseAll()
        # 刷新结束时同步一次"当前真实状态"到配置（防止用户从未操作过任何节点时，
        # 之前用代码展开/折叠的临时状态被遗留下来）
        self._save_tpl_expanded(self._collect_tpl_expanded())

    def _add_template_node(self, parent_item, t):
        keyword = t.get("keyword", t.get("name", ""))
        text = f"{t['name']}  (关键字: {keyword})"
        item = QTreeWidgetItem(parent_item, [text])
        item.setData(0, Qt.UserRole, {"type": "template", "data": t})
        item.setForeground(0, QBrush(QColor(themes.color("table_note"))))

    def update_script_list(self):
        self._refresh_scripts()

    def _refresh_scripts(self):
        if not hasattr(self, "script_tree") or self.script_tree is None:
            return
        scripts = self.se.list_scripts()
        self.script_tree.clear()

        normal_root = QTreeWidgetItem(self.script_tree, ["普通脚本"])
        normal_root.setData(0, Qt.UserRole, {"type": "folder", "stype": "normal"})
        fnt = normal_root.font(0)
        fnt.setBold(True)
        normal_root.setFont(0, fnt)
        normal_root.setForeground(0, QBrush(QColor(themes.color("root_normal"))))

        general_root = QTreeWidgetItem(self.script_tree, ["通用脚本"])
        general_root.setData(0, Qt.UserRole, {"type": "folder", "stype": "general"})
        general_root.setFont(0, fnt)
        general_root.setForeground(0, QBrush(QColor(themes.color("root_general"))))

        replay_root = QTreeWidgetItem(self.script_tree, ["回放脚本"])
        replay_root.setData(0, Qt.UserRole, {"type": "folder", "stype": "replay"})
        replay_root.setFont(0, fnt)
        replay_root.setForeground(0, QBrush(QColor(themes.color("root_general"))))  # 复用 general 色作 fallback

        normal_count = 0
        general_count = 0
        replay_count = 0
        for s in scripts:
            stype = getattr(s, 'script_type', 'normal')
            item_text = f"{s.name} ({len(s.steps)}步)"
            if stype == "general":
                child = QTreeWidgetItem(general_root, [item_text])
                child.setData(0, Qt.UserRole, {"type": "script", "data": s, "stype": "general"})
                general_count += 1
            elif stype == "replay":
                child = QTreeWidgetItem(replay_root, [item_text])
                child.setData(0, Qt.UserRole, {"type": "script", "data": s, "stype": "replay"})
                replay_count += 1
            else:
                child = QTreeWidgetItem(normal_root, [item_text])
                child.setData(0, Qt.UserRole, {"type": "script", "data": s, "stype": "normal"})
                normal_count += 1

        normal_root.setText(0, f"普通脚本 ({normal_count})")
        general_root.setText(0, f"通用脚本 ({general_count})")
        replay_root.setText(0, f"回放脚本 ({replay_count})")
        self.script_tree.expandAll()

    def update_task_list(self):
        self._refresh_tasks()

    def _refresh_tasks(self):
        if not self.te:
            return
        if not hasattr(self, "task_list") or self.task_list is None:
            return
        self.task_list.clear()
        tasks = self.te.list_tasks()
        for t in tasks:
            item = QListWidgetItem(f"{t.name} ({len(t.script_names)}个脚本)")
            item.setData(Qt.UserRole, t)
            self.task_list.addItem(item)

    # ---- emulator actions ----

    def _on_connect(self):
        item = self.emu_list.currentItem()
        if not item:
            return
        idx = item.data(Qt.UserRole)
        self.connect_requested.emit(idx)

    def _on_disconnect(self):
        item = self.emu_list.currentItem()
        if not item:
            return
        idx = item.data(Qt.UserRole)
        self.disconnect_requested.emit(idx)

    def _on_start_app(self):
        item = self.emu_list.currentItem()
        if not item:
            return
        idx = item.data(Qt.UserRole)
        self.em.start_app(idx)

    # ---- template actions ----

    def _get_selected_template(self):
        item = self.tpl_tree.currentItem()
        if not item:
            return None
        data = item.data(0, Qt.UserRole)
        if not data or data.get("type") != "template":
            return None
        return data["data"]

    def _on_template_context_menu(self, pos):
        item = self.tpl_tree.itemAt(pos)
        if not item:
            return
        data = item.data(0, Qt.UserRole)
        if not data:
            return
        menu = QMenu(self)
        if data.get("type") == "template":
            menu.addAction("编辑", self._edit_template)
            menu.addAction("修改类型", lambda: self._change_template_type(data["data"]))
            menu.addAction("删除", self._delete_template)
        elif data.get("type") in ("cat1", "cat2", "cat3", "cat4"):
            t = data["type"]
            cat1 = data.get("cat1", "")
            cat2 = data.get("cat2", "")
            cat3 = data.get("cat3", "")
            cat4 = data.get("cat4", "")
            level = int(t[3])
            parents = {1: (), 2: (cat1,), 3: (cat1, cat2), 4: (cat1, cat2, cat3)}[level]
            cn_name = {1: cat1, 2: cat2, 3: cat3, 4: cat4}[level]
            # 新增子类型
            if level == 1:
                menu.addAction("新增类型2", lambda: self._add_category2_from_tree(cat1))
                menu.addAction("新增模板", lambda: self._add_template_with_cat(cat1, ""))
            elif level == 2:
                menu.addAction("新增类型3", lambda: self._add_category3_from_tree(cat1, cat2))
                menu.addAction("新增模板", lambda: self._add_template_with_cat(cat1, cat2))
            elif level == 3:
                menu.addAction("新增类型4", lambda: self._add_category4_from_tree(cat1, cat2, cat3))
                menu.addAction("新增模板", lambda: self._add_template_with_cat(cat1, cat2, cat3))
            else:
                menu.addAction("新增模板", lambda: self._add_template_with_cat(cat1, cat2, cat3, cat4))
            # 重命名 / 删除（内置类型1也允许重命名）
            menu.addSeparator()
            menu.addAction("重命名", lambda: self._rename_category(level, cn_name, parents))
            menu.addAction("删除", lambda: self._delete_category_node(level, cn_name, parents))
        if menu.actions():
            menu.exec(self.tpl_tree.viewport().mapToGlobal(pos))

    def _rename_category(self, level, cn_name, parents):
        title = f"重命名类型{level}"
        new_name, ok = QInputDialog.getText(self, title,
                                            f"请输入新名称（原: {cn_name}）：",
                                            text=cn_name)
        if not ok or not new_name.strip() or new_name.strip() == cn_name:
            return
        result = self.tm.rename_category(level, cn_name, new_name.strip(), parents)
        if result.get("status") == "ok":
            self._refresh_templates()
            show_tip(self, f"已重命名为: {new_name.strip()}")
        else:
            show_tip(self, f"重命名失败: {result.get('msg', '')}")

    def _delete_category_node(self, level, cn_name, parents):
        cnt = self.tm.count_templates_in_category(level, cn_name, parents)
        name_path = "/".join(list(parents) + [cn_name])
        if cnt > 0:
            show_tip(self, f"类型\"{name_path}\"下还有 {cnt} 个模板，不能删除")
            return
        reply = QMessageBox.question(self, "确认删除", f"确认删除空类型\"{name_path}\"?")
        if reply != QMessageBox.Yes:
            return
        ok, msg = self.tm.delete_category(level, cn_name, parents)
        if ok:
            self._refresh_templates()
            QToolTip.showText(QCursor.pos(), f"已删除类型: {name_path}", self)
            QTimer.singleShot(2000, lambda: QToolTip.hideText())
        else:
            show_tip(self, f"删除失败: {msg}")

    def _add_category2_from_tree(self, cat1):
        cn_name, ok = QInputDialog.getText(self, "新增类型2", f"请输入类型2名称（中文，隶属于{cat1}）：")
        if not ok or not cn_name.strip():
            return
        cn_name = cn_name.strip()
        try:
            en_name = self.tm.add_category2(cat1, cn_name)
        except Exception as e:
            show_tip(self, f"新增类型2失败: {e}")
            return
        self._refresh_templates()
        show_tip(self, f"已新增类型2: {cn_name}")

    def _add_category3_from_tree(self, cat1, cat2):
        cn_name, ok = QInputDialog.getText(self, "新增类型3", f"请输入类型3名称（中文，隶属于{cat1}/{cat2}）：")
        if not ok or not cn_name.strip():
            return
        cn_name = cn_name.strip()
        try:
            en_name = self.tm.add_category3(cat1, cat2, cn_name)
        except Exception as e:
            show_tip(self, f"新增类型3失败: {e}")
            return
        self._refresh_templates()
        show_tip(self, f"已新增类型3: {cn_name}")

    def _add_category4_from_tree(self, cat1, cat2, cat3):
        cn_name, ok = QInputDialog.getText(self, "新增类型4", f"请输入类型4名称（中文，隶属于{cat1}/{cat2}/{cat3}）：")
        if not ok or not cn_name.strip():
            return
        cn_name = cn_name.strip()
        try:
            en_name = self.tm.add_category4(cat1, cat2, cat3, cn_name)
        except Exception as e:
            show_tip(self, f"新增类型4失败: {e}")
            return
        self._refresh_templates()
        show_tip(self, f"已新增类型4: {cn_name}")

    def _add_template_with_cat(self, cat1, cat2, cat3="", cat4=""):
        from ui.template_dialog import TemplateDialog
        dlg = TemplateDialog(self.tm, self.ss, self.em, parent=self)
        idx1 = dlg.cat1_combo.findText(cat1)
        if idx1 >= 0:
            dlg.cat1_combo.setCurrentIndex(idx1)
        if cat2:
            dlg._populate_cat2()
            idx2 = dlg.cat2_combo.findText(cat2)
            if idx2 >= 0:
                dlg.cat2_combo.setCurrentIndex(idx2)
        if cat3:
            dlg._populate_cat3()
            idx3 = dlg.cat3_combo.findText(cat3)
            if idx3 >= 0:
                dlg.cat3_combo.setCurrentIndex(idx3)
        if cat4:
            dlg._populate_cat4()
            idx4 = dlg.cat4_combo.findText(cat4)
            if idx4 >= 0:
                dlg.cat4_combo.setCurrentIndex(idx4)
        dlg.template_saved.connect(lambda c1, c2, n: self._refresh_templates())
        dlg.exec()

    def _delete_template(self):
        t = self._get_selected_template()
        if not t:
            show_tip(self, "请先选择一个模板")
            return
        reply = QMessageBox.question(self, "确认", f"删除模板\"{t['name']}\"?")
        if reply == QMessageBox.Yes:
            cat3 = t.get("category3", "")
            cat4 = t.get("category4", "")
            self.tm.delete_template(t["category1"], t["category2"], t["name"], cat3, cat4)
            self._refresh_templates()

    def _edit_template(self):
        t = self._get_selected_template()
        if not t:
            show_tip(self, "请先选择一个模板")
            return
        old_cats = (t.get("category1", ""), t.get("category2", ""),
                    t.get("category3", ""), t.get("category4", ""))
        old_name = t.get("name", "")
        from ui.template_dialog import TemplateDialog
        dlg = TemplateDialog(self.tm, self.ss, self.em, edit_template=t, parent=self)

        def _on_template_edited(c1, c2, name):
            # 查找保存后的最新模板数据
            new_t = None
            for cand in self.tm.list_templates(category1=c1, category2=c2):
                if cand.get("name") == name:
                    new_t = cand
                    break
            if new_t is None:
                self._refresh_templates()
                return
            new_cats = (new_t.get("category1", ""), new_t.get("category2", ""),
                        new_t.get("category3", ""), new_t.get("category4", ""))
            # 类型/名字没变 → 只更新该节点，不重建树（保持展开状态）
            if new_cats == old_cats and name == old_name:
                self._update_template_node(new_t)
            else:
                self._refresh_templates()

        dlg.template_saved.connect(_on_template_edited)
        dlg.exec()

    def _update_template_node(self, t):
        """只更新模板树中对应模板节点的显示文本与数据，不重建整棵树。
        用于修改关键字/阈值等不改动分类结构的编辑，避免触发全树重建与展开状态重置。"""
        it = QTreeWidgetItemIterator(self.tpl_tree)
        while it.value():
            item = it.value()
            d = item.data(0, Qt.UserRole) or {}
            if d.get("type") == "template":
                td = d.get("data") or {}
                if (td.get("category1") == t.get("category1") and
                        td.get("category2") == t.get("category2") and
                        td.get("category3") == t.get("category3") and
                        td.get("category4") == t.get("category4") and
                        td.get("name") == t.get("name")):
                    keyword = t.get("keyword", t.get("name", ""))
                    item.setText(0, f"{t['name']}  (关键字: {keyword})")
                    item.setData(0, Qt.UserRole, {"type": "template", "data": t})
                    break
            it += 1

    def _change_template_type(self, t):
        """修改模板的类型1-4（逐级选择），并移动文件到新目录"""
        old_cats = [t.get("category1", ""), t.get("category2", ""),
                    t.get("category3", ""), t.get("category4", "")]
        labels = ["类型1", "类型2", "类型3（可留空）", "类型4（可留空，需类型3）"]
        new_cats = []
        for i, (label, old_val) in enumerate(zip(labels, old_cats)):
            if i == 0:
                items = self.tm.get_all_category1()
            elif i == 1:
                items = self.tm.get_all_category2(new_cats[0])
            elif i == 2:
                if not new_cats[0] or not new_cats[1]:
                    new_cats.append("")
                    continue
                items = [""] + self.tm.get_all_category3(new_cats[0], new_cats[1])
            else:
                cat3 = new_cats[2]
                if not cat3:
                    new_cats.append("")
                    break
                items = [""] + self.tm.get_all_category4(new_cats[0], new_cats[1], cat3)
            default = old_val if old_val in items else (items[0] if items else "")
            name, ok = QInputDialog.getItem(self, "修改类型",
                                            f"模板\"{t['name']}\" - 选择新{label}:",
                                            items, max(0, items.index(default)) if default in items else 0,
                                            False)
            if not ok:
                return
            val = "" if name == "" or name == "（空）" else name
            if i >= 2 and val == "":
                # 类型3/4留空：后续级别也置空
                new_cats.append(val)
                while len(new_cats) < 4:
                    new_cats.append("")
                break
            if i < 2 and not val:
                show_tip(self, f"{label}不能为空")
                return
            new_cats.append(val)

        while len(new_cats) < 4:
            new_cats.append("")

        cat1, cat2, cat3, cat4 = new_cats
        old_key_parts = [c for c in old_cats if c] + [t["name"]]
        old_key = "/".join(old_key_parts)
        result = self.tm.update_template(
            old_key, cat1, cat2, t["name"],
            image_path=t.get("path", ""),
            threshold=t.get("threshold"),
            keyword=t.get("keyword"),
            category3=cat3, category4=cat4
        )
        if result.get("status") == "saved":
            self._refresh_templates()
            path_str = "/".join([c for c in new_cats if c]) or "-"
            show_tip(self, f"已修改类型: {path_str}")
        else:
            show_tip(self, f"修改失败: {result.get('msg', '')}")

    def _add_category1(self):
        cn_name, ok = QInputDialog.getText(self, "新增类型1", "请输入类型1名称（中文）：")
        if not ok or not cn_name.strip():
            return
        cn_name = cn_name.strip()
        try:
            en_name = self.tm.add_category1(cn_name)
        except Exception as e:
            show_tip(self, f"新增类型1失败: {e}")
            return
        self._refresh_templates()
        show_tip(self, f"已新增类型1: {cn_name}")

    # ---- script actions ----

    def _get_selected_script(self):
        item = self.script_tree.currentItem()
        if not item:
            return None, None
        data = item.data(0, Qt.UserRole)
        if not data or data.get("type") != "script":
            return None, None
        return data["data"], data.get("stype", "normal")

    def _on_script_context_menu(self, pos):
        item = self.script_tree.itemAt(pos)
        if not item:
            return
        data = item.data(0, Qt.UserRole)
        if not data:
            return

        menu = QMenu(self)
        if data.get("type") == "folder":
            stype = data.get("stype", "normal")
            label = "新增通用脚本" if stype == "general" else "新增普通脚本"
            action = menu.addAction(label)
            action.triggered.connect(lambda: self._add_script_with_type(stype))
        elif data.get("type") == "script":
            menu.addAction("编辑", self._edit_script)
            menu.addAction("执行", self._run_script)
            menu.addAction("删除", self._delete_script)
        if menu.actions():
            menu.exec(self.script_tree.viewport().mapToGlobal(pos))

    def _add_script_with_type(self, script_type):
        from ui.script_dialog import ScriptDialog
        dlg = ScriptDialog(self.se, self.em, self.tm, script_type=script_type, parent=self)
        dlg.script_saved.connect(self._refresh_scripts)
        dlg.exec()

    def _delete_script(self):
        script, _ = self._get_selected_script()
        if not script:
            show_tip(self, "请先选择一个脚本")
            return
        reply = QMessageBox.question(self, "确认", f"删除脚本\"{script.name}\"?")
        if reply == QMessageBox.Yes:
            self.se.delete_script(script.name)
            self._refresh_scripts()

    def _edit_script(self):
        script, _ = self._get_selected_script()
        if not script:
            show_tip(self, "请先选择一个脚本")
            return
        from ui.script_dialog import ScriptDialog
        dlg = ScriptDialog(self.se, self.em, self.tm, edit_script=script, parent=self)
        dlg.script_saved.connect(self._refresh_scripts)
        dlg.exec()

    def _run_script(self):
        # 若正在执行，则停止
        if getattr(self, "_run_thread", None) and self._run_thread.isRunning():
            self._request_stop_script()
            return
        script, _ = self._get_selected_script()
        if not script:
            return

        self.append_log(f"开始执行脚本: {script.name} ({len(script.steps)}步)", "info")
        self._set_run_btn(self.run_st_btn, running=True)
        self._run_thread = ScriptRunThread(script, self.se, self.em, self.ss, self.cv)
        self._run_thread.progress.connect(self._on_run_progress)
        self._run_thread.finished_run.connect(lambda r: self._on_run_finished(r, self.run_st_btn))
        self._run_thread.start()

    def _request_stop_script(self):
        t = getattr(self, "_run_thread", None)
        if t:
            self.append_log("请求停止脚本执行...", "warn")
            t.request_stop()

    def _set_run_btn(self, btn, running):
        """运行/停止按钮状态切换。"""
        if running:
            btn.setText("停止")
            btn.setObjectName("DangerBtn")
        else:
            btn.setText("执行")
            btn.setObjectName("SuccessBtn")
        btn.setEnabled(True)

    def _app_title(self):
        """主窗口基础标题（含版本号），未找到则用默认名"""
        win = self.window()
        if win is not None:
            t = getattr(win, "APP_TITLE", None)
            if t:
                return t
        return "自动化测试工具"

    def _on_run_progress(self, current, total, msg):
        self.window().setWindowTitle(f"{self._app_title()} - 执行中 {current}/{total} - {msg}")
        self.append_log(f"  [{current}/{total}] {msg}", "info")

    def _on_run_finished(self, results, btn):
        self._set_run_btn(btn, running=False)
        self.window().setWindowTitle(self._app_title())
        ok_count = sum(1 for r in results if r["ok"])
        total = len(results)
        stopped = any(r.get("msg") == "已手动停止" for r in results)
        for r in results:
            step = r.get("step", {})
            note = step.get("note", "")
            if r["ok"]:
                self.append_log(f"  ✓ {note} - {r['msg']}", "success")
            elif r.get("msg") == "已手动停止":
                self.append_log(f"  ⏹ {note} - {r['msg']}", "warn")
            else:
                self.append_log(f"  ✗ {note} - {r['msg']}", "error")
        if stopped:
            self.append_log(f"执行已停止（完成 {ok_count}/{total}）", "warn")
            return
        if ok_count == total:
            self.append_log(f"执行完成: {ok_count}/{total} 成功", "success")
            show_tip(self, f"执行完成 ({ok_count}/{total}成功)")
        else:
            self.append_log(f"执行结束: {ok_count}/{total} 成功, {total - ok_count} 失败", "warn")
            show_tip(self, f"执行结束: {ok_count}/{total} 成功, {total - ok_count} 失败")

    # ---- task actions ----

    def _delete_task(self):
        item = self.task_list.currentItem()
        if not item:
            return
        t = item.data(Qt.UserRole)
        reply = QMessageBox.question(self, "确认", f"删除任务\"{t.name}\"?")
        if reply == QMessageBox.Yes:
            self.te.delete_task(t.name)
            self._refresh_tasks()

    def _edit_task(self):
        item = self.task_list.currentItem()
        if not item:
            show_tip(self, "请先选择一个任务")
            return
        task = item.data(Qt.UserRole)
        from ui.task_dialog import TaskDialog
        dlg = TaskDialog(self.se, self.te, edit_task=task, parent=self)
        dlg.task_saved.connect(self._refresh_tasks)
        dlg.exec()

    def _run_task(self):
        # 若正在执行，则停止
        if getattr(self, "_task_run_thread", None) and self._task_run_thread.isRunning():
            self._request_stop_task()
            return
        item = self.task_list.currentItem()
        if not item:
            return
        task = item.data(Qt.UserRole)

        scripts = []
        for sname in task.script_names:
            scripts_list = self.se.list_scripts()
            found = None
            for s in scripts_list:
                if s.name == sname:
                    found = s
                    break
            if not found:
                show_tip(self, f"脚本\"{sname}\"未找到")
                return
            scripts.append(found)

        self.append_log(f"开始执行任务: {task.name} ({len(scripts)}个脚本)", "info")
        self._set_run_btn(self.run_st_btn, running=True)
        self._task_run_thread = TaskRunThread(scripts, self.se, self.em, self.ss, self.cv)
        self._task_run_thread.progress.connect(self._on_run_progress)
        self._task_run_thread.finished_run.connect(lambda r: self._on_run_finished(r, self.run_st_btn))
        self._task_run_thread.start()

    def _request_stop_task(self):
        t = getattr(self, "_task_run_thread", None)
        if t:
            self.append_log("请求停止任务执行...", "warn")
            t.request_stop()

    # ---- 脚本任务合并区的统一操作 ----

    def _on_add_st(self):
        """打开新增脚本/新增任务页签对话框。"""
        from ui.script_dialog import ScriptDialog
        from ui.task_dialog import TaskDialog

        dlg = QDialog(self)
        dlg.setWindowTitle("新增脚本 / 新增任务")
        dlg.setMinimumSize(1300, 900)
        layout = QVBoxLayout(dlg)

        tabs = QTabWidget()
        layout.addWidget(tabs)

        # 页签 1：新增脚本
        self._st_script_dlg = ScriptDialog(self.se, self.em, self.tm, script_type="normal", parent=tabs)
        tabs.addTab(self._st_script_dlg, "新增脚本")

        # 页签 2：新增任务
        self._st_task_dlg = TaskDialog(self.se, self.te, parent=tabs)
        tabs.addTab(self._st_task_dlg, "新增任务")

        # 保存成功后刷新列表并关闭外层对话框
        self._st_script_dlg.script_saved.connect(lambda: (self._refresh_scripts(), dlg.close()))
        self._st_task_dlg.task_saved.connect(lambda: (self._refresh_tasks(), dlg.close()))

        dlg.exec()

    def _edit_st_selected(self):
        """编辑当前选中的脚本或任务。"""
        if self.script_tree.currentItem() is not None:
            self._edit_script()
        elif self.task_list.currentItem() is not None:
            self._edit_task()
        else:
            show_tip(self, "请先选择脚本或任务")

    def _delete_st_selected(self):
        """删除当前选中的脚本或任务。"""
        if self.script_tree.currentItem() is not None:
            self._delete_script()
        elif self.task_list.currentItem() is not None:
            self._delete_task()
        else:
            show_tip(self, "请先选择脚本或任务")

    def _run_st_selected(self):
        """执行当前选中的脚本或任务。"""
        if self.script_tree.currentItem() is not None:
            self._run_script()
        elif self.task_list.currentItem() is not None:
            self._run_task()
        else:
            show_tip(self, "请先选择脚本或任务")
