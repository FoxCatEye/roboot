# -*- coding: utf-8 -*-
"""共享 UI 小工具：居中大字体提示 + 秒数格式化。"""
from PySide6.QtWidgets import QLabel, QApplication, QGraphicsOpacityEffect
from PySide6.QtCore import Qt, QTimer, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QFont
from config import themes

_TOASTS = []  # 持有引用，防止提示标签被垃圾回收


def fmt_secs(v):
    """格式化秒数显示：整数显示为整数（1.0 → "1"），否则保留小数（0.1 → "0.1"）。"""
    try:
        f = float(v)
        if f == int(f):
            return str(int(f))
        s = ("%.3f" % f).rstrip("0").rstrip(".")
        return s if s else "0"
    except Exception:
        return str(v)


def show_tip(widget, text, ms=1000, fade_ms=500):
    """在顶层窗口正中间显示大字体提示，停留 ms 后渐隐消失（默认停留 1s，渐隐 0.5s）。

    - 位置：锚定窗口（通常为主窗口）的正中央
    - 字体：软件常规字体的 2 倍
    - 样式：配色跟随当前主题（panel 底 / text 字 / accent 边框），无边框圆角
    """
    try:
        app = QApplication.instance()
        if app is None:
            return
        anchor = widget.window() if widget is not None else None

        label = QLabel(str(text), None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        label.setAttribute(Qt.WA_ShowWithoutActivating)
        label.setAlignment(Qt.AlignCenter)
        label.setWordWrap(True)

        # 主题一致的配色
        p = themes.PALETTES.get(themes.current_theme(), themes.PALETTES["dark"])
        label.setStyleSheet(
            f"background-color: {p['panel']};"
            f"color: {p['text']};"
            f"border: 2px solid {p['accent']};"
            f"border-radius: 14px;"
            f"padding: 16px 28px;"
        )

        # 字体 = 常规字体的 2 倍
        base = app.font()
        f = QFont(base)
        if f.pointSizeF() > 0:
            f.setPointSizeF(f.pointSizeF() * 2.0)
        else:
            f.setPixelSize(f.pixelSize() * 2)
        label.setFont(f)

        # 限制宽度（不超过屏幕 80%），保证长文本换行
        scr = app.primaryScreen().availableGeometry()
        label.setMaximumWidth(int(scr.width() * 0.8))
        label.adjustSize()

        # 居中于锚定窗口；无锚定则屏幕居中
        if anchor is not None and anchor.isVisible():
            g = anchor.frameGeometry()
            x = g.x() + (g.width() - label.width()) // 2
            y = g.y() + (g.height() - label.height()) // 2
        else:
            x = scr.x() + (scr.width() - label.width()) // 2
            y = scr.y() + (scr.height() - label.height()) // 2
        label.move(x, y)

        # 透明度效果 + 渐隐动画
        eff = QGraphicsOpacityEffect(label)
        label.setGraphicsEffect(eff)
        eff.setOpacity(1.0)

        label.show()
        label.raise_()
        _TOASTS.append(label)

        def _dismiss(lbl=label):
            try:
                lbl.hide()
                lbl.deleteLater()
            except Exception:
                pass
            try:
                _TOASTS.remove(lbl)
            except ValueError:
                pass

        def _start_fade():
            try:
                anim = QPropertyAnimation(eff, b"opacity", label)
                anim.setDuration(fade_ms)
                anim.setStartValue(1.0)
                anim.setEndValue(0.0)
                anim.setEasingCurve(QEasingCurve.InOutQuad)
                anim.finished.connect(_dismiss)
                anim.start()
                label._anim = anim  # 持有动画引用，防止被 GC
            except Exception:
                _dismiss()

        label._eff = eff
        QTimer.singleShot(ms, _start_fade)
    except Exception:
        pass
