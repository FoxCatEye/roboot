# -*- coding: utf-8 -*-
"""实时监控（用户 12-16）：常驻 tail 日志，实时检测死循环/停滞/异常。

输出（每次有新告警才写，供随时查看）：
  _rt_alert.txt   —— 告警流水（时间 + 类型 + 明细）
  _rt_status.txt  —— 当前状态快照（每分钟刷新）
"""
import io, os, re, sys, time
from collections import Counter, deque

LOG = "logs/app.log"
ALERT = "_rt_alert.txt"
STATUS = "_rt_status.txt"

# 正常噪声（不算告警）
NOISE = ("Poco dump 单次", "dump来源", "handle_phase未处理", "已点击【过】",
         "meldgroups", "吃牌诊断", "单击:", "双击:", "调查员已就绪",
         "已双击打出", "诊断/", "扣牌", "等待其他玩家出牌", "step 开始",
         "暂未轮到我出牌", "识别到", "前置阶段", "报听检查",
         "问询顺序已设置", "Screenshot (scrcpy)", "阶段检查",
         "回合", "等待结算方", "已准备，等待", "麻将 决策", "决策/discard")

def norm(l):
    s = re.sub(r"^\S+ \S+ ", "", l)
    s = re.sub(r"\[机器人\d\]", "[机器人N]", s)
    s = re.sub(r"[\d,\.]+", "N", s)
    return s[:110]

def ts(l):
    return l[:19]

def alert(kind, detail):
    with io.open(ALERT, "a", encoding="utf-8") as f:
        f.write("%s  [%s] %s\n" % (time.strftime("%H:%M:%S"), kind, detail))

def write_status(lines):
    tmp = STATUS + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    try:
        os.replace(tmp, STATUS)
    except Exception:
        pass

# 等日志文件出现
while not os.path.exists(LOG):
    time.sleep(2)

f = io.open(LOG, encoding="utf-8", errors="ignore")
f.seek(0, os.SEEK_END)

win = deque(maxlen=4000)          # 滑动窗口（近若干行）
cnt = Counter()
last_progress = time.time()
last_status = 0
last_loop_alert = {}
total = 0
progress_kw = ("打出", "碰", "杠", "胡", "换三张确定", "结算", "再来一局",
               "报听", "进入对局", "同意", "准备")
err_cnt = 0
warn_cnt = 0

while True:
    line = f.readline()
    if not line:
        time.sleep(0.4)
        # 每分钟输出状态
        if time.time() - last_status >= 60:
            last_status = time.time()
            idle = int(time.time() - last_progress)
            top = [(k, v) for k, v in cnt.most_common(5) if v >= 25]
            lines = [
                "时间 %s   已读 %d 行   距上次进展 %d 秒" % (
                    time.strftime("%H:%M:%S"), total, idle),
                "ERROR %d / WARN %d" % (err_cnt, warn_cnt),
                "高频(>=25): %s" % ("无" if not top else
                                    "; ".join("%s x%d" % (k[:50], v) for k, v in top)),
            ]
            # 停滞告警（120 秒无进展）
            if idle > 120:
                alert("停滞", "已 %d 秒无任何进展动作" % idle)
                last_progress = time.time()      # 避免刷屏
            write_status(lines)
        continue
    total += 1
    win.append(line)
    if any(k in line for k in progress_kw):
        last_progress = time.time()
    if "[ERROR]" in line:
        err_cnt += 1
        alert("ERROR", line.strip()[:160])
    if "[WARN" in line:
        warn_cnt += 1
    if not ("[INFO]" in line or "[WARN" in line or "[ERROR]" in line):
        continue
    if any(k in line for k in NOISE):
        continue
    k = norm(line)
    cnt[k] += 1
    # 死循环告警：同一消息 >=20 次，且 60 秒内只告警一次
    if cnt[k] == 20:
        now = time.time()
        if now - last_loop_alert.get(k, 0) > 60:
            last_loop_alert[k] = now
            alert("疑似死循环", "同一日志出现 20 次: %s" % k[:110])
    # 计数衰减：避免历史累计
    if total % 2000 == 0:
        for kk in list(cnt):
            if cnt[kk] > 0:
                cnt[kk] = int(cnt[kk] * 0.6)
