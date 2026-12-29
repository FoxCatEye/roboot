# -*- mode: python ; coding: utf-8 -*-
# 自动化测试工具打包配置（v1.5.0，用户 12-03）
#
# 用法：./.python/python.exe -m PyInstaller 打包.spec --noconfirm
# 产物：dist/自动化测试工具/  （onedir，启动快、杀毒误报少）
#
# 注意：
#   · robot/paths.py 已支持 frozen（exe 同级 templates/ 优先）
#   · 知识库 JSON、templates 随包分发
#   · 隐式 import：robot.stats.ydr_strategy（yaodiren 动态加载）
#     robot.projects.* 全部 handler（注册表 __import__ 动态加载）

import os

block_cipher = None

hiddenimports = [
    # 项目注册表动态 __import__（v1.4.148+）
    "robot.projects.yaodiren",
    "robot.projects.pdk",
    "robot.projects.mj_qijiang",
    "robot.projects.mj_rongchang",
    "robot.projects.mj_rongchang_yaojibian",
    "robot.projects.mj_xuezhan",
    # 幺地人统计策略（yaodiren 动态 __import__）
    "robot.stats.ydr_strategy",
    # 引擎子模块（部分经字符串引用）
    "robot.engine.pdk_cards",
    "robot.engine.pdk_moves",
    "robot.engine.pdk_strategy",
    "robot.engine.pdk_phase",
    "robot.engine.decision",
    "robot.engine.state",
    "robot.engine.rongchang_score",
    # 项目独立流程（importlib 动态加载，用户 12-25）
    "robot.flows.mj_qijiang_flow",
    "robot.flows.mj_rongchang_flow",
    "robot.flows.mj_rongchang_yaojibian_flow",
    "robot.flows.mj_xuezhan_flow",
    # 麻将推理内核（paths.load_tiles 动态挂 sys.path）
    "tiles",
    # UI
    "robot.ui.robot_panel",
    "robot.ui.robot_log_panel",
    "robot.ui.decision_prompt",
    "robot.ui.pdk_prompt",
]

a = Analysis(
    ["main.py"],
    pathex=[os.getcwd()],
    binaries=[],
    datas=[
        # 牌张模板（识别用，19MB）
        ("robot/templates", "robot/templates"),
        ("templates", "templates"),
        # 知识库（项目规则 JSON）
        ("robot/knowledge_base/projects", "robot/knowledge_base/projects"),
        # 应用图标
        ("assets/app_icon.png", "assets"),
        # 版本号（主窗口标题读取 exe 同级的 VERSION；"." = _internal 根）
        ("VERSION", "."),
    ],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 排除明显用不到的重模块（减小体积）
        "tkinter",
        "matplotlib",
        "numpy.testing",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtCharts",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="自动化测试工具",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # GUI 应用，无控制台
    icon="assets/app_icon.png" if os.path.exists("assets/app_icon.png") else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="自动化测试工具",
)
