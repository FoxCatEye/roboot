# -*- coding: utf-8 -*-
"""Poco 游戏流程提供者：用 Poco 控件树识别/点击，替代识图模式。

用户需求（11-09）：切换到 Poco 模式后保持游戏流程不变（出牌/操作/准备/结算/邀请），
不依赖截图识图。所有状态判断与点击都用 Poco 控件（Dump 控件树）完成。

控件路径（中文名，用户提供）：
  手牌区: 画布/面板区/麻将牌桌/内容区/房间面板管理/房间面板/游戏/Hand/下方/Hands
  操作区: .../游戏/Operate/下方
  小局结算: .../OverPanel/内容区/Btns
  邀请弹窗: 画布/面板区/RoomInvitePanel/Contens/Item/InBtns
  准备: .../Waits/Btns
  请出牌文字: .../游戏/Tips/内容区
  已准备: .../Waits/States/下方/State
"""
from __future__ import annotations

import logging
import re
import time

from typing import Any, Dict, List, Optional, Tuple

from robot.poco_client import (
    PocoClient, _cn_word, extract_hand_nodes, _code_from_text,
)

logger = logging.getLogger(__name__)

# 隐藏 Windows 下 adb 子进程的控制台黑窗（用户 11-16）
import subprocess as _subprocess
import sys as _sys
from robot.stats import ydr_cards as _ydrC
_NO_WINDOW = (getattr(_subprocess, "CREATE_NO_WINDOW", 0)
              if _sys.platform == "win32" else 0)


# 手牌码 → kind 编码（万0-8, 条9-17, 筒18-26）
_SUIT_OFFSET = {"万": 0, "条": 9, "筒": 18}


def code_to_kind(code: str) -> Optional[int]:
    """'1万'→0, '5条'→13, '3筒'→20；无法解析返回 None。"""
    if not code:
        return None
    code = code.strip()
    for i, ch in enumerate(code):
        if ch in _SUIT_OFFSET:
            num = code[:i]
            if num.isdigit():
                n = int(num)
                if 1 <= n <= 9:
                    return _SUIT_OFFSET[ch] + n - 1
    return None


class PocoGameProvider:
    """Poco 模式的识别/点击提供者（替代识图）。"""

    PATHS = {
        "hand": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                 "房间面板", "游戏", "Hand", "下方", "Hands"],
        "operate": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                    "房间面板", "游戏", "Operate", "下方"],
        "over": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                 "房间面板", "OverPanel", "内容区", "Btns"],
        "invite": ["画布", "面板区", "RoomInvitePanel", "Contens", "Item", "InBtns"],
        "ready": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                  "房间面板", "Waits", "Btns"],
        "turn_tip": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                     "房间面板", "游戏", "Tips", "内容区"],
        # **兼容旧路径**（部分版本有 StatesTop 层）：主路径优先，
        # is_turn_prompt 里若主路径没命中会再试这个（见 _turn_tip_paths）。
        "turn_tip_alt": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                         "房间面板", "游戏", "StatesTop", "Tips", "内容区"],
        "ready_state": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                        "房间面板", "Waits", "States", "下方", "State"],
        "mo_card": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                    "房间面板", "游戏", "Hand", "下方", "Hands", "MoCard"],
        "fix_card": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                     "房间面板", "游戏", "Hand", "下方", "FixCard"],
        # 牌堆剩余牌数（用户 11-10：牌堆在 .../房间面板/桌面朝向/牌数）
        "deck": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                 "房间面板", "桌面朝向", "牌数"],
        # 大局结算（用户 11-10：再来一局按钮在 AllOverPanel/内容区/Btns/BtnNext，
        # Poco 节点名是 BtnNext，无文本"再来一局"，关键词匹配不到）
        "over_all": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                     "房间面板", "AllOverPanel", "内容区", "Btns"],
        # 换三张界面（用户 11-11：.../游戏/Rules/HuanSanZhang/Ok/图片）
        "huan_sanzhang": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                          "房间面板", "游戏", "Rules", "HuanSanZhang"],
        # 换三张的**进度状态**（用户 11-16）：
        #   State 下挂 Down/Left/Right 三个子节点，
        #   texture 为中文 '已换牌' / '未换牌' → 各玩家是否完成换牌。
        "huan_sanzhang_state": ["画布", "面板区", "麻将牌桌", "内容区",
                                "房间面板管理", "房间面板", "游戏", "Rules",
                                "HuanSanZhang", "State"],
        # 定缺界面（用户 11-11：.../游戏/Rules/DingQue/Ding）
        "dingque": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                    "房间面板", "游戏", "Rules", "DingQue"],
        # ===== 麻将庄家标记（用户 12-01 提供）=====
        # 路径：房间面板/Heads/{方位}/GameStates/States/Zhuang
        #   下方 = 自己视角   → 该节点存在 = 本机是庄家
        #   左方 = 庄家下家视角 → 该节点存在 = 庄家在我的左方
        #                          → 本机是庄家下家
        #   上方 = 庄家对家视角 → 本机是庄家对家
        #   右方 = 庄家上家视角 → 本机是庄家上家
        "mj_zhuang_down": ["画布", "面板区", "麻将牌桌", "内容区",
                           "房间面板管理", "房间面板", "Heads", "下方",
                           "GameStates", "States", "Zhuang"],
        "mj_zhuang_left": ["画布", "面板区", "麻将牌桌", "内容区",
                           "房间面板管理", "房间面板", "Heads", "左方",
                           "GameStates", "States", "Zhuang"],
        "mj_zhuang_up": ["画布", "面板区", "麻将牌桌", "内容区",
                         "房间面板管理", "房间面板", "Heads", "上方",
                         "GameStates", "States", "Zhuang"],
        "mj_zhuang_right": ["画布", "面板区", "麻将牌桌", "内容区",
                            "房间面板管理", "房间面板", "Heads", "右方",
                            "GameStates", "States", "Zhuang"],
        # 番鸡按钮（用户 11-12 实测确认）：节点名 `Fanji`，
        # 是「房间面板」的**直接子节点**（与 Game / Desk / Tops 平级），
        # clickable=True，pos=(0.7523, 0.62) → 屏幕 (1760, 669)。
        # 綦江麻将胡牌后出现，必须先点它才进小局结算。
        "fanji": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                  "房间面板", "Fanji"],
        # 报听/报叫按钮（用户 11-12 提供）：节点名 `BaoJiao2`，
        # 在操作区 `游戏/Operate/下方` 下。荣昌麻将系列专属，
        # 未报听时点它；报听后只查杠/胡，不主动出牌。
        "baojiao": ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                    "房间面板", "游戏", "Operate", "下方", "BaoJiao2"],
        # ===== 跑得快（扑克，用户 11-12 提供路径）=====
        # 手牌：.../game/hands/down/single/bar_N/card
        #       纹理是双字符编码 <花色><点数>，如 "ha"=A♠ "RQ"=Q♥ "F4"=4♦
        #       花色：h=黑桃♠ R=红桃♥ F=方块♦ M=梅花♣
        #       点数：A K Q J T(10) 9..2
        # **本机定缺标记**（用户 11-16 提供）：
        #   .../房间面板/Heads/下方/GameStates/States/Que
        #   texture 字段直接是中文：'万' / '条' / '筒'
        # 用于**中途启动**时补读定缺（错过定缺阶段的机器人靠它恢复）。
        "dingque_state": ["画布", "面板区", "麻将牌桌", "内容区",
                          "房间面板管理", "房间面板", "Heads", "下方",
                          "GameStates", "States", "Que"],
        "pdk_hand": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                     "hands", "down", "single"],
        # ================= 幺地人（长牌，用户 11-17）=================
        # 手牌：`bar_N/single_1/bar_M/card`，card.payload.texture = 编号 1~21
        "ydr_hand": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                     "hand", "loc0", "hand", "single"],
        # 准备按钮（用户提供）
        "ydr_ready": ["画布", "面板区", "YDRRoomPanel", "内容区", "wait",
                      "WaitCommon", "ready", "文本(TMP)_2"],
        # 「过」按钮（用户提供）：依次询问，需计数判断全员是否都点过
        "ydr_guo": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                    "operate", "guo", "normal"],
        # 界面坨数（**注意：这是副露区坨数，不是理论坨数**，仅供参考）
        "ydr_tuoshu": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                       "tuoshu", "text"],
        # **庄家标记**（用户 11-17 提供）：
        #   该路径有节点 = 本机是庄家；无节点 = 闲家。
        #   identity/{down,left,right} 各自有 banker，按玩家位置区分。
        "ydr_banker": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                       "identity", "down", "button", "banker", "normal"],
        # ===== 起牌 / 偷牌 / 出牌阶段（用户 11-19 流程图）=====
        # 阶段标志：起牌阶段、偷牌阶段都靠这个节点存在来判断
        "ydr_stage": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                      "stage", "img"],
        # 【起】按钮（可起时高亮，不可起时置灰）
        "ydr_qi": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                   "operate", "qi", "normal"],
        # 【偷】按钮（可偷时高亮）
        "ydr_tou": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                    "operate", "tou", "normal"],
        # ===== 游戏中操作按钮（用户 11-20）=====
        # 同一玩家最多同时出现：胡、碰、吃、过（吐/杀不与碰同现）
        "ydr_hu": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                   "operate", "hu", "normal"],
        "ydr_tuhuo": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                      "operate", "tu", "normal"],
        "ydr_sha": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                    "operate", "sha", "normal"],
        "ydr_pong": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                     "operate", "pong", "normal"],
        "ydr_chi": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                    "operate", "chi", "normal"],
        # **碰牌区**（用户 11-20 提供路径）：本机/下家/上家
        "ydr_meld0": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                      "hand", "loc0", "fixed", "group"],
        "ydr_meld1": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                      "hand", "loc1", "fixed", "group"],
        "ydr_meld2": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                      "hand", "loc2", "fixed", "group"],
        # **牌桌区**（摸出来没人要的牌 → 绝张判断）
        "ydr_desk": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                     "disable"],
        # **摸牌/打牌区**（用户 11-20 提供路径）：本家/下家/上家
        # 被吃/碰/杀/吐的目标牌就在这里（最新打出的）
        "ydr_playcard0": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                          "hand", "playcardviews", "loc0", "playcardview",
                          "card"],
        "ydr_playcard1": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                          "hand", "playcardviews", "loc1", "playcardview",
                          "card"],
        # **loc2 → loc3**（用户 12-09）：实测 playcardviews 的子节点只有
        # ['loc1', 'loc0', 'loc3']，**没有 loc2** → 上家出牌的位置是 loc3。
        "ydr_playcard2": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                          "hand", "playcardviews", "loc3", "playcardview",
                          "card"],
        # **吃二级选择**（用户 11-20）：点【吃】后弹出的组合选择
        "ydr_chowview": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                         "chowview"],
        "ydr_chow_left": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                          "chowview", "left"],
        "ydr_chow_right": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                           "chowview", "right"],
        # 出牌标志：游戏中等玩家出牌时，手牌区出现 text_info
        "ydr_play_tip": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                         "hand", "loc0", "text_info"],
        # **扣牌按钮**（用户 12-11）：碰后手牌只剩杀吐牌、无胡按钮时，
        # 点右下角【扣】→ 二次确认弹窗（黄色按钮/Text=确 定）。
        "ydr_koupai": ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                       "koupai"],
        "ydr_alert_confirm": ["画布", "Alert", "面板", "黄色按钮"],
        # **GPS「距离显示」弹窗**（用户 12-16）：跑得快/幺地人都会弹，
        # 盖住牌桌 → 界面未识别、点击落到弹窗上 → 机器人卡死。
        # 实测控件树：画布/面板区/IPGPSPanel/4/Content/Close
        #   Close tex=关闭按钮(通用）  pos=(0.756,0.162)
        "gps_panel": ["画布", "面板区", "IPGPSPanel"],
        "gps_close": ["画布", "面板区", "IPGPSPanel", "4", "Content", "Close"],
        # **麻将 GPS「距离显示」弹窗**（用户 12-30 实测 01:05）：
        #   綦江/荣昌 4 人局里弹窗节点是 `MJRoomPanel/GPS/GpsPanel`
        #   （**不是**跑得快的 IPGPSPanel）→ 原来路径匹配 0 命中 →
        #   弹窗永不关 → 界面未识别、手牌 0 张 → 机器人空转 →
        #   看门狗二级自愈把 loop 停掉（实测 01:06 四台全停）。
        #   弹窗子树里**没有 Close 节点** → 关闭方式 = 点右上角 GPS 切换按钮
        #   （MJRoomPanel/Tops/CommonTops/TopRight/Gps/GPS，clickable=True）。
        "gps_panel_mj": ["画布", "面板区", "麻将牌桌", "内容区",
                         "房间面板管理", "房间面板", "GPS", "GpsPanel"],
        "gps_toggle_mj": ["画布", "面板区", "麻将牌桌", "内容区",
                          "房间面板管理", "房间面板", "Tops", "CommonTops",
                          "TopRight", "Gps", "GPS"],
        # 闲1 / 闲2 的庄家标记（判断谁是庄）
        "ydr_banker_left": ["画布", "面板区", "YDRRoomPanel", "内容区",
                            "gameview", "identity", "left", "button",
                            "banker", "normal"],
        "ydr_banker_right": ["画布", "面板区", "YDRRoomPanel", "内容区",
                             "gameview", "identity", "right", "button",
                             "banker", "normal"],
        # 已准备控件（小局结算准备阶段）
        "ydr_ready_done": ["画布", "面板区", "YDRRoomPanel", "内容区", "wait",
                           "down", "ready"],
        # ===== 结算界面（Ydr 系列，与麻将不同）=====
        # 小局结算【继续】
        "ydr_over_next": ["画布", "面板区", "YdrOverPanel", "内容区", "info",
                          "nextbtn", "img", "文本(TMP)_1"],
        # 大局【进入结算】
        "ydr_over_jiesuan": ["画布", "面板区", "YdrOverPanel", "内容区", "info",
                             "alljiesuan", "img", "文本(TMP)_1"],
        # 再来一局
        "ydr_allover_onegame": ["画布", "面板区", "YdrAllOverPanel", "内容区",
                                "Btns", "OneGame", "text"],
        # 操作区（含提示/不要/时钟/出牌）
        "pdk_operate": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                        "operate"],
        # 问询玩家标志：某玩家被问询时，其 only_ShowCards 下出现 clock
        "pdk_clock": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                      "operate", "only_ShowCards", "clock"],
        # 出牌按钮（**两种互斥状态**，用户 11-12 实测）：
        #   状态A show_Normal     ：接牌状态，有 提示/不要/时钟/出牌
        #   状态B only_ShowCards  ：首出状态，只有 时钟/出牌
        # ===== 跑得快操作区：**三种互斥状态**（用户 11-12 提供完整路径）=====
        #  ① 首出玩家        → only_ShowCards：只有 出牌 / 倒计时
        #  ② 接牌玩家-可接   → show_Normal    ：出牌 / 不要 / 提示 / 倒计时
        #  ③ 接牌玩家-不可接 → only_Pass      ：**只有「要不起」** / 倒计时
        # 状态容器本身在 .../game/operate/<状态> 下。
        "pdk_lead": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                     "operate", "only_ShowCards"],
        "pdk_follow": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                       "operate", "show_Normal"],
        "pdk_pass_only": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                          "operate", "only_Pass"],
        # 首出：出牌 + 倒计时
        "pdk_play": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                     "operate", "only_ShowCards", "showHand", "text"],
        "pdk_lead_clock": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                           "operate", "only_ShowCards", "clock", "time", "text"],
        # 接牌-可接：出牌 / 不要 / 提示 / 倒计时
        "pdk_play_normal": ["画布", "面板区", "PPDKRoomPanel", "内容区",
                            "game", "operate", "show_Normal", "show", "text"],
        "pdk_pass": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                     "operate", "show_Normal", "pass", "text"],
        "pdk_hint": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                     "operate", "show_Normal", "hint", "text"],
        "pdk_follow_clock": ["画布", "面板区", "PPDKRoomPanel", "内容区",
                             "game", "operate", "show_Normal", "clock"],
        # 接牌-不可接：要不起 + 倒计时
        "pdk_cannot": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                       "operate", "only_Pass", "pass", "text"],
        "pdk_pass_clock": ["画布", "面板区", "PPDKRoomPanel", "内容区",
                           "game", "operate", "only_Pass", "clock", "time",
                           "text"],
        # 准备按钮（用户 11-12 提供，**与麻将完全不同**）：
        #   麻将  : .../房间面板/Waits/Btns
        #   跑得快: .../PPDKRoomPanel/内容区/wait/WaitCommon/ready
        # 实测：跑得快界面下麻将 ready 路径节点数=0、
        #       button_center("准备") 返回 None → 点不了准备，流程卡死。
        "pdk_ready": ["画布", "面板区", "PPDKRoomPanel", "内容区", "wait",
                      "WaitCommon", "ready"],
        # ---- 跑得快专用结算/准备（用户 11-12 提供，与麻将完全不同）----
        # 小局结算「继续游戏」：.../PDKOverSinglePanel/内容区/Btns/按钮/Next
        # **末尾必须带 /text**（用户 11-12 给的路径，我当初漏了这一级，
        #  导致"未检测到继续游戏"）。
        "pdk_continue": ["画布", "面板区", "PDKOverSinglePanel", "内容区",
                         "Btns", "按钮", "Next", "text"],
        # 小局结算「返回」（对应麻将的「结算」）：
        "pdk_back": ["画布", "面板区", "PDKOverSinglePanel", "内容区",
                     "Btns", "按钮", "Back", "text"],
        # 大局结算「再来一局」：
        "pdk_again": ["画布", "面板区", "PKAllOverPanel", "内容区",
                      "Btns", "OneGame", "text"],
        # 准备按钮的**可点文本节点**（ready 容器下的文本；实测点击需点它）
        "pdk_ready_text": ["画布", "面板区", "PPDKRoomPanel", "内容区", "wait",
                           "WaitCommon", "ready", "文本(TMP)_2"],
        # GPS 弹窗关闭按钮（所有玩家都要点）：画布/面板区/IPGPSPanel/4/内容区/Close
        "gps_close": ["画布", "面板区", "IPGPSPanel", "4", "内容区", "Close"],
        # ---- 跑得快：对手剩牌数 + 记牌器（用户 11-13 提供路径）----
        # 关键：数值在 payload 的 **"text" 字段**，不是 texture！
        # （Poco 对 UnrealTextField / TextMeshProUGUI 只在 text 里给内容）
        "pdk_status": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                       "playerstatus"],
        "pdk_recorder": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                         "recorder", "content"],
        # ---- 桌面出牌区（用户 11-13）：接牌要按**控件里实际出的牌**判断 ----
        #   .../game/desktop/{left|right|down}/single
        #   每张牌: DeskBar/icon3/{num, color2}
        #     num    = 颜色前缀+点数，如 'hei5' 'hong4'
        #     color2 = 花色，'heitao'=♠ 'meihua'=♣ 'fangkuai'=♦ 'hongtao'=♥
        "pdk_desktop": ["画布", "面板区", "PPDKRoomPanel", "内容区", "game",
                        "desktop"],
    }

    def __init__(self, serial: Optional[str] = None,
                 screenshot_service=None,
                 host: str = "127.0.0.1", port: int = 5001,
                 timeout: float = 3.0):
        self.serial = serial
        self.screenshot_service = screenshot_service
        self.poco = PocoClient(host=host, port=port, timeout=timeout)
        # **_find_by_path 结果缓存**（用户 12-03 性能修复）：
        # key = (root树id, 路径元组)；树重新 dump 后 id 变化自然失效。
        # cProfile 实测：一次 get_snapshot 300+ 次 _find_by_path，
        # 全树 walk 137 万次 → 9~17 秒；缓存后同树同路径只搜一次。
        self._fp_cache = {}
        self._fp_cache_root = None
        self._connected = False
        self._screen_w = 0
        self._screen_h = 0
        self._last_root = None
        # 步骤级 dump 缓存已撤销（用户 12-04）：曾因作用域未正确结束
        # 导致跨 step 复用陈旧控件树 → 请出牌/碰检测不到。
        # 路径缓存 _fp_cache 保留（真正有效的性能优化）。

    # ---------------- 连接 ----------------
    def connect(self) -> Tuple[bool, str]:
        ok, err = self.poco.connect()
        self._connected = bool(ok)
        if ok:
            self._load_screen_size()
            # **屏幕尺寸兜底**（用户 12-11）：尺寸取不到 → 坐标换算会点偏
            # → 点到别的控件 → 牌打不出去 → 无限重复出牌。
            if self._screen_w <= 0 or self._screen_h <= 0:
                self._load_screen_size_fallback()
            if self._screen_w <= 0 or self._screen_h <= 0:
                logger.warning(
                    "[Poco] 屏幕尺寸仍未取到（%dx%d），坐标换算将用默认"
                    "2340x1080 —— 非该分辨率的设备会点偏",
                    self._screen_w, self._screen_h)
            else:
                logger.info("[Poco] 屏幕尺寸 %dx%d（坐标换算基准）",
                            self._screen_w, self._screen_h)
        return (bool(ok), err)

    def _load_screen_size_fallback(self) -> None:
        """**屏幕尺寸兜底**（用户 12-11）：用 `wm size` 取，横屏取 宽>高。

        真实设备分辨率（真机 1212x2616 竖屏 → 游戏渲染 2616x1212），
        与 `screencap` 的 PNG 头一致。

        **不依赖 screenshot_service**（可能为 None）：直接用 adb 路径，
        从 `adb_path` + serial 调 `wm size`。
        """
        _adb = None
        try:
            ss = getattr(self, "screenshot_service", None)
            _adb = getattr(ss, "adb", None) if ss else None
        except Exception:
            _adb = None
        # ① 优先用已注入的 adb（走长驻通道，快）
        if _adb is not None:
            try:
                _run = getattr(_adb, "_run", None)
                if callable(_run):
                    _res = _run("-s %s shell wm size" % self.serial)
                    _out = (str(_res[0] or "") if isinstance(_res, (tuple, list))
                            else str(_res or ""))
                    import re as _re
                    _m = _re.search(r"(\d+)\s*x\s*(\d+)", _out)
                    if _m:
                        _a, _b = int(_m.group(1)), int(_m.group(2))
                        self._screen_w = max(_a, _b)
                        self._screen_h = min(_a, _b)
                        logger.info("[Poco] 屏幕尺寸（wm size）：%dx%d",
                                    self._screen_w, self._screen_h)
                        return
            except Exception as e:
                logger.debug("[Poco] wm size（adb通道）失败：%s", e)
        # ② 兜底：直接用 adb 可执行文件（screenshot_service 为 None 时）
        try:
            _adb_path = getattr(_adb, "adb_path", None) or "adb"
            import subprocess as _sp
            _out = _sp.run(
                [_adb_path, "-s", self.serial, "shell", "wm size"],
                capture_output=True, text=True, timeout=8,
                creationflags=_NO_WINDOW).stdout or ""
            import re as _re
            _m = _re.search(r"(\d+)\s*x\s*(\d+)", _out)
            if _m:
                _a, _b = int(_m.group(1)), int(_m.group(2))
                self._screen_w = max(_a, _b)
                self._screen_h = min(_a, _b)
                logger.info("[Poco] 屏幕尺寸（wm size 直调）：%dx%d",
                            self._screen_w, self._screen_h)
        except Exception as e:
            logger.debug("[Poco] wm size（直调）失败：%s", e)

    def close(self) -> None:
        try:
            self.poco.close()
        except Exception:
            pass
        self._connected = False

    def _load_screen_size(self) -> None:
        """取屏幕尺寸（Poco 归一化坐标 → 像素）。

        **必须用 screencap 的实际分辨率**（用户 11-12 实测三种尺寸不一致）：

            wm size        -> 1080x2340  (物理竖屏，错)
            dumpsys cur=   -> 1920x888   (窗口缩放尺寸，错)
            screencap      -> 2340x1080  <- 正确：Poco/input 的真实坐标系

        实测后果：番鸡按钮 pos=(0.7523, 0.62)，
          按 1920x888 算 -> (1444, 550) 点不中；
          按 2340x1080 算 -> (1760, 669) 点中并成功进入结算。

        实现：只读 PNG **文件头**里的宽高（前 24 字节），
        不传整张图，耗时与 wm size 同一量级。
        """
        try:
            ss = self.screenshot_service
            if not (ss and self.serial):
                return
            adb = getattr(ss, "adb", None)
            if adb is None:
                return
            PNG_SIG = bytes([137, 80, 78, 71, 13, 10, 26, 10])
            # 1) 主路径：screencap 的 PNG 头（与输入坐标系一致）
            #
            # **只读前 24 字节就杀进程**（用户 11-12 提速）：
            # 完整读回一张 PNG 要 3~4 秒（2MB+），只读头部 0.5 秒即可。
            try:
                import subprocess
                import struct
                adb_path = getattr(adb, "adb_path", "adb")
                pr = subprocess.Popen(
                    [adb_path, "-s", self.serial, "exec-out", "screencap", "-p"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=_NO_WINDOW)   # 隐藏黑窗（用户 11-16）
                try:
                    head = pr.stdout.read(24)
                finally:
                    try:
                        pr.kill()
                    except Exception:
                        pass
                if len(head) >= 24 and head[:8] == PNG_SIG:
                    w, h = struct.unpack(">II", head[16:24])
                    if w and h:
                        self._screen_w, self._screen_h = int(w), int(h)
                        logger.info("[Poco] 屏幕尺寸（screencap 头）：%dx%d",
                                    self._screen_w, self._screen_h)
                        return
            except Exception as e:
                logger.debug("[Poco] screencap 取尺寸失败：%s", e)
            # 2) 兜底：raw 截图
            raw = adb.screenshot_raw(self.serial)
            if raw:
                w, h, _, _ = raw
                if w and h:
                    self._screen_w, self._screen_h = int(w), int(h)
                    return            # 3) 最后兜底：wm size（横屏取 宽=max 高=min）
            try:
                _r = getattr(adb, "_run", None)
                _out = ""
                if callable(_r):
                    _res = _r("-s %s shell wm size" % self.serial)
                    _out = (str(_res[0] or "")
                            if isinstance(_res, (tuple, list)) else str(_res or ""))
                if _out:
                    import re as _re
                    _m = _re.search(r"(\d+)\s*x\s*(\d+)", _out)
                    if _m:
                        _a, _b = int(_m.group(1)), int(_m.group(2))
                        self._screen_w = max(_a, _b)
                        self._screen_h = min(_a, _b)
            except Exception:
                pass
        except Exception:
            pass

    def begin_step(self) -> None:
        """**step 边界：开启本 step 的 dump 复用**（用户 12-10）。

        背景：一个 step 里多处各自调 `_dump()`（实测 8~9 次），
        每次都是 200KB 树的网络往返 → 累计 1.5 秒。

        优化：同一 step 内 `_dump()` 复用第一次取到的树。
        - 树在 step 内是"同一时刻的界面"，复用是安全的
        - **step 结束必须调 `end_step()`**，否则下一 step 会用陈旧树
          （用户 12-04 曾因跨 step 缓存陈旧树导致请出牌/碰检测不到）
        """
        self._step_root = None
        self._step_root_valid = True

    def end_step(self) -> None:
        """**step 结束：丢弃本 step 的 dump 缓存**（用户 12-10）。"""
        self._step_root = None
        self._step_root_valid = False

    def invalidate_step_root(self) -> None:
        """**点击后失效 step 缓存**（用户 12-10）。

        点击改变了界面 → 缓存的树已陈旧 → 必须重新 dump，
        否则后续判断会基于旧树（用户 12-04 曾因此导致请出牌检测不到）。
        """
        self._step_root = None

    def _dump(self) -> Optional[dict]:
        """取控件树。

        **step 内复用**（用户 12-10）：同一 step 内多次 dump 复用第一次的树
        （200KB 网络往返 × N 次 → ×1 次）。step 边界由
        `begin_step()` / `end_step()` 控制。

        步骤级 dump 缓存已撤销（用户 12-04）：曾因作用域未结束导致
        跨 step 复用陈旧树 → 请出牌/碰检测不到。
        路径缓存 _fp_cache 仍在（按 root id 失效，真正有效的优化）。

        **计时/计数**（用户 12-10）：dump 是网络往返（200KB 传输 +
        游戏端序列化），一个 step 里多次 dump 会累积成秒级耗时。
        """
        if not self._connected:
            return None
        # **step 内复用**（用户 12-10）
        if getattr(self, "_step_root_valid", False):
            if self._step_root is not None:
                return self._step_root
        _t0 = time.time()
        try:
            self._last_root = self.poco.get_root()
            # 新树 → 清空路径缓存（旧树的结果不再有效）
            self._fp_cache = {}
            self._fp_cache_root = self._last_root
        except Exception:
            return None
        finally:
            _ms = int((time.time() - _t0) * 1000)
            self._dump_count = getattr(self, "_dump_count", 0) + 1
            self._dump_total_ms = getattr(self, "_dump_total_ms", 0) + _ms
            if _ms >= 200:
                logger.warning(
                    "[耗时] Poco dump 单次 %d ms（累计 %d 次 / %d ms）",
                    _ms, self._dump_count, self._dump_total_ms)
            # **调用来源追踪**（用户 12-10）：一个 step 里 dump 了 8 次，
            # 打印调用栈定位是哪几处重复 dump。
            try:
                import traceback as _tb
                _st = _tb.extract_stack()
                _caller = ""
                for _fr in reversed(_st[:-1]):
                    _fn = _fr.filename
                    if _fn.endswith("poco_game_provider.py"):
                        continue
                    _caller = "%s:%d(%s)" % (
                        _fn.split("\\")[-1].split("/")[-1],
                        _fr.lineno, _fr.name)
                    break
                logger.info("[诊断/dump来源] 第%d次 %dms ← %s",
                            self._dump_count, _ms, _caller or "?")
            except Exception:
                pass
        # **缓存到 step 结束**（用户 12-10）
        if getattr(self, "_step_root_valid", False):
            self._step_root = self._last_root
        return self._last_root

    # ---------------- 树遍历 / 路径匹配 ----------------
    def _iter_nodes(self, node: Any) -> List[dict]:
        out: List[dict] = []
        if not isinstance(node, dict):
            return out
        out.append(node)
        for ch in node.get("children") or []:
            if isinstance(ch, dict):
                out.extend(self._iter_nodes(ch))
        return out

    @staticmethod
    def _seg_match(node: dict, seg: str) -> bool:
        payload = node.get("payload") or {}
        name = str(node.get("name") or payload.get("name") or "")
        if name == seg or _cn_word(name) == seg:
            return True
        # 模糊：前缀（Contens 等拼写差异）
        if seg and (name.startswith(seg) or seg.startswith(name)):
            return True
        return False

    def _find_by_path(self, root: dict, path: List[str]) -> List[dict]:
        """按中文路径找所有匹配节点（末段）。

        **结果缓存**（用户 12-03）：同一棵树、同一路径只搜一次。
        key = (root 树 id, 路径元组)。root 被重新 dump 后 id 变化，
        旧缓存全部失效（_dump 里已清）。
        """
        # 缓存命中
        try:
            _rk = id(root) if isinstance(root, dict) else 0
            _ck = (_rk, tuple(path))
            _hit = self._fp_cache.get(_ck)
            if _hit is not None:
                return _hit
        except Exception:
            _ck = None

        results: List[dict] = []
        self._find_by_path_raw(root, path, results)

        # 写缓存（仅当 root 就是当前树的根时才可靠；
        # 子树调用同样安全 —— id 唯一即可）
        if _ck is not None:
            try:
                self._fp_cache[_ck] = results
            except Exception:
                pass
        return results

    def _find_by_path_raw(self, root: dict, path: List[str],
                          results: List[dict]) -> None:
        """原递归实现（无缓存，由 _find_by_path 包一层）。"""
        def walk(node: dict, idx: int) -> None:
            if idx >= len(path) or not isinstance(node, dict):
                return          # 防御：children 里可能有 None（实测崩溃过）
            if self._seg_match(node, path[idx]):
                if idx == len(path) - 1:
                    results.append(node)
                else:
                    for ch in node.get("children") or []:
                        if isinstance(ch, dict):
                            walk(ch, idx + 1)
            else:
                for ch in node.get("children") or []:
                    if isinstance(ch, dict):
                        walk(ch, idx)

        walk(root, 0)
        return results

    # ---------------- 文字 / 坐标 ----------------
    def _node_texts(self, node: dict, depth: int = 2) -> List[str]:
        """收集节点文字（name + 子节点 name/**text**/texture，深度受限）。

        **必须读 `payload["text"]`**（用户 12-16 重大发现）：
        Unity 的 TMPROUGUI 节点 `name` 和 `texture` 都是空的，
        真正内容在 **`payload["text"]`** 里 —— 局数 `0/12`、房间号、
        以及**所有中文按钮字**（准备/同意/加入房间/创建房间…）。
        原来只读 name/texture → 按文字找按钮一个都找不到。

        **必须去掉所有空白**（用户 12-16 实测）：邀请弹窗按钮的文本实际是
        `'同\\t意'`（**TAB** 分隔），只 `replace(" ", "")` 仍然匹配不到 →
        统一用 `re.sub(r"\\s+", "", text)` 去掉**所有**空白再比较。
        """
        out: List[str] = []
        if not isinstance(node, dict):
            return out
        payload = node.get("payload") or {}
        out.append(str(node.get("name") or ""))
        out.append(str(payload.get("name") or ""))
        out.append(str(payload.get("text") or ""))
        out.append(str(payload.get("texture") or ""))
        if depth > 0:
            for ch in node.get("children") or []:
                if isinstance(ch, dict):
                    out.extend(self._node_texts(ch, depth - 1))
        return [re.sub(r"\s+", "", t) for t in out if t]

    def _texts_contain(self, nodes: List[dict], kw: str) -> bool:
        # 关键字同样去空白（`_node_texts()` 返回的文本已经归一）
        _k = re.sub(r"\s+", "", str(kw or ""))
        if not _k:
            return False
        for n in nodes:
            for t in self._node_texts(n):
                if _k in t:
                    return True
        return False

    def _node_center(self, node: dict) -> Optional[Tuple[int, int]]:
        """节点中心坐标（归一化 pos × 屏幕尺寸）。

        **越界钳制**（bug 修复 12-02）：Poco 的 pos 理论上是 0~1，
        但实测有超出（如 pos[0]=1.1 → x=2114 > 屏宽 1920），
        点击会落到屏幕外 → 出牌无效 → 手牌不变 → 反复出牌卡死
        （荣昌幺鸡变 机器人3 频繁卡住）。
        这里把结果钳制到 [0, 屏宽-1] × [0, 屏高-1]，并打日志便于排查。
        """
        payload = node.get("payload") or {}
        pos = payload.get("pos") or []
        if len(pos) >= 2 and self._screen_w > 0 and self._screen_h > 0:
            x = int(pos[0] * self._screen_w)
            y = int(pos[1] * self._screen_h)
            _x0, _y0 = x, y
            # 钳制到屏幕内（右下角留 1px 余量，避免边界外）
            x = max(0, min(x, self._screen_w - 1))
            y = max(0, min(y, self._screen_h - 1))
            if (x, y) != (_x0, _y0):
                logger.warning(
                    "[Poco] 坐标越界已钳制：pos=%s → (%d,%d) 屏幕=%dx%d",
                    pos, x, y, self._screen_w, self._screen_h)
            return (x, y)
        return None

    def _find_button(self, root: dict, keywords: List[str]) -> Optional[dict]:
        """全树找包含关键字文字的按钮节点（优先可点击）。

        **结果缓存**（用户 12-03 性能修复）：同一棵树 + 同一组关键字
        只搜一次。cProfile 实测一次 get_snapshot 调 655 次，
        全树 _node_texts 81 万次占 8.6 秒。
        """
        try:
            _rk = id(root) if isinstance(root, dict) else 0
            _ck = (_rk, tuple(keywords))
            _hit = self._fp_cache.get(_ck)
            if _hit is not None:
                return (_hit or None) if _hit else None
            _miss_key = _ck
        except Exception:
            _ck = None
            _miss_key = None
        best = None
        best_click = False
        # 关键字去空白（文本侧 `_node_texts()` 已归一，两边必须一致）
        _kws = [re.sub(r"\s+", "", str(k or "")) for k in (keywords or [])]
        _kws = [k for k in _kws if k]
        for node in self._iter_nodes(root):
            texts = self._node_texts(node, depth=1)
            if any(any(kw in t for kw in _kws) for t in texts):
                payload = node.get("payload") or {}
                clk = bool(payload.get("clickable"))
                if best is None or (clk and not best_click):
                    best = node
                    best_click = clk
        if _miss_key is not None:
            try:
                # None 也缓存（用 False 标记区别于"未缓存"）
                self._fp_cache[_miss_key] = best if best is not None else False
            except Exception:
                pass
        return best

    def _button_center_by_keywords(self, root: dict,
                                   keywords: List[str]) -> Optional[Tuple[int, int]]:
        node = self._find_button(root, keywords)
        if node is not None:
            return self._node_center(node)
        return None

    # ---------------- 手牌 ----------------
    def _hand_code(self, node: dict) -> Optional[str]:
        texts = []
        def collect(n):
            if not isinstance(n, dict):
                return
            texts.append(str(n.get("name") or ""))
            texts.append(str((n.get("payload") or {}).get("texture") or ""))
            for ch in n.get("children") or []:
                collect(ch)
        collect(node)
        for tx in texts:
            code = _code_from_text(tx)
            if code:
                return code
        return None

    def extract_fix_melds(self, root: Any) -> List[Tuple[int, int]]:
        """从本机 Down/FixCard 识别副露（碰/杠）组。

        副露牌面纹理形如 `结算-玩家-<花色><点数>`（如 结算-玩家-条6），
        每组副露 = FixCard 下一个子节点，内含 3 张（碰）或 4 张（杠）同牌。

        Returns: [(kind, count)]，kind=主牌种，count=组内牌数。
        """
        melds: List[Tuple[int, int]] = []
        fix_nodes = self._find_by_path(root, self.PATHS["fix_card"])
        if not fix_nodes:
            return melds
        for fix in fix_nodes:
            if not isinstance(fix, dict):
                continue
            for grp in fix.get("children") or []:
                if not isinstance(grp, dict):
                    continue
                codes: List[int] = []
                for sub in self._iter_nodes(grp):
                    payload = sub.get("payload") or {}
                    tex = str(payload.get("texture") or "")
                    # 副露牌面：结算-玩家-<花色><点数>（牌堆面）
                    if ("玩家" in tex and ("万" in tex or "条" in tex
                                           or "筒" in tex)):
                        code = _code_from_text(tex)
                        if code:
                            k = code_to_kind(code)
                            if k is not None:
                                codes.append(k)
                if codes:
                    from collections import Counter
                    main = Counter(codes).most_common(1)[0][0]
                    melds.append((main, len(codes)))
        return melds

    def _is_self_hand(self, node: dict) -> bool:
        """判断是否是**本机（自己）**手牌区。

        本机手牌纹理形如 `手牌-<花色>-<点数>`（如 手牌-筒-1），
        且位于屏幕下半；对家/其他玩家手牌纹理是 `手牌N`（无花色）。
        """
        found = []
        def collect(n):
            if not isinstance(n, dict):
                return
            tex = str((n.get("payload") or {}).get("texture") or "")
            if "手牌-万" in tex or "手牌-条" in tex or "手牌-筒" in tex:
                found.append(tex)
            for ch in n.get("children") or []:
                collect(ch)
        collect(node)
        if found:
            # 纹理匹配仍要位置在手牌区（底部）：出牌后牌河 7条 的纹理
            # 同手牌（"手牌-条-7"），会被误认为手牌 → 手牌 14（13 真 +
            # 牌河 1 张），出牌校验"手牌应少 1 张"永远不成立
            # （用户 16:08 出牌 7条 实际成功但校验失败）。
            p = node.get("payload") or {}
            pos = p.get("pos") or []
            if len(pos) >= 2 and self._screen_h > 0:
                return pos[1] > 0.5
            return True
        # 兜底：位置在屏幕下半（本机手牌在底部）
        p = node.get("payload") or {}
        pos = p.get("pos") or []
        if len(pos) >= 2 and self._screen_h > 0:
            return pos[1] > 0.5
        return False

    # ---------------- 识别（替代识图） ----------------
    def is_turn_prompt(self, root: Optional[dict] = None) -> bool:
        import time as _diag_t
        _t0 = _diag_t.time()
        root = root if root is not None else self._dump()
        if not root:
            logger.warning("[诊断/请出牌] dump 为空 → False（Poco 树没取到）")
            return False
        # **结算界面直接返回 False**（bug 修复 12-03 实测 12:42）：
        # 结算面板只**覆盖**牌桌，牌局控件在 Poco 树里仍然 visible=True
        # （见 is_settle_screen 注释）。上一局残留的「请出牌」提示
        # 会被下面的兜底全树搜索误命中 → 机器人1 在结算界面却
        # 判定"已回到牌局" → 提前结束重开局流程 → 卡死在结算界面。
        if self.is_settle_screen(root):
            logger.warning("[诊断/请出牌] is_settle_screen=True → False"
                           "（结算误判？请出牌可见却当结算界面）")
            return False
        tips = self._find_by_path(root, self.PATHS["turn_tip"])
        # **兼容旧路径**（用户 12-04）：主路径（无 StatesTop）没命中时，
        # 试 alt 路径（有 StatesTop），兼容两种游戏版本。
        if not tips and "turn_tip_alt" in self.PATHS:
            tips = self._find_by_path(root, self.PATHS["turn_tip_alt"])
        if tips:
            _hit = self._texts_contain(tips, "请出牌")
            if not _hit:
                _txts = [str(n.get("text") or n.get("name") or "")
                         for n in tips[:5]]
                # **节流**（用户 12-21 实测）：这条是"路径命中但文本不对"的
                # 诊断，正常对局里也会持续出现 → 原来每步 3 条 WARNING，
                # 几小时把 app.log 写到 100MB+、实测 16 万条/10 分钟。
                try:
                    _k = "_tt_diag_ts"
                    _now = time.time()
                    if _now - float(getattr(self, _k, 0.0)) > 30.0:
                        setattr(self, _k, _now)
                        logger.warning(
                            "[诊断/请出牌] turn_tip 路径命中 %d 节点"
                            "但文本不含'请出牌'：%s → False",
                            len(tips), _txts)
                except Exception:
                    pass
            return _hit
        # 兜底：全树找「请出牌」
        _fb = self._button_center_by_keywords(root, ["请出牌"]) is not None
        if not _fb:
            # **关键诊断路径**（用户 12-04）：卡死时"请出牌可见却判 False"
            # 走的就是这条（turn_tip 未命中 + 兜底也未找到）。
            # 用节流 INFO（10s）——既能在 app.log 看到，又不每轮刷屏。
            _now = _diag_t.time()
            _last = getattr(self, "_diag_turnprompt_ts", 0.0)
            if _now - _last > 10.0:
                self._diag_turnprompt_ts = _now
                logger.info("[诊断/请出牌] turn_tip 未命中 + 全树兜底"
                            "也未找到'请出牌' → False（耗时 %.2fs）",
                            _diag_t.time() - _t0)
        return _fb

    # ---- 结算界面：牌桌被覆盖，不做牌张识别（用户 11-10 方案A）----
    _SETTLE_SCREENS = ("settle_continue", "settle_jiesuan",
                       "bigsettle_invite", "bigsettle_noinvite")

    def is_settle_screen(self, root: Optional[dict] = None) -> bool:
        """当前是否处于结算类界面（面板覆盖了牌桌）。

        用户（11-10 讨论）：结算面板只**覆盖**了牌桌，牌张控件在 Poco 树里
        仍然可见（visible=True），会继续被识别成手牌/副露，产生误判
        （实测 14:37「识别到 13 张手牌」、14:55「FixCard 补记副露 0→3」）。

        方案A：结算界面**直接跳过**牌桌牌张识别——被覆盖的牌张自然不参与
        任何判定。Poco 树没有 zIndex/遮挡字段，无法判断单节点是否被遮挡，
        只能按「界面类型」整块跳过。
        """
        try:
            return self.detect_screen_root(root) in self._SETTLE_SCREENS
        except Exception:
            return False

    def round_progress(self, root: Optional[dict] = None):
        """读麻将本局局数 `x/n`（用户 12-21）。

        路径：`画布/面板区/麻将牌桌/内容区/房间面板管理/房间面板/
               OverPanel/内容区/Round`
        节点文本形如 `房间号：910425 荣昌麻将2人 第6/10局`。

        **大小局结算的唯一判据**（用户 12-21 指定）：
          · x ≠ n → 小局结算（点【继续游戏】）
          · x = n → 大局结算

        Returns: (x, n) 或 None（读不到 / 解析失败）。
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            _p = self.PATHS["over"][:-1] + ["Round"]
            for _n in self._find_by_path(root, _p) or []:
                for _t in self._node_texts(_n, depth=3):
                    _m = re.search(r"(\d+)\s*/\s*(\d+)", _t)
                    if _m:
                        _x = int(_m.group(1))
                        _nn = int(_m.group(2))
                        if _nn > 0:
                            return (_x, _nn)
        except Exception:
            return None
        return None

    def detect_screen(self, root: Optional[dict] = None) -> str:
        """当前界面类型。

        Args:
            root: **可复用已 dump 的控件树**（用户 11-16 方案A）
        """
        return self.detect_screen_root(root)

    def detect_screen_root(self, root: Optional[dict] = None) -> str:
        root = root if root is not None else self._dump()
        if not root:
            return "unknown"
        # **结果缓存**（用户 12-03）：同一棵树界面类型必然相同；
        # is_settle_screen -> detect_screen_root -> is_turn_prompt
        # 互相递归调用 329 层，不缓存每层都全树扫一遍。
        try:
            _rk = id(root)
            _ck = ("__screen__", _rk)
            _hit = self._fp_cache.get(_ck)
            if _hit is not None:
                return _hit
            _miss_key = _ck
        except Exception:
            _miss_key = None
        # 0) **幺地人结算**（用户 11-19 流程图，Ydr 系列面板）：
        #   YdrOverPanel    ：小局结算（nextbtn=继续 / alljiesuan=进入结算）
        #   YdrAllOverPanel ：大局结算（OneGame=再来一局）
        if self._find_by_path(root, ["画布", "面板区", "YdrOverPanel"]):
            if self._find_by_path(root, self.PATHS["ydr_over_next"]):
                return "settle_continue"
            if self._find_by_path(root, self.PATHS["ydr_over_jiesuan"]):
                return "settle_jiesuan"
            return "settle_continue"
        if self._find_by_path(root, ["画布", "面板区", "YdrAllOverPanel"]):
            if self._find_by_path(root, self.PATHS["invite"]):
                return "bigsettle_invite"
            return "bigsettle_noinvite"
        # 0.5) **跑得快结算**（用户 11-12，与麻将面板完全不同）：
        #   PDKOverSinglePanel：小局结算（Next=继续游戏 / Back=返回）
        #   PKAllOverPanel    ：大局结算（OneGame=再来一局）
        # 必须先判，否则会落到 unknown/playing，结算流程失效。
        if self._find_by_path(root, ["画布", "面板区", "PDKOverSinglePanel"]):
            if self._find_by_path(root, self.PATHS["pdk_continue"]):
                return "settle_continue"
            if self._find_by_path(root, self.PATHS["pdk_back"]):
                return "settle_jiesuan"
            return "settle_continue"
        if self._find_by_path(root, ["画布", "面板区", "PKAllOverPanel"]):
            if self._find_by_path(root, self.PATHS["invite"]):
                return "bigsettle_invite"
            return "bigsettle_noinvite"
        # 1) 继续游戏 / 结算
        over = self._find_by_path(root, self.PATHS["over"])
        if over:
            # **大小局结算的唯一判据：局数 x/n**（用户 12-21 指定）
            #   路径 `.../OverPanel/内容区/Round`，文本形如
            #   「房间号：910425 荣昌麻将2人 第6/10局」
            #   · x ≠ n → 小局结算（点【继续游戏】）
            #   · x = n → 大局结算
            #   原来是靠 BtnNext 下有没有 Next/AllOver 猜，第6/10局这种
            #   明明是小局却被判成大局（或反过来）→ 点错按钮卡死。
            _rp = self.round_progress(root)
            if _rp:
                _x, _nn = _rp
                if _x < _nn:
                    return "settle_continue"
                return "settle_jiesuan"
            # 读不到局数 → 退回原来的按钮/文字判据（兜底，不再新增分支）
            # 用户（11-10）：小局结算界面 BtnNext 下**同时**有
            #   BtnNext/AllOver = 结算、BtnNext/Next = 继续游戏。
            # _texts_contain(over, "继续游戏") 判不到（文本在更深层）
            # → 误判成「结算」。按路径精确：Next 存在 = 继续游戏。
            if self._find_by_path(root, self.PATHS["over"] + ["BtnNext", "Next"]):
                return "settle_continue"
            if self._find_by_path(root, self.PATHS["over"] + ["BtnNext", "AllOver"]):
                return "settle_jiesuan"
            if self._texts_contain(over, "继续游戏"):
                return "settle_continue"
            if self._texts_contain(over, "结算"):
                return "settle_jiesuan"
        # 2) 大局结算：邀请 / 再来一局
        #
        # **邀请框判定要够稳**（用户 11-12 实测）：原来只按固定路径
        # + `_texts_contain(invite, "同意")`，但邀请框的按钮文字常在深层
        # 或节点名是 BtnAgree → 判不到 → 返回 unknown →
        # 检查员不知道邀请框已弹出，各机也就不会去点「同意」。
        # 现在三重判定：固定路径文字命中 / 邀请子树里有可点按钮 /
        # `button_center("同意")` 能定位到具体坐标。
        # **跑得快房间界面优先**（用户 11-12 实测踩坑）：
        # 房间界面有「邀请好友」按钮（节点名 inviteorjoin），
        # 曾被当成邀请弹窗 → 误判 bigsettle_invite → 三台全卡结算流程。
        # 只要 PPDKRoomPanel 存在且不是结算面板，就是房间/准备界面。
        if (self._find_by_path(root, ["画布", "面板区", "PPDKRoomPanel"])
                and not self._find_by_path(
                    root, ["画布", "面板区", "PKAllOverPanel"])):
            if self._find_by_path(root, self.PATHS["pdk_ready"]):
                return "ready"
        invite = self._find_by_path(root, self.PATHS["invite"])
        if invite and self._texts_contain(invite, "同意"):
            return "bigsettle_invite"
        # 邀请弹窗证据：必须有真正的邀请**弹窗**面板（含 panel）
        try:
            _has_inv_panel = any(
                ("invite" in str(n.get("name") or "").lower()
                 and "panel" in str(n.get("name") or "").lower()
                 and "inviteorjoin" not in str(n.get("name") or "").lower())
                for n in self._iter_nodes(root))
            if _has_inv_panel and self.button_center("同意", root=root) is not None:
                return "bigsettle_invite"
        except Exception:
            pass
        if (self._button_center_by_keywords(root, ["再来一局"]) is not None
                or self._find_by_path(root, self.PATHS["over_all"] + ["BtnNext"])):
            return "bigsettle_noinvite"
        # 2.5) 换三张 / 定缺（开局前置阶段，用户 11-11 提供路径）
        #   换三张：.../游戏/Rules/HuanSanZhang/Ok/图片
        #   定缺  ：.../游戏/Rules/DingQue/Ding
        # 必须排在「准备」之前判断：这两个界面也在 Waits 下、可能同时有
        # 「准备」相关节点，先判前置阶段才不会被误判成准备界面。
        if self._find_by_path(root, self.PATHS["huan_sanzhang"]):
            return "exchange"
        if self._find_by_path(root, self.PATHS["dingque"]):
            return "dingque"
        # **跑得快（扑克）**（用户 11-12）：存在 PPDKRoomPanel 即扑克界面。
        # 优先级放在麻将判断之后、准备判断之前：
        #   · 跑得快没有定缺/换三张，不会命中上面的分支；
        #   · 但它的手牌路径与麻将不同，若不在这里识别会落到 unknown
        #     （实测准备/结算流程会因 unknown 失效）。
        # 是否"在牌局中"再按月/回合同判断。
        if self._find_by_path(root, ["画布", "面板区", "PPDKRoomPanel"]):
            if self.pdk_is_my_turn(root) or self.pdk_hand_cards(root):
                return "playing"
            return "pdk_wait"
        # 3) 准备
        #    **跑得快与麻将路径不同**（用户 11-12）：
        #      麻将  : .../房间面板/Waits/Btns
        #      跑得快: .../PPDKRoomPanel/内容区/wait/WaitCommon/ready
        #    跑得快界面下麻将 ready 路径为 0 → 会判成 unknown，
        #    导致准备流程失效（实测 3 台都点不了准备）。
        if self._find_by_path(root, self.PATHS["pdk_ready"]):
            return "ready"
        ready = self._find_by_path(root, self.PATHS["ready"])
        if ready and self._texts_contain(ready, "准备"):
            return "ready"
        # 4) 已准备
        rs = self._find_by_path(root, self.PATHS["ready_state"])
        if rs and self._texts_contain(rs, "已准备"):
            return "ready_done"
        # 5) 请出牌
        if self.is_turn_prompt(root):
            return "playing"
        # 6) 兜底：手牌可识别
        if self._find_by_path(root, self.PATHS["hand"]):
            _sv = "playing"
            if _miss_key is not None:
                self._fp_cache[_miss_key] = _sv
            return _sv
        _sv = "unknown"
        if _miss_key is not None:
            try:
                self._fp_cache[_miss_key] = _sv
            except Exception:
                pass
        return _sv

    def deck_count(self, root: Optional[dict] = None) -> Optional[int]:
        """读取牌堆剩余牌数（Poco .../房间面板/桌面朝向/牌数）。

        用户（11-10）：牌堆为 0 且所有玩家问询无操作 → 进入小局结算。
        `牌数` 节点显示剩余牌数（如「牌数：56」「56」）。读不到返回 None。
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        nodes = self._find_by_path(root, self.PATHS["deck"])
        if not nodes:
            return None
        import re
        nums: List[int] = []
        for n in nodes:
            # 读节点自身 + 子节点（深度受限）的文字，收集其中所有数字。
            for t in self._node_texts(n, depth=3):
                for m in re.finditer(r"\d+", t):
                    nums.append(int(m.group(0)))
        if not nums:
            return None
        # 取最后一个数字：牌堆剩余数通常在「牌数」文字之后。
        return nums[-1]

    # 操作按钮：Poco 树节点名是拼音（Peng/Gang/Hu/Chi/Guo），texture 为空
    _ACT_BY_NAME = {"Hu": "hu", "Gang": "gang", "Peng": "pong",
                    "Chi": "chi", "Guo": "pass"}

    def _action_names(self, ops: List[dict]) -> set:
        """收集操作区所有按钮名（拼音 + 中文纹理兜底）。"""
        names = set()
        for n in ops:
            for sub in self._iter_nodes(n):
                nm = str(sub.get("name") or "")
                tex = str((sub.get("payload") or {}).get("texture") or "")
                names.add(nm)
                # 中文纹理兜底（部分版本按钮 texture 直接是中文）
                if tex:
                    names.add(tex)
        return names

    def detect_action(self, root: Optional[dict] = None) -> Optional[str]:
        """判断当前需要机器人执行的动作。

        优先级：操作按钮（胡/杠/碰/吃） > 「请出牌」（出牌）。

        Args:
            root: **可复用已 dump 的控件树**（用户 11-16 方案A）。
                  同一个 step 里 detect_screen / detect_action /
                  is_turn_prompt 共用一份 dump，避免重复 200KB 传输
                  和游戏端序列化开销（实测单 step 3 次 dump → 1 次）。

        注意：玩家摸牌后（自摸/听牌）屏幕上可能同时出现「请出牌」
        提示与胡/杠/碰/吃按钮。此时必须先返回操作按钮动作，
        否则自摸胡会被「请出牌→discard」短路，永远点不到胡按钮。
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        # 1) 操作按钮优先（胡 > 杠 > 碰 > 吃）
        ops = self._find_by_path(root, self.PATHS["operate"])
        if ops:
            names = self._action_names(ops)
            # **诊断**（用户 12-04）：机器人3 检测不到碰(Peng)按钮。
            # 打印操作区实际节点名（name + payload.name）与收集到的 names，
            # 定位 Peng 是否存在、名字在哪个字段，以及 Peng→pong 映射是否生效。
            # 节流 5s 防刷屏。纯加日志，不改逻辑。
            try:
                import time as _diag_at
                _now_at = _diag_at.time()
                _last_at = getattr(self, "_diag_action_ts", 0.0)
                if _now_at - _last_at > 5.0:
                    self._diag_action_ts = _now_at
                    _samples = []
                    for _o in ops:
                        for _sub in self._iter_nodes(_o):
                            _pl = _sub.get("payload") or {}
                            _samples.append("%s|%s" % (
                                _sub.get("name") or "", _pl.get("name") or ""))
                    logger.info(
                        "[诊断/操作区] 节点%d个 names=%s 样本(name|payload.name)=%s",
                        len(ops), sorted(names), _samples[:12])
            except Exception:
                pass
            for nm, act in (("Hu", "hu"), ("Gang", "gang"),
                            ("Peng", "pong"), ("Chi", "chi")):
                if nm in names:
                    return act
            # 中文纹理兜底
            for kw, act in (("胡", "hu"), ("杠", "gang"),
                            ("碰", "pong"), ("吃", "chi")):
                if kw in names:
                    return act
        # 2) 无操作按钮：请出牌（复用同一份 root）
        if self.is_turn_prompt(root):
            return "discard"
        return None

    def _self_hand_tiles(self, root: dict) -> List[dict]:
        """取**本机手牌**的牌节点（严格按路径，用户 11-12 提供）。

        用户给出的路径：
          · 手牌：画布/…/游戏/Hand/下方/**Hands/Hand**
          · 摸牌：画布/…/游戏/Hand/下方/**Hands/MoCard**

        为什么必须严格按路径（实测 10:33）：
          旧实现 `extract_hand_nodes()` 从 **Game 全子树**遍历找所有叶子 Hand，
          而**自己打出到牌河的牌纹理同样是 `手牌-条-1`**，且牌河就在下半屏，
          `_is_self_hand()` 的 `pos[1] > 0.5` 挡不住它 → 牌河那张被算进手牌：
            13 真手牌 + 1 牌河 + 1 摸牌 = **15 张**（期望 14）
          → 连续 10 次「本轮不决策」卡死整局。
        用户日志里手牌列表出现了两个「1条」，而 1条 正是刚打出的那张。

        所以只认 `Hands` 容器下的牌节点，牌河/对家区一概不收。

        **真实结构**（实测 dump）：
            Hands
              ├─ Hand            ← 一个容器，里面有 13 张牌
              │    ├─ "2" → Item  ← 每张牌 = 序号节点 → Item（纹理在更深层）
              │    ├─ "3" → Item
              │    └─ …
              └─ MoCard → Item → Card（摸牌，纹理 `手牌-筒-9`）

        因此要从 `Hands` 出发，**递归**收集"能解析出牌码的叶子节点"；
        `MoCard` 子树跳过（摸牌由 `drawn` 单独处理，避免双计）。
        """
        out: List[dict] = []
        seen = set()

        def _collect_tiles(node):
            """递归找能解析出牌码的叶子，作为一张牌。"""
            if not isinstance(node, dict):
                return
            kids = [c for c in (node.get("children") or [])
                    if isinstance(c, dict)]
            if kids:
                for c in kids:
                    _collect_tiles(c)
                return
            # 叶子：能解析出牌码才算一张牌
            if self._hand_code(node):
                c = self._node_center(node)
                if c in seen:
                    return
                seen.add(c)
                out.append(node)

        for hands in self._find_by_path(root, self.PATHS["hand"]):
            if not isinstance(hands, dict):
                continue
            for ch in hands.get("children") or []:
                if not isinstance(ch, dict):
                    continue
                # 摸牌槽单独处理（drawn），不计入 hand
                if str(ch.get("name") or "") == "MoCard":
                    continue
                _collect_tiles(ch)
        if out:
            return out
        # ② 兜底：旧逻辑（严格路径拿不到时才用，保持兼容）
        for hand_node in extract_hand_nodes(root):
            if not self._is_self_hand(hand_node):
                continue
            for tile in hand_node.get("children") or []:
                _add(tile)
        return out

    def mj_exchange_plan(self, root: Optional[dict] = None,
                         count: int = 3, threshold: int = 25):
        """换三张：算出**需要点击哪些手牌**来选中 count 张同花色牌。

        **为什么需要**（用户 12-16 实测）：荣昌麻将换三张面板要求
        先选 count 张同花色牌，「确定」按钮才生效。原实现假设
        "游戏已预选好三张牌，只需点确定"，但实测（庄家）面板上
        **没有预选** → 点确定毫无反应（只有按下动画）→ 每秒重试一次，
        76 秒点了 66 次，把游戏状态机打乱 → 两台死锁
        （一台停在换三张面板、一台停在「换牌中」10 分钟）。

        判定「已提起」：提起的牌 y 明显偏小（牌面上移）。
        实测 1080 高下 未提起 y≈869 / 已提起 y≈755。

        Returns: (clicks, detail)
            clicks: [(x, y), ...] 按顺序点击的牌中心坐标
            detail: 可读说明（日志用）
        """
        root = root if root is not None else self._dump()
        if not root:
            return [], "读不到控件树"
        try:
            tiles = self._self_hand_tiles(root) or []
        except Exception as e:
            return [], "取手牌异常：%s" % e
        if len(tiles) < count:
            return [], "手牌不足 %d 张（%d 张）" % (count, len(tiles))
        # 收集 (code, center)
        items = []
        for n in tiles:
            code = self._hand_code(n)
            c = self._node_center(n)
            if not code or not c:
                continue
            items.append((code, c))
        if len(items) < count:
            return [], "可解析手牌不足 %d 张（%d 张）" % (count, len(items))
        base_y = max(c[1] for _code, c in items)      # 未提起 = y 最大
        raised = [(code, c) for code, c in items
                  if base_y - c[1] > threshold]
        # ① 已经选好 count 张同花色 → 不用动
        if len(raised) == count and len({cd[-1] for cd, _c in raised}) == 1:
            return [], "已选好 %d 张同花色（%s）" % (
                count, "".join(sorted({cd[-1] for cd, _c in raised})))
        clicks = []
        by_suit = {}
        for code, c in items:
            by_suit.setdefault(code[-1], []).append((code, c))
        _raised_suits = {cd[-1] for cd, _c in raised}
        _raised_centers = {c for _cd, c in raised}
        # ② 已提起的都是**同一门**且不足 count → 只补选缺的（不点回）
        if raised and len(_raised_suits) == 1:
            _suit = next(iter(_raised_suits))
            _group = by_suit.get(_suit, [])
            _need = count - len(raised)
            _rest = [c for _cd, c in _group if c not in _raised_centers]
            if _need > 0 and len(_rest) >= _need:
                return (_rest[:_need],
                        "补选 %s 花色 %d 张（已有 %d 张）"
                        % (_suit, _need, len(raised)))
        # ③ 花色混杂或该门不够 → 先把已提起的全部点回去
        for _code, c in raised:
            clicks.append(c)
        suit, group = max(by_suit.items(), key=lambda kv: len(kv[1]))
        if len(group) < count:
            detail = "无同花色 %d 张（最多 %s 只有 %d 张）" % (
                count, suit, len(group))
        else:
            detail = "选 %s 花色 %d 张" % (suit, count)
        for _code, c in group[:count]:
            clicks.append(c)
        return clicks, detail

    def pdk_settle_action(self, root: Optional[dict] = None,
                          allow_again: bool = True,
                          allow_back: bool = True):
        """跑得快结算界面：返回 (动作名, 中心坐标)。

        动作：`agree`=同意（邀请弹窗）/ `continue`=继续游戏 / `again`=再来一局

        优先级（用户 12-16 踩坑 + 12-17 实机确认，对齐参考实现
        `AI_robot/_run.py:333-360`）：
          ① **「同意」最优先**：大局结算界面上会叠一个「XX 邀请你进入跑得快
             房间」弹窗，此时【再来一局】按钮**仍然存在**。若先点【再来一局】，
             会把邀请弹窗点掉 → 一台掉回大厅、另一台在房间里等 → 两边不同步卡死。
          ② 「继续游戏」（小局结算 `PDKOverSinglePanel/Btns/Next`）。
          ③ 「再来一局」（大局结算 `PKAllOverPanel/Btns/OneGame`）——
             **只允许房主/结算方点**：`allow_again=False` 时跳过，
             让本机去等「同意」（两台都点会互相把对方的邀请弹窗点掉，
             双双掉回大厅）。
          ④ 「返回」只在**大局结束的唯一出口**才点：8/8 局打完后
             `PDKOverSinglePanel` 只剩 `Share` 和 `Back`（「返回」），
             没有 Next / 再来一局 —— 这时它是唯一正向出口（回房间）。
             其它任何情形（未知界面、还有「继续游戏」时）都**不点**，
             否则会把机器人从房间退到茶馆、两边不同步。
             `allow_back=False` 可完全禁用。

        **为什么需要**（用户 12-16 实测 15:45）：跑得快 `step()` 遇到结算界面
        直接 `return None`（`pdk_is_card_game` 为 False），没人点按钮，
        两台都判「等待其他玩家出牌」→ 大局结算卡死 5 分钟以上。
        麻将的 `_step_settle` 只认麻将模板（结算/继续游戏），
        跑得快的 `Next/Back/OneGame` 完全不同，必须单独处理。

        Returns: (动作, (x, y))；没有可点的按钮返回 (None, None)
        """
        root = root if root is not None else self._dump()
        if not root:
            return None, None
        # ① 邀请弹窗的「同意」最优先
        try:
            _c = self.button_center("同意", root=root)
        except Exception:
            _c = None
        if _c:
            return "agree", _c
        # ②③ 继续游戏 / 再来一局（**没有 back**）
        _cands = [("pdk_continue", "continue")]
        if allow_again:
            _cands.append(("pdk_again", "again"))
        for key, act in _cands:
            try:
                nodes = self._find_by_path(root, self.PATHS.get(key) or [])
            except Exception:
                nodes = []
            for n in nodes:
                c = self._node_center(n)
                if c:
                    return act, c
        # ③ **大局结束时点【返回】**（用户 12-17 实测 16:18 死锁）
        #
        # 8/8 局打完后，小局结算面板 `PDKOverSinglePanel` 只剩两个按钮：
        # `Share`（分享）和 `Back`（文本「返回」）—— 没有 Next（继续游戏），
        # 也没有「再来一局」。此时「返回」是**唯一的正向出口**
        # （回房间 → 房主开新局 → 其余「同意」）。
        #
        # 1.5.84 为了「绝不点返回」把 back 整个从候选里删掉后，
        # 三台全部卡在「结算界面（settle_jiesuan）暂无可点按钮 → 等待」，
        # 整局停摆。所以这里**有条件地**恢复：
        #   · 必须已经确认**没有**「继续游戏」（上面的循环走完了）；
        #   · 必须**没有**「再来一局」（下面不会有）；
        #   · 只有 `PDKOverSinglePanel` 这个面板里的 Back 才点，
        #     其它界面（尤其 unknown）仍然一律不点，避免把机器人退出房间。
        if allow_back:
            try:
                _has_continue = bool(self._find_by_path(
                    root, self.PATHS.get("pdk_continue") or []))
            except Exception:
                _has_continue = False
            if not _has_continue:
                try:
                    for n in self._find_by_path(
                            root, self.PATHS.get("pdk_back") or []):
                        c = self._node_center(n)
                        if c:
                            return "back", c
                except Exception:
                    pass
        return None, None

    # ================== 跑得快：大厅 / 茶馆 / 房间号 ==================
    #
    # 移植自参考实现 `AI_robot/_run.py:77-309`（用户 12-16/12-17 实机验证）。
    # 规则要点：
    #   · **必须走茶馆**：大厅 →【华龙**】→ 茶馆 → 点「跑得快[3] 12局」的
    #     【创建房间】/【加入房间】。茶馆里每台点「创建房间」都会各自建一间，
    #     所以只有房主建房、其余用房间号加入。
    #   · 茶馆里的「返回大厅」只是**切画面**，人还在房间内 → 不能用来判离房。
    #   · 所有按钮文字都要读 `payload["text"]` 并**去掉所有空白**（TAB）。

    @staticmethod
    def _parent_map(root: dict) -> Dict[int, dict]:
        """构建 id(子节点) → 父节点 的映射（向上找可点击祖先用）。"""
        par: Dict[int, dict] = {}
        if not isinstance(root, dict):
            return par
        stack = [root]
        while stack:
            n = stack.pop()
            for ch in (n.get("children") or []):
                if isinstance(ch, dict):
                    par[id(ch)] = n
                    stack.append(ch)
        return par

    def click_text_center(self, root, text: str, exact: bool = False):
        """按 TMP 文本找按钮中心坐标：**去空白**比较，优先返回可点击祖先。

        exact=True 时要求去空白后**完全等于**（避免误点含「同意」二字的标题，
        如「玩家 X 要求开始2人对局，是否同意？」）。
        """
        if not root:
            return None
        _want = re.sub(r"\s+", "", str(text or ""))
        if not _want:
            return None
        par = self._parent_map(root)
        fallback = None
        try:
            for n in self._iter_nodes(root):
                pl = n.get("payload") or {}
                tx = re.sub(r"\s+", "", str(pl.get("text") or ""))
                if (_want in tx) if not exact else (tx == _want):
                    cur = n
                    while cur is not None:
                        cpl = cur.get("payload") or {}
                        if cpl.get("clickable"):
                            c = self._node_center(cur)
                            if c:
                                return c
                            break
                        cur = par.get(id(cur))
                    if fallback is None:
                        fallback = self._node_center(n)
        except Exception:
            return fallback
        return fallback

    def pdk_room_id(self, root: Optional[dict] = None):
        """读房间号：`roomid` 子树里的纯数字 TMP 文本。"""
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            for n in self._iter_nodes(root):
                if str(n.get("name") or "") != "roomid":
                    continue
                for sub in self._iter_nodes(n):
                    tx = str((sub.get("payload") or {}).get("text") or "").strip()
                    if tx.isdigit():
                        return tx
        except Exception:
            pass
        return None

    def pdk_round_no(self, root: Optional[dict] = None):
        """读**小局进度**（对齐 `AI_robot/_run.py:28-40` 的 `round_no()`）。

        游戏里同一信息有两种写法（实测 12-17）：
          · 结算面板 tips：`跑得快     第8 / 8局`
          · 牌桌角落 jushu：`跑得快:8/8`
        所以不能只认一种格式，这里按 `第?\\s*(\\d+)\\s*[/／]\\s*(\\d+)` 通用匹配。

        Returns: (当前局, 总局) ；读不到返回 (None, None)
        """
        root = root if root is not None else self._dump()
        if not root:
            return (None, None)
        try:
            for n in self._iter_nodes(root):
                tx = str((n.get("payload") or {}).get("text") or "")
                if not tx:
                    continue
                m = re.search(r"(\d+)\s*[/／]\s*(\d+)", tx)
                if not m:
                    continue
                cur, tot = int(m.group(1)), int(m.group(2))
                if 1 <= cur <= tot <= 99:
                    return (cur, tot)
        except Exception:
            pass
        return (None, None)

    def pdk_room_screen(self, root: Optional[dict] = None) -> str:
        """判当前是否在大厅 / 茶馆：返回 `"lobby"` / `"tea"` / `""`。

        · 大厅：同时存在 `createroom` 与 `addrooms` 两个底板按钮；
        · 茶馆：有 `Item*` 桌位容器 + 「创建房间」或「加入房间」文案。
          **不能要求必须有房间号**：茶馆有两种视图（所有桌位列表 / 某个玩法
          分类视图），后者没有房间号，若判成非茶馆就会落到结算兜底里
          一直点「返回」（用户 12-17 实测）。
        """
        root = root if root is not None else self._dump()
        if not root:
            return ""
        names = set()
        texts = set()
        has_item = False
        try:
            for n in self._iter_nodes(root):
                nm = str(n.get("name") or "")
                names.add(nm)
                if nm.startswith("Item"):
                    has_item = True
                t = str((n.get("payload") or {}).get("text") or "")
                if t:
                    texts.add(re.sub(r"\s+", "", t))
        except Exception:
            return ""
        if "createroom" in names and "addrooms" in names:
            return "lobby"
        if has_item and ("创建房间" in texts or "加入房间" in texts):
            return "tea"
        return ""

    def pdk_tea_items(self, root: Optional[dict] = None):
        """茶馆桌位列表 → [(容器节点, 标签文字列表)]。"""
        root = root if root is not None else self._dump()
        out = []
        if not root:
            return out
        try:
            for n in self._iter_nodes(root):
                if not str(n.get("name") or "").startswith("Item"):
                    continue
                labels = [re.sub(r"\s+", "",
                                 str((s.get("payload") or {}).get("text") or ""))
                          for s in self._iter_nodes(n)
                          if (s.get("payload") or {}).get("text")]
                out.append((n, labels))
        except Exception:
            return out
        return out

    def _pdk_sub_click(self, box: dict, kw: str):
        """桌位容器内找含 kw 的按钮：**优先可点击祖先**，文字节点兜底。

        12-17 实测：桌位里的「创建房间」「规则」是并排的两个文字节点
        （x 相差约 0.05），只取文字节点中心容易点到旁边的「规则」。
        """
        par = self._parent_map(box)
        try:
            for sub in self._iter_nodes(box):
                if kw not in re.sub(r"\s+", "",
                                    str((sub.get("payload") or {}).get("text") or "")):
                    continue
                cur = sub
                while cur is not None:
                    if (cur.get("payload") or {}).get("clickable"):
                        c = self._node_center(cur)
                        if c:
                            return c
                        break
                    cur = par.get(id(cur))
                return self._node_center(sub)
        except Exception:
            return None
        return None

    def pdk_tea_create_center(self, root=None, template: str = "跑得快[3]"):
        """茶馆里【创建房间】坐标（只找**还空着**、有「创建房间」的桌位）。"""
        root = root if root is not None else self._dump()
        for box, labels in self.pdk_tea_items(root):
            if not any(template in x for x in labels):
                continue
            if "创建房间" not in labels:
                continue
            c = self._pdk_sub_click(box, "创建房间")
            if c:
                return c
        return None

    def pdk_tea_join_center(self, root=None, room: str = ""):
        """茶馆里按**房间号**找桌位并返回【加入房间】坐标。"""
        root = root if root is not None else self._dump()
        _room = str(room or "").strip()
        for box, labels in self.pdk_tea_items(root):
            if not any("跑得快" in x for x in labels):
                continue
            if _room and _room not in labels:
                continue
            c = self._pdk_sub_click(box, "加入房间")
            if c:
                return c
        return None

    def pdk_tea_goto_center(self, root=None):
        """大厅里点【华龙**】进茶馆的坐标。"""
        return self.click_text_center(root, "华龙", exact=False)

    def pdk_lobby_create_center(self, root=None):
        """大厅里点 `createroom`（创建房间底板）的坐标。"""
        root = root if root is not None else self._dump()
        try:
            for n in self._iter_nodes(root):
                if str(n.get("name") or "") == "createroom":
                    c = self._node_center(n)
                    if c:
                        return c
        except Exception:
            pass
        return None

    def pdk_lobby_join_center(self, root=None):
        """大厅里点 `addrooms`（加入房间）的坐标。"""
        root = root if root is not None else self._dump()
        try:
            for n in self._iter_nodes(root):
                if str(n.get("name") or "") == "addrooms":
                    c = self._node_center(n)
                    if c:
                        return c
        except Exception:
            pass
        return None

    def get_snapshot(self, root: Optional[dict] = None):
        """用 Poco 控件构造 GameSnapshot（手牌/坐标）。

        root（用户 12-07）：探测阶段复用的控件树，传入则省一次 dump。"""
        from robot.engine.state import GameSnapshot
        root = root if root is not None else self._dump()
        if not root:
            return None
        # **方案A（用户 11-10）**：结算界面时结算面板只是**覆盖**了牌桌，
        # 牌张控件在 Poco 树里仍 visible=True → 会被识别成手牌/副露，
        # 产生误判（实测 14:37「识别到 13 张手牌」、14:55「补记副露 0→3」）。
        # 结算界面直接返回空牌桌快照：被覆盖的牌张不参与任何判定。
        if self.is_settle_screen(root):
            from robot.engine.state import GameSnapshot
            snap = GameSnapshot(hand=[], hand_boxes=[], hand_suits=[],
                                drawn=None)
            snap.fix_melds = []
            snap.fix_meld_count = 0
            snap.settle_covered = True
            return snap
        hand: List[int] = []
        boxes: List[Tuple[int, int, int, int]] = []
        suits: List[Optional[int]] = []
        # 严格按 Hands/Hand 路径取本机手牌（用户 11-12），
        # 避免牌河同款纹理牌被算进手牌（实测 15 张卡死）。
        for tile in self._self_hand_tiles(root):
            code = self._hand_code(tile)
            k = code_to_kind(code) if code else None
            if k is None:
                continue
            hand.append(k)
            suits.append(k // 9)
            c = self._node_center(tile)
            if c:
                boxes.append((c[0] - 6, c[1] - 6, c[0] + 6, c[1] + 6))
        # 摸牌（MoCard）：摸牌后总手牌 = 原手牌 + 摸牌（单独放 drawn）
        drawn: Optional[int] = None
        mo_nodes = self._find_by_path(root, self.PATHS["mo_card"])
        if not mo_nodes:
            # 全树兜底：找 name==MoCard 的节点（不依赖固定路径）
            mo_nodes = [n for n in self._iter_nodes(root)
                        if str(n.get("name") or "") == "MoCard"]
        for mo in mo_nodes:
            if not isinstance(mo, dict):
                continue
            code = self._hand_code(mo)
            k = code_to_kind(code) if code else None
            if k is not None:
                drawn = k
                break
        snap = GameSnapshot(hand=hand, hand_boxes=boxes, hand_suits=suits,
                            drawn=drawn)
        # 副露（FixCard）：碰/杠牌直接 Poco 识别，副露数自动
        snap.fix_melds = self.extract_fix_melds(root)
        snap.fix_meld_count = len(snap.fix_melds)
        return snap

    # ---------------- 点击坐标（替代识图坐标） ----------------
    def find_tile_center(self, kind: int) -> Optional[Tuple[int, int]]:
        root = self._dump()
        if not root:
            return None
        # 严格按 Hands/Hand 路径找牌（用户 11-12）：
        # 牌河里的同款牌纹理与手牌一致，旧逻辑会点到牌河那张。
        for tile in self._self_hand_tiles(root):
            code = self._hand_code(tile)
            if code and code_to_kind(code) == kind:
                return self._node_center(tile)
        # 兜底：摸牌槽 MoCard（刚摸到的牌，手牌里没有该牌时）
        for mo in self._find_by_path(root, self.PATHS["mo_card"]):
            if not isinstance(mo, dict):
                continue
            code = self._hand_code(mo)
            if code and code_to_kind(code) == kind:
                return self._node_center(mo)
        return None

    def action_button_center(self, action: str,
                             root: Optional[dict] = None
                             ) -> Optional[Tuple[int, int]]:
        """操作按钮（胡/杠/碰/吃/过）的屏幕坐标。

        Args:
            action: hu / gang / pong / chi / pass
            root:   **可复用已 dump 的控件树**（用户 11-16 方案A）
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        name_by_action = {"hu": "Hu", "gang": "Gang", "pong": "Peng",
                          "chi": "Chi", "pass": "Guo"}
        want = name_by_action.get(action)
        if not want:
            return None
        ops = self._find_by_path(root, self.PATHS["operate"])
        if ops:
            for n in ops:
                for sub in self._iter_nodes(n):
                    if str(sub.get("name") or "") == want:
                        return self._node_center(sub)
        return None

    def gps_popup_close_center(self,
                               root: Optional[dict] = None
                               ) -> Optional[Tuple[int, int]]:
        """GPS「距离显示」弹窗的**关闭按钮**中心坐标（用户 12-16）。

        这个弹窗（`IPGPSPanel`）会盖住牌桌 → 界面识别失败、
        点击全部落到弹窗上 → 机器人卡死（实测两台同时卡住）。

        Returns: 弹窗存在且找到 Close 按钮 → (x, y)；否则 None。
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            if not self._find_by_path(root, self.PATHS["gps_panel"]):
                return None
        except Exception:
            return None
        for n in self._find_by_path(root, self.PATHS["gps_close"]):
            c = self._node_center(n)
            if c is not None:
                return c
        return None

    def gps_popup_close_center_mj(self, root: Optional[dict] = None):
        """**麻将版** GPS「距离显示」弹窗关闭坐标（用户 12-30 实测 01:05）。

        綦江/荣昌 4 人局弹窗是 `MJRoomPanel/GPS/GpsPanel`，子树里没有 Close
        节点 → 关闭方式 = 点右上角 GPS 切换按钮（Tops/.../TopRight/Gps/GPS）。
        Returns: 弹窗存在且找到 GPS 按钮 → (x, y)；否则 None。
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            if not self._find_by_path(root, self.PATHS["gps_panel_mj"]):
                return None
        except Exception:
            return None
        try:
            for n in self._find_by_path(root, self.PATHS["gps_toggle_mj"]):
                c = self._node_center(n)
                if c is not None:
                    return c
        except Exception:
            pass
        return None

    def button_center(self, name: str,
                      root: Optional[dict] = None) -> Optional[Tuple[int, int]]:
        """定位按钮中心坐标。

        Args:
            name: 按钮名（中文，如「同意」「再来一局」）
            root: 可选，复用一个已 dump 的控件树（避免重复 dump，
                  detect_screen 内部调用时传入已有树）
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        # **BtnNext 全树扫描**（用户 12-19 实测 10:54）：大局结算面板
        # （【第9/8局】, screen=settle_jiesuan）的 BtnNext 不在
        # OverPanel/内容区/Btns 下，按路径查找落空 → 三台一起卡在结算界面。
        # 这里对可点节点做全树名字匹配，节点没有 size 时用 pos 换算中心。
        _ALIAS = {
            "继续游戏": ("BtnNext", "Next"),
            "继续": ("BtnNext", "Next"),
            "再来一局": ("BtnOneGame", "OneGame"),
        }
        _al = _ALIAS.get(name)
        if _al:
            try:
                for _n in self._iter_nodes(root):
                    _pl = _n.get("payload") or {}
                    if not bool(_pl.get("clickable")):
                        continue
                    if str(_n.get("name") or "") not in _al:
                        continue
                    _c = self._node_center(_n)
                    if _c is None:
                        _ps = _pl.get("pos")
                        _w = float(getattr(self, "_screen_w", 0) or 0)
                        _h = float(getattr(self, "_screen_h", 0) or 0)
                        if _ps and _w > 0 and _h > 0:
                            _c = (int(float(_ps[0]) * _w),
                                  int(float(_ps[1]) * _h))
                    if _c is not None:
                        return _c
            except Exception:
                pass
        # **换三张「确定」**（用户 11-11）：.../游戏/Rules/HuanSanZhang/Ok/图片
        # 游戏已预选好三张牌，机器人只需点 Ok（确定）。
        # **报听/报叫**（用户 11-12 提供路径）：节点名 `BaoJiao2`，
        # 位于 `游戏/Operate/下方` 下。荣昌麻将系列专属。
        if name in ("baojiao", "报听", "报叫"):
            try:
                nodes = self._find_by_path(root, self.PATHS["baojiao"])
                for n in nodes:
                    if bool((n.get("payload") or {}).get("clickable")):
                        return self._node_center(n)
                if nodes:
                    return self._node_center(nodes[0])
            except Exception:
                pass
            # 兜底：Operate/下方 下名字含 BaoJiao 的节点
            try:
                ops = self._find_by_path(root, self.PATHS["operate"])
                for o in ops:
                    for sub in self._iter_nodes(o):
                        if "baojiao" in str(sub.get("name") or "").lower():
                            _c = self._node_center(sub)
                            if _c is not None:
                                return _c
            except Exception:
                pass
            return None
        # **番鸡**（用户 11-12 实测）：节点名就是 `Fanji`，
        # 是「房间面板」的直接子节点，clickable=True。
        # 綦江麻将胡牌后必须先点它（点完播 3s 动画才进小局结算）。
        if name in ("fanji", "番鸡"):
            try:
                nodes = self._find_by_path(root, self.PATHS["fanji"])
                for n in nodes:
                    if bool((n.get("payload") or {}).get("clickable")):
                        return self._node_center(n)
                if nodes:
                    return self._node_center(nodes[0])
            except Exception:
                pass
            return None
        if name in ("huansanzhang_queding", "换三张确定"):
            try:
                nodes = self._find_by_path(
                    root, self.PATHS["huan_sanzhang"] + ["Ok"])
                if not nodes:
                    # **兜底 1**：HuanSanZhang 自身或**子树**里名字含
                    # Ok/确定 的可点击节点（用户 12-01 实测：
                    # 同一界面不同设备层级可能多一层，导致取不到 Ok）
                    _hs_nodes = self._find_by_path(
                        root, self.PATHS["huan_sanzhang"])
                    for _hs in _hs_nodes:
                        for _sub in self._iter_nodes(_hs):
                            _nm = str((_sub or {}).get("name") or "")
                            _clickable = bool(
                                ((_sub or {}).get("payload") or {})
                                .get("clickable"))
                            if _clickable and (
                                    "ok" in _nm.lower()
                                    or "确定" in _nm
                                    or "確定" in _nm):
                                nodes = [_sub]
                                break
                        if nodes:
                            break
                if not nodes:
                    # **兜底 2**：HuanSanZhang 下任意可点击节点
                    nodes = [n for n in self._find_by_path(
                        root, self.PATHS["huan_sanzhang"])
                        if bool((n.get("payload") or {}).get("clickable"))]
                if nodes:
                    return self._node_center(nodes[0])
            except Exception:
                pass
            return None
        # **定缺**（用户 11-11）：.../游戏/Rules/DingQue/Ding
        #
        # 实测问题（用户 20:43）：机器人2 要「万」、机器人1 要「筒」，
        # 两者**点到同一坐标** (896,731) —— 说明三个花色按钮没能按名字区分
        # （节点名/纹理可能都相同，如都是 Img/图片），全部命中第一个。
        #
        # 修复：三级匹配
        #   ① 节点名/纹理含花色字（万/条/筒、Wan/Tiao/Tong）→ 精确命中
        #   ② 上述都匹配不到（无区分信息）→ 按 Ding 下可点节点的**顺序**
        #      对应 万(0)/条(1)/筒(2)（定缺按钮固定是这一排）
        #   ③ 仍不行 → None
        if name.startswith("dingque"):
            _suit_word = ""
            _suit_idx = None
            _low = name.lower()
            for _i, (_en, _cn) in enumerate(
                    (("wan", "万"), ("tiao", "条"), ("tong", "筒"))):
                if _low.endswith(_en) or _low.endswith(_cn):
                    _suit_word = _cn
                    _suit_idx = _i
                    break
            if not _suit_word:
                for _i, _cn in enumerate(("万", "条", "筒")):
                    if _cn in name:
                        _suit_word = _cn
                        _suit_idx = _i
                        break
            _alias = {"万": ("Wan", "wan", "WAN"),
                      "条": ("Tiao", "tiao", "TIAO"),
                      "筒": ("Tong", "tong", "TONG")}.get(_suit_word, ())
            try:
                base = self._find_by_path(root, self.PATHS["dingque"])
                clickable = []
                seen = set()
                # **同时收集全部节点**（含不可点的花色文字/图片标签）：
                # 定缺按钮本身常常没有标识（名字都是 Img/Btn），
                # 但其上方/周围有「万/条/筒」文字或牌面图片。
                # 找到标签后，点离它最近的可点按钮 —— 这样不依赖顺序猜测。
                labeled = []
                for b in base:
                    for sub in self._iter_nodes(b):
                        p = sub.get("payload") or {}
                        nm = str(sub.get("name") or "")
                        tex = str(p.get("texture") or "")
                        pnm = str(p.get("name") or "")
                        c = self._node_center(sub)
                        if bool(p.get("clickable")) and c is not None:
                            if c not in seen:
                                seen.add(c)
                                clickable.append((sub, c))
                        if c is None:
                            continue
                        for _cn, _en in (("万", "wan"), ("条", "tiao"),
                                         ("筒", "tong")):
                            if (_cn in nm or _cn in tex or _cn in pnm
                                    or _en in nm.lower()
                                    or _en in tex.lower()):
                                labeled.append((_cn, c))
                                break
                if not clickable:
                    return None
                # ① 名字/纹理精确命中（按钮自身带标识）
                if _suit_word:
                    for sub, c in clickable:
                        p = sub.get("payload") or {}
                        nm = str(sub.get("name") or "")
                        tex = str(p.get("texture") or "")
                        if (_suit_word in nm or _suit_word in tex
                                or _suit_word in str(p.get("name") or "")
                                or any(a in nm for a in _alias)
                                or any(a in tex for a in _alias)):
                            return c
                # ② **按花色标签就近定位**（用户 20:48 方案）：
                #    标签（万/条/筒 文字或牌面）与按钮在同一竖列，
                #    取 x 最近的可点按钮。
                if _suit_word:
                    _tags = [c for w, c in labeled if w == _suit_word]
                    if _tags:
                        _tc = _tags[0]
                        _best = min(
                            clickable,
                            key=lambda it: (abs(it[1][0] - _tc[0])
                                            + abs(it[1][1] - _tc[1])))
                        logger.info(
                            "[Poco] 定缺按标签定位：花色=%s 标签@%s → 按钮@%s",
                            _suit_word, _tc, _best[1])
                        return _best[1]
                # ③ 兜底按顺序。**顺序按实测校正**（用户 20:48）：
                #    日志显示 要「万」点 (896,731) 实际变成「筒」、
                #    要「条」点 (1170,731) 正确 → 该界面从左到右是
                #    **筒(896) / 条(1170) / 万(1444)**，不是 万/条/筒。
                _ORDER = {"筒": 0, "条": 1, "万": 2}
                _oi = _ORDER.get(_suit_word)
                if _oi is not None and _oi < len(clickable):
                    _sorted = sorted(clickable, key=lambda it: it[1][0])
                    _picked = _sorted[_oi]
                    _dbg = [(s.get("name"),
                             (s.get("payload") or {}).get("texture"),
                             c) for s, c in _sorted]
                    logger.warning(
                        "[Poco] 定缺无标识，按实测顺序(筒/条/万)取第 %d 个："
                        "花色=%s → %s；全部可点节点=%s",
                        _oi + 1, _suit_word, _picked[1], _dbg)
                    return _picked[1]
                return None
            except Exception:
                pass
            return None
        # ---- 跑得快专用结算/继续/再来一局（用户 11-12）----
        _pdk_btn = {
            "继续游戏": "pdk_continue", "jixuyouxi": "pdk_continue",
            "再来一局": "pdk_again", "zailiayiju": "pdk_again",
        }
        # **`结算` 不再映射到 `pdk_back`**（用户 12-17 明确「绝不点返回」）：
        # `PDKOverSinglePanel/Btns/Back` 是「返回」——点它会把机器人从房间
        # 退到茶馆，两台立刻不同步。麻将的 `_step_settle` 会去点「结算」，
        # 原来正是靠这个映射落到跑得快的「返回」按钮上。
        # 现在让它走下面的 `_path_map`（麻将 `over/BtnNext/AllOver`），
        # 跑得快界面下该路径不存在 → 返回 None → **什么都不点**。
        if name in _pdk_btn:
            _key = _pdk_btn[name]
            # 先按完整路径（带 /text），找不到再退回父级节点
            # （不同游戏版本可能没有 text 子节点）
            try:
                for n in self._find_by_path(root, self.PATHS[_key]):
                    c = self._node_center(n)
                    if c is not None:
                        return c
            except Exception:
                pass
            try:
                _parent = self.PATHS[_key][:-1]
                for n in self._find_by_path(root, _parent):
                    c = self._node_center(n)
                    if c is not None:
                        return c
            except Exception:
                pass
        # 路径优先（用户 11-10）：小局结算界面 BtnNext 下
        #   BtnNext/AllOver = 结算、BtnNext/Next = 继续游戏。
        # 关键词"结算"可能误中标题区（文本含"结算"），路径精确。
        _path_map = {"继续游戏": ["BtnNext", "Next"],
                     "结算": ["BtnNext", "AllOver"]}
        if name in _path_map:
            try:
                nodes = self._find_by_path(
                    root, self.PATHS["over"] + _path_map[name])
                if nodes:
                    return self._node_center(nodes[0])
            except Exception:
                pass
            # 路径没找到 → 直接返回 None。
            # **不能退到关键词匹配**（用户 14:55）：小局结算界面标题区有
            # 「结算」文字节点，关键词匹配会命中标题区 at (510,262)
            # → 误判大局结算、误点（点「结算」画面无变化 → 超时死循环）。
            return None
        # **准备按钮**：跑得快与麻将路径不同（用户 11-12）。
        # 跑得快优先点 ready 下的**文本节点**（实测点击需点文本），
        # 其次点 ready 容器；最后退回麻将 Waits/Btns 与关键词兜底。
        if name in ("zhunbei", "准备"):
            try:
                for key in ("pdk_ready_text", "pdk_ready"):
                    nodes = self._find_by_path(root, self.PATHS[key])
                    for n in nodes:
                        c = self._node_center(n)
                        if c is not None:
                            return c
            except Exception:
                pass
        # ---- GPS 弹窗关闭（所有玩家都要点）----
        if name in ("gps_close", "关闭GPS", "gps"):
            try:
                for n in self._find_by_path(root, self.PATHS["gps_close"]):
                    c = self._node_center(n)
                    if c is not None:
                        return c
            except Exception:
                pass
            return None
        kw_map = {"继续游戏": ["继续游戏"], "结算": ["结算"], "准备": ["准备"],
                  "同意": ["同意"], "再来一局": ["再来一局"],
                  # **报听 / 番鸡**（用户 11-12 补齐）：这两个功能原先只有
                  # 识图模板（baojiao / fanji），Poco 模式没有控件路径 →
                  # 荣昌（报听）、綦江（番鸡）在 Poco 模式下直接不可用。
                  # 这里按中文关键词在控件树里找，节点名/texture 含这些字即可。
                  "baojiao": ["报听", "报叫"], "报听": ["报听", "报叫"],
                  "fanji": ["番鸡"], "番鸡": ["番鸡"],
                  "hu": ["胡"], "peng": ["碰"], "gang": ["杠"],
                  "chi": ["吃"], "guo": ["过", "不要"]}
        # 「同意」：**先按邀请弹窗路径找**（用户 11-11「参考识图模式」）。
        # 识图模式用 tongyi 模板在结算区找「同意」；Poco 侧的邀请框在
        # RoomInvitePanel/Contens/Item/InBtns 下，按钮文字可能不是「同意」
        # 而是 BtnAgree 之类 → 关键词匹配不到就点不了同意，checker 会一直等。
        # 这里先按路径取 InBtns 下的按钮（取**可点击**节点，优先最后一个
        # = 确认/同意），找不到再退回关键词匹配。
        if name == "同意":
            try:
                btns = self._find_by_path(root, self.PATHS["invite"])
                cand = []
                for b in btns:
                    for sub in self._iter_nodes(b):
                        p = sub.get("payload") or {}
                        if bool(p.get("clickable")) and self._node_center(sub):
                            cand.append(sub)
                if cand:
                    return self._node_center(cand[-1])
                if btns:
                    return self._node_center(btns[0])
            except Exception:
                pass
            # 兜底（用户 11-12）：固定路径失效时，在"邀请**弹窗**"子树里找
            # 「同意」按钮。
            #
            # **必须严格限定为弹窗**（用户 11-12 实测踩坑）：
            # 原来只要节点名含 "invite" 就当邀请子树，结果把房间界面的
            # `inviteorjoin`（"邀请好友"按钮）当成了同意按钮
            # → detect_screen 把「跑得快准备界面」误判成「大局结算（有邀请）」
            # → 三台机器人全卡在结算流程（实测 10:06）。
            #
            # 收紧规则：
            #   · 子树节点名必须含 **panel**（RoomInvitePanel / InvitePanel…）
            #   · 且名字里不能是 inviteorjoin / invite_friend 这类操作按钮
            #   · 该子树内必须真的有含「同意」文字的节点，才认
            try:
                for n in self._iter_nodes(root):
                    nm = str(n.get("name") or "").lower()
                    if "invite" not in nm or "panel" not in nm:
                        continue
                    if "inviteorjoin" in nm:
                        continue
                    # 子树里必须有「同意」文字，且按钮可点
                    texts = [t for t in self._node_texts(n, depth=4) if t]
                    if not any("同意" in t for t in texts):
                        continue
                    _cand = []
                    for sub in self._iter_nodes(n):
                        sp = sub.get("payload") or {}
                        if not bool(sp.get("clickable")):
                            continue
                        # 可点节点自身或父级文本含「同意」
                        stx = self._node_texts(sub, depth=1)
                        if any("同意" in t for t in stx) and self._node_center(sub):
                            _cand.append(sub)
                    if _cand:
                        logger.info(
                            "[Poco] 「同意」按邀请弹窗兜底命中（弹窗=%r，候选 %d 个）",
                            n.get("name"), len(_cand))
                        return self._node_center(_cand[-1])
            except Exception:
                pass
        kws = kw_map.get(name, [name])
        c = self._button_center_by_keywords(root, kws)
        if c is not None:
            return c
        # **操作区兜底**（用户 11-12）：报听/番鸡/碰杠胡吃过 这类按钮
        # 常挂在 Operate/下方 下，节点名可能是拼音（Baojiao/Fanji/Hu…）
        # 或中文纹理。关键词没命中时，到操作区里按拼音别名再找一次。
        _op_alias = {
            "baojiao": ("Baojiao", "BaoTing", "BaojiaoBtn"),
            "报听": ("Baojiao", "BaoTing"),
            "fanji": ("Fanji", "FanJi"),
            "番鸡": ("Fanji", "FanJi"),
            "hu": ("Hu",), "peng": ("Peng",), "gang": ("Gang",),
            "chi": ("Chi",), "guo": ("Guo",),
        }
        # **结算面板按钮兜底**（用户 12-17 看真机画面确认）：
        # 綦江小局结算面板（"您赢了"）的按钮节点是
        #   Btns/BtnExit（申请解散）、Btns/BtnDesk（查看牌桌）、
        #   Btns/BtnShare（分享一下）、Btns/BtnNext（**继续游戏**）
        # 全是图片按钮、**没有中文 text** → 按"继续游戏"这个名字永远找不到
        # → 三台卡死（一台停在结算面板，另外两台在「已准备」干等）。
        _over_alias = {
            "继续游戏": ("BtnNext", "Next"),
            "继续": ("BtnNext", "Next"),
            "查看牌桌": ("BtnDesk",),
            "分享一下": ("BtnShare",),
            "申请解散": ("BtnExit",),
        }
        _oa = _over_alias.get(name)
        if _oa:
            try:
                for _o in self._find_by_path(root, self.PATHS["over"]):
                    for _sub in self._iter_nodes(_o):
                        _p = _sub.get("payload") or {}
                        if not bool(_p.get("clickable")):
                            continue
                        _nm = str(_sub.get("name") or "")
                        if any(_a == _nm for _a in _oa):
                            _c2 = self._node_center(_sub)
                            if _c2 is not None:
                                return _c2
            except Exception:
                pass
        _aliases = _op_alias.get(name)
        if _aliases:
            try:
                ops = self._find_by_path(root, self.PATHS["operate"])
                for o in ops:
                    for sub in self._iter_nodes(o):
                        p = sub.get("payload") or {}
                        if not bool(p.get("clickable")):
                            continue
                        nm = str(sub.get("name") or "")
                        tex = str(p.get("texture") or "")
                        if any(a == nm or a in nm for a in _aliases) or \
                                any(k in tex for k in kws):
                            _c = self._node_center(sub)
                            if _c is not None:
                                logger.info(
                                    "[Poco] 操作区兜底命中「%s」：节点=%r 纹理=%r at %s",
                                    name, nm, tex, _c)
                                return _c
            except Exception:
                pass
        # 「再来一局」：Poco 节点名是 BtnNext（用户 11-10 路径），
        # 无文本"再来一局" → 关键词匹配不到，按 AllOverPanel 路径找。
        if name == "再来一局":
            try:
                nodes = self._find_by_path(root,
                                           self.PATHS["over_all"] + ["BtnNext"])
                if nodes:
                    return self._node_center(nodes[0])
            except Exception:
                pass
        return None

    # ================== 跑得快（扑克）==================
    # 纹理编码（实测确认，对照截图逐张核对）：
    #   花色：h=黑桃♠  R=红桃♥  F=方块♦  M=梅花♣
    #   点数：A K Q J T(10) 9 8 7 6 5 4 3 2
    #   例：'ha'=A♠  'RQ'=Q♥  'F4'=4♦  'M8'=8♣  'MK'=K♣
    # 花色映射（大小写都认）：h=♠ R=♥ F=♦ M=♣
    _PDK_SUIT = {"h": "S", "H": "S", "R": "H", "r": "H",
                 "F": "D", "f": "D", "M": "C", "m": "C"}
    # **牌力值**（用户 11-12 确认的常规跑得快规则）：
    #   3 最小 … K 次大，A 再次，**2 最大**（2 不进顺子）
    # 注意这里不是朴素点数：2 的点数是 2，但牌力最大 → 单独映射。
    _PDK_RANK = {"3": 3, "4": 4, "5": 5, "6": 6, "7": 7, "8": 8,
                 "9": 9, "T": 10, "J": 11, "Q": 12, "K": 13,
                 "A": 14, "2": 15}

    def parse_pdk_card(self, tex: str):
        """解析扑克纹理 → (suit, rank) 元组；无法解析返回 None。

        suit ∈ {S,H,D,C}，rank ∈ 3..15（A=14，2=15 最大）。

        **兼容多种写法**（用户 11-13 实测遇到）：
          · 大小写混用：`hj`（j 小写）、`Ha`、`r10`
          · 点数用 T 或 10：`RT` / `R10`
          · 花色：h/H=♠ R/r=♥ F/f=♦ M/m=♣
        原来只认「大写 T」，遇到 `hj` / `R10` 全部解析失败 →
        手牌识别为 0 张（实测机器人2 报「手牌识别为 0 张」）。
        """
        if not tex or len(tex) < 2:
            return None
        t = str(tex).strip()
        if len(t) < 2:
            return None
        # 花色：取首字符（大小写都认）
        suit = self._PDK_SUIT.get(t[0]) or self._PDK_SUIT.get(t[0].upper())
        if suit is None:
            return None
        rank_str = t[1:].strip()
        rank = self._PDK_RANK.get(rank_str)
        if rank is None:
            # 大小写兼容：j/q/k/a → 大写；t → T(10)
            _up = rank_str.upper()
            rank = self._PDK_RANK.get(_up)
            if rank is None and _up == "10":
                rank = 10
        if rank is None:
            return None
        return (suit, rank)

    # ================= 幺地人（长牌，用户 11-17）=================

    def ydr_hand_cards(self, root: Optional[dict] = None) -> List:
        """读取幺地人手牌（texture 编号 1~21）。

        路径（用户提供）：
            `画布/面板区/YDRRoomPanel/内容区/gameview/hand/loc0/hand/single`
            → `bar_N/single_1/bar_M/card`，`card.payload.texture` = 1~21

        Returns: 编号列表（按列 x、再按行 y 排序，从左到右、从上到下）
        """
        root = root if root is not None else self._dump()
        if not root:
            return []
        out = []
        try:
            for single in self._find_by_path(root, self.PATHS["ydr_hand"]):
                for node in self._iter_nodes(single):
                    if not isinstance(node, dict):
                        continue
                    if str(node.get("name")) != "card":
                        continue
                    pl = node.get("payload") or {}
                    tex = pl.get("texture")
                    if tex in (None, ""):
                        continue
                    pos = pl.get("pos") or [0.0, 0.0]
                    x = float(pos[0]) if len(pos) > 0 else 0.0
                    y = float(pos[1]) if len(pos) > 1 else 0.0
                    out.append((x, y, str(tex)))
        except Exception:
            return []
        out.sort(key=lambda t: (round(t[0], 4), round(t[1], 4)))
        return [t[2] for t in out]

    def ydr_is_table(self, root: Optional[dict] = None) -> bool:
        """当前是否在幺地人牌桌（存在 YDRRoomPanel）。"""
        root = root if root is not None else self._dump()
        if not root:
            return False
        try:
            return bool(self._find_by_path(
                root, ["画布", "面板区", "YDRRoomPanel"]))
        except Exception:
            return False

    # ---------- 起牌 / 偷牌 / 出牌（用户 11-19 流程图）----------

    def ydr_phase(self, root: Optional[dict] = None) -> str:
        """判定幺地人当前所处阶段（用户 11-19 流程图）。

        Returns:
            "settle_over"   小局结算（YdrOverPanel）
            "settle_all"    大局结算（YdrAllOverPanel）
            "ready"         准备阶段
            "qi"            起牌阶段（stage/img + operate/qi）
            "tou"           偷牌阶段（stage/img + operate/tou）
            "play"          出牌阶段（hand/loc0/text_info）
            "wait"          其他（等待中）
        """
        root = root if root is not None else self._dump()
        if not root:
            return "wait"
        try:
            # ① 结算类（最优先，覆盖牌桌）
            if self._find_by_path(root, ["画布", "面板区", "YdrOverPanel"]):
                return "settle_over"
            if self._find_by_path(root, ["画布", "面板区", "YdrAllOverPanel"]):
                return "settle_all"
            # ② 准备
            if self._find_by_path(root, self.PATHS["ydr_ready"]):
                return "ready"
            if self._find_by_path(root, self.PATHS["ydr_ready_done"]):
                return "ready"
            # ③ 起牌 / 偷牌（**必须轮到我**：operate 存在）
            # 用户 11-20 实测：闲家还没轮到时 exp金operate 节点完全不存在，
            # 此时按钮一律灰色 → 不能误判成"不可起"。
            if self._find_by_path(root, ["画布", "面板区", "YDRRoomPanel",
                                         "内容区", "gameview", "operate"]):
                if self._find_by_path(root, self.PATHS["ydr_qi"]):
                    return "qi"
                if self._find_by_path(root, self.PATHS["ydr_tou"]):
                    return "tou"
                # **游戏中操作问询**（用户 11-20）：operate 里有
                # hu/tu/sha/pong/chi 任一按钮 → 轮到我做操作决策
                for _k in ("ydr_hu", "ydr_tuhuo", "ydr_sha",
                           "ydr_pong", "ydr_chi"):
                    if self._find_by_path(root, self.PATHS[_k]):
                        return "operate"
                # **扣牌阶段**（用户 12-11）：gameview/koupai（右下角【扣】）
                if self._find_by_path(root, self.PATHS["ydr_koupai"]):
                    return "kou"
            # ④ 出牌标志（手牌区 text_info = 该我出牌）
            if self._find_by_path(root, self.PATHS["ydr_play_tip"]):
                return "play"
            # ⑤ 兜底：有阶段标志但没操作按钮 → 可能动画中
            if self._find_by_path(root, self.PATHS["ydr_stage"]):
                return "wait"
            return "wait"
        except Exception:
            return "wait"

    def ydr_has_operate(self, root: Optional[dict] = None) -> bool:
        """当前是否**轮到我问询**（用户 11-20 实测关键信号）。

        实测对比：
          · 庄家轮到问询 → `gameview/operate` 存在（含 qi/guo/kou）
          · 闲家还没轮到 → **operate 节点完全不存在**

        所以 operate 的存在与否就是"该我了"的判据。
        """
        root = root if root is not None else self._dump()
        if not root:
            return False
        try:
            return bool(self._find_by_path(
                root, ["画布", "面板区", "YDRRoomPanel", "内容区", "gameview",
                       "operate"]))
        except Exception:
            return False

    def ydr_has_stage_flag(self, root: Optional[dict] = None) -> bool:
        """是否有阶段标志（起牌/偷牌阶段共用 `gameview/stage/img`）。"""
        root = root if root is not None else self._dump()
        if not root:
            return False
        try:
            return bool(self._find_by_path(root, self.PATHS["ydr_stage"]))
        except Exception:
            return False

    def _ydr_btn_state(self, root: dict, key: str) -> dict:
        """判定某个操作按钮的状态（是否存在 / 是否可用 / 依据）。

        Returns: {"present": bool, "enabled": bool, "center": (x,y)|None,
                  "basis": str}  basis 说明判定依据，便于校准。
        """
        out = {"present": False, "enabled": False, "center": None, "basis": ""}
        try:
            nodes = self._find_by_path(root, self.PATHS[key])
        except Exception:
            return out
        if not nodes:
            out["basis"] = "节点不存在"
            return out
        out["present"] = True
        n = nodes[0]
        pl = n.get("payload") or {}
        tex = str(pl.get("texture") or "")
        vis = pl.get("visible")
        clk = pl.get("clickable")
        out["center"] = self._node_center(n)
        # ① texture 含"灰"/"disabled" → 置灰不可用
        _low = tex.lower()
        if ("灰" in tex) or ("disabled" in _low) or ("gray" in _low):
            out["enabled"] = False
            out["basis"] = "texture=%r（判定为置灰）" % tex
            return out
        # ② texture 含"亮"/"normal"/具体颜色 → 可用
        if tex and ("亮" in tex or "green" in _low or "橙色" in tex
                    or "红色" in tex or "按钮" in tex):
            out["enabled"] = True
            out["basis"] = "texture=%r（判定为高亮）" % tex
            return out
        # ③ 回退：visible
        if vis is False:
            out["enabled"] = False
            out["basis"] = "visible=False"
            return out
        # ④ 默认：节点存在即可用
        out["enabled"] = True
        out["basis"] = "默认（tex=%r vis=%r click=%r）" % (tex, vis, clk)
        return out

    def ydr_qi_state(self, root: Optional[dict] = None) -> dict:
        """【起】按钮状态。可起=高亮，不可起=置灰。"""
        root = root if root is not None else self._dump()
        if not root:
            return {"present": False, "enabled": False, "center": None,
                    "basis": "无控件树"}
        return self._ydr_btn_state(root, "ydr_qi")

    def ydr_tou_state(self, root: Optional[dict] = None) -> dict:
        """【偷】按钮状态。可偷=高亮，不可偷=置灰。"""
        root = root if root is not None else self._dump()
        if not root:
            return {"present": False, "enabled": False, "center": None,
                    "basis": "无控件树"}
        return self._ydr_btn_state(root, "ydr_tou")

    def ydr_can_play_flag(self, root: Optional[dict] = None) -> bool:
        """**出牌标志**：`gameview/hand/loc0/text_info` 存在即可出牌。

        流程图说明：
          1. 进入游戏中阶段时庄家出牌
          2. 游戏中玩家吃碰杀吐后该出牌
        """
        root = root if root is not None else self._dump()
        if not root:
            return False
        try:
            return bool(self._find_by_path(root, self.PATHS["ydr_play_tip"]))
        except Exception:
            return False

    def mj_banker_side(self, root: Optional[dict] = None) -> str:
        """**麻将**：本机相对庄家的身份（用户 12-01）。

        Returns:
          "dealer"  = 本机是庄家（下方有 Zhuang 节点）
          "down"    = 本机是庄家下家（左方有 Zhuang → 庄在我左方）
          "up"      = 本机是庄家对家（上方有 Zhuang）
          "up2"     = 本机是庄家上家（右方有 Zhuang）
          ""        = 未识别（还没到牌局界面 / 路径不匹配）
        """
        root = root if root is not None else self._dump()
        if not root:
            return ""
        try:
            if self._find_by_path(root, self.PATHS["mj_zhuang_down"]):
                return "dealer"
            if self._find_by_path(root, self.PATHS["mj_zhuang_left"]):
                return "down"
            if self._find_by_path(root, self.PATHS["mj_zhuang_up"]):
                return "up"
            if self._find_by_path(root, self.PATHS["mj_zhuang_right"]):
                return "up2"
        except Exception:
            return ""
        return ""


    # ---- 綦江麻将：鸡牌统计（用户 12-17）----
    #
    # 用户给定路径（小局结算面板，本家视角）：
    #   手牌：…/OverPanel/内容区/Items/bar_0/Cards/Hands
    #   胡牌：…/OverPanel/内容区/Items/bar_0/Cards/HuCard/Card1
    #   **不计**：…/Cards/HuCard/CardJi 下的 State
    # 计数口径：这些子树里**有 `State` 子节点**的牌张数量。
    _QJ_CARDS = ["画布", "面板区", "麻将牌桌", "内容区", "房间面板管理",
                 "房间面板", "OverPanel", "内容区", "Items", "bar_0", "Cards"]

    def _qj_count_state_cards(self, node) -> int:
        """数子树里「有 `State` 子节点」的牌张数量。"""
        n = 0
        try:
            for sub in self._iter_nodes(node):
                for ch in (sub.get("children") or []):
                    if isinstance(ch, dict) and \
                            str(ch.get("name") or "") == "State":
                        n += 1
                        break
        except Exception:
            pass
        return n

    def qj_ji_count(self, root: Optional[dict] = None) -> int:
        """綦江麻将：本小局的**鸡牌数量**（用户 12-17）。

        = 手牌区（Hands）里"有 State 的牌张" + 胡牌区（HuCard/Card1）里
          "有 State 的牌张"；**HuCard/CardJi 下的 State 不计**。

        Returns: 鸡牌数；结算面板不存在时返回 **-1**（调用方据此跳过）。
        """
        root = root if root is not None else self._dump()
        if not root:
            return -1
        try:
            _hands = self._find_by_path(root, self._QJ_CARDS + ["Hands"])
            _card1 = self._find_by_path(
                root, self._QJ_CARDS + ["HuCard", "Card1"])
        except Exception:
            return -1
        if not _hands and not _card1:
            return -1
        total = 0
        for n in _hands:
            total += self._qj_count_state_cards(n)
        for n in _card1:
            total += self._qj_count_state_cards(n)
        return total

    def invite_ok_center(self, root: Optional[dict] = None):
        """**重开局邀请弹窗**的「确定/接受」按钮中心（用户 12-18 真机确认）。

        实测 5003（screen=settle_jiesuan）弹窗结构：
```
RoomInvitePanel (0.5,0.5) → Contens (0.5,0.5) → InBtns (0.65872,0.57332)
    cancel  clk=True pos=[0.59632,0.57332] sz=[0.1248,0.1005]   ← 取消
    ok      clk=True pos=[0.72112,0.57332] sz=[0.1248,0.1005]   ← **要点的**
```
        弹窗盖住结算面板 → 机器人一直点【继续游戏】被弹窗吃掉 →
        卡在结算界面（另两台已正常进房），这个 bug 反复出现多次。

        Returns: (x, y) 设备坐标；没有弹窗返回 None。
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            for node in self._find_by_path(root, self.PATHS["invite"]):
                for sub in self._iter_nodes(node):
                    pl = sub.get("payload") or {}
                    if not bool(pl.get("clickable")):
                        continue
                    if str(sub.get("name") or "").lower() != "ok":
                        continue
                    c = self._node_center(sub)
                    if c is not None:
                        return c
        except Exception:
            pass
        return None

    def settle_tap_prompt(self, root: Optional[dict] = None) -> bool:
        """屏幕上是否有「**点击屏幕任意位置**进入结算」提示（用户 12-17 真机截图）。

        綦江小局结束后会出现这个提示（胡牌动画播完），**必须点一下屏幕**
        才会进结算面板；不点就一直停在这里（实测 00:00 第6/8局）。
        """
        root = root if root is not None else self._dump()
        if not root:
            return False
        try:
            for n in self._iter_nodes(root):
                tx = str((n.get("payload") or {}).get("text") or "")
                if "点击屏幕任意位置" in tx:
                    return True
        except Exception:
            pass
        return False

    def qj_describe_panel(self, root: Optional[dict] = None,
                          limit: int = 60) -> str:
        """**诊断用**：把小局结算面板里鸡牌相关的结构压成一行文本。

        用来核对「State 到底挂在哪一层」「胡牌者那台的 HuCard 长什么样」。
        只在綦江 + 统计开启时打一条，别刷屏。
        """
        root = root if root is not None else self._dump()
        if not root:
            return "root=None"
        out = []
        for _tag, _path in (
                ("Hands", ["Hands"]),
                ("Card1", ["HuCard", "Card1"]),
                ("CardJi", ["HuCard", "CardJi"])):
            try:
                nodes = self._find_by_path(root, self._QJ_CARDS + _path)
            except Exception:
                nodes = []
            if not nodes:
                out.append("%s=无" % _tag)
                continue
            _items = []
            for n in nodes:
                for sub in self._iter_nodes(n):
                    _nm = str(sub.get("name") or "")
                    _pl = (sub.get("payload") or {})
                    _kids = [str((c or {}).get("name") or "")
                             for c in (sub.get("children") or [])
                             if isinstance(c, dict)]
                    if _nm and _nm != "State":
                        _items.append("%s{%s}%s" % (
                            _nm, ",".join(_kids[:3]),
                            "!" if "State" in _kids else ""))
                    if len(_items) >= limit:
                        break
            out.append("%s[%d]=%s" % (_tag, len(nodes), " ".join(_items)))
        return " | ".join(out)

    def qj_is_hu(self, root: Optional[dict] = None) -> bool:
        """本家这一小局是否**胡牌**。

        实测结构（22:31 诊断）：
```
Hands[1] = Hands{13,12,…,1}  → 每个牌张 bar 有子节点 Bg+Card，
                               **鸡牌**多一个 `State`（例：`3{Bg,Card,State}`）
Card1[2] = Card1{Bg,Card,Hu} ← 胡牌牌张带 `Hu`（**没有 State**）
CardJi[2]= CardJi{Bg,Card,State} ← 番鸡牌，用户明确**不计**
```
        所以判据是：`HuCard/Card1` 里存在**带 `Hu` 或 `Card` 子节点的牌张**
        —— 原来我看 `State`，而 Card1 里根本没有 State → 三台都不算胡牌。
        """
        root = root if root is not None else self._dump()
        if not root:
            return False
        try:
            for n in self._find_by_path(
                    root, self._QJ_CARDS + ["HuCard", "Card1"]):
                for sub in self._iter_nodes(n):
                    _kids = {str((c or {}).get("name") or "")
                             for c in (sub.get("children") or [])
                             if isinstance(c, dict)}
                    if _kids & {"Hu", "Card"}:
                        return True
            return False
        except Exception:
            return False

    def ydr_banker_side(self, root: Optional[dict] = None) -> str:
        """判断本机是庄家还是闲家，以及哪个位置是庄。

        Returns: "down" / "left" / "right" / ""
          down  = 本机是庄
          left  = 闲1 是庄（本机是闲）
          right = 闲2 是庄（本机是闲）
        """
        root = root if root is not None else self._dump()
        if not root:
            return ""
        try:
            if self._find_by_path(root, self.PATHS["ydr_banker"]):
                return "down"
            if self._find_by_path(root, self.PATHS["ydr_banker_left"]):
                return "left"
            if self._find_by_path(root, self.PATHS["ydr_banker_right"]):
                return "right"
        except Exception:
            pass
        return ""

    def ydr_has_ready_done(self, root: Optional[dict] = None) -> bool:
        """是否已准备（小局结算准备阶段的 `wait/down/ready`）。"""
        root = root if root is not None else self._dump()
        if not root:
            return False
        try:
            return bool(self._find_by_path(root, self.PATHS["ydr_ready_done"]))
        except Exception:
            return False

    # ---------- 游戏中操作（用户 11-20）----------

    def ydr_operate_buttons(self, root: Optional[dict] = None) -> dict:
        """列出当前 operate 区出现的所有操作按钮及中心坐标。

        Returns: {"hu": (x,y)|None, "tu": ..., "sha": ..., "pong": ...,
                  "chi": ..., "guo": ..., "qi": ..., "tou": ...}
        """
        root = root if root is not None else self._dump()
        keys = {"hu": "ydr_hu", "tu": "ydr_tuhuo", "sha": "ydr_sha",
                "pong": "ydr_pong", "chi": "ydr_chi", "guo": "ydr_guo",
                "qi": "ydr_qi", "tou": "ydr_tou"}
        out = {k: None for k in keys}
        if not root:
            return out
        for name, key in keys.items():
            try:
                nodes = self._find_by_path(root, self.PATHS[key])
                if nodes:
                    out[name] = self._node_center(nodes[0])
            except Exception:
                pass
        return out

    def ydr_card_center(self, root: Optional[dict] = None,
                        tex: str = "") -> Optional[Tuple[int, int]]:
        """在手牌区（loc0）找指定 tex 的牌，返回**设备坐标**。

        手牌节点：gameview/hand/loc0/hand/single/card
        card.payload.texture 即牌面编号（1~21）。
        若有多张相同，返回**最右侧**一张（出牌习惯）。

        Returns: (x, y) 设备像素坐标，找不到返回 None。
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            singles = self._find_by_path(root, self.PATHS["ydr_hand"])
            best = None      # (x, y) 相对坐标（取 single/bar 层）
            best_x = -1.0
            # 结构（实测）：
            #   loc0/hand/single/bar_N/card(tex)
            # card 的 y 是子图层偏移（>1.0），坐标要取 bar_N/single 层的
            stack = [(n, None, None) for n in (singles or [])]
            while stack:
                n, col_x, col_y = stack.pop()
                if not isinstance(n, dict):
                    continue
                nm = str(n.get("name") or "")
                pl = n.get("payload") or {}
                ppos = pl.get("pos")
                if nm in ("single", "bar_N") or nm.startswith("bar_"):
                    if ppos:
                        col_x = float(ppos[0])
                        col_y = float(ppos[1])
                elif nm == "card":
                    t = str(pl.get("texture") or "")
                    digits = ""
                    for ch in t:
                        if ch.isdigit():
                            digits += ch
                        else:
                            break
                    if (digits == str(tex) and col_x is not None
                            and col_x >= best_x):
                        best_x = col_x
                        best = (col_x, col_y)
                for c in (n.get("children") or []):
                    stack.append((c, col_x, col_y))
            if best is None:
                return None
            # 相对坐标 → 设备像素（**真实屏幕尺寸**，用户 12-11）
            # 原来硬编码 2340x1080（MuMu 模拟器），真机是 2616x1212
            # → 坐标偏 → 点到别的控件 → 牌打不出去 → 无限重复出牌。
            _sw = int(getattr(self, "_screen_w", 0) or 0)
            _sh = int(getattr(self, "_screen_h", 0) or 0)
            if _sw <= 0 or _sh <= 0:
                # 兜底：横屏取 宽>高（游戏都是横屏渲染）
                _sw, _sh = 2340, 1080
                logger.warning(
                    "[Poco] 屏幕尺寸未知，坐标换算用默认 %dx%d"
                    "（真机/非 2340x1080 会点偏）", _sw, _sh)
            return (int(best[0] * _sw), int(best[1] * _sh))
        except Exception:
            return None

    def ydr_chow_options(self, root: Optional[dict] = None) -> List[dict]:
        """读取吃二级选择的组合列表（用户 11-20）。

        Returns: [{"side": "left"/"right", "center": (x,y),
                   "cards": [tex,...], "tuo": 预期坨}]
            cards = 该方案手牌组合的 tex（不含被吃的那张）
        """
        root = root if root is not None else self._dump()
        out = []
        if not root:
            return out
        try:
            cw = self._find_by_path(root, self.PATHS["ydr_chowview"])
            if not cw:
                return out          # 没有弹窗
            # **按 bar_N 分组**（用户 12-11）：实测结构
            #   chowview/left  → bar_0, bar_1   （左边可有 2 组）
            #   chowview/right → bar_0          （右边 1 组）
            # 原来用 `_collect_card_tex(left节点)` 把整个 left 的牌一起收，
            # → left 的 2 组合并成 1 组，只能读到 2 组（实际 3 组）。
            for side, key in (("left", "ydr_chow_left"),
                              ("right", "ydr_chow_right")):
                nodes = self._find_by_path(root, self.PATHS[key])
                if not nodes:
                    continue
                for _bar in self._chow_bars(nodes[0]):
                    cards = self._collect_card_tex([_bar])
                    if not cards:
                        continue
                    center = self._node_center(_bar)
                    if center is None:
                        continue
                    # 预期坨：红牌个数（吃卯坨数规则，用户 11-20）
                    tuo = sum(1 for x in cards
                              if x.isdigit() and _ydrC.is_red(int(x)))
                    out.append({"side": side, "center": center,
                                "cards": cards, "tuo": tuo})
        except Exception:
            pass
        return out

    def _chow_bars(self, side_node) -> List[dict]:
        """取出 side 节点下每个 **bar_N**（一组吃法）（用户 12-11）。

        实测：chowview/left 下有 bar_0、bar_1 两个（2 组吃法），
        chowview/right 下有 bar_0 一个（1 组）。
        兼容旧结构（side 节点直接挂 card1/card2，没有 bar_N）：
        此时把 side 节点本身当作唯一一组。
        """
        bars = []
        stack = [side_node]
        while stack:
            n = stack.pop()
            if not isinstance(n, dict):
                continue
            nm = str(n.get("name") or "")
            if nm.startswith("bar_"):
                bars.append(n)
                continue        # bar 内不再找 bar
            stack.extend(n.get("children") or [])
        if bars:
            # 按 bar 序号排序（bar_0, bar_1, …）→ 稳定顺序
            def _k(b):
                nm2 = str(b.get("name") or "")
                try:
                    return int(nm2.split("_")[-1])
                except Exception:
                    return 999
            bars.sort(key=_k)
            return bars
        # 旧结构：side 节点本身就是一组
        return [side_node]

    def ydr_playcard_with_loc(self, root: Optional[dict] = None
                              ) -> Tuple[Optional[str], Optional[str]]:
        """读被操作牌 tex + 其所在 loc（用户 12-09）。

        同级操作的优先级按被操作牌位置判定：**loc0 > loc3 > loc1**。
          loc0 = 本家摸牌/打牌（最高优先）
          loc3 = 上家（次之）
          loc1 = 下家（最低）

        Returns: (tex, loc) —— loc ∈ "loc0"/"loc1"/"loc3"；读不到返回 (None, None)
        """
        root = root if root is not None else self._dump()
        if not root:
            return None, None
        # **按 loc0 > loc3 > loc1 的优先顺序查找**（用户 12-09）
        for _loc in ("loc0", "loc3", "loc1"):
            key = "ydr_playcard2" if _loc == "loc3" else (
                "ydr_playcard0" if _loc == "loc0" else "ydr_playcard1")
            try:
                nodes = self._find_by_path(root, self.PATHS[key])
                for n in nodes or []:
                    t = str((n.get("payload") or {}).get("texture") or "")
                    digits = ""
                    for ch in t:
                        if ch.isdigit():
                            digits += ch
                        else:
                            break
                    if digits:
                        return digits, _loc
            except Exception:
                continue
        return None, None

    def ydr_playcard_tex(self, root: Optional[dict] = None) -> Optional[str]:
        """读各家 playcardviews 的牌 tex（被吃/碰/杀/吐的目标）。

        用户 11-20 提供路径：
          loc0 = 本家摸牌/打牌
          loc1 = 下家
          loc2 = 上家

        Returns: 第一个读到的 tex（纯数字字符串），无则 None。
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        _diag = []
        for key in ("ydr_playcard0", "ydr_playcard1", "ydr_playcard2"):
            try:
                nodes = self._find_by_path(root, self.PATHS[key])
                _found = []
                for n in nodes or []:
                    t = str((n.get("payload") or {}).get("texture") or "")
                    _found.append(t)
                    digits = ""
                    for ch in t:
                        if ch.isdigit():
                            digits += ch
                        else:
                            break
                    if digits:
                        return digits
                _diag.append("%s:%d个%s" % (key.split("_")[-1],
                                            len(nodes or []), _found[:3]))
            except Exception:
                _diag.append("%s:异常" % key.split("_")[-1])
        # **诊断**（用户 12-09）：三个 playcardviews 都读不到牌时记录细节
        try:
            _cw = None
            try:
                _cw = self.ydr_chowview_eaten(root)
            except Exception:
                pass
            logger.warning("[诊断/被吃牌] playcardviews 全空: %s | chowview=%r",
                           " ".join(_diag), _cw)
        except Exception:
            pass
        return None

    def ydr_chowview_eaten(self, root: Optional[dict] = None) -> Optional[str]:
        """读 chowview/card 的 tex = 被吃的那张牌（用户 11-20）。

        Returns: 纯数字 tex 字符串（如 '12'），无弹窗返回 None。
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            cw = self._find_by_path(root, self.PATHS["ydr_chowview"])
            if not cw:
                return None
            stack = list(cw)
            while stack:
                n = stack.pop()
                if not isinstance(n, dict):
                    continue
                if str(n.get("name")) == "card":
                    t = str((n.get("payload") or {}).get("texture") or "")
                    digits = ""
                    for ch in t:
                        if ch.isdigit():
                            digits += ch
                        else:
                            break
                    if digits:
                        return digits
                stack.extend(n.get("children") or [])
        except Exception:
            pass
        return None

    def ydr_chow_pick_matching(self, root: Optional[dict] = None,
                               want_pair: Optional[List] = None,
                               ) -> Optional[Tuple]:
        """选择**决策层想要的组合**（用户 11-20）。

        Args:
            want_pair: 决策层选中的组合（2 张手牌 tex，如 [12, 11]
              = 三四+二五）。界面选项 cards 与之排序后相等 → 点它。

        匹配失败 → 回退"坨最高"（由调用方日志记录不一致）。
        Returns: (x, y, matched: bool) 或 None
        """
        opts = self.ydr_chow_options(root)
        if not opts:
            return None
        if want_pair:
            _want = sorted(int(x) for x in want_pair)
            for o in opts:
                try:
                    _cards = sorted(int(x) for x in (o.get("cards") or []))
                except (TypeError, ValueError):
                    continue
                if _cards == _want:
                    c = o["center"]
                    return (c[0], c[1], True)
        best = max(opts, key=lambda o: o["tuo"])
        c = best["center"]
        return (c[0], c[1], False)

    def ydr_chow_pick_best(self, root: Optional[dict] = None) -> Optional[Tuple]:
        """从吃选择弹窗中挑**坨数最高**的组合并返回其坐标。

        Returns: (x, y) 或 None（无弹窗/无组合）
        """
        opts = self.ydr_chow_options(root)
        if not opts:
            return None
        best = max(opts, key=lambda o: o["tuo"])
        return best["center"]

    def _collect_card_tex(self, nodes) -> List:
        """递归收集节点树里所有牌的 texture 编号（前导数字）。

        实测节点名（用户 11-20）：
          · 牌桌区（disable）：`card`
          · 碰牌区（fixed/group）：`card1` / `card2` / `card3`（每张一组）
        所以匹配 `card` 或 `cardN`。
        """
        out = []
        stack = list(nodes or [])
        while stack:
            n = stack.pop()
            if not isinstance(n, dict):
                continue
            _nm = str(n.get("name") or "")
            if _nm == "card" or (_nm.startswith("card")
                                 and _nm[4:].isdigit()):
                t = (n.get("payload") or {}).get("texture")
                if t not in (None, ""):
                    digits = ""
                    for ch in str(t):
                        if ch.isdigit():
                            digits += ch
                        else:
                            break
                    if digits:
                        out.append(digits)
            stack.extend(n.get("children") or [])
        return out

    def ydr_meld_groups(self, root: Optional[dict] = None) -> List[dict]:
        """按 bar_N 分组读碰牌区（用户 11-20 纠正后）。

        Returns: [{"cards": [tex,...], "icon": str|None,
                   "type": "peng"/"sha"/"tu"/"chi"/"unknown",
                   "tuo": int, "mao": 1}]
        """
        root = root if root is not None else self._dump()
        out = []
        if not root:
            return out
        try:
            # 限定在 loc0 的 fixed（碰牌区容器，可能有多个实例）内找 bar_N
            # （loc0 子树还有手牌区自己的 bar_N，必须排除）
            _p_fixed = self.PATHS["ydr_hand"][:5] + ["loc0", "fixed"]
            roots = self._find_by_path(root, _p_fixed)
            if not roots:
                # **诊断**（用户 12-09）：路径没命中时打印，定位读不到原因
                try:
                    logger.warning(
                        "[诊断/meldgroups] fixed 路径未命中: %s | "
                        "meldzone_cards=%d张",
                        _p_fixed, len(self.ydr_meldzone_cards(root) or []))
                except Exception:
                    pass
                return out
            bars = []
            stack = list(roots)
            while stack:
                n = stack.pop()
                if not isinstance(n, dict):
                    continue
                nm = str(n.get("name") or "")
                if nm.startswith("bar_"):
                    bars.append(n)
                    continue        # bar 内不再找 bar
                stack.extend(n.get("children") or [])
            if not bars:
                try:
                    logger.warning(
                        "[诊断/meldgroups] fixed 命中%d个但无 bar_ 节点",
                        len(roots))
                except Exception:
                    pass
            for bar in bars:
                cards = []
                icon = None
                sub = [bar]
                while sub:
                    n = sub.pop()
                    if not isinstance(n, dict):
                        continue
                    try:
                        nm = str(n.get("name") or "")
                        pl = n.get("payload") or {}
                        if pl is None:
                            pl = {}
                        tex_raw = pl.get("texture")
                        if not isinstance(tex_raw, (str, int, float)):
                            tex_raw = ""
                    except Exception:
                        continue
                    nm = str(n.get("name") or "")
                    if nm == "icon":
                        icon = str(tex_raw or "")
                    elif nm == "card" or (nm.startswith("card")
                                          and nm[4:].isdigit()):
                        t = str(tex_raw or "")
                        digits = ""
                        for ch in t:
                            if ch.isdigit():
                                digits += ch
                            else:
                                break
                        if digits:
                            cards.append(int(digits))
                    sub.extend(n.get("children") or [])
                if not cards:
                    # **诊断**（用户 12-09）：bar 里读不到 card，记录结构
                    try:
                        _names = [c.get("name") for c in
                                  (bar.get("children") or [])][:8]
                        _all = []
                        for _n in self._iter_nodes(bar):
                            _pl = _n.get("payload") or {}
                            _nm = str(_n.get("name") or "")
                            if _pl.get("texture") or _nm in ("card", "icon"):
                                _all.append("%s:%s" % (
                                    _nm, str(_pl.get("texture"))[:12]))
                        logger.warning(
                            "[诊断/meldgroups] bar 无card: 子=%s 全部=%s",
                            _names, _all[:10])
                    except Exception:
                        pass
                    continue
                # 类型判定（icon 可能为 None）
                icon = icon or ""
                if "sha" in icon:
                    typ = "sha"
                elif "peng" in icon:
                    typ = "peng"
                elif "chi" in icon:
                    typ = "chi"
                elif "tu" in icon:
                    typ = "tu"
                else:
                    # **无 icon 时按构成判定**（用户 11-20）：
                    # 实测有的组不带 icon（如 平八×2+长三 吃卯、ABC 特吃），
                    # 不能按张数一律当碰卯。
                    n_cards = len(cards)
                    uniq = set(cards)
                    if n_cards == 3:
                        if len(uniq) == 1:
                            typ = "peng"           # 3 张相同
                        elif uniq == {10, 11, 12}:
                            typ = "chi_abc"        # 高脚+二五+三四
                        else:
                            # 检查 AA+B：某牌 2 张 + 一张，值和14
                            ok_ab = False
                            from collections import Counter as _Cnt
                            cc = _Cnt(cards)
                            for av, an in cc.items():
                                if an >= 2:
                                    bv = _ydrC.card_value(av)
                                    for other in uniq:
                                        if other != av and                                                 _ydrC.card_value(other) +                                                 bv == 14:
                                            ok_ab = True
                            # 亦可能三张互配（如 A+B 两张值和14 + 任意
                            # 与其中一张同牌）——宽松判定：
                            if not ok_ab:
                                vs = [_ydrC.card_value(x) for x in cards]
                                for i in range(3):
                                    for j in range(3):
                                        if i == j:
                                            continue
                                        if vs[i] + vs[j] == 14:
                                            ok_ab = True
                            typ = "chi" if ok_ab else "unknown"
                    else:
                        typ = {4: "sha", 5: "tu"}.get(n_cards, "unknown")
                # 坨数
                reds = sum(1 for x in cards if _ydrC.is_red(x))
                if typ == "sha":
                    # 杀卯：组内同牌，红12/黑6
                    tuo = 12 if _ydrC.is_red(cards[0]) else 6
                elif typ == "tu":
                    tuo = 16 if _ydrC.is_red(cards[0]) else 8
                elif typ == "peng":
                    tuo = 8 if _ydrC.is_red(cards[0]) else 4
                elif typ == "chi_abc":
                    # ABC 特吃：高脚(红)+二五(黑)+三四(红) = 2坨
                    tuo = 2
                else:
                    # 吃卯：坨 = 红牌个数
                    tuo = reds
                out.append({"cards": cards, "icon": icon, "type": typ,
                            "tuo": tuo, "mao": 1})
        except Exception:
            pass
        return out

    def ydr_meldzone_cards(self, root: Optional[dict] = None) -> List:
        """**本机碰牌区**（实际化的卯）tex 列表（用户 11-20）。

        路径：gameview/hand/loc0/fixed/group
        """
        root = root if root is not None else self._dump()
        if not root:
            return []
        try:
            return self._collect_card_tex(
                self._find_by_path(root, self.PATHS["ydr_meld0"]))
        except Exception:
            return []

    def ydr_desk_cards(self, root: Optional[dict] = None) -> List:
        """**牌桌区**（摸出来没人要的牌）tex 列表（用户 11-20）。

        路径：gameview/disable —— 所有玩家打出的牌都在这里，
        用于**番牌绝张**判断（某番牌已出现 4 张 = 绝张）。
        """
        root = root if root is not None else self._dump()
        if not root:
            return []
        try:
            return self._collect_card_tex(
                self._find_by_path(root, self.PATHS["ydr_desk"]))
        except Exception:
            return []

    def ydr_all_visible_cards(self, root: Optional[dict] = None) -> List:
        """**全现牌收集**（用户 11-20）：三家碰牌区 + 弃牌区(牌桌区)。

        用于散牌"剩余可见度"排序——已现越多，手中这张越难等来配对。

        Returns: tex 字符串列表（各区域所有牌）
        """
        root = root if root is not None else self._dump()
        out = []
        for key in ("ydr_meld0", "ydr_meld1", "ydr_meld2", "ydr_desk"):
            try:
                node = self._find_by_path(root, self.PATHS[key])
                out.extend(self._collect_card_tex(node))
            except Exception:
                continue
        return out

    def ydr_fan_exhausted(self, root: Optional[dict] = None) -> dict:
        """番牌绝张情况（用户 11-20）。

        番牌 = 幺四(5)、地牌(1)、人牌(16)，各 5 张（用户 11-20）。
        绝张 = 该番牌 5 张全现。

        Returns: {tex: {"visible": int, "exhausted": bool}}
        """
        root = root if root is not None else self._dump()
        desk = self.ydr_desk_cards(root)
        out = {}
        for t in sorted(_ydrC.YDR_CARDS):
            seen = sum(1 for x in desk if x == str(t))
            # **每张牌 5 张**（用户 11-20）：5 张全现 = 绝张
            out[str(t)] = {"visible": seen, "exhausted": seen >= 5}
        return out

    def ydr_settle_click(self, which: str,
                         root: Optional[dict] = None) -> Optional[Tuple[int, int]]:
        """返回幺地人结算按钮的中心坐标（用户 11-20）。

        Args:
            which: "next"(准备开始) / "jiesuan"(进入结算) / "onegame"(再来一局)

        Returns: (x, y) 或 None
        """
        key = {"next": "ydr_over_next",
               "jiesuan": "ydr_over_jiesuan",
               "onegame": "ydr_allover_onegame"}.get(which)
        if not key:
            return None
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            nodes = self._find_by_path(root, self.PATHS[key])
            if nodes:
                return self._node_center(nodes[0])
        except Exception:
            pass
        return None

    def ydr_settle_buttons(self, root: Optional[dict] = None) -> dict:
        """结算界面的按钮可定位情况。

        Returns: {"next": (x,y)|None, "jiesuan": (x,y)|None,
                  "onegame": (x,y)|None}
        """
        root = root if root is not None else self._dump()
        out = {"next": None, "jiesuan": None, "onegame": None}
        if not root:
            return out
        for key, name in (("ydr_over_next", "next"),
                          ("ydr_over_jiesuan", "jiesuan"),
                          ("ydr_allover_onegame", "onegame")):
            try:
                nodes = self._find_by_path(root, self.PATHS[key])
                if nodes:
                    out[name] = self._node_center(nodes[0])
            except Exception:
                pass
        return out

    def ydr_is_banker(self, root: Optional[dict] = None) -> bool:
        """本机是否庄家（用户 11-17）。

        路径：`.../gameview/identity/down/button/banker/normal`
        有节点 = 庄家（坨数门槛 34），无节点 = 闲家（门槛 33）。
        """
        root = root if root is not None else self._dump()
        if not root:
            return False
        try:
            return bool(self._find_by_path(root, self.PATHS["ydr_banker"]))
        except Exception:
            return False

    def ydr_has_ready(self, root: Optional[dict] = None) -> bool:
        """是否有【准备】按钮。"""
        root = root if root is not None else self._dump()
        if not root:
            return False
        try:
            return bool(self._find_by_path(root, self.PATHS["ydr_ready"]))
        except Exception:
            return False

    def ydr_has_guo(self, root: Optional[dict] = None) -> bool:
        """是否有【过】按钮（依次询问，需计数判断全员）。"""
        root = root if root is not None else self._dump()
        if not root:
            return False
        try:
            return bool(self._find_by_path(root, self.PATHS["ydr_guo"]))
        except Exception:
            return False

    def ydr_ready_center(self, root: Optional[dict] = None):
        """【准备】按钮坐标。

        先取 `文本(TMP)_2`；取不到就逐级向上找 `ready` 容器的坐标。
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            nodes = self._find_by_path(root, self.PATHS["ydr_ready"])
            for n in nodes:
                c = self._node_center(n)
                if c:
                    return c
            # 兜底：ready 容器
            for n in self._find_by_path(root, ["画布", "面板区", "YDRRoomPanel",
                                               "内容区", "wait", "WaitCommon",
                                               "ready"]):
                c = self._node_center(n)
                if c:
                    return c
        except Exception:
            pass
        return None

    def ydr_guo_center(self, root: Optional[dict] = None):
        """【过】按钮坐标。

        实测（用户 11-17）：`operate/guo/normal` 的 `clickable=False`，
        但**父节点 `guo` 有 pos/size** → normal 取不到坐标时改用父节点。
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            nodes = self._find_by_path(root, self.PATHS["ydr_guo"])
            for n in nodes:
                c = self._node_center(n)
                if c:
                    return c
            # 兜底：用 operate/guo（父级）
            for n in self._find_by_path(root, ["画布", "面板区", "YDRRoomPanel",
                                               "内容区", "gameview",
                                               "operate", "guo"]):
                c = self._node_center(n)
                if c:
                    return c
        except Exception:
            pass
        return None

    def ydr_desk_tuo_text(self, root: Optional[dict] = None) -> str:
        """界面坨数文本（**副露区坨数，非理论坨数，仅供参考**）。

        实测结构（用户 11-17）：
            tuoshu
              ├─ text_info : '总坨数：'   ← 标签，不要
              └─ text      : '0坨'        ← 数值，要这个
        """
        root = root if root is not None else self._dump()
        if not root:
            return ""
        try:
            for n in self._find_by_path(root, ["画布", "面板区", "YDRRoomPanel",
                                               "内容区", "gameview", "tuoshu"]):
                for ch in (n.get("children") or []):
                    if not isinstance(ch, dict):
                        continue
                    if str(ch.get("name")) != "text":
                        continue
                    pl = ch.get("payload") or {}
                    txt = pl.get("text") or ""
                    if txt:
                        return str(txt)
        except Exception:
            pass
        return ""

    def pdk_hand_cards(self, root: Optional[dict] = None):
        """读跑得快本机手牌（按界面从左到右）。

        Returns: [(suit, rank, tex, (x, y)), ...]
        """
        root = root if root is not None else self._dump()
        if not root:
            return []
        out = []
        for single in self._find_by_path(root, self.PATHS["pdk_hand"]):
            if not isinstance(single, dict):
                continue
            for bar in (single.get("children") or []):
                if not isinstance(bar, dict):
                    continue
                tex = ""
                for sub in self._iter_nodes(bar):
                    if str(sub.get("name") or "") == "card":
                        tex = str((sub.get("payload") or {}).get("texture") or "")
                        break
                parsed = self.parse_pdk_card(tex)
                if parsed is None:
                    continue
                c = self._node_center(bar)
                out.append((parsed[0], parsed[1], tex, c))
        out.sort(key=lambda it: (it[3][0] if it[3] else 0))
        return out

    # 操作区按钮应落在屏幕**中央偏下**的这一带（归一化坐标）
    _PDK_OP_BOX = (0.30, 0.45, 0.78, 0.68)

    def _pdk_op_visible(self, node) -> bool:
        """判断操作区节点是否**真的显示在屏幕操作区**。

        为什么需要（用户 11-12 实测）：游戏在**非本机回合**时，
        `operate/only_ShowCards` 子树**没有被清空**，仍残留上一次的
        clock/showHand 节点（visible=True、坐标也是中央区）。
        于是两台机器人都被判成「首出」（实测 10:56 机器人1、3 同时 lead），
        但机器人1 界面上根本没有出牌按钮（时钟在右侧对手区）。

        判据：节点的归一化坐标必须落在 `_PDK_OP_BOX` 内。
        本机回合时按钮确实在中央；非本机回合残留的节点坐标虽然也在中央，
        但**真机界面不渲染** —— 因此再叠加"容器内必须有可交互按钮"的校验
        （由调用方结合 pdk_play_button 等判断）。
        """
        try:
            p = node.get("payload") or {}
            pos = p.get("pos") or []
            if len(pos) < 2:
                return False
            if not p.get("visible", True):
                return False
            x, y = float(pos[0]), float(pos[1])
            return (self._PDK_OP_BOX[0] <= x <= self._PDK_OP_BOX[2]
                    and self._PDK_OP_BOX[1] <= y <= self._PDK_OP_BOX[3])
        except Exception:
            return False

    def pdk_raised_cards(self, root: Optional[dict] = None):
        """检测**当前被提起的牌**（用户 11-13）。

        原理（实测确认）：提起的牌在控件树里 **y 坐标明显偏大**
        （牌面上移）。未提起的牌 y 一致，提起的那张 y 比它们大约 0.03。

        例（机器人1 真实数据）：
            未提起: y = 0.8051  (15 张)
            **已提起: y = 0.8385** (h6)

        Returns: [(suit, rank, tex, (x,y)), ...]  被提起的牌列表
        """
        root = root if root is not None else self._dump()
        if not root:
            return []
        items = []
        for single in self._find_by_path(root, self.PATHS["pdk_hand"]):
            if not isinstance(single, dict):
                continue
            for bar in (single.get("children") or []):
                if not isinstance(bar, dict):
                    continue
                tex = ""
                for sub in self._iter_nodes(bar):
                    if str(sub.get("name") or "") == "card":
                        tex = str((sub.get("payload") or {}).get("texture") or "")
                        break
                parsed = self.parse_pdk_card(tex)
                if parsed is None:
                    continue
                p = bar.get("payload") or {}
                pos = p.get("pos") or []
                if len(pos) < 2:
                    continue
                items.append((parsed[0], parsed[1], tex,
                              (pos[0], pos[1]), self._node_center(bar)))
        if not items:
            return []
        # 用**出现最多的 y** 作为"未提起"基准（多数牌是平放的）
        ys = [it[3][1] for it in items]
        from collections import Counter
        # **未提起基准 = y 的最大值（并缓存历史最大值）**（用户 12-16 修复）
        #
        # 原实现用「出现最多的 y」→ 当**提起的牌数 ≥ 一半**时，出现最多的
        # 反而是"已提起"的 y → 判定完全反转：
        #   · 已提起的被当成未提起 → 再点一次 → 又放回去
        #   · 未提起的被当成"多余" → 点回 → 反而提起来
        # 实测表现（跑得快 6 张顺子）：同一张 3♦ 同时被判"多余"和"缺失"
        # → 无限循环。
        #
        # 提起的牌 y **变小**（牌面上移）：未提起 0.8385 / 已提起 0.8051。
        # 所以未提起的牌 y 是**较大的那批** → 基准取 max(y)。
        # 再缓存历史 max：即使某一刻全部牌都提起了，历史基线仍然正确。
        _cur_max = max(ys)
        _key = (int(getattr(self, "_screen_w", 0) or 0),
                int(getattr(self, "_screen_h", 0) or 0))
        _cached_key, _cached_y = getattr(self, "_pdk_base_y", (None, 0.0))
        if _cached_key != _key:
            _cached_y = 0.0          # 分辨率变了 → 旧基线作废
        base_y = max(_cur_max, _cached_y)
        self._pdk_base_y = (_key, base_y)
        # **手牌 1~2 张（残局）也要能判断**（用户 12-17 修复）
        #
        # 原来这里直接 `return []`（理由："只有 1~2 张牌无法判断"）。
        # 但残局恰恰是最关键的一手：`_pdk_diagnose_raised()` 拿到空列表后，
        # 会把**本该提起的牌**判成"未提起" → **补点一次 → 把已经提起的牌
        # 放回去** → 出牌必然失败 → 连败 2 次后该牌型被禁用。
        # 实测（16:09 机器人1，手牌 A♥ K♣，出单张 K）正是这条路径。
        #
        # 手牌少时没有"多数"可参照，但只要**同一分辨率下曾经学到过基线**
        # （任何一局打过 ≥3 张牌的回合都会学），直接拿缓存基线比即可。
        if len(items) < 3:
            if _cached_key == _key and _cached_y > 0:
                return [(s, r, t, c) for s, r, t, (_x, y), c in items
                        if _cached_y - y > 0.02]
            return []
        out = []
        for suit, rank, tex, (x, y), center in items:
            if base_y - y > 0.02:
                out.append((suit, rank, tex, center))
        return out

    def exchange_state_code(self, root: Optional[dict] = None) -> str:
        """换三张阶段状态码（用户 11-17 流程图）。

        Returns:
            "not_yet"   未换三张（有 `Ok` 按钮）
            "done"      已换三张（无 `Ok`，且 `State/Down` 存在）
            "not_found" **未检查到 2 种状态**（两者都不存在）→ 应上报回退
        """
        root = root if root is not None else self._dump()
        if not root:
            return "not_found"
        try:
            # ① 有 Ok → 未换
            if self.button_center("huansanzhang_queding", root=root) is not None:
                return "not_yet"
            # ② State/Down 存在 → 已换
            for n in self._find_by_path(
                    root, self.PATHS["huan_sanzhang_state"]):
                for k in (n.get("children") or []):
                    if isinstance(k, dict) and                             str(k.get("name") or "").lower() == "down":
                        return "done"
            # ③ 都不是 → 未检查到
            return "not_found"
        except Exception:
            return "not_found"

    def dingque_state_code(self, root: Optional[dict] = None) -> str:
        """定缺阶段状态码（用户 11-17 流程图）。

        Returns:
            "done"      已定缺（`Que` 标记存在且有值）
            "not_yet"   未定缺（有定缺按钮 Ding）
            "not_found" 未检查到 2 种状态
        """
        root = root if root is not None else self._dump()
        if not root:
            return "not_found"
        try:
            # ① Que 标记有值 → 已定缺
            q = self.dingque_suit(root)
            if q in (0, 1, 2):
                return "done"
            # ② 有定缺按钮 → 未定缺
            if self._find_by_path(root, self.PATHS["dingque"]):
                return "not_yet"
            # ③ 都不是
            return "not_found"
        except Exception:
            return "not_found"

    def exchange_states(self, root: Optional[dict] = None) -> dict:
        """读换三张界面各玩家的换牌状态（用户 11-16）。

        路径：.../游戏/Rules/HuanSanZhang/State
        State 的子节点（Down/Left/Right）`texture` 为 '已换牌'/'未换牌'。

        Returns: {"down": True/False, "left": ..., "right": ...}
                 True=已换牌；读不到返回 {}（不在换三张界面）
        """
        root = root if root is not None else self._dump()
        out: Dict[str, bool] = {}
        if not root:
            return out
        try:
            for n in self._find_by_path(root, self.PATHS["huan_sanzhang_state"]):
                for k in (n.get("children") or []):
                    if not isinstance(k, dict):
                        continue
                    side = str(k.get("name") or "").lower()
                    if side not in ("down", "left", "right"):
                        continue
                    p = k.get("payload") or {}
                    val = str(p.get("texture") or p.get("text") or "")
                    if not val:
                        continue
                    # '已换牌' → True；'未换牌' → False
                    if "未" in val:
                        out[side] = False
                    elif "已" in val:
                        out[side] = True
        except Exception:
            pass
        return out

    def exchange_all_done(self, root: Optional[dict] = None) -> bool:
        """换三张是否**所有玩家都已完成换牌**（用户 11-16）。

        Returns: True=全部已换（可以推进下一阶段）；
                 False=还有人没换 / 不在换三张界面
        """
        st = self.exchange_states(root)
        if not st:
            return False
        return all(st.values())

    def dingque_suit(self, root: Optional[dict] = None):
        """读**本机定缺花色**（用户 11-16 提供的路径）。

        路径：.../房间面板/Heads/下方/GameStates/States/Que
        `texture` 字段直接是中文：'万' / '条' / '筒'

        **用途**：游戏中途启动的机器人错过了定缺阶段，
        `_dingque_suit` 一直是 None → 出牌时不会优先打缺牌（违规）。
        有了这个方法就能从界面直接补读回来。

        Returns: 0=万 / 1=条 / 2=筒；读不到返回 None
        """
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            nodes = self._find_by_path(root, self.PATHS["dingque_state"])
            for n in nodes:
                p = n.get("payload") or {}
                # 值在 texture（实测），个别版本可能放 text
                val = str(p.get("texture") or p.get("text") or "").strip()
                if not val:
                    continue
                # 兼容：'万'/'条'/'筒' / 'wan'/'tiao'/'tong' / 索引
                if "万" in val or val.lower() == "wan":
                    return 0
                if "条" in val or val.lower() == "tiao":
                    return 1
                if "筒" in val or val.lower() == "tong":
                    return 2
        except Exception:
            pass
        return None

    def pdk_state(self, root: Optional[dict] = None) -> str:
        """判断操作区的**问询状态**（用户 11-12 提供的三种状态）。

        Returns:
            "lead"    首出玩家    → only_ShowCards（只有 出牌/倒计时）
            "follow"  接牌-可接   → show_Normal  （出牌/不要/提示/倒计时）
            "cannot"  接牌-不可接 → only_Pass    （**只有「要不起」**/倒计时）
            ""        未被问询
        """
        root = root if root is not None else self._dump()
        if not root:
            return ""
        for key, st in (("pdk_lead", "lead"),
                        ("pdk_follow", "follow"),
                        ("pdk_pass_only", "cannot")):
            try:
                for n in self._find_by_path(root, self.PATHS[key]):
                    if self._pdk_op_visible(n):
                        return st
            except Exception:
                pass
        return ""

    def pdk_is_my_turn(self, root: Optional[dict] = None) -> bool:
        """是否轮到本机（三种状态之一出现即为被问询）。"""
        return self.pdk_state(root) != ""

    def pdk_cannot_play(self, root: Optional[dict] = None) -> bool:
        """本机是否处于「接牌-不可接」状态（只能点「要不起」）。"""
        return self.pdk_state(root) == "cannot"

    def pdk_play_button(self, root: Optional[dict] = None):
        """【出牌】按钮中心坐标；不存在返回 None。"""
        root = root if root is not None else self._dump()
        if not root:
            return None
        # 两种互斥状态都支持：show_Normal/show 与 only_ShowCards/showHand
        try:
            for n in self._find_by_path(root, self.PATHS["pdk_play"]):
                c = self._node_center(n)
                if c is not None:
                    return c
        except Exception:
            pass
        try:
            for n in self._find_by_path(root, self.PATHS["pdk_play_normal"]):
                c = self._node_center(n)
                if c is not None:
                    return c
        except Exception:
            pass
        # 兜底：operate 下名字以 show 开头的节点
        try:
            for o in self._find_by_path(root, self.PATHS["pdk_operate"]):
                for sub in self._iter_nodes(o):
                    nm = str(sub.get("name") or "").lower()
                    if nm.startswith("show"):
                        c = self._node_center(sub)
                        if c is not None:
                            return c
        except Exception:
            pass
        return None

    def pdk_pass_button(self, root: Optional[dict] = None):
        """【不要/要不起】按钮中心坐标；不存在返回 None。"""
        root = root if root is not None else self._dump()
        if not root:
            return None
        # ① 接牌-可接：show_Normal/pass/text
        try:
            for n in self._find_by_path(root, self.PATHS["pdk_pass"]):
                c = self._node_center(n)
                if c is not None:
                    return c
        except Exception:
            pass
        # ② 接牌-不可接：only_Pass/pass/text（「要不起」）
        try:
            for n in self._find_by_path(root, self.PATHS["pdk_cannot"]):
                c = self._node_center(n)
                if c is not None:
                    return c
        except Exception:
            pass
        try:
            for o in self._find_by_path(root, self.PATHS["pdk_operate"]):
                for sub in self._iter_nodes(o):
                    nm = str(sub.get("name") or "").lower()
                    if nm.startswith("pass") or "buyao" in nm:
                        c = self._node_center(sub)
                        if c is not None:
                            return c
        except Exception:
            pass
        return None

    def pdk_cannot_button(self, root: Optional[dict] = None):
        """【要不起】按钮坐标（接牌-不可接状态）；不存在返回 None。"""
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            for n in self._find_by_path(root, self.PATHS["pdk_cannot"]):
                c = self._node_center(n)
                if c is not None:
                    return c
        except Exception:
            pass
        return None

    def pdk_hint_button(self, root: Optional[dict] = None):
        """【提示】按钮坐标（接牌-可接状态）；不存在返回 None。"""
        root = root if root is not None else self._dump()
        if not root:
            return None
        try:
            for n in self._find_by_path(root, self.PATHS["pdk_hint"]):
                c = self._node_center(n)
                if c is not None:
                    return c
        except Exception:
            pass
        return None

    # ---- 跑得快：对手剩牌数 + 记牌器 ----
    #
    # **重要**：这些数值在 payload 的 `text` 字段，不是 `texture`。
    # Poco 对 UnrealTextField / TextMeshProUGUI 只把内容放在 `text` 里
    # （实测：cardnum/text 的 texture=None 但 text="16"；
    #   记牌器 card_a/text 的 text="2"）。
    # 之前只读 texture 导致以为「Poco 拿不到剩牌数」，其实完全能取。

    @staticmethod
    def _node_text_value(node) -> str:
        """取节点 payload 里的文本内容（texture 或 text 都试）。"""
        if not isinstance(node, dict):
            return ""
        p = node.get("payload") or {}
        for k in ("text", "texture"):
            v = p.get(k)
            if v not in (None, ""):
                return str(v)
        return ""

    def pdk_opponent_counts(self, root: Optional[dict] = None) -> Dict[str, int]:
        """读左右（及自己）剩余手牌数。

        Returns: {"left": n, "right": n, "down": n}（取不到的键不出现）
        """
        root = root if root is not None else self._dump()
        out: Dict[str, int] = {}
        if not root:
            return out
        for side in ("left", "right", "down"):
            try:
                nodes = self._find_by_path(
                    root, self.PATHS["pdk_status"] + [side, "cardnum", "text"])
                for n in nodes:
                    v = self._node_text_value(n)
                    if v.isdigit():
                        out[side] = int(v)
                        break
            except Exception:
                pass
        return out

    # ---- 桌面出牌区（用户 11-13）----
    #
    # 接牌必须按**控件里实际上桌的牌**判断，而不是靠机器人自己的决策记录：
    # 机器人可能漏记（重启/重连/别人用别的方式出牌），
    # 而桌面控件是唯一可信来源。
    _PDK_COLOR = {"heitao": "S", "meihua": "C",
                  "fangkuai": "D", "hongtao": "H"}
    _PDK_NUM_PREFIX = {"hei": None, "hong": None}   # 颜色前缀，具体花色看 color2

    def _parse_desk_num(self, num_tex: str, color_tex: str):
        """解析桌面牌的 (num, color2) → (suit, rank)。

        num 形如 'hei5' / 'hong4'，后面是点数：
            2..10, J, Q, K, A
        颜色前缀 hei/hong 只表示黑红，**真实花色看 color2**。
        """
        if not num_tex:
            return None
        t = str(num_tex).strip()
        # 记录力部分：去掉颜色前缀
        body = t
        for pre in ("hei", "hong"):
            if t.lower().startswith(pre):
                body = t[len(pre):]
                break
        if not body:
            return None
        rank = self._PDK_RANK.get(body.upper())
        if rank is None and body.upper() == "10":
            rank = 10
        # **桌面牌 num 用「数字」表示点数**（bug 修复 12-02）：
        #   实测 texture：hei4 → 4 / hei12 → Q / hong12 → Q / hei13 → K
        # 而 _PDK_RANK 的键是 "3".."9"/T/J/Q/K/A/2 —— 11/12/13/14 对不上
        # → 三带二的 QQQ 全被解析成 None → 只读到 44 → 牌型误判成"对子(4)"
        # → 机器人按对子接牌 → 出牌无效（实测 11:41 机器人3 卡住）。
        # 这里补上 11..15 的数字映射。
        if rank is None and body.isdigit():
            _num_map = {"11": 11, "12": 12, "13": 13, "14": 14, "15": 15,
                        "1": 14}      # 1 也可能是 A 的写法
            rank = _num_map.get(body)
        if rank is None:
            return None
        # 花色：优先 color2，缺失时退回颜色前缀（hei→黑，hong→红）
        suit = self._PDK_COLOR.get(str(color_tex or "").strip().lower())
        if suit is None:
            if t.lower().startswith("hei"):
                suit = "S"
            elif t.lower().startswith("hong"):
                suit = "H"
            else:
                return None
        return (suit, rank)

    def pdk_desk_cards(self, side: str,
                       root: Optional[dict] = None):
        """读桌面某个方向**已出的牌**。

        Args:
            side: "left" / "right" / "down"

        Returns: [(suit, rank, tex), ...]；该方向没出牌返回 []
        """
        root = root if root is not None else self._dump()
        if not root:
            return []
        out = []
        try:
            nodes = self._find_by_path(
                root, self.PATHS["pdk_desktop"] + [side, "single"])
            for n in nodes:
                if not isinstance(n, dict):
                    continue
                for bar in (n.get("children") or []):
                    if not isinstance(bar, dict):
                        continue
                    # **每张牌一个 DeskBar**（实测结构，bug 修复 12-02）：
                    #   single
                    #     ├─ DeskBar         → icon3 → num/color2（第 1 张）
                    #     ├─ DeskBar(Clone)  → icon3 → num/color2（第 2 张）
                    #     └─ …              （三带二共 5 张）
                    # 原实现把 num_tex/color_tex 提到 bar 循环外，
                    # 只保留第一个非空值 → 三带二只读到 2 张（4♠4♣），
                    # QQQ 丢失 → 牌型被识别成"对子(4)" → 接错牌。
                    # 现在**每个 bar 独立解析**，各自产出一张牌。
                    num_tex = ""
                    color_tex = ""
                    for sub in self._iter_nodes(bar):
                        nm = str(sub.get("name") or "")
                        tx = str((sub.get("payload") or {}).get("texture") or "")
                        if nm == "num" and tx and not num_tex:
                            num_tex = tx
                        elif nm == "color2" and tx and not color_tex:
                            color_tex = tx
                    parsed = self._parse_desk_num(num_tex, color_tex)
                    if parsed is not None:
                        out.append((parsed[0], parsed[1], num_tex))
        except Exception:
            pass
        return out

    def pdk_last_play_on_desk(self, root: Optional[dict] = None,
                              player_count: int = 3):
        """读**当前上家的出牌**（用户 12-16 修正位置定义）。

        跑得快的位置定义（用户确认）：
          · left  = 上家
          · right = 下家
          · down  = 本家

        判断顺序：
          · 3 人局：先看 left（上家）；left 没牌再看 right（下家）
          · 2 人局：看 right（下家）—— 本机对面只有下家
        两个方向都没牌 → 本机真首出。

        **修复（用户 12-16）**：原来 2 人局读 `down`（本家自己的
        出牌区）→ 读到空 → 误判「桌面无上家出牌 → 本机首出」；
        而真实牌在下家（right）。
        """
        root = root if root is not None else self._dump()
        if not root:
            return (None, [])
        order = ["right"] if int(player_count or 3) <= 2 else ["left", "right"]
        for side in order:
            cards = self.pdk_desk_cards(side, root=root)
            if cards:
                return (side, cards)
        return (None, [])

    def pdk_recorder(self, root: Optional[dict] = None) -> Dict[str, int]:
        """读**记牌器**：每种点数还剩几张（含大小王）。

        Returns: {"2": n, "a": n, "k": n, ..., "king_max": n, "king_min": n}
                 键为记牌器节点名去掉 `card_` 前缀。
        """
        root = root if root is not None else self._dump()
        out: Dict[str, int] = {}
        if not root:
            return out
        try:
            for rec in self._find_by_path(root, self.PATHS["pdk_recorder"]):
                for item in (rec.get("children") or []):
                    if not isinstance(item, dict):
                        continue
                    key = str(item.get("name") or "").replace("card_", "")
                    # 该 item 下的 text 节点即剩余张数
                    for sub in self._iter_nodes(item):
                        if str(sub.get("name") or "") == "text":
                            v = self._node_text_value(sub)
                            if v.isdigit():
                                out[key] = int(v)
                            break
        except Exception:
            pass
        return out

    def pdk_is_card_game(self, root: Optional[dict] = None) -> bool:
        """当前界面是否跑得快（存在 PPDKRoomPanel）。"""
        root = root if root is not None else self._dump()
        if not root:
            return False
        try:
            return bool(self._find_by_path(
                root, ["画布", "面板区", "PPDKRoomPanel"]))
        except Exception:
            return False

    # ---------------- 诊断 ----------------
    def debug_hand_nodes(self) -> str:
        """输出手牌相关节点诊断（手牌识别为 0 张时用）。"""
        from robot.poco_client import extract_hand_nodes, _code_from_text
        root = self._dump()
        if not root:
            return "Poco dump 失败（未连接或空树）"
        hands = extract_hand_nodes(root)
        lines = ["extract_hand_nodes=%d" % len(hands)]
        for h in hands:
            p = h.get("payload") or {}
            texts = [str(h.get("name") or ""), str(p.get("texture") or "")]
            for ch in h.get("children") or []:
                if isinstance(ch, dict):
                    texts.append(str(ch.get("name") or ""))
                    texts.append(str((ch.get("payload") or {}).get("texture") or ""))
            code = None
            for tx in texts:
                code = _code_from_text(tx)
                if code:
                    break
            lines.append("  name=%-14s code=%-6s texts=%s"
                         % (h.get("name"), code, [t for t in texts if t][:3]))
        lines.append("所有含 hand 的节点：")
        def walk(n, depth=0):
            if not isinstance(n, dict):
                return
            nm = str(n.get("name") or "")
            tex = str((n.get("payload") or {}).get("texture") or "")
            if "hand" in nm.lower() or "hand" in tex.lower():
                lines.append("  %s%s children=%d"
                             % ("  " * depth, nm, len(n.get("children") or [])))
            for ch in n.get("children") or []:
                walk(ch, depth + 1)
        walk(root)
        return "\n".join(lines)
