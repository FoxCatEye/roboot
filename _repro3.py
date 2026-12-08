# -*- coding: utf-8 -*-
"""复现：同手牌+碰牌区，来幺四，看吃牌决策（用户说点了过）。"""
import sys, io, logging
sys.path.insert(0, '.')

T = {"地牌":1, "高脚":10, "三四":12, "猫猫":7, "人牌":16,
     "四六":18, "和牌":3, "梅子":19, "红九":17, "幺四":5,
     "长三":9, "二五":11}

hand = [T["四六"]]*2 + [T["和牌"]] + [T["梅子"]] + [T["红九"]] + \
       [T["幺四"]] + [T["长三"]]*2 + [T["二五"]]*3
meldzone = [T["地牌"]]*3 + [T["高脚"]]*2 + [T["三四"]] + [T["猫猫"]]*2 + [T["人牌"]]

logs = []
class _H(logging.Handler):
    def emit(self, rec): logs.append(rec.getMessage())
lg = logging.getLogger("robot.stats.ydr_strategy")
lg.addHandler(_H()); lg.setLevel(logging.INFO); lg.propagate = False

from robot.stats import ydr_cards as C
from robot.stats.ydr_strategy import _chi_ok_ex

print("手牌:", " ".join(C.card_name(t) for t in hand))
print("来牌: 幺四(id=%d, value=%d)" % (T["幺四"], C.card_value(T["幺四"])))
print()

print("=== 来幺四（eaten=幺四）吃牌诊断 ===")
ok, why, combo = _chi_ok_ex(hand, is_zhuang=False, meldzone=meldzone, eaten=T["幺四"])
print("\n=== 捕获的诊断日志 ===")
for l in logs:
    print("  ", l)
print("\n>>> 吃=%s" % ok)
print(">>> 原因: %s" % why)
