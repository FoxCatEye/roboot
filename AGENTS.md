# AGENTS.md — 本项目的协作约定（AI 助手必读）

> 本文件记录用户明确要求的固定流程。每次改动/发布都必须遵守，**不要让用户重复提醒**。

## 1. 版本迭代规则

- **每次代码改动都要升版本号 + 写 CHANGELOG**（用户明确要求，不允许漏）。
- 无特别说明一律**小版本/patch 迭代**（如 1.5.21 → 1.5.22）。大版本需用户明确同意。
- CHANGELOG 写在 `CHANGELOG.md` 顶部，含：现象、根因、规则、修复、验证、版本号变化。
- `VERSION` 文件同步更新。

## 2. 每次改动后的固定收尾流程（顺序不能省）

1. 改代码
2. 跑全量测试：`robot/tests/` 下 22 个测试文件全体通过
3. 升 `VERSION` + 写 `CHANGELOG.md`
4. `git add -A` + commit（详细中文说明）+ `git push origin main`
5. 清理临时脚本（`_*.py` 不要提交）
6. **确认工作区干净**（`git status` 无改动）

## 3. 启动应用的必做流程（用户反复强调，必须自动执行）

每次发布新版本后，**必须**：

```
① 先关掉旧进程
   powershell -Command "Get-Process | Where-Object { $_.ProcessName -like '*python*' } | Stop-Process -Force"
② 等 2 秒确认无残留
③ 启动新版本
   powershell -Command "Start-Process -FilePath '.python\pythonw.exe' -ArgumentList 'main.py' -WorkingDirectory 'E:\Test_project\new-robot'"
④ 确认进程存活 + 窗口标题版本号正确
```

**不要等用户提醒。** 这是每次发布的最后一步。

## 4. 打包约定（仅发布正式版时）

- 输出到 `E:\Test_project\new-robot\Release\{版本号}\`
- 跑 `check_package.py`（11 项断言必须全过）
- 补齐 sidecar：advisor/、robot/knowledge_base/projects、templates/、config/app_config.json、assets/、scrcpy-server.jar、VERSION、CHANGELOG.md、README.txt
- 启动验证窗口标题含版本号
- **开发版调试期间不打包**（用户说"开发版"时只改源码+启动）

## 5. 沟通规则

- 用户表达需求后，**先复述理解 → 确认 → 再动手改**（用户明确要求）。
- 定位 bug 必须有证据（日志/实机 dump/复现脚本），不要猜。
- 手算牌型/坨卯容易出错，**必须用代码实际调用**（`pick_discard` / `_chi_ok_ex` / `analyze`）验证，不要手算下结论。
- 用户已提供的信息（截图、日志、规则）**不要重复索要**，先自己去代码/日志/实机里找。

## 6. 项目关键路径

- 项目根目录：`E:\Test_project\new-robot`（这是当前项目，不要和 `E:\Test_project\test` 等旧目录混淆）
- 启动入口：`.python\pythonw.exe main.py`
- 幺地人策略：`robot/stats/ydr_strategy.py`（吃/碰/出牌决策）、`robot/stats/ydr_analyzer.py`（坨卯拆解）、`robot/stats/ydr_cards.py`（牌定义，牌 id 1~21）
- 幺地人流程：`robot/projects/yaodiren.py`
- 调度/身份/问询顺序：`robot/manager.py`
- 主循环：`robot/robot_main.py`
- 日志：`logs/app.log`
