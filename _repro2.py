# -*- coding: utf-8 -*-
"""复现完整对局（正确 id 格式）：手+碰牌区，来和牌，看吃牌决策。"""
import sys, io, logging
sys.path.insert(0, '.')

# 牌 id（1~21）
T = {"地牌":1, "高脚":10, "三四":12, "猫猫":7, "人牌":16,
     "四六":18, "和牌":3, "梅子":19, "红九":17, "幺四":5,
     "长三":9, "二五":11}

# 手牌：2四六+1和牌+1梅子+1红九+1幺四+2长三+3二五
hand = [T["四六"]]*2 + [T["和牌"]] + [T["梅子"]] + [T["红九"]] + \
       [T["幺四"]] + [T["长三"]]*2 + [T["二五"]]*3

# 碰牌区：碰地牌(3) + 吃2高脚+三四 + 吃2猫猫+人牌
meldzone = [T["地牌"]]*3 + [T["高脚"]]*2 + [T["三四"]] + \
           [T["猫猫"]]*2 + [T["人牌"]]

# 捕获诊断日志
logs = []
class _H(logging.Handler):
    def emit(self, rec): logs.append(rec.getMessage())
lg = logging.getLogger("robot.stats.ydr_strategy")
lg.addHandler(_H()); lg.setLevel(logging.INFO); lg.propagate = False

from robot.stats import ydr_cards as C
from robot.stats.ydr_strategy import _chi_ok_ex

print("手牌:", " ".join("%s(%d)" % (k, T[k]) for k in
      ["四六","和牌","梅子","红九","幺四","长三","二五"]))
print("碰牌区:", " ".join("%s(%d)" % (k, T[k]) for k in
      ["地牌","高脚","三四","猫猫","人牌"]))
print("来牌: 和牌(id=%d, value=%d)" % (T["和牌"], C.card_value(T["和牌"])))
print()

print("=== 来和牌（eaten=和牌）吃牌诊断 ===")
ok, why, combo = _chi_ok_ex(hand, is_zhuang=False, meldzone=meldzone, eaten=T["和牌"])
print("\n=== 捕获的诊断日志 ===")
for l in logs:
    print("  ", l)
print("\n>>> 吃=%s" % ok)
print(">>> 原因: %s" % why)
