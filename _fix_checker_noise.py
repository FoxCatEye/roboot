# -*- coding: utf-8 -*-
"""调查员稳定对局中不再刷"游戏中"日志（用户 12-04）。

问题：调查员在稳定对局中每 15 秒刷一次
     "调查员汇总：当前状态=游戏中（3 个机器人已上报）"，
     观感上是"调查员介入"正常对局。

需求：对局的机器人只负责决策和点击，阶段由调查员确定。
     但调查员在**稳定对局中应保持安静**，让机器人自己问询。
     只在**阶段切换**时记录（prepare->playing, playing->settle）。

方案：删掉稳定对局中每 15 秒的"当前状态=..."节流日志。
     阶段切换时的"全域状态广播"日志（_changed 分支）保留——
     那才是真正的阶段切换记录。
"""
import io

P = "robot/robot_main.py"
s = io.open(P, encoding="utf-8").read()

old = '''                # **阶段判定权归调查员**（用户 12-03 bug2）：
                # 机器人上报"疑似结算"事实 → 调查员确认阶段为"结算中"，
                # 由**调查员**统一 begin_restart（机器人不再自行触发）。
                if _phase == "settle" and not sch.is_restart_mode():
                    self._emit_log(
                        "INFO",
                        "调查员确认：进入结算阶段 → 统一启动重开局流程")
                    try:
                        sch.begin_restart(self.robot.id)
                    except Exception as _e:
                        logger.debug("[调查员] begin_restart 失败：%s", _e)
                else:
                    self._emit_log_throttled(
                        "INFO",
                        "调查员汇总：当前状态=%s（%d 个机器人已上报）"
                        % (getattr(sch, "PHASE_NAMES", {}).get(_phase, _phase),
                            len(_reports)),
                        key="checker_summary", interval=15.0)'''

new = '''                # **阶段判定权归调查员**（用户 12-03 bug2）：
                # 机器人上报"疑似结算"事实 → 调查员确认阶段为"结算中"，
                # 由**调查员**统一 begin_restart（机器人不再自行触发）。
                if _phase == "settle" and not sch.is_restart_mode():
                    self._emit_log(
                        "INFO",
                        "调查员确认：进入结算阶段 → 统一启动重开局流程")
                    try:
                        sch.begin_restart(self.robot.id)
                    except Exception as _e:
                        logger.debug("[调查员] begin_restart 失败：%s", _e)
                # **稳定对局中保持安静**（用户 12-04）：
                #   旧逻辑每 15 秒刷"调查员汇总：当前状态=游戏中"，
                #   观感上是"调查员介入"正常对局。删掉它——阶段切换时
                #   上面的"全域状态广播"（_changed 分支）已记录，
                #   稳定对局中不再重复刷屏，让机器人自己问询。
                #   （publish_global_phase 照常调用，_global_phase 仍刷新，
                #    机器人兜底不受影响，只是不再每 15 秒打一条"游戏中"。）'''
assert old in s, "a1"
s = s.replace(old, new, 1)
print("[1/1] 稳定对局中调查员刷屏日志已删")

io.open(P, "w", encoding="utf-8").write(s)
print("写入完成")
