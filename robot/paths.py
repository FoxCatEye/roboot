# -*- coding: utf-8 -*-
"""robot 模块路径工具。

用途：
1) 定位项目根（robot/ 的父目录），供加载 advisor / 知识库等外部资源用
2) 把 advisor/ 加入 sys.path 一次，之后可 `import tiles`
3) 提供 KB_ROOT 常量指向 E:\\Test_project\\knowledge base

说明：本项目（情怀麻将自动化测试工具）源码位于 E:\\Test_project\\test，
知识库位于同级 E:\\Test_project\\knowledge base。robot/ 作为项目子模块，
通过 sys.path 复用主项目的 core/services/advisor。
"""
import os
import sys
import threading
from typing import Optional

_lock = threading.Lock()
_root: Optional[str] = None
_advisor_loaded = False

# 知识库目录：默认在 test/ 的兄弟位置
DEFAULT_KB_ROOT = os.path.normpath(
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "knowledge base")
)


def app_dir() -> str:
    """应用根目录：打包后是 exe 所在目录，开发时是项目根目录。

    打包后 exe 同级的 templates/ 才是用户真正会改的那份，
    必须优先于 _internal 里的只读副本。
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return project_root()


def _bundled_dir() -> str:
    """PyInstaller 解包目录（onedir 模式下通常是 _internal）。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return meipass
    return os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else project_root()


def locate_template_dir() -> str:
    """定位牌张模版目录，打包后优先用 exe 同级的 templates/。

    优先级：
        1) <exe 同级>/templates/mahjong/pai_zhang  ← 用户可改
        2) <exe 同级>/robot/templates/mahjong/pai_zhang
        3) <_internal>/templates/mahjong/pai_zhang   （打包副本兜底）
        4) 源码目录 robot/templates/mahjong/pai_zhang （开发环境）
    """
    rel = os.path.join("templates", "mahjong", "pai_zhang")
    rel2 = os.path.join("robot", "templates", "mahjong", "pai_zhang")
    candidates = [
        os.path.join(app_dir(), rel),
        os.path.join(app_dir(), rel2),
    ]
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(_bundled_dir(), rel))
        candidates.append(os.path.join(_bundled_dir(), rel2))
        candidates.append(os.path.join(_bundled_dir(), "_internal", rel))
    candidates.append(os.path.join(project_root(), rel2))
    for c in candidates:
        try:
            if os.path.isdir(c):
                return c
        except Exception:
            continue
    # 都找不到时返回开发路径，让调用方打日志
    return candidates[-1]


def project_root() -> str:
    """项目根目录 = robot/ 的父目录（通常是 E:\\Test_project\\test）。"""
    global _root
    if _root is None:
        _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return _root


def advisor_dir() -> str:
    """advisor 目录绝对路径。

    **打包后**（用户 11-18 修复 `No module named 'tiles'`）：
      PyInstaller 静态分析看不到 `import tiles`（它是运行时
      `ensure_advisor_on_path()` 注入 sys.path 后才导入的），
      所以 advisor/ 必须作为 sidecar 放在 exe 同级目录，
      这里也用 `app_dir()`（frozen 时 = exe 所在目录）定位。
    """
    return os.path.join(app_dir(), "advisor")


def kb_root() -> str:
    """知识库根目录。"""
    return DEFAULT_KB_ROOT


def ensure_advisor_on_path() -> str:
    """确保 advisor/ 已加入 sys.path，返回该路径。"""
    global _advisor_loaded
    with _lock:
        if not _advisor_loaded:
            ad = advisor_dir()
            if os.path.isdir(ad):
                if ad not in sys.path:
                    sys.path.insert(0, ad)
                _advisor_loaded = True
        return advisor_dir()


def load_tiles():
    """加载 advisor.tiles 模块。首次调用会把 advisor/ 加入 sys.path。"""
    ensure_advisor_on_path()
    import tiles  # noqa: F401  # 由 ensure_advisor_on_path 保证可导入
    return tiles


def kb_project_dir(project_name: str) -> str:
    """返回知识库中某个项目文件夹路径。

    Args:
        project_name: 例如 "麻将/荣昌麻将" 或 "麻将"

    Returns:
        绝对路径字符串，可能存在也可能不存在（调用方自行 os.path.isdir 判断）。
    """
    return os.path.join(kb_root(), *project_name.split("/"))
