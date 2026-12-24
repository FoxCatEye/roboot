# -*- coding: utf-8 -*-
"""RobotPanel：机器人第 5 列面板。

设计：
    - 顶部按钮条：新增 / 全部启动 / 全部停止 / 刷新 / 删除选中
    - 中部：机器人表格（名称 / 项目 / 模拟器 / 模式 / 状态按钮 / 最后决策 / 决策时间）
    - 底部：决策日志流（最后 N 条）
    - 状态列使用 QPushButton：未启动时显示"启动"，运行中显示"停止"，点击切换
"""
import datetime as _dt
import logging
from typing import Optional

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView,
    QTextEdit, QLabel, QComboBox, QLineEdit, QCheckBox,
)

from robot.manager import RobotManager
from robot.ui.robot_dialog import RobotDialog

logger = logging.getLogger(__name__)

_BTN_START_STYLE = (
    "QPushButton{background:#27ae60;color:#fff;font-weight:bold;"
    "border:1px solid #1d8348;border-radius:4px;padding:4px 10px;}"
    "QPushButton:hover{background:#2ecc71;}"
    "QPushButton:pressed{background:#1e8449;}"
)
_BTN_STOP_STYLE = (
    "QPushButton{background:#c0392b;color:#fff;font-weight:bold;"
    "border:1px solid #922;border-radius:4px;padding:4px 10px;}"
    "QPushButton:hover{background:#e74c3c;}"
    "QPushButton:pressed{background:#922;}"
)


class RobotPanel(QWidget):
    """机器人管理面板（可作为主窗口第 5 列）。"""

    robot_selected = Signal(object)      # Robot 对象
    robot_added = Signal(object)         # Robot 对象（新增机器人时）
    robot_removed = Signal(str)          # robot_id（删除机器人时）
    log_line = Signal(str, str, str)     # robot_id, level, message（右侧专属日志面板）
    decision_made = Signal(str, object)  # robot_id, Decision
    log_message = Signal(str, str)       # level, message（转发到主界面「执行日志」）
    confirm_requested = Signal(object, object, object)  # robot, decision, snapshot
    # **幺地人统计确认**（用户 11-18）：robot, stat, round_no
    ydr_confirm_requested = Signal(object, object, object)
    # **幺地人操作确认**（用户 11-20）：robot, action_info
    ydr_action_requested = Signal(object, object)
    # **吃组合选择**（用户 11-20）：(robot, name, opts, want_pair)
    ydr_chow_choose_requested = Signal(object, object, object, object)
    # **吃组合取消**（用户 11-20）：用户取消组合选择 →
    # 关闭 chowview 回到吃、过界面
    ydr_chow_cancel_requested = Signal(object)

    # 按钮样式常量
    STYLE_START = _BTN_START_STYLE
    STYLE_STOP = _BTN_STOP_STYLE

    def __init__(self, parent=None, manager: Optional[RobotManager] = None):
        super().__init__(parent)
        self.manager = manager or RobotManager()
        self._known_ids = set()
        self._suppress_fill = False
        # 恢复上次保存的机器人（下次打开仍然存在）
        try:
            self.manager.load()
        except Exception as e:
            logger.warning("恢复机器人列表失败：%s", e)
        self._build_ui()
        self.refresh()
        # 定时刷新按钮状态与决策列（1.5 秒一次，避免用户操作被打断）
        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self._refresh_statuses)
        self._timer.start()

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)

        # 标题行：标题 + 识别方式下拉框（识图模式 / Poco 模式）
        title_row = QHBoxLayout()
        title = QLabel("🤖 机器人区")
        title.setStyleSheet("font-size: 14px; font-weight: bold; padding: 4px 0;")
        title_row.addWidget(title)
        # **识别方式右对齐**（用户 12-01）：标题占左侧，识别方式靠右
        title_row.addStretch(1)
        _lbl_rm = QLabel("识别方式:")
        _lbl_rm.setStyleSheet("font-size:12px;color:#666;")
        title_row.addWidget(_lbl_rm)
        self.cmb_recog_mode = QComboBox()
        self.cmb_recog_mode.addItem("识图模式", "recog")
        self.cmb_recog_mode.addItem("Poco 模式", "poco")
        self.cmb_recog_mode.setMinimumHeight(26)
        self.cmb_recog_mode.setMinimumWidth(120)
        _nl_rm = chr(10)
        self.cmb_recog_mode.setToolTip(
            "识别方式：" + _nl_rm +
            "· 识图模式：OpenCV 模板匹配识别牌面与按钮" + _nl_rm +
            "· Poco 模式：Poco SDK 控件树操作 UI")

        try:
            from config.app_config import get as _cfg_get
            _rm = _cfg_get("robot.recog_mode", "recog")
        except Exception:
            _rm = "recog"
        self.cmb_recog_mode.blockSignals(True)
        _pos = self.cmb_recog_mode.findData(_rm)
        self.cmb_recog_mode.setCurrentIndex(_pos if _pos >= 0 else 0)
        self.cmb_recog_mode.blockSignals(False)
        # 记录当前识别方式，供切换时断开旧连接判断
        self._recog_mode_cached = str(_rm)
        self.cmb_recog_mode.currentIndexChanged.connect(self._on_recog_mode_changed)
        title_row.addWidget(self.cmb_recog_mode)
        v.addLayout(title_row)

        # ================= 机器人区按钮行 =================
        row = QHBoxLayout()
        row.setSpacing(4)
        self.btn_add = QPushButton("新增")
        self.btn_add.setToolTip("新增机器人到机器人区")
        self.btn_toggle = QPushButton("启动")
        self.btn_toggle.setToolTip("启动/停止列表内所有机器人")
        self.btn_refresh = QPushButton("刷新")
        self.btn_remove = QPushButton("删除")
        self.btn_remove.setToolTip("删除选中机器人")
        # 识别方式连接按钮（识图→scrcpy，Poco→Poco 控件；按识别方式判断，跟随选中行）
        # 始终显示；识图模式下占据原「测试识别」位置
        self.btn_poco_connect = QPushButton("连接")
        self.btn_poco_connect.setToolTip(
            "批量连接/断开：作用于列表内**所有**已绑定模拟器的机器人\n"
            "（识图=scrcpy 拉流，Poco=控件树）\n"
            "有任何一台未连接 → 全部连接；全部已连接 → 全部断开")
        self.btn_poco_connect.clicked.connect(self._on_poco_connect)
        self.btn_learn_tmpl = QPushButton("模版")
        self.btn_learn_tmpl.setToolTip("提取模版：牌张提取 / 操作提取 / 识别区域设置")
        self.btn_poco_tree = QPushButton("控件树")
        self.btn_poco_tree.setToolTip("导出当前界面的 Poco 控件树（JSON 摘要）")
        self.btn_poco_tree.clicked.connect(self._on_poco_tree)
        for b in (self.btn_add, self.btn_toggle, self.btn_refresh, self.btn_remove,
                  self.btn_poco_connect, self.btn_learn_tmpl,
                  self.btn_poco_tree):
            b.setMinimumHeight(28)
            row.addWidget(b)
        v.addLayout(row)

        # ================= 机器人区表格（7列，项目已移到左下角全局设置） =================
        # **列调整**（用户 12-01）：去掉「状态」列与「模式」列
        #   · 状态列 → 取消（运行状态不再单独占一栏）
        #   · 模式列 → 改为**全局**下拉框（标题行，识别方式右侧）
        self.robot_table = QTableWidget(0, 5)
        self.robot_table.setHorizontalHeaderLabels(
            ["名称", "模拟器", "连接", "最后决策", "决策时间"])
        hh = self.robot_table.horizontalHeader()
        # 各列平分宽度
        hh.setSectionResizeMode(QHeaderView.Stretch)
        self.robot_table.verticalHeader().setVisible(False)
        self.robot_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.robot_table.setSelectionMode(QTableWidget.SingleSelection)
        self.robot_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.robot_table.itemSelectionChanged.connect(self._refresh_conn_btn)
        v.addWidget(self.robot_table, 1)

        # 应用初始识别方式可见性（不触发保存）
        self._apply_recog_mode_visibility()

        # ================= 左下角：全局特性开关 =================
        # 换三张是"当前这局游戏有没有这个环节"的规则开关，
        # 对所有机器人统一生效，所以放机器人区整体左下角，
        # 而不是每个机器人的配置里（那要勾 N 次，还容易漏）。
        sw_row = QHBoxLayout()
        sw_row.setContentsMargins(4, 2, 4, 2)
        # 全局项目/知识库：对列表内所有机器人生效（原先在表格里逐行选，
        # 现改为左下一处统一设置；新建机器人也直接采用这里的选择）
        lbl_proj = QLabel("项目：")
        sw_row.addWidget(lbl_proj)
        self.cmb_project = QComboBox()
        self.cmb_project.setMinimumHeight(26)
        self.cmb_project.setMinimumWidth(150)
        self.cmb_project.setToolTip("知识库项目，对此处所有机器人生效")
        self._populate_project_combo()
        self.cmb_project.currentIndexChanged.connect(self._on_project_combo_changed)
        sw_row.addWidget(self.cmb_project)
        # ==================================================================
        # 【已移除】「换三张」勾选框（用户 11-16 方案 A）
        #
        # 改为**自动判断**后不再需要手动勾选：
        #   · 界面出现 `HuanSanZhang/State` 节点 → 就是换三张阶段，自动执行
        #   · 与**定缺**的处理方式一致（定缺一直按项目规则自动判断）
        #
        # 移除原因：没勾选时换三张界面会被判成「未识别」→ 机器人卡住
        # （用户实测踩坑 14:01）。
        #
        # 如需恢复手动开关，取消下面注释并恢复 `_need_exchange()` 里的
        # 全局开关判断即可。
        # ------------------------------------------------------------------
        # self.chk_exchange = QCheckBox("换三张")
        # self.chk_exchange.setToolTip(...)
        # try:
        #     from config.app_config import get as _cfg_get
        #     self.chk_exchange.setChecked(
        #         bool(_cfg_get("robot.exchange_three", False)))
        # except Exception:
        #     self.chk_exchange.setChecked(False)
        # self.chk_exchange.toggled.connect(self._on_exchange_toggled)
        # sw_row.addWidget(self.chk_exchange)
        # ==================================================================

        # **AAA 为炸弹**（仅跑得快显示，用户 11-13）：
        # 勾选后 AAA 视为最大炸弹（可压任意非炸弹，炸弹之间 AAA 最大）。
        self.chk_aaa_bomb = QCheckBox("AAA为炸弹")
        _aaa_tip = (
            "跑得快规则：勾选后 AAA 视为<最大炸弹>\n"
            "（可压任意非炸弹；炸弹之间 AAA 最大）\n"
            "不勾选时 AAA 只是普通三张\n"
            "全局生效，无需重启机器人")
        self.chk_aaa_bomb.setToolTip(_aaa_tip)
        try:
            from config.app_config import get as _cfg_get
            self.chk_aaa_bomb.setChecked(
                bool(_cfg_get("robot.pdk_aaa_bomb", False)))
        except Exception:
            self.chk_aaa_bomb.setChecked(False)
        self.chk_aaa_bomb.toggled.connect(self._on_aaa_bomb_toggled)
        sw_row.addWidget(self.chk_aaa_bomb)

        # ==================================================================
        # 【已移除】「三带二对子接」勾选框（用户 11-19）
        #
        # 原先是「游戏 bug 临时开关」：上家出三带2单时能否用对子接。
        # 用户确认为**正式规则**：
        #     三带2单  只能被 三带2单  接
        #     三带对子 只能被 三带对子 接
        # 两者不可混用 → 开关已无意义，逻辑固定在 pdk_cards.find_play。
        # ------------------------------------------------------------------
        # self.chk_t2_pair = QCheckBox("三带二对子接")
        # self.chk_t2_pair.toggled.connect(self._on_t2_pair_toggled)
        # sw_row.addWidget(self.chk_t2_pair)
        # ==================================================================

        # ================= 统计（仅幺地人，用户 11-17）=================
        # 勾选后逐局记录每台机器人的手牌：
        #   ① 是否可打（卯≥7 且 坨≥33/34）
        #   ② 理论番（幺地人三牌番 + 吐火番，<3 记 -）
        #   ③ 吐火数量（软吐×2 + 硬吐×1）
        # 停止/正常结束时生成网页表格并打开浏览器。
        self.chk_stats = QCheckBox("统计")
        self.chk_stats.setToolTip(
            "幺地人统计（仅长牌项目生效）\n"
            "逐局记录每台机器人的手牌：\n"
            "  · 可打：卯数≥7 且 坨数≥33(闲)/34(庄)\n"
            "  · 番数：理论番（幺地人三牌 + 吐火），<3 记 -\n"
            "  · 吐火：软吐×2 + 硬吐×1\n"
            "停止或正常结束时生成网页表格")
        try:
            from config.app_config import get as _cfg_get
            self.chk_stats.setChecked(
                bool(_cfg_get("robot.stats_enabled", False)))
        except Exception:
            self.chk_stats.setChecked(False)
        self.chk_stats.toggled.connect(self._on_stats_toggled)
        sw_row.addWidget(self.chk_stats)

        # **局数输入框**（勾选「统计」后才显示，用户 11-18）
        #   原来下拉框（20/30/40/50/60），改为只能输数字的输入框，
        #   右侧配一个「局」字标签。
        self.cmb_stats_rounds = QLineEdit()
        self.cmb_stats_rounds.setMinimumHeight(26)
        self.cmb_stats_rounds.setFixedWidth(128)   # 用户 11-18：宽度 ×2（原 64）
        try:
            from PySide6.QtCore import Qt as _Qt2
            self.cmb_stats_rounds.setAlignment(_Qt2.AlignCenter)
        except Exception:
            pass
        self.cmb_stats_rounds.setToolTip(
            "统计局数上限（达到后自动停止记录并生成报表）\n"
            "**0 = 不限制**，只有手动点【停止】才结束并生成报表\n"
            "只能输入非负整数")
        # 只允许输入数字（**不限位数上限**，用户 11-18）
        # QIntValidator 必须给上限 → 改用正则校验器，只限制"必须是纯数字"
        try:
            from PySide6.QtGui import QRegularExpressionValidator as _QREV
            from PySide6.QtCore import QRegularExpression as _QRE
            # 允许空串（输入过程中）、纯数字；**不限位数**
            self.cmb_stats_rounds.setValidator(
                _QREV(_QRE(r"^\d*$")))
        except Exception:
            try:
                from PySide6.QtGui import QIntValidator as _QIV
                self.cmb_stats_rounds.setValidator(_QIV(0, 2147483647))
            except Exception:
                pass
        try:
            from config.app_config import get as _cfg_get
            _raw = _cfg_get("robot.stats_rounds", 0)
            _rounds = max(0, int(_raw if _raw is not None else 0))
        except Exception:
            _rounds = 0
        if _rounds < 0:
            _rounds = 0
        self.cmb_stats_rounds.setText(str(_rounds))
        self.cmb_stats_rounds.editingFinished.connect(
            self._on_stats_rounds_changed)
        self.cmb_stats_rounds.setVisible(bool(self.chk_stats.isChecked()))
        sw_row.addWidget(self.cmb_stats_rounds)
        # 右侧「局」字标签
        self.lbl_stats_unit = QLabel("局")
        self.lbl_stats_unit.setStyleSheet("color:#666;padding-left:2px;")
        self.lbl_stats_unit.setVisible(bool(self.chk_stats.isChecked()))
        sw_row.addWidget(self.lbl_stats_unit)
        # ================================================================

        # **房数选择**（仅綦江麻将显示）：
        #   换三张右侧，2房/3房，默认3房。
        #   2房 = 花色筒条；3房 = 花色条筒万。
        self.cmb_room = QComboBox()
        self.cmb_room.setMinimumHeight(26)
        self.cmb_room.setMinimumWidth(84)
        self.cmb_room.setToolTip(
            "房数（仅綦江麻将）\n"
            "2房：只用筒、条（无万）\n"
            "3房：条、筒、万\n"
            "全局生效，无需重启机器人")
        try:
            from config.app_config import get as _cfg_get
            _room = int(_cfg_get("robot.qijiang_room_count", 3) or 3)
        except Exception:
            _room = 3
        if _room not in (2, 3):
            _room = 3
        self.cmb_room.addItem("2房", 2)
        self.cmb_room.addItem("3房", 3)
        self.cmb_room.setCurrentIndex(0 if _room == 2 else 1)
        self.cmb_room.currentIndexChanged.connect(self._on_room_changed)
        sw_row.addWidget(self.cmb_room)
        # **綦江麻将：鸡牌统计**（用户 12-17）—— 放在「3房」后面
        #   勾选 → 每小局有人胡牌后各机器人上报自己手牌的鸡牌数，
        #   停止后生成网页报表（并标注每局谁胡的）。
        #   局数 0 = 不设上限（直到手动停止）。
        self.chk_qj_stats = QCheckBox("统计")
        self.chk_qj_stats.setToolTip(
            "綦江麻将鸡牌统计（仅綦江项目生效）\n"
            "· 每小局有人胡牌后，各机器人上报自己手牌里的鸡牌数\n"
            "· 停止后生成网页报表，并标注每局是谁胡的\n"
            "· 局数填 0 = 不设上限（直到手动停止）")
        try:
            from config.app_config import get as _cfg_get_qj
            self.chk_qj_stats.setChecked(
                bool(_cfg_get_qj("robot.qj_stats_enabled", False)))
        except Exception:
            self.chk_qj_stats.setChecked(False)
        self.chk_qj_stats.toggled.connect(self._on_qj_stats_toggled)
        sw_row.addWidget(self.chk_qj_stats)

        self.cmb_qj_rounds = QLineEdit()
        self.cmb_qj_rounds.setMinimumHeight(26)
        self.cmb_qj_rounds.setFixedWidth(70)
        try:
            self.cmb_qj_rounds.setAlignment(_Qt2.AlignCenter)
        except Exception:
            pass
        self.cmb_qj_rounds.setToolTip(
            "统计到第 N 小局后自动停止；填 0 = 不设上限")
        try:
            from config.app_config import get as _cfg_get_qr
            self.cmb_qj_rounds.setText(
                str(int(_cfg_get_qr("robot.qj_stats_rounds", 0) or 0)))
        except Exception:
            self.cmb_qj_rounds.setText("0")
        self.cmb_qj_rounds.editingFinished.connect(self._on_qj_rounds_changed)
        sw_row.addWidget(self.cmb_qj_rounds)
        # 启动时按当前项目刷新房数下拉显隐（cmb_room 已就绪，非綦江项目隐藏 2房/3房）
        self._update_room_visibility()
        # 状态说明：让用户清楚当前是否真的生效
        self.lbl_exchange_hint = QLabel("")
        self.lbl_exchange_hint.setStyleSheet("color:#888;font-size:11px;")
        sw_row.addWidget(self.lbl_exchange_hint)
        # **右对齐后**再放决策模式 → 位于**右下角**（用户 01-01）
        sw_row.addStretch(1)
        _lbl_mode = QLabel("决策模式：")
        sw_row.addWidget(_lbl_mode)
        self.cmb_global_mode = QComboBox()
        self.cmb_global_mode.setMinimumHeight(26)
        self.cmb_global_mode.addItem("人工确认", "confirm")
        self.cmb_global_mode.addItem("全自动", "auto")
        _nl_m = chr(10)
        self.cmb_global_mode.setToolTip(
            "全局决策模式（对所有机器人生效）" + _nl_m +
            "人工确认：每次出牌前弹窗确认，可补充决策" + _nl_m +
            "全自动：直接执行")
        try:
            from config.app_config import get as _cfg_get
            _gm = str(_cfg_get("robot.global_mode", "auto") or "auto")
        except Exception:
            _gm = "auto"
        if _gm == "dry":
            _gm = "auto"          # 旧值迁移（dry → 全自动）
        if _gm not in ("confirm", "auto"):
            _gm = "auto"
        self.cmb_global_mode.blockSignals(True)
        self.cmb_global_mode.setCurrentIndex(
            max(0, self.cmb_global_mode.findData(_gm)))
        self.cmb_global_mode.blockSignals(False)
        self.cmb_global_mode.currentIndexChanged.connect(
            self._on_global_mode_changed)
        sw_row.addWidget(self.cmb_global_mode)
        v.addLayout(sw_row)

        # 决策日志已移到右侧每个机器人专属面板；此处不再保留汇总日志框

        # 绑定
        self.btn_add.clicked.connect(self._on_add)
        self.btn_toggle.clicked.connect(self._on_toggle_all)
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_remove.clicked.connect(self._on_remove)
        self.btn_learn_tmpl.clicked.connect(self._on_learn_template)
        # robot_table 选中 → 发出信号让主窗口高亮对应机器人
        self.robot_table.itemSelectionChanged.connect(self._on_select)

        # ------------------------------------------------------------------
    # 操作
    # ------------------------------------------------------------------

    def _on_add(self) -> None:
        project_ids = self.manager.list_project_ids()
        project_names = [self.manager.get_project(pid).name for pid in project_ids]
        dlg = RobotDialog(
            self,
            project_ids,
            project_names,
            emulator_manager=self.manager.emulator_manager,
            manager=self.manager,
            title="新建机器人",
        )
        if dlg.exec_() != RobotDialog.Accepted:
            return
        data = dlg.result_data()
        if not data:
            return
        try:
            # **新机器人跟随全局决策模式**（用户 12-01）：
            # 不再有机器人级 dry-run 选项
            _gmode = self.cmb_global_mode.currentData() or "auto"
            new_robot = self.manager.add_robot(
                name=data["name"],
                project_id=data["project_id"],
                emulator_indexes=data["emulator_indexes"],
                dry_run=False,
                confirm_mode=(_gmode == "confirm"),
            )
            # 合并后新机器人直接进入机器人区（参与问询）
            if new_robot is not None:
                self.manager.move_to_exec(new_robot.id)
        except Exception as e:
            logger.error("新建机器人失败：%s", e)
            self._log_error("新建失败：%s" % e)
        self.refresh()

    # ------------------------------------------------------------------
    # 全局特性开关：换三张
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 全局项目 / 知识库
    # ------------------------------------------------------------------

    def _populate_project_combo(self) -> None:
        """填充全局项目下拉框（默认选中配置里保存的项目）。"""
        if not hasattr(self, "cmb_project"):
            return
        try:
            self.cmb_project.blockSignals(True)
            self.cmb_project.clear()
            for pid in self.manager.list_project_ids():
                p = self.manager.get_project(pid)
                if p is not None:
                    self.cmb_project.addItem(p.name, pid)
            # 取配置里保存的全局项目；没有则用第一个
            cur = ""
            try:
                from config.app_config import get as _cfg_get
                cur = str(_cfg_get("robot.project_id", "") or "")
            except Exception:
                cur = ""
            if not cur:
                cur = self.cmb_project.itemData(0) or ""
            pos = self.cmb_project.findData(cur)
            if pos >= 0:
                self.cmb_project.setCurrentIndex(pos)
            self.cmb_project.blockSignals(False)
        except Exception as e:
            logger.debug("填充项目下拉失败：%s", e)
        # 启动/刷新后立即按当前项目刷新房数下拉显隐（修复：非綦江项目启动时仍显示2/3房）
        try:
            self._update_room_visibility()
        except Exception:
            pass

    def _on_project_combo_changed(self, _idx: int) -> None:
        """全局项目变更：写入配置，并把列表内所有机器人统一切换过去。

        运行中的机器人不允许直接改项目（会打乱正在进行的对局），
        这里给出提示并跳过它们。
        """
        pid = self.cmb_project.currentData() or ""
        if not pid:
            return
        cfg = self.manager.get_project(pid)
        if cfg is None:
            return
        try:
            from config.app_config import set_val as _cfg_set
            _cfg_set("robot.project_id", pid)
        except Exception as e:
            self._log_error("保存全局项目失败：%s" % e)

        skipped = []
        for robot in self.manager.list_robots():
            try:
                if getattr(robot, "project", None) is not None and robot.project.id == pid:
                    continue
                if self._is_running(robot):
                    skipped.append(robot.name)
                    continue
                robot.project = cfg
                # 重建规则对象，让新项目立即生效
                loop = getattr(robot, "_loop", None)
                if loop is not None:
                    try:
                        loop.kb = cfg
                        loop.rules = cfg.build_rules(loop.tiles)
                    except Exception:
                        pass
            except Exception as e:
                logger.debug("切换机器人的项目失败：%s", e)
        try:
            self.manager.save()
        except Exception:
            pass

        if skipped:
            self._log_info("项目已切换为 %s；以下运行中的机器人未切换：%s"
                           % (cfg.name, "、".join(skipped)))
        else:
            self._log_info("项目已切换为 %s（全部机器人已同步）" % cfg.name)
        self.refresh()
        self._refresh_exchange_hint()
        self._update_room_visibility()
        self._update_room_visibility()

    # 綦江麻将项目 id（房数下拉框只在它下面出现）
    _QIJIANG_PROJECT_ID = "qijiang_mahjong"

    def _on_aaa_bomb_toggled(self, checked: bool) -> None:
        """AAA 为炸弹规则变更：写配置，所有机器人生效（无需重启）。"""
        try:
            from config.app_config import set_val as _cfg_set
            _cfg_set("robot.pdk_aaa_bomb", bool(checked))
        except Exception as e:
            try:
                self._log_error("保存 AAA 炸弹规则失败：%s" % e)
            except Exception:
                pass
        # 立即同步到规则引擎（运行中的机器人下一轮即生效）
        try:
            from robot.engine import pdk_cards as _pdk
            _pdk.set_aaa_bomb(bool(checked))
        except Exception:
            pass

    def _on_stats_toggled(self, checked: bool) -> None:
        """「统计」勾选：写配置 + 联动显示局数下拉框（用户 11-17）。"""
        try:
            from config.app_config import set_val as _cfg_set
            _cfg_set("robot.stats_enabled", bool(checked))
        except Exception as e:
            self._log_error("保存统计开关失败：%s" % e)
            return
        # 只有勾选且当前项目是幺地人才显示局数下拉
        try:
            pid = self.cmb_project.currentData() or ""
            _show = bool(checked) and pid == "yaodiren"
            self.cmb_stats_rounds.setVisible(_show)
            if hasattr(self, "lbl_stats_unit"):
                self.lbl_stats_unit.setVisible(_show)
        except Exception:
            pass
        self._log_info("统计已%s" % ("启用" if checked else "关闭"))

    def _on_qj_stats_toggled(self, checked: bool) -> None:
        """綦江「统计」勾选：写配置 + 联动显示局数输入框（用户 12-17）。"""
        try:
            from config.app_config import set_val as _cfg_set
            _cfg_set("robot.qj_stats_enabled", bool(checked))
        except Exception as e:
            self._log_error("保存綦江统计开关失败：%s" % e)
            return
        try:
            pid = self.cmb_project.currentData() or ""
            _show = bool(checked) and pid == "qijiang_mahjong"
            self.cmb_qj_rounds.setVisible(_show)
            # **同时要 setEnabled**（用户 12-17 实测）：`_update_room_visibility`
            # 在勾选前跑过一次，把输入框设成 disabled；勾选后只改了 visible，
            # 结果输入框看得见却**打不进字**。
            self.cmb_qj_rounds.setEnabled(_show)
        except Exception:
            pass
        self._log_info("綦江统计已%s" % ("启用" if checked else "关闭"))

    def _on_qj_rounds_changed(self) -> None:
        """綦江统计局数输入：只收非负整数，0 = 不设上限（用户 12-17）。"""
        try:
            _txt = (self.cmb_qj_rounds.text() or "").strip()
            _n = int(_txt) if _txt else 0
            if _n < 0:
                _n = 0
        except Exception:
            _n = 0
        self.cmb_qj_rounds.setText(str(_n))
        try:
            from config.app_config import set_val as _cfg_set
            _cfg_set("robot.qj_stats_rounds", int(_n))
        except Exception as e:
            self._log_error("保存綦江统计局数失败：%s" % e)
            return
        self._log_info("綦江统计局数 = %s" % ("不限" if _n == 0 else _n))

    def _on_stats_rounds_changed(self, *args) -> None:
        """局数输入变更：写配置（用户 11-18 改为输入框）。"""
        try:
            _txt = str(self.cmb_stats_rounds.text()).strip()
            n = int(_txt) if _txt else 0
        except Exception:
            n = 0
        if n < 0:
            n = 0
        # 回显规范化后的值
        try:
            if str(self.cmb_stats_rounds.text()).strip() != str(n):
                self.cmb_stats_rounds.setText(str(n))
        except Exception:
            pass
        try:
            from config.app_config import set_val as _cfg_set
            _cfg_set("robot.stats_rounds", n)
        except Exception as e:
            self._log_error("保存统计局数失败：%s" % e)
            return
        self._log_info("统计局数已设为 %s" % (
            ("%d 局" % n) if n > 0 else "不限（手动停止才结束）"))

    def _on_t2_pair_toggled(self, checked: bool) -> None:
        """三带二「带2单」是否允许对子接（游戏 bug 临时开关）。"""
        try:
            from config.app_config import set_val as _cfg_set
            _cfg_set("robot.pdk_triple2_2sing_accept_pair", bool(checked))
        except Exception as e:
            try:
                self._log_error("保存三带二接牌规则失败：%s" % e)
            except Exception:
                pass
        try:
            from robot.engine import pdk_cards as _pdk
            _pdk.set_triple2_2sing_accept_pair(bool(checked))
        except Exception:
            pass

    def _update_room_visibility(self) -> None:
        """按当前项目刷新右侧选项的显隐。

        · 房数下拉框：只在「綦江麻将」项目下显示
        · **跑得快项目下右侧选项全部隐藏**（用户 11-12）：
          换三张、房数、说明文字都不适用（扑克玩法没有这些规则）
        """
        try:
            pid = self.cmb_project.currentData() or ""
            is_card = self._is_card_game_project(pid)
            # **綦江麻将鸡牌统计**（用户 12-17）：只有綦江项目才显示；
            # 勾选后才显示局数输入框（0 = 不设上限）。
            _is_qj = (pid == "qijiang_mahjong")
            _chk_qj = getattr(self, "chk_qj_stats", None)
            if _chk_qj is not None:
                _chk_qj.setVisible(_is_qj)
                _chk_qj.setEnabled(_is_qj)
            _inp_qj = getattr(self, "cmb_qj_rounds", None)
            if _inp_qj is not None:
                _show_qj = bool(_is_qj and _chk_qj is not None
                                and _chk_qj.isChecked())
                _inp_qj.setVisible(_show_qj)
                _inp_qj.setEnabled(_show_qj)
            if is_card:
                # 跑得快：麻将专属选项隐藏，但显示「AAA为炸弹」
                for w in ("cmb_room", "lbl_exchange_hint"):
                    obj = getattr(self, w, None)
                    if obj is not None:
                        obj.setVisible(False)
                        obj.setEnabled(False)
                # 跑得快：隐藏统计（幺地人专属）
                for _ws in ("chk_stats", "cmb_stats_rounds"):
                    _os = getattr(self, _ws, None)
                    if _os is not None:
                        _os.setVisible(False)
                        _os.setEnabled(False)
                if hasattr(self, "lbl_stats_unit"):
                    self.lbl_stats_unit.setVisible(False)
                for w2 in ("chk_aaa_bomb",):
                    _w = getattr(self, w2, None)
                    if _w is not None:
                        _w.setVisible(True)
                        _w.setEnabled(True)
                return
            # 非跑得快：隐藏 AAA 勾选框
            for w3 in ("chk_aaa_bomb",):
                _w3 = getattr(self, w3, None)
                if _w3 is not None:
                    _w3.setVisible(False)
                    _w3.setEnabled(False)
            # 非跑得快：恢复换三张与其说明
            for w in ("lbl_exchange_hint",):
                obj = getattr(self, w, None)
                if obj is not None:
                    obj.setVisible(True)
                    obj.setEnabled(True)
            # 房数：仅綦江显示
            vis = (pid == self._QIJIANG_PROJECT_ID)
            self.cmb_room.setVisible(vis)
            self.cmb_room.setEnabled(vis)
            # **统计：仅幺地人显示**（用户 11-17）
            _stats_vis = (pid == "yaodiren")
            for _w in ("chk_stats", "cmb_stats_rounds"):
                _o = getattr(self, _w, None)
                if _o is not None:
                    _o.setEnabled(_stats_vis)
                    if _w == "chk_stats":
                        _o.setVisible(_stats_vis)
                    else:
                        # 局数输入框：既要是幺地人、也要勾选了统计
                        _o.setVisible(
                            _stats_vis and self.chk_stats.isChecked())
                        if hasattr(self, "lbl_stats_unit"):
                            self.lbl_stats_unit.setVisible(
                                _stats_vis and self.chk_stats.isChecked())
        except Exception:
            pass

    def _is_card_game_project(self, pid: str = "") -> bool:
        """该项目是否扑克类（跑得快）—— 用于隐藏麻将专属选项。"""
        try:
            pid = pid or (self.cmb_project.currentData() or "")
            if not pid:
                return False
            cfg = self.manager.get_project(pid)
            if cfg is None:
                return False
            rules = getattr(cfg, "rules", None) or {}
            return bool(rules.get("card_game"))
        except Exception:
            return False

    def _on_room_changed(self, _idx: int) -> None:
        """房数变更：写入全局配置，所有机器人立即生效。"""
        try:
            room = int(self.cmb_room.currentData() or 3)
        except Exception:
            room = 3
        try:
            from config.app_config import set_val as _cfg_set
            _cfg_set("robot.qijiang_room_count", room)
        except Exception as e:
            self._log_error("保存房数失败：%s" % e)
            return
        suits = "筒条" if room == 2 else "条筒万"
        self._log_info("房数已设为 %d 房（花色：%s），对所有机器人立即生效"
                       % (room, suits))

    def _refresh_exchange_hint(self) -> None:
        """提示换三张的**自动识别**状态（用户 11-16 方案 A）。

        勾选框已移除，改为机器人自动判断：界面上出现换三张就直接执行。
        这里只做状态展示，告诉用户当前项目支不支持。
        """
        if not hasattr(self, "lbl_exchange_hint"):
            return
        try:
            pid = ""
            try:
                from config.app_config import get as _cfg_get
                pid = str(_cfg_get("robot.project_id", "") or "")
            except Exception:
                pid = ""
            if not pid and hasattr(self, "cmb_project"):
                pid = self.cmb_project.currentData() or ""

            cfg = self.manager.get_project(pid) if pid else None
            if cfg is None:
                self.lbl_exchange_hint.setText("（自动识别）")
                return

            ok = bool((cfg.strategy or {}).get("exchange_three_available"))
            if not ok:
                ok = any(
                    (r or {}).get("exchange_three_available")
                    for r in (cfg.rules_by_player_count or {}).values())
            if ok:
                self.lbl_exchange_hint.setText("（自动识别：本项目支持）")
            else:
                self.lbl_exchange_hint.setText(
                    "（自动识别：%s 不支持换三张）" % (cfg.name or cfg.id))
        except Exception as e:
            logger.debug("刷新换三张提示失败：%s", e)

    def _on_toggle_all(self) -> None:
        """启动/停止所有机器人（按钮文案随运行状态切换）。"""
        running = [r for r in self.manager.list_robots() if self._is_running(r)]
        if running:
            self._on_stop_all()
        else:
            self._on_start_all()

    def _on_start_all(self) -> None:
        """启动机器人区所有机器人。"""
        # **幺地人统计：启动时初始化记录器**（用户 11-17）
        # 注意必须挂在这里，而不是 manager.start_all() ——
        # UI 的「启动全部」是逐个 _start(robot)，不走 manager.start_all()。
        try:
            fn = getattr(self.manager, "_ydr_stats_begin", None)
            if callable(fn):
                fn()
                rec = getattr(self.manager, "ydr_recorder", None)
                if rec is not None:
                    self._log_info("幺地人统计已启动：%d 台 / %d 局"
                                   % (rec.total_players, rec.max_rounds))
        except Exception as e:
            logger.debug("[幺地人统计] 启动钩子异常：%s", e)
        # **綦江鸡牌统计：启动时初始化记录器**（用户 12-17）
        # 同幺地人：必须挂在这里，UI 的「启动全部」不走 manager.start_all()。
        try:
            fn_qj = getattr(self.manager, "_qj_stats_begin", None)
            if callable(fn_qj):
                fn_qj()
                rec_qj = getattr(self.manager, "qj_recorder", None)
                if rec_qj is not None:
                    self._log_info(
                        "綦江统计已启动：%d 台 / %s"
                        % (len(rec_qj.robot_ids),
                           ("%d 局" % rec_qj.max_rounds)
                           if rec_qj.max_rounds else "不限局数"))
        except Exception as e:
            logger.debug("[綦江统计] 启动钩子异常：%s", e)
        started = 0
        # **先把要参战的机器人移入执行区，再重建轮转队列**（用户 12-21）
        #
        # 原来这里只 `_start(robot)`，**从不 `move_to_exec`**：
        # 配置里 `zone=standby` 但绑定了设备的机器人照样被启动打牌，
        # 却永远留在待命区 → 调度器按 `_exec` 判"全体"只算 1 台 →
        #   · 换三张计数：一台点完就"全部机器人完成"，另一台还没点
        #   · 闲家集合：`_exec` 里没有闲家 → 报听检查永不放行
        #   · 身份收齐：只等 1 台 → "等庄家身份超时 15s"
        #   · 轮转队列：`_turn_queue` 只有 1 台
        # 实测日志：
        #   [机器人1][庄家] 兜底：界面有「继续游戏」按钮 → 点击   ← 机器人1 没点换三张
        #   [机器人2][庄对] 换三张：已点确定；全部机器人完成      ← 却认为全员完成
        #   [机器人1/2] [门控1] 卡在报听检查过渡态（pending=True）
        try:
            for robot in self.manager.list_robots():
                if bool(getattr(robot, "is_checker_only", False)):
                    continue
                if not self._robot_participates(robot):
                    continue
                if robot.id in (getattr(self.manager, "_exec", None) or []):
                    continue
                if self.manager.move_to_exec(robot.id):
                    self._log_info("%s 有绑定设备 → 移入执行区"
                                   "（否则调度器按执行区判\"全体\"会漏算）"
                                   % robot.name)
        except Exception as e:
            logger.debug("[执行区] 启动前移入失败：%s", e)
        # **静默看门狗**（用户 12-23）：某台 45 秒无 step 就打印线程栈，
        #   用于定位"完全静默零日志"的卡点。
        try:
            _wd = getattr(self.manager, "start_silent_watchdog", None)
            if callable(_wd):
                _wd()
        except Exception as e:
            logger.debug("[静默看门狗] 启动失败：%s", e)
        # 启动时重置轮转队列：所有机器人从队首开始依次问询
        self.manager.reset_turn_queue()
        for robot in self.manager.list_robots():
            # **未绑定设备 → 不参与对局**（用户 12-01）：
            #   移出执行区——否则调度器按 `_exec` 判"全体"永远凑不齐
            #   （3 台绑定 + 1 台未绑定 → 「全部已准备/已同意」卡住
            #     → 胡牌后不进重开局流程）
            # **调查员**（用户 12-01）：不参与对局，但要启动（做汇总）
            if bool(getattr(robot, "is_checker_only", False)):
                if not self._is_running(robot):
                    try:
                        self._start(robot)
                        started += 1
                    except Exception as e:
                        logger.error("启动调查员 %s 失败：%s",
                                     robot.name, e)
                continue
            if not self._robot_participates(robot):
                try:
                    if robot.id in (getattr(self.manager, "_exec", None) or []):
                        self.manager.move_to_standby(robot.id)
                        self._log_info("%s 未绑定设备，已移出执行区"
                                       "（不参与对局）" % robot.name)
                except Exception:
                    pass
                continue
            if not self._is_running(robot):
                try:
                    self._start(robot)
                    started += 1
                except Exception as e:
                    logger.error("启动 %s 失败：%s", robot.name, e)
        # **启动瞬间就锁定问询目标**（用户 12-24）：
        #   4 台 RobotLoop 线程几乎同时开始跑，`_notify_target` 此刻为空 →
        #   定向门控不拦任何人 → **4 台一起问询**（实测 13:32:42 机器人2/3
        #   同时 step 开始，交棒互相打架）。所以在**启动任何一台之前**
        #   就把目标定成初始顺序的队首（庄家），之后只有它能被问询。
        try:
            _ord0 = list(getattr(self.manager, "_default_play_order", None) or [])
            if not _ord0:
                _ord0 = list(getattr(self.manager, "_exec", None) or [])
            _hu0 = set(getattr(self.manager, "_hu_done_ids", None) or set())
            _ord0 = [r for r in _ord0 if r not in _hu0]
            if _ord0:
                self.manager.notify_check(_ord0[0])
        except Exception as e:
            logger.debug("[启动] 预设问询目标失败：%s", e)
        # **启动时若已在 playing 阶段 → 按初始问询顺序通知庄家**（用户 12-24）：
        #   「在启动时，如果是 playing 阶段，按初始问询顺序问询」
        #   刚启动时 `_notify_target` 为空、各台谁都不会主动问询 →
        #   必须定向通知初始顺序的队首（庄家），后续由上一家通知下家。
        try:
            _start_order = list(getattr(self.manager, "_default_play_order", None) or [])
            if not _start_order:
                _start_order = list(getattr(self.manager, "_exec", None) or [])
            # 剔除已胡牌玩家
            _hu = set(getattr(self.manager, "_hu_done_ids", None) or set())
            _start_order = [r for r in _start_order if r not in _hu]
            # 用已启动的第一台设备探测当前界面
            _probe = None
            for _r in list(self.manager.list_robots()):
                if _r.id in _start_order:
                    _lp = getattr(_r, "_loop", None)
                    if _lp is not None and getattr(_lp, "poco_game", None) is not None:
                        _probe = _lp.poco_game
                        break
            _in_play = bool(_probe and _probe.detect_screen() == "playing")
            if _in_play and _start_order:
                _first = _start_order[0]
                # 目标已在**启动前**设成队首，这里只需保证它仍是队首
                self.manager.notify_check(_first)
                self._log_info("启动时已在牌局中 → 按初始顺序由 %s 开始问询" % _first)
        except Exception as e:
            logger.debug("[启动] playing 初始问询失败：%s", e)

        if started:
            self._log_info("启动机器人区 %d 个机器人" % started)
        QTimer.singleShot(300, self.refresh)

    def _on_stop_all(self) -> None:
        """停止机器人区所有机器人。

        **幺地人 + 统计开启时走优雅停止**（用户 11-19）：
          先打完当前局再停（最长 30 秒），避免记录不完整。
        """
        # ---- 判断是否走优雅停止 ----
        if self._should_graceful_stop():
            self._start_graceful_stop()
            return

        _running = [r for r in self.manager.list_robots()
                    if self._is_running(r)]
        if not _running:
            QTimer.singleShot(300, self.refresh)
            return

        # **后台线程停止，UI 不阻塞**（用户 01-01 修复：
        # 原来在主线程 `loop.wait(8000)` × N 台 → 窗口假死几十秒）
        # **停止时清掉定向问询目标**（用户 12-24）：否则残留的
        #   `_notify_target` 会让下次启动后只有那 1 台能问询。
        try:
            self.manager.clear_notify_target()
        except Exception as e:
            logger.debug("[停止] 清问询目标失败：%s", e)

        self._log_info("正在停止 %d 个机器人…" % len(_running))

        def _done():
            # 停止时生成报表（幺地人 / 綦江鸡牌，均幂等）
            self._end_stats()
            self._log_info("已停止 %d 个机器人" % len(_running))
            # 线程已确认退出（_poll_stop_done 保证）→ 刷新按钮/状态列
            self.refresh()

        self._stop_async(_running, on_done=_done)

    def _should_graceful_stop(self) -> bool:
        """是否应走优雅停止。

        **已按用户 12-18 要求取消优雅停止**：点【停止】/统计达标都要求
        **立即停止**，不再"打完当前局再停"（该机制多次导致点停止没反应）。
        保留函数与代码路径，直接返回 False，需要恢复时改这里即可。
        """
        return False
        try:
            from config.app_config import get as _cfg_get
            # **綦江也要走幺地人那套优雅停止**（用户 12-18）：
            # 统计达标 → 先打完当前小局再停（最长 30 秒），到点强制停，
            # 停止收尾里统一生成统计报表。
            _pid = str(_cfg_get("robot.project_id", "") or "")
            if _pid == "yaodiren":
                if not bool(_cfg_get("robot.stats_enabled", False)):
                    return False
                if getattr(self.manager, "ydr_recorder", None) is None:
                    return False
            elif _pid == "qijiang_mahjong":
                if not bool(_cfg_get("robot.qj_stats_enabled", False)):
                    return False
                if getattr(self.manager, "qj_recorder", None) is None:
                    return False
            else:
                return False
            return any(self._is_running(r) for r in self.manager.list_robots())
        except Exception:
            return False

    def _start_graceful_stop(self) -> None:
        """启动优雅停止：打完当前局再停，最长 30 秒。"""
        _GRACE_SEC = 30.0
        # **先收掉上一轮定时器**（用户 12-17）：连续点几次【停止】会创建多个
        # QTimer，而 `_finish_graceful_stop()` 只停得掉 `self._graceful_timer`
        # 指向的那一个 → 旧定时器永远在跑 → 每秒刷一条
        # 「幺地人统计：停止完成（全部机器人已停止）」直到关程序
        # （实测 19:27:23 起连刷十几条不停）。
        try:
            _old = getattr(self, "_graceful_timer", None)
            if _old is not None:
                _old.stop()
                self._graceful_timer = None
        except Exception:
            pass
        self._graceful_done = False
        self._log_info("统计：打完当前局后停止（最长等 %.0f 秒）" % _GRACE_SEC)
        # **硬超时兜底**（用户 12-18 反馈"手动停止也失效"）：
        # 轮询定时器万一失效（或被 _finish_graceful_stop 提前置空），
        # 到点就没有任何东西去停 → 表现为"点停止没反应"。
        # 这里额外挂一个单次定时器，32 秒后无论如何强制停止。
        try:
            QTimer.singleShot(32000, self._force_stop_now)
        except Exception as _e_fs:
            logger.debug("[优雅停止] 硬超时挂载失败：%s", _e_fs)
        n = 0
        for robot in self.manager.list_robots():
            if not self._is_running(robot):
                continue
            loop = getattr(robot, "_loop", None)
            fn = getattr(loop, "request_graceful_stop", None) if loop else None
            if callable(fn):
                try:
                    fn(_GRACE_SEC)
                    n += 1
                except Exception as e:
                    logger.error("请求 %s 优雅停止失败：%s", robot.name, e)
                    try:
                        self._stop(robot)      # 退回立即停止
                    except Exception:
                        pass
            else:
                try:
                    self._stop(robot)
                except Exception:
                    pass
        if n == 0:
            # 没有可优雅停止的 → 直接收尾
            self._finish_graceful_stop("无运行中机器人")
            return
        self._log_info("%d 个机器人将在当前局结束后停止" % n)

        # 起定时器轮询（每秒一次，最多 30 秒）
        import time as _t
        self._graceful_deadline = _t.time() + _GRACE_SEC
        try:
            self._graceful_timer = QTimer(self)
            self._graceful_timer.setInterval(1000)
            self._graceful_timer.timeout.connect(self._poll_graceful_stop)
            self._graceful_timer.start()
        except Exception as e:
            logger.warning("优雅停止定时器创建失败：%s", e)
            self._finish_graceful_stop("定时器失败")

    def _poll_graceful_stop(self) -> None:
        """轮询优雅停止状态。"""
        import time as _t
        # **只让"当前"这个定时器继续跑**（用户 12-17）：本方法由 QTimer 的
        # timeout 触发，用 `sender()` 停掉**触发它的那一个**，这样即使历史上
        # 残留过多个定时器，也不会留下永远刷屏的僵尸定时器。
        try:
            _snd = self.sender()
            if _snd is not None and _snd is not getattr(
                    self, "_graceful_timer", None):
                _snd.stop()
        except Exception:
            pass
        try:
            running = [r for r in self.manager.list_robots()
                       if self._is_running(r)]
            if not running:
                self._finish_graceful_stop("全部机器人已停止")
                return
            if _t.time() >= getattr(self, "_graceful_deadline", 0):
                self._log_info("优雅停止超时，强制停止剩余 %d 个机器人"
                               % len(running))
                for r in running:
                    try:
                        self._stop(r)
                    except Exception:
                        pass
                self._finish_graceful_stop("等待超时")
        except Exception as e:
            logger.debug("[幺地人统计] 优雅停止轮询异常：%s", e)
            self._finish_graceful_stop("轮询异常")

    def _end_stats(self) -> None:
        """停止时收尾所有统计报表（幺地人 / 綦江鸡牌）。"""
        for _name in ("_ydr_stats_end", "_qj_stats_end"):
            try:
                fn = getattr(self.manager, _name, None)
                if callable(fn):
                    fn()
            except Exception as e:
                logger.debug("[统计] %s 异常：%s", _name, e)

    def _force_stop_now(self) -> None:
        """优雅停止硬超时兜底：无条件把还在跑的机器人停掉（用户 12-18）。"""
        try:
            running = [r for r in self.manager.list_robots()
                       if self._is_running(r)]
            if running:
                self._log_info(
                    "优雅停止硬超时（32s）→ 强制停止 %d 个机器人"
                    % len(running))
                self._stop_async(running, on_done=self._end_stats)
            else:
                self._end_stats()
        except Exception as e:
            logger.debug("[优雅停止] 硬超时兜底异常：%s", e)

    def _finish_graceful_stop(self, reason: str = "") -> None:
        """结束优雅停止：停定时器 + 生成报表。"""
        try:
            tm = getattr(self, "_graceful_timer", None)
            if tm is not None:
                tm.stop()
                self._graceful_timer = None
        except Exception:
            pass
        # **只收尾一次**（用户 12-17）：多个定时器同时触发时，
        # 原来会每秒重复打一条「停止完成」+ 重复跑报表钩子。
        if getattr(self, "_graceful_done", False):
            return
        self._graceful_done = True
        if reason:
            self._log_info("幺地人统计：停止完成（%s）" % reason)
        # 生成报表（幂等，只出一次）
        self._end_stats()
        QTimer.singleShot(300, self.refresh)

    def _on_remove(self) -> None:
        """删除机器人区选中的机器人。"""
        rid = self._selected_id(self.robot_table)
        if not rid:
            return
        robot = self.manager.get_robot(rid)
        if robot is not None and self._is_running(robot):
            self._stop(robot)
        self.manager.remove_robot(rid)
        self.refresh()

    def _on_test_recognition(self) -> None:
        """测试识别：先选识别类型，再截图识别，弹窗展示识别到的模版。"""
        from PySide6.QtWidgets import (QDialog, QFormLayout, QComboBox,
                                       QDialogButtonBox, QMessageBox, QApplication)
        import os

        em = self.manager.emulator_manager
        ss = self.manager.screenshot_service

        if em is None or ss is None:
            self._log_error("未配置模拟器/截图管理器")
            return

        # ---------- 1) 选择识别类型 ----------
        dlg = QDialog(self)
        dlg.setWindowTitle("测试识别")
        dlg.setMinimumWidth(360)
        form = QFormLayout(dlg)

        cmb = QComboBox()
        # 值 -> 说明
        cmb.addItem("手牌区", "hand")
        cmb.addItem("操作区", "action")
        cmb.addItem("按钮区", "button")
        form.addRow("识别类型:", cmb)

        # 模拟器选择（列出全部已连接模拟器）
        cmb_emu = QComboBox()
        connected = []
        try:
            for idx in sorted(em.instances.keys()):
                inst = em.instances.get(idx)
                if inst is None or not getattr(inst, "connected", False):
                    continue
                s = getattr(inst, "serial", None)
                if not s:
                    continue
                is_phone = bool(getattr(inst, "is_phone", False))
                name = getattr(inst, "name", None) or (
                    ("真机 %s" % s[-6:]) if is_phone else ("模拟器%s" % idx))
                connected.append((idx, s, name))
                if is_phone:
                    cmb_emu.addItem("[真机] %s" % name, s)
                else:
                    cmb_emu.addItem("[%s] %s" % (idx, name), s)
        except Exception as ex:
            self._log_error("读取模拟器列表失败：%s" % ex)

        if not connected:
            self._log_error("没有已连接的模拟器")
            return
        form.addRow("模拟器:", cmb_emu)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Ok).setText("确定")
        btns.button(QDialogButtonBox.Cancel).setText("取消")
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        form.addRow(btns)

        if dlg.exec() != QDialog.Accepted:
            return
        kind = cmb.currentData() or "hand"
        serial = cmb_emu.currentData()
        if not serial:
            self._log_error("未选择模拟器")
            return

        # ---------- 2) 截图 ----------
        self._log_info("正在从模拟器 %s 截图..." % serial)
        QApplication.processEvents()
        try:
            screenshot_path = ss.take_screenshot(serial)
        except Exception as ex:
            self._log_error("截图异常: %s" % ex)
            return
        if not screenshot_path:
            self._log_error("截图失败")
            return
        self._log_info("截图成功: %s" % os.path.basename(screenshot_path))

        # ---------- 3) 按类型识别 ----------
        lines = []
        pixmap = None
        try:
            from robot.recognizer import MahjongRecognizer
            from core.cv_matcher import CVMatcher
            from robot.region_store import RegionStore

            cv = CVMatcher(1920, 1080, threshold=0.5)
            rec = MahjongRecognizer(cv, threshold=0.5)
            store = RegionStore()

            if kind == "hand":
                pixmap, lines = self._test_recog_hand(rec, store, screenshot_path)
            elif kind == "action":
                pixmap, lines = self._test_recog_action(rec, store, screenshot_path)
            else:
                pixmap, lines = self._test_recog_button(rec, store, screenshot_path)
        except Exception as ex:
            import traceback
            self._log_error("识别异常: %s" % ex)
            traceback.print_exc()
            lines = ["识别异常: %s" % ex]

        for ln in lines:
            self._log_info(ln)

        # ---------- 4) 弹窗展示结果 ----------
        title = {"hand": "手牌识别结果",
                 "action": "操作区识别结果",
                 "button": "按钮识别结果"}.get(kind, "识别结果")
        self._show_recog_result(title, lines, pixmap)

    def _show_recog_result(self, title, lines, pixmap=None):
        """展示识别结果弹窗；有图片时图片在上、文字在下。"""
        from PySide6.QtWidgets import (QDialog, QVBoxLayout, QLabel,
                                       QDialogButtonBox, QScrollArea)
        from PySide6.QtCore import Qt

        if pixmap is None and not lines:
            QMessageBox.information(self, title, "（未识别到任何内容）")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        lay = QVBoxLayout(dlg)
        lay.setSpacing(8)

        if pixmap is not None and not pixmap.isNull():
            img_lbl = QLabel()
            # 太宽时等比缩小到 900px 以内
            if pixmap.width() > 900:
                pixmap = pixmap.scaledToWidth(900, Qt.SmoothTransformation)
            img_lbl.setPixmap(pixmap)
            img_lbl.setAlignment(Qt.AlignCenter)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(img_lbl)
            scroll.setMinimumHeight(min(320, pixmap.height() + 20))
            lay.addWidget(scroll, 1)

        if lines:
            txt = QLabel(chr(10).join(lines))
            txt.setWordWrap(True)
            txt.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addWidget(txt)

        btns = QDialogButtonBox(QDialogButtonBox.Ok)
        btns.button(QDialogButtonBox.Ok).setText("确定")
        btns.accepted.connect(dlg.accept)
        lay.addWidget(btns)
        dlg.exec()

    def _test_recog_hand(self, rec, store, shot):
        """手牌识别：从所有手牌区中挑出识别最可信的一组，以图片形式展示。

        多个手牌区（0/1/2/3/4 副露）中，当前牌局只会命中其中一个。
        这里按「识别到的张数是否等于该区域声明的期望张数」+ 平均置信度
        打分，取最优的一组展示，而不是把所有组都列出来。
        """
        import cv2
        import re as _re
        import numpy as np
        from PySide6.QtGui import QPixmap, QImage
        from PySide6.QtCore import Qt

        regions = store.find_by_purpose("hand") or []
        if not regions:
            return None, ["未配置手牌识别区域"]

        img = cv2.imread(shot)
        if img is None:
            return None, ["无法读取截图"]

        best = None      # (score, region, tiles, snap)
        for r in regions:
            key = r.get("key")
            desc = (r.get("desc") or r.get("display_name") or key).strip()
            rect = r.get("rect")
            if not rect:
                continue
            # 该区域声明的期望张数（描述里如「1副露，11张手牌识别区」）
            m = _re.search(r"(\d+)\s*张", desc) or _re.search(r"(\d+)\s*手牌", desc)
            expect = int(m.group(1)) if m else None
            try:
                tiles = rec._find_tiles_in_roi(img, rec._parse_roi(rect, img.shape[1], img.shape[0]))
            except Exception:
                tiles = []
            if not tiles:
                continue
            confs = [float(t.get("conf", 0)) for t in tiles]
            avg = sum(confs) / len(confs) if confs else 0.0
            # 张数与期望一致时加权，明显不符的降权
            score = avg
            if expect:
                score += 1.0 if len(tiles) == expect else -0.5
            if best is None or score > best[0]:
                best = (score, r, tiles, expect, desc)

        if best is None:
            return None, ["所有手牌区均未识别到牌面"]

        _score, region, tiles, expect, desc = best
        # 用 box 坐标从截图裁出每张牌，拼成一张横向长图
        patches = []
        for t in tiles:
            box = t.get("box")
            if not box or len(box) < 4:
                continue
            bx1, by1, bx2, by2 = [int(v) for v in box[:4]]
            bx1 = max(0, bx1); by1 = max(0, by1)
            bx2 = min(img.shape[1], bx2); by2 = min(img.shape[0], by2)
            if bx2 <= bx1 or by2 <= by1:
                continue
            patch = img[by1:by2, bx1:bx2]
            if patch.size:
                patches.append(patch.copy())
        canvas = None
        if patches:
            h = max(p.shape[0] for p in patches)
            scaled = []
            for p in patches:
                if p.shape[0] != h:
                    w2 = max(1, int(p.shape[1] * h / float(p.shape[0])))
                    p = cv2.resize(p, (w2, h), interpolation=cv2.INTER_AREA)
                scaled.append(p)
            gap = 6
            total_w = sum(p.shape[1] for p in scaled) + gap * (len(scaled) - 1)
            canvas = np.full((h, total_w, 3), 245, dtype=np.uint8)
            x = 0
            for p in scaled:
                canvas[:, x:x + p.shape[1]] = p
                x += p.shape[1] + gap

        names = [self._kind_to_name(t.get("kind")) for t in tiles]
        lines = [
            "手牌区：%s" % desc,
            "识别到 %d 张%s" % (len(tiles),
                              ("（期望 %d 张）" % expect) if expect else ""),
            "",
            " ".join(names),
        ]
        pixmap = None
        if canvas is not None:
            rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)
            h2, w2 = rgb.shape[:2]
            qimg = QImage(rgb.data, w2, h2, w2 * 3, QImage.Format_RGB888).copy()
            pixmap = QPixmap.fromImage(qimg)
        return pixmap, lines

    def _test_recog_action(self, rec, store, shot):
        """操作区识别：在操作区内匹配按钮模版，命中项以图片展示。

        Returns: (pixmap, lines)
        """
        rect = store.get_rect("caozuoqu")
        if not rect:
            return None, ["未配置操作区（caozuoqu）"]
        hits = self._match_buttons_in_region(rec, shot, rect)
        lines = ["操作区（caozuoqu）"]
        if not hits:
            lines.append("  未识别到任何按钮模版")
            return None, lines
        for i, (name, conf, x, y, _b) in enumerate(hits):
            lines.append("  #%d %-10s conf=%.2f  at (%d,%d)" % (i + 1, name, conf, x, y))
        pixmap = self._compose_hits_image(shot, hits)
        return pixmap, lines

    def _test_recog_button(self, rec, store, shot):
        """按钮识别：逐个「其他模版」按自身绑定的识别区域匹配，命中项以图片展示。

        不用「按区域遍历所有模版」的方式：区域之间会重叠
        （如 zhunbeiquyu 与 turn_prompt 相邻），会把别处的按钮误判进来。
        正确做法是每个模版只在自己配置的区域里找。

        Returns: (pixmap, lines)
        """
        lines = []
        try:
            meta = rec.other_templates() or {}
        except Exception:
            meta = {}
        if not meta:
            return None, ["未配置任何「其他模版」"]

        # 排除操作区类模版（归「操作区」识别），其余都算按钮类
        skip_regions = {"caozuoqu"}
        rows = []
        for fn, info in meta.items():
            # other_templates() 的 key 本身不含 .png 后缀（如 "jiesuan"），
            # 若再执行 fn[:-4] 会截成 "jie"，导致模版全部匹配失败
            name = fn[:-4] if fn.endswith(".png") else fn
            region_key = info.get("region") or ""
            if region_key in skip_regions:
                continue
            disp = info.get("name") or name
            try:
                m = rec.match_other_template(shot, name, threshold=0.7)
            except Exception:
                m = None
            rows.append((disp, name, region_key, m))

        if not rows:
            return None, ["未配置按钮类模版"]

        hits = []
        for disp, name, region_key, m in rows:
            if m:
                lines.append("#%d 【%s】命中  conf=%.2f  at (%d,%d)  区域=%s"
                             % (len(hits) + 1, disp, float(m.get("conf", 0)),
                                int(m.get("x", 0)), int(m.get("y", 0)),
                                region_key or "-"))
                hits.append((disp, float(m.get("conf", 0)),
                             int(m.get("x", 0)), int(m.get("y", 0)),
                             self._box_from_match(m)))
            else:
                lines.append("【%s】未命中  区域=%s" % (disp, region_key or "-"))

        pixmap = self._compose_hits_image(shot, hits) if hits else None
        return pixmap, lines

    def _box_from_match(self, m):
        """由 match 结果（中心点 + w/h）算出截图坐标 box。"""
        try:
            x = int(m.get("x", 0)); y = int(m.get("y", 0))
            w = int(m.get("w", 0)); h = int(m.get("h", 0))
            if w <= 0 or h <= 0:
                return None
            return (x - w // 2, y - h // 2, x + w // 2, y + h // 2)
        except Exception:
            return None

    def _compose_hits_image(self, shot, hits, gap=8, label_h=24):
        """把命中项的截图区域横向拼成一张图，每个下面标注「名称 conf」。

        用 Qt 的 QPainter 绘制文字：cv2.putText 只支持 ASCII，画不出中文名。
        """
        import cv2
        import numpy as np
        from PySide6.QtGui import QPixmap, QImage

        if not hits:
            return None
        img = cv2.imread(shot)
        if img is None:
            return None
        H, W = img.shape[:2]

        patches = []
        for name, conf, _x, _y, box in hits:
            if not box:
                continue
            x1, y1, x2, y2 = [int(v) for v in box[:4]]
            x1 = max(0, x1); y1 = max(0, y1)
            x2 = min(W, x2); y2 = min(H, y2)
            if x2 <= x1 or y2 <= y1:
                continue
            patch = img[y1:y2, x1:x2].copy()
            if patch.size:
                patches.append((name, float(conf), patch))
        if not patches:
            return None

        # 统一高度（取最大者，其余等比缩放）
        target_h = max(p.shape[0] for _n, _c, p in patches)
        scaled = []
        for name, conf, p in patches:
            if p.shape[0] != target_h:
                w2 = max(1, int(p.shape[1] * target_h / float(p.shape[0])))
                p = cv2.resize(p, (w2, target_h), interpolation=cv2.INTER_AREA)
            scaled.append((name, conf, p))

        total_w = sum(p.shape[1] for _n, _c, p in scaled) + gap * (len(scaled) - 1)
        canvas_h = target_h + label_h
        canvas = np.full((canvas_h, total_w, 3), 250, dtype=np.uint8)

        x = 0
        spans = []
        for name, conf, p in scaled:
            canvas[0:target_h, x:x + p.shape[1]] = p
            spans.append((x, p.shape[1], name, conf))
            x += p.shape[1] + gap

        rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)
        h2, w2 = rgb.shape[:2]
        qimg = QImage(rgb.data, w2, h2, w2 * 3, QImage.Format_RGB888).copy()
        pm = QPixmap.fromImage(qimg)

        # 不在图上绘制任何文字：部分打包环境的 PySide6 缺少字体目录，
        # 离屏/无字体时任何文字都会渲染成方块。序号与置信度放在
        # 弹窗下方的文字说明里，图片只负责展示实际匹配到的画面区域。
        return pm

    def _match_buttons_in_region(self, rec, shot, rect, threshold=0.7):
        """在指定区域内匹配所有「其他模版」按钮。

        Returns: [(名称, conf, x, y, box), ...]，box 为截图坐标 (x1,y1,x2,y2)
        """
        hits = []
        try:
            meta = rec.other_templates() or {}
        except Exception:
            meta = {}
        for fn in meta.keys():
            name = fn[:-4] if fn.endswith(".png") else fn
            try:
                m = rec.match_other_template(shot, name, region_rect=rect,
                                             threshold=threshold)
            except Exception:
                m = None
            if m:
                disp = (meta.get(fn) or {}).get("name") or name
                hits.append((disp, float(m.get("conf", 0)),
                             int(m.get("x", 0)), int(m.get("y", 0)),
                             self._box_from_match(m)))
        hits.sort(key=lambda t: -t[1])
        return hits

    def _kind_to_name(self, kind):
        """牌 kind -> 中文名（如 1万/3筒/5条）。

        必须复用 decision_library.kind_name：花色编码是 0=万 1=条 2=筒，
        自己另写映射极易把「条」和「筒」搞反（实测出现过 1筒 显示成 1条）。
        """
        try:
            from robot.decision_library import kind_name
            s = kind_name(int(kind))
            # kind_name 返回「万1 / 条9 / 筒5」这种花色在前，
            # 显示习惯是数字在前（1万 / 9条 / 5筒），这里转换一下
            if len(s) == 2 and s[0] in "万条筒" and s[1].isdigit():
                return s[1] + s[0]
            return s
        except Exception:
            return str(kind)

    def _on_learn_template(self) -> None:
        """从截图学习模板：提取牌面并标注。"""
        from robot.template_labeler import open_template_labeler
        from PySide6.QtWidgets import QApplication, QDialog, QFormLayout, QComboBox, QDialogButtonBox, QMessageBox
        import os

        em = self.manager.emulator_manager
        ss = self.manager.screenshot_service

        if em is None or ss is None:
            self._log_error("未配置模拟器/截图管理器")
            return

        # 自动使用第一个已连接的模拟器，无需弹窗选择
        # 同时收集全部已连接模拟器，供提取模版右上角下拉框切换使用
        first_serial = None
        emu_list = []
        try:
            for idx in sorted(em.instances.keys()):
                inst = em.instances.get(idx)
                if inst is None or not getattr(inst, "connected", False):
                    continue
                serial = getattr(inst, "serial", None)
                if not serial:
                    continue
                is_phone = bool(getattr(inst, "is_phone", False))
                name = getattr(inst, "name", None) or (
                    ("真机 %s" % serial[-6:]) if is_phone else ("模拟器%s" % idx))
                emu_list.append((idx, serial, name))
                if first_serial is None:
                    first_serial = serial
        except Exception as ex:
            self._log_error("读取模拟器列表失败：%s" % ex)

        if first_serial is None:
            self._log_error("没有已连接的模拟器")
            return
        
        self._log_info("正在从模拟器 %s 截图..." % first_serial)
        QApplication.processEvents()

        try:
            screenshot_path = ss.take_screenshot(first_serial)
            if not screenshot_path:
                self._log_error("截图失败")
                return
            self._log_info("截图成功，开始标注模板...")
            QApplication.processEvents()

            # 打开标注对话框
            template_dir = os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "templates", "mahjong", "pai_zhang"
            )
            open_template_labeler(screenshot_path, template_dir, self,
                                  screenshot_service=ss, serial=first_serial,
                                  emulator_instances=emu_list)

            # 重新加载所有 RobotLoop 的识别器模板
            for robot in self.manager.list_robots():
                loop = getattr(robot, "_loop", None)
                if loop and hasattr(loop, 'recognizer') and loop.recognizer:
                    loop.recognizer._load_templates()
                    self._log_info("模板已更新: %d 张" % len(loop.recognizer._templates))
                    break

        except Exception as e:
            import traceback
            self._log_error("模板学习异常: %s" % e)
            traceback.print_exc()

    def _on_select(self) -> None:
        rid = self._selected_id(self.robot_table)
        robot = self.manager.get_robot(rid) if rid else None
        if robot:
            self.robot_selected.emit(robot)

    # ------------------------------------------------------------------
    # 单个机器人的启动/停止
    # ------------------------------------------------------------------

    def _is_running(self, robot) -> bool:
        """机器人是否在运行。

        修复：原来只看 QThread.isRunning()，stop() 之后线程还在
        跑完当前 step 才退出，这段时间内 isRunning() 仍为 True，
        导致状态列卡在"执行中"、按钮也显示"停止"。
        现在同时检查 _stop_requested：一旦 stop() 被调用就认为已停止。
        """
        loop = getattr(robot, "_loop", None)
        if loop is None:
            return False
        if hasattr(loop, "isRunning") and not loop.isRunning():
            return False
        # **注意**：不能只看 _stop_requested 就判定"已停止"。
        # stop() 只是置标记，线程还在 sleep/step 里跑着；若此时 UI 认为
        # 已停止并允许"启动"，就会造出两个并行 RobotLoop 共用同一份
        # Qt 对象 → qFatal（0xc0000409）。
        # 现在 stop 会同步 wait，所以这里的 isRunning() 是准的；
        # 仍保留 _stop_requested 判断，用于状态列显示（线程在退出中）。
        return True

    def _status_text(self, robot) -> str:
        """执行区「状态」列文本：执行中 / 空闲中 / 已暂停。"""
        loop = getattr(robot, "_loop", None)
        if loop is None or not (hasattr(loop, "isRunning") and loop.isRunning()):
            return "空闲中"
        # 线程在跑，但可能被暂停/停止中
        try:
            if getattr(loop, "is_paused", lambda: False)():
                return "已暂停"
        except Exception:
            pass
        try:
            if getattr(loop, "_stopped", False):
                return "停止中"
        except Exception:
            pass
        return "执行中"

    def _status_style(self, text: str) -> str:
        """状态列的配色：执行中绿色、空闲灰、暂停橙。"""
        color = {"执行中": "#0a8a5a", "已暂停": "#b8860b",
                 "停止中": "#b8860b"}.get(text, "#777")
        return "color: %s; background: transparent; padding-left: 4px;" % color

    def _start(self, robot) -> None:
        # **调查员**（用户 12-01）：不绑定设备，但**要能启动**——
        # 它需要运行起来汇总各机器人上报的界面判定。
        _is_checker = bool(getattr(robot, "is_checker_only", False))
        if not _is_checker and not self._robot_participates(robot):
            # 未绑定有效模拟器 → 不参与对局（跳过不启动）
            self._log_error("%s 未绑定有效模拟器（索引 %s），不参与对局"
                            % (robot.name, self._robot_emulator_index(robot)))
            self.log_line.emit(
                robot.id, "ERROR",
                "未绑定有效模拟器（索引 %s），不参与对局"
                % (self._robot_emulator_index(robot),))
            self.refresh()
            return
        loop = getattr(robot, "_loop", None)
        # 如果已在运行（且未请求停止），不要重复启动
        if loop is not None and hasattr(loop, "isRunning") and loop.isRunning() \
                and not getattr(loop, "_stop_requested", False):
            return
        # **关键**：旧线程还没真正退出时绝不能新建线程。
        # 两个 RobotLoop 会共用同一个 Robot 对象 / 同一个 scrcpy 连接 /
        # 同一批 Qt 信号，旧线程退出时销毁对象、新线程正在用 →
        # Qt 直接 qFatal，表现为 Qt6Core.dll 0xc0000409 静默崩溃
        # （实测 09:42:20.750 旧线程结束、09:42:20.969 新线程启动，只隔 219ms）。
        self._wait_loop_stopped(robot, loop)
        # QThread 结束后无法再次 start()，必须创建新实例。
        # 以前只在 loop is None 时创建，导致"停止后重新启动"无反应。
        loop = robot.create_loop()
        robot._loop = loop
        # 注入调度器：执行区多机器人时轮流问询
        try:
            loop.scheduler = self.manager
        except Exception:
            pass
        # 挂钩信号（只挂一次）
        if not getattr(loop, "_signals_connected", False):
            try:
                loop.decision_signal.connect(lambda d, r=robot: self._on_decision(r, d))
                loop.log_signal.connect(lambda lvl, msg, r=robot: self._on_robot_log(r, lvl, msg))
                loop.alert_signal.connect(lambda code, msg, r=robot: self._on_robot_alert(r, code, msg))
                loop.status_signal.connect(lambda st, r=robot: self._on_robot_status(r, st))
                loop.confirm_signal.connect(
                    lambda d, s, r=robot: self.confirm_requested.emit(r, d, s))
                # 幺地人统计确认（用户 11-18）
                loop.ydr_confirm_signal.connect(
                    lambda st, rn, r=robot: self.ydr_confirm_requested.emit(r, st, rn))
                # 幺地人操作确认（用户 11-20）
                loop.ydr_action_signal.connect(
                    lambda ai, r=robot: self.ydr_action_requested.emit(r, ai))
                # 吃组合选择（用户 11-20）
                loop.ydr_chow_choose_signal.connect(
                    lambda nm, o, w, r=robot:
                    self.ydr_chow_choose_requested.emit(r, nm, o, w))
                loop._signals_connected = True
            except Exception as e:
                logger.warning("信号连接失败：%s", e)
        loop.start()

    def _stop(self, robot, wait: bool = True) -> None:
        """停止机器人（用户 01-01：停止时 UI 不响应）。

        Args:
            wait: True  = 同步等线程真正退出（**会阻塞调用线程**，
                          只应在后台线程里用）；
                  False = 只发停止信号，立即返回（UI 线程用）。
        """
        loop = getattr(robot, "_loop", None)
        if loop is None:
            return
        loop.stop()
        if not wait:
            return
        # 同步等线程真正退出，否则「停止 → 立刻启动」会造出两个
        # 并行 RobotLoop，共用同一份 Qt 对象 → qFatal 崩溃。
        self._wait_loop_stopped(robot, loop)

    def _stop_async(self, robots, on_done=None) -> None:
        """**非阻塞停止**：先发停止信号，再用 QTimer 轮询线程退出（用户 01-01）。

        为什么不用后台 Python 线程 + loop.wait()：
          RobotLoop 是 **QThread**，QThread.wait() 在多线程环境下
          （非创建它的线程）行为不可靠 —— 实测停止后按钮一直不变
          【启动】，因为 wait() 没真正等到线程结束（用户 01-01）。

        做法（全部在 UI 主线程，但**不阻塞**）：
          ① 立即对所有机器人 `loop.stop()`（只置标记，微秒级返回）
          ② QTimer 每 100ms 检查一次 isRunning()，全部退出后回调 on_done
          ③ 超时（默认 10 秒）则 terminate 兜底
        """
        _list = list(robots or [])
        if not _list:
            if on_done is not None:
                QTimer.singleShot(0, on_done)
            return

        # ① 立即发停止信号（不阻塞）
        for _r in _list:
            try:
                lp = getattr(_r, "_loop", None)
                if lp is not None:
                    lp.stop()
            except Exception as _e:
                logger.error("发送停止信号失败 %s：%s",
                             getattr(_r, "name", "?"), _e)

        # ② 轮询等待线程退出
        self._poll_stop_done(_list, on_done, 0)

    def _poll_stop_done(self, robots, on_done, tick: int) -> None:
        """轮询停止状态（UI 主线程，不阻塞）。每 100ms 一次，最多 10 秒。"""
        _still = []
        for _r in robots:
            lp = getattr(_r, "_loop", None)
            if lp is not None and hasattr(lp, "isRunning") and lp.isRunning():
                _still.append(_r)
        if _still:
            if tick < 100:                       # 100 × 100ms = 10 秒
                QTimer.singleShot(
                    100,
                    lambda: self._poll_stop_done(robots, on_done, tick + 1))
                return
            # 超时 → 强制结束（避免按钮永远卡在"停止"）
            for _r in _still:
                lp = getattr(_r, "_loop", None)
                try:
                    logger.warning("[%s] 停止超时，强制 terminate",
                                   getattr(_r, "name", "?"))
                    if lp is not None:
                        lp.terminate()
                except Exception:
                    pass
        # ③ 全部退出（或已强制）→ 清引用 + 回调
        for _r in robots:
            try:
                _r._loop = None
            except Exception:
                pass
        if on_done is not None:
            on_done()

    def _wait_loop_stopped(self, robot, loop, timeout_ms: int = 8000) -> None:
        """等待 RobotLoop 线程真正结束（同步阻塞，最长 timeout_ms）。

        为什么要等：
          QThread.stop() 只是置 _stop_requested 标记，线程还在 sleep/step 里，
          此时若新建线程，两个线程会共用同一个 Robot 与同一个 scrcpy 连接，
          旧线程退出时释放资源 → Qt 报致命错误并 abort（0xc0000409）。
        """
        if loop is None:
            return
        try:
            if not hasattr(loop, "isRunning"):
                return
            if not loop.isRunning():
                return
            if not loop.wait(timeout_ms):
                logger.warning(
                    "[%s] RobotLoop 在 %dms 内未退出，强制 terminate",
                    getattr(robot, "name", "?"), timeout_ms)
                try:
                    loop.terminate()
                    loop.wait(2000)
                except Exception as e:
                    logger.error("[%s] 强制结束线程失败：%s",
                                 getattr(robot, "name", "?"), e)
        except Exception as e:
            logger.debug("等待线程退出异常：%s", e)

    def _on_robot_log(self, robot, level: str, msg: str) -> None:
        """机器人日志分发。

        - 右侧专属面板：全部收（含决策），信息最全
        - 主界面「执行日志」：只收运行过程日志，**决策日志不进执行日志**
          （决策在右侧专属面板单独展示，避免把执行日志刷屏）
        """
        self.log_line.emit(robot.id, level or "INFO", msg)

        text = str(msg)
        # 决策类日志只进右侧专属面板，不写执行日志（避免刷屏）
        if text.startswith("决策") or text.startswith("暂未轮到我出牌"):
            return
        lvl = (level or "INFO").upper()
        level_out = "error" if lvl == "ERROR" else ("warn" if lvl == "WARN" else "info")
        # **执行日志前缀也带位置**（用户 01-01）：[机器人1][庄家] ...
        _pos = ""
        try:
            _lp = getattr(robot, "_loop", None)
            if _lp is not None and hasattr(_lp, "_position_label"):
                _pos = _lp._position_label() or ""
        except Exception:
            _pos = ""
        _prefix = ("[%s][%s]" % (robot.name, _pos)) if _pos else ("[%s]" % robot.name)
        self.log_message.emit(level_out, "%s %s" % (_prefix, text))

    def _on_robot_alert(self, robot, code: str, msg: str) -> None:
        self._log_error("[%s] %s: %s" % (robot.name, code, msg))
        self.log_line.emit(robot.id, "ERROR", "%s: %s" % (code, msg))
        # **连续失败超限 → 自动重启该机器人**（用户 11-13）：
        # 等同于用户手动点【停止】再【启动】。
        if code == "auto_restart":
            self._auto_restart_robot(robot)
        # **幺地人统计达上限 → 停止全部机器人**（用户 11-18）
        elif code == "ydr_finished":
            self._log_info("幺地人统计已完成，自动停止全部机器人")
            try:
                from PySide6.QtCore import QTimer as _QT
                # 推迟执行，避免在信号回调里同步 stop 造成崩溃
                _QT.singleShot(0, self._on_stop_all)
            except Exception:
                try:
                    self._on_stop_all()
                except Exception:
                    pass

    def _auto_restart_robot(self, robot) -> None:
        """自动重启单个机器人（停止 → 启动），行为与手动操作一致。

        用 QTimer 推迟执行，避免在信号回调里同步 stop/start
        造成"回调中销毁信号发送者"的崩溃。
        """
        try:
            self._log_info("[%s] 连续失败达到上限，执行自动重启（停止→启动）"
                           % robot.name)
            self.log_line.emit(robot.id, "WARN",
                               "连续失败达到上限，自动重启机器人")
        except Exception:
            pass
        try:
            from PySide6.QtCore import QTimer as _QT
            _QT.singleShot(0, lambda: self._do_auto_restart(robot))
        except Exception:
            self._do_auto_restart(robot)

    def _do_auto_restart(self, robot) -> None:
        """真正执行停止 → 启动（与 `_on_stop_all`/`_on_start_all` 的单机版一致）。"""
        try:
            if self._is_running(robot):
                try:
                    self._stop(robot)
                except Exception as e:
                    logger.error("自动重启-停止 %s 失败：%s", robot.name, e)
            # 稍等一拍再启动，确保旧线程已完全退出
            from PySide6.QtCore import QTimer as _QT

            def _restart():
                try:
                    self._start(robot)
                    self._log_info("[%s] 自动重启完成" % robot.name)
                except Exception as e:
                    logger.error("自动重启-启动 %s 失败：%s", robot.name, e)
                try:
                    self.refresh()
                except Exception:
                    pass

            _QT.singleShot(600, _restart)
        except Exception as e:
            logger.error("自动重启 %s 异常：%s", robot.name, e)

    def _on_robot_status(self, robot, status: str) -> None:
        self._log_info("[%s] 状态：%s" % (robot.name, status))
        self.log_line.emit(robot.id, "INFO", "状态：%s" % status)

    def _on_decision(self, robot, decision) -> None:
        """RobotLoop 每次做出决策后回调（跨线程，自动排队到主线程）。"""
        row = self._find_row(robot.id)
        if row >= 0:
            now = _dt.datetime.now().strftime("%H:%M:%S")
            self.robot_table.setItem(row, 3, QTableWidgetItem(decision.reasoning))
            self.robot_table.setItem(row, 4, QTableWidgetItem(now))
        # 决策只进右侧专属日志面板（不写执行日志）
        self.decision_made.emit(robot.id, decision)

    def _find_row(self, robot_id) -> int:
        """在执行区表中查找机器人所在行。"""
        for r in range(self.robot_table.rowCount()):
            w = self.robot_table.cellWidget(r, 0)
            if isinstance(w, QLineEdit) and w.property("robot_id") == robot_id:
                return r
        return -1


    # ------------------------------------------------------------------
    # 识别方式切换（识图模式 / Poco 模式）——用户 11-09 需求
    # ------------------------------------------------------------------
    def _apply_recog_mode_visibility(self) -> None:
        """根据当前识别方式显示/隐藏对应功能按钮（不触发保存）。"""
        try:
            mode = self.cmb_recog_mode.currentData()
        except Exception:
            mode = "recog"
        is_poco = (mode == "poco")
        if hasattr(self, "btn_learn_tmpl"):
            self.btn_learn_tmpl.setVisible(not is_poco)
        # 识别方式连接按钮始终显示（识图→scrcpy，Poco→Poco 控件）
        if hasattr(self, "btn_poco_connect"):
            self.btn_poco_connect.setVisible(True)
            self.btn_poco_tree.setVisible(is_poco)
            self._refresh_conn_btn()
        self._refresh_conn_cells()

    def _on_recog_mode_changed(self) -> None:
        """识别方式下拉框切换：断开旧连接 + 持久化 + 应用可见性。"""
        try:
            new_mode = self.cmb_recog_mode.currentData()
        except Exception:
            new_mode = "recog"
        # 记录旧识别方式（用于断开旧连接）
        old_mode = getattr(self, "_recog_mode_cached", "recog")
        try:
            self._recog_mode_cached = str(new_mode)
        except Exception:
            pass
        em = getattr(self.manager, "emulator_manager", None)
        ss = getattr(self.manager, "screenshot_service", None)
        # 切换识别方式：断开旧识别方式的连接（需手动重建，用户要求）
        try:
            if em is not None:
                for inst in list(em.instances.values()):
                    serial = getattr(inst, "serial", None)
                    if not serial:
                        continue
                    # 旧连接 = Poco：断开 Poco
                    if old_mode == "poco" and getattr(inst, "poco_connected", False):
                        em.poco_disconnect(serial)
                        self._log_info("识别方式切换，Poco 连接已断开：%s" % serial)
                    # 旧连接 = scrcpy：断开 scrcpy（识图模式切换走 Poco 时）
                    elif old_mode != "poco" and ss is not None \
                            and ss.scrcpy_connected(serial):
                        ss.scrcpy_disconnect(serial)
                        self._log_info("识别方式切换，scrcpy 连接已断开：%s" % serial)
        except Exception as e:
            logger.debug("切换识别方式断开旧连接失败：%s", e)
        try:
            from config.app_config import set_val as _cfg_set
            _cfg_set("robot.recog_mode", new_mode)
        except Exception as e:
            logger.debug("保存识别方式失败：%s", e)
        self._apply_recog_mode_visibility()
        self._log_info("识别方式已切换：%s（需重新连接）"
                       % ("Poco 模式" if new_mode == "poco" else "识图模式"))

    def _selected_emulator_serial(self) -> Optional[str]:
        """当前选中机器人所用模拟器的 serial（如 127.0.0.1:16832）。"""
        try:
            row = self.robot_table.currentRow()
            if row < 0:
                return None
            combo = self.robot_table.cellWidget(row, 1)
            if combo is None or not isinstance(combo, QComboBox):
                return None
            idx = combo.currentData()
            if idx is None:
                return None
            # **未绑定 → 不参与**（用户 12-01）。真机是负数索引但有实例。
            inst = self.manager.emulator_manager.instances.get(idx)
            return inst.serial if inst is not None else None
        except Exception:
            return None

    def _adb_forward_poco(self, serial: str) -> bool:
        """为该设备建立 Poco 端口转发（本机独立端口 → 设备内 5001）。

        多设备下不能都写 tcp:5001（会互相覆盖），统一走
        `EmulatorManager.poco_connect` 的端口分配逻辑。
        """
        try:
            em = getattr(self.manager, "emulator_manager", None)
            if em is None:
                return False
            # 已连接 → 映射必然存在
            try:
                if em.poco_is_connected(serial):
                    return True
            except Exception:
                pass
            port = em._alloc_poco_port(serial)
            if port is None:
                return False
            import subprocess
            adb = getattr(em, "adb", None)
            adb_path = getattr(adb, "adb_path", "adb") if adb else "adb"
            _nw = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                   if sys.platform == "win32" else 0)
            r = subprocess.run([adb_path, "-s", serial, "forward",
                                "tcp:%d" % port, "tcp:5001"],
                               capture_output=True, timeout=10,
                               creationflags=_nw)
            if r.returncode == 0:
                em._poco_port_map[serial] = port
                return True
            return False
        except Exception:
            return False

    def _recog_mode(self) -> str:
        """当前识别方式：'poco' 或 'recog'（识图）。"""
        try:
            return str(self.cmb_recog_mode.currentData())
        except Exception:
            return "recog"

    def _conn_kind(self) -> str:
        """当前识别方式对应的连接类型：'poco' 或 'scrcpy'。"""
        return "poco" if self._recog_mode() == "poco" else "scrcpy"

    def _conn_is_connected(self, serial: str) -> bool:
        """按当前识别方式判断某 serial 是否已连接。"""
        if not serial:
            return False
        em = getattr(self.manager, "emulator_manager", None)
        ss = getattr(self.manager, "screenshot_service", None)
        if self._recog_mode() == "poco":
            return bool(em is not None and em.poco_is_connected(serial))
        else:
            return bool(ss is not None and ss.scrcpy_connected(serial))

    def _conn_status_text(self, serial: str) -> str:
        """连接状态文本：未连接 / Poco连接 / Scrcpy连接。"""
        if not serial:
            return "未连接"
        if self._conn_is_connected(serial):
            return "Poco连接" if self._recog_mode() == "poco" else "Scrcpy连接"
        return "未连接"

    def _refresh_conn_btn(self) -> None:
        """刷新连接按钮文案与可用状态（**批量语义**，用户 11-12）。

        按钮作用于「列表内所有已绑定模拟器的机器人」，因此**不再依赖
        是否选中某一行**：只要有已绑定的设备就可用。
        · 全部已连接 → 显示「断开」
        · 否则       → 显示「连接」（会连上所有未连的）
        """
        try:
            if not hasattr(self, "btn_poco_connect"):
                return
            # 连接进行中不要覆盖「连接中 x/y」文案
            if getattr(self, "_poco_connecting", False):
                return
            targets = self._all_bound_serials()
            if not targets:
                # **按钮保持可点**（用户 11-12 反复反馈"要选中才能点"）：
                # 不再因为"暂无已绑定设备"就置灰 —— 列表刷新/绑定的时序
                # 不可控，置灰会让按钮看起来"必须选中机器人才能用"。
                # 真没设备时点击会弹提示，比不可点更直观。
                self.btn_poco_connect.setText("连接")
                self.btn_poco_connect.setStyleSheet("")
                self.btn_poco_connect.setEnabled(True)
                return
            all_connected = all(self._conn_is_connected(s) for s in targets)
            n_conn = sum(1 for s in targets if self._conn_is_connected(s))
            if all_connected:
                self.btn_poco_connect.setText("断开")
                self.btn_poco_connect.setStyleSheet(
                    "background:#c0392b;color:#fff;")
            else:
                # 部分已连接时给出「连接 (2/3)」提示，方便判断批量状态
                self.btn_poco_connect.setText(
                    "连接" if n_conn == 0 else "连接 (%d/%d)"
                    % (n_conn, len(targets)))
                self.btn_poco_connect.setStyleSheet("")
            self.btn_poco_connect.setEnabled(True)
        except Exception as _e:
            # 诊断：原来静默 pass，导致"按钮为何不可用"完全查不到
            try:
                import logging as _lg
                _lg.getLogger(__name__).warning(
                    "[连接按钮] 刷新失败：%r", _e)
            except Exception:
                pass

    def _refresh_conn_cells(self) -> None:
        """刷新表格所有行的连接状态列（第4列）。"""
        try:
            for r in range(self.robot_table.rowCount()):
                combo = self.robot_table.cellWidget(r, 1)
                if combo is None or not isinstance(combo, QComboBox):
                    continue
                idx = combo.currentData()
                serial = None
                inst = self.manager.emulator_manager.instances.get(idx) if idx is not None else None
                if inst is not None:
                    serial = inst.serial
                self.robot_table.setItem(
                    r, 4, QTableWidgetItem(self._conn_status_text(serial)))
        except Exception:
            pass

    def _on_poco_connect(self) -> None:
        """连接/断开当前选中机器人的识别方式连接（切换按钮）。

        识别方式 = 识图模式 → scrcpy 拉流；Poco 模式 → Poco 控件树。
        """
        from PySide6.QtWidgets import QMessageBox as _QMB
        serial = self._selected_emulator_serial()
        em = getattr(self.manager, "emulator_manager", None)
        ss = getattr(self.manager, "screenshot_service", None)
        mode = self._recog_mode()

        # **批量连接/断开**（用户 11-12）：
        #   不再只处理「选中的那一行」，而是作用于列表里**所有已绑定模拟器**
        #   的机器人。规则：
        #     · 有任何一台未连接 → 本次操作 = 全部连接（已连的跳过）
        #     · 全部都已连接     → 本次操作 = 全部断开
        targets = self._all_bound_serials()
        if not targets:
            _QMB.warning(self, "无可连接设备",
                         "列表里没有已绑定模拟器的机器人。\n\n"
                         "请先在表格里给机器人选择模拟器，"
                         "或先在设备列表里连接模拟器。")
            return
        all_connected = all(self._conn_is_connected(s) for s in targets)

        # **提示绑定到"已关闭模拟器"的机器人**（用户 12-03）：
        #   绑定的模拟器若未启动（serial=None），批量连接会跳过它，
        #   用户看不出"为什么只连了 N 台"。这里逐台点名提示。
        try:
            self._warn_shutdown_bound_robots(targets)
        except Exception:
            pass

        # ---------- 批量断开 ----------
        if all_connected:
            for s in targets:
                try:
                    if mode == "poco":
                        if em is not None:
                            em.poco_disconnect(s)
                    else:
                        if ss is not None:
                            ss.scrcpy_disconnect(s)
                except Exception:
                    pass
            self._log_info("%s 连接已全部断开（%d 台）"
                           % ("Poco" if mode == "poco" else "scrcpy",
                              len(targets)))
            self._refresh_conn_btn()
            self._refresh_conn_cells()
            return

        # ---------- 批量连接 ----------
        todo = [s for s in targets if not self._conn_is_connected(s)]
        if mode == "poco":
            if em is None:
                _QMB.warning(self, "无模拟器管理器", "模拟器管理器不可用")
                return
            self._start_poco_connect_batch(todo)
            return
        # 识图模式：逐台拉 scrcpy（本就不阻塞）
        for s in todo:
            if ss is None:
                break
            try:
                ss.set_log_callback(
                    lambda m, k: self._log_info(m) if k == "scrcpy" else None)
            except Exception:
                pass
            try:
                cap = ss._get_scrcpy_capture(s)
                if cap is not None and cap.is_alive():
                    self._log_info("scrcpy 连接成功：%s" % s)
                else:
                    self._log_info("scrcpy 连接失败：%s（回退 raw 截图）" % s)
            except Exception as e:
                self._log_info("scrcpy 连接异常：%s：%s" % (s, e))
        self._refresh_conn_btn()
        self._refresh_conn_cells()

    def _warn_shutdown_bound_robots(self, connected_targets) -> None:
        """逐台提示"绑定到已关闭模拟器"的机器人（用户 12-03）。

        Args:
            connected_targets: 本轮将真正连接的 serial 列表
                （= _all_bound_serials() 已过滤掉关闭实例后的结果）。

        行为：遍历机器人表格，凡是绑定了模拟器、但该实例没有
        serial（= 模拟器未启动）的，逐条提示"启动模拟器后再连"。
        """
        try:
            em = getattr(self.manager, "emulator_manager", None)
            if em is None:
                return
            connected_set = set(connected_targets or [])
            for r in range(self.robot_table.rowCount()):
                name_item = self.robot_table.item(r, 0)
                rname = (name_item.text() if name_item is not None
                         else "机器人%d" % (r + 1))
                combo = self.robot_table.cellWidget(r, 1)
                if combo is None or not isinstance(combo, QComboBox):
                    continue
                idx = combo.currentData()
                if idx is None:
                    continue
                inst = em.instances.get(idx)
                if inst is None:
                    continue
                # 有实例但没 serial = 模拟器未启动（MuMu 记录里
                # is_android_started=false，无 adb_port）
                if getattr(inst, "serial", None):
                    continue      # 已启动，正常参与连接
                ename = getattr(inst, "name", "") or ("模拟器 %s" % idx)
                # 注意：不要用 ⚠ 等 emoji（GBK 控制台下日志编码崩溃）
                self._log_info(
                    "[警告] %s 绑定的模拟器「%s」(idx %s) 当前已关闭，"
                    "本轮跳过 —— 请在 MuMu 中启动该模拟器后再连接"
                    % (rname, ename, idx))
        except Exception as e:
            logger.debug("[连接提示] 提示关闭模拟器异常：%s", e)

    def _all_bound_serials(self):
        """列表里所有已绑定模拟器的机器人对应 serial（去重、保持顺序）。

        **两级来源**（用户 11-12 反复反馈"要选中才能点"）：
          ① 机器人表格里「模拟器」列的绑定（权威）
          ② 表格还没填好时（rowCount=0 / 控件未就绪）→ 回退到
             `emulator_manager` 里**所有已连接的模拟器**，
             避免因时序问题导致按钮"看起来不可用"。
        """
        out = []
        try:
            em = getattr(self.manager, "emulator_manager", None)
            if em is None:
                return out
            for r in range(self.robot_table.rowCount()):
                combo = self.robot_table.cellWidget(r, 1)
                if combo is None or not isinstance(combo, QComboBox):
                    continue
                idx = combo.currentData()
                if idx is None:
                    continue
                # **未绑定 → 不参与**（用户 12-01）。
                # 判别依据是"instances 里有没有这个索引"——
                # 真机是负数索引但**有实例**，不能按符号过滤。
                inst = em.instances.get(idx)
                if inst is None:
                    continue
                if inst is None or not getattr(inst, "serial", None):
                    continue
                if inst.serial not in out:
                    out.append(inst.serial)
            # ② 回退：表格没提供任何绑定 → 用全部已连接设备
            if not out:
                for _idx, inst in (getattr(em, "instances", {}) or {}).items():
                    if not getattr(inst, "connected", False):
                        continue
                    s = getattr(inst, "serial", None)
                    if s and s not in out:
                        out.append(s)
        except Exception:
            pass
        return out

    def _start_poco_connect_batch(self, serials) -> None:
        """**并发**连接多台设备的 Poco（用户 11-12）。

        - 每台独立线程并发连接，总耗时 ≈ 最慢的一台（而非累加）
        - 每台走 `poco_connect` → 各自分配独立本机端口，互不覆盖
        - 按钮显示「连接中 (已完成/总数)」，全部结束后刷新状态
        """
        import threading

        em = getattr(self.manager, "emulator_manager", None)
        if em is None or not serials:
            return
        if getattr(self, "_poco_connecting", False):
            self._log_info("Poco 连接进行中，请稍候…")
            return
        self._poco_connecting = True
        # **B 优化**（用户 11-16）：本次批量连接启用新批次号，
        # 让同批设备共用一次 `adb forward --list` 的结果
        # （否则首台耗时超过缓存 TTL 2s 时，后几台会重新 list）。
        try:
            from services.emulator_manager import EmulatorManager as _EM
            _EM._poco_fw_batch = int(getattr(_EM, "_poco_fw_batch", 0)) + 1
            _EM._poco_fw_cache.pop("text", None)   # 新批次 → 强制重新取一次
        except Exception:
            pass
        total = len(serials)
        state = {"done": 0, "results": {}}
        lock = threading.Lock()
        try:
            self.btn_poco_connect.setText("连接中 0/%d" % total)
            self.btn_poco_connect.setEnabled(False)
        except Exception:
            pass
        self._log_info("Poco 批量连接开始：%d 台（%s）"
                       % (total, ", ".join(serials)))

        def _work(serial):
            try:
                ok, msg = em.poco_connect(serial)
            except Exception as e:
                ok, msg = False, "连接异常：%s" % e
            with lock:
                state["results"][serial] = (bool(ok), str(msg or ""))
                state["done"] += 1
                # 进度回显（后台线程里只写状态，UI 由 _poll 刷新）
                try:
                    self._log_info(
                        "Poco %s：%s%s"
                        % (serial, "成功" if ok else "失败",
                           "" if ok else "（%s）" % msg))
                except Exception:
                    pass

        for s in serials:
            threading.Thread(target=_work, args=(s,), daemon=True,
                             name="poco-conn-%s" % s).start()

        def _poll():
            with lock:
                done = state["done"]
                ok_n = sum(1 for v in state["results"].values() if v[0])
            if done < total:
                try:
                    self.btn_poco_connect.setText(
                        "连接中 %d/%d" % (done, total))
                except Exception:
                    pass
                QTimer.singleShot(150, _poll)
                return
            self._poco_connecting = False
            try:
                self.btn_poco_connect.setEnabled(True)
            except Exception:
                pass
            self._log_info("Poco 批量连接完成：成功 %d / 共 %d" % (ok_n, total))
            fails = [(s, m) for s, (ok, m) in state["results"].items() if not ok]
            if fails:
                try:
                    from PySide6.QtWidgets import QMessageBox as _QMB
                    detail = "\n".join("· %s：%s" % (s, m) for s, m in fails[:8])
                    _QMB.warning(
                        self, "部分设备 Poco 连接失败",
                        "成功 %d / 共 %d。\n\n失败设备：\n%s\n\n请确认：\n"
                        "· 模拟器已安装集成了 Poco SDK 的测试包\n"
                        "· 游戏已启动到某个界面\n· adb forward 已执行"
                        % (ok_n, total, detail))
                except Exception:
                    pass
            self._refresh_conn_btn()
            self._refresh_conn_cells()

        QTimer.singleShot(150, _poll)

    def _on_poco_tree(self) -> None:
        """导出当前界面的 Poco 控件树摘要。

        **性能优化**（用户 11-16）：
          · Poco 连接 + Dump 只要 0.05~0.11s，不是瓶颈；
          · 真正的瓶颈是 `take_screenshot()` 冷启动（实测 3.5s，
            因为 dumpsys 解析 display_id + scrcpy 拉流启动）。
          所以这里：
            ① 先弹一个「正在读取控件树…」的进度提示（用户不会觉得卡死）
            ② Poco 连接 + Dump 放**后台线程**，UI 不阻塞
            ③ dump 回来立刻弹窗（0.1s 级）
            ④ 截图交给对话框**异步加载**（窗口已开，图片后补）
        """
        from PySide6.QtWidgets import QMessageBox as _QMB
        serial = self._selected_emulator_serial()
        if not serial:
            _QMB.warning(self, "未选模拟器",
                         "请先在表格中选择一个已绑定模拟器的机器人")
            return
        # **必须用该设备自己的 Poco 端口**（用户 11-12 实测 bug）：
        # 原来 `PocoClient()` 不传 port → 永远连本机 5001 →
        # 不管选中哪台机器人，看到的都是**机器人1（占 5001）的控件树**。
        # 于是「选中机器人3，控件树里 operate 是空的，但界面上明明有按钮」
        # （两台状态不同：机器人1 不在回合 / 机器人3 在回合）。
        em = getattr(self.manager, "emulator_manager", None)
        port = None
        try:
            if em is not None:
                inst = None
                for _i, _ins in (getattr(em, "instances", {}) or {}).items():
                    if getattr(_ins, "serial", None) == serial:
                        inst = _ins
                        break
                if inst is not None:
                    port = getattr(inst, "poco_port", None)
                if not port:
                    port = (getattr(em, "_poco_port_map", {}) or {}).get(serial)
        except Exception:
            port = None
        if not self._adb_forward_poco(serial):
            _QMB.warning(self, "端口转发失败",
                         "adb forward 失败（%s）" % serial)
            return

        # ---- 进度提示（方案 C）：立刻给出反馈，不让用户以为卡死 ----
        try:
            from PySide6.QtWidgets import QProgressDialog
            from PySide6.QtCore import Qt as _Qt
            prog = QProgressDialog("正在读取控件树…", "", 0, 0, self)
            prog.setWindowTitle("Poco 控件树")
            prog.setWindowModality(_Qt.WindowModal)
            prog.setCancelButton(None)
            prog.setMinimumDuration(0)
            prog.show()
            try:
                from PySide6.QtWidgets import QApplication as _QA
                _QA.processEvents()
            except Exception:
                pass
        except Exception:
            prog = None

        # ---- Poco 连接 + Dump 放后台线程 ----
        import threading as _th
        result_box = {"ok": False, "err": "", "root": None}

        def _worker():
            from robot.poco_client import PocoClient
            pc = PocoClient(port=int(port)) if port else PocoClient()
            try:
                ok, res = pc.connect()
                if not ok:
                    result_box["err"] = str(res)
                    return
                # connect() 内部已经 Dump 过一次，直接用它的结果，
                # **不要再 get_root()**（省掉一次 0.05s 的重复 dump）
                result_box["root"] = res
                result_box["ok"] = True
            except Exception as e:
                result_box["err"] = str(e)
            finally:
                try:
                    pc.close()
                except Exception:
                    pass

        th = _th.Thread(target=_worker, daemon=True)
        th.start()
        # 等待后台完成（通常 0.1s 内），期间界面保持可重绘
        waited = 0.0
        while th.is_alive() and waited < 10.0:
            try:
                from PySide6.QtWidgets import QApplication as _QA
                _QA.processEvents()
            except Exception:
                pass
            th.join(0.02)
            waited += 0.02
        try:
            if prog is not None:
                prog.close()
        except Exception:
            pass

        if not result_box["ok"]:
            _QMB.warning(self, "Poco 连接/控件树获取失败",
                         result_box["err"] or "未知错误")
            return
        root = result_box["root"]

        # ---- 异步截图回调（方案 B）：窗口先开，图片后补 ----
        def _shot_provider():
            try:
                ss = self.manager.screenshot_service
                if ss is None:
                    return None
                return ss.take_screenshot(serial)
            except Exception:
                return None

        from robot.ui.poco_tree_dialog import PocoTreeDialog
        dlg = PocoTreeDialog(root, None, self,
                             screenshot_provider=_shot_provider)
        dlg.exec_()

    def refresh(self) -> None:
        # **消费"停止全部"请求**（用户 12-18）：机器人侧检测到统计达标时
        # 通过 manager.request_stop_all() 下单，这里统一走 UI 的停止流程
        # （与用户点机器人区【停止】完全等价，且会生成统计报表）。
        try:
            _rs = getattr(self.manager, "take_stop_all_request", None)
            if callable(_rs):
                _reason = _rs()
                if _reason:
                    self._log_info(_reason + " → 停止全部机器人")
                    self._on_stop_all()
                    return
        except Exception as e:
            logger.debug("[停止全部] 消费请求异常：%s", e)
        """刷新机器人区，并同步右侧决策日志面板的增删。"""
        self._refresh_table()
        self._update_toggle_btn()
        # 表格内容变化后同步连接按钮（批量语义，不依赖选中行）
        try:
            self._refresh_conn_btn()
        except Exception:
            pass

        robots = self.manager.list_robots()
        # 同步机器人增删（用于右侧每个机器人的决策日志区域）
        current_ids = {r.id for r in robots}
        for robot in robots:
            if robot.id not in self._known_ids:
                self._known_ids.add(robot.id)
                self.robot_added.emit(robot)
        for rid in list(self._known_ids - current_ids):
            self._known_ids.discard(rid)
            self.robot_removed.emit(rid)

    def _update_toggle_btn(self) -> None:
        """根据运行状态切换启动/停止按钮文案。"""
        any_running = any(
            self._is_running(r) for r in self.manager.list_robots())
        self.btn_toggle.setText("停止" if any_running else "启动")
        self.btn_toggle.setStyleSheet(
            "background:#d9534f;color:#fff;" if any_running else "")

    def _refresh_table(self) -> None:
        """刷新机器人区列表（所有机器人，含名称/模拟器/项目/模式可编辑）。"""
        current_id = self._selected_id(self.robot_table)
        self.robot_table.setRowCount(0)
        for robot in self.manager.list_robots():
            r = self.robot_table.rowCount()
            self.robot_table.insertRow(r)
            self._setup_row(robot, r)
        if current_id is not None:
            self._restore_selection(self.robot_table, current_id)
    @staticmethod
    def _selected_id(table) -> Optional[str]:
        row = table.currentRow()
        if row < 0:
            return None
        w = table.cellWidget(row, 0)
        if isinstance(w, QLineEdit):
            return w.property("robot_id")
        item = table.item(row, 0)
        if item is None:
            return None
        return item.data(Qt.UserRole)

    @staticmethod
    def _restore_selection(table, rid: str) -> None:
        for r in range(table.rowCount()):
            w = table.cellWidget(r, 0)
            if isinstance(w, QLineEdit) and w.property("robot_id") == rid:
                table.selectRow(r)
                break

    def _setup_row(self, robot, row: int) -> None:
        """构建机器人区的一行：名称 / 模拟器 / 项目 / 模式 / 状态 / 最后决策 / 决策时间。"""
        running = self._is_running(robot)

        # 名称：文本框
        name_edit = QLineEdit(robot.name)
        name_edit.setMinimumHeight(24)
        name_edit.setProperty("robot_id", robot.id)
        name_edit.setEnabled(not running)
        name_edit.editingFinished.connect(
            lambda r=robot, e=name_edit: self._on_name_changed(r, e.text()))
        self.robot_table.setCellWidget(row, 0, name_edit)

        # 模拟器列：下拉切换（仅停止时可改）
        emu_combo = QComboBox()
        emu_combo.setMinimumHeight(26)
        emu_combo.setEnabled(not running)
        idxs = self._available_emulator_indexes(robot)
        emu_combo.blockSignals(True)
        # **「空」选项**（用户 12-01）：取消绑定
        emu_combo.addItem("— 空（取消绑定）", None)
        # **【调查员】选项**（用户 12-01）：手动指定调查员
        #   · 调查员**不绑定设备**（设备已被参与者占用）
        #   · 只判定界面 + 汇总各机器人上报，不参与对局操作
        emu_combo.addItem("【调查员】（只判定，不参与对局）", "__checker__")
        for idx in idxs:
            emu_combo.addItem(self._emulator_option_label(idx), idx)
        cur = robot.emulator_indexes[0] if robot.emulator_indexes else None
        # **当前是调查员** → 选中【调查员】项
        if getattr(robot, "is_checker_only", False):
            emu_combo.setCurrentIndex(
                emu_combo.findData("__checker__"))
        elif cur is not None:
            pos = emu_combo.findData(cur)
            if pos >= 0:
                emu_combo.setCurrentIndex(pos)
            else:
                # 绑定的设备当前不在列表里（已拔出/未连接）
                # → 仍显示它（标注），便于用户看清绑定状态
                emu_combo.insertItem(
                    1, "%s（当前不在设备列表）"
                    % self._emulator_label(cur), cur)
                emu_combo.setCurrentIndex(1)
        emu_combo.blockSignals(False)
        emu_combo.currentIndexChanged.connect(
            lambda _i, r=robot, cb=emu_combo: self._on_emulator_changed(r, cb))
        self.robot_table.setCellWidget(row, 1, emu_combo)


        # **模式列已移除**（用户 12-01）：模式改为标题行的全局下拉框。
        # **状态列已移除**（用户 12-01）：不再单独显示运行状态。

        # 连接状态列（第2列）：未连接 / Poco连接 / Scrcpy连接
        _serial = None
        try:
            _idx = robot.emulator_indexes[0] if robot.emulator_indexes else None
            _inst = (self.manager.emulator_manager.instances.get(_idx)
                     if _idx is not None else None)
            _serial = getattr(_inst, "serial", None) if _inst else None
        except Exception:
            _serial = None
        self.robot_table.setItem(
            row, 2, QTableWidgetItem(self._conn_status_text(_serial)))

        # 最后决策 / 决策时间
        loop = getattr(robot, "_loop", None)
        if loop and loop.decision_history:
            last = loop.decision_history[-1]
            self.robot_table.setItem(row, 3, QTableWidgetItem(last.reasoning))
            self.robot_table.setItem(row, 4, QTableWidgetItem("—"))
        else:
            self.robot_table.setItem(row, 3, QTableWidgetItem("—"))
            self.robot_table.setItem(row, 4, QTableWidgetItem("—"))

    # ------------------------------------------------------------------
    # 模拟器 / 模式 切换
    # ------------------------------------------------------------------

    def _available_emulator_indexes(self, robot) -> list:
        """返回下拉里可选的设备索引。

        **与左侧【模拟器】区列表保持一致**（用户 12-01）：
        只显示 `state == "start_finished"` 的设备——
        未启动的模拟器（如 MuMu 里存在但没开的实例，serial=None、
        state=""）不列出（左侧也不显示）。
        真机是 USB 直连，state 也是 start_finished ✓。
        """
        em = self.manager.emulator_manager
        idxs = []
        if em is not None:
            for _idx, _inst in em.instances.items():
                if getattr(_inst, "state", "") != "start_finished":
                    continue
                idxs.append(_idx)
        return sorted(idxs)

    def _emulator_option_label(self, idx) -> str:
        """下拉里每个索引的显示文本。

        **未绑定**（instances 里没有这个索引）→ 「未绑定（不参与对局）」；
        真机是**负数索引但有实例** → 正常显示「[真机] 型号」。
        """
        try:
            em = getattr(self.manager, "emulator_manager", None)
            if em is not None and em.instances.get(idx) is None:
                return "未绑定（不参与对局）"
        except Exception:
            pass
        return self._emulator_label(idx)

    def _emulator_text(self, robot) -> str:
        """机器人绑定的模拟器文本（多个用逗号分隔）。"""
        if not robot.emulator_indexes:
            return "—"
        return ", ".join(self._emulator_label(i) for i in robot.emulator_indexes)

    def _emulator_label(self, idx: int) -> str:
        """设备标签。真机显示为「真机」，模拟器显示为「[索引] 名称」。"""
        em = self.manager.emulator_manager
        name = ""
        is_phone = False
        try:
            inst = em.instances.get(idx) if em is not None else None
            if inst is not None:
                name = inst.name or ""
                is_phone = bool(getattr(inst, "is_phone", False))
        except Exception:
            name = ""
        if is_phone:
            return "[真机] %s" % (name or idx)
        return "[%d] %s" % (idx, name) if name else "[%d]" % idx

    def _on_name_changed(self, robot, text: str) -> None:
        """修改机器人名称。"""
        name = (text or "").strip()
        if not name or name == robot.name:
            return
        robot.name = name
        self.manager.save()
        self._log_info("%s 名称改为 %s" % (robot.name, name))
        self.refresh()

    def _on_project_changed(self, robot, combo) -> None:
        """修改机器人使用的知识库项目。"""
        pid = combo.currentData()
        if not pid or pid == robot.project.id:
            return
        cfg = self.manager.get_project(pid)
        if cfg is None:
            return
        robot.project = cfg
        # 项目变了，规则与策略都要跟着变；重建 loop
        loop = getattr(robot, "_loop", None)
        if loop is not None:
            try:
                loop.stop()
            except Exception:
                pass
            try:
                loop.rules = cfg.build_rules(loop.tiles)
            except Exception:
                pass
        self.manager.save()
        self._log_info("%s 项目切换为 %s" % (robot.name, cfg.name))
        self.refresh()

    def _on_emulator_changed(self, robot, combo) -> None:
        """切换机器人绑定的模拟器（仅停止状态可用）。"""
        if self._is_running(robot):
            self._log_error("%s 正在运行，请先停止再切换模拟器" % robot.name)
            self.refresh()
            return
        new_idx = combo.currentData()
        old_idx = robot.emulator_indexes[0] if robot.emulator_indexes else None
        _was_checker = bool(getattr(robot, "is_checker_only", False))
        if new_idx == "__checker__":
            # **指定为调查员**（用户 12-01）：不绑定设备、只判定
            try:
                self.manager.set_checker(robot.id)
                try:
                    robot.is_checker_only = True
                    # **不能直接 `robot.emulator_indexes = []`**（用户 12-17）：
                    # 那样绕过 `_emulator_owner` 的释放，会留下幽灵占用 →
                    # 别的机器人切到这台设备一直报「已被其他机器人占用」。
                    # 走统一入口。
                    self.manager.set_robot_emulators(robot.id, [])
                except Exception:
                    pass
                self.manager.save()
                self._log_info("%s 已指定为调查员（只判定，不参与对局）"
                               % robot.name)
                self.log_line.emit(
                    robot.id, "INFO",
                    "已指定为调查员（只判定，不参与对局）")
            except Exception as e:
                self._log_error("指定调查员失败：%s" % e)
            self.refresh()
            return
        if _was_checker:
            # 原是调查员 → 现在取消调查员身份
            # **注意**：先不急着移回执行区 —— move_to_exec 要求已绑定
            # 设备，而绑定在下文才设置。这里只清身份标志，
            # 绑定成功后再移回执行区（用户 12-01 实测：
            # 调查员切回模拟器后未参与对局）。
            try:
                robot.is_checker_only = False
                self.manager.set_checker("")
            except Exception:
                pass
        if new_idx == old_idx and not _was_checker:
            return
        if new_idx is None:
            ok = self.manager.set_robot_emulators(robot.id, [])
        else:
            ok = self.manager.set_robot_emulators(robot.id, [int(new_idx)])
        # **原调查员 + 现在绑定了模拟器 → 移回执行区参与对局**
        if ok and _was_checker:
            try:
                if self.manager.move_to_exec(robot.id):
                    self._log_info("%s 已恢复为对战机器人（移回执行区）"
                                   % robot.name)
                else:
                    self._log_error("%s 移回执行区失败（设备不可用？）"
                                    % robot.name)
            except Exception as e:
                self._log_error("%s 移回执行区异常：%s" % (robot.name, e))
        if not ok:
            self._log_error("模拟器 [%s] 已被其他机器人占用" % new_idx)
        else:
            self.manager.save()
            _lbl = ("空（取消绑定）" if new_idx is None
                    else self._emulator_label(new_idx))
            self._log_info("%s 模拟器切换为 %s" % (robot.name, _lbl))
            self.log_line.emit(robot.id, "INFO",
                               "模拟器切换为 %s" % _lbl)
        self.refresh()

    @staticmethod
    def _robot_emulator_index(robot) -> Optional[int]:
        """机器人当前绑定的模拟器索引（无绑定 → None）。"""
        try:
            idxs = list(getattr(robot, "emulator_indexes", None) or [])
            if not idxs:
                return None
            return idxs[0]
        except Exception:
            return None

    def _robot_participates(self, robot) -> bool:
        """该机器人是否参与对局（用户 12-01）。

        **判别依据是"该索引有没有对应的设备实例"**，不是符号——
        真机用的是**负数索引**（-1、-2…），不能把负数一律当"未绑定"。
        未绑定 → instances 里查不到该索引 → 不参与。
        """
        idx = self._robot_emulator_index(robot)
        if idx is None:
            return False
        try:
            em = getattr(self.manager, "emulator_manager", None)
            if em is None:
                return False
            inst = em.instances.get(idx)
            if inst is None:
                return False       # 未绑定（instances 里没有这个索引）
            return True
        except Exception:
            return False

    def _on_global_mode_changed(self, _idx: int = -1) -> None:
        """**全局模式切换**（用户 12-01）：立即应用到所有机器人。

        与原逐台模式不同：全局切换**运行中的机器人也生效**
        （只改标志，不重启线程）。
        """
        mode = self.cmb_global_mode.currentData() or "auto"
        confirm = (mode == "confirm")
        n = 0
        for robot in self.manager.list_robots():
            try:
                # **不再有机器人级 dry-run**（用户 12-01）→ 统一 False
                self.manager.set_robot_dry_run(robot.id, False)
                self.manager.set_robot_confirm_mode(robot.id, confirm)
                n += 1
            except Exception:
                pass
        try:
            self.manager.save()
        except Exception:
            pass
        mode_txt = {"confirm": "人工确认", "auto": "全自动"}.get(mode, mode)
        self._log_info("全局决策模式切换为 %s（%d 个机器人）" % (mode_txt, n))
        try:
            from config.app_config import set as _cfg_set
            _cfg_set("robot.global_mode", mode)
        except Exception:
            pass
        self.refresh()

    def _on_mode_changed(self, robot, combo) -> None:
        """切换机器人模式 dry-run / 全自动（仅停止状态可用）。"""
        if self._is_running(robot):
            self._log_error("%s 正在运行，请先停止再切换模式" % robot.name)
            self.refresh()
            return
        mode = combo.currentData() or "dry"
        dry_run = (mode == "dry")
        confirm = (mode == "confirm")
        if dry_run == bool(robot._dry_run) and confirm == bool(getattr(robot, "confirm_mode", False)):
            return
        self.manager.set_robot_dry_run(robot.id, dry_run)
        self.manager.set_robot_confirm_mode(robot.id, confirm)
        self.manager.save()
        mode_txt = {"dry": "试运行(dry-run)", "confirm": "人工确认", "auto": "全自动"}.get(mode, mode)
        self._log_info("%s 模式切换为 %s" % (robot.name, mode_txt))
        self.log_line.emit(robot.id, "INFO", "模式切换为 %s" % mode_txt)

    def _apply_btn_style(self, btn: QPushButton, robot) -> None:
        running = self._is_running(robot)
        if running:
            if btn.text() != "停止":
                btn.setText("停止")
            btn.setStyleSheet(self.STYLE_STOP)
        else:
            if btn.text() != "启动":
                btn.setText("启动")
            btn.setStyleSheet(self.STYLE_START)

    def _on_toggle(self, robot) -> None:
        if self._is_running(robot):
            # **后台停止，UI 不阻塞**（用户 01-01）
            self._log_info("正在停止 %s…" % robot.name)

            def _done():
                self._log_info("停止 %s" % robot.name)
                self.refresh()

            self._stop_async([robot], on_done=_done)
        else:
            self._start(robot)
            self._log_info("启动 %s" % robot.name)
        # 立即刷新按钮状态（不用等定时器）
        QTimer.singleShot(200, self._refresh_statuses)

    def _sync_project_combo(self) -> None:
        """让全局项目下拉与配置保持一致（外部改动后回填）。"""
        if not hasattr(self, "cmb_project"):
            return
        try:
            from config.app_config import get as _cfg_get
            cur = str(_cfg_get("robot.project_id", "") or "")
            if not cur:
                return
            if self.cmb_project.currentData() == cur:
                return
            pos = self.cmb_project.findData(cur)
            if pos >= 0:
                self.cmb_project.blockSignals(True)
                self.cmb_project.setCurrentIndex(pos)
                self.cmb_project.blockSignals(False)
        except Exception:
            pass

    def _refresh_statuses(self) -> None:
        """轻量刷新：更新机器人区的下拉可用状态、状态列与最后决策列。"""
        # 顺带刷新换三张开关的说明文字（机器人增删/项目变化时要跟着变）
        try:
            self._sync_project_combo()
        except Exception:
            pass
        try:
            self._refresh_exchange_hint()
        except Exception:
            pass
        for row in range(self.robot_table.rowCount()):
            w = self.robot_table.cellWidget(row, 0)
            if not isinstance(w, QLineEdit):
                continue
            robot_id = w.property("robot_id")
            robot = self.manager.get_robot(robot_id)
            if robot is None:
                continue
            running = self._is_running(robot)
            # 运行中禁止切换模拟器（模式列已移除 → 模式是全局的）
            for col in (1,):
                cell = self.robot_table.cellWidget(row, col)
                if isinstance(cell, QComboBox):
                    if cell.isEnabled() == running:
                        cell.setEnabled(not running)
            # **状态列已移除**（用户 12-01）
            # 连接状态列（第2列）：同步当前识别方式连接状态
            try:
                _idx = robot.emulator_indexes[0] if robot.emulator_indexes else None
                _inst = (self.manager.emulator_manager.instances.get(_idx)
                         if _idx is not None else None)
                _serial = getattr(_inst, "serial", None) if _inst else None
                _ct = self._conn_status_text(_serial)
                citem = self.robot_table.item(row, 2)
                if citem is None:
                    citem = QTableWidgetItem(_ct)
                    self.robot_table.setItem(row, 2, citem)
                elif citem.text() != _ct:
                    citem.setText(_ct)
            except Exception:
                pass


    # ------------------------------------------------------------------
    # 日志
    # ------------------------------------------------------------------

    def _log_info(self, msg: str) -> None:
        """面板级提示日志 → 主界面「执行日志」。"""
        self.log_message.emit("info", msg)

    def _log_error(self, msg: str) -> None:
        """面板级错误日志 → 主界面「执行日志」。"""
        self.log_message.emit("error", msg)
