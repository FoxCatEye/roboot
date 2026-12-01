# 情怀麻将自动化测试工具

[English](./README_EN.md) | 中文

## 项目简介

一款面向 Android 模拟器/真机的自动化游戏测试工具，支持麻将、幺地人、跑得快等多种游戏的自动识别、自动决策与自动操作。

### 核心能力

- 🎯 **智能识别**：基于模板匹配与颜色分割的手牌、按钮、界面识别
- 🧠 **决策引擎**：麻将听牌分析、幺地人/跑得快策略算法
- 🤖 **多机器人**：支持多设备并发自动化，互相同步状态
- 📊 **统计报表**：幺地人专用统计与 HTML 报表生成
- 🔄 **双识别模式**：支持截屏识图模式与 Poco 控件树模式

### 支持的游戏

| 游戏项目 | 项目 ID | 说明 |
|---------|---------|------|
| 荣昌麻将 | `rongchang_mahjong` | 经典川麻 |
| 綦江麻将 | `qijiang_mahjong` | 倒倒胡玩法 |
| 血战麻将 | `xuezhan_mahjong` | 血流成河 |
| 荣昌幺鸡变 | `rongchang_yaojibian` | 幺鸡作为赖子 |
| 幺地人 | `yaodiren` | 长牌玩法，独立统计 |
| 跑得快 | `pdk_paodekuai` | 扑克牌游戏 |

## 技术架构

### 分层架构

```
┌─────────────────────────────────────────┐
│           UI 层 (PySide6)               │
│  主界面 / 机器人面板 / 模板管理 / 脚本   │
├─────────────────────────────────────────┤
│         服务层 (services)               │
│  脚本引擎 / 模板管理 / 回放服务         │
├─────────────────────────────────────────┤
│         核心层 (core)                   │
│  ADB 封装 / 截图服务 / 坐标转换 / CV   │
├─────────────────────────────────────────┤
│         机器人层 (robot)                │
│  循环调度 / 识别器 / 决策引擎 / 统计    │
├─────────────────────────────────────────┤
│         推理内核 (advisor)              │
│  麻将牌理 / 向听数 / 胡牌判定           │
└─────────────────────────────────────────┘
```

### 关键技术选型

| 类别 | 技术方案 |
|------|----------|
| 图形界面 | PySide6 (Qt for Python) |
| 设备通信 | ADB (Android Debug Bridge) |
| 屏幕录制 | scrcpy |
| UI 控件识别 | Poco SDK |
| 图像处理 | OpenCV (cv2) |
| 打包发布 | PyInstaller |

## 目录结构

```
automation-script/
├── main.py                 # 应用入口
├── config/                 # 配置层
│   └── app_config.py       # 应用配置
├── core/                   # 核心功能
│   ├── adb_wrapper.py      # ADB 封装
│   ├── screenshot_service.py  # 截图服务
│   ├── scrcpy_capture.py  # scrcpy 快速截图
│   └── cv_matcher.py       # 模板匹配
├── advisor/                # 麻将推理内核
│   └── tiles.py            # 听牌/胡牌算法
├── robot/                  # 机器人核心
│   ├── robot_main.py       # 机器人主循环
│   ├── manager.py          # 机器人管理器
│   ├── recognizer.py       # 识别器
│   ├── poco_game_provider.py  # Poco 游戏接口
│   ├── engine/             # 决策引擎
│   │   ├── decision.py     # 决策入口
│   │   ├── strategy.py     # 策略引擎
│   │   ├── pdk_cards.py    # 跑得快牌型
│   │   ├── pdk_strategy.py # 跑得快策略
│   │   └── state.py        # 游戏状态模型
│   ├── stats/              # 统计模块
│   │   ├── recorder.py     # 记录器
│   │   ├── ydr_analyzer.py # 幺地人分析
│   │   └── report_html.py  # HTML 报表
│   ├── projects/           # 项目处理器
│   │   └── yaodiren.py     # 幺地人处理器
│   └── ui/                 # 机器人 UI
│       └── robot_panel.py  # 机器人面板
├── services/               # 服务层
│   ├── script_engine.py    # 脚本引擎
│   ├── template_manager.py # 模板管理
│   └── emulator_manager.py # 模拟器管理
├── ui/                     # 主界面
│   └── main_window.py      # 主窗口
├── design/                 # UI 主题设计
└── templates/              # 识别模板
    └── mahjong/
        ├── pai_zhang/      # 牌张模板
        ├── buttons/        # 按钮模板
        └── others/         # 其他界面模板
```

## 快速开始

### 环境要求

- Python 3.10+
- Android 模拟器 (夜神/Nox, 雷电, MuMu 等) 或真机
- ADB 已配置并加入 PATH

### 安装依赖

```bash
pip install -r requirements.txt
```

### 启动应用

```bash
python main.py
```

或使用打包后的可执行文件：

```bash
# 首次打包
python package.py

# 运行打包后的程序
./dist/automation-script/automation-script.exe
```

## 使用指南

### 1. 连接设备

在「模拟器」区域点击「刷新」按钮，发现模拟器后点击「连接」。

### 2. 创建机器人

1. 点击机器人面板的「+」按钮
2. 选择游戏项目（如「荣昌麻将」）
3. 选择绑定的模拟器
4. 设置运行模式（自动/人工确认）
5. 点击「确定」

### 3. 启动自动化

选中机器人行，点击「启动」按钮，机器人将自动：
- 进入游戏房间
- 识别手牌
- 根据策略出牌/碰杠/胡牌
- 处理结算与重开

### 4. 查看统计（幺地人）

停止运行后自动生成统计报表：
- 每局手牌详情
- 坨/卯数统计
- 番数/吐火统计
- HTML 格式便于分享

## 配置说明

### 通用设置

入口：「功能面板」→「设置」

| 配置项 | 说明 | 生效范围 |
|--------|------|----------|
| 截屏等待(秒) | 每次截屏后等待时间 | 全局 |
| 出牌重试次数 | 出牌失败时的重试次数 | 机器人 |
| 决策库路径 | 自定义决策库位置 | 全局 |

### 识别模式

支持两种识别方式：

1. **识图模式**：通过截图+模板匹配识别手牌和按钮
2. **Poco 模式**：通过控件树直接读取游戏界面元素

Poco 模式优势：
- 识别更精准，不受截图画质影响
- 支持更多控件交互
- 响应速度更快

## 开发指南

### 运行测试

```bash
cd robot
python -m pytest tests/ -v
```

或运行单个测试文件：

```bash
python robot/tests/test_decision.py
```

### 添加新游戏项目

1. 在 `robot/knowledge_base/projects/` 下创建项目配置文件
2. 实现 `ProjectHandler` 子类
3. 在 `robot/projects/__init__.py` 注册

### 扩展决策逻辑

修改 `robot/engine/decision.py` 中的决策算法，或在知识库中配置策略规则。

## 常见问题

### 启动报错

检查 ADB 是否正常运行：
```bash
adb devices
```

### 模板匹配效果差

1. 在「模板管理」中重新采集模板
2. 调整模板匹配阈值
3. 确保识别区域配置正确

### 机器人卡住不动

1. 检查日志面板的输出
2. 确认游戏是否进入正确界面
3. 尝试切换识别模式

## 版本历史

详见 [CHANGELOG.md](./CHANGELOG.md)

当前版本：查看 [VERSION](./VERSION) 文件

## 许可证

本项目仅供学习与测试使用，请勿用于商业目的。

## 联系方式

如有问题，请提交 Issue 或联系项目维护者。