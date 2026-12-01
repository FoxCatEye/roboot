# -*- coding: utf-8 -*-
"""回放数据 → 完整脚本生成器。

输入：ReplayResult（meta + steps）+ 模板管理器
输出：Script 对象：
  [0]    bind_role          识别庄家/闲家模拟器并绑定（庄=回放庄家座位；闲1..=其他座位）
  [1..] 建房与配牌流程：创建房间 → 配牌(deal_cards) → 加入 → 关GPS → 准备
  [N..]  局内步骤：#003+ 按 座位X 出牌/摸牌/胡 转 touch/wait
"""
import logging
import re

from services.script_engine import Script, ScriptStep

logger = logging.getLogger(__name__)

# 动作类型：出牌=双击；摸牌=等待（用户选择）
ACT_OUT = "出牌"
ACT_DRAW = "摸牌"
ACT_HU = "胡"

# 建房流程要点的模板名（若存在则生成，否则跳过/占位）
CREATE_TEMPLATES = {
    "game_desk": None,   # 建房桌子模板（占位，由调用方/UI 选择，如 ybmjdesk2/mymjdesk2）
    "join": "join",      # 快速加入
    "gps": "close-gps",  # 关闭GPS弹窗
    "ready": "zhunbei",  # 准备
}

# "复制房间号"按钮模板名（房间内点击后将房号复制到系统剪贴板）
COPY_ROOM_BTN = "fuzhifjh"  # 关键字"复制房间号"


def build_replay_script(result, template_manager, create_desk_template=None,
                        deal_server="http://192.168.31.227:8080",
                        game_type="mj", draw_mode="wait", wait_seconds=None,
                        role_blacklist=(), copy_btn_template=COPY_ROOM_BTN):
    """根据回放数据生成完整建房→胡牌脚本。

    result: ReplayResult
    template_manager: 用于把牌名（如"7筒"）解析为模板名
    create_desk_template: 建房桌子的模板名（None=自动匹配）
    deal_server: 配牌服务地址
    game_type: mj/poker/cp
    wait_seconds: 步骤间默认等待；None=从 app_config 读 ui.default_wait_seconds（默认1）
    draw_mode: 兼容旧逻辑保留；现固定用 draw_card 摸牌识别
    role_blacklist: 忽略的座位号（如不需要操作的观战位）
    """
    if wait_seconds is None:
        try:
            from config.app_config import get as _cfg_get
            v = _cfg_get("ui.default_wait_seconds")
            # 注意：0 是合法值（falsy），必须用 is not None 判断
            wait_seconds = int(v) if v is not None else 1
        except Exception:
            wait_seconds = 1
    meta = result.meta
    steps = []

    # ---- 1) 座位→角色映射：庄家座位 = 庄；其余按座位号升序 = 闲1/闲2... ----
    players = meta.players  # [(seat, name, uid), ...]
    if not players:
        players = []
    banker_seat = meta.banker_seat
    seats_sorted = sorted(players, key=lambda p: p[0])
    role_by_seat = {}
    roles_ordered = []
    non_banker = [p for p in seats_sorted if p[0] != banker_seat and p[0] not in role_blacklist]
    if banker_seat is not None:
        role_by_seat[banker_seat] = "庄"
        roles_ordered.append("庄")
    for i, p in enumerate(non_banker, start=1):
        role_by_seat[p[0]] = f"闲{i}"
        roles_ordered.append(f"闲{i}")

    # ---- 2) 建房与配牌流程 ----
    # 建房桌子模板：自动匹配（传入为 None 时按游戏名匹配）
    if not create_desk_template:
        create_desk_template = match_desk_template(template_manager, meta.game)
    if create_desk_template:
        # 房主创建房间（先用一个模拟器绑定，实际角色待准备后再确认）
        steps.append(ScriptStep(
            "touch", template_name=create_desk_template, emulator_index=1,
            wait_seconds=wait_seconds, note=f"房主创建房间（{create_desk_template}）"))
    # 获取新房间号：点击"复制房间号"按钮 → 读 Windows 剪贴板 → 存入变量 room_id
    steps.append(ScriptStep(
        "get_room_id", template_name=copy_btn_template, emulator_index=1,
        context_var="room_id", wait_seconds=wait_seconds,
        note="复制房间号（剪贴板）",
        payload={"copy_template": copy_btn_template} if copy_btn_template else None))
    # 配牌：用 OCR 识别的新房间号，把回放牌库配置进该房间
    deal_host = deal_server.replace("http://", "").replace("/", "")
    steps.append(ScriptStep(
        "deal_cards",
        template_name="@room_id",
        wait_seconds=wait_seconds,
        note="按回放牌库调配本局牌局",
        payload={
            "room_id": "@room_id",
            "cards": meta.cards_hex,
            "host": deal_host,
        },
    ))
    # 闲家加入
    if create_desk_template:
        steps.append(ScriptStep(
            "touch", template_name="join", emulator_index=2,
            wait_seconds=wait_seconds, note="闲家快速加入"))
    # 关闭GPS弹窗（每个玩家一次）
    steps.append(ScriptStep(
        "touch", template_name="close-gps", emulator_index=1,
        wait_seconds=wait_seconds, note="关闭GPS弹窗"))
    if create_desk_template:
        steps.append(ScriptStep(
            "touch", template_name="close-gps", emulator_index=2,
            wait_seconds=wait_seconds, note="关闭GPS弹窗"))
    # 准备（两个玩家都准备后，庄闲才通过界面显示确定）
    steps.append(ScriptStep(
        "touch", template_name="zhunbei", emulator_index=1,
        wait_seconds=wait_seconds, note="玩家1准备"))
    if create_desk_template:
        steps.append(ScriptStep(
            "touch", template_name="zhunbei", emulator_index=2,
            wait_seconds=wait_seconds, note="玩家2准备"))

    # ---- 3) 准备完成后，确定庄闲角色并绑定 ----
    # 庄家和闲家是在所有玩家准备完成后才能确定的（界面显示"庄"标识）
    if roles_ordered:
        steps.append(ScriptStep(
            "bind_role", template_name="庄", role_names=roles_ordered,
            wait_seconds=wait_seconds, note="识别庄家/闲家所在模拟器并绑定"))

    # ---- 4) 局内步骤：#003 起 ----
    build_steps = append_round_steps(steps, result, template_manager,
                                     role_by_seat, draw_mode, wait_seconds)

    return Script("回放_" + str(meta.uid), steps, "")


def match_desk_template(template_manager, game=""):
    """按回放游戏名自动匹配建房桌子模板。

    规则：模板 keyword 与游戏名做"有效公共子串"匹配——
    公共子串必须包含至少一个非通用字符（麻/将/桌/子/牌/数字人等为通用字），
    以消除"麻将2人"这类通用片段造成的误匹配（如 宜宾麻将2人 应匹配 ybmjdesk2，
    而非 xzmjdesk2）。
    """
    game = game or ""
    if not game:
        return None
    exclude = {"join", "close-gps", "zhunbei", "zhuang", "hu",
               "shenqingjiesan", "jixuyouxi", "bupiao", "piao", "guo"}
    best = None
    best_score = 0
    for t in template_manager.list_templates():
        name = t.get("name", "")
        if name in exclude:
            continue
        kw = (t.get("keyword", "") or name).strip()
        if not kw:
            continue
        common = _common_substr_score(kw, game)
        # 人数匹配加权（keyword 与 game 都含 2人/3人/4人 时加分）
        people = 0
        if ("2人" in kw and "2人" in game) or ("4人" in kw and "4人" in game):
            people = 3
        score = common + people
        if score > best_score:
            best_score = score
            best = name
    return best


# 通用字符（不参与有效的专有词匹配）
_COMMON_CHARS = set("麻将桌子牌房间人0123456789")


def _common_substr_score(a, b):
    """最长"含非通用字符"公共子串长度，作为匹配评分。

    仅统计包含至少一个非通用字符的公共子串；纯通用片段（如"麻将"、"2人"）记 0。
    """
    a, b = a or "", b or ""
    max_len = 0
    for i in range(len(a)):
        for j in range(len(b)):
            k = 0
            has_specific = False
            while (i + k < len(a) and j + k < len(b)
                   and a[i + k] == b[j + k]):
                if a[i + k] not in _COMMON_CHARS:
                    has_specific = True
                k += 1
            if k > max_len and has_specific:
                max_len = k
    return max_len


def append_round_steps(steps, result, template_manager, role_by_seat,
                       draw_mode="wait", wait_seconds=1):
    """把回放步骤（#003 起）转成脚本步骤，追加到 steps。"""
    meta = result.meta
    for st in result.steps:
        text = st.text or ""
        m = re.match(r'#\d+\s*step=\d+\s*座位(\d+)\s+\S+\s+(\S+)\s*(.*)', text)
        if not m:
            continue
        seat = int(m.group(1))
        action = m.group(2)
        rest = m.group(3)
        role = role_by_seat.get(seat)
        if role is None:
            continue  # 黑名单座位不操作

        if action == ACT_OUT:
            # 出牌：解析牌名（rest 如 "7筒" / "6条" / "9万"）
            card = rest.strip()
            tname = resolve_card_template(card, template_manager)
            if tname:
                steps.append(ScriptStep(
                    "touch", template_name=tname, emulator_index="@" + role,
                    click_count=2, wait_seconds=wait_seconds,
                    note=f"「{role}」出牌 {card}",
                    payload={"region": "出牌"}))
            else:
                steps.append(ScriptStep(
                    "wait", wait_seconds=wait_seconds,
                    note=f"「{role}」出牌 {card}（未找到{card}模板，仅等待）"))
        elif action == ACT_DRAW:
            card = rest.strip()
            tname = resolve_card_template(card, template_manager)
            if tname:
                # 摸牌识别：统一在摸牌区域找牌，找到则摸牌成功；找不到自动点"过"再找最多3次。
                # draw_mode 仅作兼容保留：即使选择"等待"，也走 draw_card 走摸牌区检查
                # （点"过"+等=等待的更稳健实现）。模板未找到时退回 wait。
                steps.append(ScriptStep(
                    "draw_card", template_name=tname, emulator_index="@" + role,
                    wait_seconds=wait_seconds,
                    note=f"「{role}」摸牌 {card}（摸牌区域识别）"))
            else:
                steps.append(ScriptStep(
                    "wait", wait_seconds=wait_seconds,
                    note=f"「{role}」摸牌 {card}（未找到{card}模板，仅等待）"))
        elif action == ACT_HU or any(k in (action + rest) for k in ("胡", "自摸", "点炮")):
            # 胡/自摸/点炮：点击"hu"模板（关键字"胡、自摸、点炮"）
            steps.append(ScriptStep(
                "touch", template_name="hu", emulator_index="@" + role,
                click_count=1, wait_seconds=wait_seconds,
                note=f"「{role}」胡牌 {rest.strip()}（点击 hu）"))
        # 其他（开局/发牌/小局结束等）跳过
    return steps


def resolve_card_template(card, template_manager):
    """把牌名（如"7筒"）解析为模板名。先按关键字查，找不到返回 None。"""
    if not card:
        return None
    found = template_manager.search_in_text(card)
    if found:
        # search_in_text 返回 {模板name: info}；选最匹配（名字长度最长）
        return max(found.keys(), key=lambda n: len(n))
    return None