import time
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QListWidget, QListWidgetItem,
    QWidget, QSplitter
)
from PySide6.QtCore import Qt, Signal
from services.script_engine import Task
from ui.tips import show_tip


class TaskDialog(QDialog):
    task_saved = Signal()

    def __init__(self, script_engine, task_engine=None, edit_task=None, parent=None):
        super().__init__(parent)
        self.se = script_engine
        self.te = task_engine
        self.edit_task = edit_task

        if edit_task:
            self.setWindowTitle("编辑任务")
        else:
            self.setWindowTitle("新增任务")
        self.setMinimumSize(600, 500)

        self._selected_scripts = []
        self._init_ui()
        if edit_task:
            self._load_task(edit_task)

    def _init_ui(self):
        layout = QVBoxLayout(self)

        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("任务名称:"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("任务名称")
        if not self.edit_task:
            self.name_edit.setText("任务_" + time.strftime("%Y%m%d_%H%M%S"))
        name_row.addWidget(self.name_edit)
        layout.addLayout(name_row)

        splitter = QSplitter(Qt.Horizontal)

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(QLabel("可选脚本:"))
        self.avail_list = QListWidget()
        self.avail_list.doubleClicked.connect(self._add_script)
        left_layout.addWidget(self.avail_list)
        splitter.addWidget(left_widget)

        mid_widget = QWidget()
        mid_layout = QVBoxLayout(mid_widget)
        mid_layout.setContentsMargins(0, 0, 0, 0)
        mid_layout.addStretch()
        self.add_btn = QPushButton("→")
        self.add_btn.setFixedWidth(40)
        self.add_btn.clicked.connect(self._add_script)
        self.remove_btn = QPushButton("←")
        self.remove_btn.setFixedWidth(40)
        self.remove_btn.clicked.connect(self._remove_script)
        self.up_btn = QPushButton("↑")
        self.up_btn.setFixedWidth(40)
        self.up_btn.clicked.connect(self._move_up)
        self.down_btn = QPushButton("↓")
        self.down_btn.setFixedWidth(40)
        self.down_btn.clicked.connect(self._move_down)
        mid_layout.addWidget(self.add_btn)
        mid_layout.addWidget(self.remove_btn)
        mid_layout.addWidget(self.up_btn)
        mid_layout.addWidget(self.down_btn)
        mid_layout.addStretch()
        splitter.addWidget(mid_widget)

        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(QLabel("已选脚本（按顺序执行）:"))
        self.selected_list = QListWidget()
        right_layout.addWidget(self.selected_list)
        splitter.addWidget(right_widget)

        splitter.setSizes([250, 50, 250])
        layout.addWidget(splitter)

        btn_row = QHBoxLayout()
        self.save_btn = QPushButton("保存")
        self.save_btn.clicked.connect(self._save)
        btn_row.addStretch()
        btn_row.addWidget(self.save_btn)
        layout.addLayout(btn_row)

        self._refresh_available()

    def _refresh_available(self):
        self.avail_list.clear()
        scripts = self.se.list_scripts()
        for s in scripts:
            stype = getattr(s, 'script_type', 'normal')
            type_label = "通用" if stype == "general" else "普通"
            item = QListWidgetItem(f"[{type_label}] {s.name}")
            item.setData(Qt.UserRole, s.name)
            self.avail_list.addItem(item)

    def _add_script(self):
        item = self.avail_list.currentItem()
        if not item:
            return
        name = item.data(Qt.UserRole)
        self._selected_scripts.append(name)
        self._refresh_selected()

    def _remove_script(self):
        row = self.selected_list.currentRow()
        if row < 0:
            return
        del self._selected_scripts[row]
        self._refresh_selected()

    def _move_up(self):
        row = self.selected_list.currentRow()
        if row <= 0:
            return
        self._selected_scripts[row - 1], self._selected_scripts[row] = \
            self._selected_scripts[row], self._selected_scripts[row - 1]
        self._refresh_selected()
        self.selected_list.setCurrentRow(row - 1)

    def _move_down(self):
        row = self.selected_list.currentRow()
        if row < 0 or row >= len(self._selected_scripts) - 1:
            return
        self._selected_scripts[row + 1], self._selected_scripts[row] = \
            self._selected_scripts[row], self._selected_scripts[row + 1]
        self._refresh_selected()
        self.selected_list.setCurrentRow(row + 1)

    def _refresh_selected(self):
        self.selected_list.clear()
        for i, name in enumerate(self._selected_scripts):
            item = QListWidgetItem(f"{i + 1}. {name}")
            self.selected_list.addItem(item)

    def _load_task(self, task):
        self.name_edit.setText(task.name)
        self._selected_scripts = list(task.script_names)
        self._refresh_selected()

    def _save(self):
        name = self.name_edit.text().strip()
        if not name:
            show_tip(self, "请输入任务名称")
            return
        if not self._selected_scripts:
            show_tip(self, "请至少选择一个脚本")
            return

        task = Task(name, list(self._selected_scripts))

        if self.edit_task and self.te:
            old_name = self.edit_task.name
            path = self.te.update_task(old_name, task)
        elif self.te:
            path = self.te.save_task(task)
        else:
            path = None

        if path:
            show_tip(self, "任务已保存")
            self.task_saved.emit()
            self.accept()
        else:
            show_tip(self, "保存失败")
