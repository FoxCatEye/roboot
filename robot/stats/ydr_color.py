# -*- coding: utf-8 -*-
"""幺地人：可起/可偷的「高亮 vs 置灰」像素判定（用户 11-19）。

## 为什么需要像素判定

实测发现：
  · `operate/qi/normal` 的 Poco 属性在「可起」和「不可起」时**完全相同**
    （`texture='ydr_icon_qi'`、`visible=True`、`clickable=False`）
  · 区别只在**渲染出来的颜色**：银灰(置灰) vs 金色/彩色(高亮)

所以只能截图后分析按钮区域的**颜色饱和度**。

## 实测数据（2340x1080，按钮 279x190）

| 按钮 | 亮部平均 RGB | 饱和度 | 含义 |
|---|---|---|---|
| 起（银灰）| (202,202,202) | **0%** | 置灰不可用 |
| 扣（金）| (247,212,97) | 61% | 高亮可用 |
| 过（蓝）| (115,207,235) | 51% | 高亮可用 |

**判定规则**：取按钮区域的亮部像素（亮度>140），计算平均色的饱和度：
  · 饱和度 < 25%  → 灰（不可用）
  · 饱和度 >= 25% → 彩色（可用）
"""
from typing import Optional, Tuple


def _load_rgb(path: str):
    """加载图片为 RGB。"""
    from PIL import Image
    im = Image.open(path)
    return im.convert("RGB")


def button_is_gray(image_path: str, center: Tuple[int, int],
                   size: Tuple[int, int] = (279, 190),
                   bright_threshold: int = 140,
                   sat_threshold: float = 25.0) -> Optional[dict]:
    """判定按钮是否为灰色（置灰不可用）。

    Args:
        image_path: 截图路径
        center: 按钮中心 (x, y)（设备像素）
        size: 按钮尺寸 (w, h)
        bright_threshold: 只统计亮度超过此值的像素（排除深色背景）
        sat_threshold: 饱和度阈值（低于此值判为灰）

    Returns:
        {"gray": bool|None, "sat": float, "rgb": (r,g,b),
         "bright_ratio": float, "reason": str}
        gray=None 表示无法判定（图片打不开/无亮像素）
    """
    out = {"gray": None, "sat": 0.0, "rgb": (0, 0, 0),
           "bright_ratio": 0.0, "reason": ""}
    try:
        im = _load_rgb(image_path)
        W, H = im.size
        cx, cy = int(center[0]), int(center[1])
        w, h = int(size[0]), int(size[1])
        x0 = max(0, cx - w // 2)
        y0 = max(0, cy - h // 2)
        x1 = min(W, cx + w // 2)
        y1 = min(H, cy + h // 2)
        if x1 <= x0 or y1 <= y0:
            out["reason"] = "按钮区域超出图片范围"
            return out

        box = im.crop((x0, y0, x1, y1))
        try:
            px = list(box.get_flattened_data())
        except Exception:
            px = list(box.getdata())

        n = len(px)
        if n == 0:
            out["reason"] = "区域内无像素"
            return out

        # 只取亮部（排除深色桌面背景）
        bright = [p for p in px
                  if (int(p[0]) + int(p[1]) + int(p[2])) / 3.0 > bright_threshold]
        out["bright_ratio"] = len(bright) * 100.0 / n
        if not bright:
            # 整个区域都很暗 → 可能按钮不存在/被遮挡
            out["reason"] = "无亮部像素（按钮可能不存在）"
            return out

        bn = len(bright)
        r = sum(int(p[0]) for p in bright) / bn
        g = sum(int(p[1]) for p in bright) / bn
        b = sum(int(p[2]) for p in bright) / bn
        mx = max(r, g, b)
        mn = min(r, g, b)
        sat = ((mx - mn) / mx * 100.0) if mx > 0 else 0.0

        out["rgb"] = (round(r), round(g), round(b))
        out["sat"] = round(sat, 1)
        out["gray"] = bool(sat < sat_threshold)
        out["reason"] = ("饱和度 %.1f%% %s 阈值 %.0f%% → %s"
                         % (sat, "<" if sat < sat_threshold else ">=",
                            sat_threshold, "灰色(不可用)" if out["gray"]
                            else "彩色(可用)"))
        return out
    except Exception as e:
        out["reason"] = "判定异常：%s" % e
        return out
