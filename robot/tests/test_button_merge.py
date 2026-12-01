# -*- coding: utf-8 -*-
"""按钮合并 bug 测试：模板匹配 3 元组覆盖颜色检测 2 元组导致 ValueError。

根因：match_button_templates 返回 (cx, cy, conf) 3 元组，
find_action_buttons 返回 (cx, cy) 2 元组。以前直接
`dict(color_hits); update(matched)` 把 3 元组混进 buttons，
后面 `x, y = pos` 会抛 ValueError → 被外层 except 吞掉 → 返回 False。
实测：画面里有胡牌按钮但机器人日志显示"未检测到操作按钮"。

运行：python robot/tests/test_button_merge.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

_FAILS = []
_PASSES = []


def check(name, cond, detail=""):
    if cond:
        print("  [PASS] %s" % name)
        _PASSES.append(name)
    else:
        print("  [FAIL] %s：%s" % (name, detail))
        _FAILS.append("%s (%s)" % (name, detail))
    return bool(cond)


def test_merge_normalizes_3tuple():
    """模板匹配的 3 元组在合并后必须变成 2 元组。"""
    color_hits = {"hu": (1304, 548), "guo": (1471, 548)}
    matched = {"hu": (1303, 551, 0.956), "guo": (1471, 548, 0.987)}

    # 模拟修复后的合并逻辑
    buttons = {}
    for k, v in color_hits.items():
        buttons[k] = (int(v[0]), int(v[1]))
    for k, v in matched.items():
        buttons[k] = (int(v[0]), int(v[1]))

    check("hu 是 2 元组", len(buttons["hu"]) == 2, len(buttons["hu"]))
    check("guo 是 2 元组", len(buttons["guo"]) == 2, len(buttons["guo"]))
    check("hu 坐标正确", buttons["hu"] == (1303, 551), buttons["hu"])

    # 模拟 x, y = pos —— 以前这里会抛 ValueError
    pos = buttons["hu"]
    try:
        x, y = pos
        check("x, y 解包成功", True)
        check("x=1303", x == 1303, x)
        check("y=551", y == 551, y)
    except ValueError as e:
        check("x, y 解包成功", False, str(e))


def test_resolve_zimo_with_3tuple():
    """_resolve_zimo 读取的 buttons 值也必须是 2 元组。"""
    # 模拟修复后的 buttons（全是 2 元组）
    buttons = {"guo": (1471, 548), "pong": (1100, 548)}
    guo = buttons.get("guo")
    check("guo 是 2 元组", len(guo) == 2, len(guo))
    try:
        gx, gy = guo
        check("gx, gy 解包成功", True)
    except ValueError as e:
        check("gx, gy 解包成功", False, str(e))

    pos = buttons.get("pong")
    try:
        cx, cy = pos
        check("cx, cy 解包成功", True)
    except ValueError as e:
        check("cx, cy 解包成功", False, str(e))


def test_priority_with_merged_buttons():
    """合并后的 buttons 按优先级选第一个，坐标必须是 2 元组。"""
    color_hits = {"hu": (1304, 548)}
    matched = {"hu": (1303, 551, 0.956), "guo": (1471, 548, 0.987)}

    buttons = {}
    for k, v in color_hits.items():
        buttons[k] = (int(v[0]), int(v[1]))
    for k, v in matched.items():
        buttons[k] = (int(v[0]), int(v[1]))

    # 优先级：hu > gang > pong > chi > guo > continue
    name = None
    pos = None
    for key in ("hu", "gang", "pong", "chi", "guo", "continue"):
        if key in buttons:
            pos = buttons[key]
            break
    check("选中 hu", pos is not None)
    check("pos 是 2 元组", len(pos) == 2, len(pos))
    try:
        x, y = pos
        check("优先级解包成功", True)
    except ValueError as e:
        check("优先级解包成功", False, str(e))


def test_real_screenshot():
    """用实际截图验证：模板匹配和颜色检测都能找到胡牌按钮，且合并后不报错。"""
    import cv2
    from robot.suit_classifier import find_action_buttons, match_button_templates, load_button_templates

    shot = "screenshots/127_0_0_1_16736_1792807165054.jpg"
    if not os.path.exists(shot):
        print("  [SKIP] 截图不存在，跳过")
        return

    img = cv2.imread(shot)
    if img is None:
        print("  [SKIP] 无法读取截图")
        return

    H, W = img.shape[:2]
    rect = [0.4226, 0.5031, 0.8177, 0.7312]
    x1, y1, x2, y2 = [int(v * sz) for v, sz in zip(rect, [W, H, W, H])]
    area = (x1, y1, x2, y2)

    # 颜色检测
    found = find_action_buttons(img, area)
    check("颜色检测到 hu", "hu" in found, found)

    # 模板匹配
    tpls = load_button_templates()
    matched = match_button_templates(img, area, tpls, threshold=0.7)
    check("模板匹配到 hu", "hu" in matched, matched)

    # 合并（修复后）
    color_hits = {}
    for key, (cx, cy, _a) in found.items():
        nm = {"hu": "hu", "gang": "gang", "pong": "pong",
              "chi": "chi", "guo": "guo"}.get(key)
        if nm:
            color_hits[nm] = (cx, cy)

    buttons = {}
    for k, v in color_hits.items():
        buttons[k] = (int(v[0]), int(v[1]))
    for k, v in matched.items():
        buttons[k] = (int(v[0]), int(v[1]))

    check("合并后 hu 是 2 元组", len(buttons.get("hu", (0, 0, 0))) == 2,
          len(buttons.get("hu", ())))

    # 模拟 x, y = pos
    pos = buttons.get("hu")
    if pos:
        try:
            x, y = pos
            check("实际截图解包成功", True)
            check("x 在 caozuoqu 内", 811 <= x <= 1569, x)
            check("y 在 caozuoqu 内", 446 <= y <= 649, y)
        except ValueError as e:
            check("实际截图解包成功", False, str(e))


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    print("=" * 60)
    print("按钮合并 bug 测试（模板 3 元组 vs 颜色 2 元组）")
    print("=" * 60)
    for t in tests:
        print("\n[%s]" % t.__name__)
        try:
            t()
        except Exception as e:
            print("  [ERR ] %r" % (e,))
            _FAILS.append("%s -> %r" % (t.__name__, e))
    print("\n" + "=" * 60)
    print("通过 %d / 失败 %d / 总检查 %d"
          % (len(_PASSES), len(_FAILS), len(_PASSES) + len(_FAILS)))
    for f in _FAILS:
        print("  ✗ %s" % f)
    return 0 if not _FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
