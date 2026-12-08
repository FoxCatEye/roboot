# -*- coding: utf-8 -*-
"""复现完整对局：手 2四六+和牌+梅子+红九+幺四+2长三+3二五，
碰牌区 碰地牌/吃2高脚+三四/吃2猫猫+人牌，来和牌，看吃牌决策。"""
import sys, io, logging
sys.path.insert(0, '.')

# 牌 tex 映射（从 ydr_cards 查得）
T = {"地牌":11, "高脚":16, "三四":34, "猫猫":15, "人牌":44,
     "四六":46, "和牌":13, "梅子":55, "红九":45, "幺四":14,
     "长三":33, "二五":25}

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
logging.getLogger("robot.stats.ydr_strategy").addHandler(_H())
logging.getLogger("robot.stats.ydr_strategy").setLevel(logging.INFO)

from robot.stats.ydr_strategy import _chi_ok_ex, pick_operation

print("手牌:", [k for k in T if T[k] in hand])
print("碰牌区:", meldzone)
print()

# 来和牌，看吃牌决策
print("=== 来和牌（eaten=和牌）吃牌诊断 ===")
ok, why, combo = _chi_ok_ex(hand, is_zhuang=False, meldzone=meldzone, eaten=T["和牌"])
print("\n>>> 吃=%s" % ok)
print(">>> 原因: %s" % why)
print(">>> 组合: %s" % combo)
