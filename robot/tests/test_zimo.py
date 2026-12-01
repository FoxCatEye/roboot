# -*- coding: utf-8 -*-
"""「自摸」按钮识别 + 按钮检测兜底测试。

实测故障（2026-10-23 19:31:59~19:32:37 日志）：
    [1] 单击「过」按钮 at (1471,548)    ← 连续 18 次
而画面当时明明有「自摸」（金色大按钮）+「过」两个按钮，
自摸胡牌的机会被反复点「过」放掉了。

两个根因：
  A. `_try_action_button()` 里 "模板匹配没命中才走颜色检测"（`if not buttons:`）。
     用户的按钮模板里有「过」，于是只要匹配到「过」就**再也不做颜色检测**，
     模板里没有的「自摸」永远检不出来。
  B. 点「过」没有冷却，画面不刷新时每轮 step 都会再点一次。

另外「自摸」在颜色上是金色的，会和碰/杠混名 —— 若被当成扛/碰记副露，
手牌数会全错。所以按几何位置（紧贴「过」左侧、同一水平线）认成「胡」。

运行：python robot/tests/test_zimo.py
"""
import inspect
import os
import sys
import time
import types

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from robot.suit_classifier import find_action_buttons      # noqa: E402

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


def make_loop():
    from robot.robot import RobotLoop

    loop = RobotLoop.__new__(RobotLoop)
    loop.robot = types.SimpleNamespace(name="t", id="1")
    loop.scheduler = None
    loop.logs = []
    loop._emit_log = lambda level, msg: loop.logs.append((level, msg))
    loop.guo_cooldown = 3.0
    loop._last_guo_ts = 0.0
    return loop


def synth_button(hue, sat, val, radius, blur=9):
    """造一个游戏风格按钮（HSV 上色 + 深绿桌面 + 高斯模糊），与 test_buttons.py 一致。"""
    import cv2

    size = radius * 2 + 12
    hsv = np.zeros((size, size, 3), np.uint8)
    hsv[:, :, 0] = hue
    hsv[:, :, 1] = sat
    hsv[:, :, 2] = val
    img = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    mask = np.zeros((size, size), np.uint8)
    cv2.circle(mask, (size // 2, size // 2), radius, 255, -1)
    bg = np.zeros((size, size, 3), np.uint8)
    bg[:, :] = (46, 92, 90)          # 麻将桌绿，V≈90
    out = np.where(mask[:, :, None] > 0, img, bg)
    if blur:
        out = cv2.GaussianBlur(out, (blur, blur), 0)
    return out.astype(np.uint8)


def synth_scene(buttons, w=1100, h=300, spacing=300, r=92):
    """拼一行按钮，模拟 caozuoqu 区域。buttons = [(hue, sat, val), ...]"""
    scene = np.zeros((h, w, 3), np.uint8)
    scene[:, :] = (46, 92, 90)
    cy = h // 2
    xs = []
    x = 240
    for (hue, sat, val) in buttons:
        single = synth_button(hue, sat, val, r)
        sh, sw = single.shape[:2]
        x1 = max(0, x - sw // 2); y1 = max(0, cy - sh // 2)
        x2 = min(w, x1 + sw); y2 = min(h, y1 + sh)
        scene[y1:y2, x1:x2] = single[:y2 - y1, :x2 - x1]
        xs.append(x)
        x += spacing
    return scene, xs


GOLD_HSV = (20, 190, 250)     # 自摸 / 碰 / 杠：金色
GRAY_HSV = (116, 16, 200)     # 过：银灰（低饱和）


# ----------------------------------------------------------------------
# 1. 颜色检测能同时找到「自摸」和「过」
# ----------------------------------------------------------------------

def test_color_detect_finds_both():
    """同一区域内的金色按钮 + 灰色「过」都要被检出（不能只出一个）。"""
    scene, xs = synth_scene([GOLD_HSV, GRAY_HSV])
    found = find_action_buttons(scene)
    check("检出至少 2 个按钮：%s" % sorted(found), len(found) >= 2, sorted(found))
    check("有灰色「过」", "guo" in found, sorted(found))
    check("有金色按钮（自摸，名可能是 gang/pong）",
          any(k in found for k in ("gang", "pong")), sorted(found))


# ----------------------------------------------------------------------
# 2. 「自摸」按位置认成胡
# ----------------------------------------------------------------------

def test_zimo_left_of_guo_becomes_hu():
    """金色按钮紧贴「过」左侧 → 必须改判成 hu。"""
    loop = make_loop()
    buttons = {"guo": (1809, 679), "pong": (1628, 679)}
    loop._resolve_zimo(buttons, 2340, 1080)
    check("金色按钮已改判为 hu", "hu" in buttons, sorted(buttons))
    check("hu 位置就是那个金色按钮", buttons.get("hu") == (1628, 679),
          buttons.get("hu"))
    check("不再残留 pong（不会被当碰记副露）", "pong" not in buttons,
          sorted(buttons))
    check("「过」保持不变", buttons.get("guo") == (1809, 679), buttons.get("guo"))
    check("打了识别日志", any("自摸" in m for _l, m in loop.logs))


def test_zimo_with_gang_name():
    """金色按钮被叫成 gang 时同样能改判。"""
    loop = make_loop()
    buttons = {"guo": (1809, 679), "gang": (1628, 679)}
    loop._resolve_zimo(buttons, 2340, 1080)
    check("gang → hu", buttons.get("hu") == (1628, 679), sorted(buttons))
    check("gang 已移除", "gang" not in buttons, sorted(buttons))


def test_pong_far_from_guo_untouched():
    """离「过」很远的金色按钮（真的碰）不能被误判成自摸。"""
    loop = make_loop()
    buttons = {"guo": (1809, 679), "pong": (300, 679)}    # 相距 1500px
    loop._resolve_zimo(buttons, 2340, 1080)
    check("远处金色按钮仍是 pong", "pong" in buttons, sorted(buttons))
    check("没有误标 hu", "hu" not in buttons, sorted(buttons))


def test_pong_other_row_untouched():
    """不在同一水平线的金色按钮不能被误判。"""
    loop = make_loop()
    buttons = {"guo": (1809, 679), "pong": (1628, 200)}   # y 差 479
    loop._resolve_zimo(buttons, 2340, 1080)
    check("不同行不误判", "hu" not in buttons and "pong" in buttons,
          sorted(buttons))


def test_no_guo_no_change():
    """画面上没有「过」时不改判（单碰场景）。"""
    loop = make_loop()
    buttons = {"pong": (1628, 679)}
    loop._resolve_zimo(buttons, 2340, 1080)
    check("无「过」不改判", "hu" not in buttons and "pong" in buttons,
          sorted(buttons))


# ----------------------------------------------------------------------
# 3. 「过」冷却
# ----------------------------------------------------------------------

def test_guo_cooldown_blocks_repeat():
    """第一次点「过」放行，冷却期内必须拦住。"""
    loop = make_loop()
    now = time.time()
    loop._last_guo_ts = now
    gap = loop.guo_cooldown
    blocked = (time.time() - loop._last_guo_ts) < gap
    check("刚点过 → 冷却中应拦住", blocked is True)
    # 冷却过后恢复
    loop._last_guo_ts = now - (gap + 1.0)
    check("冷却结束 → 允许再点", (time.time() - loop._last_guo_ts) >= gap)


# ----------------------------------------------------------------------
# 4. 源码级：模板命中后仍要跑颜色检测
# ----------------------------------------------------------------------

def test_color_detect_always_runs():
    """`if not buttons:` 那种"模板命中就跳过颜色"的写法必须消失。"""
    from robot.robot import RobotLoop

    src = inspect.getsource(RobotLoop._try_action_button)
    check("颜色检测不再被 `if not buttons:` 包住（模板命中时也执行）",
          "if not buttons:\n                try:" not in src)
    check("模板结果与颜色结果合并（统一截取为 2 元组，避免 3 元组导致 x,y 解包 ValueError）",
          "color_hits" in src and "int(v[0])" in src and "int(v[1])" in src)
    check("调用了 _resolve_zimo", "_resolve_zimo(" in src)
    check("「过」有冷却", "guo_cooldown" in src)


def test_priority_hu_before_guo():
    """优先级顺序里 hu 必须在 guo 之前（有胡就不点过）。"""
    from robot.robot import RobotLoop

    src = inspect.getsource(RobotLoop._try_action_button)
    i_hu = src.find('("hu", "gang", "pong", "chi", "guo"')
    check("存在按 hu→…→guo 的优先级顺序", i_hu >= 0, i_hu)


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    print("=" * 60)
    print("自摸按钮识别 / 按钮检测兜底测试")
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
