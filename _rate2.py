# -*- coding: utf-8 -*-
import io, re, sys
from collections import Counter
SINCE = sys.argv[1]
lines = io.open("logs/app.log", encoding="utf-8", errors="ignore").read().split("\n")
sel = [l for l in lines if l.strip() and l[11:19] >= SINCE]
seq = []
for l in sel:
    m = re.search(r"\[(机器人\d)\].*已双击打出 (\d+)", l)
    if m:
        seq.append((l[11:19], m.group(1), m.group(2)))
dups = sum(1 for i in range(1, len(seq))
           if seq[i][1] == seq[i-1][1] and seq[i][2] == seq[i-1][2])
w = io.open("_rate2.txt", "w", encoding="utf-8")
w.write("统计起点 %s（v1.5.66 于 19:24 启动）\n" % SINCE)
w.write("日志条数 %d\n" % len(sel))
w.write("出牌成功 %d 次\n" % len(seq))
w.write("连续重复 %d 组  重复率 %.1f%%\n" % (
    dups, (dups*100.0/len(seq)) if seq else 0))
w.write("各机器人: %s\n" % dict(Counter(s[1] for s in seq)))
if seq:
    w.write("时间跨度 %s ~ %s\n" % (seq[0][0], seq[-1][0]))
w.write("\n最近 10 次:\n")
for s in seq[-10:]:
    w.write("  %s %s -> %s\n" % s)
w.close()
print("ok")
