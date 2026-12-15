# -*- coding: utf-8 -*-
import io, sys, re
from collections import Counter
SINCE = sys.argv[1] if len(sys.argv) > 1 else "2000-01-01 00:00:00"
lines = io.open("logs/app.log", encoding="utf-8", errors="ignore").read().split("\n")
# 用完整时间戳比较（支持跨天）
sel = [l for l in lines if l.strip() and l[:19] >= SINCE]
out = ["窗口 %s 起：%d 条" % (SINCE, len(sel))]
if sel: out.append("最新 %s" % sel[-1][:19])
kou = [l for l in sel if "【扣牌】" in l and "已点击【确定】" in l]
out.append("扣牌完成 %d 次" % len(kou))
seq = [re.search(r"\[(机器人\d)\].*已双击打出 (\d+)", l) for l in sel if "已双击打出" in l]
seq = [m.groups() for m in seq if m]
dups = sum(1 for i in range(1,len(seq)) if seq[i]==seq[i-1])
out.append("出牌 %d 次 / 重复 %d (%.1f%%)" % (
    len(seq), dups, (dups*100.0/len(seq)) if seq else 0))
if seq: out.append("分布 %s" % dict(Counter(s[0] for s in seq)))
for kw,lb in (("未生效","双击未生效"),("关闭 GPS","GPS关闭"),
              ("停止扣牌改点过","扣牌循环保护"),("[ERROR]","ERROR")):
    n = sum(1 for l in sel if kw in l)
    if n: out.append("%s: %d" % (lb, n))
print("\n".join(out))
