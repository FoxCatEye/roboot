# -*- coding: utf-8 -*-
"""打包后检查清单脚本（用户 12-03：防止打包坑重复出现）。

用法：./.python/python.exe check_package.py "dist/自动化测试工具"
退出码 0 = 全部通过；1 = 有缺失（打印哪项缺失）。

对应 PACKAGING.md 里的 4 个坑：
  1. advisor sidecar（No module named 'tiles'）
  2. exe 同级 VERSION（标题版本号）
  3. exe 同级 config/app_config.json（ADB 路径）
  4. 知识库 6 个项目 JSON
"""
import io
import json
import os
import sys

REQUIRED_PROJECTS = ["pdk_paodekuai", "qijiang_mahjong", "rongchang_mahjong",
                     "rongchang_yaojibian", "xuezhan_mahjong", "yaodiren"]


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "dist/自动化测试工具"
    if not os.path.isdir(root):
        print("[FAIL] 目录不存在：%s" % root)
        return 1

    def check(label, path):
        ok = os.path.exists(path)
        print("  [%s] %s  %s" % ("OK " if ok else "缺失", label,
                                 os.path.relpath(path, root)))
        return ok

    checks = [
        # 坑1：advisor sidecar
        ("advisor sidecar (tiles.py)",
         os.path.join(root, "advisor", "tiles.py")),
        # 坑2：exe 同级 VERSION
        ("exe 同级 VERSION",
         os.path.join(root, "VERSION")),
        # 坑3：用户配置
        ("config/app_config.json",
         os.path.join(root, "config", "app_config.json")),
        ("exe 主程序",
         os.path.join(root, "自动化测试工具.exe")),
    ]
    results = [check(lb, p) for lb, p in checks]

    # 坑4：知识库 JSON（在 _internal 下，也可能在 exe 同级）
    kb_base = os.path.join(root, "_internal", "robot", "knowledge_base",
                           "projects")
    if not os.path.isdir(kb_base):
        kb_base = os.path.join(root, "robot", "knowledge_base", "projects")
    for pid in REQUIRED_PROJECTS:
        results.append(check("知识库 %s.json" % pid,
                             os.path.join(kb_base, "%s.json" % pid)))

    # 模板目录
    tpl = os.path.join(root, "_internal", "robot", "templates", "mahjong")
    if not os.path.isdir(tpl):
        tpl = os.path.join(root, "robot", "templates", "mahjong")
    results.append(check("牌张模板 mahjong/", tpl))

    # VERSION 内容与 VERSION 文件一致性（可选提示）
    vp = os.path.join(root, "VERSION")
    try:
        v = io.open(vp, encoding="utf-8").read().strip()
        if v:
            print("  [信息] 版本号: v%s" % v)
    except Exception:
        pass

    failed = results.count(False)
    print("=" * 46)
    if failed:
        print("检查未通过：%d 项缺失（见上表）" % failed)
        return 1
    print("全部通过（%d 项）" % len(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
