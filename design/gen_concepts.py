# -*- coding: utf-8 -*-
"""4 套科幻风界面方案概念图（回放脚本生成器界面线框）。
输出 4 张 PNG 到 design/，一次生成全部。
"""
import cv2
import numpy as np
import os
from PIL import Image, ImageDraw, ImageFont

OUT = os.path.dirname(os.path.abspath(__file__))
os.makedirs(OUT, exist_ok=True)

W, H = 1280, 800


def hex_rgb(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))


def find_font(size):
    for cand in [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc",
                 r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\Deng.ttf"]:
        if os.path.exists(cand):
            try:
                return ImageFont.truetype(cand, size)
            except Exception:
                continue
    return ImageFont.load_default()


# ---- 画布基座：每张图的通用界面线框 ----
def make_canvas(bg, accent, accent2, title, subtitle, card_alpha=0.06):
    img = np.full((H, W, 3), hex_rgb(bg), dtype=np.uint8)
    pil = Image.fromarray(img).convert("RGBA")
    draw = ImageDraw.Draw(pil)

    f_title = find_font(26)
    f_sub = find_font(14)
    f_label = find_font(15)
    f_text = find_font(13)
    f_small = find_font(12)
    f_tag = find_font(12)

    a1 = hex_rgb(accent)
    a2 = hex_rgb(accent2)
    txt = (230, 230, 235)
    dim = (150, 152, 165)

    # 顶部标题条
    draw.text((40, 26), title, font=f_title, fill=hex_rgb(accent))
    draw.text((42, 64), subtitle, font=f_sub, fill=dim)
    # 顶部右侧状态
    draw.rounded_rectangle((980, 30, 1240, 58), radius=6,
                           outline=a1, width=1, fill=a1 + (28,))
    draw.text((1000, 38), "3 台模拟器已连接  ●  模板 43", font=f_small, fill=hex_rgb(accent))

    # 左侧参数面板
    draw.rounded_rectangle((40, 96, 470, 700), radius=10,
                           outline=a1, width=1, fill=a1 + (int(255 * card_alpha),))
    draw.text((58, 116), "脚本参数", font=f_label, fill=hex_rgb(accent2))

    rows = ["脚本名称", "脚本类型", "回放码", "服务器", "游戏", "提交服务器"]
    y = 150
    for i, name in enumerate(rows):
        draw.text((60, y), name, font=f_label, fill=hex_rgb(accent2))
        if name == "脚本类型":
            draw.rounded_rectangle((190, y-4, 320, y+22), radius=4, outline=a1, width=1, fill=a1 + (20,))
            draw.text((200, y), "普通脚本  ●", font=f_small, fill=txt)
            draw.rounded_rectangle((330, y-4, 450, y+22), radius=4, outline=a1, width=1, fill=a1 + (40,))
            draw.text((340, y), "回放脚本", font=f_small, fill=hex_rgb(accent))
        else:
            draw.rounded_rectangle((190, y-4, 452, y+22), radius=4, outline=a1, width=1, fill=(0,0,0,80))
            draw.text((200, y), "回放_10003208" if name == "脚本名称" else
                      ("192.168.31.227" if name == "提交服务器" else
                       ("测试服  ▼" if name == "服务器" else
                        ("麻将  ▼" if name == "游戏" else "10003208"))),
                      font=f_small, fill=txt if name in ("脚本名称", "提交服务器") else hex_rgb(accent))
        y += 42

    # 操作描述
    draw.text((60, y), "操作描述（回放分析自动填入）", font=f_label, fill=hex_rgb(accent2))
    y += 26
    draw.rounded_rectangle((60, y, 452, y+110), radius=6, outline=a1, width=1, fill=(0,0,0,60))
    desc_lines = ["#003 step=1  座位1 七三七 出牌 7筒",
                  "#004 step=2  座位0 啊士大夫 摸牌 6条",
                  "#005 step=2  座位0 啊士大夫 出牌 9条",
                  "#012 step=5  座位0 啊士大夫 胡 炮胡 1筒"]
    dy = y + 14
    for ln in desc_lines:
        draw.text((72, dy), ln, font=f_small, fill=dim)
        dy += 22
    # 生成按钮
    draw.rounded_rectangle((330, y+126, 452, y+156), radius=6, fill=hex_rgb(accent2), outline=hex_rgb(accent2))
    draw.text((358, y+131), "生成脚本", font=f_text, fill=(10,10,18))

    # 右侧步骤预览
    draw.rounded_rectangle((490, 96, 1240, 700), radius=10,
                           outline=a1, width=1, fill=a1 + (int(255 * card_alpha),))
    draw.text((508, 116), "步骤预览", font=f_label, fill=hex_rgb(accent2))
    cols = ["#", "动作", "描述", "模板", "等待", "模拟器"]
    x0 = 508
    widths = [36, 90, 320, 70, 52, 70]
    for c, wd in zip(cols, widths):
        draw.text((x0, 148), c, font=f_small, fill=hex_rgb(accent2))
        x0 += wd
    steps = [
        ("1", "deal_cards", "按回放牌库调配本局牌局", "201300", "0", "—"),
        ("2", "bind_role", "识别庄家/闲家所在模拟器并绑定", "庄→闲1", "1", "all"),
        ("3", "touch", "「庄」出牌 7筒", "7tong", "1", "@庄"),
        ("4", "draw_card", "「闲1」摸牌 8条（摸牌区域识别）", "8tiao", "1", "@闲1"),
        ("5", "touch", "「闲1」出牌 8条", "8tiao", "1", "@闲1"),
        ("6", "draw_card", "「庄」摸牌 3筒（摸牌区域识别）", "3tong", "1", "@庄"),
        ("7", "touch", "「庄」出牌 3筒", "3tong", "1", "@庄"),
    ]
    y = 176
    for s in steps:
        x0 = 508
        for i, (val, wd) in enumerate(zip(s, widths)):
            color = hex_rgb(accent) if i == 1 else (txt if i == 2 else dim)
            draw.text((x0, y), val, font=f_small, fill=color)
            x0 += wd
        y += 28

    # JSON 区
    draw.text((508, y+6), "JSON（可编辑）", font=f_label, fill=hex_rgb(accent2))
    draw.rounded_rectangle((508, y+30, 1220, y+90), radius=6, outline=a1, width=1, fill=(0,0,0,60))
    draw.text((520, y+42), '{ "name": "回放_10003208", "script_type": "replay", "steps": [ ... ] }',
              font=f_small, fill=dim)

    # 底部状态栏
    draw.text((40, 720), "STATE: IDLE    •    REPLAY: 10003208 / 四川血战2人    •    v1.4.1",
              font=f_small, fill=dim)

    # 风格徽章（右下角）
    badge_y = 748
    draw.rounded_rectangle((W-240, badge_y-4, W-40, badge_y+24), radius=6,
                           outline=a2, width=1, fill=a2 + (30,))
    draw.text((W-228, badge_y), "风格概念图  v1.4.1", font=f_small, fill=hex_rgb(accent))

    out = pil.convert("RGB")
    return np.array(out)


PLANS = [
    ("方案1_赛博朋克", "#00f0ff", "#ff003c",
     "#0a0a0f", "回放脚本生成器", "Cyberpunk Neon — 深黑底 / 青·品红霓虹 / 扫描线"),
    ("方案2_全息HUD", "#00d4ff", "#5eb3ff",
     "#0a1428", "回放脚本生成器", "Holographic HUD — 深蓝 / 玻璃面板 / 流动边框"),
    ("方案3_极简太空", "#a8b4ff", "#5e6dff",
     "#050714", "回放脚本生成器", "Minimal Space — 深空 / 单色高光 / 几何星点"),
    ("方案4_机甲终端", "#ffb800", "#00ff9c",
     "#1a1d21", "回放脚本生成器", "Mecha Terminal — 金属灰 / 等宽 / 扫描"),
]

for name, a1, a2, bg, title, sub in PLANS:
    img = make_canvas(bg, a1, a2, title, sub)
    path = os.path.join(OUT, name + ".png")
    cv2.imwrite(path, img)
    print("wrote:", path)
print("\nALL DONE")
