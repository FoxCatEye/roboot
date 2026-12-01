# -*- coding: utf-8 -*-
"""脚本编辑图片粘贴支持：

- ImagePasteTextEdit：QPlainTextEdit 子类，Ctrl+V 时检测剪贴板图片，
  自动保存到 scripts/_images/ 并在文本中插入 [图N] 标记
- ThumbnailStrip：水平滚动缩略图条，显示当前步骤的图片预览
- PasteManager：管理图片缓存目录、命名、保存、清理
"""
import os
import shutil
import time
from pathlib import Path

from PySide6.QtWidgets import (
    QPlainTextEdit, QWidget, QHBoxLayout, QLabel,
    QScrollArea, QSizePolicy, QMenu, QApplication,
)
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QPixmap, QImage, QClipboard, QIcon


class PasteManager:
    """管理粘贴图片的保存目录和命名。"""

    # scripts/_images/ 目录（脚本图片的永久存放位置）
    IMAGES_DIR = Path("scripts") / "_images"

    def __init__(self, base_dir=None):
        """base_dir: 项目根目录，默认取 cwd。"""
        self.base_dir = Path(base_dir) if base_dir else Path.cwd()
        self.cache_dir = self.base_dir / "_scratch" / "paste_cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.images_dir = self.base_dir / self.IMAGES_DIR
        self.images_dir.mkdir(parents=True, exist_ok=True)

    def save_pasted_image(self, pixmap: QPixmap, prefix="paste") -> str:
        """保存剪贴板图片到缓存目录，返回相对路径。"""
        ts = int(time.time() * 1000)
        fname = f"{prefix}_{ts}_{os.getpid() % 10000:04d}.png"
        fpath = self.cache_dir / fname
        pixmap.save(str(fpath), "PNG")
        return str(fpath)

    def promote(self, cache_paths: list[str]) -> list[str]:
        """将缓存中的图片复制到 scripts/_images/，返回永久相对路径列表。"""
        promoted = []
        for cp in cache_paths:
            cp = Path(cp)
            if not cp.exists():
                continue
            ts = int(time.time() * 1000)
            new_name = f"{cp.stem}_{ts % 100000:05d}.png"
            new_path = self.images_dir / new_name
            shutil.copy2(cp, new_path)
            promoted.append(str(self.IMAGES_DIR / new_name))
        return promoted

    def cleanup_cache(self):
        """清理粘贴缓存目录。"""
        if self.cache_dir.exists():
            shutil.rmtree(self.cache_dir)
            self.cache_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def clipboard_has_image() -> bool:
        """检查系统剪贴板是否包含图片。"""
        cb = QApplication.clipboard()
        if cb is None:
            return False
        img = cb.image()
        return not img.isNull()

    @staticmethod
    def clipboard_image() -> QPixmap:
        """获取剪贴板图片为 QPixmap。"""
        cb = QApplication.clipboard()
        if cb is None:
            return QPixmap()
        img = cb.image()
        return QPixmap.fromImage(img) if not img.isNull() else QPixmap()


class ImagePasteTextEdit(QPlainTextEdit):
    """支持 Ctrl+V 粘贴图片的纯文本编辑器。

    粘贴图片时：
    1. 图片保存到缓存目录
    2. 在文本光标处插入 [图N] 标记（N 递增）
    3. 发出 image_pasted 信号，供外部更新缩略图
    """
    image_pasted = Signal(str, int)  # (缓存图片路径, 图片序号从1开始)

    def __init__(self, paste_manager: PasteManager, parent=None):
        super().__init__(parent)
        self._pm = paste_manager
        self._img_count = 0
        self._cached_images = []  # [(path, 序号), ...] 当前编辑器内的图片引用

    def set_images(self, images: list[tuple[str, int]]):
        """从已保存脚本恢复图片引用（编辑模式）。"""
        self._img_count = max((n for _, n in images), default=0)
        self._cached_images = list(images)

    def clear_images(self):
        """清除当前图片引用（清空步骤文本时调用）。"""
        self._img_count = 0
        self._cached_images = []

    def cached_images(self) -> list[tuple[str, int]]:
        """返回当前编辑器中的所有图片引用 [(路径, 序号)]。"""
        return list(self._cached_images)

    def _next_index(self) -> int:
        self._img_count += 1
        return self._img_count

    def keyPressEvent(self, event):
        """拦截 Ctrl+V：若剪贴板有图片则处理图片粘贴，否则走正常文本粘贴。"""
        if (event.modifiers() & Qt.KeyboardModifier.ControlModifier
                and event.key() == Qt.Key.Key_V):
            if PasteManager.clipboard_has_image():
                self._paste_image()
                event.accept()
                return
        super().keyPressEvent(event)

    def _paste_image(self):
        """执行图片粘贴：保存到缓存 → 插入标记 → 发信号。"""
        pm = self._pm
        pixmap = pm.clipboard_image()
        if pixmap.isNull():
            return

        path = pm.save_pasted_image(pixmap)
        idx = self._next_index()

        # 在光标处插入标记
        marker = f"[图{idx}]"
        cursor = self.textCursor()
        cursor.insertText(marker)
        self.setTextCursor(cursor)

        # 记录引用
        self._cached_images.append((path, idx))

        # 发信号通知外部更新缩略图
        self.image_pasted.emit(path, idx)


class ThumbnailStrip(QWidget):
    """水平滚动缩略图条：显示当前步骤的图片预览。

    - 每个缩略图 80x80 等比缩放
    - 左键点击：复制图片到剪贴板
    - 右键点击：弹出菜单（移除 / 复制到剪贴板 / 打开所在目录）
    - 发出 thumbnail_removed 信号
    """
    thumbnail_removed = Signal(int)  # 被移除的图片序号

    THUMB_SIZE = 80
    BORDER = 3
    GAP = 6

    def __init__(self, parent=None):
        super().__init__(parent)
        self._images = []  # [(path, idx), ...]
        self._build_ui()

    def _build_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFixedHeight(self.THUMB_SIZE + self.BORDER * 2 + 4)

        self.strip = QWidget()
        self.strip_layout = QHBoxLayout(self.strip)
        self.strip_layout.setContentsMargins(2, 2, 2, 2)
        self.strip_layout.setSpacing(self.GAP)

        self.scroll.setWidget(self.strip)
        layout.addWidget(self.scroll)

        self._hint = QLabel("（图片粘贴区）")
        self._hint.setStyleSheet("color: #999; padding: 4px;")
        self._hint.setSizePolicy(QSizePolicy.Policy.Expanding,
                                 QSizePolicy.Policy.Preferred)
        layout.addWidget(self._hint)

        self._update_hint()

    def _update_hint(self):
        if self._images:
            self._hint.hide()
        else:
            self._hint.show()

    def set_images(self, images: list[tuple[str, int]]):
        """设置缩略图列表（编辑模式恢复）。"""
        self._clear_strip()
        for path, idx in images:
            self._add_thumbnail(path, idx)

    def clear_images(self):
        """清除所有缩略图。"""
        self._clear_strip()

    def _clear_strip(self):
        self._images = []
        while self.strip_layout.count():
            item = self.strip_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        self._update_hint()

    def _add_thumbnail(self, path: str, idx: int):
        """添加一个缩略图到滚动条。"""
        self._images.append((path, idx))

        pm = QPixmap(path)
        if pm.isNull():
            # 图片加载失败，显示占位
            pm = QPixmap(self.THUMB_SIZE, self.THUMB_SIZE)
            pm.fill(Qt.GlobalColor.gray)

        thumb = pm.scaled(
            self.THUMB_SIZE, self.THUMB_SIZE,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )

        label = QLabel()
        label.setPixmap(thumb)
        label.setFixedSize(self.THUMB_SIZE + self.BORDER * 2,
                           self.THUMB_SIZE + self.BORDER * 2)
        label.setToolTip(f"图{idx}: {path}")
        label.setCursor(Qt.CursorShape.PointingHandCursor)
        label.setStyleSheet(
            f"QLabel {{ border: {self.BORDER}px solid #ddd; "
            f"border-radius: 4px; }}"
        )
        label.mousePressEvent = self._on_thumb_click
        label.mouseReleaseEvent = lambda e: self._on_thumb_release(e, path, idx)
        label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        label.customContextMenuRequested.connect(
            lambda pos, p=path, i=idx: self._show_context_menu(pos, p, i)
        )

        self.strip_layout.addWidget(label)
        self._update_hint()

    def _on_thumb_click(self, event):
        """左键按下时标记（拖拽检测用）。"""
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()

    def _on_thumb_release(self, event, path: str, idx: int):
        """左键释放：复制图片到剪贴板。"""
        if event.button() == Qt.MouseButton.LeftButton:
            pm = QPixmap(path)
            if not pm.isNull():
                QApplication.clipboard().setPixmap(pm)

    def _show_context_menu(self, pos, path: str, idx: int):
        menu = QMenu(self)
        act_copy = menu.addAction("复制到剪贴板")
        act_open = menu.addAction("打开所在目录")
        act_remove = menu.addAction("移除")

        action = menu.exec(self.cursor().pos())
        if action == act_copy:
            pm = QPixmap(path)
            if not pm.isNull():
                QApplication.clipboard().setPixmap(pm)
        elif action == act_open:
            import subprocess, sys
            d = str(Path(path).parent)
            if sys.platform == "win32":
                subprocess.Popen(["explorer", d])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", d])
            else:
                subprocess.Popen(["xdg-open", d])
        elif action == act_remove:
            self.thumbnail_removed.emit(idx)
            self._remove_thumbnail(idx)

    def _remove_thumbnail(self, idx: int):
        """从缩略图条中移除指定序号的图片。"""
        self._images = [(p, i) for p, i in self._images if i != idx]
        # 重建 strip
        images = list(self._images)
        self._clear_strip()
        for p, i in images:
            self._add_thumbnail(p, i)

    def images(self) -> list[tuple[str, int]]:
        """返回当前所有图片引用。"""
        return list(self._images)
