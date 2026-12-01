# -*- coding: utf-8 -*-
"""界面主题系统：调色板驱动的 QSS 生成器 + 5 套主题。

主题通过 app_config 的 ui.theme 键存储（"dark"/"light-glass"/"light-mint"/"light-violet"/"light-sky"）。
主窗口/面板/通用设置对话框共用本模块生成的 QSS。
"""
from config.app_config import get as _cfg_get, set_val as _cfg_set

# 主题名（内部 key）→ 显示名
THEME_NAMES = {
    "dark": "深色（默认）",
    "light-glass": "亮色玻璃",
    "light-mint": "薄荷清新",
    "light-violet": "亮紫",
    "light-sky": "天蓝",
}

DEFAULT_THEME = "dark"


def list_themes():
    """返回 [(key, 显示名), ...]，顺序固定。"""
    order = ["dark", "light-glass", "light-mint", "light-violet", "light-sky"]
    return [(k, THEME_NAMES[k]) for k in order if k in THEME_NAMES]


def current_theme():
    """读取当前主题 key（无配置时返回默认）。"""
    t = _cfg_get("ui.theme")
    if t not in THEME_NAMES:
        return DEFAULT_THEME
    return t


def set_theme(key):
    """保存主题 key。"""
    if key in THEME_NAMES:
        _cfg_set("ui.theme", key)


# ---- 调色板 ----
PALETTES = {
    "dark": {
        "window": "#0f0f17", "text": "#d4d4dc", "muted": "#b4b4c0",
        "panel": "#1a1a24", "panel_border": "#2a2a38",
        "input": "#12121c", "input_border": "#33334a",
        "hover": "#1e1e30", "selected": "#2d2d4a",
        "accent": "#6c5ce7", "accent_hover": "#7d6ef0", "accent_text": "#ffffff",
        "success": "#00b894", "danger": "#e17055", "small": "#74b9ff",
        "header_bg": "#1a1a24", "log_bg": "#0a0a12",
        "status_bg": "#0f0f17", "menu_bg": "#1a1a24",
        "scroll": "#33334a", "scroll_hover": "#4a4a5e",
        "table_header": "#1a1a24",
    },
    "light-glass": {
        "window": "#eef2f8", "text": "#253047", "muted": "#5a6b8a",
        "panel": "#ffffff", "panel_border": "#d8e2f0",
        "input": "#f5f8fc", "input_border": "#d8e2f0",
        "hover": "#e8eef7", "selected": "#dbeafe",
        "accent": "#2563eb", "accent_hover": "#3b82f6", "accent_text": "#ffffff",
        "success": "#059669", "danger": "#dc2626", "small": "#2563eb",
        "header_bg": "#ffffff", "log_bg": "#f5f8fc",
        "status_bg": "#eef2f8", "menu_bg": "#ffffff",
        "scroll": "#c7d4e8", "scroll_hover": "#aab9d1",
        "table_header": "#f0f4fa",
    },
    "light-mint": {
        "window": "#dcf5ea", "text": "#1e3a2e", "muted": "#5b7c6a",
        "panel": "#ffffff", "panel_border": "#cdeade",
        "input": "#f2fbf7", "input_border": "#cdeade",
        "hover": "#e6f5ee", "selected": "#d1fae5",
        "accent": "#059669", "accent_hover": "#10b981", "accent_text": "#ffffff",
        "success": "#059669", "danger": "#dc2626", "small": "#059669",
        "header_bg": "#ffffff", "log_bg": "#f2fbf7",
        "status_bg": "#dcf5ea", "menu_bg": "#ffffff",
        "scroll": "#b8d9c8", "scroll_hover": "#9cc3ae",
        "table_header": "#e9f4ee",
    },
    "light-violet": {
        "window": "#eae4f7", "text": "#33294d", "muted": "#6f6290",
        "panel": "#ffffff", "panel_border": "#e0d8f2",
        "input": "#f7f4fd", "input_border": "#e0d8f2",
        "hover": "#f0ecfa", "selected": "#ede9fe",
        "accent": "#7c3aed", "accent_hover": "#8b5cf6", "accent_text": "#ffffff",
        "success": "#059669", "danger": "#dc2626", "small": "#7c3aed",
        "header_bg": "#ffffff", "log_bg": "#f7f4fd",
        "status_bg": "#eae4f7", "menu_bg": "#ffffff",
        "scroll": "#d0c6e8", "scroll_hover": "#b7aad9",
        "table_header": "#f0ecfa",
    },
    "light-sky": {
        "window": "#dceefb", "text": "#1e3a52", "muted": "#5b7d99",
        "panel": "#ffffff", "panel_border": "#d3e7f3",
        "input": "#f4fafd", "input_border": "#d3e7f3",
        "hover": "#e6f2f9", "selected": "#e0f2fe",
        "accent": "#0284c7", "accent_hover": "#0ea5e9", "accent_text": "#ffffff",
        "success": "#059669", "danger": "#dc2626", "small": "#0284c7",
        "header_bg": "#ffffff", "log_bg": "#f4fafd",
        "status_bg": "#dceefb", "menu_bg": "#ffffff",
        "scroll": "#b9dcef", "scroll_hover": "#9cc7e0",
        "table_header": "#eaf3f8",
    },
}


def build_qss(key):
    """根据主题 key 生成完整 QSS。"""
    p = PALETTES.get(key, PALETTES["dark"])
    return f"""
QMainWindow {{ background: {p['window']}; }}
QWidget {{ color: {p['text']}; font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif; font-size: 13px; }}
QDialog {{ background: {p['window']}; }}

QFrame#SectionCard {{
    background: {p['panel']};
    border: 1px solid {p['panel_border']};
    border-radius: 8px;
}}
QFrame#emulatorCell {{
    border: 2px solid {p['panel_border']};
    border-radius: 8px;
    background: {p['panel']};
}}
QFrame#emulatorCell:hover {{ border-color: {p['accent']}; }}
QFrame#SectionHeader {{
    background: {p['header_bg']};
    border: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    border-bottom: 2px solid {p['accent']};
}}
QFrame#SectionBody {{
    background: {p['panel']};
    border-bottom-left-radius: 8px;
    border-bottom-right-radius: 8px;
}}

QLabel#SectionTitle {{
    color: {p['muted']};
    font-size: 11px;
    font-weight: bold;
    padding: 6px 10px 4px 10px;
    letter-spacing: 1px;
}}
QLabel {{ color: {p['muted']}; }}

QListWidget {{
    background: {p['input']};
    color: {p['text']};
    border: 1px solid {p['input_border']};
    border-radius: 6px;
    outline: none;
}}
QListWidget::item {{ padding: 6px 8px; border-bottom: 1px solid {p['panel_border']}; }}
QListWidget::item:hover {{ background: {p['hover']}; }}
QListWidget::item:selected {{ background: {p['selected']}; color: {p['text']}; border-left: 3px solid {p['accent']}; }}

QTreeWidget {{
    background: {p['input']};
    color: {p['text']};
    border: 1px solid {p['input_border']};
    border-radius: 6px;
    outline: none;
}}
QTreeWidget::item {{ padding: 4px 4px; border-bottom: 1px solid {p['panel_border']}; }}
QTreeWidget::item:hover {{ background: {p['hover']}; }}
QTreeWidget::item:selected {{ background: {p['selected']}; color: {p['text']}; }}

QPushButton {{
    background: {p['panel']};
    color: {p['muted']};
    border: 1px solid {p['input_border']};
    border-radius: 5px;
    padding: 5px 10px;
    font-size: 12px;
    min-height: 18px;
}}
QPushButton:hover {{ background: {p['hover']}; color: {p['text']}; border-color: {p['accent']}; }}
QPushButton:pressed {{ background: {p['selected']}; border-color: {p['accent']}; }}
QPushButton:disabled {{ background: {p['input']}; color: {p['muted']}; border-color: {p['panel_border']}; }}

QPushButton#PrimaryBtn {{
    background: {p['accent']};
    color: {p['accent_text']};
    border: 1px solid {p['accent']};
    border-radius: 5px;
    font-weight: bold;
}}
QPushButton#PrimaryBtn:hover {{ background: {p['accent_hover']}; border-color: {p['accent_hover']}; }}
QPushButton#PrimaryBtn:pressed {{ background: {p['accent']}; }}
QPushButton#PrimaryBtn:disabled {{ background: {p['input']}; color: {p['muted']}; border-color: {p['panel_border']}; }}

QPushButton#SuccessBtn {{
    background: {p['success']};
    color: #ffffff;
    border: 1px solid {p['success']};
    border-radius: 5px;
    font-weight: bold;
}}
QPushButton#SuccessBtn:hover {{ background: {p['success']}; border-color: {p['success']}; }}
QPushButton#SuccessBtn:disabled {{ background: {p['input']}; color: {p['muted']}; border-color: {p['panel_border']}; }}

QPushButton#DangerBtn {{
    background: transparent;
    color: {p['danger']};
    border: 1px solid {p['input_border']};
    border-radius: 5px;
}}
QPushButton#DangerBtn:hover {{ background: {p['hover']}; color: {p['danger']}; border-color: {p['danger']}; }}

QPushButton#SmallBtn {{
    background: transparent;
    color: {p['small']};
    border: 1px solid {p['input_border']};
    border-radius: 4px;
    padding: 2px 8px;
    font-size: 11px;
    min-height: 16px;
}}
QPushButton#SmallBtn:hover {{ background: {p['hover']}; border-color: {p['accent']}; color: {p['accent']}; }}

QComboBox {{
    background: {p['panel']};
    color: {p['text']};
    border: 1px solid {p['input_border']};
    border-radius: 5px;
    padding: 4px 8px;
    min-height: 20px;
}}
QComboBox:hover {{ border-color: {p['accent']}; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox::down-arrow {{ image: none; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 5px solid {p['muted']}; margin-right: 6px; }}
QComboBox QAbstractItemView {{ background: {p['panel']}; color: {p['text']}; selection-background-color: {p['accent']}; border: 1px solid {p['input_border']}; border-radius: 4px; outline: none; padding: 2px; }}

QLineEdit {{
    background: {p['input']};
    color: {p['text']};
    border: 1px solid {p['input_border']};
    border-radius: 5px;
    padding: 4px 8px;
    selection-background-color: {p['accent']};
}}
QLineEdit:focus {{ border-color: {p['accent']}; }}

QPlainTextEdit {{
    background: {p['input']};
    color: {p['text']};
    border: 1px solid {p['input_border']};
    border-radius: 6px;
    font-family: "Cascadia Code", "Consolas", monospace;
    font-size: 12px;
    padding: 6px;
}}
QPlainTextEdit#LogView {{ background: {p['log_bg']}; }}

QTableWidget {{
    background: {p['input']};
    color: {p['text']};
    border: 1px solid {p['input_border']};
    border-radius: 6px;
    gridline-color: {p['panel_border']};
}}
QHeaderView::section {{
    background: {p['table_header']};
    color: {p['muted']};
    border: 1px solid {p['panel_border']};
    padding: 4px;
}}
QTableWidget::item:selected {{ background: {p['selected']}; color: {p['text']}; }}

QStatusBar {{ background: {p['status_bg']}; color: {p['muted']}; border-top: 1px solid {p['panel_border']}; font-size: 11px; }}
QStatusBar::item {{ border: none; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 3px; }}
QSplitter::handle:vertical {{ height: 3px; }}

QMenu {{
    background: {p['menu_bg']};
    color: {p['text']};
    border: 1px solid {p['input_border']};
    border-radius: 6px;
    padding: 4px;
}}
QMenu::item {{ padding: 6px 24px; border-radius: 4px; }}
QMenu::item:selected {{ background: {p['accent']}; color: {p['accent_text']}; }}
QMenu::separator {{ height: 1px; background: {p['panel_border']}; margin: 4px 8px; }}

QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {p['scroll']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {p['scroll_hover']}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {p['scroll']}; border-radius: 4px; min-width: 30px; }}
QScrollBar::handle:horizontal:hover {{ background: {p['scroll_hover']}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}

QRadioButton {{ color: {p['text']}; spacing: 6px; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {p['input_border']}; border-radius: 7px; background: {p['input']}; }}
QRadioButton::indicator:checked {{ background: {p['accent']}; border: 2px solid {p['accent']}; }}

QToolTip {{ background: {p['panel']}; color: {p['text']}; border: 1px solid {p['accent']}; padding: 4px 8px; }}
"""


def apply_theme(app, key=None):
    """把主题 QSS 应用到 QApplication。key=None 时用已保存主题。"""
    if key is None:
        key = current_theme()
    app.setStyleSheet(build_qss(key))
    return key


# ---- 语义色：界面里部分字体颜色不用 QSS 而直接 setForeground/setStyleSheet，
# 需要按主题返回深浅适中的颜色（亮色主题用深色字，深色主题用浅色字）。----
_SEMANTIC = {
    "dark": {
        "tree_cat1": "#a29bfe", "tree_cat2": "#74b9ff",
        "tree_cat3": "#55efc4", "tree_cat4": "#ffeaa7",
        "script_item": "#e0e0e0",
        "root_normal": "#6c5ce7", "root_general": "#e17055",
        "table_note": "#e0e0e0", "table_tpl": "#fdcb6e", "table_note2": "#aaa",
        "emu_conn": "#00b894", "emu_disconn": "#888",
        "btn_connect_bg": "#6c5ce7", "btn_connect_fg": "#ffffff", "btn_connect_border": "#6c5ce7",
        "btn_disconnect_fg": "#e17055", "btn_disconnect_border": "#e17055",
        "btn_hover": "#363650",
    },
    "light-glass": {
        "tree_cat1": "#7c3aed", "tree_cat2": "#2563eb",
        "tree_cat3": "#0d9488", "tree_cat4": "#b45309",
        "script_item": "#33415e",
        "root_normal": "#2563eb", "root_general": "#dc2626",
        "table_note": "#33415e", "table_tpl": "#b45309", "table_note2": "#64748b",
        "emu_conn": "#059669", "emu_disconn": "#64748b",
        "btn_connect_bg": "#dbeafe", "btn_connect_fg": "#1d4ed8", "btn_connect_border": "#93c5fd",
        "btn_disconnect_fg": "#b91c1c", "btn_disconnect_border": "#fca5a5",
        "btn_hover": "#bfdbfe",
    },
    "light-mint": {
        "tree_cat1": "#7c3aed", "tree_cat2": "#2563eb",
        "tree_cat3": "#0d9488", "tree_cat4": "#b45309",
        "script_item": "#24402f",
        "root_normal": "#059669", "root_general": "#dc2626",
        "table_note": "#24402f", "table_tpl": "#b45309", "table_note2": "#64748b",
        "emu_conn": "#059669", "emu_disconn": "#64748b",
        "btn_connect_bg": "#d1fae5", "btn_connect_fg": "#047857", "btn_connect_border": "#6ee7b7",
        "btn_disconnect_fg": "#b91c1c", "btn_disconnect_border": "#fca5a5",
        "btn_hover": "#a7f3d0",
    },
    "light-violet": {
        "tree_cat1": "#7c3aed", "tree_cat2": "#2563eb",
        "tree_cat3": "#0d9488", "tree_cat4": "#b45309",
        "script_item": "#3d3356",
        "root_normal": "#7c3aed", "root_general": "#dc2626",
        "table_note": "#3d3356", "table_tpl": "#b45309", "table_note2": "#64748b",
        "emu_conn": "#059669", "emu_disconn": "#64748b",
        "btn_connect_bg": "#ede9fe", "btn_connect_fg": "#6d28d9", "btn_connect_border": "#c4b5fd",
        "btn_disconnect_fg": "#b91c1c", "btn_disconnect_border": "#fca5a5",
        "btn_hover": "#ddd6fe",
    },
    "light-sky": {
        "tree_cat1": "#7c3aed", "tree_cat2": "#0284c7",
        "tree_cat3": "#0d9488", "tree_cat4": "#92400e",
        "script_item": "#264a63",
        "root_normal": "#0284c7", "root_general": "#dc2626",
        "table_note": "#264a63", "table_tpl": "#b45309", "table_note2": "#64748b",
        "emu_conn": "#059669", "emu_disconn": "#64748b",
        "btn_connect_bg": "#e0f2fe", "btn_connect_fg": "#0369a1", "btn_connect_border": "#7dd3fc",
        "btn_disconnect_fg": "#b91c1c", "btn_disconnect_border": "#fca5a5",
        "btn_hover": "#bae6fd",
    },
}

_COLOR_FALLBACK = {
    "dark": {
        "tree_cat1": "#a29bfe",
        "script_item": "#e0e0e0",
        "table_note": "#e0e0e0",
    },
}


def color(name):
    """返回当前主题下语义色 name 的颜色值；未定义时回退深色主题对应值。"""
    t = current_theme()
    c = _SEMANTIC.get(t, _SEMANTIC["dark"]).get(name)
    if c is not None:
        return c
    return _COLOR_FALLBACK.get("dark", {}).get(name, "#888")
