# -*- coding: utf-8 -*-
"""配牌码生成器（Python 版，基于 Mj-Project/.cluster/dealer-code.mjs）

牌 ID 编码：花色段号 << 8 | 序号
- 筒: 0x100 + (n-1) → 0x100~0x108
- 条: 0x200 + (n-1) → 0x200~0x208
- 万: 0x300 + (n-1) → 0x300~0x308
- 风: 0x400 + 东=0 南=1 西=2 北=3
- 箭: 0x500 + 中=0 发=1 白=2
- 花: 0x600 + 春夏秋冬梅兰竹菊

手牌描述法：花色字必须写在数字/字牌之前
  "筒1234445667799" → [0x100, 0x101, 0x102, ...]
  "筒123 条456 万789" → 混花
  "风东南西北 箭中发" → 字牌

配牌码格式：0x0100,0x0101,...
顺序：玩家1(庄家) → 玩家2 → ... → 牌堆
牌堆第 1 张 = 庄家下一次摸的牌（复现自摸就把目标牌放这）
"""

import re

# 花色段号
SUITS = {
    "筒": 0x100,
    "条": 0x200,
    "万": 0x300,
    "风": 0x400,
    "箭": 0x500,
    "花": 0x600,
}

# 字牌序号
HONOR = {
    "东": 0, "南": 1, "西": 2, "北": 3,
    "中": 0, "发": 1, "白": 2,
    "春": 0, "夏": 1, "秋": 2, "冬": 3,
    "梅": 4, "兰": 5, "竹": 6, "菊": 7,
}

# 牌池大小
POOL = {"筒": 36, "条": 36, "万": 36, "风": 16, "箭": 12, "花": 8}


def fmt(c: int) -> str:
    """格式化为 4 位十六进制：0x0100"""
    return "0x" + c.to_bytes(2, "big").hex().upper()


def parse_spec(spec: str) -> list[int]:
    """解析手牌描述 → 牌 ID 列表
    
    "筒1234445667799" → [0x100, 0x101, 0x102, ...]
    """
    out = []
    suit = None
    for ch in spec:
        if ch in SUITS:
            suit = ch
            continue
        if suit is None:
            raise ValueError(f'缺少花色: "{ch}"（花色字需写在数字/字牌之前）')
        if ch.isdigit() and 1 <= int(ch) <= 9:
            out.append(SUITS[suit] + (int(ch) - 1))
            continue
        if ch in HONOR:
            out.append(SUITS[suit] + HONOR[ch])
            continue
        # 跳过空格和其他字符
        if ch.isspace():
            continue
        raise ValueError(f'无法解析: "{ch}"')
    return out


def build_code(
    hands: list[str],
    draw: str,
    players: int = 2,
    size: int = 13,
    suits: list[str] | None = None,
) -> str:
    """生成配牌码
    
    Args:
        hands: 手牌描述列表，如 ["筒1234445667799", "筒456789"]
        draw: 自摸牌描述，如 "筒5"
        players: 玩家数
        size: 每人手牌数
        suits: 花色列表，如 ["筒", "条"]，默认 2 人用筒+条
    
    Returns:
        配牌码字符串，如 "0x0100,0x0101,..."
    """
    if suits is None:
        if players == 2:
            suits = ["筒", "条"]
        else:
            suits = ["筒", "条", "万"]
    
    # 牌池大小
    pool_size = sum(POOL[s] for s in suits)
    
    # 解析手牌
    parsed_hands = [parse_spec(h) for h in hands]
    parsed_draw = parse_spec(draw)
    
    # 校验张数
    for i, h in enumerate(parsed_hands):
        if len(h) != size:
            raise ValueError(f"玩家{i+1} 手牌 {len(h)} 张，应为 {size} 张（描述 \"{hands[i]}\"）")
    
    # 校验单张≤4
    counts: dict[int, int] = {}
    for c in parsed_hands[0]:
        counts[c] = counts.get(c, 0) + 1
        if counts[c] > 4:
            raise ValueError(f"超出 4 张: {fmt(c)}")
    
    for c in parsed_draw:
        counts[c] = counts.get(c, 0) + 1
        if counts[c] > 4:
            raise ValueError(f"自摸牌超出 4 张: {fmt(c)}")
    
    # 构建码：手牌 + 牌堆
    code_parts = []
    for h in parsed_hands:
        code_parts.extend(fmt(c) for c in h)
    
    # 牌堆：第 1 张是自摸牌
    wall_target = pool_size - players * size
    wall = parsed_draw[:]
    
    # 补满牌堆
    for s in suits:
        base = SUITS[s]
        for seq in range(9):
            while counts.get(base + seq, 0) < 4:
                wall.append(base + seq)
                counts[base + seq] = counts.get(base + seq, 0) + 1
                if len(wall) >= wall_target:
                    break
            if len(wall) >= wall_target:
                break
        if len(wall) >= wall_target:
            break
    
    # 字牌补充
    if len(wall) < wall_target:
        for s in ["风", "箭", "花"]:
            if s not in suits:
                continue
            base = SUITS[s]
            for seq in range(4 if s == "风" else (3 if s == "箭" else 8)):
                max_count = 4 if s != "花" else 1
                while counts.get(base + seq, 0) < max_count:
                    wall.append(base + seq)
                    counts[base + seq] = counts.get(base + seq, 0) + 1
                    if len(wall) >= wall_target:
                        break
                if len(wall) >= wall_target:
                    break
            if len(wall) >= wall_target:
                break
    
    # 截断到目标长度
    wall = wall[:wall_target]
    code_parts.extend(fmt(c) for c in wall)
    
    return ",".join(code_parts)


def parse_hand_description(text: str) -> dict | None:
    """从描述文本中提取手牌信息
    
    支持格式：
    - "筒1234445667799" (13张)
    - "P1=筒123 P2=条456" (多玩家)
    - "手牌：筒1234445667799 自摸：筒5"
    
    Returns:
        {"hands": [...], "draw": "...", "players": N, "size": N} 或 None
    """
    # 尝试匹配 "手牌：XXX 自摸：YYY" 或 "手牌：XXX"
    hand_match = re.search(r'手牌[：:]\s*([\u4e00-\u9fa5\d\s]+?)(?=\s*自摸[：:]|$)', text)
    draw_match = re.search(r'自摸[：:]\s*([\u4e00-\u9fa5\d\s]+)', text)
    
    if hand_match:
        hand_text = hand_match.group(1).strip()
        # 分割多玩家手牌（用 = 或空格分隔）
        if "=" in hand_text:
            # P1=XXX P2=YYY 格式
            parts = re.split(r'\s+', hand_text)
            hands = [p.split("=", 1)[1].strip() for p in parts if "=" in p]
        else:
            # 空格分隔的多玩家手牌
            hands = [h for h in hand_text.split() if h]
        
        if hands:
            players = len(hands)
            # 从第一个手牌推断张数
            try:
                tiles = parse_spec(hands[0])
                size = len(tiles)
            except:
                size = 13
            draw = draw_match.group(1).strip() if draw_match else "筒5"
            return {"hands": hands, "draw": draw, "players": players, "size": size}
    
    # 尝试匹配 "P1=XXX P2=YYY" 格式
    p_match = re.findall(r'P(\d+)\s*=\s*([\u4e00-\u9fa5\d\s]+?)(?=\s+P\d|$)', text)
    if p_match:
        hands = [item[1].strip() for item in p_match]
        players = len(hands)
        size = 13
        draw = draw_match.group(1).strip() if draw_match else "筒5"
        return {"hands": hands, "draw": draw, "players": players, "size": size}
    
    return None


def generate_dealer_code(text: str) -> dict | None:
    """从描述文本生成配牌码
    
    Returns:
        {"code": "0x0100,...", "hands": [...], "draw": "...", "players": N, "size": N} 或 None
    """
    info = parse_hand_description(text)
    if not info:
        return None
    
    try:
        code = build_code(
            hands=info["hands"],
            draw=info["draw"],
            players=info["players"],
            size=info["size"],
        )
        info["code"] = code
        return info
    except Exception as e:
        return None
