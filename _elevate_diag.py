# -*- coding: utf-8 -*-
"""把 is_turn_prompt 的 C 路径诊断从 debug 提到 INFO+节流（可见但不刷屏）。"""
import io

P = "robot/poco_game_provider.py"
lines = io.open(P, encoding="utf-8").read().split("\n")

# 找到 debug 那行（含 "[诊断/请出牌] turn_tip 未命中"）
dbg_idx = None
for i, l in enumerate(lines):
    if "[诊断/请出牌] turn_tip 未命中" in l and "logger.debug" in l:
        dbg_idx = i
        break
assert dbg_idx is not None, "找不到 debug 诊断行"
print("找到 debug 行（1-based）:", dbg_idx + 1)

# 该 debug 调用跨 3 行：logger.debug(... / "... " / "...", _diag_t...)
# 确认范围
blk = lines[dbg_idx:dbg_idx + 3]
print("原块:")
for l in blk:
    print("  ", l)
assert "turn_tip 未命中" in blk[0] and "也未找到" in blk[2], "块范围不对"

indent = "            "  # 12 空格（与 if not _fb: 体对齐）
new_blk = [
    indent + "# **关键诊断路径**（用户 12-04）：卡死时\"请出牌可见却判 False\"",
    indent + "# 走的就是这条（turn_tip 未命中 + 兜底也未找到）。",
    indent + "# 用节流 INFO（10s）——既能在 app.log 看到，又不每轮刷屏。",
    indent + "_now = _diag_t.time()",
    indent + "_last = getattr(self, \"_diag_turnprompt_ts\", 0.0)",
    indent + "if _now - _last > 10.0:",
    indent + "    self._diag_turnprompt_ts = _now",
    indent + "    logger.info(\"[诊断/请出牌] turn_tip 未命中 + 全树兜底\"",
    indent + "                \"也未找到'请出牌' → False（耗时 %.2fs）\",",
    indent + "                _diag_t.time() - _t0)",
]
new_lines = lines[:dbg_idx] + new_blk + lines[dbg_idx + 3:]
io.open(P, "w", encoding="utf-8").write("\n".join(new_lines))
print("C 路径诊断已提到 INFO+节流10s")
