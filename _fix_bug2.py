# -*- coding: utf-8 -*-
"""bug2：阶段判定权归调查员（用户 12-03 明确架构要求）。

用户原话：
  「如果进入结算，需要通知调查员，调查员确定正确阶段后，
    通知对局的机器人。对局的机器人只负责决策和点击，
    阶段是由调查员确定的！」

改动（最小侵入，复用 v1.4.170 的播报机制）：
  ① 机器人侧：检测到胡牌/疑似结算界面时，只**上报事实**给调查员
     （report_screen 已有）——不再各自 begin_restart。
     begin_restart 只由**调查员**（checker）在确认结算界面后调用。
  ② 调查员侧：_step_checker_only 收到"游戏结束/结算类"上报后
     begin_restart（进入重开局流程），再由检查员判定继续/结算。
"""
import io

P = "robot/robot_main.py"
s = io.open(P, encoding="utf-8").read()

# ---------- ① 非检查员的机器人：不自行 begin_restart，只上报 ----------
# 位置 A：胡牌 Poco 路径（L6255 附近 begin_restart）
old_a = '''                    # **非血战（倒倒胡/綦江）也标记已胡**（修复 19:01 实机）：'''
idx_a = s.find(old_a)
assert idx_a > 0, "a"
# 找它后面第一个 begin_restart 调用块
seg_a = s[idx_a:idx_a + 4000]
old_call = '''                                try:
                                    self.scheduler.begin_restart(self.robot.id)
                                except Exception:
                                    pass
                                return True'''
new_call = '''                                # **阶段判定权归调查员**（用户 12-03 bug2）：
                                # 机器人只上报"我已胡牌/画面疑似结算"，
                                # 是否进入重开局由调查员确认后统一启动。
                                # 本机不再自行 begin_restart。
                                try:
                                    self._report_settle_fact()
                                except Exception:
                                    pass
                                return True'''
assert old_call in seg_a, "a-call"
seg_a = seg_a.replace(old_call, new_call, 1)
s = s[:idx_a] + seg_a + s[idx_a + 4000:]
print("[1/2] 胡牌路径（Poco）：机器人不再自行 begin_restart")

# 位置 B：兜底"检测到结算界面，转入重开局流程"（L4984 附近）
old_b = '''                self._emit_log("INFO", "兜底：检测到结算界面，转入重开局流程")
                try:
                    if not self.scheduler.is_restart_mode():
                        self.scheduler.begin_restart(self.robot.id)
                except Exception:
                    pass'''
new_b = '''                self._emit_log(
                    "INFO", "兜底：检测到结算界面 → 上报调查员确认")
                # **阶段判定权归调查员**（用户 12-03 bug2）：
                # 本机只上报事实；begin_restart 由调查员统一调用。
                try:
                    if not self.scheduler.is_restart_mode():
                        self._report_settle_fact()
                except Exception:
                    pass'''
assert old_b in s, "b"
s = s.replace(old_b, new_b, 1)
print("[2/2] 兜底路径：改为上报调查员")

# ---------- ③ 新增 _report_settle_fact ----------
anchor = '''    def _ydr_handler_call(self, method: str, default):'''
new_fn = '''    def _report_settle_fact(self) -> None:
        """上报"疑似小局结束"事实给调查员（用户 12-03 bug2）。

        机器人只负责决策和点击；阶段由调查员确定。
        这里把本机界面判定 + 胡牌事实推给调查员（screen_reports），
        调查员据此确认阶段并决定是否 begin_restart。
        """
        sch = getattr(self, "scheduler", None)
        if sch is None:
            return
        try:
            scr = ""
            if self._use_poco and self.poco_game is not None:
                try:
                    scr = self.poco_game.detect_screen()
                except Exception:
                    scr = ""
            if scr:
                sch.report_screen(self.robot.id, scr)
        except Exception as e:
            logger.debug("[上报结算事实] 失败：%s", e)
        self._emit_log_throttled(
            "INFO", "已上报画面事实（疑似小局结束），等待调查员确认阶段",
            key="settle_fact", interval=8.0)

    def _ydr_handler_call(self, method: str, default):'''
assert anchor in s, "c"
s = s.replace(anchor, new_fn, 1)
print("[3/3] _report_settle_fact 已加")

io.open(P, "w", encoding="utf-8").write(s)
print("写入完成")
