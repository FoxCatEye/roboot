# -*- coding: utf-8 -*-
"""打包脚本（new-robot 专用）

与旧 package.py 的区别：
  1. 输出到 E:\\Test_project\\new-robot\\Release\\<version>\\
  2. 版本号固定为参数指定（默认 1.1.0），不自动 +1
  3. **资源放在 exe 同级目录**（不是 _internal）：templates / config / assets / scrcpy-server.jar
     代码里已做 frozen 路径适配，优先读 exe 同级，找不到再回退 _internal

**固定规则（务必遵守）**：
    Release 目录只保留**最新 3 个版本**，更旧的版本打包后自动删除。
    常量 MAX_KEEP_VERSIONS = 3；清理函数 prune_old_releases()。
    如需临时多留，改这个常量即可，不要改成无限保留。

用法：
    python package_release.py              # 打包默认版本（见 DEFAULT_VERSION）
    python package_release.py --version 1.1.1
    python package_release.py --no-clean   # 保留已有输出目录（增量覆盖）
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent
RELEASE_ROOT = ROOT / "Release"
VERSION_FILE = ROOT / "VERSION"
DEFAULT_VERSION = "1.1.0"
# **固定规则**：Release 目录只保留最新 3 个版本，更旧的自动删除
MAX_KEEP_VERSIONS = 3

# 要放到 exe 同级的资源目录（相对 ROOT）
SIDECAR_DIRS = [
    ("robot/templates", "templates"),      # 牌张 + 其他模版（12M，机器人核心依赖）
    ("robot/knowledge_base/projects", "robot/knowledge_base/projects"),  # 知识库项目配置
    ("config", "config"),                   # 配置文件
    ("assets", "assets"),                   # 图标等
    # **advisor/**（用户 11-18）：`import tiles` 是运行时注入 sys.path 后
    # 才导入的，PyInstaller 静态分析看不到 → 必须作为 sidecar 一起发布，
    # 否则启动机器人会报 `No module named 'tiles'`（打包版实测）。
    ("advisor", "advisor"),
]
SIDECAR_FILES = [
    ("scrcpy-server.jar", "scrcpy-server.jar"),
    ("VERSION", "VERSION"),                 # 窗口标题要读它
    ("CHANGELOG.md", "CHANGELOG.md"),       # 供用户查看更新记录
]


def read_version() -> str:
    try:
        return VERSION_FILE.read_text(encoding="utf-8-sig").strip()
    except Exception:
        return ""


def write_version(ver: str) -> None:
    VERSION_FILE.write_text(ver + "\n", encoding="utf-8")


def _version_key(name: str):
    """把版本目录名解析成可比较的元组，非法名返回 None。"""
    try:
        return tuple(int(x) for x in name.split("."))
    except (ValueError, AttributeError):
        return None


def prune_old_releases(keep: int = MAX_KEEP_VERSIONS, exclude: str = "") -> list:
    """只保留最新 keep 个版本目录，返回被删除的版本名列表。

    规则（固定）：打包完成后 Release 下最多留 %d 个版本，
    按版本号从大到小排序，超出的旧版本直接删除。
    
    Args:
        keep: 保留数量，默认 3
        exclude: 本次刚打包的版本名，永远保留
    """
    if not RELEASE_ROOT.is_dir():
        return []
    entries = []
    for d in RELEASE_ROOT.iterdir():
        if not d.is_dir() or d.name.startswith("."):
            continue
        k = _version_key(d.name)
        if k is None:
            continue      # 不是版本目录（如 .backup_xxx），跳过
        entries.append((k, d))
    entries.sort(key=lambda x: x[0], reverse=True)   # 版本号从大到小

    removed = []
    for i, (k, d) in enumerate(entries):
        if d.name == exclude:
            continue      # 刚打的版本不动
        if i < keep:
            continue      # 最新 keep 个保留
        print(f"[package] 清理旧版本: {d.name}")
        shutil.rmtree(d, ignore_errors=True)
        removed.append(d.name)
    return removed


def copy_sidecar(out_dir: Path) -> list:
    """把资源复制到 exe 同级目录。"""
    copied = []
    for rel_src, rel_dst in SIDECAR_DIRS:
        src = ROOT / rel_src
        if not src.exists():
            print(f"[package] 跳过（不存在）: {rel_src}")
            continue
        dst = out_dir / rel_dst
        if dst.exists():
            shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        copied.append(rel_src)
        print(f"[package] 复制 {rel_src} -> {rel_dst}")
    for rel_src, rel_dst in SIDECAR_FILES:
        src = ROOT / rel_src
        if not src.exists():
            print(f"[package] 跳过（不存在）: {rel_src}")
            continue
        shutil.copy2(src, out_dir / rel_dst)
        copied.append(rel_src)
        print(f"[package] 复制 {rel_src} -> {rel_dst}")
    return copied


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=DEFAULT_VERSION, help="目标版本号")
    ap.add_argument("--no-clean", action="store_true", help="保留已有输出目录")
    args = ap.parse_args()

    new_ver = args.version.strip()
    old_ver = read_version()

    # 1) 写版本号（窗口标题、关于框读它）
    write_version(new_ver)
    print(f"[package] 版本号 {old_ver} -> {new_ver}")

    # 2) 输出目录
    RELEASE_ROOT.mkdir(parents=True, exist_ok=True)
    out_dir = RELEASE_ROOT / new_ver
    if out_dir.exists() and not args.no_clean:
        print(f"[package] 清理旧输出: {out_dir}")
        shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 3) PyInstaller 打包
    build_dir = ROOT / "build_release"
    if build_dir.exists():
        shutil.rmtree(build_dir, ignore_errors=True)
    build_dir.mkdir(parents=True, exist_ok=True)

    dist_name = "自动化测试工具"
    icon = ROOT / "assets" / "app_icon.png"

    # PyInstaller 会自动建 <distpath>/<name>/ 子目录，
    # 这里 distpath 指到临时目录，打包完再把内容拍平到 out_dir，
    # 保证 exe 与 templates/config 等资源在同一层。
    raw_dist = build_dir / "dist"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed",
        "--name", dist_name,
        "--distpath", str(raw_dist),
        "--workpath", str(build_dir / "work"),
        "--specpath", str(build_dir),
        # 只把"代码必需"的小体积资源打进 _internal；
        # 模版/配置等大件放到 exe 同级（见 copy_sidecar）
        "--add-data", f"{ROOT / 'assets'};assets",
        "--collect-all", "av",
        # 注：OCR 不打包——房间号改用剪贴板方案，room_ocr.py 仅保留惰性导入兜底
    ]
    if icon.exists():
        cmd += ["--icon", str(icon)]
    cmd.append("main.py")

    print("[package] 开始打包（可能需要几分钟）...")
    ret = subprocess.run(cmd, cwd=str(ROOT))
    if ret.returncode != 0:
        print("[package] 打包失败！版本号已回退。")
        write_version(old_ver)
        return 1

    # 把 PyInstaller 产出的 <raw_dist>/<dist_name>/ 内容拍平到 out_dir，
    # 使 exe 与 _internal、templates、config 处于同一目录层级
    produced = raw_dist / dist_name
    if produced.is_dir():
        for entry in produced.iterdir():
            target = out_dir / entry.name
            if target.exists():
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                else:
                    target.unlink()
            shutil.move(str(entry), str(target))
        shutil.rmtree(produced, ignore_errors=True)
    exe = out_dir / f"{dist_name}.exe"
    print(f"[package] 打包完成: {exe}")

    # 4) 资源放到 exe 同级
    print("[package] 复制资源到 exe 同级目录...")
    copied = copy_sidecar(out_dir)

    # 5) 写一个说明文件，方便用户知道哪些能改
    readme = out_dir / "README.txt"
    readme.write_text(
        "自动化测试工具 %s\n"
        "\n"
        "目录说明（全部在 exe 同级，可直接修改）：\n"
        "  templates/            识别模版（牌张 / 操作按钮 / 区域配置）\n"
        "  config/               应用配置（app_config.json、机器人列表）\n"
        "  assets/               图标等静态资源\n"
        "  scrcpy-server.jar     投屏组件\n"
        "  logs/                 运行日志（首次运行自动创建）\n"
        "  screenshots/          截图缓存（首次运行自动创建）\n"
        "\n"
        "升级版本时，把旧的 templates/ 和 config/ 复制到新版本目录即可保留配置。\n"
        % new_ver,
        encoding="utf-8-sig",
    )

    # 6) 只保留最新 3 个版本（固定规则）
    pruned = prune_old_releases(keep=MAX_KEEP_VERSIONS, exclude=new_ver)

    # 7) 汇总
    print("\n" + "=" * 56)
    print(f"[package] 完成！版本 {new_ver}")
    print(f"[package] 输出目录: {out_dir}")
    print(f"[package] 可执行文件: {exe.name}")
    print(f"[package] exe 同级资源: {', '.join(copied)}")
    if pruned:
        print(f"[package] 已清理旧版本: {', '.join(pruned)}")
    print(f"[package] 当前保留版本（最多 {MAX_KEEP_VERSIONS} 个）:")
    try:
        keep_dirs = sorted(
            [d.name for d in RELEASE_ROOT.iterdir()
             if d.is_dir() and _version_key(d.name) is not None],
            key=_version_key, reverse=True)
        for name in keep_dirs:
            print(f"           - {name}")
    except Exception:
        pass
    print("=" * 56)
    return 0


if __name__ == "__main__":
    sys.exit(main())
