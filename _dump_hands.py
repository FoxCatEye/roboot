# -*- coding: utf-8 -*-
"""连接每个 Poco 端口，dump 手牌，找机器人1（含和牌13+板凳22）。"""
import sys, io
sys.path.insert(0, '.')
from robot.poco_client import PocoClient
from robot.stats import ydr_cards as C

def iter_nodes(n):
    out = []
    if not isinstance(n, dict):
        return out
    out.append(n)
    for ch in n.get("children") or []:
        if isinstance(ch, dict):
            out.extend(iter_nodes(ch))
    return out

def tex_to_name(tex):
    for tid, (n, x, v, red) in C.CARDS.items():
        if str(x) == tex:
            return "%s(%d)" % (n, C.card_value(tid))
    return tex

for port in (5001, 5002, 5003):
    try:
        c = PocoClient(host="127.0.0.1", port=port, timeout=3)
        ok, err = c.connect()
        if not ok:
            print("PORT %d: connect fail" % port)
            continue
        root = c.get_root()
        if not root:
            print("PORT %d: root empty" % port)
            c.close()
            continue
        nodes = iter_nodes(root)
        # 找手牌区（底部 card，pos[1] > 0.75）
        cards = []
        for n in nodes:
            node_name = str(n.get("name") or "")
            pl = n.get("payload") or {}
            tex = str(pl.get("texture") or "")
            pos = pl.get("pos") or [0, 0]
            if node_name == "card" and tex and pos[1] > 0.75:
                cards.append((tex, pos[0], pos[1]))
        # 按 x 排序
        cards.sort(key=lambda c: c[1])
        print("=== PORT %d: 手牌 %d 张 ===" % (port, len(cards)))
        for tex, px, py in cards:
            print("  %s" % tex_to_name(tex))
        c.close()
    except Exception as e:
        print("PORT %d: EXC %s" % (port, e))
