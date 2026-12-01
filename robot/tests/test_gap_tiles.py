# -*- coding: utf-8 -*-
"""手牌识别「间隙误判」回归测试。

实测故障（用户截图反馈）：手牌最后两张（如 六万 和 2筒）中间有明显
间隙时，识别器会在间隙处产生虚假候选（模板误匹配），或把 2筒 误判为
2条，导致手牌多一张/错一张。

两处修复（robot/recognizer.py）：
1. `_locate_by_templates`：花色修正前置 + 同位置"替换更好"去重，
   防止错配模板（原始分略高）挤掉正确花色的候选。
2. `_locate_by_templates`：候选亮像素占比检查（< 0.50 丢弃），
   过滤掉落在桌面/间隙背景上的模板误匹配（实测真实牌面 >= 0.66，
   间隙虚假候选 ~0.37）。

运行：python robot/tests/test_gap_tiles.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from robot.recognizer import MahjongRecognizer, _TEMPLATE_MAP  # noqa: E402

TEMPLATE_BASE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "templates", "mahjong", "pai_zhang")


def _suit_of(name):
    if "wan" in name:
        return "wan"
    if "tiao" in name:
        return "tiao"
    return "tong"


def _template(name):
    p = os.path.join(TEMPLATE_BASE, _suit_of(name), name + ".png")
    img = cv2.imread(p)
    if img is None:
        raise IOError("模板缺失: %s" % p)
    return img


def _build_hand(hand, gap_after=None, gap_px=70):
    """构造手牌条带图；gap_after 为第几张牌后插入间隙（0 起）。"""
    BG = np.full((400, 4000, 3), (60, 80, 60), np.uint8)
    x = 30
    for i, name in enumerate(hand):
        t = _template(name)
        hh, ww = t.shape[:2]
        BG[30:30 + hh, x:x + ww] = t
        x += ww
        if gap_after is not None and i == gap_after:
            x += gap_px
    gray = cv2.cvtColor(BG, cv2.COLOR_BGR2GRAY)
    cols = np.where((gray > 100).any(axis=0))[0]
    rows = np.where((gray > 100).any(axis=1))[0]
    return BG[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]


def _make_rec():
    class FakeCV:
        pass
    return MahjongRecognizer(FakeCV(), template_dir=TEMPLATE_BASE,
                             threshold=0.5)


def _names(located):
    out = []
    for conf, kind, px, py, nw, nh, suit, feat in located:
        name = [k for k, v in _TEMPLATE_MAP.items() if v == kind][0]
        out.append(name)
    return out


def test_normal_14_tiles():
    """正常 14 张手牌（无间隙）必须全部正确识别（回归保护）。"""
    hand = ['6tiao', '7tiao', '7tiao', '7tong', '8tong', '2wan', '2wan',
            '3wan', '4wan', '5wan', '1wan', '3tong', '6wan', '2tong']
    crop = _build_hand(hand)
    rec = _make_rec()
    located = rec._locate_by_templates(crop)
    names = _names(located)
    assert names == hand, "正常手牌识别错位: %s vs %s" % (names, hand)
    print("  [PASS] 正常 14 张手牌全部正确识别")


def test_gap_6wan_2tong():
    """用户故障：6万[间隙]2筒 必须识别为 6wan + 2tong，无间隙虚假候选。"""
    hand = ['6wan', '2tong']
    crop = _build_hand(hand, gap_after=0, gap_px=70)
    rec = _make_rec()
    located = rec._locate_by_templates(crop)
    names = _names(located)
    assert names == ['6wan', '2tong'], \
        "间隙场景误判: %s (期望 ['6wan','2tong'])" % names
    assert len(located) == 2, "间隙处不应有虚假候选: %s" % names
    print("  [PASS] 6万[间隙]2筒 正确识别，间隙虚假候选已过滤")


def test_gap_no_2tiao_phantom():
    """间隙处不得误识别出 2条（真实故障表现为多一张 2条）。"""
    hand = ['6wan', '2tong']
    crop = _build_hand(hand, gap_after=0, gap_px=70)
    rec = _make_rec()
    located = rec._locate_by_templates(crop)
    names = _names(located)
    assert '2tiao' not in names, "间隙处误识别出 2条: %s" % names
    print("  [PASS] 间隙处未误识别出 2条")


def main():
    tests = [
        test_normal_14_tiles,
        test_gap_6wan_2tong,
        test_gap_no_2tiao_phantom,
    ]
    failed = 0
    for t in tests:
        try:
            t()
        except AssertionError as e:
            failed += 1
            print("  [FAIL] %s: %s" % (t.__name__, e))
        except Exception as e:
            failed += 1
            print("  [ERROR] %s: %r" % (t.__name__, e))
    print("=" * 40)
    print("通过 %d / 失败 %d / 总数 %d" % (len(tests) - failed, failed,
                                          len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
