import sys
import os
import logging

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtGui import QIcon

from config.app_config import get, set_val, base_dir, full_path
from core.adb_wrapper import ADBWrapper
from core.screenshot_service import ScreenshotService
from core.cv_matcher import CVMatcher
from core.coordinate_converter import CoordinateConverter
from services.emulator_manager import EmulatorManager
from services.template_manager import TemplateManager
from services.script_engine import ScriptEngine, TaskEngine
from ui.main_window import MainWindow


#: 重启时保留的历史日志条数（用户 12-02）
_LOG_KEEP_LINES = 100


def _trim_log_file(log_file, keep=_LOG_KEEP_LINES):
    """启动时截断日志：只保留最近 keep 条（用户 12-02）。

    背景：日志文件长期累积（实测 427MB），重启后仍能看到几个月前的
    记录，既占空间也难排查当前问题。

    做法：倒着读收集最后 keep 行，再整体重写（不把大文件读进内存）。

    Returns: (旧字节数, 新字节数, 保留条数) 或 None（失败）
    """
    NL = b"\n"
    try:
        if not os.path.exists(log_file):
            return None
        # ① 倒着读，收集最后 keep 行
        _tail = []
        with open(log_file, "rb") as f:
            f.seek(0, os.SEEK_END)
            pos = f.tell()
            chunk = 64 * 1024          # 每次回读 64KB
            buf = b""
            while pos > 0 and len(_tail) <= keep:
                step = min(chunk, pos)
                pos -= step
                f.seek(pos)
                buf = f.read(step) + buf
                parts = buf.split(NL)
                # 第一段可能是半行 → 留在 buf 里继续往前拼
                buf = parts[0]
                _tail = parts[1:] + _tail
        if buf:
            _tail = [buf] + _tail
        _tail = [ln for ln in _tail if ln.strip()]
        _keep = _tail[-keep:] if len(_tail) > keep else _tail
        # ② 重写文件
        _old_size = os.path.getsize(log_file)
        with open(log_file, "wb") as f:
            if _keep:
                f.write(NL.join(_keep) + NL)
        _new_size = os.path.getsize(log_file)
        return (_old_size, _new_size, len(_keep))
    except Exception:
        return None       # 截断失败不影响正常启动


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
        # 启动时只保留最近 100 条（用户 12-02）
        _r = _trim_log_file(log_file)
        if isinstance(_r, tuple) and len(_r) == 3:
            try:
                print("[日志] 已截断 %.1fMB -> %.1fKB（保留最近 %d 条）"
                      % (_r[0] / 1048576.0, _r[1] / 1024.0, _r[2]))
            except Exception:
                pass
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
    # **换电脑 / MuMu 装在其他路径 → 自动探测**（用户 12-31）：
    #   打包版 config 里是开发机的绝对路径，换电脑后不存在 →
    #   MuMuManager 调不起来 → 刷新 0 个实例。
    try:
        from services import mumu_paths as _mp
        _mgr2, _adb2 = _mp.resolve(manager_path, adb_path)
        if _mgr2 and _mgr2 != manager_path:
            manager_path = _mgr2
            set_val("mumu.manager_path", _mgr2)
        if _adb2 and _adb2 != adb_path:
            adb_path = _adb2
            set_val("mumu.adb_path", _adb2)
    except Exception as _e_mp:
        logger.debug("MuMu 路径自动探测失败：%s", _e_mp)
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
