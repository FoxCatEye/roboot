# -*- coding: utf-8 -*-
"""结算界面「继续游戏」按钮定位测试。

实测故障：胡牌后点「继续游戏」，结果点到了【查看牌桌】，界面卡在牌桌详情。

根因：旧代码用 `find_colored_button`，它只返回**面积最大的高饱和色块**，
跟按钮的左右位置无关 —— 四个按钮里谁的色块大就点谁。

结算界面按钮顺序（用户确认，左→右）：
    申请解散 / 查看牌桌 / 分享一下 / 继续游戏
所以正确判据是「同一排按钮里最右边那个」。

运行：python robot/tests/test_continue.py
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.suit_classifier import (          # noqa: E402
    find_button_row, find_continue_button, find_vivid_blocks,
)


def make_scene(buttons, W=1920, H=888, bg=(30, 30, 30)):
    """在深色背景上画一排按钮。buttons: [(cx, cy, w, h, bgr), ...]"""
    img = np.zeros((H, W, 3), dtype=np.uint8)
    img[:] = bg
    for cx, cy, w, h, color in buttons:
        x1, y1 = cx - w // 2, cy - h // 2
        img[y1:y1 + h, x1:x1 + w] = color
    return img


# 结算界面四个按钮的典型布局（模拟 1920x888）
GOLD = (60, 200, 250)      # 申请解散（金）
BLUE = (200, 140, 40)      # 查看牌桌（蓝）
GREEN = (80, 200, 90)      # 分享一下（绿）
RED = (60, 60, 220)        # 继续游戏（红）

SETTLE = [
    (480, 600, 300, 90, GOLD),
    (790, 600, 300, 90, BLUE),
    (1100, 600, 300, 90, GREEN),
    (1410, 600, 300, 90, RED),
]


def test_picks_rightmost():
    """四个按钮 → 必须选最右边（继续游戏）。"""
    img = make_scene(SETTLE)
    hit = find_continue_button(img, (0, 0, 1920, 888))
    assert hit is not None, "应能找到按钮"
    cx, cy, n = hit
    assert n == 4, "应识别出 4 个按钮，实际 %d" % n
    assert abs(cx - 1410) <= 25, "应选最右 1410，实际 %d" % cx
    assert abs(cy - 600) <= 20, "y 应约 600，实际 %d" % cy


def test_row_sorted_left_to_right():
    """find_button_row 必须按 x 升序返回。"""
    img = make_scene(SETTLE)
    row = find_button_row(img, (0, 0, 1920, 888))
    xs = [b["cx"] for b in row]
    assert xs == sorted(xs), "行内应按 x 升序，实际 %s" % xs


def test_biggest_is_not_continue():
    """最大色块在左边时，不能被"面积最大"骗走（旧 bug 的复现）。"""
    scene = [
        (480, 600, 320, 110, GOLD),    # 申请解散：故意做最大（宽高比 2.9，旧逻辑也认）
        (900, 600, 260, 80, BLUE),
        (1250, 600, 260, 80, GREEN),
        (1600, 600, 240, 80, RED),     # 继续游戏：最小
    ]
    img = make_scene(scene)
    cx, _cy, n = find_continue_button(img, (0, 0, 1920, 888))
    assert n == 4, "应识别 4 个，实际 %d" % n
    assert abs(cx - 1600) <= 25, "必须取最右 1600（不能因面积大就选 480），实际 %d" % cx
    # 旧逻辑会返回面积最大的那个
    from robot.suit_classifier import find_colored_button
    old = find_colored_button(img, (0, 0, 1920, 888))
    assert old is not None and abs(old[0] - 480) <= 40, \
        "旧逻辑（面积最大）确实会选到 480，说明本测试有效"


def test_ignores_other_rows():
    """别的行有一堆更大的色块，也只能在按钮那一排里挑。"""
    scene = list(SETTLE)
    # 上方一堆更大的干扰色块（模拟牌面/头像）
    scene += [(300, 200, 420, 140, GREEN), (900, 200, 420, 140, BLUE),
              (1500, 200, 420, 140, GOLD)]
    img = make_scene(scene)
    row = find_button_row(img, (0, 0, 1920, 888))
    assert len(row) == 4, "应锁定 4 按钮那一排，实际 %d 个" % len(row)
    assert all(abs(b["cy"] - 600) <= 25 for b in row), \
        "不应混入其他行：%s" % [b["cy"] for b in row]
    cx, _cy, n = find_continue_button(img, (0, 0, 1920, 888))
    assert n == 4 and abs(cx - 1410) <= 25, "应仍选最右 1410，实际 %d" % cx


def test_single_button():
    """只有一个按钮时也返回它自己。"""
    img = make_scene([(960, 600, 300, 90, RED)])
    hit = find_continue_button(img, (0, 0, 1920, 888))
    assert hit is not None
    cx, _cy, n = hit
    assert n == 1 and abs(cx - 960) <= 25, "got n=%d cx=%d" % (n, cx)


def test_no_buttons():
    """纯背景不能误报。"""
    img = make_scene([])
    assert find_continue_button(img, (0, 0, 1920, 888)) is None
    assert find_vivid_blocks(img, (0, 0, 1920, 888)) == []


def test_empty_area_safe():
    """空图 / 退化区域不能崩。"""
    assert find_continue_button(None) is None
    img = make_scene(SETTLE)
    assert find_continue_button(img, (10, 10, 12, 12)) is None


def test_real_settlement_layout():
    """真实结算界面布局（2340x1080，含牌河/徽章干扰）必须选到「继续游戏」。

    按用户截图换算：
        申请解散 x≈420 / 查看牌桌 x≈920 / 分享一下 x≈1420 / 继续游戏 x≈1910
    注意「申请解散」和「继续游戏」是**同一个金色**，颜色完全不能作为判据。

    这张图暴露两个坑（都已修）：
      1. 牌河那 14 张牌是同行的高饱和小方块，比 4 个按钮还多，
         不按"扁宽长条"筛选就会锁到牌河上（实测点在牌上）
      2. 默认区域若写成 x=0.2~0.8，「继续游戏」在 0.82 处会被直接裁掉
    """
    W, H = 2340, 1080
    img = np.zeros((H, W, 3), dtype=np.uint8)
    img[:] = (40, 40, 40)

    def rect(cx, cy, w, h, color):
        img[cy - h // 2:cy + h // 2, cx - w // 2:cx + w // 2] = color

    BTN_Y, BTN_H = 991, 90
    rect(420, BTN_Y, 396, BTN_H, (60, 190, 250))     # 申请解散（金）
    rect(920, BTN_Y, 396, BTN_H, (200, 170, 40))     # 查看牌桌（青）
    rect(1420, BTN_Y, 396, BTN_H, (80, 200, 90))     # 分享一下（绿）
    rect(1910, BTN_Y, 396, BTN_H, (60, 190, 250))    # 继续游戏（金，同左一）

    # 干扰1：牌河一排 14 张麻将牌（同行的方方块块，数量最多）
    for i in range(14):
        rect(800 + i * 88, 566, 80, 110, (90, 200, 120) if i % 2 else (60, 60, 210))
    # 干扰2：左侧「华」红徽章 / 「庄」黄标（方形）
    rect(170, 145, 70, 70, (40, 40, 220))
    rect(170, 250, 70, 70, (60, 190, 250))
    # 干扰3：右侧圆形功能图标
    for y in (245, 292, 340):
        rect(2197, y, 60, 60, (80, 190, 240))

    area = (int(W * 0.02), int(H * 0.30), int(W * 0.98), int(H * 0.99))
    row = find_button_row(img, area)
    assert len(row) == 4, "必须锁定按钮那一排 4 个，实际 %d 个：%s" % (
        len(row), [b["cx"] for b in row])
    assert all(abs(b["cy"] - BTN_Y) <= 15 for b in row), \
        "取到的是牌河那一排了：cy=%s" % [b["cy"] for b in row]

    hit = find_continue_button(img, area)
    assert hit is not None
    cx, cy, n = hit
    assert n == 4, "按钮数应为 4，实际 %d" % n
    assert abs(cx - 1910) <= 25, "应取最右 1910，实际 %d" % cx
    assert abs(cy - BTN_Y) <= 15, "y 应约 %d，实际 %d" % (BTN_Y, cy)


def test_narrow_area_clips_rightmost_guard(monkeypatch=None):
    """反证：区域收窄到 x<=0.8 时，最右按钮确实会被裁掉（默认区域必须够宽）。"""
    W, H = 2340, 1080
    img = np.zeros((H, W, 3), dtype=np.uint8)
    img[:] = (40, 40, 40)
    for cx in (420, 920, 1110, 1420, 1910):
        img[946:1036, cx - 198:cx + 198] = (60, 190, 250)

    narrow = (int(W * 0.2), int(H * 0.3), int(W * 0.8), int(H * 0.95))
    wide = (int(W * 0.02), int(H * 0.3), int(W * 0.98), int(H * 0.99))

    n_wide = find_continue_button(img, wide)[2]
    hit_narrow = find_continue_button(img, narrow)
    # 宽区域能看到最右 1910；窄区域只能看到被裁过的块，取不到 1910
    assert abs(find_continue_button(img, wide)[0] - 1910) <= 25, "宽区域应取 1910"
    assert hit_narrow is None or hit_narrow[0] < 1850, \
        "窄区域不应返回 1910（说明默认区域必须放宽到 0.98）"


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    ok = fail = 0
    for t in tests:
        try:
            t()
            print("  PASS %s" % t.__name__)
            ok += 1
        except AssertionError as e:
            print("  FAIL %s -> %s" % (t.__name__, e))
            fail += 1
        except Exception as e:
            print("  ERR  %s -> %r" % (t.__name__, e))
            fail += 1
    print("\n%d/%d passed" % (ok, ok + fail))
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
