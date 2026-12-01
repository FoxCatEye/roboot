# 项目文件清单

## 一、入口与构建

| 文件 | 行数 | 说明 |
|---|---|---|
| `main.py` | 89 | 应用入口，初始化 MainWindow |
| `start_hidden.py` | - | 隐藏窗口启动 |
| `package.py` | - | PyInstaller 打包脚本 |
| `preflight.py` | - | 预检脚本 |
| `test_gui.py` | - | GUI 测试脚本 |
| `requirements.txt` | - | Python 依赖 |

## 二、配置层（config/）

| 文件 | 行数 | 说明 |
|---|---|---|
| `config/__init__.py` | - | 包初始化 |
| `config/app_config.py` | 130 | 配置读写（mtime感知缓存、原子写） |
| `config/app_config.json` | - | 全局配置（UI开关、机器人列表、参数） |
| `config/themes.py` | - | 界面主题 |
| `config/robot_list_backup.json` | - | 机器人列表备份 |

## 三、核心层（core/）

| 文件 | 行数 | 说明 |
|---|---|---|
| `core/__init__.py` | - | 包初始化 |
| `core/scrcpy_capture.py` | 346 | scrcpy 拉流 + H.264 解码 → 最新帧缓存（max_fps=5, bitrate=2M） |
| `core/screenshot_service.py` | 458 | 截图服务（scrcpy优先/ADB raw回退，JPEG输出） |
| `core/adb_wrapper.py` | 418 | ADB 封装（device list / display / touch / screen size） |
| `core/cv_matcher.py` | 167 | OpenCV 模板匹配器（TM_CCOEFF_NORMED） |
| `core/img_utils.py` | - | 图像读写（支持 JPEG params） |
| `core/coordinate_converter.py` | - | 截图坐标 ↔ 设备坐标换算 |

## 四、麻将推理内核（advisor/）

| 文件 | 行数 | 说明 |
|---|---|---|
| `advisor/tiles.py` | 264 | 麻将推理内核（kind编码、向听、进张、出牌评估） |
| `advisor/capture.py` | - | 截图分析辅助 |
| `advisor/seg.py` | - | 手牌分割 |
| `advisor/test_tiles.py` | - | 测试 |
| `advisor/test_scale.py` | - | 缩放测试 |

## 五、机器人核心（robot/）

| 文件 | 行数 | 说明 |
|---|---|---|
| `robot/robot_main.py` | **2297** | RobotLoop 主循环 + Robot 类（截图→识别→决策→执行→点击） |
| `robot/manager.py` | 838 | RobotManager（待命/执行区、串行调度、重开局、通知机制） |
| `robot/recognizer.py` | 888 | MahjongRecognizer（花色特征+模板匹配、牌面定位、请出牌检测） |
| `robot/suit_classifier.py` | 704 | 花色分类器+按钮检测+按钮模版匹配+继续游戏检测 |
| `robot/template_labeler.py` | **1606** | 提取模版对话框（牌张/操作/其他/区域 4页签） |
| `robot/region_store.py` | 224 | 识别区域设置（hand/turn_prompt/caozuoqu/按钮） |
| `robot/screenshot_provider.py` | 178 | ScreenshotSnapshotProvider（截图→识别管线，light模式） |
| `robot/decision_library.py` | 160 | 人工决策库（手牌局面→用户指定出牌） |
| `robot/paths.py` | - | 路径辅助 |

## 六、决策引擎（robot/engine/）

| 文件 | 行数 | 说明 |
|---|---|---|
| `robot/engine/decision.py` | 294 | DecisionEngine（出牌决策、候选排序、策略应用） |
| `robot/engine/state.py` | 269 | GameSnapshot / Decision / DiscardCandidate 数据类 |
| `robot/engine/strategy.py` | 100 | 策略引擎（禁用牌/风格/清一色偏好） |

## 七、机器人UI（robot/ui/）

| 文件 | 行数 | 说明 |
|---|---|---|
| `robot/ui/robot_panel.py` | 886 | 机器人面板（待命区+执行区双列表、可编辑单元格） |
| `robot/ui/crop_widget.py` | 269 | 可拖拽框选组件（遮罩+黄框+8手柄） |
| `robot/ui/robot_dialog.py` | 236 | 新建机器人对话框 |
| `robot/ui/robot_log_panel.py` | 227 | 右侧决策日志（每机器人独立面板） |
| `robot/ui/decision_prompt.py` | 178 | 决策确认弹窗（补充决策输入+候选表） |

## 八、主界面（ui/）

| 文件 | 行数 | 说明 |
|---|---|---|
| `ui/main_window.py` | 325 | 主窗口（splitter布局、机器人面板+日志面板挂载） |
| `ui/functional_panel.py` | 1370 | 功能面板（模拟器/模板/脚本/执行日志） |
| `ui/general_settings_dialog.py` | - | 设置对话框 |
| `ui/script_dialog.py` | - | 脚本编辑对话框 |
| `ui/task_dialog.py` | - | 任务编辑对话框 |
| `ui/template_dialog.py` | - | 模板管理对话框 |
| `ui/role_region_dialog.py` | - | 角色区域对话框 |
| `ui/image_paste.py` | - | 图片粘贴 |
| `ui/tips.py` | - | 提示气泡 |

## 九、服务层（services/）

| 文件 | 行数 | 说明 |
|---|---|---|
| `services/emulator_manager.py` | 242 | 模拟器管理（MuMu实例、display解析、点击转发） |
| `services/script_engine.py` | 978 | 脚本执行引擎 |
| `services/template_manager.py` | 1309 | 模板管理 |
| `services/dealer_client.py` | - | 发牌器客户端 |
| `services/dealer_code.py` | - | 发牌器编码 |
| `services/replay_client.py` | - | 回放客户端 |
| `services/replay_script_builder.py` | - | 回放脚本构建 |

## 十、测试（robot/tests/）

| 文件 | 行数 | 说明 |
|---|---|---|
| `robot/tests/test_decision.py` | 314 | 决策引擎测试（12项，含测试隔离） |
| `robot/tests/test_buttons.py` | - | 按钮检测测试 |
| `robot/tests/test_continue.py` | - | 继续游戏流程测试 |
| `robot/tests/test_deadlock.py` | - | 死锁测试 |
| `robot/tests/test_gang.py` | - | 杠牌测试 |
| `robot/tests/test_meld_turn.py` | - | 副露回合测试 |
| `robot/tests/test_melds.py` | - | 副露测试 |
| `robot/tests/test_zimo.py` | - | 自摸测试 |
| `robot/tests/test_button_merge.py` | - | 按钮合并测试 |
| `robot/tests/test_no_emulator.py` | - | 无模拟器测试 |

## 十一、数据文件

### 项目配置
- `robot/knowledge_base/projects/rongchang_mahjong.json` — 荣昌麻将项目（规则/策略/区域）

### 识别区域
- `robot/templates/mahjong/regions.json` — 用户自定义区域（hand/turn_prompt/caozuoqu）

### 牌张模版
- `robot/templates/mahjong/pai_zhang/{wan,tiao,tong}/*.png` — 27张牌张模板
- `robot/templates/mahjong/pai_zhang/_backup_old/` — 旧模板备份（画法不一致）
- `robot/templates/mahjong/pai_zhang/from_screenshot/` — 早期提取的碎片（废弃）
- `robot/templates/mahjong/pai_zhang/learned/` — 早期学习碎片（废弃）

### 按钮模版
- `robot/templates/mahjong/buttons/` — 胡碰杠过继续游戏 按钮模板
- `robot/templates/mahjong/buttons/buttons.json` — 按钮元数据

### 其他模版
- `robot/templates/mahjong/others/` — 通用模版（请出牌/结算/准备等）
- `robot/templates/mahjong/others/others.json` — 模版元数据
- `robot/templates/mahjong/others/_bak/` — 备份

### 决策库
- `robot/decision_library.json` — 人工补充决策记录

### 脚本/任务
- `scripts/*.json` — 自动化脚本
- `tasks/*.json` — 任务定义
- `robot/scripts/*.json` — 机器人脚本
- `robot/tasks/*.json` — 机器人任务

## 十二、文档

| 文件 | 说明 |
|---|---|
| `robot/PROJECT_OVERVIEW.md` | 项目总览（架构/流程/配置/性能） |
| `robot/HANDOVER.md` | 交接文件（状态/代码路径/调试/扩展） |
| `robot/README.md` | 机器人模块说明 |
| `robot/knowledge_base/projects/README.md` | 知识库说明 |
| `CHANGELOG.md` | 变更日志 |
| `HANDOVER.md` | 根目录交接文件 |
| `REVIEW-2026-10-12.md` | 代码评审记录 |

## 十三、临时/调试（可清理）

- `_scratch/` — 探测脚本和实验代码
- `screenshots/` — 截图缓存（自动清理，JPEG）
- `logs/` — 运行日志
- `robot/logs/` — 机器人日志
- `robot/screenshots/` — 机器人截图
- `design/` — 设计概念生成脚本

## 统计

- Python 源文件：约 90 个
- 核心代码：~16,000 行
- 最大文件：`robot/robot_main.py`（2297行）
- 数据文件：JSON 配置 + PNG 模板
- 测试：12 项单元测试 + 多个专项测试
