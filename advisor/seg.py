# -*- coding: utf-8 -*-
"""手牌行分割。只读分析。

要点（本游戏实测得来，别改）：
  - 牌面是中性灰白 BGR~(202,209,210)，桌面青绿 -> 只能靠亮度 (gray>145) 切，色温不可用
  - 牌与牌之间的缝隙只有 2-3px -> 列投影【不能平滑】，平滑会把缝抹掉
"""
import os
import sys
import cv2
import numpy as np

SHOT = sys.argv[1] if len(sys.argv) > 1 else r"advisor\shots\cur.png"
OUT  = sys.argv[2] if len(sys.argv) > 2 else r"advisor\runs"
os.makedirs(OUT, exist_ok=True)

img = cv2.imread(SHOT)
H, W = img.shape[:2]
gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.int16)
mask = (gray > 145).astype(np.uint8)

# 1) 手牌带：行内牌体占比 >0.50 的连续行（手牌行约占屏宽 85%）
rf = mask.mean(axis=1)
ys = [y for y, f in enumerate(rf) if f > 0.50]
y1, y2 = min(ys), max(ys)

# 2) 手牌整行：牌体占比高的列段，合并 <20px 间隔，取最长
cf_raw = mask[y1:y2 + 1, :].mean(axis=0)          # 不平滑
cf = cv2.GaussianBlur(cf_raw.reshape(1, -1), (7, 1), 0)[0]
on = cf > 0.55
runs, x = [], 0
while x < W:
    if on[x]:
        x0 = x
        while x < W and on[x]: x += 1
        runs.append([x0, x])
    else:
        x += 1
merged = []
for r in runs:
    if merged and r[0] - merged[-1][1] < 20: merged[-1][1] = r[1]
    else: merged.append(r)
merged = [m for m in merged if m[1] - m[0] > 300]
xL, xR = max(merged, key=lambda m: m[1] - m[0])

# 3) 谷底切分：用【未平滑】投影，<0.45 的列视为缝隙
span = xR - xL
gaps = [xL + i for i, v in enumerate(cf_raw[xL:xR + 1]) if v < 0.45]
cuts = [xL]
for gx in gaps:
    if gx - cuts[-1] > 0.30 * span and (xR - gx) > 0.30 * span:
        cuts.append(gx)
cuts.append(xR)
n = len(cuts) - 1
ws = [cuts[i + 1] - cuts[i] for i in range(n)]

# 4) 兜底：张数或宽度异常则均匀切分
if n < 9 or n > 16 or max(ws) / max(1.0, min(ws)) > 1.35:
    k = 13 if n < 9 else 14
    step = span / k
    cuts = [int(round(xL + step * i)) for i in range(k + 1)]
    cuts[0], cuts[-1] = xL, xR
    n, ws = k, [cuts[i + 1] - cuts[i] for i in range(n)]
    print("[!] 谷底切分失败，退回均匀 %d 张" % k)

os.makedirs(OUT, exist_ok=True)
for i in range(n):
    a, b = cuts[i], cuts[i + 1]
    c = img[y1:y2 + 1, a:b]
    c = cv2.copyMakeBorder(c, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=(255, 255, 255))
    cv2.imwrite(os.path.join(OUT, "hand_%02d.png" % i), c)

tw = max(c.shape[1] for c in [cv2.imread(os.path.join(OUT, "hand_%02d.png" % i)) for i in range(n)])
th = max(c.shape[0] for c in [cv2.imread(os.path.join(OUT, "hand_%02d.png" % i)) for i in range(n)])
sheet = np.full((th + 26, tw * n + 6 * (n - 1), 3), 30, np.uint8)
for i in range(n):
    c = cv2.imread(os.path.join(OUT, "hand_%02d.png" % i))
    cx = i * (tw + 6)
    sheet[0:c.shape[0], cx:cx + c.shape[1]] = c
    cv2.putText(sheet, str(i), (cx + 3, th + 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 2)
sp = os.path.join(OUT, "hand_sheet.png")
cv2.imwrite(sp, sheet)

print("band y=%d..%d  row x=%d..%d  -> %d 张" % (y1, y2, xL, xR, n))
print("cuts =", cuts)
print("widths =", ws)
print("sheet:", sp)
