# -*- coding: utf-8 -*-
"""验证：把项目现有 26 张模板缩放到当前截图的牌尺寸 (152x219)，能否正确认出这 13 张牌。"""
import os, glob, cv2, numpy as np

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNS = PROJ + r"\advisor\runs"
TRUN = PROJ + r"\templates\mahjong\common"

truth = ["1tong", "1tong", "2tong", "4tong", "8tong", "6tong",
         "1tiao", "1tiao", "2tiao", "3tiao", "3tiao", "8tiao", "8tiao"]

tpls = {}
for p in glob.glob(TRUN + r"\**\*.png", recursive=True):
    b = os.path.basename(p)
    if b.lower().endswith(".png") and ("tiao" in b or "tong" in b or "wan" in b):
        tpls[b[:-4]] = p

print("项目模板 %d 张: %s" % (len(tpls), sorted(tpls)))
print("\n目标牌尺寸: %s" % ("152x219 (含4px白边=160x227)"))
ok = 0
for i in range(13):
    crop = cv2.imread(os.path.join(RUNS, "hand_%02d.png" % i))
    h, w = crop.shape[:2]
    scored = []
    for name, p in tpls.items():
        t = cv2.imread(p)
        if t is None: continue
        ts = cv2.resize(t, (w, h), interpolation=cv2.INTER_AREA)
        r = cv2.matchTemplate(crop, ts, cv2.TM_CCOEFF_NORMED)
        scored.append((float(r.max()), name))
    scored.sort(reverse=True)
    top = scored[:4]
    hit = top[0][1] == truth[i]
    ok += hit
    print("\nhand_%02d  真值=%-7s  最高分=%.3f %s" % (i, truth[i], top[0][0], "<== 正确" if hit else "!!! 错"))
    for s, nm in top:
        print("    %6.3f  %s" % (s, nm))
print("\n=== 缩放匹配总正确率: %d/13 ===" % ok)
