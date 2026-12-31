# -*- coding: utf-8 -*-
"""MuMu 模拟器路径自动探测（换电脑也能用）。

背景（用户 12-31）：打包版拿到其他电脑运行，「刷新」出不来运行中的模拟器。
根因：config/app_config.json 里 mumu.* 是开发机上的绝对路径，换电脑后路径不存在
→ MuMuManager.exe 调不起来 → refresh() 拿到 0 个实例。

探测顺序：
  1) 配置里的路径存在 → 直接用
  2) 常见安装位置找 nx_main/MuMuManager.exe
  3) 扫盘符（浅层）找 nx_main/MuMuManager.exe
  4) adb.exe 跟着 manager 所在根目录找：nx_device/*/shell/adb.exe
"""
import glob
import logging
import os

logger = logging.getLogger(__name__)

_MGR_REL = (("nx_main", "MuMuManager.exe"),
            ("MuMuManager.exe",),
            ("shell", "MuMuManager.exe"))
_ADB_REL = (("nx_device", "*", "shell", "adb.exe"),
            ("shell", "adb.exe"),
            ("adb.exe",))


def _common_roots():
    roots = []
    for env in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if base:
            roots += [
                os.path.join(base, "Netease", "MuMuPlayer-12.0"),
                os.path.join(base, "Netease", "MuMu Player 12"),
                os.path.join(base, "MuMu Player 12"),
                os.path.join(base, "Netease", "MuMu Player"),
                os.path.join(base, "Netease", "MuMuPlayer"),
            ]
    lad = os.environ.get("LOCALAPPDATA")
    if lad:
        roots += [os.path.join(lad, "MuMu Player 12"),
                  os.path.join(lad, "Programs", "MuMu Player 12")]
    for d in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        roots += [d + ":/MuMu Player 12",
                  d + ":/Program Files/Netease/MuMuPlayer-12.0",
                  d + ":/Netease/MuMuPlayer-12.0"]
    return roots


def _find_under(root):
    """给定安装根目录 → (manager, adb)。"""
    mgr = ""
    adb = ""
    for rel in _MGR_REL:
        p = os.path.join(root, *rel)
        if os.path.isfile(p):
            mgr = p
            break
    for rel in _ADB_REL:
        p = os.path.join(root, *rel)
        if "*" in p:
            try:
                hits = glob.glob(p)
            except Exception:
                hits = []
            for h in hits:
                if os.path.isfile(h):
                    adb = h
                    break
        elif os.path.isfile(p):
            adb = p
        if adb:
            break
    return mgr, adb


def detect_root():
    """探测 MuMu 安装根目录 → (root, manager, adb)；找不到返回 ("","","")。"""
    for root in _common_roots():
        if os.path.isdir(root):
            mgr, adb = _find_under(root)
            if mgr:
                return root, mgr, adb
    for d in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        if not os.path.isdir(d + ":/"):
            continue
        for pat in (d + "/*/nx_main/MuMuManager.exe",
                    d + "/*/*/nx_main/MuMuManager.exe"):
            try:
                hits = glob.glob(pat)
            except Exception:
                hits = []
            for h in hits:
                root = os.path.dirname(os.path.dirname(h))
                mgr, adb = _find_under(root)
                if mgr:
                    return root, mgr, adb
    return "", "", ""


def resolve(manager_path, adb_path):
    """返回 (manager_path, adb_path)：配置路径有效就原样返回，否则自动探测。"""
    if manager_path and os.path.isfile(manager_path):
        if adb_path and os.path.isfile(adb_path):
            return manager_path, adb_path
        root = os.path.dirname(os.path.dirname(manager_path))
        _mgr, adb = _find_under(root)
        return manager_path, (adb or adb_path or "")
    root, mgr, adb = detect_root()
    if mgr:
        logger.info("[模拟器路径] 自动探测到 MuMu：%s（manager=%s, adb=%s）",
                    root, mgr, adb or "(未找到)")
        return mgr, (adb or adb_path or "")
    return manager_path, adb_path
