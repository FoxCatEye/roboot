# -*- coding: utf-8 -*-
"""操作按钮检测回归测试（不依赖真实截图，用合成画面）。

背景：早期实现用「高饱和 + 圆形连通域」，在真实画面上只能找到 1 个按钮，
原因有三个（均已由本测试锁定）：
  1. 相邻发光按钮的光晕会连成一个 3:1 的长条，被宽高比过滤整块丢掉；
  2. 「过」是银灰按钮（S≈16），被 `S > 110` 直接排除；
  3. 同一个颜色名只保留面积最大的一个，杠/碰同色时必然只剩 1 个。

跑法（项目自带 python）：
    E:\\Test_project\\test\\.python\\python.exe robot\\tests\\test_buttons.py
"""
import io
import os
import sys

# 强制 UTF-8 stdout，避免 Windows GBK 控制台对 ✓/✗ 报错
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
sys.path.insert(0, _ROOT)

import cv2
import numpy as np

from robot.suit_classifier import (
    find_action_buttons,
    find_all_buttons,
    BUTTON_GOLD_SINGLE,
)

OK = "[PASS]"
FAIL = "[FAIL]"
_results = []


def check(name, cond, detail=""):
    _results.append(bool(cond))
    print("  %s %s%s" % (OK if cond else FAIL, name, ("：" + detail) if detail else ""))


def synth_button(hue, sat, val, radius, blur=9):
    """造一张单按钮小图（BGRA 无关，BGR + 白色高光），模拟游戏按钮外观。"""
    size = radius * 2 + 12
    img = np.zeros((size, size, 3), np.uint8)
    hsv = np.zeros((size, size, 3), np.uint8)
    hsv[:, :, 0] = hue
    hsv[:, :, 1] = sat
    hsv[:, :, 2] = val
    img = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    mask = np.zeros((size, size), np.uint8)
    cv2.circle(mask, (size // 2, size // 2), radius, 255, -1)
    bg = np.zeros((size, size, 3), np.uint8)
    bg[:, :] = (46, 92, 90)          # 深绿桌面，V≈90
    out = np.where(mask[:, :, None] > 0, img, bg)
    if blur:
        out = cv2.GaussianBlur(out, (blur, blur), 0)
    return out.astype(np.uint8)


def synth_scene(buttons, w=931, h=256, spacing=220, cy=None, r=82):
    """拼一行按钮，模拟 caozuoqu 区域。buttons = [(hue, sat, val), ...]"""
    scene = np.zeros((h, w, 3), np.uint8)
    scene[:, :] = (46, 92, 90)
    cy = h // 2 if cy is None else cy
    xs = []
    x = 165
    for (hue, sat, val) in buttons:
        single = synth_button(hue, sat, val, r)
        sh, sw = single.shape[:2]
        x1 = max(0, x - sw // 2); y1 = max(0, cy - sh // 2)
        x2 = min(w, x1 + sw); y2 = min(h, y1 + sh)
        scene[y1:y2, x1:x2] = single[:y2 - y1, :x2 - x1]
        xs.append(x)
        x += spacing
    return scene, xs


RED = (10, 200, 250)      # 胡：红
GOLD = (20, 190, 250)     # 杠/碰：金
GRAY = (116, 16, 200)     # 过：银灰（低饱和）


def test_four_buttons():
    """4 个按钮贴在一起时，必须全部找到（旧实现只能找到 1 个）。"""
    scene, xs = synth_scene([RED, GOLD, GOLD, GRAY])
    found = find_action_buttons(scene)
    check("4 按钮画面能找到 4 个",
          len(found) == 4,
          "实际 %d 个: %s" % (len(found), sorted(found)))
    check("胡被识别", "hu" in found, str(sorted(found)))
    check("过被识别（低饱和银灰）", "guo" in found, str(sorted(found)))
    # 杠/碰同色，按 x 顺序落名
    check("杠/碰同色时按 x 顺序分配",
          "gang" in found and "pong" in found
          and found["gang"][0] < found["pong"][0],
          str({k: v[0] for k, v in sorted(found.items())}))


def test_glued_glow():
    """光晕相连时不能被当成一个长条整体丢掉。"""
    scene, _ = synth_scene([RED, GOLD, GOLD], spacing=170)   # 间距 < 直径，必然粘连
    found = find_action_buttons(scene)
    check("光晕粘连的 3 个按钮仍能分开",
          len(found) == 3,
          "实际 %d 个: %s" % (len(found), sorted(found)))


def test_positions():
    """坐标要落在按钮中心附近（点击精度）。"""
    scene, xs = synth_scene([RED, GOLD, GOLD, GRAY], cy=120)
    allc = find_all_buttons(scene)
    ok = True
    detail = []
    for want_x, c in zip(xs, sorted(allc, key=lambda c: c["cx"])):
        err = abs(c["cx"] - want_x)
        detail.append("%s@%d(期望%d)" % (c["name"], c["cx"], want_x))
        if err > 25:
            ok = False
    check("中心坐标误差 <= 25px", ok, " ".join(detail))


def test_gold_left_is_gang():
    """【确定规则】同屏有杠和碰时：左边的是杠，右边的是碰。

    杠/碰的 HSV 色相完全相同，位置是唯一可靠的区分依据，
    这条断言就是防止以后有人把顺序改反。
    """
    scene, xs = synth_scene([GOLD, GOLD], spacing=220)
    found = find_action_buttons(scene)
    check("两个金色按钮都被找到", len(found) == 2, str(sorted(found)))
    check("左边是杠",
          "gang" in found and abs(found["gang"][0] - xs[0]) <= 25,
          "gang=%s 期望x≈%d" % (found.get("gang"), xs[0]))
    check("右边是碰",
          "pong" in found and abs(found["pong"][0] - xs[1]) <= 25,
          "pong=%s 期望x≈%d" % (found.get("pong"), xs[1]))
    check("杠在碰左边",
          "gang" in found and "pong" in found
          and found["gang"][0] < found["pong"][0],
          "gang.x=%s pong.x=%s" % (found.get("gang", (None,))[0],
                                   found.get("pong", (None,))[0]))


def test_gold_order_with_four_buttons():
    """胡/杠/碰/过齐全时，金色那两个也必须是左杠右碰。"""
    scene, xs = synth_scene([RED, GOLD, GOLD, GRAY])
    found = find_action_buttons(scene)
    check("4 按钮齐全时杠/碰顺序正确",
          "gang" in found and "pong" in found
          and found["gang"][0] < found["pong"][0],
          "gang.x=%s pong.x=%s" % (found.get("gang", (None,))[0],
                                   found.get("pong", (None,))[0]))


def test_single_button_region():
    """用户按 purpose 给单个按钮单独框小区域时也要能检出。"""
    scene, _ = synth_scene([GOLD], w=180, h=180, spacing=0, cy=90, r=70)
    found = find_action_buttons(scene)
    check("单按钮小区域能检出 1 个", len(found) == 1, str(sorted(found)))
    name = list(found)[0] if found else None
    check("单金色按钮用保守默认名", name == BUTTON_GOLD_SINGLE, str(name))


def test_no_buttons():
    """没有按钮的画面必须返回空，不能误报（否则会乱点）。"""
    empty = np.zeros((256, 931, 3), np.uint8)
    empty[:, :] = (46, 92, 90)
    check("纯桌面不误报", find_action_buttons(empty) == {}, str(find_action_buttons(empty)))

    # 「请出牌」这种亮字条也不能被当成按钮
    txt = empty.copy()
    cv2.putText(txt, "请出牌", (380, 150), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (60, 220, 240), 4)
    res = find_action_buttons(txt)
    check("亮字提示不误报成按钮", res == {}, str(res))


def main():
    print("=" * 60)
    print("操作按钮检测回归测试")
    print("=" * 60)
    for fn in (test_four_buttons, test_glued_glow, test_positions,
               test_gold_left_is_gang, test_gold_order_with_four_buttons,
               test_single_button_region, test_no_buttons):
        print("\n[%s]" % fn.__name__)
        try:
            fn()
        except Exception as e:
            _results.append(False)
            print("  %s 异常: %r" % (FAIL, e))
    total = len(_results)
    passed = sum(1 for r in _results if r)
    print("\n" + "=" * 60)
    print("通过 %d / 失败 %d / 总数 %d" % (passed, total - passed, total))
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
