import sys
import os
import logging

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtGui import QIcon

from config.app_config import get, base_dir, full_path
from core.adb_wrapper import ADBWrapper
from core.screenshot_service import ScreenshotService
from core.cv_matcher import CVMatcher
from core.coordinate_converter import CoordinateConverter
from services.emulator_manager import EmulatorManager
from services.template_manager import TemplateManager
from services.script_engine import ScriptEngine, TaskEngine
from ui.main_window import MainWindow


def setup_logging():
    level = getattr(logging, get("log.level", "INFO"), logging.INFO)
    fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"

    handlers = []
    # 不添加StreamHandler，避免控制台输出
    # if hasattr(sys.stdout, 'fileno'):
    #     try:
    #         if sys.stdout.fileno() is not None:
    #             handlers.append(logging.StreamHandler())
    #     except (OSError, ValueError):
    #         pass

    try:
        log_dir = full_path(get("log.dir", "logs"))
        os.makedirs(log_dir, exist_ok=True)
        log_file = os.path.join(log_dir, "app.log")
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    except PermissionError:
        pass

    logging.basicConfig(level=level, format=fmt, handlers=handlers)


def main():
    setup_logging()
    logger = logging.getLogger(__name__)
    logger.info("=== 启动自动化测试工具 ===")

    app = QApplication(sys.argv)
    app.setApplicationName("自动化测试工具")

    if getattr(sys, 'frozen', False):
        icon_path = os.path.join(sys._MEIPASS, "assets", "app_icon.png")
    else:
        icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "app_icon.png")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    adb_path = get("mumu.adb_path")
    manager_path = get("mumu.manager_path")
    target_w = get("target_resolution.width", 1920)
    target_h = get("target_resolution.height", 1080)
    threshold = get("template.match_threshold", 0.8)
    dedup = get("template.dedup_distance", 50)

    adb = ADBWrapper(adb_path)
    ss = ScreenshotService(adb, cache_dir=full_path(get("screenshot.cache_dir", "screenshots")),
                            mumu_manager_path=manager_path)
    cv = CVMatcher(target_w, target_h, threshold, dedup)
    coord = CoordinateConverter(target_w, target_h)

    em = EmulatorManager(adb, manager_path, screenshot_service=ss)
    tm = TemplateManager(full_path(get("template.base_dir", "templates")))
    se = ScriptEngine(tm, full_path(get("script.dir", "scripts")))
    te = TaskEngine(full_path("tasks"))

    window = MainWindow(em, tm, se, ss, cv, te)
    window.show()

    # 退出前兜底：确保所有机器人线程都停干净再走。
    # 不加这层的话，线程可能在解释器/控件销毁后继续 emit 信号，
    # 触发 Qt 内部 qFatal 断言（异常码 0xc0000409），表现为无 Traceback 的闪退。
    def _shutdown_threads():
        try:
            mgr = getattr(window, "_robot_manager", None)
            if mgr is None:
                return
            mgr.stop_all()
            for r in mgr.list_robots():
                loop = getattr(r, "_loop", None)
                if loop is None:
                    continue
                try:
                    if loop.isRunning():
                        if not loop.wait(3000):
                            loop.terminate()
                            loop.wait(1000)
                except Exception:
                    pass
        except Exception as e:
            logger.warning("退出时停止线程失败：%s", e)

    app.aboutToQuit.connect(_shutdown_threads)

    logger.info("UI已启动")
    ret = app.exec()
    _shutdown_threads()
    logger.info("=== 退出 ===")
    sys.exit(ret)


if __name__ == "__main__":
    main()
