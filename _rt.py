# -*- coding: utf-8 -*-
"""实时监控 v2（用户 12-16）：时间窗口统计，只看最近 90 秒。

  _rt_alert.txt   告警流水（同一问题 60 秒内只报一次）
  _rt_status.txt  状态快照（每 20 秒刷新）
"""
import io
import os
import re
import time
from collections import Counter, deque

LOG = "logs/app.log"
ALERT = "_rt_alert.txt"
STATUS = "_rt_status.txt"
WIN = 90.0            # 窗口（秒）
TICK = 20.0           # 统计间隔
NL = chr(10)

NOISE = ("Poco dump 单次", "dump来源", "handle_phase未处理", "已点击【过】",
         "meldgroups", "吃牌诊断", "单击:", "双击:", "调查员已就绪",
         "已双击打出", "诊断/", "扣牌", "等待其他玩家出牌", "step 开始",
         "暂未轮到我出牌", "识别到", "前置阶段", "报听检查", "问询顺序已设置",
         "Screenshot (scrcpy)", "阶段检查", "等待结算方", "已准备，等待",
         "麻将 决策", "决策/discard", "耗时", "兜底点过",
         "[跑得快] 最近一手牌", "重开局流程", "等待结算方", "已点确定",
         "等待其他玩家出牌", "本机接不上", "本机[不要]", "轮到我", "桌面无上家出牌")
PROGRESS = ("打出", "碰", "杠", "胡", "换三张确定", "结算", "再来一局",
            "报听", "进入对局", "同意", "准备", "进入下一阶段",
            "出牌成功", "本机出牌", "要不起", "接不上", "提问", "轮空")


def norm(line):
    s = re.sub(r"^\S+ \S+ ", "", line)
    s = re.sub(r"\[机器人\d\]", "[机器人N]", s)
    s = re.sub(r"[\d,\.]+", "N", s)
    return s[:100]


def append(path, text):
    with io.open(path, "a", encoding="utf-8") as fh:
        fh.write(text + NL)


while not os.path.exists(LOG):
    time.sleep(2)

f = io.open(LOG, encoding="utf-8", errors="ignore")
f.seek(0, os.SEEK_END)

buf = deque()            # (ts, line)
last_tick = time.time()
last_progress = time.time()
last_alert = {}
total = 0

while True:
    line = f.readline()
    if not line:
        time.sleep(0.3)
    else:
        total += 1
        now = time.time()
        buf.append((now, line))
        if any(k in line for k in PROGRESS):
            last_progress = now

    now = time.time()
    if now - last_tick < TICK:
        continue
    last_tick = now

    while buf and now - buf[0][0] > WIN:
        buf.popleft()

    errs = [ln for _t, ln in buf if "[ERROR]" in ln]
    warns = sum(1 for _t, ln in buf if "[WARN" in ln)
    prog = sum(1 for _t, ln in buf if any(k in ln for k in PROGRESS))
    # **进展类日志本身就是正常高频**（跑得快每次出牌都打一条），
    # 不能当死循环，必须排除（用户 12-16 实测误报 42 次/90 秒）
    cnt = Counter(norm(ln) for _t, ln in buf
                  if ("[INFO]" in ln or "[WARN" in ln or "[ERROR]" in ln)
                  and not any(k in ln for k in NOISE)
                  and not any(k in ln for k in PROGRESS))

    def once(key, kind, detail):
        if now - last_alert.get(key, 0) < 60:
            return
        last_alert[key] = now
        append(ALERT, "%s  [%s] %s" % (
            time.strftime("%H:%M:%S"), kind, detail))

    idle = int(now - last_progress)
    if idle > 120:
        once("stall", "停滞",
             "已 %d 秒无任何进展动作（窗口内进展 %d 次）" % (idle, prog))
        last_progress = now

    if len(errs) >= 5:
        once("err", "ERROR",
             "窗口内 %d 条 ERROR，最新：%s" % (len(errs), errs[-1].strip()[:150]))

    for k, v in cnt.most_common(3):
        if v >= 20:
            once("loop:" + k[:40], "疑似死循环",
                 "窗口 %ds 内同一日志 %d 次: %s" % (int(WIN), v, k))

    lines = [
        "时间 %s   窗口 %ds   已读 %d 行   距上次进展 %d 秒" % (
            time.strftime("%H:%M:%S"), int(WIN), total, idle),
        "窗口内：ERROR %d / WARN %d / 进展动作 %d" % (len(errs), warns, prog),
        "高频(>=20): %s" % ("; ".join(
            "%s x%d" % (k[:45], v) for k, v in cnt.most_common(3) if v >= 20)
            or "无"),
    ]
    with io.open(STATUS + ".tmp", "w", encoding="utf-8") as fh:
        fh.write(NL.join(lines) + NL)
    try:
        os.replace(STATUS + ".tmp", STATUS)
    except Exception:
        pass
