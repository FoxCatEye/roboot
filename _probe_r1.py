# -*- coding: utf-8 -*-
"""实际 dump 机器人1 (端口5001) 控件树，实测请出牌检测链路。"""
import sys, io, json
sys.path.insert(0, '.')
from robot.poco_client import PocoClient
from robot.poco_game_provider import PocoGameProvider

report = []
c = PocoClient(host="127.0.0.1", port=5001, timeout=3)
ok, err = c.connect()
report.append("connect(5001)=%s %s" % (ok, err))
if not ok:
    io.open("_r1_probe.txt", "w", encoding="utf-8").write("\n".join(report))
    print("fail")
    sys.exit(0)
root = c.get_root()

def iter_nodes(n):
    out = []
    if not isinstance(n, dict): return out
    out.append(n)
    for ch in n.get("children") or []:
        if isinstance(ch, dict): out.extend(iter_nodes(ch))
    return out

nodes = iter_nodes(root)
report.append("总节点=%d" % len(nodes))

# 1. 找所有含"请出牌"文字的节点（全树）
tip_nodes = []
for n in nodes:
    nm = str(n.get("name") or "")
    pl = n.get("payload") or {}
    tex = str(pl.get("texture") or "")
    txt = str(pl.get("text") or "")
    if "请出牌" in nm or "请出牌" in tex or "请出牌" in txt:
        tip_nodes.append(n)
report.append("含'请出牌'文字节点=%d" % len(tip_nodes))
for t in tip_nodes[:6]:
    pl = t.get("payload") or {}
    report.append("  name=%r tex=%r text=%r pos=%r visible=%r" % (
        t.get("name"), pl.get("texture"), pl.get("text"), pl.get("pos"), pl.get("visible")))

# 2. 找 Tips 节点
tips_nodes = [n for n in nodes if str(n.get("name") or "") == "Tips"]
report.append("Tips 节点=%d" % len(tips_nodes))
for t in tips_nodes[:3]:
    sub = iter_nodes(t)
    report.append("  Tips 子树 %d 节点:" % len(sub))
    for s in sub[:10]:
        pl = s.get("payload") or {}
        report.append("    name=%r tex=%r text=%r pos=%r" % (
            s.get("name"), pl.get("texture"), pl.get("text"), pl.get("pos")))

# 3. 实测 is_turn_prompt 全链路（注入屏幕尺寸）
pg = PocoGameProvider(host="127.0.0.1", port=5001, timeout=3)
pg.poco = c
pg._connected = True
pg._screen_w, pg._screen_h = 2340, 1080
report.append("--- 实测链路（screen 2340x1080）---")
report.append("PATHS['turn_tip']=%s" % pg.PATHS["turn_tip"])
tp = pg._find_by_path(root, pg.PATHS["turn_tip"])
report.append("turn_tip 主路径匹配=%d" % len(tp))
alt = pg._find_by_path(root, pg.PATHS["turn_tip_alt"])
report.append("turn_tip_alt 匹配=%d" % len(alt))
report.append("_texts_contain(主)=%r" % (pg._texts_contain(tp, "请出牌") if tp else None))
report.append("is_turn_prompt=%r" % pg.is_turn_prompt(root))
report.append("button_center('请出牌')=%r" % (pg._button_center_by_keywords(root, ["请出牌"]),))

# 4. is_settle_screen 检查（可能被误判）
report.append("is_settle_screen=%r detect_screen=%r" % (
    pg.is_settle_screen(root), pg.detect_screen_root(root)))

io.open("_r1_probe.txt", "w", encoding="utf-8").write("\n".join(report))
print("done lines=%d" % len(report))
