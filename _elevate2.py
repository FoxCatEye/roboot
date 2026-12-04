# -*- coding: utf-8 -*-
"""把 is_turn_prompt 的 C 路径诊断（744-749）从 debug 提到 INFO+节流。"""
import io

P = "robot/poco_game_provider.py"
lines = io.open(P, encoding="utf-8").read().split("\n")

# 校验 744-749（1-based）= 索引 743..748
seg = lines[743:749]
assert seg[0].strip() == "if not _fb:", "744 不是 if not _fb: %r" % seg[0]
assert "logger.debug" in seg[3], "747 不含 logger.debug: %r" % seg[3]
assert "return _fb" in lines[749], "750 不是 return _fb"

indent = " " * 12  # 与 if not _fb: 体对齐（原 745 行是 12 空格）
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
# 替换索引 743..748（= 1-based 744..749），保留 749（return _fb）
new_lines = lines[:743] + new_blk + lines[749:]
io.open(P, "w", encoding="utf-8").write("\n".join(new_lines))
print("C 路径诊断已提到 INFO+节流10s")
