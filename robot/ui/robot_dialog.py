# -*- coding: utf-8 -*-
"""RobotDialog：机器人编辑对话框（新建 / 修改）。

模拟器分配改为下拉列表（QListWidget，多行显示 + 多选），
与主窗口的模拟器列表格式一致："[idx] 名称 | 状态 ●/○ 已连接"。
默认只显示"未分配给其他机器人"的可用模拟器；已被占用的用红色标注。
"""
from typing import Optional, List

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLabel, QLineEdit, QComboBox, QCheckBox,
    QListWidget, QListWidgetItem, QPushButton,
    QDialogButtonBox, QSizePolicy, QMessageBox,
)

try:
    from config import themes
    _HAS_THEMES = True
except Exception:
    _HAS_THEMES = False


def _theme_color(name: str, default: str = "#888") -> str:
    if _HAS_THEMES:
        try:
            return themes.color(name)
        except Exception:
            return default
    return default


class RobotDialog(QDialog):
    """机器人编辑对话框。

    用法：
        dlg = RobotDialog(self, manager)   # manager 是 RobotManager 实例
        if dlg.exec_() == QDialog.Accepted:
            data = dlg.result_data()
            # data = {"name":..., "project_id":..., "emulator_indexes":[1,2], "dry_run":True}
    """

    def __init__(self,
                 parent,
                 project_ids: List[str],
                 project_names: Optional[List[str]] = None,
                 emulator_manager=None,
                 manager=None,
                 title: str = "新建机器人",
                 initial: Optional[dict] = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(480)
        self.project_ids = list(project_ids)
        self.project_names = list(project_names) if project_names else list(project_ids)
        self.emulator_manager = emulator_manager
        self.manager = manager  # RobotManager（用于查询"已被占用"的模拟器）
        self._initial = initial or {}
        self._emu_data = []  # [(index, name, connected, state)]
        self._result = None

        self._build_ui()
        self._populate_emulators()
        self._fill_initial()

    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        v = QVBoxLayout(self)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例如：测试机器人A")
        form.addRow("机器人名称：", self.name_edit)


        # **dry-run 模式已移除**（用户 12-01）：决策模式改为全局
        # （人工确认 / 全自动），新机器人跟随全局设置。


        _hint = QLabel("不勾选 dry-run 时，机器人每次出牌前会弹窗显示决策与原因，"
                       "可补充决策后再执行。")
        _hint.setWordWrap(True)
        _hint.setStyleSheet("color:#666;font-size:11px;padding-left:4px;")
        form.addRow("", _hint)

        v.addLayout(form)

        # 模拟器下拉列表
        emu_header = QHBoxLayout()
        emu_label = QLabel("分配模拟器：")
        emu_header.addWidget(emu_label)
        emu_header.addStretch(1)
        hint = QLabel("Ctrl/Cmd 多选；未被占用才能勾选")
        hint.setStyleSheet("color: #888; font-size: 11px;")
        emu_header.addWidget(hint)
        v.addLayout(emu_header)

        self.emu_list = QListWidget()
        self.emu_list.setSelectionMode(QListWidget.MultiSelection)
        self.emu_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.emu_list.setMinimumHeight(160)
        v.addWidget(self.emu_list, 1)

        # 底部提示
        tip = QLabel(
            "知识库路径：E:\\Test_project\\knowledge base\\\n"
            "结构化规则：robot\\knowledge_base\\projects\\<id>.json"
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #888; font-size: 11px; padding: 4px 0;")
        v.addWidget(tip)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)

    # ------------------------------------------------------------------

    def _populate_emulators(self) -> None:
        """从 emulator_manager 拉取实例列表填下拉列表。"""
        self.emu_list.clear()
        self._emu_data = []

        instances = []
        if self.emulator_manager is not None:
            try:
                instances = list(self.emulator_manager.instances.values())
            except Exception:
                instances = []

        # 主窗口刷新后会有最新实例；否则尝试 refresh
        if not instances and self.emulator_manager is not None and hasattr(self.emulator_manager, "refresh"):
            try:
                instances = self.emulator_manager.refresh() or []
            except Exception:
                instances = []

        occupied = set()
        if self.manager is not None:
            for r in self.manager.list_robots():
                occupied.update(r.emulator_indexes)

        for inst in instances:
            index = inst.index
            name = getattr(inst, "name", "") or ""
            state = getattr(inst, "state", "") or ""
            connected = bool(getattr(inst, "connected", False))
            running = (state == "start_finished") or connected
            if running:
                status = "运行中" if running else (state or "")
            else:
                status = state or ""
            conn_text = "● 已连接" if connected else "○ 未连接"
            occ_text = " [已分配]" if index in occupied else ""
            row_text = "[%s] %s  |  %s  %s%s" % (index, name, status, conn_text, occ_text)
            item = QListWidgetItem(row_text)
            item.setData(Qt.UserRole, index)
            item.setData(Qt.UserRole + 1, name)
            item.setData(Qt.UserRole + 2, connected)
            item.setSizeHint(self._size_hint())

            if index in occupied:
                item.setForeground(QColor(Qt.red))
            elif connected:
                item.setForeground(QColor(_theme_color("emu_conn", "#3CB371")))
            else:
                item.setForeground(QColor(_theme_color("emu_disconn", "#888888")))

            # 若对话框是"修改"模式，且该机器人原本已持有此模拟器，允许预选
            if self._initial.get("emulator_indexes"):
                if index in self._initial["emulator_indexes"]:
                    item.setSelected(True)
            self.emu_list.addItem(item)

        if not instances:
            empty = QLabel("（无可用模拟器，请先在主窗口「刷新」或连接 MuMu 实例）")
            empty.setStyleSheet("color: #888; padding: 12px; text-align: center;")
            self.emu_list.addItem("")
            self.emu_list.setCurrentItem(self.emu_list.item(0))

    @staticmethod
    def _size_hint():
        from PySide6.QtCore import QSize
        return QSize(0, 36)

    # ------------------------------------------------------------------

    def _fill_initial(self) -> None:
        if "name" in self._initial:
            self.name_edit.setText(self._initial["name"])
        # 项目/知识库已改为机器人区左下角的全局设置，新建对话框不再选项目，
        # 新建的机器人直接采用当前全局项目。


    # ------------------------------------------------------------------

    def _on_accept(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            self.name_edit.setFocus()
            return
        # 项目由机器人区左下角的全局下拉决定（不再在对话框里选）
        pid = ""
        try:
            from config.app_config import get as _cfg_get
            pid = str(_cfg_get("robot.project_id", "") or "")
        except Exception:
            pid = ""
        if not pid:
            # 没有全局设置时退回第一个可用项目，避免无法创建
            pid = self.project_ids[0] if self.project_ids else ""
        if not pid:
            QMessageBox.warning(self, "无法创建", "未找到可用的知识库项目")
            return

        selected = []
        for item in self.emu_list.selectedItems():
            idx = item.data(Qt.UserRole)
            if idx is not None:
                selected.append(int(idx))

        self._result = {
            "name": name,
            "project_id": pid,
            "emulator_indexes": selected,
            "dry_run": False,      # 已移除（用户 12-01）
        }
        self.accept()

    def result_data(self) -> Optional[dict]:
        return self._result
