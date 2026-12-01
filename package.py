# -*- coding: utf-8 -*-
"""自动打包脚本：
1. 读取 VERSION，小版本自动 +1（也可用 --major/--minor 指定大/中版本迭代）
2. PyInstaller 打包 onefile 目录模式
3. 复制 config/app_config.json 到 _internal
4. 从上一版本 Release 目录复制数据文件（templates/scripts/tasks/config等）
5. 输出到 E:\\Test_project\\test\\Release\\自动化脚本{ver}\\

用法:
    python package.py            # 小版本 +1 (如 1.0.2 -> 1.0.3)
    python package.py --minor    # 中版本 +1 (如 1.0.3 -> 1.1.0)
    python package.py --major    # 大版本 +1 (如 1.1.x -> 2.0.0)
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent
RELEASE_DIR = Path(r"E:\Test_project\test\Release")
VERSION_FILE = ROOT / "VERSION"

DATA_DIRS = ["templates", "scripts", "tasks"]
CONFIG_FILES = ["config/app_config.json"]


def read_version():
    return VERSION_FILE.read_text(encoding="utf-8-sig").strip()


def bump_version(ver, part):
    """版本号迭代。规则：逢10进位
    - patch: 0.0.9 -> 0.0.10 -> 0.1.0
    - minor: 0.9.0 -> 0.10.0 -> 1.0.0
    - major: 直接 +1 并重置为零
    """
    a, b, c = (int(x) for x in ver.split("."))
    if part == "major":
        return f"{a + 1}.0.0"
    if part == "minor":
        if b == 9:
            return f"{a + 1}.0.0"
        return f"{a}.{b + 1}.0"
    # patch
    if c == 9:
        return f"{a}.{b + 1}.0"
    return f"{a}.{b}.{c + 1}"


def write_version(ver):
    VERSION_FILE.write_text(ver + "\n", encoding="utf-8")


def find_latest_release(cur_ver):
    """找到 Release 下版本号小于等于 cur_ver 的最新目录（即上一版本）"""
    def key_of(v):
        try:
            return tuple(int(x) for x in v.split("."))
        except ValueError:
            return (-1, -1, -1)

    if not RELEASE_DIR.exists():
        return None
    best = None
    best_key = (-1, -1, -1)
    cur_key = key_of(cur_ver)

    for d in RELEASE_DIR.iterdir():
        m = re.match(r"自动化脚本(\d+\.\d+\.\d+)$", d.name)
        if not m or not d.is_dir():
            continue
        k = key_of(m.group(1))
        if k > cur_key:
            continue  # 跳过比当前版本更新的目录
        if k > best_key:
            best_key = k
            best = d
    return best


def copy_prev_data(prev_dir, new_dir):
    """从上一版本复制数据文件到新版本 exe 同级目录（app_config.py 以 exe 所在目录为 base）"""
    copied = []
    for d in DATA_DIRS:
        src = prev_dir / d
        if not src.exists():
            src = prev_dir / "_internal" / d
        if src.exists():
            dst = new_dir / d
            shutil.copytree(src, dst, dirs_exist_ok=True)
            copied.append(d)
            if d == "templates":
                _rewrite_template_paths(new_dir / d)
    for cf in CONFIG_FILES:
        for src in [prev_dir / cf, prev_dir / "_internal" / cf]:
            if src.exists():
                dst = new_dir / cf
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                copied.append(cf)
                break
    return copied


def _rewrite_template_paths(templates_dir):
    """把 templates/_meta.json 中指向历史版本目录的 path 前缀重写为当前版本目录，
    避免跨版本打包后模板 path 失效（指向已被删除的旧版本目录）。"""
    meta_file = templates_dir / "_meta.json"
    if not meta_file.exists():
        return
    try:
        import json
        with open(meta_file, "r", encoding="utf-8-sig") as f:
            meta = json.load(f)
        base_real = str(templates_dir.parent.resolve()).lower()

        def fix(p):
            if not isinstance(p, str):
                return p
            p_low = p.lower()
            # 找旧版本目录形如 ...\Release\自动化脚本X.Y.Z\templates\...
            idx = p_low.find("release")
            if idx < 0:
                return p
            after = p[idx + len("release"):]
            segs = after.split("\\")
            # 去掉开头的 \ 与 自动化脚本{版本} 段
            segs = [s for s in segs if s]
            if segs and segs[0].startswith("自动化脚本"):
                merged = "\\".join([str(templates_dir.parent.resolve())] + segs[1:])
                return merged
            return p

        changed = 0
        for info in meta.values():
            old = info.get("path", "")
            new = fix(old)
            if new != old:
                info["path"] = new
                changed += 1
        if changed:
            with open(meta_file, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
            print(f"[package] 重写 {changed} 条模板 path 到当前版本目录")
    except Exception as e:
        print(f"[package] 重写模板 path 失败（不影响打包）: {e}")


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--major", action="store_true", help="大版本迭代")
    g.add_argument("--minor", action="store_true", help="中版本迭代")
    g.add_argument("--keep", action="store_true", help="保持当前版本不变（覆盖重建同版本目录，保留数据）")
    args = ap.parse_args()

    old_ver = read_version()
    if args.keep:
        new_ver = old_ver
        part = "keep"
    else:
        part = "major" if args.major else ("minor" if args.minor else "patch")
        new_ver = bump_version(old_ver, part)

    # 打包前强制预检：模块导入 + Qt类名静态检查 + 主窗口无头实例化
    print("[package] 执行预检...")
    pre = subprocess.run([sys.executable, str(ROOT / "preflight.py")], cwd=str(ROOT))
    if pre.returncode != 0:
        print("[package] 预检未通过，取消打包。请先修复上述问题。")
        sys.exit(1)

    print(f"[package] 版本: {old_ver} -> {new_ver}" + ("（保持不变，覆盖重建）" if args.keep else ""))
    if not args.keep:
        write_version(new_ver)

    out_dir = RELEASE_DIR / f"自动化脚本{new_ver}"

    # --keep：备份现有目录的数据文件（构建会清空目录），构建后恢复
    backup_dir = None
    if args.keep and out_dir.exists():
        backup_dir = RELEASE_DIR / f".backup_{out_dir.name}"
        shutil.rmtree(backup_dir, ignore_errors=True)
        backup_dir.mkdir(parents=True, exist_ok=True)
        for d in DATA_DIRS:
            src = out_dir / d
            if src.exists():
                shutil.copytree(src, backup_dir / d)
        for cf in CONFIG_FILES:
            for src in [out_dir / cf, out_dir / "_internal" / cf]:
                if src.exists():
                    dst = backup_dir / cf
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    break
        print(f"[package] 已备份现有数据到 {backup_dir.name}")

    dist_name = out_dir.name
    build_dir = ROOT / "build_release"
    if build_dir.exists():
        shutil.rmtree(build_dir, ignore_errors=True)
    build_dir.mkdir(parents=True, exist_ok=True)

    icon = ROOT / "assets" / "app_icon.png"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed",
        "--name", dist_name,
        "--distpath", str(out_dir.parent),
        "--workpath", str(build_dir / "work"),
        "--specpath", str(build_dir),
        "--add-data", f"{ROOT / 'config'};config",
        "--add-data", f"{ROOT / 'assets'};assets",
        "--add-data", f"{ROOT / 'scrcpy-server.jar'};.",
        "--collect-all", "av",
        # 注：OCR（rapidocr/onnxruntime）不打包——房间号已改用剪贴板方案获取，
        # room_ocr.py 仅保留为惰性导入的兜底代码，缺失依赖不影响运行。
    ]
    if icon.exists():
        cmd += ["--icon", str(icon)]
    cmd.append("main.py")

    print("[package] 执行打包...")
    ret = subprocess.run(cmd, cwd=str(ROOT))
    if ret.returncode != 0:
        print("[package] 打包失败! 版本号已回退。")
        write_version(old_ver)
        sys.exit(1)

    internal = out_dir / "_internal"
    internal.mkdir(parents=True, exist_ok=True)

    # 确保配置文件在 _internal
    for cf in CONFIG_FILES:
        src = ROOT / cf
        if src.exists():
            dst = internal / cf
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists():
                shutil.copy2(src, dst)

    copied = []
    if args.keep:
        # 覆盖重建：从备份恢复数据文件（templates/scripts/tasks/config）
        if backup_dir and backup_dir.exists():
            for d in DATA_DIRS:
                src = backup_dir / d
                if src.exists():
                    shutil.copytree(src, out_dir / d, dirs_exist_ok=True)
                    copied.append(d)
                    if d == "templates":
                        _rewrite_template_paths(out_dir / d)
            for cf in CONFIG_FILES:
                src = backup_dir / cf
                if src.exists():
                    dst = out_dir / cf
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    copied.append(cf)
            shutil.rmtree(backup_dir, ignore_errors=True)
            print(f"[package] 已从备份恢复数据: {', '.join(copied) if copied else '无'}")
    else:
        # 复制上版本数据到 exe 同级目录
        prev = find_latest_release(old_ver)
        if prev:
            copied = copy_prev_data(prev, out_dir)
            print(f"[package] 已从 {prev.name} 复制数据: {', '.join(copied) if copied else '无'}")
        else:
            print("[package] 未找到上一版本，跳过数据复制")

        # 本次额外：迁移运行环境（开发目录）的数据到新版本 exe 同级目录
        # （用户要求仅本次生效；下次打包前删除 RUNTIME_MIGRATE.flag 即可关闭）
        flag_file = ROOT / "RUNTIME_MIGRATE.flag"
        if flag_file.exists():
            migrated = []
            for d in DATA_DIRS:
                src = ROOT / d
                if src.exists() and any(src.iterdir()):
                    dst = out_dir / d
                    shutil.copytree(src, dst, dirs_exist_ok=True)
                    migrated.append(d)
            for cf in CONFIG_FILES:
                src = ROOT / cf
                if src.exists():
                    dst = out_dir / cf
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    migrated.append(cf)
            print(f"[package] 已迁移运行环境数据: {', '.join(migrated) if migrated else '无'}")
            flag_file.unlink()  # 一次性，用后即删

    # 更新 CHANGELOG（--keep 覆盖重建不更新）
    if not args.keep:
        changelog = ROOT / "CHANGELOG.md"
        entry_header = f"## [{new_ver}]"
        text = changelog.read_text(encoding="utf-8") if changelog.exists() else ""
        if entry_header not in text:
            date = sys.argv[-1] if False else __import__("datetime").date.today().isoformat()
            entry = f"\n{entry_header} - {date}\n\n- 版本发布与数据迁移（由 package.py 自动生成）\n"
            if copied:
                entry += f"- 自动迁移上一版本数据: {', '.join(copied)}\n"
            if text:
                lines = text.splitlines(keepends=True)
                insert_at = 0
                for i, line in enumerate(lines):
                    if line.startswith("## ["):
                        insert_at = i
                        break
                else:
                    insert_at = len(lines)
                lines.insert(insert_at, entry)
                changelog.write_text("".join(lines), encoding="utf-8")
            else:
                changelog.write_text(f"# 更新日志\n{entry}", encoding="utf-8")

    exe = out_dir / f"{dist_name}.exe"
    print(f"\n[package] 完成! 输出: {exe}")
    print(f"[package] 版本号: {new_ver}")

    # 复制 VERSION 文件到新版本目录（主窗口标题读取版本号用）
    try:
        if VERSION_FILE.exists():
            shutil.copy2(VERSION_FILE, out_dir / "VERSION")
    except Exception as e:
        print(f"[package] 复制 VERSION 失败（不影响打包）: {e}")

    # 复制 scrcpy-server.jar 到 exe 同级目录（scrcpy 快速截图用）
    try:
        jar = ROOT / "scrcpy-server.jar"
        if jar.exists():
            shutil.copy2(jar, out_dir / "scrcpy-server.jar")
            print("[package] 已复制 scrcpy-server.jar 到 exe 同级目录")
    except Exception as e:
        print(f"[package] 复制 scrcpy-server.jar 失败（不影响打包）: {e}")


if __name__ == "__main__":
    main()
