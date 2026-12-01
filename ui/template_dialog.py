import os
import cv2
import time
import json
import logging
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QComboBox,
    QLineEdit, QPushButton, QLabel, QMessageBox, QDoubleSpinBox,
    QGraphicsView, QGraphicsScene, QGraphicsPixmapItem, QGraphicsRectItem,
    QInputDialog, QSizePolicy
)
from PySide6.QtCore import Qt, QRectF, Signal, QPointF
from PySide6.QtGui import QPixmap, QImage, QPen, QColor, QBrush
from core.img_utils import imread, imwrite
from ui.tips import show_tip

logger = logging.getLogger(__name__)


class CropImageView(QGraphicsView):
    crop_changed = Signal(object)

    def __init__(self, parent=None, aspect_ratio=16 / 9):
        super().__init__(parent)
        self._aspect_ratio = aspect_ratio
        self.setMinimumHeight(200)
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self._pixmap_item = QGraphicsPixmapItem()
        self.scene.addItem(self._pixmap_item)
        self._crop_rect = QGraphicsRectItem()
        pen = QPen(QColor("#ff4444"), 2, Qt.DashLine)
        self._crop_rect.setPen(pen)
        self._crop_rect.setBrush(QBrush(QColor(255, 68, 68, 30)))
        self.scene.addItem(self._crop_rect)
        self._crop_rect.setVisible(False)
        self._drag_start = None
        self.setDragMode(QGraphicsView.NoDrag)
        # 水平可拉伸；垂直方向用 Preferred + hasHeightForWidth，
        # 让布局按 width×9/16 计算高度（Fixed 策略不会调用 heightForWidth）
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        if self._aspect_ratio > 0:
            return int(width / self._aspect_ratio)
        return int(width * 9 / 16)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._pixmap_item.pixmap().isNull():
            self.fitInView(self._pixmap_item, Qt.KeepAspectRatio)

    def set_image(self, path):
        if not path or not os.path.exists(path):
            return
        img = imread(path)
        if img is None:
            return
        img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        h, w = img.shape[:2]
        qimg = QImage(img_rgb.data, w, h, w * 3, QImage.Format_RGB888)
        pixmap = QPixmap.fromImage(qimg)
        self._pixmap_item.setPixmap(pixmap)
        self.scene.setSceneRect(0, 0, w, h)
        self.fitInView(self._pixmap_item, Qt.KeepAspectRatio)
        self._crop_rect.setVisible(False)

    def mousePressEvent(self, event):
        if self._pixmap_item.pixmap().isNull():
            return
        scene_pos = self.mapToScene(event.pos())
        if event.button() == Qt.LeftButton:
            self._drag_start = scene_pos
            self._crop_rect.setRect(QRectF(scene_pos, scene_pos))
            self._crop_rect.setVisible(True)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_start is not None:
            scene_pos = self.mapToScene(event.pos())
            rect = QRectF(self._drag_start, scene_pos).normalized()
            self._crop_rect.setRect(rect)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._drag_start is not None:
            self._drag_start = None
            rect = self._crop_rect.rect()
            if rect.width() > 10 and rect.height() > 10:
                self.crop_changed.emit((
                    int(rect.x()), int(rect.y()),
                    int(rect.x() + rect.width()), int(rect.y() + rect.height())
                ))
        super().mouseReleaseEvent(event)

    def get_crop_rect(self):
        rect = self._crop_rect.rect()
        return (int(rect.x()), int(rect.y()),
                int(rect.x() + rect.width()), int(rect.y() + rect.height()))


class TemplateDialog(QDialog):
    template_saved = Signal(str, str, str)

    def __init__(self, template_manager, screenshot_service, emulator_manager,
                 edit_template=None, parent=None):
        super().__init__(parent)
        self.tm = template_manager
        self.ss = screenshot_service
        self.em = emulator_manager
        self.edit_template = edit_template
        self.current_screenshot = None
        self._crop_rect = None
        self._crop_image_path = None

        if edit_template:
            self.setWindowTitle("编辑模板")
        else:
            self.setWindowTitle("新增模板")
        self.setMinimumSize(1350, 975)
        self._init_ui()
        if edit_template:
            self._load_template(edit_template)
        else:
            self._restore_last_settings()

    def _get_settings_path(self):
        from config.app_config import full_path
        return full_path("template_last_settings.json")

    def _restore_last_settings(self):
        path = self._get_settings_path()
        if not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                s = json.load(f)
        except (json.JSONDecodeError, OSError):
            return
        cat1 = s.get("category1", "")
        if cat1:
            idx1 = self.cat1_combo.findText(cat1)
            if idx1 >= 0:
                self.cat1_combo.setCurrentIndex(idx1)
        cat2 = s.get("category2", "")
        if cat2:
            self._populate_cat2()
            idx2 = self.cat2_combo.findText(cat2)
            if idx2 >= 0:
                self.cat2_combo.setCurrentIndex(idx2)
        cat3 = s.get("category3", "")
        self._populate_cat3()
        if cat3:
            idx3 = self.cat3_combo.findText(cat3)
            if idx3 >= 0:
                self.cat3_combo.setCurrentIndex(idx3)
        cat4 = s.get("category4", "")
        self._populate_cat4()
        if cat4:
            idx4 = self.cat4_combo.findText(cat4)
            if idx4 >= 0:
                self.cat4_combo.setCurrentIndex(idx4)
        name = s.get("name", "")
        if name:
            self.name_edit.setText(name)
        keyword = s.get("keyword", "")
        if keyword:
            self.keyword_edit.setText(keyword)
        threshold = s.get("threshold", 0.8)
        self.threshold_spin.setValue(float(threshold))
        emu_idx = s.get("emulator_index")
        if emu_idx is not None:
            for i in range(self.emu_combo.count()):
                if self.emu_combo.itemData(i) == emu_idx:
                    self.emu_combo.setCurrentIndex(i)
                    break

    def _save_last_settings(self):
        cat3 = self.cat3_combo.currentText()
        cat4 = self.cat4_combo.currentText()
        if cat3 == "（空）":
            cat3 = ""
        if cat4 == "（空）":
            cat4 = ""
        s = {
            "category1": self.cat1_combo.currentText(),
            "category2": self.cat2_combo.currentText(),
            "category3": cat3,
            "category4": cat4,
            "name": self.name_edit.text().strip(),
            "keyword": self.keyword_edit.text().strip(),
            "threshold": self.threshold_spin.value(),
            "emulator_index": self.emu_combo.currentData(),
        }
        path = self._get_settings_path()
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(s, f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def _init_ui(self):
        main_layout = QHBoxLayout(self)

        # 左：表单（类型1-4、名称、关键字、阈值）
        left = QVBoxLayout()
        form = QFormLayout()

        self.cat1_combo = QComboBox()
        self._populate_cat1()
        self.cat1_combo.currentIndexChanged.connect(self._on_cat1_changed)
        form.addRow("类型1:", self.cat1_combo)

        self.cat2_combo = QComboBox()
        self._populate_cat2()
        self.cat2_combo.currentIndexChanged.connect(self._on_cat2_changed)
        form.addRow("类型2:", self.cat2_combo)

        self.cat3_combo = QComboBox()
        self._populate_cat3()
        self.cat3_combo.currentIndexChanged.connect(self._on_cat3_changed)
        form.addRow("类型3:", self.cat3_combo)

        self.cat4_combo = QComboBox()
        self._populate_cat4()
        form.addRow("类型4:", self.cat4_combo)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("模板名称（文件名）")
        form.addRow("名称:", self.name_edit)

        self.keyword_edit = QLineEdit()
        self.keyword_edit.setPlaceholderText("用于脚本生成时匹配，多个关键字用「、」隔开，如：绵阳麻将桌子、绵阳桌")
        form.addRow("关键字:", self.keyword_edit)

        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setRange(0.3, 1.0)
        self.threshold_spin.setSingleStep(0.05)
        self.threshold_spin.setValue(0.8)
        self.threshold_spin.setDecimals(2)
        form.addRow("匹配阈值:", self.threshold_spin)

        left.addLayout(form)
        left.addStretch()

        # 右：模拟器及以下
        right = QVBoxLayout()

        emu_row = QHBoxLayout()
        emu_row.addWidget(QLabel("模拟器:"))
        self.emu_combo = QComboBox()
        self.emu_combo.addItem("- 选择模拟器 -", None)
        self._refresh_emu_list()
        emu_row.addWidget(self.emu_combo)
        self.shot_btn = QPushButton("截图")
        self.shot_btn.clicked.connect(self._take_screenshot)
        emu_row.addWidget(self.shot_btn)
        right.addLayout(emu_row)

        right.addWidget(QLabel("截图预览（鼠标拖拽选择模板区域）:"))
        self.crop_view = CropImageView()
        self.crop_view.crop_changed.connect(self._on_crop_changed)
        right.addWidget(self.crop_view)

        self.crop_btn = QPushButton("确认裁剪")
        self.crop_btn.clicked.connect(self._crop_region)
        self.crop_btn.setEnabled(False)
        right.addWidget(self.crop_btn)

        preview_row = QHBoxLayout()
        preview_row.addWidget(QLabel("模板预览:"))
        self.preview_label = QLabel("未裁剪")
        self.preview_label.setMinimumHeight(80)
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setStyleSheet("background: #0a0a15; border: 1px solid #333; border-radius: 4px;")
        preview_row.addWidget(self.preview_label)
        right.addLayout(preview_row)

        save_row = QHBoxLayout()
        save_row.addStretch()
        self.save_btn = QPushButton("保存模板" if not self.edit_template else "保存修改")
        self.save_btn.clicked.connect(self._save)
        save_row.addWidget(self.save_btn)
        right.addLayout(save_row)

        main_layout.addLayout(left, 1)
        main_layout.addLayout(right, 2)

    def _refresh_emu_list(self):
        current_data = self.emu_combo.currentData()
        self.emu_combo.clear()
        self.emu_combo.addItem("- 选择模拟器 -", None)
        for inst in self.em.instances.values():
            if inst.connected:
                self.emu_combo.addItem(f"[{inst.index}] {inst.name}", inst.index)
        for i in range(self.emu_combo.count()):
            if self.emu_combo.itemData(i) == current_data:
                self.emu_combo.setCurrentIndex(i)
                break

    def _populate_cat1(self):
        current = self.cat1_combo.currentText()
        self.cat1_combo.clear()
        cat1_list = self.tm.get_all_category1()
        self.cat1_combo.addItems(cat1_list)
        if current:
            idx = self.cat1_combo.findText(current)
            if idx >= 0:
                self.cat1_combo.setCurrentIndex(idx)

    def _populate_cat2(self):
        cat1 = self.cat1_combo.currentText()
        current = self.cat2_combo.currentText()
        self.cat2_combo.clear()
        cat2_list = self.tm.get_all_category2(cat1)
        self.cat2_combo.addItems(cat2_list)
        if current:
            idx = self.cat2_combo.findText(current)
            if idx >= 0:
                self.cat2_combo.setCurrentIndex(idx)

    def _on_cat1_changed(self):
        self._populate_cat2()

    def _on_cat2_changed(self):
        self._populate_cat3()

    def _on_cat3_changed(self):
        self._populate_cat4()

    def _populate_cat3(self):
        cat1 = self.cat1_combo.currentText()
        cat2 = self.cat2_combo.currentText()
        current = self.cat3_combo.currentText() if hasattr(self, 'cat3_combo') else ""
        self.cat3_combo.clear()
        self.cat3_combo.addItem("（空）", "")
        cat3_list = self.tm.get_all_category3(cat1, cat2) if cat1 and cat2 else []
        self.cat3_combo.addItems(cat3_list)
        if current:
            idx = self.cat3_combo.findText(current)
            if idx >= 0:
                self.cat3_combo.setCurrentIndex(idx)

    def _populate_cat4(self):
        cat1 = self.cat1_combo.currentText()
        cat2 = self.cat2_combo.currentText()
        cat3 = self.cat3_combo.currentText() if hasattr(self, 'cat3_combo') else ""
        if cat3 == "（空）":
            cat3 = ""
        current = self.cat4_combo.currentText() if hasattr(self, 'cat4_combo') else ""
        self.cat4_combo.clear()
        self.cat4_combo.addItem("（空）", "")
        if cat3:
            cat4_list = self.tm.get_all_category4(cat1, cat2, cat3) if cat1 and cat2 and cat3 else []
            self.cat4_combo.addItems(cat4_list)
        if current:
            idx = self.cat4_combo.findText(current)
            if idx >= 0:
                self.cat4_combo.setCurrentIndex(idx)

    def _add_category3(self):
        cat1 = self.cat1_combo.currentText()
        cat2 = self.cat2_combo.currentText()
        if not cat1 or not cat2:
            show_tip(self, "请先选择类型1和类型2")
            return
        cn_name, ok = QInputDialog.getText(self, "新增类型3", "请输入类型3名称（中文）：")
        if not ok or not cn_name.strip():
            return
        cn_name = cn_name.strip()
        try:
            en_name = self.tm.add_category3(cat1, cat2, cn_name)
        except Exception as e:
            show_tip(self, f"新增类型3失败: {e}")
            return
        self._populate_cat3()
        idx = self.cat3_combo.findText(cn_name)
        if idx >= 0:
            self.cat3_combo.setCurrentIndex(idx)
        show_tip(self, f"已新增类型3: {cn_name}")

    def _add_category4(self):
        cat1 = self.cat1_combo.currentText()
        cat2 = self.cat2_combo.currentText()
        cat3 = self.cat3_combo.currentText()
        if cat3 == "（空）":
            cat3 = ""
        if not cat1 or not cat2 or not cat3:
            show_tip(self, "请先选择类型1、类型2和类型3")
            return
        cn_name, ok = QInputDialog.getText(self, "新增类型4", "请输入类型4名称（中文）：")
        if not ok or not cn_name.strip():
            return
        cn_name = cn_name.strip()
        try:
            en_name = self.tm.add_category4(cat1, cat2, cat3, cn_name)
        except Exception as e:
            show_tip(self, f"新增类型4失败: {e}")
            return
        self._populate_cat4()
        idx = self.cat4_combo.findText(cn_name)
        if idx >= 0:
            self.cat4_combo.setCurrentIndex(idx)
        show_tip(self, f"已新增类型4: {cn_name}")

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
        self._populate_cat1()
        idx = self.cat1_combo.findText(cn_name)
        if idx >= 0:
            self.cat1_combo.setCurrentIndex(idx)
        show_tip(self, f"已新增类型1: {cn_name}")

    def _add_category2(self):
        cat1 = self.cat1_combo.currentText()
        if not cat1:
            return
        cn_name, ok = QInputDialog.getText(self, "新增类型2", "请输入类型2名称（中文）：")
        if not ok or not cn_name.strip():
            return
        cn_name = cn_name.strip()
        try:
            en_name = self.tm.add_category2(cat1, cn_name)
        except Exception as e:
            show_tip(self, f"新增类型2失败: {e}")
            return
        self._populate_cat2()
        idx = self.cat2_combo.findText(cn_name)
        if idx >= 0:
            self.cat2_combo.setCurrentIndex(idx)
        show_tip(self, f"已新增类型2: {cn_name}")

    def _load_template(self, tpl_info):
        cat1 = tpl_info.get("category1", "公共")
        cat2 = tpl_info.get("category2", "公共")
        cat3 = tpl_info.get("category3", "")
        cat4 = tpl_info.get("category4", "")
        name = tpl_info.get("name", "")
        keyword = tpl_info.get("keyword", name)
        threshold = tpl_info.get("threshold", 0.8)
        path = tpl_info.get("path", "")

        idx1 = self.cat1_combo.findText(cat1)
        if idx1 >= 0:
            self.cat1_combo.setCurrentIndex(idx1)
        self._populate_cat2()
        idx2 = self.cat2_combo.findText(cat2)
        if idx2 >= 0:
            self.cat2_combo.setCurrentIndex(idx2)
        self._populate_cat3()
        if cat3:
            idx3 = self.cat3_combo.findText(cat3)
            if idx3 >= 0:
                self.cat3_combo.setCurrentIndex(idx3)
        else:
            self.cat3_combo.setCurrentIndex(0)
        self._populate_cat4()
        if cat4:
            idx4 = self.cat4_combo.findText(cat4)
            if idx4 >= 0:
                self.cat4_combo.setCurrentIndex(idx4)
        else:
            self.cat4_combo.setCurrentIndex(0)
        self.name_edit.setText(name)
        self.keyword_edit.setText(keyword)
        self.threshold_spin.setValue(float(threshold))

        if path and os.path.exists(path):
            self.crop_view.set_image(path)
            self._crop_image_path = path
            img = imread(path)
            if img is not None:
                img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                h, w = img_rgb.shape[:2]
                qimg = QImage(img_rgb.data, w, h, w * 3, QImage.Format_RGB888)
                pixmap = QPixmap.fromImage(qimg)
                self.preview_label.setPixmap(
                    pixmap.scaled(200, 80, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
            self.crop_btn.setEnabled(True)

    def _take_screenshot(self):
        em_idx = self.emu_combo.currentData()
        if em_idx is None:
            show_tip(self, "请先选择模拟器")
            return
        inst = self.em.instances.get(em_idx)
        if not inst:
            return
        shot_path = self.ss.take_screenshot(inst.serial, emulator_index=em_idx)
        if not shot_path:
            show_tip(self, "截图失败")
            return
        self.current_screenshot = shot_path
        self.crop_view.set_image(shot_path)
        self.crop_btn.setEnabled(True)

    def _on_crop_changed(self, rect):
        self._crop_rect = rect

    def _crop_region(self):
        if self.current_screenshot and self._crop_rect:
            source = self.current_screenshot
            cropped = self.tm.crop_template(source, self._crop_rect)
        elif self._crop_image_path and self._crop_rect:
            source = self._crop_image_path
            cropped = self.tm.crop_template(source, self._crop_rect)
        else:
            return
        if cropped is None:
            return

        cache_dir = os.path.join(os.path.dirname(self._crop_image_path or self.current_screenshot or ""), "crops")
        if not cache_dir or cache_dir == "\\crops":
            from config.app_config import full_path
            cache_dir = full_path("screenshots/crops")
        os.makedirs(cache_dir, exist_ok=True)
        temp_path = os.path.join(cache_dir, f"crop_{int(time.time())}.png")
        imwrite(temp_path, cropped)

        img_rgb = cv2.cvtColor(cropped, cv2.COLOR_BGR2RGB)
        h, w = img_rgb.shape[:2]
        qimg = QImage(img_rgb.data, w, h, w * 3, QImage.Format_RGB888)
        pixmap = QPixmap.fromImage(qimg)
        self.preview_label.setPixmap(pixmap.scaled(200, 80, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self._crop_image_path = temp_path

    def _save(self):
        cat1 = self.cat1_combo.currentText()
        cat2 = self.cat2_combo.currentText()
        cat3 = self.cat3_combo.currentText()
        cat4 = self.cat4_combo.currentText()
        if cat3 == "（空）":
            cat3 = ""
        if cat4 == "（空）" or not cat3:
            cat4 = ""
        name = self.name_edit.text().strip()
        keyword = self.keyword_edit.text().strip() or name
        threshold = self.threshold_spin.value()

        if not name:
            show_tip(self, "请输入模板名称")
            return
        if not self._crop_image_path:
            show_tip(self, "请先截图并裁剪模板区域")
            return

        if self.edit_template:
            old_info = self.edit_template
            old_cats = [old_info.get("category1", ""), old_info.get("category2", ""),
                        old_info.get("category3", ""), old_info.get("category4", "")]
            old_key = "/".join([c for c in old_cats if c] + [old_info.get("name", "")])
            result = self.tm.update_template(
                old_key, cat1, cat2, name,
                image_path=self._crop_image_path,
                threshold=threshold,
                keyword=keyword,
                category3=cat3,
                category4=cat4
            )
        else:
            result = self.tm.save_template(cat1, cat2, name, self._crop_image_path,
                                             threshold=threshold, keyword=keyword,
                                             category3=cat3, category4=cat4)
            if result["status"] == "exists":
                reply = QMessageBox.question(
                    self, "模板已存在",
                    f"模板\"{name}\"已存在，是否覆盖？",
                    QMessageBox.Yes | QMessageBox.No
                )
                if reply == QMessageBox.Yes:
                    result = self.tm.save_template(cat1, cat2, name, self._crop_image_path,
                                                     overwrite=True, threshold=threshold, keyword=keyword,
                                                     category3=cat3, category4=cat4)
                else:
                    show_tip(self, "保存失败，请重新命名")
                    return

        if result["status"] == "saved":
            self.template_saved.emit(cat1, cat2, name)
            self._save_last_settings()
            show_tip(self, "模板已保存")
            self.accept()
        else:
            show_tip(self, f"保存失败: {result.get('msg', '')}")
