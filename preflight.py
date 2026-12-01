# -*- coding: utf-8 -*-
"""打包预检：导入全部模块并无头实例化主窗口。
任何 ImportError / NameError / AttributeError 都在此阶段暴露，避免打包后运行时崩溃。
用法: python preflight.py   （退出码 0=通过，1=失败）
"""
import os
import re
import sys
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # 无头模式，不弹窗口

FAILED = []


def check_imports():
    """1) 逐个导入项目实际存在的模块"""
    import importlib
    modules = [
        "config.app_config",
        "core.adb_wrapper",
        "core.coordinate_converter",
        "core.cv_matcher",
        "core.img_utils",
        "core.screenshot_service",
        "services.emulator_manager",
        "services.template_manager",
        "services.script_engine",
        "ui.main_window",
        "ui.functional_panel",
        "ui.template_dialog",
        "ui.script_dialog",
        "ui.task_dialog",
    ]
    for m in modules:
        try:
            importlib.import_module(m)
            print(f"  [OK] import {m}")
        except Exception as e:
            print(f"  [FAIL] import {m}: {type(e).__name__}: {e}")
            FAILED.append(f"import {m}: {e}")


def check_ui_instantiation():
    """2) 无头实例化主界面（触发所有 __init__ / 刷新逻辑）"""
    try:
        from PySide6.QtWidgets import QApplication
        from core.adb_wrapper import ADBWrapper
        from core.screenshot_service import ScreenshotService
        from core.cv_matcher import CVMatcher
        from services.emulator_manager import EmulatorManager
        from services.template_manager import TemplateManager
        from services.script_engine import ScriptEngine, TaskEngine
        from ui.main_window import MainWindow

        app = QApplication.instance() or QApplication(sys.argv)
        adb = ADBWrapper("adb")
        ss = ScreenshotService(adb, cache_dir=os.path.join(os.getcwd(), "_preflight_cache"))
        cv = CVMatcher(1920, 1080, 0.8, 50)
        em = EmulatorManager(adb, "")
        tm = TemplateManager(os.path.join(os.getcwd(), "templates"))
        se = ScriptEngine(tm, os.path.join(os.getcwd(), "scripts"))
        te = TaskEngine(os.path.join(os.getcwd(), "_preflight_tasks"))
        win = MainWindow(em, tm, se, ss, cv, te)
        win.close()
        print("  [OK] MainWindow 实例化成功")
    except Exception as e:
        tb = traceback.format_exc(limit=3)
        print(f"  [FAIL] UI 实例化: {type(e).__name__}: {e}\n{tb}")
        FAILED.append(f"UI实例化: {e}")


def check_pyside_names():
    """3) 静态扫描 ui/*.py 中用到的 Qt 类是否都已导入（防 NameError）"""
    qt_classes = set()
    try:
        from PySide6 import QtWidgets, QtCore, QtGui
        for mod in (QtWidgets, QtCore, QtGui):
            qt_classes.update(n for n in dir(mod) if n.startswith("Q"))
    except Exception as e:
        print(f"  [WARN] 无法枚举 PySide6 类名: {e}")
        return

    ui_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")
    for fname in sorted(os.listdir(ui_dir)):
        if not fname.endswith(".py"):
            continue
        path = os.path.join(ui_dir, fname)
        with open(path, encoding="utf-8") as f:
            src = f.read()

        # 去掉 QSS 样式表字符串与普通字符串内容，避免样式里的类名误报
        code_only = re.sub(r'"""[\s\S]*?"""', '""', src)
        code_only = re.sub(r"'[^'\n]*'", "''", code_only)
        code_only = re.sub(r'"[^"\n]*"', '""', code_only)
        # 去掉注释
        code_only = re.sub(r"#[^\n]*", "", code_only)

        imported = set()
        for m in re.finditer(r"from PySide6\.\w+ import \(([^)]+)\)", src):
            imported.update(x.strip() for x in re.split(r"[,\n]+", m.group(1)) if x.strip())
        for m in re.finditer(r"^from PySide6\.\w+ import (.+)$", src, re.M):
            imported.update(x.strip() for x in m.group(1).split(","))
        used = set(re.findall(r"\bQ[A-Z]\w+", code_only))
        missing = used - imported - {"PySide6"}
        # 只报真正存在于 PySide6 却未导入的（排除自定义子类误报）
        missing = {n for n in missing if n in qt_classes}
        if missing:
            print(f"  [FAIL] {fname} 代码中使用但未导入: {', '.join(sorted(missing))}")
            FAILED.append(f"{fname} 缺少导入: {missing}")
        else:
            print(f"  [OK] {fname} Qt类名导入完整")


if __name__ == "__main__":
    print("[1/3] 模块导入检查")
    check_imports()
    print("[2/3] Qt类名静态检查")
    check_pyside_names()
    print("[3/3] 主窗口无头实例化")
    check_ui_instantiation()
    if FAILED:
        print(f"\n=== 预检失败，共{len(FAILED)}项 ===")
        sys.exit(1)
    print("\n=== 预检通过 ===")
