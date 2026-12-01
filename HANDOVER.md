# 自动化测试工具 · 交接文档

> 情怀麻将自动化测试工具（PySide6 + ADB + OpenCV）
> 当前版本：**v1.7.0**（2026-09-04）
> 项目根目录：`E:\Test_project\test\`
> 打包输出：`E:\Test_project\test\Release\自动化脚本1.7.0\`
> 
> ⚠️ 2026-10-12 走查：本文件部分描述已与代码不一致，已修正主要偏差；完整走查报告见 `REVIEW-2026-10-12.md`。

---

## 1. 项目概览

桌面应用，用于在 MuMu 模拟器集群上自动跑情怀麻将 APP 的测试脚本：
- **画面识别**：OpenCV 模板匹配识别按钮/弹窗/出牌图标；两级（缩略图粗匹配 → 精匹配）提速
- **驱动控制**：通过 ADB 模拟点击、滑动、截屏
- **快速截图**：scrcpy 后台 H.264 拉流（约 50ms/张），失败自动回退 raw/exec-out
- **回放脚本**：回放码 → 自动生成"建房 → 配牌 → 加入 → 准备 → 摸牌/出牌"完整脚本
- **脚本编排**：树形结构管理"步骤 → 脚本 → 任务"，支持普通/通用/回放三种类型
- **类型分层**：4 级分类（类型1~类型4），支持空级联（空类型以上级为准）
- **多模拟器**：可同时连接多台 MuMu 实例并行执行

---

## 2. 技术框架

### 2.1 分层架构

```
┌───────────────────────────────────────────────┐
│  UI 层（PySide6 / Qt Widgets）                 │
│  main_window / functional_panel / 各对话框     │
├───────────────────────────────────────────────┤
│  业务层（services/）                           │
│  emulator_manager / template_manager           │
│  script_engine / replay_client / dealer_client │
├───────────────────────────────────────────────┤
│  核心层（core/）                               │
│  adb_wrapper / screenshot_service              │
│  scrcpy_capture / cv_matcher / img_utils       │
├───────────────────────────────────────────────┤
│  设备层（MuMu 模拟器 × N，经 ADB 连接）        │
└───────────────────────────────────────────────┘
```

### 2.2 技术选型表

| 层面 | 技术 | 用途 |
|---|---|---|
| GUI | PySide6 6.11（Qt Widgets，不开 QML） | 主窗口 / 对话框 / 信号槽 |
| 界面主题 | QSS 调色板（`config/themes.py`，5 套主题） | 深色 / 亮色玻璃 / 薄荷 / 亮紫 / 天蓝 |
| 设备控制 | ADB（`adb_wrapper`，subprocess 封装，隐藏 cmd 窗口） | 点击 / 滑动 / 截图 / 启动 APP |
| 快速截图 | scrcpy v3.1 服务端 + PyAV(av) 解码 H.264 | 后台拉流，截图 ~50ms/张 |
| 画面识别 | OpenCV `matchTemplate` + numpy | 模板匹配（缩略图粗匹配 → 精匹配 + ROI） |
| 脚本引擎 | 自定义 `ScriptEngine`（QThread 后台执行） | 步骤执行 / 重试 / 画面确认 / 任务调度 |
| 回放数据 | urllib + SSE 流解析（`replay_client`） | 回放码 → 回放步骤 |
| 配牌服务 | urllib + 二进制 Base64 协议（`dealer_client`） | 按回放牌库配置房间 |
| 房间号获取 | Windows 系统剪贴板 | 点击"复制房间号"后读取 |
| 打包分发 | PyInstaller（onedir + `--collect-all av`） | 生成 exe + `_internal/` |
| 运行环境 | Python 3.10.11（项目自带 `.python/`） | 运行 / 预检 / 打包 |

### 2.3 关键通信方式

- **Qt Signal/Slot**：UI 线程内 + 跨线程（后台 QThread → 主线程，如执行进度、scrcpy 就绪日志、tips）
- **ADB**：`subprocess` 调用 `adb.exe`（`CREATE_NO_WINDOW` 隐藏黑窗）
- **scrcpy**：adb forward + TCP socket（abstract socket `scrcpy`，video + control 双通道）
- **回放分析**：HTTP GET + SSE 事件流（`http://192.168.31.130:8900/api/replay`，8s 超时）
- **配牌**：HTTP GET + Base64 二进制 body（`192.168.31.227:8080` 或 `192.168.31.130:11016`，8s 超时）

### 2.4 数据流（一次脚本执行）

```
模拟器画面 → scrcpy/raw 截图 → PNG 缓存
         → cv_matcher 粗匹配+精匹配 → 目标坐标
         → ADB 点击 → 画面确认（模板消失即提前继续）
         → 执行结果 → 日志面板（含 scrcpy 就绪深绿提示）
```

---

## 3. 目录结构

```
E:\Test_project\test\
├── main.py                    # 入口：实例化 ADB / CV / Service / UI
├── package.py                 # 打包脚本：预检 + PyInstaller + 版本管理（支持 --keep）
├── preflight.py               # 打包预检：导入检查 + Qt 类名扫描 + 主窗口无头实例化
├── requirements.txt           # 依赖清单
├── VERSION                    # 当前版本号
├── CHANGELOG.md               # 版本变更记录
├── HANDOVER.md                # 本文档
├── scrcpy-server.jar          # scrcpy v3.1 服务端（打包进 exe 同级目录，截图用）
├── REVIEW-2026-10-12.md       # 2026-10-12 代码走查报告（只读走查产出）
├── template_last_settings.json # 模板编辑弹窗上次设置持久化（跨版本未随 CONFIG_FILES 迁移）
│
├── _scratch/                  # 走查时归档的调试残留（_probe_* / _t_* / _roi_* / _e.* 等，非源码）
├── design/                    # 主题可视化设计稿（gen_hi_fi.py 生成 concept_light-*.png 对应 themes.py 4 套亮色主题；另有 4 张深色风格探索；主程序零引用）
│
├── config/
│   ├── app_config.py          # 配置读写工具（get / set_val / base_dir / full_path）
│   ├── app_config.json        # 运行时配置（运行时可写）
│   └── themes.py              # 主题系统：5 套调色板 QSS + 语义色
│
├── core/                      # 与设备交互的底层能力
│   ├── adb_wrapper.py         # ADB 命令封装（截图/点击/滑动/启动 APP，隐藏 cmd 窗口）
│   ├── scrcpy_capture.py      # scrcpy 快速截图：推 jar → 起 server → 双 socket → H.264 解码缓存最新帧
│   ├── screenshot_service.py  # 截屏服务（scrcpy 优先 → raw → exec-out → 多物理屏，画面变化检测）
│   ├── cv_matcher.py          # OpenCV 模板匹配（缩略图粗匹配 + 精匹配 + ROI）
│   ├── coordinate_converter.py# 坐标转换（逻辑坐标 ↔ ADB 物理坐标）
│   └── img_utils.py           # 图像工具（缩放/裁剪/编码/中文路径安全写盘）
│
├── services/                  # 业务层
│   ├── emulator_manager.py    # 模拟器发现/连接/状态
│   ├── template_manager.py    # 模板元数据 + 类别管理 + 文件夹↔类型关联
│   ├── script_engine.py       # 脚本执行（重试/停止/画面确认提前继续）+ TaskEngine（任务 CRUD，实际调度在 ui/functional_panel.py:TaskRunThread）
│   ├── replay_client.py       # 回放分析客户端（SSE 拉取回放数据，8s 超时）
│   ├── replay_script_builder.py # 回放数据 → 完整脚本生成器（建房/配牌/摸牌/出牌）
│   ├── dealer_client.py       # 配牌客户端（按回放牌库配置房间，8s 超时）
│   └── room_ocr.py            # 遗留 OCR 兜底（源码仍保留但 PyInstaller 未收集；房间号走剪贴板方案，建议加 DEPRECATED 头或删除）
│
├── ui/                        # 视图层
│   ├── main_window.py         # 主窗口：状态栏、托盘、主题、布局
│   ├── functional_panel.py    # 4 列：模拟器 / 模板 / 脚本 / 任务 + 日志
│   ├── (display_panel.py 已删除，全项目零引用，走查报告 T12)
│   ├── general_settings_dialog.py # 通用设置：等待/重试/点击间隔/scrcpy 开关等
│   ├── template_dialog.py     # 模板新增/编辑弹窗
│   ├── script_dialog.py       # 脚本编辑弹窗（含回放码生成 + 图片粘贴）
│   ├── image_paste.py         # 图片粘贴支持：ImagePasteTextEdit + ThumbnailStrip + PasteManager
│   ├── (replay_script_dialog.py 已删除，回放生成流程内联在 script_dialog.py:223-262)
│   ├── task_dialog.py         # 任务编辑弹窗
│   ├── role_region_dialog.py  # 识别区域框选对话框（庄/闲绑定用）
│   └── tips.py                # 居中大字体提示（主题配色 + 渐隐消失）+ 秒数格式化
│
├── templates/                 # 模板图片及元数据（源码工作区默认数据）
│   ├── _meta.json             # 模板注册表（key → path/cat1-4/keywords）
│   ├── _categories.json       # 4 级类型清单
│   ├── _folder_map.json       # 文件夹 ↔ 类型 关联映射
│   ├── <cat1>/<cat2>/<cat3>/<cat4>/xxx.png
│   └── common/                # 公共模板
│
├── scripts/                   # 脚本 JSON + 参考图
│   └── _images/               # 脚本编辑时粘贴的参考图（随脚本保存/删除）
├── tasks/                     # 任务 JSON
├── screenshots/               # 截屏缓存（自动清理，仅保留 5 张）
│   └── crops/                 # 模板裁剪预览缓存（已纳入自动清理）
├── logs/                      # 应用日志
├── assets/
│   └── app_icon.png           # 应用图标（窗口/任务栏/托盘）
│
└── Release/                   # 打包产物（各历史版本）
    ├── 自动化脚本1.5.4/       # 历史版本完整可运行包
    ├── 自动化脚本1.6.8/
    ├── 自动化脚本1.6.9/
    └── 自动化脚本1.7.0/      # 当前最新版本

    每个 Release 子目录结构：
    ├── 自动化脚本{版本}.exe
    ├── _internal/             # PyInstaller 解压依赖（含 av 库 + av.libs DLLs）
    ├── scrcpy-server.jar      # 打包时自动复制到 exe 同级
    ├── templates/             # 该版本的用户数据
    ├── scripts/
    ├── tasks/
    ├── config/app_config.json
    ├── logs/app.log
    └── screenshots/           # 运行时截屏缓存
```

> 备注：源码目录的 `templates/` `scripts/` `tasks/` 是开发默认值，
> 用户实际运行数据在 `Release/自动化脚本{版本}/` 下的同名目录中。
> 打包脚本会自动从最近一版 Release 复制数据到新版本。

---

## 4. 核心数据模型

### 4.1 模板（templates/_meta.json）
```json
{
  "1筒": {
    "path": "mahjong/公共/牌张/筒/1筒.png",
    "category1": "麻将", "category2": "公共", "category3": "牌张", "category4": "筒",
    "keywords": "1筒", "roi": [x, y, w, h],
    "threshold": 0.8
  }
}
```

### 4.2 类别（templates/_categories.json）
```json
{
  "category1": ["麻将"],
  "category2": { "麻将": ["公共"] },
  "category3": { "麻将/公共": ["牌张"] },
  "category4": { "麻将/公共/牌张": ["筒", "条", "万"] }
}
```
**空级联规则**：新增模板时，某一级类型若为空，则视为等于上一级（空级联到上级有效类型）。

### 4.3 文件夹 ↔ 类型 关联（templates/_folder_map.json）
```json
{
  "dirs": { "mahjong/公共/牌张/筒": "麻将/公共/牌张/筒", ... },
  "names": { "麻将/公共/牌张/筒": "mahjong/公共/牌张/筒", ... }
}
```
- 双路径注册：中英双名都登记，识别时双向查找
- 拼音反查：`pai_zhang` → 牌张（基于 pypinyin）
- 失效自愈：文件夹被删 / 改名后刷新时自动从 `_meta.json` 和 `_categories.json` 中清理

### 4.4 脚本（scripts/*.json）
```json
{
  "name": "回放_10003413",
  "script_type": "replay",   // normal | general | replay（字段名 `script_type`，replay 值保存后仍会加载，但树内暂未分组）
  "description": "回放分析文本（保存时写入，编辑时无需重连分析工具）",
  "steps": [
    {"action": "touch", "template_name": "join", "emulator_index": 2, "click_count": 2, "wait_seconds": 1, "note": "闲家快速加入"},
    {"action": "deal_cards", "template_name": "@room_id", "wait_seconds": 1,
     "note": "按回放牌库调配本局牌局",
     "payload": {"room_id": "@room_id", "cards": "0106,...", "host": "192.168.31.227"}},
    {"action": "get_room_id", "template_name": "fuzhifjh", "context_var": "room_id", "wait_seconds": 1,
     "payload": {"copy_template": "fuzhifjh"}},
    {"action": "bind_role", "template_name": "庄", "role_names": ["庄", "闲1"], "wait_seconds": 1},
    {"action": "draw_card", "template_name": "7筒", "emulator_index": "@庄", "wait_seconds": 1,
     "note": "「庄」摸牌 7筒（摸牌区域识别）"},
    ...
  ]
}
```
步骤动作：`touch`（点击模板）/ `draw_card`（摸牌区域识别）/ `deal_cards`（配牌）/ `get_room_id`（剪贴板取房间号）/ `bind_role`（庄闲绑定）/ `wait` / `select_emulator` 等。
- `@角色` 形式：`emulator_index` 用 `@庄`/`@闲1` 动态绑定实际模拟器
- `@变量` 形式：`template_name`/`payload` 中 `@room_id` 运行时从上下文读取

### 4.5 任务（tasks/*.json）
```json
{
  "name": "测试任务",
  "scripts": ["回放_10003413", "创建宜宾麻将2人房间到开局"]
}
```

### 4.6 通用设置（app_config.json）
```json
{
  "ui": {
    "default_wait_seconds": 1,      // 通用等待秒数（步骤默认等待）
    "touch_retry_count": 3,         // 出牌重试次数
    "click_interval": 0.1,          // 多次点击间最小间隔（秒）
    "retry_interval": 2.0,          // 步骤失败重试等待间隔
    "guo_interval": 1.0,            // 点"过"后等待
    "confirm_after_click": true,    // 点击后画面确认提前继续
    "theme": "dark"
  },
  "screenshot": { "use_scrcpy": true, "cache_dir": "screenshots", "interval_ms": 3000 }
}
```

---

## 5. 关键流程

### 5.1 截图链路（ScreenshotService.take_screenshot）
```
1. scrcpy 优先：读后台拉流最新帧 → 写 PNG（~50ms）
   ├─ 按 serial 缓存 ScrcpyCapture（连接后 prewarm 预热，1.5s 延迟后台启动）
   ├─ 按模拟器解析游戏实际 display_id（多物理屏模拟器游戏可能在 display>0）
   └─ 启动失败 → 回退 raw，日志黄色警告
2. 单显示：raw screencap（本地 RGBA→BGR 解码，~0.8s）→ exec-out -p → screencap+pull
3. 多物理显示：逐屏截图取最佳（best score）
截图缓存自动清理，仅保留最近 5 张。
```

### 5.2 scrcpy 快速截图（core/scrcpy_capture.py）
```
1. 推送 scrcpy-server.jar 到 /data/local/tmp/，pkill 清理旧 server
2. app_process 启动 Server，参数 key=value（v3.1 协议）：
   tunnel_forward=true send_frame_meta=false display_id=<游戏实际显示>
3. 两条 adb forward → 同一 abstract socket "scrcpy"（先 video 后 control）
4. 读握手：dummy(1B) + 设备名(64B) + codec(4B "h264") + width(4B BE) + height(4B BE)
5. 读裸 Annex B H.264 流（sendFrameMeta=false 无长度前缀）→ av(FFmpeg) parse+decode
6. 后台线程持续拉流，缓存最新 BGR 帧；get_frame() 即读缓存（~0ms）
依赖：PyAV(av) + av.libs DLLs（打包时 --collect-all av）；失败自动回退 raw
```

### 5.3 回放脚本生成（script_dialog / replay_script_dialog）
```
输入回放码 → replay_client.fetch_replay（http://192.168.31.130:8900/api/replay, 8s 超时）
  → replay_script_builder.build_replay_script：
     [0] bind_role 庄闲绑定
     [1..] 建房 → get_room_id(剪贴板) → deal_cards(配牌) → 加入 → 关GPS → 准备
     [N..] #003+ 局内步骤：出牌=双击牌模板；摸牌=draw_card 摸牌区域识别；胡=点 hu
生成时把回放分析文本存入 script.description；保存后编辑时无需重连分析工具
```

### 5.4 脚本执行（ScriptEngine）
```
FunctionalPanel → ScriptEngine.run_script
  └─ for each step:
       ├─ action: touch / draw_card / deal_cards / get_room_id / bind_role / wait / select_emulator
       ├─ 失败重试（出牌按配置次数，摸牌最多3次并自动点"过"）
       ├─ 点击后画面确认：模板消失即提前继续（不睡满等待）
       └─ 状态推送到日志面板（含 scrcpy 就绪深绿日志）
```

### 5.5 模拟器发现（启动时 + 用户点击「刷新」）
```
EmulatorManager.refresh_instances
  └─ MuMu 多开管理器 `info -v all` 解析（`emulator_manager.py:46`）
  └─ MuMu 多开管理器 状态机：stopped / starting / start_finished / connected
  └─ 状态通过 em.instances[].connected 反馈给 UI
```

---

## 6. UI 布局

主窗口 1536×864（1920×1080 × 0.8）：

```
┌────────┬────────────────┬────────────┬───────────┐
│ 模拟器 │     模板       │   脚本     │   任务    │
│  列表  │ 树形（4 级）   │ 普通/通用(2 root) │           │
│        │ + 刷新/新增    │            │           │
│        ├────────────────┴────────────┴───────────┤
│        │              日志面板                   │
└────────┴────────────────────────────────────────┘
```

- **首次打开** 4 等分；**后续**沿用上次分隔条位置（`app_config.json.ui.splitter_state`）
- 模拟器行内：左侧文字，右侧按钮（`连接`/`断开` 切换）
- 模板树右键：编辑/重命名/删除（空类型/模板均可删）
- 通用设置按钮位于模拟器列底部；主题下拉位于日志区顶部（含等待/重试/点击间隔/scrcpy 开关/画面确认开关）
- tips 提示：居中大字体、主题配色、1s 后渐隐消失（成功/失败提示均用 tips，无需点确定）
- 执行日志：彩色分级（info/success/warn/error/scrcpy 深绿），scrcpy 就绪时提示

---

## 7. 关键设计决策

| 决策 | 原因 |
|---|---|
| **scrcpy 优先截图** | raw screencap 设备端 PNG 编码慢（1-8s）；scrcpy 后台拉流读最新帧 ~50ms |
| **多物理屏 display_id 解析** | MuMu 模拟器可能有多个物理显示，游戏运行在 display>0（如 9），需逐台解析 |
| **scrcpy 无条件优先** | 与物理显示数无关，所有模拟器都可用，失败才回退多显示逻辑 |
| **截图缓存仅留 5 张** | 减少磁盘占用；执行时实时生成 |
| **回放脚本保存 description** | 分析工具连不上时编辑脚本仍可用已存描述，无需重连 |
| **tips 替代弹窗** | 所有提示（成功/失败）用居中大字体 tips，1s 渐隐，不阻塞操作 |
| **连接时 prewarm scrcpy** | 连接后 1.5s 后台预热拉流，首次截图无需等待启动 |
| **隐藏 cmd 窗口** | 所有 adb/subprocess 调用加 CREATE_NO_WINDOW，避免执行时弹黑窗 |
| **首次 4 等分 + 续用上次尺寸** | 用户体验：避免每次启动都要拖分隔条 |
| **类型为空视为上级** | 用户场景：4 级太细，多数情况只用前 2~3 级 |
| **文件夹 ↔ 类型 持久化** | 资源管理器改名/移动后软件内不出现重复类型 |
| **拼音反查** | 软件名是英文（`pai_zhang`），但类型名是中文（牌张），需双向桥接 |
| **每行 inline 按钮** | 减少点击路径：连接/断开无需选中行再点底部按钮 |
| **预检三道关** | 打包前自动捕获"NameError: QTreeWidgetItemIterator"类未导入类错误 |
| **普通设置同步已有脚本** | 通用等待秒数变化时，脚本中等于旧默认值的步骤自动更新为新默认值 |

---

## 8. 打包流程

```powershell
cd E:\Test_project\test
.\.python\python.exe package.py             # 小版本 +1（如 1.6.9 → 1.7.0）
.\.python\python.exe package.py --minor     # 中版本 +1（如 1.1.x → 1.2.0）  注意 1.1.9 才会进位到 1.2.0
.\.python\python.exe package.py --major     # 大版本 +1
.\.python\python.exe package.py --keep      # 版本不变，覆盖重建同版本目录（保留数据）
```

打包步骤：
1. **预检**（preflight.py）：
   - 所有模块可导入
   - 代码中使用的 Qt 类都已 import（静态扫描 + 去除字符串/注释/QSS）
   - `MainWindow()` 在 offscreen 平台可正常实例化
2. **版本号计算**（`bump_version`）：逢 10 进位；`--keep` 时版本不变
3. **PyInstaller onedir 打包**（`--collect-all av` 收集 PyAV 解码库，jar 打进 exe 同级）
4. **数据迁移**：从上一版本 Release 目录复制 `templates/`、`scripts/`、`tasks/`、`config/app_config.json`
5. **运行时一次性迁移**：`RUNTIME_MIGRATE.flag` 触发时把旧运行数据搬入新版本目录
6. `--keep` 模式：构建前备份现有数据 → 构建后恢复，不写 VERSION/CHANGELOG

输出位置：`E:\Test_project\test\Release\自动化脚本{版本}\自动化脚本{版本}.exe`

---

## 9. 版本规则

**逢 10 进位**：
- patch：`X.Y.9` → `X.(Y+1).0`
- minor：`X.9.x` → `(X+1).0.0`
- major：`X.Y.z` → `(X+1).0.0`

例：
- 1.0.8 → 1.0.9 → **1.1.0**（patch 9 进位）
- 1.1.8 → 1.1.9 → **1.2.0**
- 1.9.0 → **2.0.0**（minor 9 进位）

---

## 10. 常见问题排查

### 10.1 启动报错
- `FileNotFoundError: ...\config\app_config.json` → 旧版本残留，运行新版自动迁移或手动复制
- `NameError: QTreeWidgetItemIterator is not defined` → 漏 import，重新 `python package.py` 会触发预检捕获

### 10.2 模板树有重复/幽灵类型
点「刷新」按钮即可，模板管理器会自动：
- 清理磁盘已删除的文件夹对应类型
- 合并英文幽灵类型（`pai_zhang` → 牌张）
- 归一同一张图的双套 key

### 10.3 截图很慢（未走 scrcpy）
- 看 exe 同级 `scrcpy_diag.log`：会记录 scrcpy 各失败环节（av 导入/jar/server/握手/首帧超时）
- 常见原因：`screenshot.use_scrcpy` 关闭、jar 缺失、av 库导入失败、多物理屏 display_id 解析错误
- 执行日志应出现深绿"scrcpy 快速截图已就绪（地址）"；若出现黄色"scrcpy 启动失败"则看 diag 日志定位

### 10.4 右1模拟器识别的画面不是游戏画面
- 该模拟器可能有多个物理显示，游戏运行在 display>0（如 display 9）
- 程序已按模拟器解析游戏实际 display_id 并缓存 60s，无需手动配置

### 10.5 打包失败
1. 预检失败 → 按 preflight 报错修代码
2. PyInstaller 失败 → 删 `build_release/` 和 `__pycache__/` 后重试
3. exe 启动崩溃 → 看 `logs/app.log` 末尾

### 10.6 回放脚本生成失败
- 回放分析工具（192.168.31.130:8900）连不上 → 弹警告，不会崩溃（8s 超时）
- 已有回放脚本编辑时无需重连：操作描述已保存（`script.description`）

---

## 11. 环境与依赖

> 本项目**自带 Python 解释器**（位于项目根 `.python/` 目录），所有依赖已装好，**新机器无需装任何东西即可直接运行**。本节说明项目自带的解释器是什么、怎么用。

### 11.1 项目自带解释器

| 字段 | 值 |
|---|---|
| 位置 | `E:\Test_project\test\.python\python.exe` |
| 来源 | 由 TRAE IDE 自带嵌入式 Python 3.10.11 完整复制而来 |
| 版本 | Python 3.10.11（MSC v.1929 64-bit / AMD64） |
| 已装依赖 | PySide6 6.11.2 / OpenCV / Pillow / pypinyin / numpy 2.2.6 / PyInstaller / **PyAV(av) 17.1.0（scrcpy 解码用，见 requirements.txt）** |
| 占用 | 约 1.5 GB（含完整 `Lib/site-packages/`） |
| 跨机器迁移 | 把整个 `.python/` 目录拷贝到目标机器对应位置即可 |

### 11.2 推荐使用方式

```powershell
# 始终使用项目自带解释器（推荐）
cd E:\Test_project\test
.\.python\python.exe main.py
.\.python\python.exe preflight.py
.\.python\python.exe package.py
.\.python\python.exe -m pip install <新包>      # 如需加新依赖
```

**不要**直接用系统 `python`（可能是 3.12 或其他版本，依赖不兼容）。**不要**建 venv。

> **GUI 日常启动请用 `pythonw.exe`**（无控制台黑框）：
> ```powershell
> cd E:\Test_project\test
> Start-Process .\.python\pythonw.exe main.py -WorkingDirectory $PWD
> ```
> 用 `python.exe` 启动会额外弹出一个黑色控制台窗口，**那个黑框一旦被关掉，Python 进程会跟着被杀、GUI 一起消失**。
> `pythonw.exe` 不创建控制台；若要看控制台日志，加 `-RedirectStandardError logs\robot_run_err.log`。
> 只有在需要直接看报错的前台调试时才用 `python.exe main.py`。

### 11.3 故障速查

| 现象 | 排查 |
|---|---|
| `.\.python\python.exe` 启动报缺 `.dll` | 缺 VC++ 运行时，装 VC++ 2015-2022 Redistributable |
| `ModuleNotFoundError` | `.python/Lib/site-packages/` 被破坏，从备份恢复或重跑 `python -m pip install -r requirements.txt` |
| 打包后 exe 启动报缺 `.dll` | 打包时 PyInstaller 找的解释器与运行时不一致，强制用 `.\.python\python.exe` 跑 `package.py` |
| scrcpy 截图失效 | 检查 `_internal/av.libs/` DLL 是否齐全、exe 同级 `scrcpy-server.jar` 是否存在、看 `scrcpy_diag.log` |
| adb 找不到 | MuMu 模拟器没装，或 PATH 没加 |
| 删了 `.python/` 后想恢复 | 重新从备份解压；项目源码和 Release 不受影响 |

### 11.4 注意事项

- **不要删除 `.python/`**：删了项目无法跑；如要清理磁盘空间优先删 `Release/` 下的旧版本
- **不要在 `.python/` 内做破坏性操作**：重装解释器、卸载包等需要先备份整目录
- **打包机**：必须用 `.\.python\python.exe` 跑 `package.py`，否则 PyInstaller 会绑错解释器
- **运行时数据**：`E:\Test_project\test\Release\` 下的所有 `自动化脚本{版本}\` 子目录包含该版本的用户数据，迁机器时整目录拷贝即可
- **依赖升级**：版本号在 `requirements.txt` 里是项目初始化时的版本，实际 `.python/` 中已装的版本可能更高（见 11.1 表格），两者以实际安装为准

---

## 12. 开发约定
- **GUI**：PySide6（不开 QML）
- **图像**：OpenCV（`cv2.matchTemplate`）+ numpy
- **快速截图**：PyAV(av) 解码 H.264，scrcpy-server v3.1（`key=value` 参数格式）
- **拼音**：`pypinyin`（带声调→不带声调用 `Style.NORMAL`）
- **打包**：PyInstaller（onedir 模式，便于用户替换 templates/）；`--collect-all av` 收集 PyAV
- **提示**：一律用 `ui.tips.show_tip`（居中大字体、主题配色、渐隐），不直接用 QMessageBox；操作确认（删除/覆盖）可保留 `QMessageBox.question`
- **无头测试**：`QT_QPA_PLATFORM=offscreen` 配合 `QApplication` 用于 CI 验证
- **不要提交**：`__pycache__/`、`_py_cache/`、`build_release/`、`screenshots/`、`*.bak_test`、`RUNTIME_MIGRATE.flag`、`scrcpy_diag.log`、`template_last_settings.json`、`_scratch/`

---

## 13. TODO / 后续规划

### 13.1 走查发现的立即修复项（2026-10-12）

- [x] **剪贴板重试 + 序列号校验**（`services/script_engine.py:487-514`）：`GetClipboardSequenceNumber` 检测"读过程中被覆盖"，防止房间号被污染写入 deal_cards —— 已完成（本次走查后）
- [x] **QMessageBox → tips**（>20 处）：`QMessageBox.warning/critical` 全部改为 `show_tip`，仅保留 `QMessageBox.question` 做操作确认 —— 已完成（本次走查后）
- [x] **死代码清理**：删除 `ui/replay_script_dialog.py`（211 行，ReplayScriptDialog 零实例化）、`ui/display_panel.py`（219 行，DisplayPanel 零实例化）、`ui/main_window.py::_on_add_template/_on_edit_task`（定义未绑定）—— 已完成（本次走查后）
- [x] **SSE 流式读取**：`services/replay_client.py:88-89` 改用 8192 字节分块读取 + 总耗时硬超时（TimeoutError）+ `decode("utf-8", errors="replace")` 防 UnicodeDecodeError + HTTPError 抓 body 作为错误信息；`:139 steps.sort` 改用 `_step_sort_key`（seq 缺失时用 text 里的 `#NNN` 前缀，仍缺则排到最后），避免 TypeError —— 已完成（2026-10-12）
- [x] **scrcpy 资源泄漏**：`core/scrcpy_capture.py:102-140` 失败分支补 `self.stop()` 调用；`stop()` 加 `proc.wait(timeout=3)` + `proc.kill()` + `wait(timeout=2)` 兜底，确保 `app_process` Popen 不再残留成孤儿；`_frame_loop`（L316-338）通用异常改为 `self._alive=False; break`，避免 SPS/PPS 缺失导致的 busy-loop —— 已完成（2026-10-12）
- [x] **打包前必修**：`ui/main_window.py:62-83` + `config/app_config.py:15-38` 已改为候选路径列表 + 存在性检查，`sys._MEIPASS` 缺失时自动回退到 `os.path.dirname(sys.executable)` 及其 `_internal/` 子目录；不再可能因 AttributeError 中断托盘/配置初始化 —— 已完成（2026-10-12）
- [x] **app_config 健壮性**：`config/app_config.py` 加 `threading.RLock`（可重入，set_val 内部调 _load 不会死锁）+ `JSONDecodeError/FileNotFoundError/OSError` 兜底回退空 dict + `.tmp + os.replace` 原子写防 JSON 损坏 —— 已完成（2026-10-13）
- [x] **安全**：`core/adb_wrapper._run` + `screenshot_exec_out` + `screenshot_raw` 全部从 `shell=True` 改为 `shell=False` + `shlex.split` / 列表参数，防命令注入（serial/package/activity 含 shell 元字符不会被解析）—— 已完成（2026-10-13）
- [x] **脚本三分组**：`ui/functional_panel.py:745-771` 新增 `replay_root`（"回放脚本"），`stype=="replay"` 的脚本归入该 root 而非误塞普通脚本；计数显示 `普通脚本(N) / 通用脚本(N) / 回放脚本(N)` —— 已完成（2026-10-13）
- [ ] **性能**：`ui/functional_panel.py:408-424` 主题切换重建整个模板树，模板数上万时卡顿
- [x] **删除或标 DEPRECATED**：`services/room_ocr.py` 已归档到 `_scratch/deprecated/room_ocr.py`，不在主目录（走查报告建议：房间号走剪贴板方案，该文件无实际调用）—— 已完成（2026-10-13）
- [x] **目录卫生**：删除 `uploads/`（含 1 个 292 KB 遗留 PNG）、`build/`、`dist/`（空壳/零引用）—— 已完成（2026-10-12）
- [x] **screenshots/crops/** 加入自动清理：`core/screenshot_service.py:_clean_old_screenshots` 同步清理 `crops/` 子目录（每次启动调用），磁盘已清理 21 个遗留文件 —— 已完成（2026-10-13）
- [x] **目录迁移**：`new-api/`（130+ MB 第三方 LLM 网关部署）已迁至 `E:\Tools\new-api\`；`new-api\HANDOVER.md` 内路径已同步更新；桌面快捷方式 `桌面\New API 桌面版.lnk` 可能仍指向旧路径，需手动更新 —— 已完成（2026-10-12）

### 13.2 规划中的功能迭代

- [x] **脚本图片粘贴**（`ui/image_paste.py` + `ui/script_dialog.py` + `services/script_engine.py`）：脚本编辑器的操作描述区支持 Ctrl+V 粘贴截图作为参考图；粘贴后显示缩略图条（80x80），步骤文本自动插入 `[图N]` 标记；图片保存到 `scripts/_images/`，关联到脚本 JSON 的 `images` 字段；脚本删除时自动清理对应图片文件 —— 已完成（2026-10-13）
- [ ] 多窗口支持（同时跑多台模拟器，每台独立窗口）
- [ ] 录制回放：把人工操作录制成脚本
- [ ] 模板共享：多机同步 `_meta.json` 和图片
- [ ] 性能面板：统计每个步骤的成功率/平均耗时
- [ ] 断点续跑：脚本中断后从失败步骤继续

## 14. 联系方式 / 上下文

- 开发环境：Windows 10/11
- 测试机型：MuMu 模拟器 12（adb 默认端口 7555）
- 关联文档：`CHANGELOG.md`（每次发版的变更）、`requirements.txt`（依赖）

---

## 15. 工作空间历史

| 时间 | 路径 | 说明 |
|---|---|---|
| 早期 | `E:\Test_project\test` | 项目最初所在地，残留了 `.idea`、`.venv` 等 IDE/虚拟环境配置 |
| 2026-08 | `E:\trae space` | 迁移至独立工作空间，去掉历史包袱 |
| 2026-08-26 | `E:\Test_project\test`（当前） | 应用户要求**回迁**到原路径，统一源码与 Release 产物位置；已合并源码 + 用户数据，已删除 `.idea` `.venv` `test.iml` 等与项目无关的文件 |

迁移要点：
- `E:\Test_project\test\Release\` 下的所有历史版本产物（用户数据）原样保留
- `package.py` 中的 `RELEASE_DIR = E:\Test_project\test\Release` 路径无需修改即可正常工作
- 所有开发命令（`python preflight.py`、`python package.py` 等）的工作目录改为 `E:\Test_project\test\`

---

## 16. AI 协作规则（防循环反模式）

> 2026-09-01 用户要求落地。适用所有在此项目工作的 AI 代理。

1. **同类内容连续生成 ≥5 次仍无进展 → 必须停下检查原因**
   - 若同一思路/同一句式/同一无效片段已出现 5 次，立即停止生成任何字符
   - 停下后自检：是自身循环（completion bias）？还是工具/环境异常？把根因告诉用户再继续

2. **工具调用优先于文字描述**
   - 需要"做一个东西"（生成文件、画图、改代码）时，第一次就直接调用 write/shell/pwsh 等工具完成，**不要先在会话里讲一遍思路再调工具**
   - 反复"先讲 → 再调"是导致失控循环的高危路径

3. **发现重复输出立即硬切**
   - 一旦察觉到某段内容在重复（哪怕第 2 次），立即切换策略或直接执行工具，不得继续沿用旧句式

4. **不要"先生成 1 个看效果"式拖延**
   - 批量任务应一次到位（一次生成全部），避免"先生成 1 个→看效果→再生成"的低效循环
   - 若确需验证，也应在同一次调用内批量完成并统一反馈

5. **改完代码就重启程序**（2026-10-23 用户要求，长期沿用）
   - 任何代码修改完成、编译和测试通过后，**直接启动程序**，不要停在"改完了，要不要启动"的问句上
   - 若已有实例在运行：**先关掉旧实例，再启动新的**（否则跑的还是旧代码）
   - 标准流程：
     ```powershell
     Get-Process pythonw,python -ErrorAction SilentlyContinue | Stop-Process -Force
     Start-Sleep -Seconds 2
     cd E:\Test_project\test
     Start-Process .\.python\pythonw.exe main.py -WorkingDirectory $PWD `
       -RedirectStandardError logs\robot_run_err.log
     ```
   - 启动后用 `Get-Process -Id <PID>` 确认窗口存在、并检查 `logs/robot_run_err.log` 无 Traceback
   - 例外：只改文档/注释、或改动明确不会影响运行时行为时，可不重启（但仍要说明）
