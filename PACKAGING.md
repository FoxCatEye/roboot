# 打包与发布手册

> 目的：记录打包的**完整步骤**与**踩过的坑**，防止重复踩。
> 最近一次验证：1.5.0（2026-12-03，PyInstaller 6.22.2）

## 〇、正式打包约定（用户 12-03 纠正，必须遵守）

**输出位置**：`E:\Test_project\new-robot\Release\{版本号}\`
（上一版 1.3.0 在 `Release\1.3.0\`；**不是** `dist\`，
 也不等于老项目 test 的 `package.py` 约定 —— 那是另一个项目的）

**目录结构**（对照 1.3.0 实测）：

```
Release/{版本号}\
  ├─ 自动化测试工具.exe + _internal\    （PyInstaller onedir）
  ├─ advisor\                          （sidecar，运行时 sys.path 注入）
  ├─ robot\knowledge_base\projects\   （知识库 JSON，exe 同级）
  ├─ templates\                        （识别模板，exe 同级优先于 _internal）
  ├─ config\app_config.json            （用户配置，exe 同级）
  ├─ assets\                           （图标）
  ├─ scrcpy-server.jar                  （投屏组件）
  ├─ VERSION                            （主窗口标题读它）
  ├─ README.txt                         （目录说明，含版本号）
  └─ CHANGELOG.md
```

**打包步骤**：

```
cd E:\Test_project\new-robot
# 1) 确认 VERSION 内容 = 目标版本号
./.python/python.exe -m PyInstaller 打包.spec --noconfirm \
    --distpath "E:/Test_project/new-robot/Release"
# 2) 目录改名：Release/自动化测试工具 -> Release/{版本号}
# 3) 补 sidecar 与用户数据（spec 不含）：
#      advisor/（去掉 __pycache__）
#      robot/knowledge_base/projects/*.json -> Release/{版本}/robot/knowledge_base/projects/
#      templates/（exe 同级用户可改的那份）
#      config/app_config.json、assets/、scrcpy-server.jar
#      VERSION 复制到 exe 同级
#      README.txt（改版本号）、CHANGELOG.md
# 4) 运行检查脚本：
./.python/python.exe check_package.py "Release/{版本号}"
# 5) 启动 exe 验证：标题带版本号、机器人能启动
```

> 历史教训（2026-12-03）：打到了 `dist\`，且漏了 advisor/ 导致
> 点启动报 `No module named 'tiles'`。已清理 dist\。


## 二、⚠️ 已踩过的坑（每次打包后必须逐项检查）

### 坑 1：`No module named 'tiles'` —— 点机器人区【启动】无反应

**现象**：打包版 UI 正常、机器人恢复正常，但点启动报
`启动 机器人x 失败：No module named 'tiles'`。

**根因**：`advisor/tiles.py` 是运行时由 `robot/paths.py::
ensure_advisor_on_path()` 动态挂 `sys.path` 后再
`import tiles` 的，PyInstaller **静态分析抓不到**。

**修复**：advisor/ 必须作为 **sidecar 目录**复制到 exe 同级
（`robot/paths.py::advisor_dir()` 用 `app_dir()` 定位，
 frozen 时 = exe 所在目录）：

```
cp -r advisor  "dist/自动化测试工具/advisor"
rm -rf "dist/自动化测试工具/advisor/__pycache__"
```

**检查命令**（打包后必跑）：

```
ls "dist/自动化测试工具/advisor/tiles.py"
```

> 注：spec 里的 `hiddenimports += ["tiles"]` 并不能解决，
> 因为该模块不在 PyInstaller 的搜索路径里；sidecar 是唯一正解。

### 坑 2：窗口标题不显示版本号

**现象**：标题只显示「自动化测试工具」，没有 `v1.5.0`。

**根因**：`ui/main_window.py::_build_app_title()` 读取
**exe 同级**的 `VERSION` 文件；spec 的 datas 若写成
`("VERSION", "VERSION")` 会生成嵌套目录
`_internal/VERSION/VERSION`，而不是 exe 同级的 VERSION。

**修复**（两步）：
```
① spec 里写 ("VERSION", ".")        → 落到 _internal/VERSION
② 打包后复制到 exe 同级：
   cp "dist/自动化测试工具/_internal/VERSION" "dist/自动化测试工具/VERSION"
```

**检查命令**（打包后必跑）：

```
cat "dist/自动化测试工具/VERSION"        # 应输出版本号
```

### 坑 3：启动报 `Failed to refresh emulator instances` / 真机列不出来

**现象**：打包版启动即报 ERROR，ADB 无法工作。

**根因**：`config/app_config.json`（含 `mumu.adb_path`）
在 exe 同级的 `config/` 目录，**不随包分发**（用户配置不进包是
有意的——`app_config.py::_get_app_dir()` frozen 时指向 exe 目录）。

**修复**：从开发目录复制用户配置：

```
mkdir -p "dist/自动化测试工具/config"
cp config/app_config.json "dist/自动化测试工具/config/app_config.json"
```

**检查命令**（打包后必跑）：

```
ls "dist/自动化测试工具/config/app_config.json"
```

### 坑 4：知识库 JSON 漏带

**现象**：项目规则加载失败（如麻将按项目拆分的规则全空）。

**修复**：spec datas 已含 `robot/knowledge_base/projects`，
打包后抽查：

```
ls "dist/自动化测试工具/_internal/robot/knowledge_base/projects/"
# 应有 6 个 json：pdk_paodekuai / qijiang_mahjong / rongchang_mahjong /
#              rongchang_yaojibian / xuezhan_mahjong / yaodiren
```

## 三、打包后检查清单（一键复制）

```
# 在项目根目录执行
D=Release/{版本号}
test -f "$D/VERSION"                              && echo "1 VERSION OK"    || echo "1 VERSION 缺失"
test -f "$D/config/app_config.json"               && echo "2 config OK"     || echo "2 config 缺失"
test -f "$D/advisor/tiles.py"                     && echo "3 advisor OK"    || echo "3 advisor 缺失"
test -f "$D/_internal/robot/knowledge_base/projects/yaodiren.json" && echo "4 知识库 OK" || echo "4 知识库 缺失"
test -d "$D/_internal/robot/templates/mahjong"    && echo "5 模板 OK"       || echo "5 模板 缺失"
test -f "$D/自动化测试工具.exe"                    && echo "6 exe OK"        || echo "6 exe 缺失"
```

6 项全 OK 再发布。

## 四、发布流程（建议）

1. 确认 `VERSION` 内容 = 目标版本号（标题会显示它）
2. 跑全量回归：`for f in robot/tests/test_*.py; do ./.python/python.exe $f; done`
3. `PyInstaller 打包.spec --noconfirm`
4. 执行上方「检查清单」，补齐 sidecar（advisor / config / VERSION）
5. 启动 exe，确认标题带版本号、机器人能启动、日志无 ERROR
6. 提交 spec 与文档变更，push

## 五、其他已知事项

- `advisor/` 里 runs/ shots/ 是运行产物，sidecar 时可留可删
- 升级版本时只需改根目录 `VERSION` 文件（标题自动跟随）
- 若将来把 advisor 改成正常包（去掉 sys.path 注入），坑 1 自动消失
