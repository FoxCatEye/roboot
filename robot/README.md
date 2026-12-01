# 机器人模块 (robot/)

情怀麻将自动化测试工具的「机器人」子系统：把每台 MuMu 模拟器交给一个 AI 机器人，
由机器人按项目知识库里的规则自主决策出牌。

## 目录结构

```
robot/
├── __init__.py                 # 对外导出
├── paths.py                    # 项目路径 & advisor 加载
├── engine/
│   ├── state.py                # GameSnapshot / Decision 数据结构
│   ├── decision.py             # DecisionEngine：出牌决策（AI 内核）
│   └── strategy.py             # StrategyEngine：知识库策略加权
├── knowledge_base/
│   ├── __init__.py             # KnowledgeBase + ProjectConfig
│   └── projects/
│       ├── rongchang_mahjong.json   # 荣昌麻将（首版唯一落地）
│       └── README.md                # 其他项目占位
├── robot.py                    # Robot + RobotLoop（QThread 主循环 + 安全阀）
├── manager.py                  # RobotManager（多机器人 + 模拟器分配）
├── ui/
│   ├── robot_panel.py          # 第 5 列面板
│   └── robot_dialog.py         # 机器人编辑对话框
├── tests/
│   └── test_decision.py        # 12 项回归测试
└── README.md
```

## 快速开始

### 1. 跑测试

```bash
cd E:\Test_project\test
.\.python\python.exe robot\tests\test_decision.py
```

预期输出：

```
  [PASS] 路径与 advisor 加载通过
  [PASS] 基础出牌决策通过：推荐 条1, score=100.00
  [PASS] 胡牌检测通过
  [PASS] 七对胡检测通过
  ...
通过 12 / 失败 0 / 总数 12
```

### 2. 手动跑一局（dry-run）

```python
from robot.knowledge_base import KnowledgeBase
from robot.robot import Robot, RobotLoop, SimpleSnapshotProvider
from robot.engine.state import GameSnapshot, tiao, tong

kb = KnowledgeBase()
cfg = kb.get("rongchang_mahjong")

robot = Robot(name="测试机器人", project_config=cfg, emulator_indexes=[1])
loop = RobotLoop(robot=robot, dry_run=True)

# 手动喂牌（13 张手牌 + 刚摸）
hand13 = [tiao(1), tiao(2), tiao(3), tiao(4), tiao(5),
          tiao(6), tiao(7), tiao(8), tiao(9),
          tong(1), tong(2), tong(3), tong(4)]
loop.snapshot_provider.push(GameSnapshot(hand=hand13, drawn=tong(1)))

decision = loop.step()
print(decision.action, decision.reasoning, decision.recommended)
```

### 3. 在 UI 里启用机器人第 5 列

编辑 `config/app_config.json`：

```json
{
  "ui": {
    "show_robot_panel": true
  }
}
```

启动主程序后，主窗口的顶部水平 splitter 会出现第 5 列，点「新增」创建机器人。

## 核心概念

### Robot / RobotLoop

- **Robot** 描述一个玩家机器人：名称、绑定的知识库项目、分配的模拟器索引
- **RobotLoop** 是一个 `QThread`，每 800ms 一次「识别 → 决策 → 执行」循环
  - `decision_signal`：每做出一次决策发射（供 UI 订阅）
  - `alert_signal`：识别失败 / 连续错误时报警
  - `log_signal`：日志（供 UI 打印）

### KnowledgeBase

每个麻将项目一份 `config.json`，含 4 段：

| 段 | 说明 |
|---|---|
| `rules` | 映射到 `advisor.tiles.Rules`：花色、花牌、七对、总张数 |
| `strategy` | `forbidden_tiles` / `style` (balanced/conservative/aggressive) / `prefer_suits` / `score_table` |
| `ui_regions` | 手牌区、摸牌区、动作按钮等识别区域（比例坐标） |
| `behavior` | `dry_run` / `alert_on_failure` / `loop_interval_ms` |

### DecisionEngine

决策流程：

1. 拿到 14 张手牌 + 场上已见张
2. 检查是否已成胡牌 → 若成立，直接 `win`
3. 用 `advisor.tiles.rank_discards` 遍历所有可打牌，按向听数 / 有效进张排序
4. 应用知识库策略：
   - `forbidden_tiles` 中牌 -1000 分（禁用）
   - `style=conservative`：偏好已见多（安全）的牌
   - `style=aggressive`：偏听牌（shanten=0）与中段牌
   - `prefer_suits`：偏好指定花色（清一色思路）
5. 输出 Decision：`action=discard/win/pass/pong/gang/chi/idle`

### 安全阀

- `dry_run=True`（默认）：只写日志，不点击
- 连续 3 次识别失败 → 自动暂停，emit `alert_signal`
- 决策前会检查 `recommended` 是否在手牌里；不在则跳过

## 知识库项目接入

**新增一个项目** = 拷贝 `rongchang_mahjong.json` 改字段：

```json
{
  "id": "xuezhan_mahjong",
  "name": "血战麻将",
  "rules": { "active_suits": [1,2], "missing_suit": false, "flowers": false, "seven_pairs": true, "total_tiles": 72 },
  "strategy": { "forbidden_tiles": [], "style": "balanced" },
  "ui_regions": { /* ... */ },
  "behavior": { "dry_run": true, "alert_on_failure": true, "loop_interval_ms": 800 },
  "docs": ["E:\\Test_project\\knowledge base\\麻将\\血战麻将\\血战麻将玩法规则.md"]
}
```

## 与知识库的关系

- **结构化规则**存于 `robot/knowledge_base/projects/*.json`（机器人实际读取）
- **原始 Markdown 文档**保留在 `E:\Test_project\knowledge base\` 下（`docs` 字段引用），供人工查阅
- 知识库不是自动解析的：新增项目时，人先把规则翻译成 JSON，机器人才能跑

## 已知限制（首版）

1. **图像识别未接入**：当前 `RobotLoop` 通过 `snapshot_provider` 接收手工推入的快照；
   自动从截屏识别手牌的 Recognizer 尚未实现（预留 `recognizer` 参数位）
2. **动作按钮未接入**：`win/pass/pong/gang/chi` 决策发出后未真的点击按钮；
   需要 `template_manager` 提供对应模板
3. **多玩家状态**：其他家的手牌、剩余牌墙仅做简单记录，未做推断
4. **血战/幺鸡/川渝变体**：只有荣昌麻将的完整 config；其他项目仅占位

## 参考

- 主项目根：`E:\Test_project\test`
- 外部知识库：`E:\Test_project\knowledge base\`
- 麻将推理内核：`advisor/tiles.py`
- 项目交接文档：`HANDOVER.md`
