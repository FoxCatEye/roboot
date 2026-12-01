# 项目总览：麻将自动化机器人

## 一、项目简介

基于 PySide6 的多机器人麻将自动化决策系统。通过 scrcpy 拉流截图、OpenCV 模板匹配 + 结构特征识别牌面，结合向听/进张推理引擎做出出牌决策，并通过 ADB 点击操作模拟器。

## 二、技术栈

| 组件 | 说明 |
|---|---|
| PySide6 6.11 | GUI 框架（QThread、QTableWidget、QTabWidget） |
| OpenCV | 模板匹配（TM_CCOEFF_NORMED）、颜色检测、霍夫圆 |
| scrcpy-server.jar v3.1 | H.264 拉流截图（低延迟） |
| ADB | 模拟器控制（input swipe / sendevent） |
| Python 3.10 | 运行环境（`.python/python.exe`） |

## 三、目录结构

```
test/
├── main.py                     # 应用入口
├── config/
│   ├── app_config.json         # 全局配置（UI开关、机器人列表、区域参数）
│   ├── app_config.py           # 配置读写（mtime感知缓存、原子写）
│   └── themes.py               # 界面主题
├── core/
│   ├── scrcpy_capture.py       # scrcpy 拉流 + H.264 解码 → 最新帧缓存
│   ├── screenshot_service.py   # 截图服务（scrcpy优先 / ADB raw回退）
│   ├── adb_wrapper.py          # ADB 封装（device list / display / touch）
│   ├── cv_matcher.py           # OpenCV 模板匹配器
│   ├── img_utils.py            # 图像读写（JPEG优先，省CPU）
│   └── coordinate_converter.py # 截图坐标 ↔ 设备坐标换算
├── advisor/
│   └── tiles.py                # 麻将推理内核（向听、进张、出牌评估）
├── robot/
│   ├── robot.py                # RobotLoop 主循环（截图→识别→决策→执行）
│   ├── manager.py             # RobotManager（待命/执行区、串行调度、重开局）
│   ├── recognizer.py           # MahjongRecognizer（花色结构特征 + 模板匹配）
│   ├── suit_classifier.py      # 花色分类器 + 按钮检测 + 按钮模版匹配
│   ├── screenshot_provider.py  # ScreenshotSnapshotProvider（截图→识别管线）
│   ├── decision_library.py     # 人工决策库（手牌局面 → 用户指定出牌）
│   ├── region_store.py         # 识别区域设置（hand/turn_prompt/caozuoqu/按钮）
│   ├── template_labeler.py     # 提取模版对话框（牌张/操作/其他/区域 4页签）
│   ├── engine/
│   │   ├── decision.py         # DecisionEngine（出牌决策引擎）
│   │   ├── state.py            # GameSnapshot / Decision / DiscardCandidate
│   │   └── strategy.py         # 策略引擎（禁用牌/风格/清一色偏好）
│   ├── knowledge_base/
│   │   └── projects/
│   │       └── rongchang_mahjong.json  # 荣昌麻将项目配置
│   ├── templates/mahjong/
│   │   ├── pai_zhang/{wan,tiao,tong}/  # 牌张模版（27张）
│   │   ├── buttons/            # 操作按钮模版（胡/碰/杠/过/继续游戏）
│   │   ├── others/             # 其他模版（含描述元数据）
│   │   └── regions.json        # 识别区域设置（用户自定义）
│   ├── ui/
│   │   ├── robot_panel.py      # 机器人面板（待命区+执行区双列表）
│   │   ├── robot_log_panel.py  # 右侧决策日志（每机器人独立面板）
│   │   ├── robot_dialog.py    # 新建机器人对话框
│   │   ├── decision_prompt.py # 决策确认弹窗（补充决策输入）
│   │   ├── crop_widget.py     # 可拖拽框选组件
│   │   └── prompt_learner.py  # （已移除，功能合并入提取模版）
│   └── tests/
│       └── test_decision.py    # 决策引擎单元测试（12项）
├── ui/
│   ├── main_window.py          # 主窗口（splitter 布局）
│   ├── functional_panel.py     # 功能面板（模拟器/模板/脚本/执行日志）
│   └── ...
├── screenshots/                # 截图缓存（JPEG，自动清理）
└── logs/                       # 运行日志
```

## 四、核心流程

### 4.1 机器人主循环（RobotLoop）

```
step()
  ├─ 重开局模式？→ _step_continue()：检测并点「继续游戏」
  ├─ 首出牌者未定？→ _step_probe()：
  │    ├─ 截图（轻量，不识别牌面）
  │    ├─ ① 查操作区按钮（碰/杠/胡）
  │    ├─ ② 查「请出牌」提示
  │    └─ 都没有 → 交出探测权 + 通知下一个
  └─ 正常轮转：
       ├─ acquire_turn()（串行调度，阻塞等待）
       ├─ _step_inner()：截图 → 识别 → 决策 → 执行
       └─ release_turn() + notify_check()
```

### 4.2 识别流程

```
recognize()
  ├─ _find_tiles_in_roi()：
  │    ├─ _locate_by_templates()：模板峰值定位（亚像素精确）
  │    └─ _locate_hand_segments()：暗缝切分（兜底）
  ├─ _best_kind_for_patch()：
  │    ├─ classify_suit()：花色结构特征（绿像素/竖条/圆形度）
  │    └─ 同花色内模板匹配（9选1）
  └─ GameSnapshot(hand, hand_boxes, hand_suits, drawn, discards)
```

### 4.3 花色识别（不依赖模板）

| 花色 | 绿像素 | 竖条块数 | 平均高宽比 |
|---|---|---|---|
| 万 | ≈0 | 0 | 0.48~0.77 |
| 条 | 0.17~0.33 | 2~6 | 1.20~2.72 |
| 筒 | 0.07~0.17 | 0 | 0.87~1.06 |

### 4.4 操作按钮检测（三层优先级）

```
① 按钮模版匹配（用户提取的按钮图案，TM_CCOEFF_NORMED ≥ 0.7）
   ← 最准，也是唯一能区分同色的「杠」和「碰」的手段
   ← 两阶段：先扫尺度 1.0（11~13ms），全部落空才多尺度扫描（~66ms），
     用于兼容 scrcpy 1920×888 与原图 2340×1080 之间的分辨率差异
② 单独区域（purpose=hu/gang/pong/chi）+ 亮度 mask 投影切分
③ caozuoqu 大区域 + 亮度 mask 投影切分，按主色分组命名

亮度 mask 用 Otsu 自适应（夹在 135~215）：
  桌面背景 V=74~104，按钮 V=197~253 → 用亮度而非饱和度最稳
  行投影分层 → 列投影切分（光晕凹谷天然分开粘连按钮）
  分组：红=hu、金=gold、灰 S<60=guo
  金色组按左右落名：左边=杠，右边=碰（两者色相完全相同，位置是唯一依据）
```
> 2026-10-23 修复：旧实现用「高饱和 + 圆形连通域 + 每色留一个」，
> 在四按钮齐全的画面上只能找到 1 个。详见 HANDOVER.md 第七节。

### 4.5 串行调度（多机器人）

```
启动 → 初始通知 → 队首探测
  ├─ 检测到「请出牌」→ 抢占首出牌权 → 决策 → 操作 → 交棒 + 通知
  ├─ 检测到操作按钮 → 单击 → 交棒 + 通知
  └─ 都没有 → 交出探测权 → 通知下一个 → 等待通知（不空转）
```

### 4.6 重开局流程（有人点「胡」）

```
点「胡」→ begin_restart()
  ├─ 停止所有问询
  ├─ 所有机器人检测并点「继续游戏」
  └─ 全部完成 → 重置队列 → 恢复问询
```

## 五、关键配置

### config/app_config.json

| 路径 | 默认值 | 说明 |
|---|---|---|
| `ui.show_robot_panel` | true | 显示机器人面板 |
| `ui.robot_list` | [] | 机器人列表（含 zone/dry_run/confirm_mode） |
| `ui.template_labeler` | {keep_ratio:0.9, trim_ratio:0.9} | 牌张提取参数 |

### regions.json（识别区域设置）

| key | purpose | rect（xyxy比例） | 说明 |
|---|---|---|---|
| hand | hand | [0.06, 0.80, 0.92, 1.0] | 手牌区 |
| turn_prompt | turn_prompt | [0.41, 0.70, 0.61, 0.80] | 请出牌提示区 |
| caozuoqu | other | [0.42, 0.50, 0.82, 0.74] | 操作按钮区 |

### rongchang_mahjong.json

| 段 | 说明 |
|---|---|
| `rules` | 花色（条/筒）、总张数72 |
| `behavior` | loop_interval_ms=800、dry_run=true |
| `strategy` | 禁用牌、风格、评分表 |
| `ui_regions` | 项目级区域定义（被 RegionStore 覆盖） |

## 六、坐标系统

```
截图坐标（scrcpy 1920×888）
  ↓ × (设备宽/截图宽)
设备坐标（ADB input，如 2340×1080）
  ↓ -d <display_id>
正确 display（MuMu 多标签 Display #9）
```

## 七、性能优化

| 优化项 | 改前 | 改后 |
|---|---|---|
| scrcpy 帧率 | max_fps=0（不限） | max_fps=5 |
| scrcpy 码率 | 8 Mbps | 2 Mbps |
| 截图格式 | PNG | JPEG q92 |
| 探测阶段 | 全量识别 5.5s/次 | 轻量截图 0.7s/次，2s间隔 |
| 识别速度 | 5.9s | 0.37s |

## 八、已知限制

1. **模板画法**：旧模板画法与当前游戏不一致时点数会认错（花色仍正确）
2. **万牌**：当前无万牌模板（需要用户学习）
3. **碰/杠/胡按钮**：颜色检测现在能稳定找出全部按钮位置（2026-10-23 修复），但「杠」与「碰」色相完全相同，同屏只有一个金色按钮时名字是猜的（默认 `pong`，点击坐标正确）。要准确区分必须用操作提取页签学按钮模版
4. **MuMu 触摸量程**：get_touch_ranges 在 MuMu 15.0 上返回 0，sendevent 路径不可用（降级为 input -d）
5. **单进程**：所有机器人在同一 Python 进程内（QThread）
