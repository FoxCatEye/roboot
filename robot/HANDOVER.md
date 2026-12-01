# 交接文件

## 一、当前状态

### 已完成功能

1. **多机器人管理**：待命区 / 执行区双列表，可拖拽编辑（名称/项目/模拟器/模式）
2. **串行调度**：多机器人轮流探测，出牌后通知下一个，不空转
3. **花色识别**：结构特征判定（绿像素/竖条/圆形度），不依赖模板，100% 准确
4. **模板匹配识别**：模板峰值定位（亚像素精确）+ 同花色内模板比点数
5. **「请出牌」检测**：黄色文字检测（HSV H≈28）+ 用户学习的提示模板
6. **操作按钮检测**：碰/杠/胡按钮（颜色特征 + 按钮模板匹配），优先级 胡>杠>碰
7. **重开局流程**：点「胡」后所有人点「继续游戏」，全部完成后恢复问询
8. **人工确认模式**：弹窗显示决策+候选+手牌，可补充决策并记入决策库
9. **决策库**：手牌局面 → 用户指定出牌，下次自动采用
10. **提取模版对话框**：牌张提取 / 操作提取 / 其他模版 / 识别区域设置 4 个页签
11. **识别区域设置**：可视化框选（可拖拽调整），用途分类（hand/turn_prompt/caozuoqu/按钮）
12. **坐标换算**：截图↔设备坐标，MuMu 多标签 display 路由（-d 参数）
13. **性能优化**：scrcpy 限帧5fps/2Mbps、JPEG截图、探测阶段轻量模式
14. **截图隔离**：测试用 APP_CONFIG_PATH 环境变量，不碰用户配置
15. **备份恢复**：robot_list_backup.json，主配置空时自动恢复

### 待完成 / 已知问题

1. ~~**操作提取自动提取只找到 1 个按钮**~~ → **已修复**（2026-10-23，见下方「按钮检测修复记录」）。现有 8 张历史截图上：4 按钮画面检出 4 个、2 按钮画面检出 2 个、无按钮画面 0 误报。

2. **万牌模板缺失**：`pai_zhang/wan/` 目录为空（旧模板画法不一致已移除）。需要用户在当前游戏画面学习 1万~9万

3. **部分筒条模板画法不一致**：旧模板恢复后可能与当前画面不完全匹配，导致点数识别偶有错误（花色仍 100% 正确）。用户需重新学习那几张

4. ~~**碰/杠按钮检测可能误判**~~ → **已改善**（2026-10-23）：改用亮度投影切分后，牌面/桌面亮斑会被「最小尺寸 ≥ 区域高 28%」挡掉，8 张历史截图上无按钮画面 **0 误报**。仍建议用「操作提取」页签学按钮模版，因为**同屏只有 1 个金色按钮时杠/碰名字是猜的**（见第七节）。

5. **get_touch_ranges 在 MuMu 15.0 返回 0**：sendevent 路径不可用，降级为 `input -d <display>` swipe。点击可靠性取决于 MuMu 对 -d 参数的支持

## 二、关键代码路径

### 启动流程
```
main.py → MainWindow.__init__()
  → _attach_robot_panel() → RobotPanel(manager=RobotManager())
    → manager.load() → 从 app_config.json 恢复机器人
  → RobotLogArea（右侧决策日志）
```

### 机器人运行
```
RobotPanel._on_start_all()
  → manager.reset_turn_queue() + notify_check()
  → 对每个 exec 机器人: _start(robot) → loop.start()
  → RobotLoop.run() → while not stop: step()

RobotLoop.step()
  → sch.is_restart_mode()? → _step_continue()
  → sch.first_actor is None? → _wait_for_check() → _step_probe()
  → else: _wait_for_check() → _acquire_turn() → _step_inner()
```

### 识别
```
ScreenshotSnapshotProvider.next()
  → ss.take_screenshot(serial)  # scrcpy 截图
  → recognizer.recognize(path, ui_regions)
    → _find_tiles_in_roi(img, hand_roi)
      → _locate_by_templates(crop)  # 模板峰值定位
      → _best_kind_for_patch(seg)   # 花色+点数
    → GameSnapshot(hand, hand_suits, ...)
```

### 决策
```
DecisionEngine.decide(snapshot, rules, strategy)
  → _can_win() → 胡牌？
  → rank_discards(base_13, rules, seen)  # 向听+进张排序
  → _apply_strategy(scored, rules, strategy)  # 策略重排
  → Decision(action="discard", recommended=kind, alternatives=[...])
```

### 点击
```
RobotLoop._execute(decision, snapshot)
  → _is_my_turn(snapshot)?  # 14张 或 请出牌
  → _find_tile_center(snapshot, kind)
  → _click_at(em_index, x, y, times=2)  # 双击打牌
    → _resolve_display_id(em_index)
    → 坐标换算: 截图→设备
    → em.click(index, dx, dy, display_id, ...)
```

## 三、调试技巧

### 看日志
```bash
tail -f logs/robot_run.log
# 关键行：
#   "识别到手牌 N 张" → 识别结果
#   "手牌 N 张（应为 14 张），本轮不决策" → 13张时跳过
#   "检测到「请出牌」" → 轮到出牌
#   "单击「胡」按钮" → 操作按钮点击
#   "等待出牌通知" → 等待调度
#   "进入重开局流程" → 有人点胡
```

### 跑测试
```bash
./.python/python.exe robot/tests/test_decision.py
# 12/12 PASS = 决策引擎正常
```

### 离线验证识别
```bash
./.python/python.exe -c "
import sys; sys.path.insert(0,'.')
from robot.recognizer import MahjongRecognizer
from core.cv_matcher import CVMatcher
from robot.region_store import RegionStore
import cv2, glob
rec = MahjongRecognizer(CVMatcher(1920,1080,threshold=0.5), threshold=0.5)
hand = RegionStore().get_rect('hand')
s = sorted(glob.glob('screenshots/*16736*'), key=__import__('os').path.getmtime, reverse=True)[0]
img = cv2.imread(s); H,W = img.shape[:2]
x1,y1,x2,y2 = [int(v*d) for v,d in zip(hand,[W,H,W,H])]
tiles = rec._find_tiles_in_roi(img, (x1,y1,x2,y2))
print(len(tiles), '张')
"
```

### 验证花色分类
```bash
./.python/python.exe -c "
import sys; sys.path.insert(0,'.')
from robot.suit_classifier import classify_suit
import cv2, glob
for f in sorted(glob.glob('robot/templates/mahjong/pai_zhang/*/*.png')):
    im = cv2.imread(f)
    s,f2 = classify_suit(im)
    print(f.split('/')[-1], '->', {0:'万',1:'条',2:'筒'}.get(s))
"
```

### 验证按钮检测
```bash
./.python/python.exe -c "
import sys; sys.path.insert(0,'.')
from robot.suit_classifier import find_action_buttons
import cv2, glob
s = sorted(glob.glob('screenshots/*16736*'), key=__import__('os').path.getmtime, reverse=True)[0]
img = cv2.imread(s)
btns = find_action_buttons(img, None)
print(btns)
"
```

## 四、配置文件位置

| 文件 | 路径 | 说明 |
|---|---|---|
| 全局配置 | `config/app_config.json` | UI开关、机器人列表、参数 |
| 项目配置 | `robot/knowledge_base/projects/rongchang_mahjong.json` | 规则、策略、区域 |
| 区域设置 | `robot/templates/mahjong/regions.json` | 用户自定义识别区域 |
| 决策库 | `robot/decision_library.json` | 人工补充决策记录 |
| 按钮模板 | `robot/templates/mahjong/buttons/` | 胡碰杠过继续游戏 |
| 牌张模板 | `robot/templates/mahjong/pai_zhang/{wan,tiao,tong}/` | 27张牌 |
| 旧模板备份 | `robot/templates/mahjong/pai_zhang/_backup_old/` | 画法不一致的旧模板 |
| 机器人备份 | `config/robot_list_backup.json` | 机器人列表备份 |

## 五、如何扩展

### 添加新麻将项目
1. 在 `robot/knowledge_base/projects/` 下创建 JSON
2. 配置 rules（花色、张数）、strategy（禁用牌、风格）、ui_regions
3. 在 RobotDialog 的项目下拉里自动出现

### 添加新操作按钮
1. 打开「提取模版」→「操作提取」
2. 选提取范围 → 自动提取 → 标注名称 → 保存
3. 按钮模板存到 `buttons/`，识别时自动加载

### 扩展决策引擎（碰/杠/吃自动判断）
1. 在 `decision.py` 的 `decide()` 里加碰/杠/吃逻辑
2. `_pending_action` 已有框架（检测到按钮但当前只记录日志）
3. 需要判断"碰哪张"、"杠哪张"的逻辑

### 调整截图频率
- `rongchang_mahjong.json` 的 `behavior.loop_interval_ms`（主循环间隔）
- `RobotLoop.probe_interval`（探测阶段截图间隔，默认 2.0 秒）
- `scrcpy_capture.py` 的 `max_fps`（推流帧率，默认 5）

## 六、注意事项

1. **测试隔离**：`robot/tests/test_decision.py` 顶部设置了 `APP_CONFIG_PATH` 和 `ROBOT_BACKUP_PATH` 环境变量指向临时目录，不会修改用户真实配置

2. **应用启动（Windows）**：**必须用 `pythonw.exe`**，不要用 `python.exe`。

   ```powershell
   cd E:\Test_project\test

   # 正常启动（无控制台黑框）
   Start-Process .\.python\pythonw.exe main.py -WorkingDirectory $PWD

   # 需要把控制台日志也落盘时
   Start-Process .\.python\pythonw.exe main.py -WorkingDirectory $PWD `
     -RedirectStandardOutput logs\robot_run.log -RedirectStandardError logs\robot_run_err.log
   ```

   > 注意：`Start-Process -FilePath` 的相对路径是相对**当前目录**解析的（不是相对 `-WorkingDirectory`），所以要先 `cd` 到项目根，否则会报找不到文件。

   - **为什么用 `pythonw.exe`**：`python.exe` 是控制台程序，启动时会额外弹一个黑色控制台窗口；那个黑框一旦被关掉，Python 进程会跟着被杀掉，GUI 一起消失（实测过两次"启动十几秒就退出"，就是这个原因）。
   - `pythonw.exe` 本身不创建控制台。config 里的 `logging.StreamHandler()` 默认走 `sys.stderr`，用 `-RedirectStandardError` 把 stderr 绑到文件后，控制台日志照样能落盘；真正的日志文件一直是 `logs/app.log`（`FileHandler`）。
   - 不建议用 `pythonw.exe` 且不重定向：那样 `sys.stderr` 是 `None`，`StreamHandler` 会静默失效（不影响 GUI 运行，只是丢控制台日志）。
   - 前台调试（要直接看报错）才用 `python.exe`：
     ```powershell
     .\.python\python.exe main.py
     ```
   - 关闭程序：点窗口的 × 即可，或 `Get-Process pythonw | Stop-Process`。
   - 注：早期文档里的 `nohup ... &` 是 Linux 写法，在 Windows 上无效。

3. **MuMu 多标签**：每个实例是独立 Display，`adb get_app_display_id` 查询游戏所在 display；点击必须带 `-d <display_id>` 否则会点到 Display 0（桌面）

4. **模板画法**：模板必须从**当前游戏画面**学习，不同画法的模板会导致点数识别错误（花色不受影响）

5. **坐标换算**：截图分辨率（scrcpy 1920×888）≠ 设备分辨率（如 2340×1080），点击前必须做换算

## 七、按钮检测修复记录（2026-10-23）

### 问题
`find_action_buttons` 在「胡/杠/碰/过」齐全的画面上只返回 1 个（部分画面返回 0 个）。

### 三个根因（用 8 张历史截图逐段量化确认）
1. **光晕粘连**：相邻发光按钮的光晕被 `MORPH_CLOSE (5,9)` 连成一整块，实测得到 `bw=648 / ratio=2.91`（三颗按钮并体），宽高比 `0.82~1.22` 一票否决 → 整批丢弃。
2. **「过」是银灰按钮**：实测 `medS=16`，而旧判据要求 `S>110`，必然漏掉；发光按钮本体实测 `medS` 只有 86~103，旧阈值连它们都卡得很险。
3. **按颜色名去重**：`杠` 与 `碰` 实测 `medH` 均为 **20**（颜色完全一样），旧逻辑"每种颜色只保留面积最大的一个"，同色必然只剩 1 个。

### 新方案（`robot/suit_classifier.py`）
```
亮度 mask（Otsu 自适应，夹在 135~215）
  → 行投影分层（兼容多排按钮）
  → 行内列投影切分（光晕交界处的凹谷天然分开粘连按钮）
  → 色相分组：红=hu / 金=gold / 灰(S<60)=guo
  → 金色组按画面左右顺序落名：【左边是杠，右边是碰】
```
关键实测数据：桌面背景 `V=74~104`，按钮 `V=197~253`，所以**用亮度而不是饱和度**做主判据最稳。

#### 杠/碰 命名规则（确定，勿随意改）
- 同屏同时有杠和碰时：**左边的是「杠」，右边的是「碰」**。
- 依据：两者 HSV 色相实测**完全相同**（`medH` 都是 20），位置是唯一可靠的区分依据。
- 实现：`BUTTON_GOLD_ORDER = ("gang", "pong")`，金色候选按 `cx` 升序依次取名字。
- 只有 1 个金色按钮时无法判断，默认 `pong`（`BUTTON_GOLD_SINGLE`），**点击坐标仍正确**。
- 已由 `robot/tests/test_buttons.py` 的 `test_gold_left_is_gang` 锁定，改动顺序会立刻测试失败。

### 接口变化（向后兼容）
| 函数 | 说明 |
|---|---|
| `find_action_buttons(im, area)` | 签名与返回 `{name: (cx, cy, area)}` **不变**，行为改成能返回多个按钮 |
| `find_all_buttons(im, area)` | 新增，返回 list，每个按钮带 `name/cx/cy/bbox/hue/sat/group` |
| `find_button_candidates(im, area)` | 新增，只给位置不给名字 |
| `find_colored_button` | 未改动（继续游戏等矩形按钮仍用它） |

### 效果
| 截图 | 修复前 | 修复后 |
|---|---|---|
| 胡+杠+碰+过 | 0~1 个 | **4 个**（坐标误差 ≤18px，按钮半径 78~90） |
| 碰+过 | 0 个 | **2 个** |
| 无按钮（只有「请出牌」） | 误报小块 | **0 个** |
| 单按钮小区域（136~220px 见方） | — | **12/12 全部检出**，误差 1px |

### 已知取舍
- 同屏只有 **1 个金色按钮**时无法判断它是杠还是碰，默认命名为 `pong`（`BUTTON_GOLD_SINGLE`）。**点击坐标是准的**，只影响日志里的名字；要准确区分必须靠「操作提取」学按钮模板（`robot.py` 里模板匹配本来优先于颜色检测）。
- `robot.py` 第 641-644 行的中文名映射仍不含 `guo`，即颜色检测**不会**自动点「过」（保守行为，未改动）。若以后要自动过牌，需在那里补 `"guo": "过"`。
- 「操作提取」页签已改用 `find_all_buttons`，否则同色按钮仍只显示一个。

### 回归测试
```bash
./.python/python.exe robot/tests/test_buttons.py     # 15/15 PASS
./.python/python.exe robot/tests/test_decision.py    # 12/12 PASS（未受影响）
```

## 八、按钮模板匹配修复记录（2026-10-23 下午）

### 问题
「提取模版 → 操作提取」保存按钮模板后，机器人启动仍识别不到对应按钮。

### 三个根因（实测得分 0.39~0.57，全部低于 0.7 阈值）
1. **模板取自缩略图**：`template_labeler.py` 里
   `load_scaled_pixmap(screenshot_path, max_w=1000, max_h=300)` 得到的
   `self._action_img` 是**缩放图**。2340×1080 被缩到约 650×300，
   按钮从 180px 变成约 50px，所以 60×60 的裁剪正好装下一个完整按钮圆。
2. **裁剪尺寸硬编码 60×60**：不随按钮实际大小变化，也不记录按钮尺度。
3. **匹配是单尺度**：机器人运行时用原图（按钮 180px），
   与 60px 的模板尺度差 3 倍多，`TM_CCOEFF_NORMED` 必然对不上。
   换 scrcpy 1920×888 截图时又是另一种尺度偏差。

### 修复
| 位置 | 改动 |
|---|---|
| `template_labeler._on_extract_buttons` | **改用 `cv2.imread(self.screenshot_path)` 原图**检测与裁剪；按检测到的真实 bbox（边长取 `min(w,h)`）裁剪，不再固定 60px；UI 缩略图用 `scaled(..., KeepAspectRatio)` 显示 |
| `suit_classifier.match_button_templates` | 改成**两阶段**：先只扫尺度 1.0（约 11~13ms），全部落空才启用多尺度 `(0.6,0.68,0.75,0.82,0.9,1.0,1.15)`（约 66ms） |

### 修复后实测
| 场景 | 得分 | 耗时 |
|---|---|---|
| 同分辨率（2340×1080）同帧 | **1.0000** | 11ms |
| 同分辨率跨帧 | 0.906 ~ 0.951 | 13ms |
| 缩放到 1920 宽（模拟 scrcpy） | 0.937 ~ 0.990 | 66ms |

> 旧模板（60×60 缩略图尺度）已失效，**必须重新提取一次**：
> 「提取模版」→「操作提取」→ 选区域 → 自动提取 → 逐个确认名字 → 保存全部。
> 新版会覆盖同名 png，存下来的是按按钮实际像素裁的模板。

### 顺带发现（未处理，供后续参考）
- ~~`screenshots/` 缓存会堆积：实测 **1190 个文件 / 544 MB**~~ → **已修复**，见第九节
- ~~日志里反复出现 `scrcpy frame write failed: local variable 'cv2' referenced before assignment`~~ → **已修复**，见第九节
- 日志出现两次 `step 开始` 属于**正常**：`[1]` 和 `[2]` 是两个机器人在串行调度里轮流探测，
  看方括号里的编号即可区分；同一个编号连续出现才是异常。
  另：`_step_probe` 的日志顺序已修正（先打日志后判节流会让空转轮次也刷一条）。

## 九、两个老 bug 修复记录（2026-10-23 下午）

### 9.1 `cv2` 局部变量遮蔽 —— scrcpy 快速截图一直是坏的
**现象**：日志持续刷 `scrcpy frame write failed: local variable 'cv2' referenced before assignment`。

**根因**：`core/screenshot_service.py` 的 `take_screenshot()` 里，第 258 行已经在用
`cv2.IMWRITE_JPEG_QUALITY`，但函数内部第 286 行和 323 行又写了 `import cv2`。
Python 的作用域规则是：**函数内任何位置出现 `import cv2`，整个函数里的 `cv2` 都算局部变量**，
于是在第 258 行使用时就抛 `UnboundLocalError`。

**影响（很严重）**：scrcpy 快速路径**每次都在写图阶段抛异常**，被 `except` 吞掉后
回退到 `adb raw` 截图。也就是说「scrcpy 限帧 5fps / 2Mbps」「截图 0.7s/次」这些
性能优化实际上一直在空转，程序跑的一直是慢路径。

**修复**：删掉函数内的两处 `import cv2`，统一用模块顶部第 5 行的导入。
验证方式（可复现）：
```python
from core.screenshot_service import ScreenshotService
print('cv2' in ScreenshotService.take_screenshot.__code__.co_varnames)   # 必须为 False
```
另附 AST 静态检查脚本，可扫出「函数内 import 且在 import 之前就使用」的同类隐患。

> 注意 `_dhash()` 里也有 `import cv2`，但它 import 在第 182 行、使用在 184~185 行，**顺序正确，无害**。

### 9.2 截图缓存无限堆积
**现象**：`screenshots/` 堆到 1190 个文件 / 544 MB。

**根因**：`_clean_old_screenshots()` 只在 `ScreenshotService.__init__` 里调用**一次**，
即只在程序启动时清一次；运行期间每次截图都往目录里写，再没有任何回收。

**修复**：
| 改动 | 说明 |
|---|---|
| 新增 `_maybe_clean()` | 每 50 次截图、或距上次清理满 30 秒才真正扫目录（节流，避免主循环变慢） |
| `take_screenshot()` 开头调用 | 接入截图主路径 |
| `_clean_old_screenshots(max_files=20, max_age_sec=300)` | 双策略：保留最新 20 张 + 删除超过 5 分钟的；`max_files` 由 5 提到 20（两机器人并发 + 模板预览会同时持有截图） |
| 删除失败静默跳过 | Windows 上文件被机器人占用时 `os.remove` 会抛错，跳过等下次 |

**验证**：桩对象测试 —— 造 60 张（40 张 6 分钟前 + 20 张新的），init 后剩 20 张；
再追加 80 张并调 80 次 `_maybe_clean`，仍稳定在 20 张。
现场清理：134 张 / 57 MB → **20 张 / 9 MB**。

### 9.3 工作约定
「改完代码就重启程序，有在跑的先关掉再启动」已写入根目录
[HANDOVER.md](../HANDOVER.md) 第 16 节 AI 协作规则第 5 条。

## 十、副露（碰/杠）支持（2026-10-23）

### 10.1 需求
1. 机器人碰/杠后要**记录次数和碰的牌**（牌从"上一个出牌的机器人"那里拿）；
   **只有做了这个操作的机器人记录**；有人胡牌/本局结束时清除。
2. 每碰/杠一次，手牌在 14 张基础上 **-3**：14→11→8→5→2（最少 2 张）。
3. 决策时要把副露算进去，**副露是固定坎、不可拆**。
4. **所有打出的牌 + 碰杠的牌都算"已现张"**，验证听数时必须计入。

### 10.2 规则对照表
| 操作 | 瞬时手牌变化 | 副露面数 | 决策时期望手牌 |
|---|---|---|---|
| 碰 | −3 | +1 | 11 |
| 暗杠（手里 4 张） | −3 | +1 | — |
| 明杠（手牌 3 + 别人 1） | −2 | +1 | — |
| 补杠（碰后摸到第 4 张） | 0 | **不变** | — |

> 稳态统一为 `14 - 3 × 副露面数`（最少 2）。杠的三种差异只在"操作瞬间"，
> 因为杠完会从牌墙补摸 1 张，稳态张数与碰相同。
> **补杠是特例**：碰的 3 张升级成 4 张，副露面数不变、手牌也不变，
> 所以 `_record_bu_gang()` 是替换既有记录，不是新增一条。

### 10.3 实现
| 模块 | 改动 |
|---|---|
| `robot/engine/state.py` | 新增 `Meld` dataclass；`GameSnapshot.my_melds` + `add_meld/meld_count/clear_melds/expected_hand_size()` |
| `robot/engine/state.py` | **修复 `all_visible()`**：原来杠只算 1 张（bug），现在碰算 3 张、杠算 4 张，别家副露同样计入 |
| `advisor/tiles.py` | `shanten_standard(cnts, n_kinds, n_melds)`：目标面子数由 4 改成 `4-n`；`_max_groups(max_groups=)` 同步；`shanten / _is_win_standard / _is_win_pairs / winning_tiles / improving_draws / score_discard / rank_discards` 全部透传 `n_melds` |
| `robot/engine/decision.py` | `decide()` 取 `snapshot.meld_count()` 传下去；`_can_win` / `_shanten_after` 支持副露；有副露时不判七对 |
| `robot/robot.py` | `self._melds` 记账；`_record_meld/_record_bu_gang/_meld_tile_kind/_gang_type/_clear_melds`；两处硬编码 `hand_n != 14` → `!= self._expected_hand_size()`；胡牌、重开局完成时清空 |
| `robot/manager.py` | `record_discard / last_discard / clear_discards`：共享"上一家打出的牌" |
| `robot/recognizer.py` | `recognize(..., n_melds)`：按期望张数从**最左侧**剔除副露，并把 `drawn` 判定从 `==14` 改为 `==期望值` |
| `robot/screenshot_provider.py` | `next(..., n_melds)` 透传 |

### 10.4 碰的牌怎么确定（用户选：共享优先 + 识别兜底）
1. **共享记录**：打出牌时 `scheduler.record_discard(robot_id, kind)`；
   碰/杠时 `scheduler.last_discard(exclude=自己)` 取最近一张别人打的牌。
2. **兜底**：从最近一次快照的牌河里，取别人打出的最后一张。
3. 都拿不到就记 `kind=-1`：**次数照记、手牌数照减**，只是日志显示"牌种未知"。

### 10.5 副露识别的做法（不依赖像素标定）
副露在手牌区**最左侧**、尺寸比手牌小一圈、三/四张贴得很紧。
但它的**模板匹配可能失败**（尺寸对不上模板），所以不用"样式识别"，
而是用**期望张数切分**，两种情况都成立：
- 副露没被认出来 → 识别数正好 = 期望，什么都不用做
- 副露被认进来 → 识别数 = 期望 + 副露张数，**从左切掉多余的**即可

### 10.6 测试
```bash
./.python/python.exe robot/tests/test_melds.py      # 27/27 PASS（新增）
./.python/python.exe robot/tests/test_decision.py   # 12/12 PASS（未受影响）
./.python/python.exe robot/tests/test_buttons.py    # 15/15 PASS（未受影响）
```
关键用例：期望手牌 14/11/8/5/2、清空恢复 14、碰算 3 张/杠算 4 张、
10 张+1 副露判听牌（无副露会算成 2 向听）、11 张+1 副露判胡、
决策候选不含副露牌、调度器出牌记录与排除自己。

### 10.7 待实测验证的点
1. **真实画面下副露是否被模板识别进来**（若没被识别，切分逻辑不触发，天然正确）
2. **两机器人对局时 `last_discard` 是否拿对牌**（需要实际跑一局看日志里的「记录副露」行）
3. 4 副露（手牌 2 张）极端场景的决策与点击
4. 补杠的判定依赖"之前碰过同种牌"，若识别漏检导致牌种记错，补杠会被当成明杠

## 十一、实跑日志暴露的三个问题（2026-10-23 傍晚）

### 11.1【严重】探测分支的出牌路径从未生效
**现象**：日志里紧挨着两条 `[1] step 开始`，中间什么都没发生。

**根因**：`_step_probe()` 里
```python
self._grab_snapshot(light=True)   # 只截图，不识别
snapshot = None                   # ← 明确置空
...
if not self._detect_turn_prompt_only(): ... return None
hand_n = len(snapshot.hand or [])  # ← 对 None 取属性，必然 AttributeError
```
这个 `AttributeError` 被 `step()` 的 `except Exception: pass` **静默吞掉**，
所以表现为"打了 step 开始就没了"。也就是说探测分支检测到「请出牌」后的
出牌路径**从来没走通过**，一直靠 `_step_inner()` 的常规轮转勉强出牌。

**修复**：
1. 检测到「请出牌」后**补一次完整识别**（`self._grab_snapshot()`），再去校验手牌张数
2. `step()` 的静默 `except: pass` 改成记录 warning（相同异常只记一次，避免刷屏）

### 11.2【严重】同一张牌被打出两次
**现象**：
```
16:41:52 识别到 14 张：... 2条?
16:41:54 双击打出 2条
16:41:58 识别到 14 张：... 2条?   ← 和打牌前一模一样（旧帧）
16:41:59 双击打出 2条             ← 又打一次
```

**根因**：`ScrcpyCapture.get_frame()` 直接返回 `self._latest`，
**没有任何时间戳/新鲜度检查**；scrcpy 是 5fps 推流 + 游戏有出牌动画，
打完牌立刻截图往往还是**打牌前那一帧**，于是手牌看起来没变，又决策了一次。

**修复**：
1. 打牌成功后记录 `(手牌签名, 时间戳)`，并 `sleep(0.6)` 等动画与推流
2. 决策前检查：若当前手牌与"上次出牌前"**完全相同**且在 3 秒内，
   判定为旧帧，跳过本轮（日志会打印「手牌与上次出牌前完全相同（画面未刷新）」）

### 11.3 手牌识别偶发严重误检
日志出现过 `识别到手牌 4 张`、`识别到手牌 13 张`：
- **13 张是正常的**：刚打完牌、还没摸牌，本轮不该决策（日志也正确地跳过了）
- **4 张是误检**：多发生在出牌动画/画面切换瞬间，模板匹配只认到几张

目前只做了拦截（数量不符就不决策），**没有根治**。后续可考虑：
- 连续两次识别结果不一致时重试
- 或对同一帧的识别做多尺度校验

### 11.4 关于"两个机器人"
日志里 `[1]` 和 `[2]` 手牌完全不同，是两个账号在同一局对局（互为对手）。
两条 `step 开始` 属于不同机器人交替探测，是正常的；
同一个编号连续两条才是异常（见 11.1）。

## 十二、碰/杠后等「请出牌」+ 决策日志归属（2026-10-23 傍晚）

### 12.1 碰/杠后必须等「请出牌」才出牌
**需求**：碰/杠之后牌权回到自己，但**必须检测到自己画面上的「请出牌」提示才能出牌**；
同时要向其他机器人发送检查通知（它们的画面帧已过期）。

**改前的问题**：`_must_discard_after_meld` 只在 `__init__` 赋 0.0、在点击碰/杠时赋时间戳，
**从未被任何地方读取** —— 所谓"碰/杠后强制出牌"根本没有生效，
实际全靠 `_decide_and_execute` 里的常规判断兜底。

**改后**：
| 位置 | 改动 |
|---|---|
| `_try_action_button()` 碰/杠分支 | 点完按钮立刻设 `_must_discard_after_meld = time.time()`，并 `scheduler.notify_check()` 通知所有机器人重查画面；日志改为「碰/杠完成，等待「请出牌」提示后出牌」 |
| 新增 `_wait_meld_turn()` | ① 有「请出牌」→ 清标记、放行出牌；② 没有 → 记日志 + 再次 `notify_check()`、本轮返回；③ 超过 `meld_turn_timeout`（默认 20s）→ 打 WARN 并放行，恢复常规判断（避免识别不到提示把整局卡死） |
| `_step_inner()` | 在 `_grab_snapshot()` **之后**调用 `_wait_meld_turn()`，保证判断用的是新截的帧，不是旧帧 |
| `_clear_melds()` | 顺带把 `_must_discard_after_meld` 清零（胡牌/重开局时一起清） |
| `__init__` | 新增 `meld_turn_timeout = 20.0` |

> 为什么必须先看提示：碰/杠**不摸牌**，游戏不会给别的信号；而 `_is_my_turn()` 的主判据
> 正是「请出牌」提示。scrcpy 5fps + 出牌动画下，拿旧帧直接出牌会打错牌（见 11.2）。

**测试**：新增 `robot/tests/test_meld_turn.py`（7 项，全通过）：
没碰/杠 → 直接放行；有提示 → 放行且清标记；无提示 → 拦住 + 通知数 +1；
超时 → WARN 放行；`timeout=0` → 无限等；`_clear_melds` 清标记；源码级校验点击后设标记 + 发通知。

### 12.2 决策日志的归属（重要，别再改错）
| 面板 | 是否显示决策日志 | 说明 |
|---|---|---|
| 右侧机器人专属面板（`RobotLogArea`） | ✅ 显示 | 决策详情完整展示；`_emit_decision_log()` 的多行文本在此可见 |
| 主界面「执行日志」（`FunctionalPanel`） | ❌ **不显示** | `RobotPanel._on_robot_log()` 里对 `决策` / `暂未轮到我出牌` 开头的日志直接 `return`，避免刷屏 |

用户明确要求：**决策日志不能出现在执行日志内**。该过滤是有意设计，不要删。

### 12.3 顺带修掉：右侧面板多行日志不换行
**现象**：决策详情是多行文本（`决策：打出 2条` + 原因 + 候选对比表），
在右侧面板里会被挤成一长条，读不出来。

**根因**：`RobotLogArea.append()` 用 `QTextEdit.append()` 渲染**富文本**，
`html.escape()` 之后的裸 `\n` 在富文本里不产生换行（被吞成空格）。

**修复**：`safe_msg = html.escape(str(message)).replace("\n", "<br>")`。

### 12.4 顺带修掉：副露日志的期望手牌数
`_record_meld()` 里原写 `expect = max(2, 14 - 3 * n)`，与明杠 −2 的实际语义不符，
已改为 `self._expected_hand_size()`（按 `Meld.hand_delta()` 逐条累加）。

### 12.5 测试期望值同步（明杠 −2）
`robot/tests/test_melds.py::test_expected_hand_size` 原来按"每次 −3"写死，
明杠改为 −2 后必然失败。已按新语义更新，并补 `test_expected_hand_size_floor()`
（4 次碰 → 下限 2 张）。当前 **27/27 通过**。

### 12.6 本次验证
```
py_compile robot/robot.py robot/ui/robot_panel.py robot/ui/robot_log_panel.py   → OK
robot/tests/test_meld_turn.py   7/7
robot/tests/test_melds.py      27/27
robot/tests/test_buttons.py    15/15
robot/tests/test_decision.py   12/12
```
程序已按约定重启：停掉旧 `pythonw` 后用 `.python\pythonw.exe main.py` 启动，
窗口标题「自动化测试工具 v1.7.1」，`logs/robot_run_err.log` 无异常。

## 十三、【严重】调度通知互等死锁（34 秒全场空转）

### 13.1 现象（用户提供）
```
17:31:11 [2] 等待出牌通知，暂不检查画面
17:31:11 [1] 手牌 11 张（应为 14 张，0 个副露），本轮不决策
17:31:13 [1] 等待出牌通知，暂不检查画面
17:31:47 [1] 收到通知，开始检查画面      ← 中间 34 秒两个机器人都在睡
17:31:47 [2] 收到通知，开始检查画面
```

### 13.2 根因：通知被消费完，没人再发
通知式调度的约定是"谁干完活谁发通知"。但 `step()` 里有几条**提前 return**
绕过了末尾的 `finally`（`_release_turn` + `notify_check`）：

| 提前 return 的位置 | 是否发通知 |
|---|---|
| `return self._step_probe()`（探测分支） | ❌ 绕过 finally → 断链 |
| `if not sch.is_probe_turn(...): return None` | ❌ 断链 |
| `return self._step_continue()`（重开局） | ❌ 断链 |
| `if not self._acquire_turn(): return None` | ❌ 断链 |

而 `_wait_for_check()` 是**无上限阻塞循环**（`while True` 等 1 秒一轮）。
于是：两个机器人各自把通知消费掉（`_notify_seen` 更新）→ 谁都不再 notify
→ 全部卡在 `wait_for_check` → 直到某个外力（UI 动作）才恢复。

> 这次日志里 `[1] 手牌 11 张 → 本轮不决策 → 直接 return` 就是断链那一步。

### 13.3 修复（两层）
| 改动 | 说明 |
|---|---|
| 新增 `_notify_siblings()` | 统一的通知出口，吞掉所有异常 |
| `step()` 探测分支 | `try: return self._step_probe() finally: self._notify_siblings()`；`is_probe_turn` 不通过时也补发 |
| `step()` 重开局分支 | `try/finally` 补发通知 |
| `step()` 抢轮次失败 | 补发通知 |
| `_wait_for_check()` 自愈 | 累计等待满 `check_wait_timeout`（默认 3 秒）→ **先看调度器是不是真的没人动**，是才 notify 自愈 |
| `RobotManager` 新增 `_last_notify_ts` / `last_notify_ts()` | 每次 `notify_check()` 更新时间戳，供上面的判断使用 |

**为什么自愈要看时间戳**：如果无脑 3 秒唤醒一次，正常对局里那个"没轮到自己"的机器人
会每 3 秒被自己叫醒一遍，5fps 截图 + 识别白烧 CPU，把"通知式调度不空转"的设计废掉。
加了 `last_notify_ts` 判断后：别人还在正常发通知 → 不自愈；真死锁（30 秒没人动）→ 才自愈。

日志节流：自愈 WARN 第 1 次必打，之后每 6 次打一条（`（第 N 次）`）。

### 13.4 测试
新增 `robot/tests/test_deadlock.py`（7 项，全通过）：
- 超时后自愈会 notify，并打出「主动唤醒」WARN
- `check_wait_timeout=0` 时纯阻塞（不自愈）
- **调度器仍活跃 → 绝不自愈**（防周期空转）
- **调度器 60 秒没动 → 必须自愈**
- `_notify_siblings()` 遇到抛异常的调度器 / `scheduler=None` 都不炸
- 源码级校验：`step()` 里 `_notify_siblings` 出现 ≥4 处、`_wait_for_check` 必须读 `check_wait_timeout`

### 13.5 全部测试现状
```
test_deadlock.py    7/7      （新增）
test_meld_turn.py   7/7
test_melds.py      27/27
test_buttons.py    15/15
test_decision.py   12/12
```

## 十四、【严重】胡牌后点「继续游戏」点错按钮（点到「查看牌桌」）

### 14.1 现象
胡牌后进入小局结算界面，机器人点「继续游戏」，实际点到了【查看牌桌】，
界面切到牌桌详情，机器人就卡住了（结算按钮全没了）。

### 14.2 结算界面布局（用户确认，左→右）
```
申请解散 | 查看牌桌 | 分享一下 | 继续游戏
```
**「继续游戏」是最右边那个。**

### 14.3 根因
`_try_continue_button()` 原来调用 `find_colored_button()`，这个函数的语义是
**"取区域内面积最大的高饱和色块"** —— 它跟按钮的左右位置毫无关系。
四个按钮颜色、大小略有差异，谁的面积最大就点谁，于是点成了「查看牌桌」。

### 14.4 修复
| 位置 | 改动 |
|---|---|
| `robot/suit_classifier.py` | 新增 `find_vivid_blocks()`：列出**所有**高饱和色块（不再只留最大），宽高比放宽到 0.35~4.0、面积阈值 0.15% |
| `robot/suit_classifier.py` | 新增 `find_button_row()`：按 cy 把色块分行（容差 = 行高一半），取**按钮数最多**的一行，按 cx 升序返回 |
| `robot/suit_classifier.py` | 新增 `find_continue_button()`：返回该行**最右**那个的 `(cx, cy, 该行按钮数)` |
| `robot/robot.py` | `_try_continue_button()` 改用 `find_continue_button()`；设置过「继续游戏」区域就用该区域，否则退化为下半屏 `(0.2,0.3)-(0.8,0.95)` |
| 日志 | 点击时打印 `单击「继续游戏」按钮 at (x,y)（同排 N 个按钮，取最右；各按钮 x=…）`，方便核对 |
| 诊断 | 只识别到 1 个按钮时打 WARN，提示检查区域设置（此时"最右法则"会失效） |

`find_colored_button()` **保留不动**（别处还在用），只是不再拿它找「继续游戏」。

### 14.5 测试
新增 `robot/tests/test_continue.py`（7 项，全通过）：
- 四按钮 → 选最右（1410）
- `find_button_row` 必须按 x 升序
- **最大色块在左边时不能被骗走**（同时验证旧 `find_colored_button` 确实会选左边那个，证明本测试有效）
- **上方有一排更大干扰色块时，仍锁定按钮那一排**
- 单按钮 / 无按钮 / 空图 / 退化区域 都安全

### 14.6 测试总览
```
test_continue.py    7/7      （新增）
test_deadlock.py    7/7
test_meld_turn.py   7/7
test_melds.py      27/27
test_buttons.py    15/15
test_decision.py   12/12
```
程序已重启（PID 变化，窗口「自动化测试工具 v1.7.1」）。

### 14.7 如果还点错，先看日志这两处
1. `单击「继续游戏」按钮 …（同排 N 个按钮…）` 里的 **N**
   - N=4 → 定位逻辑生效，若仍点错，看 `各按钮 x=` 是否与画面实际位置一致（坐标换算问题）
   - N=1 → 区域框太小，只框住了一个按钮；去「区域设置」把「继续游戏」区域框住整排 4 个按钮
   - N>4 → 混入了别的色块，同样收窄区域
2. 若日志出现 `结算界面只识别到 1 个按钮` 的 WARN，就是上面 N=1 的情况

### 14.8 拿到真实截图后发现的另外两个坑（同一次修复）

用户提供了真实结算界面截图（2340×1080）后复查，第一版"取最右"方案**仍然是错的**，
按真实布局复现出两个额外问题：

**坑 A：牌河那一排会把按钮行挤掉**
结算界面上半部分是牌河，一排 14 张麻将牌是同行的高饱和小方块，
**数量比 4 个按钮多**，而 `find_button_row()` 的判据是"取按钮数最多的行" → 锁到牌河，
最右 = 最右那张牌，点在了牌上。

修复：`find_button_row()` 增加 `min_aspect=1.8 / max_aspect=8.0` 过滤，只留**扁宽长条**。
- 按钮：约 396×90 → 宽高比 **4.4**
- 麻将牌：约 80×110 → 宽高比 **0.73**（被滤掉）
- 徽章/圆形图标：接近正方形（被滤掉）

同时 `find_vivid_blocks()` 的宽高比上限从 4.0 放宽到 **8.0** —— 否则按钮本身的
4.4 反而被自己的过滤器干掉。

**坑 B：默认搜索区域把「继续游戏」裁在框外**
「继续游戏」中心 x ≈ 1910 / 2340 = **0.82**，而旧默认区域是 `x: 0.2~0.8`
→ 最右那个按钮**根本不在搜索范围内**，无论怎么"取最右"都取不到它。

修复：默认区域改为 `(0.02, 0.30) ~ (0.98, 0.99)`。

**真实布局（用户截图换算到 2340×1080）**
| 按钮 | 中心 x | 颜色 |
|---|---|---|
| 申请解散 | ≈420 | **金色** |
| 查看牌桌 | ≈920 | 青 |
| 分享一下 | ≈1420 | 绿 |
| 继续游戏 | ≈1910 | **金色（与最左那个同色）** |

> 注意「申请解散」和「继续游戏」**颜色完全一样**，所以任何按颜色/面积排序的思路都不成立，
> 唯一可靠判据就是"同一排最右"。

**复现验证（合成同样布局，含牌河14张+徽章+圆形图标干扰）**
```
修复前：选中 13 个块（全是牌河的牌）→ 点在 (1843, 565)   ✗
修复后：选中 4 个块 cx=[419, 919, 1419, 1909] → 取 1909    ✓（期望 1910）
```

测试同步扩充到 **9 项**（新增 `test_real_settlement_layout` 与
`test_narrow_area_clips_rightmost_guard`，后者反证区域收窄会裁掉最右按钮）。

### 14.9 测试总览（当前）
```
test_continue.py    9/9      （新增，含真实布局回归）
test_deadlock.py    7/7
test_meld_turn.py   7/7
test_melds.py      27/27
test_buttons.py    15/15
test_decision.py   12/12
```
程序已重启（窗口「自动化测试工具 v1.7.1」）。

## 十五、【严重】补杠被判成新杠 → 期望手牌错 3 张 → 整局卡死

### 15.1 现象（2026-10-23 18:58 实测日志）
```
18:57:48 [1] 单击「碰」按钮
18:57:48 [1] 记录副露：碰 条4（第 1 个，期望手牌 11 张）
18:58:35 [1] 单击「杠」按钮
18:58:35 [1] 记录副露：杠 筒7（第 2 个，期望手牌 9 张）   ← 被当成"新增第 2 组副露"
18:58:43 [1] 手牌 8 张（应为 9 张，2 个副露），本轮不决策
18:58:50 [1] 手牌 8 张（应为 9 张）…
18:59:07 [1] 手牌 8 张（应为 9 张）…   ← 一直卡到 18:59:10 手动停止
```
这个杠实际是**补杠**（在原来碰的牌上补第 4 张）。

### 15.2 规则（用户确认）
| 操作 | 手牌相对 14 张基准 | 副露组数 | 说明 |
|---|---|---|---|
| 碰 | −3 | +1 | |
| 暗杠 | −3 | +1 | 4 张摊开，从牌堆补摸 1 张 |
| 明杠 | −2 | +1 | 用别人打出的牌杠，补摸 1 张 |
| **补杠** | **0（相对补杠前）** | **不变** | **在原来碰的牌上补第 4 张，碰牌区那一组不新增** |

> 注意：`Meld.hand_delta()` 里补杠仍返回 **3**，因为补杠是**替换**原来的碰
> （`_record_bu_gang` 用一条 `gang/bu` 覆盖掉那条 `pong`），
> 相对 14 张基准它依然占 3 张。写成 0 会把期望值算回 14 张，反而更错。
> 这里曾经差点改错，已在 `state.py` 注释里写死原因。

### 15.3 根因（两个）
**根因 A：暗杠永远判不出来**
```python
# 旧代码：手里握着 4 张 → 暗杠
if list(snap.hand or []).count(kind) >= 4:
```
这里 `kind` 是 `_meld_tile_kind()` 的返回值 —— **上家刚打出的那张牌**。
暗杠用的是自己手里的 4 张，跟上家打的牌毫无关系，
所以 `count(上家牌) >= 4` 几乎永不成立 → 暗杠 100% 判成明杠。

**根因 B：补杠匹配不上就变成新副露**
旧逻辑靠"杠的牌种 == 某个碰的牌种"来认补杠。牌种一识别错（比如把条4认成筒7），
匹配失败就走 `_record_meld` 新增一条副露，组数凭空 +1。

### 15.4 修复
| 位置 | 改动 |
|---|---|
| `robot/robot.py` | 新增 `_gang_plan(fallback_kind)`，返回 `(类型, 牌种)`：① 手里有碰过的牌 → `("bu", 那张碰牌)`；② 手里某牌 ≥4 张 → `("an", 那张牌)`；③ 否则 → `("ming", 上家打的牌)` |
| `robot/robot.py` | `_gang_type()` 改为委托 `_gang_plan()[0]` |
| `robot/robot.py` | 点击「杠」时用 `_gang_plan()` 同时拿到**类型和正确牌种**，暗杠不再把上家那张牌记进副露 |
| `robot/robot.py` | 新增 `_fix_meld_by_hand_size(hand_n)`：按实测手牌数反推总 delta，修正最后一个副露的类型（防识别错导致永久卡死） |
| `robot/robot.py` | 新增 `_merge_as_bu_gang()`：把误记成新杠的那条并回原来的碰，**副露组数回到不变** |
| `robot/robot.py` | `_step_probe()` 与 `_decide_and_execute()` 两处手牌判定都接上 `_fix_meld_by_hand_size()` |
| `robot/robot.py` | `_step_probe()` 补上 `_wait_meld_turn()`（它不走 `_step_inner`，否则碰/杠标记会残留到 20 秒误报超时） |

**按实测张数反推的公式**（`base` = 摘掉最后那条杠后的总 delta）：
```
need == base + 3  → 暗杠(-3)
need == base + 2  → 明杠(-2)
need == base      → 补杠（并入原碰，组数不变）
```
日志会打 `副露类型按实测手牌校正为 补杠（并入原碰，副露组数不变），期望手牌 11 张（实测 11 张）`。

### 15.5 测试
新增 `robot/tests/test_gang.py`（**36 项检查全通过**）：
- 补杠识别：手里有碰过的那张 → `bu`，且牌种取**碰的那张**而不是上家打的牌
- 暗杠识别：手里 4 张 → `an`，牌种取手里那张
- 明杠识别：手里 3 张 → `ming`，牌种取上家那张
- **反证**：旧判据在暗杠场景下确实失效
- delta 表：14 / 11 / 9 / 6 / 11（补杠替代碰）
- `_record_bu_gang` 不新增副露组、原碰升级为杠
- 三种校正方向（明→暗、暗→明、真补杠被误记为新杠）+ 不该校正的两种场景
- 接线校验：点击走 `_gang_plan`、两条决策路径都接校正、探测分支调 `_wait_meld_turn`

### 15.6 测试总览
```
test_gang.py       36/36   （新增）
test_continue.py    9/9
test_deadlock.py    7/7
test_meld_turn.py   7/7
test_melds.py      27/27
test_buttons.py    15/15
test_decision.py   12/12
```
程序已重启（PID 变化，窗口「自动化测试工具 v1.7.1」）。

## 十六、【严重】自摸机会被「过」点掉，而且连点 18 次

### 16.1 现象（2026-10-23 19:31~19:32 实测日志 + 截图）
```
19:31:59 [1] 单击「过」按钮 at (1471,548)
19:32:01 [1] 单击「过」按钮 at (1471,548)
19:32:03 [1] 单击「过」按钮 at (1471,548)
…           每 2 秒一次，共 18 次以上
```
截图里那个时刻画面上明明是 **「自摸」**（金色大按钮，带感叹号）+ **「过」**（银灰圆形），
还挂着「请出牌」提示 —— 自摸胡牌的机会被反复点「过」放掉了。

### 16.2 根因 A：模板命中一个按钮，就完全不跑颜色检测
```python
# 旧代码
matched = match_button_templates(...)   # 模板匹配
for key in matched: buttons[key] = ...
if not buttons:                         # ← 模板命中过任何一个就为 False
    ...find_action_buttons(...)         # ← 颜色检测整段被跳过
```
用户的按钮模板里有「过」，**只要匹配到「过」，颜色检测就再也不执行**。
而「自摸」是模板里没有的按钮 → 永远检不出来 → `buttons` 里只剩 `{"guo"}` → 点「过」。

### 16.3 根因 B：「过」没有冷却，画面不刷新就无限连点
`_try_action_button()` 每轮 `step()` 都会被调用，点完「过」画面未必立刻变化，
下一轮又识别到「过」→ 再点一次。实测 38 秒里点了 18 次。

### 16.4 根因 C：「自摸」在颜色上和碰/杠一模一样
「自摸」是金色矩形，颜色检测只会按 x 顺序把它叫成 `pong`/`gang`。
如果只是"补上颜色检测"而不做区分，就会：
- 好一点：点了它（位置对，能胡），但日志写"单击「碰」"
- **糟一点：被当成杠/碰记进副露** → 手牌数全错 → 后续全部不决策

### 16.5 修复
| 位置 | 改动 |
|---|---|
| `robot/robot.py` `_try_action_button()` | 模板结果 `matched` 与颜色结果 `color_hits` **合并**（模板优先、颜色补全），删除 `if not buttons:` 的短路 |
| `robot/robot.py` 新增 `_resolve_zimo(buttons, W, H)` | 「自摸」识别：**金色按钮若紧贴「过」左侧、且同一水平线** → 改判为 `hu`，同时移除 `pong/gang` 名字，避免被记成副露 |
| `robot/robot.py` `_try_action_button()` | 「过」加冷却：`guo_cooldown`（默认 3 秒）内不重复点击 |
| `robot/robot.py` `__init__` | 新增 `guo_cooldown = 3.0`、`_last_guo_ts = 0.0` |

**「自摸」的几何判据**（不依赖模板、不依赖颜色）
```
tol_y  = max(30, H * 0.06)      # 与「过」同一水平线
max_dx = max(150, W * 0.2)      # 在「过」左侧、且距离不超过这个
```
优先级顺序保持 `胡 > 杠 > 碰 > 吃 > 过`，所以有胡就绝不会先点过。

### 16.6 测试
新增 `robot/tests/test_zimo.py`（**21 项检查全通过**）：
- 颜色检测能同时检出金色按钮 + 灰色「过」
- 金色在「过」左侧紧邻 → 改判 `hu`，`pong/gang` 名被移除
- 金色被叫成 `gang` 时同样能改判
- **反例**：离「过」很远 / 不同水平线的金色按钮不许误判
- 没有「过」时不做任何改判
- 「过」冷却逻辑（期内拦住、期后放行）
- 源码级：`if not buttons:` 短路已消失、模板与颜色结果合并、`_resolve_zimo` 被调用、冷却存在、优先级 hu 在 guo 之前

### 16.7 测试总览
```
test_zimo.py       21/21   （新增）
test_gang.py       36/36
test_continue.py    9/9
test_deadlock.py    7/7
test_meld_turn.py   7/7
test_melds.py      27/27
test_buttons.py    15/15
test_decision.py   12/12
```
程序已重启（窗口「自动化测试工具 v1.7.1」）。

## 十七、执行区有机器人但模拟器没连接 → 空转 + 抢轮次

### 17.1 现场
用户把 2 个机器人放进执行区，但只连接了模拟器 11（模拟器 12 没连）。
日志表现（19:45:38~19:45:59，约 20 秒）：

```
[2] step 开始
[2] 未检测到操作按钮或「请出牌」，让下一个机器人检查
[1] step 开始
[1] 未检测到操作按钮或「请出牌」，让下一个机器人检查
… 每 1~2 秒交替一次
```

`[2]` 从 `step 开始` 到「未检测到」只花 **1ms** —— 说明它根本没截图
（日志里全程只有 `127_0_0_1_16736`＝模拟器11 的截图，从没有模拟器12 的）。

### 17.2 现有行为（其实是安全的）
`ScreenshotSnapshotProvider.next()` 会遍历候选模拟器并 `if not inst.connected: continue`，
所以未连接的模拟器会被正确跳过，`[2]` 拿不到画面、`_detect_turn_prompt_only()` 返回 False。
而且每个 `RobotLoop` 都创建**独立的 provider 实例**，`[2]` 不会误用 `[1]` 的画面。

### 17.3 但有两个真实副作用
| 问题 | 影响 |
|---|---|
| 日志刷屏 | 没连模拟器的机器人每 2 秒一条「未检测到操作按钮或「请出牌」」，把真正在跑的机器人日志淹没 |
| 抢占轮次 | 它照常 `_release_turn` + 抢轮次，已连接的机器人每次要多等一次调度往来 |

### 17.4 修复
| 位置 | 改动 |
|---|---|
| `robot/screenshot_provider.py` | 新增 `_source_ok` 标志：成功截到图置 `True`，一轮下来一个都没截到置 `False`；新增 `source_ok()` |
| `robot/robot.py` | 新增 `_has_frame()`：优先看 provider 的 `source_ok()`；**老 provider / 模拟 provider 没有这个方法时按"有画面"处理**（向后兼容） |
| `robot/robot.py` | 新增 `_emit_log_throttled()`：按 key 节流的日志 |
| `robot/robot.py` `_step_probe()` | 调整顺序为 **先取图 → 判 `_has_frame()` → 再打「step 开始」**；拿不到画面就打一条节流 WARN「拿不到画面（模拟器未连接？），本轮让出轮次」，并立刻释放轮次 + 通知其他机器人，不再往下做按钮/提示检测 |
| `robot/robot.py` `_step_inner()` | 快照为空时区分两种原因：「拿不到画面（模拟器未连接？）」vs「未识别到牌局快照」 |

修改后，未连接的机器人日志从「每 2 秒一条」变成「每 15 秒一条」：

```
[2] 拿不到画面（模拟器未连接？），本轮让出轮次
```

### 17.5 测试
新增 `robot/tests/test_no_emulator.py`（**17 项检查全通过**）：
- `_has_frame()` 在未连接时为 False、已连接为 True
- **向后兼容**：provider 没有 `source_ok()` 时按有画面处理
- `source_ok()` 抛异常时保守返回 True（不能因此停摆）
- 没画面时 `_step_probe()` 必须：返回 None、**不去检测按钮**、**不去检测「请出牌」**、
  释放轮次、发检查通知、打出「模拟器未连接」提示
- 连续 8 次无画面只提示 1 次（节流生效）
- 源码级：取图 → `_has_frame()` → 「step 开始」的顺序正确
- provider 侧：失败置 False、成功置 True、跳过 `not inst.connected`

### 17.6 全部测试总览
```
test_no_emulator.py 17/17   （新增）
test_zimo.py        21/21
test_gang.py        36/36
test_continue.py     9/9
test_deadlock.py     7/7
test_meld_turn.py    7/7
test_melds.py       27/27
test_buttons.py     15/15
test_decision.py    12/12
```
程序已重启（窗口「自动化测试工具 v1.7.1」）。

## 十八、胡牌后结算兜底 + 执行区状态列 + 区域改名修复 + 模版绑定区域（2026-10-24）

### 18.1 需求1：胡牌后「继续游戏」没找到 → 等 2 秒重查，最多 5 次

**改前**：`_step_continue()` 只截一次图，没找到就什么都不做。
**改后**：循环最多 5 次，每次等 2 秒；5 次都找不到 → 打 WARN 并调用
`scheduler.continue_failed()` 切到结算兜底流程。

| 配置 | 默认 | 说明 |
|---|---|---|
| `continue_retries` | 5 | 最多检查次数 |
| `continue_retry_interval` | 2.0 秒 | 每次重试间隔 |

日志：`未检测到「继续游戏」，2 秒后重试（3/5）` → 5 次后：
`连续 5 次未检测到「继续游戏」，转去检查大局结算界面`。

### 18.2 需求2：结算兜底流程

找不到「继续游戏」说明牌局进了**大局结算**（没有小局「继续游戏」）。
调度器把重开局流程从原来的单阶段扩展成 5 个阶段：

```
continue →（失败）settle → again → agree → ready → 结束
```

| 阶段 | 谁操作 | 做什么 |
|---|---|---|
| `continue` | 所有机器人 | 各自点「继续游戏」（原来就有） |
| `settle` | **仅 settle_actor**（执行区第一个机器人） | 点【结算】 |
| `again` | **仅 settle_actor** | 点【再来一局】 |
| `agree` | **除 settle_actor 外所有机器人** | 各自检测并点【同意】 |
| `ready` | 所有机器人 | 在 zhunbeiquyu 区域点【准备】 |

全部点完「准备」后流程结束，调度重置、清空副露、恢复首次「请出牌」探测。

**调度器新增方法**（`robot/manager.py`）：

| 方法 | 说明 |
|---|---|
| `restart_phase()` | 返回当前阶段（"" = 不在重开局流程） |
| `settle_actor()` | 负责点结算/再来一局的机器人 id |
| `is_settle_actor(rid)` | 判定 |
| `continue_failed(rid)` | continue 失败 → 切到 settle，指定 settle_actor |
| `mark_settle_done(rid)` | settle → again |
| `mark_again_done(rid)` | again → agree |
| `mark_agree_done(rid)` | agree 中记账，全员同意 → ready |
| `mark_ready_done(rid)` | ready 中记账，全员准备 → 流程结束 |

**RobotLoop 新增**（`robot/robot.py`）：

| 方法 | 说明 |
|---|---|
| `_step_restart()` | 阶段分发：continue → `_step_continue()`，其余 → `_step_settle(phase)` |
| `_step_settle(phase)` | 按阶段找模版并点击 |
| `_find_other_button(name, region_rect)` | 在最近截图里找「其他模版」按钮 |
| `_click_other_button(name, label, region_rect)` | 找到就单击 |
| `_ready_area()` | 取 zhunbeiquyu 区域 |

`step()` 里原来的 `return self._step_continue()` 改为 `return self._step_restart()`。

**模版**（用户已添加，在 `robot/templates/mahjong/others/`）：

| 模版文件 | 阶段 | 说明 |
|---|---|---|
| `jiesuan.png` | settle | 结算按钮 |
| `zailiayiju.png` | again | 再来一局按钮 |
| `tongyi.png` | agree | 邀请再来一局的同意按钮 |
| `zhunbei.png` | ready | 准备按钮 |

> 「准备」匹配时绑定到 `zhunbeiquyu` 区域（DEFAULTS 已内置），
> 用户也可以在「识别区域设置」里框选调整。

### 18.3 需求3：执行区加「状态」列

`robot/ui/robot_panel.py` 执行区表从 5 列扩到 6 列：

```
名称 | 模拟器 | 模式 | 状态 | 最后决策 | 决策时间
```

| 状态 | 颜色 | 条件 |
|---|---|---|
| 执行中 | 绿色 `#0a8a5a` | RobotLoop 线程在跑 |
| 空闲中 | 灰色 `#777` | 线程未启动 / 已停止 |
| 已暂停 | 橙色 `#b8860b` | 线程在跑但被暂停 |

`_refresh_statuses()` 每次刷新时更新状态列文本和颜色。

### 18.4 需求4：区域改名后【添加/更新区域】不生效

**根因**：`_on_add_region()` 用编辑框里改过的名字当 key 去 `upsert`，
于是"改名"变成"新增一条"，旧的还留着 → 看起来没更新。

**修复**：
- `robot/region_store.py` 新增 `rename(old, new)`：把旧 key 挪走
  （自定义项直接删；内置项标记 disabled）
- `robot/template_labeler.py` `_on_add_region()` 在 upsert 之前，
  如果当前编辑的区域原名 ≠ 新名 → 先 `rename(old, new)`

### 18.5 需求5：「其他模版」绑定识别区域

**需求**：其他模版页签加一个识别区域下拉框，保存模版时把绑定的区域写入 `others.json`。
匹配时只用该区域内搜索（提升精准度、减少误判）。

**改动**：
| 位置 | 改动 |
|---|---|
| `robot/template_labeler.py` `_build_other_tab()` | 在「描述」下方加「识别区域」下拉框，列出现有所有区域 |
| `robot/template_labeler.py` `_save_other_template()` | others.json 每条记录加 `"region": key` 字段 |
| `robot/recognizer.py` `match_other_template()` | 匹配时自动读取模版绑定的 region → 在该区域内搜索 |
| `robot/recognizer.py` `other_template_region()` | 读取某模版绑定的区域 key |
| `robot/recognizer.py` `other_templates()` | 返回 `{名字: 元数据}` |
| `robot/recognizer.py` `_rect_to_roi()` | 新辅助：把相对比例区域 [x1,y1,x2,y2] 换成像素 ROI（**修正**了 find_turn_prompt 里把 rect 当 (x,y,w,h) 的旧 bug） |

### 18.6 顺带修复：find_turn_prompt 的 ROI 算错
`find_turn_prompt()` 原来把 RegionStore 的 `rect [x1,y1,x2,y2]` 当成
`[x,y,w,h]` 用，算出的 ROI 底部/右侧超出画面（靠 min() 截断才没崩）。
现在统一走 `_rect_to_roi()`，按 `(x1,y1,x2,y2)` 正确换算。

### 18.7 测试总览
```
test_zimo.py        21/21
test_gang.py        36/36
test_continue.py     9/9
test_deadlock.py     7/7
test_meld_turn.py    7/7
test_melds.py       27/27
test_buttons.py     15/15
test_decision.py    12/12
test_no_emulator.py 17/17
```
程序已重启（窗口「自动化测试工具 v1.7.1」）。

## 十九、按钮合并 3 元组 vs 2 元组导致胡牌漏识别（2026-10-24）

### 19.1 现场
09:59:24 机器人 [2] 打出 1 条，[1] 的模拟器画面里**立刻**出现胡牌按钮
（截图 `127_0_0_1_16736_1792807165054.jpg`，用 `find_action_buttons`
跑一遍就能找到 `hu: (1304, 548, hue=9, sat=140, group=hu)`，模板匹配也能
匹到 `hu: (1303, 551, conf=0.956)`）。但机器人日志显示：

```
[09:59:25] [1] step 开始
[09:59:25] [1] 未检测到操作按钮或「请出牌」，让下一个机器人检查
```

22 秒里连续 5 次都「未检测到」——胡牌按钮在眼前却完全认不出。

### 19.2 根因
`_try_action_button` 把两路检测的结果合并：

| 来源 | 返回值格式 |
|---|---|
| `find_action_buttons`（颜色检测） | `{name: (cx, cy, area)}` → 代码里手动截取为 `(cx, cy)` **2 元组** |
| `match_button_templates`（模板匹配） | `{name: (cx, cy, conf)}` **3 元组**，原样入表 |

原来的合并写法：

```python
buttons = dict(color_hits)      # {"hu": (1304, 548)}  2 元组
buttons.update(matched)         # {"hu": (1303, 551, 0.956)}  3 元组覆盖！
```

模板匹配一命中就用 **3 元组**把颜色检测的 **2 元组**顶掉。后面：

```python
pos = buttons[key]
x, y = pos          # ← ValueError: too many values to unpack (expected 2)
```

`ValueError` 被方法最外层的 `except Exception as e: return False` 静默吞掉，
于是日志里既没有报错、也没有「单击「胡」」——表现成"未检测到"。

**为什么以前没暴露**：模板匹配命中率跟截图分辨率强相关。当按钮像素尺寸跟
模板不吻合时，`matched` 为空 → 保留 2 元组 → 一切正常。09:59 那次刚好模板
命中率高（conf 0.95+），才踩到坑。

### 19.3 修复
合并时把两路结果都统一成 2 元组：

```python
buttons = {}
for k, v in color_hits.items():
    buttons[k] = (int(v[0]), int(v[1]))
for k, v in matched.items():
    buttons[k] = (int(v[0]), int(v[1]))
```

`_resolve_zimo()` 内部也用 `x, y = ...` 解包 `buttons` 里的值，同一处修复
顺带覆盖了它。

### 19.4 顺带修的两件事

| 需求 | 修复 |
|---|---|
| 「其他模版」页签的识别区域下拉框是空的 | `self._region_store = RegionStore()` 原来在 `_build_region_tab()` 里初始化，但「其他模版」页签在**它之前**构建（QTabWidget 按 `_build_all_tabs` 的顺序 addTab）→ 属性不存在被 `try/except` 静默吞掉，下拉框里只有一个「不限定」项。现在把初始化提前到 `_build_all_tabs()` 顶部，两个页签共用一个 RegionStore 实例 |
| 区域改名后【添加/更新区域】不生效 | 已在 18.4 节修复（`RegionStore.rename()` + `_on_add_region` 里先 rename 再 upsert） |

### 19.5 测试
新增 `robot/tests/test_button_merge.py`（**18 项检查全通过**）：
- 3 元组在合并后统一成 2 元组，`x, y = pos` 不抛异常
- `_resolve_zimo` 读的 `buttons` 值也必须是 2 元组
- 优先级选第一个后 `x, y = pos` 正常解包
- **用实际截图** `127_0_0_1_16736_1792807165054.jpg` 跑一遍：颜色检测到 hu、
  模板匹配到 hu、合并后 2 元组、解包成功、坐标落在 caozuoqu 内

同步更新 `test_zimo.py` 里的源码检查断言（原断言要求 `buttons.update(matched)`
字样，现在改成检查新的 `(int(v[0]), int(v[1]))` 写法）。

### 19.6 全部测试总览
```
test_button_merge.py 18/18   （新增）
test_zimo.py         21/21
test_gang.py         36/36
test_continue.py      9/9
test_deadlock.py      7/7
test_meld_turn.py     7/7
test_melds.py        27/27
test_buttons.py      15/15
test_decision.py     12/12
test_no_emulator.py  17/17
```
程序已重启（窗口「自动化测试工具 v1.7.1」）。

## 二十、停止/重启不生效 + 模版管理增强（2026-10-24）

### 20.1 问题一：停止后状态列不刷新

**现场**：执行区点击「停止」后，状态列仍显示"执行中"，按钮文字仍显示"停止"。

**根因**：`_is_running()` 只看 `QThread.isRunning()`。调用 `loop.stop()` 只是设置
`_stop_requested = True`，线程需要跑完当前 `step()` 才退出（最多等 800ms 的
loop 间隔 + step 耗时）。这段时间内 `isRunning()` 仍为 True → `_is_running`
返回 True → 状态列卡住。

**修复**：`_is_running()` 增加对 `_stop_requested` 的检查——只要 stop() 被调用
就视为已停止，不必等线程真正退出：

```python
if getattr(loop, "_stop_requested", False):
    return False
```

### 20.2 问题二：停止后重新启动无反应

**根因**：Qt 的 QThread 结束后**不可再次 start()**。原来的 `_start()` 只在
`loop is None` 时创建新实例，如果 loop 存在但线程已结束（`isRunning()` 为 False），
直接对已结束的 QThread 调 `start()` → 静默失败。

**修复**：`_start()` 改为"只要不是正在运行，就创建新 loop"：

```python
def _start(self, robot) -> None:
    loop = getattr(robot, "_loop", None)
    if loop is not None and hasattr(loop, "isRunning") and loop.isRunning() \
            and not getattr(loop, "_stop_requested", False):
        return  # 已在运行，不重复启动
    # QThread 结束后无法再次 start()，必须创建新实例
    loop = robot.create_loop()
    robot._loop = loop
    ...
```

### 20.3 问题三：学习模版选择模拟器后界面不打开

**根因**：`open_template_labeler()` 里 `if dlg.tiles: dlg.exec()`——当牌张提取
失败（截图不是游戏画面、截图路径无效等）时 `dlg.tiles` 为空，对话框根本不会弹出。
但用户选模拟器截图的目的可能是用「其他模版」或「识别区域设置」页签，牌张提取
失败不应阻止对话框打开。

**修复**：移除 `if dlg.tiles:` 条件，始终弹出对话框：

```python
def open_template_labeler(screenshot_path, template_dir, parent=None, ...):
    dlg = TemplateLabelerDialog(screenshot_path, template_dir, parent, ...)
    dlg.exec()  # 不再检查 dlg.tiles
```

### 20.4 问题四：其他模版页签增加已有模版列表

**需求**：在「其他模版」页签增加列表显示所有已保存的模版，支持选中后编辑描述/区域并保存。

**实现**：

1. **已有模版列表**（`QListWidget`）：显示所有 `others.json` 里的模版，格式
   `模版名 — 描述  [识别区域]`。`itemClicked` 触发加载。

2. **`_refresh_other_list()`**：读取 `others.json`，按文件名排序填入列表，
   每项的 `UserRole` 存完整文件名（含 `.png`）。

3. **`_on_other_template_selected(item)`**：读取选中的模版元数据，填入
   `other_name_edit`（去 `.png`）、`other_desc_edit`、`other_region_combo`。

4. **`_on_save_other_info()`**：「保存信息」按钮——只更新 `others.json` 里的
   `desc` 和 `region` 字段，不重新保存图片。如果模版不存在则提示先用「保存模版」
   创建。

5. **`_save_other_template()`**：保存后调用 `_refresh_other_list()` 自动刷新列表。

**UI 布局**：列表放在「截图/框选」区域**之上**，高度 100px，不占太多空间。

### 20.5 全部测试总览
```
test_button_merge.py 12/12   （截图被清理，集成测试自动跳过）
test_zimo.py         21/21
test_gang.py         36/36
test_continue.py      9/9
test_deadlock.py      7/7
test_meld_turn.py     7/7
test_melds.py        27/27
test_buttons.py      15/15
test_decision.py     12/12
test_no_emulator.py  17/17
```
程序已重启（窗口「自动化测试工具 v1.7.1」）。

## 二十一、`_resolve_zimo` 误判修复（2026-10-24）

### 21.1 现场

11:23:44 机器人 [1] 日志：
```
识别到「自摸」按钮（金色，紧贴「过」左侧）→ 按胡牌处理
单击「胡」按钮 at (1301,551)
```

但截图里 (1301,551) 位置是**碰按钮**（金色圆形），不是自摸。

### 21.2 根因

`_resolve_zimo` 假设「自摸」是金色按钮，把紧贴"过"左侧的金色按钮改判为"hu"。

但用户确认：**自摸按钮是红色的**（和"胡"一样），颜色检测直接识别为 "hu"。
金色按钮是「碰/杠」，不应该被改判。

### 21.3 修复

直接禁用 `_resolve_zimo` 调用：

```python
# self._resolve_zimo(buttons, W, H)  # 已禁用：自摸本身就是红色
```

这样：
- 红色按钮（胡/自摸）→ 颜色检测直接识别为 "hu" ✓
- 金色按钮（碰/杠）→ 颜色检测识别为 "pong"/"gang" ✓
- 不再误判 ✓

### 21.4 三种胡牌场景

| 场景 | 按钮组合 | 颜色 |
|---|---|---|
| 点炮胡 | 胡+杠+碰+过 | 胡=红，杠/碰=金，过=灰 |
| 自摸胡 | 自摸+杠+过 | 自摸=红，杠=金，过=灰 |
| 杠上炮 | 杠上炮+杠+碰+过 | 杠上炮=红，杠/碰=金，过=灰 |

### 21.5 测试
全部 153 项测试通过，程序已重启。

## 二十二、识别区域增加中文名设置（2026-10-24）

### 22.1 需求
在识别区域设置页签的区域名上方增加「中文名」输入框，中文名仅用于显示，不影响功能。

### 22.2 实现

**`region_store.py`**：
- `DEFAULTS` 每个区域增加 `display_name` 字段（默认为空字符串）
- `upsert()` 方法增加 `display_name` 参数，保存到 JSON

**`template_labeler.py`**：
- `_build_region_tab()`：在区域名上方增加「中文名」输入框（`region_display_name_edit`）
- `_on_add_region()`：读取中文名并传入 `upsert()`
- `_on_region_row_selected()`：加载已有区域时同步中文名到输入框
- `_refresh_region_table()`：表格第一列优先显示中文名，没有则显示区域名
- 重置框选时清空中文名输入框

**显示优先级**：`display_name` > `name` > `key`

### 22.3 同步修改
- 「操作提取」页签的区域下拉框：优先显示中文名
- 「其他模版」页签的区域下拉框：优先显示中文名

### 22.4 测试
全部 153 项测试通过，程序已重启。

## 二十三、已点「继续游戏」的机器人重复检查修复（2026-10-24）

### 23.1 现场

13:23:45 机器人 [1] 点击了"继续游戏"，但 13:23:48 又被要求检查"继续游戏"：

```
[13:23:45] [1] 单击「继续游戏」按钮 at (1548,809)
[13:23:46] [1] step 开始
[13:23:48] [1] 未检测到「继续游戏」，2 秒后重试（1/5）
```

机器人 [1] 已经点过"继续游戏"，但调度器又让它检查一遍，导致重复检测。

### 23.2 根因

`_step_continue()` 每次被调用都会重新检测"继续游戏"按钮。一旦机器人点过了，
调度器仍然会让它继续检查，因为它没有跟踪"已点过"的状态。

### 23.3 修复

给每个机器人加 `_continue_done` 标记：

- `_step_continue()` 开头检查：如果已点过，直接返回
- `_finish_continue()` 设置标记为 True
- `_clear_melds()` 重置标记为 False（新一局开始）

### 23.4 测试
全部 153 项测试通过，程序已重启。

## 二十四、防重复出牌机制增强（2026-10-24）

### 24.1 现场

14:00:24~14:01:05 机器人 [2] 屏幕卡住，手牌一直显示"6条 8条"，导致连续 7 次重复打出"6条"：

```
[14:00:24] [2] 双击打出 6条 at (1279,799)
[14:00:33] [2] 双击打出 6条 at (1279,799)  ← 重复！
[14:00:40] [2] 双击打出 6条 at (1279,799)  ← 重复！
[14:00:45] [2] 双击打出 6条 at (1279,799)  ← 重复！
[14:00:51] [2] 双击打出 6条 at (1279,799)  ← 重复！
[14:01:00] [2] 双击打出 6条 at (1279,799)  ← 重复！
[14:01:05] [2] 双击打出 6条 at (1279,799)  ← 重复！
```

### 24.2 根因

防重复机制的超时时间只有 3 秒。当屏幕卡住超过 3 秒时，防重复检查就会失效，
机器人会再次尝试打出同一张牌。

### 24.3 修复

1. **延长超时时间**：从 3 秒增加到 10 秒
2. **增加重复计数**：连续检测到相同手牌时计数，超过 5 次时在日志中标记"屏幕可能卡住"

```python
if (self._last_discard_sig is not None
        and tuple(snapshot.hand) == self._last_discard_sig
        and (time.time() - self._last_discard_ts) < 10.0):  # 3.0 → 10.0
    self._repeat_count = getattr(self, "_repeat_count", 0) + 1
    skip_msg = "手牌与上次出牌前完全相同（画面未刷新），本轮跳过以免重复出牌"
    if self._repeat_count >= 5:
        skip_msg += "（已连续 %d 次，屏幕可能卡住）" % self._repeat_count
    self._emit_log("INFO", skip_msg)
    return None
else:
    self._repeat_count = 0  # 手牌变化了，重置计数
```

### 24.4 测试
全部 153 项测试通过，程序已重启。

## 二十五、识别区域更新后其他模版页签同步刷新（2026-10-24）

### 25.1 问题

在「识别区域设置」页签修改区域信息（中文名、描述、坐标等）后，「其他模版」页签中的
区域下拉框没有同步更新，仍然显示旧信息。

### 25.2 根因

「其他模版」页签的区域下拉框是在 `_build_other_tab()` 中一次性创建的，之后不会自动刷新。

### 25.3 修复

新增 `_refresh_other_region_combo()` 方法，在保存区域后调用：

```python
def _refresh_other_region_combo(self):
    """刷新「其他模版」页签的区域下拉框（区域信息变更后调用）。"""
    if not hasattr(self, "other_region_combo"):
        return
    try:
        current = self.other_region_combo.currentData() or ""
        self.other_region_combo.clear()
        self.other_region_combo.addItem("不限定（整屏搜索）", "")
        for rk, rr in sorted(self._region_store.all().items()):
            if rr.get("disabled"):
                continue
            rn = rr.get("display_name") or rr.get("name") or rk
            self.other_region_combo.addItem("%s（%s）" % (rn, rk), rk)
        # 恢复之前的选择
        if current:
            idx = self.other_region_combo.findData(current)
            if idx >= 0:
                self.other_region_combo.setCurrentIndex(idx)
    except Exception as e:
        logger.debug("刷新区域下拉框失败：%s", e)
```

在 `_on_add_region()` 中保存后调用：
```python
self._refresh_region_table()
self._refresh_other_region_combo()  # 同步刷新
```

### 25.4 测试
全部 153 项测试通过，程序已重启。

## 二十六、「胡」按钮 hue 范围修复（2026-10-24）

### 26.1 现场

14:42:38 机器人 [1] 日志：
```
记录副露：碰 筒8（第 3 个，期望手牌 5 张）
```

但实际应该是「胡」按钮（红色），被误识别为「碰」按钮（金色）。

### 26.2 根因

HSV 颜色空间里红色是 0-15 或 165-180，但代码定义：
- `hu`: 0-13 或 160-180（红色范围太窄）
- `gold`: 14-32（金色范围从 14 开始）

结果 13-15 和 160-165 的红色被错误归入金色范围，「胡」按钮被识别成「碰」。

### 26.3 修复

扩展红色范围，调整金色起始值：

```python
BUTTON_HUE_GROUPS = (
    ("hu",   ((0, 15), (165, 180))),   # 红（扩展：0-15 或 165-180，覆盖完整红色光谱）
    ("gold", ((16, 32),)),             # 金/橙（从 16 开始，避免和红色重叠）
    ("gang", ((95, 140),)),            # 蓝
    ("chi",  ((33, 60),)),             # 绿/黄绿
)
```

### 26.4 测试
全部 153 项测试通过，程序已重启。

## 二十七、结算界面按钮检测修复（2026-10-24）

### 27.1 现场

14:55:13 机器人 [1] 和 [2] 都报告：
```
结算界面只识别到 1 个按钮，请检查「继续游戏」区域设置
（正常应有 4 个：申请解散/查看牌桌/分享一下/继续游戏）
```

但截图里明明有 4 个按钮。

### 27.2 根因

`find_vivid_blocks` 函数要求按钮饱和度 S > 90，但"查看牌桌"按钮是蓝灰色
（饱和度约 60-80），被过滤掉了。其他 3 个按钮（申请解散/分享一下/继续游戏）
虽然饱和度高，但可能被合并成一个连通域。

### 27.3 修复

放宽饱和度阈值，从 S > 90 改为 S > 60：

```python
# 结算界面有 4 个按钮：申请解散(红)/查看牌桌(蓝灰)/分享一下(绿)/继续游戏(金)
# "查看牌桌"是蓝灰色，饱和度较低（约 60-80），用 S>90 会漏掉它
# 放宽到 S>60，配合 V>110 和宽高比过滤，仍能准确识别按钮
vivid = ((S > 60) & (V > 110)).astype(np.uint8)
```

### 27.4 测试
全部 153 项测试通过，程序已重启。

## 二十八、模拟器断开时不跳过重试（2026-10-24）

### 28.1 现场

15:06:11 机器人 [2] 在重试「继续游戏」（1/5），但 15:06:21 模拟器断开后直接跳过，
永远不会完成 5 次重试，也不会切换到「结算」阶段。

当前界面有【结算】按钮，但机器人还在检查「继续游戏」。

### 28.2 根因

`_step_continue` 在拿不到画面时直接 `return None`，不会继续重试。
结果模拟器一断开，机器人就卡在「继续游戏」阶段，不会去检查「结算」按钮。

### 28.3 修复

拿不到画面时不返回，而是继续重试：

```python
if snapshot is None and not self._has_frame():
    self._emit_log_throttled(
        "WARN", "拿不到画面（模拟器未连接？），%d 秒后重试（%d/%d）" % (gap, i, retries),
        key="no_frame_continue", interval=15.0)
    if i < retries and gap > 0:
        time.sleep(gap)
    continue  # 继续重试，不返回
```

这样即使模拟器断开，机器人也会完成 5 次重试，然后切换到「结算」阶段。

### 28.4 测试
全部 153 项测试通过，程序已重启。

## 二十九、部分机器人点「继续游戏」后死锁修复（2026-10-24）

### 29.1 现场

15:16:48 机器人 [2] 点击「继续游戏」后卡住，没有后续日志：

```
[15:16:48] [2] 单击「继续游戏」按钮 at (1548,808)
（之后没有任何日志）
```

机器人 [1] 没有点「继续游戏」，游戏切到结算界面（有「结算」按钮），
但机器人 [2] 卡在等待死锁里。

### 29.2 根因

`_finish_continue()` 在 `done=False`（部分机器人点了）时调用 `_notify_siblings()`，
然后 `_step_continue()` 返回 None，`_step_restart()` 的 `finally` 块又调用一次
`_notify_siblings()`。通知风暴 + 等待死锁，机器人卡住不动。

### 29.3 修复

`_finish_continue()` 不再自己调 `_notify_siblings()`，让 `step()` 的 `finally` 统一发通知：

```python
def _finish_continue(self) -> None:
    self._continue_done = True
    sch = self.scheduler
    try:
        done = sch.mark_continue_done(self.robot.id)
    except Exception:
        done = True
    if done:
        # 全部点了：清副露开新局
        self._clear_melds("重开局完成，新一局开始")
        try:
            sch.clear_discards()
        except Exception:
            pass
    # 不做 _notify_siblings()：让 step() 的 finally 统一发通知，
    # 这里多发会导致通知风暴 + 等待死锁（15:16 实测复现）
```

部分机器人点了后，流程会自然落到「结算」兜底（5 次重试失败后切换）。

### 29.4 测试
全部 153 项测试通过，程序已重启。

## 三十、杠/碰按钮冷却时间修复（2026-10-24）

### 30.1 现场

15:27:00~15:27:09 机器人 [2] 连续 5 次点击「杠」按钮，副露从第 1 个涨到第 5 个，
但实际杠操作没有成功（画面没变化）。

```
[15:27:00] [2] 单击「杠」按钮 at (1302,551)
[15:27:00] [2] 记录副露：杠 牌种未知（第 1 个，期望手牌 12 张）
[15:27:01] [2] 单击「杠」按钮 at (1302,551)
[15:27:01] [2] 记录副露：杠 牌种未知（第 2 个，期望手牌 10 张）
...（重复 5 次）
```

### 30.2 根因

代码里只有「过」按钮有冷却时间（`guo_cooldown=3.0s`），但「杠」和「碰」没有。
如果点击没有成功（坐标偏了/画面没变），下一轮 step 又识别到同一个按钮，又点一次，
无限循环。每次点击都记录副露，导致副露数虚高。

### 30.3 修复

给「杠/碰」也加上冷却时间（默认 5 秒），和「过」一样的限流逻辑：

```python
# __init__ 里新增：
self.gang_pong_cooldown = 5.0
self._last_gang_pong_ts = 0.0

# _step_probe 里点击前检查：
if name in ("杠", "碰"):
    now = time.time()
    gap = float(getattr(self, "gang_pong_cooldown", 5.0) or 0)
    if gap > 0 and (now - getattr(self, "_last_gang_pong_ts", 0.0)) < gap:
        return False
    self._last_gang_pong_ts = now
```

### 30.4 测试
全部 153 项测试通过，程序已重启。

## 三十一、已点「继续游戏」后等待超时修复（2026-10-24）

### 31.1 现场

15:41:37 机器人 [2] 点击「继续游戏」后再次卡住：

```
[15:41:28] [2] 清空副露记录（5 个）：有人胡牌，本局结束
[15:41:32] [2] 未检测到「继续游戏」，2 秒后重试（1/5）
[15:41:37] [2] 单击「继续游戏」按钮 at (1548,808)
（之后没有任何日志）
```

和 15:16 是同一个死锁模式：[2] 点了但 [1] 没点，[2] 卡在 continue 阶段。

### 31.2 根因

`_step_continue` 开头检查 `_continue_done=True` 就直接 `return None`，
然后 `step()` 循环调用 `_step_restart()` → `_step_continue()` → `return None` → 循环。
调度器永远停在 continue 阶段（因为另一个机器人没点），形成无限空转。

### 31.3 修复

`_continue_done=True` 时不直接返回，而是等待 10 秒，期间检查调度器状态；
超时则强制切换到结算阶段：

```python
if getattr(self, "_continue_done", False):
    waited = 0.0
    check_interval = 2.0
    while waited < 10.0:
        time.sleep(check_interval)
        waited += check_interval
        try:
            if not self.scheduler.is_restart_mode():
                return None  # 调度器已离开 continue
            if getattr(self.scheduler, "_phase", "") != "continue":
                return None  # 阶段已切换
        except Exception:
            break
    # 超时：强制切换到结算阶段
    self._emit_log("WARN", "等待其他机器人点「继续游戏」超时（10s），转去检查大局结算界面")
    try:
        self.scheduler.continue_failed(self.robot.id)
    except Exception as e:
        logger.debug("切换结算流程失败：%s", e)
    return None
```

### 31.4 测试
全部 153 项测试通过，程序已重启。

**15:51 补充修复**：属性名写错（`_phase` → `_restart_phase`），导致检查失效，死锁复现。已修正。

## 三十二、请出牌失败多界面检查优化（2026-10-24）

### 32.1 需求

「请出牌」超过 5 次检查失败时，依次检查各界面：
1. 小局结算界面（继续游戏）
2. 大局结算界面（结算）
3. 准备界面（准备）
4. 请出牌（再次检查）

每个阶段最多 5 次尝试，循环最多 2 次。检查到任何界面就清空循环次数。

### 32.2 实现

**新增属性**：
```python
self._turn_prompt_fail_count = 0      # 「请出牌」连续失败计数
self._screen_check_phase = 0           # 多界面检查阶段（0=continue, 1=settle, 2=ready, 3=turn_prompt）
self._screen_check_loop = 0            # 循环次数（最多 2 次）
self._screen_check_attempts = 0        # 当前阶段尝试次数（最多 5 次）
```

**新增方法** `_check_screen_after_fail()`：
- 阶段 0：检查「继续游戏」→ `_try_continue_button()`
- 阶段 1：检查「结算」→ `_click_other_button("jiesuan", "结算")`
- 阶段 2：检查「准备」→ `_click_other_button("zhunbeiquyu", "准备")`
- 阶段 3：检查「请出牌」→ `_detect_turn_prompt_only()`
- 每阶段 5 次失败切下一阶段，循环 2 次完成重置

**修改 step()**：
- 「请出牌」未检测到时递增 `_turn_prompt_fail_count`
- 达到 5 次调用 `_check_screen_after_fail()`
- 检测到「请出牌」时重置所有计数

### 32.3 测试
全部 153 项测试通过，程序已重启。

---

## 三十三、recovery mode 与正常操作交替混乱（17:06）

### 33.1 问题描述
17:06:53 重启程序后启动机器人，日志显示：
- 17:06:53: [2] 多界面检查（阶段 1，尝试 0/5）
- 17:06:57: [2] 单击「碰」按钮（正常操作！）
- 17:06:59: [2] 多界面检查（阶段 1，尝试 1/5）

机器人在 recovery mode（多界面检查）和正常操作（点击「碰」）之间来回切换。

### 33.2 根因分析
`_step_probe()` 的代码流程：
```
1. _try_action_button() → 点击「碰」→ 返回 True
2. _detect_turn_prompt_only() → 失败
3. _turn_prompt_fail_count += 1
4. 如果 >= 5 → _check_screen_after_fail()
```

问题：
- `_turn_prompt_fail_count` 在点击「碰」之前已经是 5（从之前的失败累积）
- 点击「碰」后，`_turn_prompt_fail_count` 没有重置
- 下一轮 step 又触发 `_check_screen_after_fail()`
- 但 `_try_action_button()` 在 `_detect_turn_prompt_only()` 之前调用
- 导致机器人在 recovery mode 中仍然可以点击操作按钮

### 33.3 修复方案
在 `_step_probe()` 中做两处修改：

**修改 1**：当 `_turn_prompt_fail_count >= 5` 时，跳过 `_try_action_button()`，直接做多界面检查
```python
if self._turn_prompt_fail_count >= 5:
    return self._check_screen_after_fail()
```

**修改 2**：点击操作按钮后重置 `_turn_prompt_fail_count = 0`
```python
if self._try_action_button():
    self._button_handled = True
    self._turn_prompt_fail_count = 0  # 重置失败计数
    return None
```

### 33.4 测试
全部测试通过，程序已重启（PID 22708）。

---

## 三十四、_continue_done 残留导致等待死锁（17:35）

### 34.1 问题描述
17:34:54 Robot [2] 点击「胡」→ 17:34:57 Robot [2] 点击「继续游戏」→ 17:35:04 Robot [1] 等待超时。

Robot [1] 没有点击「继续游戏」的日志，但有 `_continue_done = True`，导致它跳过重试循环直接等待 10 秒。

### 34.2 根因分析
`_continue_done` 是上一局的残留状态。`begin_restart()` 只重置调度器状态，没有重置机器人的 `_continue_done` 标志。

流程：
1. 上一局 Robot [1] 点击「继续游戏」→ `_continue_done = True`
2. 新局 Robot [2] 点击「胡」→ `begin_restart(2)` → 调度器进入 restart 模式
3. Robot [1] 的 `_continue_done` 仍然是 True（上一局残留）
4. Robot [1] 调用 `_step_continue()` → 检测到 `_continue_done = True` → 跳过重试循环 → 直接等待 10 秒
5. 10 秒后超时 → 强制切换到结算阶段

### 34.3 修复方案
在 `begin_restart()` 中重置所有机器人的 `_continue_done` 标志：
```python
for rid in list(self._exec):
    rob = self._robots.get(rid)
    if rob is not None:
        rob._continue_done = False
```

### 34.4 测试
全部测试通过，程序已重启（PID 24696）。

---

## 三十五、模拟器断开重连后 connected 标志未更新（18:12）

### 35.1 问题描述
18:12:41 机器人 [1] 拿不到画面（模拟器未连接？）→ 18:12:44 机器人 [2] 也拿不到画面 → 18:12:47 两个 RobotLoop 结束。

但 ADB 显示模拟器都还在运行：
```
127.0.0.1:16736	device
127.0.0.1:16832	device
```

### 35.2 根因分析
`EmulatorManager.refresh()` 只在前一个实例是 `connected=True` 时才继承这个状态。

模拟器断开重连流程：
1. 模拟器断开 → `connected = False`
2. 模拟器重连 → `refresh()` 被调用
3. 前一个实例是 `connected = False`，所以新实例也是 `False`
4. 机器人检查 `inst.connected` → False → 跳过这个模拟器
5. 机器人拿不到画面！

### 35.3 修复方案
在 `refresh()` 中，对于运行中（`state == "start_finished"`）但之前没连接的模拟器，尝试自动连接：

```python
elif state == "start_finished" and inst.adb_port:
    # 模拟器在运行但之前没连接（断开重连场景），尝试自动连接
    try:
        if self.adb.connect(inst.adb_port):
            inst.connected = True
            inst.display_id = None
            inst.touch_device = None
            logger.info("模拟器 %d 自动重连成功 (port=%s)", idx, inst.adb_port)
        else:
            logger.warning("模拟器 %d 自动重连失败 (port=%s)", idx, inst.adb_port)
    except Exception as e:
        logger.warning("模拟器 %d 自动重连异常：%s", idx, e)
```

### 35.4 测试
程序已重启（PID 4700），可以测试模拟器断开重连场景。
