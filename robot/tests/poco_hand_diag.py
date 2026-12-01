# -*- coding: utf-8 -*-
"""Poco 手牌识别诊断。

在 Poco 模式下"手牌 0 张"时运行本脚本，输出 Poco 控件树里
Hand 相关节点与牌码识别结果，定位 extract_hand_nodes 失败原因。

运行：python robot/tests/poco_hand_diag.py [serial]
  无 serial 时自动 adb devices 取第一个。
"""
import os
import sys
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.poco_client import (  # noqa: E402
    PocoClient, extract_hand_nodes, _code_from_text,
    _find_first, _has_hand_descendant,
)


def _adb_path():
    try:
        import robot.emulator_manager as em
        adb = getattr(em, "_ADB_PATH", None) or "adb"
        return adb
    except Exception:
        return "adb"


def main():
    adb = _adb_path()
    serial = sys.argv[1] if len(sys.argv) > 1 else None
    if not serial:
        try:
            r = subprocess.run([adb, "devices"], capture_output=True, text=True,
                               timeout=10)
            lines = [l.strip() for l in r.stdout.splitlines()
                     if "\tdevice" in l or "device\t" in l]
            serial = None
            for l in lines:
                parts = l.split("\t")
                if len(parts) >= 2 and parts[1] == "device":
                    serial = parts[0]
                    break
            if not serial:
                print("未找到已连接设备，请手动传 serial 参数")
                return
            print("使用设备：%s" % serial)
        except Exception as e:
            print("adb devices 失败：%s" % e)
            return

    r = subprocess.run([adb, "-s", serial, "forward", "tcp:5001", "tcp:5001"],
                       capture_output=True, timeout=10)
    print("adb forward rc=%s" % r.returncode)

    pc = PocoClient()
    ok, root = pc.connect()
    print("Poco connect ok=%s" % ok)
    if not ok:
        print("连接失败：%s" % root)
        return

    hands = extract_hand_nodes(root)
    print("\n=== extract_hand_nodes: %d ===" % len(hands))
    for h in hands:
        p = h.get("payload") or {}
        texts = [str(h.get("name") or ""), str(p.get("texture") or "")]
        for ch in h.get("children") or []:
            if isinstance(ch, dict):
                texts.append(str(ch.get("name") or ""))
                texts.append(str((ch.get("payload") or {}).get("texture") or ""))
        code = None
        for tx in texts:
            code = _code_from_text(tx)
            if code:
                break
        print("  name=%-14s code=%-6s texts=%s"
              % (h.get("name"), code, [t for t in texts if t][:4]))

    print("\n=== 所有含 'hand' 的节点（含层级） ===")
    def walk(n, depth=0):
        if not isinstance(n, dict):
            return
        nm = str(n.get("name") or "")
        p = n.get("payload") or {}
        tex = str(p.get("texture") or "")
        if "hand" in nm.lower() or "hand" in tex.lower():
            kids = n.get("children") or []
            leaf = not any((c.get("name") or "").lower() == "hand"
                           for c in kids if isinstance(c, dict))
            print("  %s%-16s children=%d leaf_hand=%s"
                  % ("  " * depth, nm, len(kids), leaf))
        for ch in n.get("children") or []:
            walk(ch, depth + 1)
    walk(root)

    print("\n=== _find_first(Game) ===")
    g = _find_first(root, "Game")
    print("Game found=%s" % (g is not None))
    pc.close()
    print("\n完成")


if __name__ == "__main__":
    main()
