# -*- coding: utf-8 -*-
"""识别区域设置对话框：
用户在模拟器截图上用鼠标框选"庄"字等标识所在的区域并命名（如"庄"/"闲1"），
保存到 app_config.json 的 ui.role_regions，供 bind_role 步骤按区域绑定角色。
"""
import os
import json
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QMessageBox, QComboBox, QInputDialog, QListWidget, QListWidgetItem,
    QLineEdit,
)
from PySide6.QtCore import Qt, Signal
from ui.template_dialog import CropImageView
from ui.tips import show_tip


class RoleRegionDialog(QDialog):
    regions_saved = Signal()

    def __init__(self, template_manager, screenshot_service, emulator_manager, parent=None):
        super().__init__(parent)
        self.tm = template_manager
        self.ss = screenshot_service
        self.em = emulator_manager
        self.current_shot = None
        self._last_region = None

        self.setWindowTitle("识别区域设置")
        self.setMinimumSize(720, 640)

        layout = QVBoxLayout(self)

        # 顶部：选模拟器 + 截图
        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("模拟器:"))
        self.emu_combo = QComboBox()
        self._refresh_emu_list()
        top_row.addWidget(self.emu_combo, 1)
        self.shot_btn = QPushButton("截图")
        self.shot_btn.clicked.connect(self._take_screenshot)
        top_row.addWidget(self.shot_btn)
        layout.addLayout(top_row)

        layout.addWidget(QLabel("在下方截图上用鼠标拖拽框选标识区域（如“庄”字），然后命名保存："))

        self.crop_view = CropImageView()
        self.crop_view.crop_changed.connect(self._on_crop_changed)
        layout.addWidget(self.crop_view)

        # 保存区域按钮
        save_row = QHBoxLayout()
        self.save_btn = QPushButton("保存选中区域")
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self._save_region)
        save_row.addStretch()
        save_row.addWidget(self.save_btn)
        layout.addLayout(save_row)

        # 已保存区域列表
        layout.addWidget(QLabel("已保存的识别区域（角色 → 坐标）："))
        self.region_list = QListWidget()
        self.region_list.setMinimumHeight(100)
        layout.addWidget(self.region_list)

        list_row = QHBoxLayout()
        self.del_btn = QPushButton("删除选中")
        self.del_btn.clicked.connect(self._delete_region)
        self.clear_btn = QPushButton("清空全部")
        self.clear_btn.clicked.connect(self._clear_regions)
        list_row.addWidget(self.del_btn)
        list_row.addWidget(self.clear_btn)
        list_row.addStretch()
        layout.addLayout(list_row)

        close_row = QHBoxLayout()
        close_row.addStretch()
        close_btn = QPushButton("完成")
        close_btn.clicked.connect(self.accept)
        close_row.addWidget(close_btn)
        layout.addLayout(close_row)

        self._reload_region_list()

    def _refresh_emu_list(self):
        self.emu_combo.clear()
        self.emu_combo.addItem("- 选择模拟器 -", None)
        for inst in self.em.instances.values():
            if inst.connected:
                self.emu_combo.addItem(f"[{inst.index}] {inst.name}", inst.index)

    def _take_screenshot(self):
        em_idx = self.emu_combo.currentData()
        if em_idx is None:
            show_tip(self, "请先选择一台已连接的模拟器")
            return
        inst = self.em.instances.get(em_idx)
        if not inst:
            return
        try:
            display_id = self.em.refresh_display_id(em_idx)
        except Exception:
            display_id = None
        shot_path = self.ss.take_screenshot(inst.serial, display_id, emulator_index=em_idx)
        if not shot_path:
            show_tip(self, "截图失败")
            return
        self.current_shot = shot_path
        self.crop_view.set_image(shot_path)
        self.save_btn.setEnabled(True)
        show_tip(self, "截图成功，请在画面上框选区域")

    def _on_crop_changed(self, rect):
        self._last_region = list(rect)

    def _load_regions(self):
        try:
            from config.app_config import get
            return get("ui.role_regions") or {}
        except Exception:
            return {}

    def _save_regions(self, regions):
        try:
            from config.app_config import set_val
            set_val("ui.role_regions", regions)
        except Exception:
            pass

    def _reload_region_list(self):
        self.region_list.clear()
        regions = self._load_regions()
        for name, coords in sorted(regions.items()):
            item = QListWidgetItem(f"{name}  →  [{', '.join(str(c) for c in coords)}]")
            item.setData(Qt.UserRole, name)
            self.region_list.addItem(item)

    def _save_region(self):
        if not self._last_region:
            show_tip(self, "请先在画面上框选一个区域")
            return
        # 提供角色预设（含"摸牌"/"出牌"分别供 draw_card / touch 出牌步骤使用）
        presets = ["庄", "闲1", "闲2", "摸牌", "出牌"]
        name, ok = QInputDialog.getItem(
            self, "区域名称",
            "请选择或输入该区域对应的角色名（如：庄 / 闲1 / 摸牌 / 出牌）：",
            presets, 0, True)
        if not ok or not name.strip():
            return
        name = name.strip()
        regions = self._load_regions()
        regions[name] = self._last_region
        self._save_regions(regions)
        self._reload_region_list()
        self.regions_saved.emit()
        show_tip(self, f"已保存区域 [{name}]")

    def _delete_region(self):
        item = self.region_list.currentItem()
        if not item:
            return
        name = item.data(Qt.UserRole)
        regions = self._load_regions()
        if name in regions:
            del regions[name]
        self._save_regions(regions)
        self._reload_region_list()
        self.regions_saved.emit()

    def _clear_regions(self):
        reply = QMessageBox.question(self, "确认", "确定清空所有识别区域？")
        if reply != QMessageBox.Yes:
            return
        self._save_regions({})
        self._reload_region_list()
        self.regions_saved.emit()