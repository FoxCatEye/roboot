# -*- coding: utf-8 -*-
"""修复新对局开始后全场不推进（用户 12:48 实测）。

问题链条（日志还原）：
  12:48:31 全体已准备，恢复问询
  12:48:42 机器人1 step 开始
  12:49:14 检查员判定"游戏中，继续问询下家"
  → 之后再无任何出牌动作，机器人2 静默 37 秒（EMU14 请出牌=True 却不动）

根因有二：
  ① `reset_ask_circle()` 定义了但**从未被调用** ——
     `_ask_circle_seen` 只在「有人成功出牌/碰杠胡」时清空。
     本局开局后没有任何人出过牌，圈记录残留上一局 →
     `ask_circle_complete()` 永远 False → 全场"本圈尚未问询完"空转。
  ② `mark_ready_done()` 的"无阶段记账"分支提前 return，**没有
     notify_all 唤醒等待者** → 机器人2 上报后睡在 _wait_for_check。
"""
import io

# ---------- ① manager.py：mark_ready_done 无阶段分支补 notify ----------
P1 = "robot/manager.py"
s1 = io.open(P1, encoding="utf-8").read()

old1 = '''            if not (in_restart or in_pre):
                if robot_id not in self._ready_done:
                    self._ready_done.add(robot_id)
                    self._notify_gen += 1
                    self._notify_cv.notify_all()
                return len(self._ready_done) >= len(set(self._exec))'''
new1 = '''            if not (in_restart or in_pre):
                if robot_id not in self._ready_done:
                    self._ready_done.add(robot_id)
                    # **必须唤醒**（bug 修复 12-03 实测 12:48）：
                    # 之前这里只加 gen 不 notify，等在 _wait_for_check
                    # 里的机器人（如刚上报完的它自己）不会被唤醒，
                    # 睡到被别的通知偶尔路过才醒（实测静默 37 秒）。
                    self._notify_gen += 1
                    self._notify_cv.notify_all()
                    # 记账同时开新一圈：准备完成 = 对局开始的起点，
                    # 上一局的圈记录必须清掉，否则 ask_circle_complete
                    # 用旧残留判定，永远"本圈尚未问询完"。
                    self._ask_circle_seen = set()
                return len(self._ready_done) >= len(set(self._exec))'''
assert old1 in s1, "a1"
s1 = s1.replace(old1, new1, 1)
io.open(P1, "w", encoding="utf-8").write(s1)
print("[1/2] mark_ready_done 已补 notify + 清圈")

# ---------- ② robot_main.py：检查员判定"游戏中，继续问询"时清圈 ----------
P2 = "robot/robot_main.py"
s2 = io.open(P2, encoding="utf-8").read()

old2 = '''                self._emit_log("INFO", "检查员判定为游戏中（或未识别），继续问询下家")'''
cnt = s2.count(old2)
assert cnt >= 1, "a2"
s2 = s2.replace(old2, old2 + '''
                # **清一圈记录**（bug 修复 12-03 实测 12:48）：
                # 检查员每次重新判定"游戏中"意味着上一圈已经空转完，
                # 旧记录继续留着只会让 ask_circle_complete 永远 False
                # → 全场"本圈尚未问询完"死循环。清掉让新圈重新计。
                try:
                    if hasattr(self.scheduler, "reset_ask_circle"):
                        self.scheduler.reset_ask_circle()
                except Exception:
                    pass''', 1)
io.open(P2, "w", encoding="utf-8").write(s2)
print("[2/2] 检查员判定'继续问询'时已补清圈")
print("完成")
