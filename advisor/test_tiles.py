# -*- coding: utf-8 -*-
"""tiles.py 基准回归测试。

手牌一律用显式 kind 列表（万=0-8 条=9-17 筒=18-26），期望值人工推导。
跑法:  .\.python\python.exe advisor\test_tiles.py
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tiles as T
from collections import Counter

R2 = T.Rules(active_suits=(1, 2))                       # 荣昌麻将2人: 条+筒
R3_MISS = T.Rules(active_suits=(0, 1, 2), missing_suit=True)
R3 = T.Rules(active_suits=(0, 1, 2), missing_suit=False)

K9 = [9,10,11,12,13,14,15,16,17]                        # 条1-9
CROSS = [16,17,18,19,20,21,22,23,24]                    # 8条9条 + 1-7筒

# ---------------- shanten ----------------
shanten_cases = [
    ("4面子+1对 14张标准胡",       K9+[18,19,20,21,21], R2, -1),
    ("听牌13 听1筒/4筒",          K9+[18,19,20,21],     R2, 0),
    ("听牌13 两面听5筒/8筒",      K9+[18,18,23,24],     R2, 0),
    ("听牌13 嵌张听6筒",          K9+[18,18,22,24],     R2, 0),
    ("听牌13 单吊1筒(实为双听)",  K9+[19,20,21,18],     R2, 0),
    ("七对已成 14张7对",           [9,9,10,10,11,11,12,12,13,13,14,14,15,15], R2, -1),
    ("七对听牌 13张",              [9,9,10,10,11,11,12,12,13,13,14,14,15],     R2, 0),
    ("14张非胡牌 4面子+2孤张",     K9+[18,19,20,21,22], R2, 0),
    ("12张 3面子+对+搭",           K9+[18,18,19],        R2, 1),
    ("跨花色非顺 2面子+1搭",       CROSS,                 R2, 3),
    ("空手",                       [],                   R2, 8),
    ("单张",                       [9],                  R2, 8),
    ("本局真实手牌",               T.parse_hands("1筒1筒2筒4筒6筒8筒1条1条2条3条3条8条8条"), R2, 2),
]
print("=" * 74)
print("shanten 基准回归")
print("=" * 74)
ok = 0
for desc, h, r, exp in shanten_cases:
    g = T.shanten(h, r); good = (g == exp); ok += good
    print("  [%s] %-28s shanten=%3d 期望=%3d  %2d张" % ("OK  " if good else "FAIL", desc, g, exp, len(h)))
print("  -> %d/%d 通过" % (ok, len(shanten_cases)))

# ---------------- winning_tiles ----------------
win_cases = [
    ("听1筒/4筒",   K9+[18,19,20,21],              R2, {18: 3, 21: 3}),
    ("两面听5筒/8筒", K9+[18,18,23,24],            R2, {22: 4, 25: 4}),
    ("嵌张听6筒",    K9+[18,18,22,24],             R2, {23: 4}),
    ("双听1筒/4筒",  K9+[19,20,21,18],             R2, {18: 3, 21: 3}),
    ("七对听牌三听", [9,9,10,10,11,11,12,12,13,13,14,14,15], R2, {9: 2, 12: 2, 15: 3}),
    ("未听牌",       [9,10,11,12,13,14,15,16,17,18,18,22,24,26], R2, {}),
    ("空手",         [],                          R2, {}),
]
print()
print("=" * 74)
print("winning_tiles 基准")
print("=" * 74)
ok = 0
for desc, h, r, exp in win_cases:
    g = T.winning_tiles(h, r, Counter(h)); good = (g == exp); ok += good
    print("  [%s] %-14s 期望 %s 实际 %s" % ("OK  " if good else "FAIL", desc,
          {T.kind_name(k): v for k, v in sorted(exp.items())} or "{}",
          {T.kind_name(k): v for k, v in sorted(g.items())} or "{}"))
print("  -> %d/%d 通过" % (ok, len(win_cases)))

# ---------------- 约束与边界 ----------------
print()
print("=" * 74)
print("约束与边界")
print("=" * 74)
checks = []

h = K9 + [18, 18, 23, 24]                                  # 听 5筒 / 8筒
g = T.winning_tiles(h, R2, Counter(h) + Counter({25: 4}))  # 8筒已绝
checks.append(("seen 过滤掉已绝的8筒", g == {22: 4}, g))

# 缺一门: 三色齐的胡牌 -> 不可胡; 只两门 -> 可胡; 不要求缺一门 -> 可胡
h3 = [9,10,11,12,13,14,15,16,17, 0,1,2, 21,21]             # 条1-9+万1-3+44筒对, 三色齐
h2 = K9+[18,19,20,21,21]                                    # 只条+筒
checks.append(("缺一门: 三色齐不可胡",   not T._is_win_standard(h3, R3_MISS), h3))
checks.append(("缺一门: 只两门可胡",     T._is_win_standard(h2, R3_MISS), h2))
checks.append(("不要求缺一门时三色可胡", T._is_win_standard(h3, R3), h3))

# 跨花色绝不能构成顺子: 8条9条1筒
h_cross = [16,17,18] + [9,10,11,12,13,14,15,21,21]
checks.append(("跨花色不构成顺子",
               T.shanten_standard(Counter([16,17,18,19,20,21,22,23,24]), 27) == 3,
               T.shanten_standard(Counter(CROSS), 27)))

# 4面子+搭子共5组不能算胡
h5 = [9,9,10,11,12,13,14,15,16,17,18,19,20,21]
checks.append(("4面子+搭子共5组不算胡", T.shanten_standard(Counter(h5), 27) >= 0,
               T.shanten_standard(Counter(h5), 27)))

# 111222333444555666条 既是七对也是标准胡
h7 = [9,9,10,10,11,11,12,12,13,13,14,14,15,15]
checks.append(("七对同时也是标准胡",
               T.shanten_standard(Counter(h7), 27) == -1 and T.shanten(h7, R2) == -1,
               (T.shanten_standard(Counter(h7), 27), T.shanten(h7, R2))))

for desc, good, detail in checks:
    print("  [%s] %-26s %s" % ("OK  " if good else "FAIL", desc, detail))
print("  -> %d/%d 通过" % (sum(1 for _, g, _ in checks if g), len(checks)))
