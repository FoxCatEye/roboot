# -*- coding: utf-8 -*-
import io, sys, re
from collections import Counter
SINCE = sys.argv[1]
lines = io.open("logs/app.log", encoding="utf-8", errors="ignore").read().split("\n")
sel = [l for l in lines if l.strip() and l[11:19] >= SINCE]
out = ["窗口 %s 起：%d 条日志" % (SINCE, len(sel))]
if sel:
    out.append("最新 %s" % sel[-1][11:19])
def norm(l):
    s = re.sub(r"^\S+ \S+ ", "", l)
    s = re.sub(r"\[机器人\d\]", "[机器人N]", s)
    s = re.sub(r"[\d,]+", "N", s)
    return s[:110]
skip = ("Poco dump 单次", "dump来源", "handle_phase未处理", "已点击【过】",
        "meldgroups", "吃牌诊断", "单击:", "双击:", "调查员已就绪",
        "已双击打出", "诊断/operate", "诊断/决策", "诊断/来源", "扣牌")
c = Counter(norm(l) for l in sel if "[INFO]" in l or "[WARN" in l or "[ERROR]" in l)
loops = [(k,v) for k,v in c.most_common(8) if v>=20 and not any(s in k for s in skip)]
out.append("死循环: %s" % ("!! " + str(loops) if loops else "无"))
for kw,lb in (("未识别","界面未识别"),("[ERROR]","ERROR"),
              ("未生效","双击未生效"),("关闭 GPS","GPS弹窗关闭"),
              ("未连接 adb","设备未连adb"),("停止重试","死循环保护")):
    n = sum(1 for l in sel if kw in l)
    if n: out.append("%s: %d" % (lb, n))
seq = [(l[11:19],) + tuple(re.search(r"\[(机器人\d)\].*已双击打出 (\d+)", l).groups())
       for l in sel if "已双击打出" in l]
dups = sum(1 for i in range(1,len(seq)) if seq[i][1:]==seq[i-1][1:])
out.append("出牌 %d 次 / 重复 %d 组 (%.1f%%)" % (
    len(seq), dups, (dups*100.0/len(seq)) if seq else 0))
print("\n".join(out))
