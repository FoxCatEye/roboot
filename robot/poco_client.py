# -*- coding: utf-8 -*-
"""Poco SDK 客户端（底层 socket JSON-RPC，不依赖 pocoui 库）。

华龙棋牌测试包已集成 Poco SDK（launcher-release.apk），通过
TCP 0.0.0.0:5001 监听，使用 JSON-RPC 2.0 协议通信：

    格式: 4 字节【小端】长度头 + JSON-RPC 报文
    注意: params 必须是数组 []，不是对象 {}

连接方式: adb -s <serial> forward tcp:5001 tcp:5001
          —— 把设备内 5001 端口转发到本机 5001，再 socket 直连。

参考: 华龙棋牌自动化测试技术分析.md 附录B（Poco 直连测试脚本）。

本客户端仅做「连接测试 / 导出控件树 / 按实例ID点击」等基础能力，
供机器人区 Poco 模式的下拉切换与按钮使用。
"""
from __future__ import annotations

import json
import logging
import socket
import struct
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5001
DEFAULT_TIMEOUT = 4.0


class PocoClient:
    """Poco JSON-RPC 客户端。

    用法::

        pc = PocoClient()
        ok, err = pc.connect()
        if ok:
            root = pc.get_root()
            tree = pc.dump()
            pc.click(root_uid)
    """

    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                 timeout: float = DEFAULT_TIMEOUT):
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)
        self._sock: Optional[socket.socket] = None
        self._seq = 0
        # **请求串行锁**（用户 11-16）：单 socket 不能并发，
        # 多个线程同时写 JSON-RPC 会让报文在 TCP 流里交错 →
        # 响应错配 → 大量超时（实测 5 线程并发 80% 失败）。
        # 这里保证「一问一答」严格串行，锁只包住 send+recv。
        import threading as _th
        self._io_lock = _th.RLock()

    # ---------------- 连接 ----------------

    def connect(self) -> tuple:
        """建立 socket 连接并做一次冒烟测试（Dump 导出层级）。

        Returns: (ok, err_or_root)
        """
        # 连接/重连也要串行：一边 close 一边有人正在 recv 会拿到 EOF 异常
        with self._io_lock:
            return self._connect_locked()

    def _connect_locked(self) -> tuple:
        self.close()
        try:
            s = socket.create_connection((self.host, self.port), self.timeout)
            s.settimeout(self.timeout)
            self._sock = s
            # 冒烟测试：Poco SDK 无 getRoot RPC，用 Dump 导出层级
            result = self._call("Dump")
            return (True, self._norm_root(result))
        except Exception as e:
            self.close()
            return (False, str(e))

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    # ---------------- RPC 核心 ----------------

    def _call(self, method: str, params: Optional[list] = None) -> Any:
        """发起一次 JSON-RPC 调用并返回 result。

        params 必须是数组（Poco 要求），默认 []。
        """
        if self._sock is None:
            raise RuntimeError("Poco 未连接，请先 connect()")
        # **必须串行**（用户 11-16）：单 socket 上并发写会让报文交错，
        # 响应与请求错配 → 超时。锁包住「发请求 + 收响应」全过程。
        with self._io_lock:
            if self._sock is None:
                raise RuntimeError("Poco 未连接，请先 connect()")
            self._seq += 1
            payload = json.dumps({
                "jsonrpc": "2.0",
                "id": self._seq,
                "method": method,
                "params": list(params or []),
            }).encode("utf-8")
            # 4 字节小端长度头 + JSON-RPC 报文
            self._sock.sendall(struct.pack("<I", len(payload)) + payload)
            # 接收响应：4 字节长度头 + body
            header = self._recv_exact(4)
            if len(header) < 4:
                # 收到 0~3 字节：对端没按 Poco 协议回数据。
                # 最常见原因：游戏未运行 / 该游戏包未集成 Poco SDK /
                # 设备内 5001 没有监听（agent 没起来）。
                raise RuntimeError(
                    "Poco 响应头不完整（对端无响应）：请确认该模拟器上"
                    "游戏已运行、且是集成了 Poco SDK 的测试包")
            (length,) = struct.unpack("<I", header)
            body = self._recv_exact(length)
            if not body:
                raise RuntimeError("Poco 响应体为空")
            resp = json.loads(body.decode("utf-8"))
            if "error" in resp and resp.get("error"):
                err = resp["error"]
                raise RuntimeError(
                    "Poco 错误: %s"
                    % (err if isinstance(err, str) else json.dumps(err)))
            return resp.get("result")

    def _recv_exact(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                break
            buf += chunk
        return buf

    @staticmethod
    def _norm_root(result: Any) -> Any:
        """Poco Dump 可能返回单根 dict 或 [root] 数组，统一成根 dict。"""
        if isinstance(result, list) and result:
            return result[0]
        return result

    # ---------------- 常用方法 ----------------

    def dump(self) -> Any:
        """导出整个控件树（Dump 方法，返回根节点层级）。"""
        return self._norm_root(self._call("Dump"))

    def get_root(self) -> Any:
        """获取根节点（Poco SDK 无 getRoot RPC，用 Dump 层级解析）。"""
        return self.dump()

    def get_hierarchy(self) -> Any:
        """获取层级树（同 Dump）。"""
        return self.dump()

    def click(self, uid) -> bool:
        """按 _instanceId 点击控件。"""
        try:
            self._call("click", [uid])
            return True
        except Exception as e:
            logger.warning("Poco click(%s) 失败: %s", uid, e)
            return False

    # ---------------- 控件树遍历 ----------------

    @staticmethod
    def _iter_nodes(node: Any) -> List[Dict[str, Any]]:
        """递归收集节点列表（不含根本身）。"""
        out: List[Dict[str, Any]] = []
        if not isinstance(node, dict):
            return out
        children = node.get("children") or []
        for ch in children:
            if isinstance(ch, dict):
                out.append(ch)
                out.extend(PocoClient._iter_nodes(ch))
        return out

    def find(self, name: str) -> Optional[Dict[str, Any]]:
        """按 name 在控件树中查找第一个匹配节点。"""
        try:
            root = self.get_root()
        except Exception:
            return None
        for node in self._iter_nodes(root):
            if node.get("name") == name or node.get("payload", {}).get("name") == name:
                return node
        return None

    def find_by_text(self, text: str) -> Optional[Dict[str, Any]]:
        """按 payload 文本（texture/label）查找节点。"""
        try:
            root = self.get_root()
        except Exception:
            return None
        for node in self._iter_nodes(root):
            payload = node.get("payload") or {}
            if text in (payload.get("texture") or "") or text in (node.get("name") or ""):
                return node
        return None


def summarize_tree(root: Any, max_nodes: int = 200) -> List[Dict[str, str]]:
    """把控件树拍平成摘要列表，供 UI 表格/文本展示。

    Returns: [{name, type, visible, clickable, pos, size}]
    """
    rows: List[Dict[str, str]] = []
    for node in PocoClient._iter_nodes(root)[:max_nodes]:
        payload = node.get("payload") or {}
        pos = payload.get("pos") or []
        size = payload.get("size") or []
        rows.append({
            "name": str(node.get("name") or payload.get("name") or ""),
            "type": str(payload.get("type") or ""),
            "visible": "是" if payload.get("visible") else "否",
            "clickable": "是" if payload.get("clickable") else "否",
            "pos": "%.3f,%.3f" % (pos[0], pos[1]) if len(pos) >= 2 else "-",
            "size": "%.3f,%.3f" % (size[0], size[1]) if len(size) >= 2 else "-",
        })
    return rows

# 常见 Poco 控件名 → 中文（用于「通俗易懂」展示）
CN_WORD_MAP = {
    "GameAniPlay": "游戏动画", "GPSRequestWatchdog": "定位请求",
    "DOTween": "动画组件", "GameDataRoot": "游戏数据",
    "HttpMgr": "网络管理", "Reporter": "上报器",
    "Canvas": "画布", "Panels": "面板区",
    "MJ25dGamePanel": "麻将牌桌", "MJRoomPanelMgr": "房间面板管理",
    "MJRoomPanel": "房间面板", "Content": "内容区",
    "Desk": "桌面", "DeskDir": "桌面朝向", "Pad": "操作区",
    "WindS": "风向显示", "Time": "时间", "CardsNum": "牌数",
    "Text": "文本", "Name": "名称", "Info": "信息", "Game": "游戏",
    "StateDwon": "状态", "Down": "下方", "Right": "右方",
    "Left": "左方", "Top": "上方", "Disable": "禁用",
    "Image": "图片", "Node": "节点", "Btn": "按钮", "Panel": "面板",
    "Lobby": "大厅", "Room": "房间", "Window": "窗口", "Dialog": "弹窗",
    "MJ": "麻将", "GamePanel": "游戏面板", "Card": "牌", "Button": "按钮",
    "TextTMP": "文本", "TMPROGUI": "文本控件",
}


def _cn_word(name: str) -> str:
    """把 Poco 节点名翻译成中文；无法翻译时保留原名。"""
    if not name:
        return ""
    if name in CN_WORD_MAP:
        return CN_WORD_MAP[name]
    # 词组分段匹配：MJRoomPanel → 麻将+房间+面板
    parts = [x for x in name.replace("(", "(").split() if x]
    if not parts:
        parts = [name]
    cn_parts = [CN_WORD_MAP.get(x, x) for x in parts]
    if any(x in CN_WORD_MAP for x in parts):
        return "".join(cn_parts)
    return name


def friendly_summary(root: Any, max_nodes: int = 300) -> List[Dict[str, Any]]:
    """通俗版控件树：只保留可见节点，可点击优先，位置用屏幕百分比。

    Returns: [{cn, name, type, clickable, pos, size}]
    """
    rows: List[Dict[str, Any]] = []
    for node in PocoClient._iter_nodes(root)[:max_nodes]:
        payload = node.get("payload") or {}
        if not payload.get("visible"):
            continue
        name = str(node.get("name") or payload.get("name") or "")
        pos = payload.get("pos") or []
        size = payload.get("size") or []
        clickable = bool(payload.get("clickable"))
        rows.append({
            "cn": _cn_word(name),
            "name": name,
            "type": str(payload.get("type") or ""),
            "clickable": clickable,
            "pos": "%.1f%%,%.1f%%" % (pos[0] * 100, pos[1] * 100) if len(pos) >= 2 else "-",
            "size": "%.1f%%,%.1f%%" % (size[0] * 100, size[1] * 100) if len(size) >= 2 else "-",
        })
    rows.sort(key=lambda r: (not r["clickable"], r["name"]))
    return rows

# ==================== 手牌码识别（Game→Hand→…→Hand） ====================

_SUIT_CN = {"wan": "万", "tiao": "条", "tong": "筒"}
_LETTER_SUIT = {"w": "万", "t": "条", "b": "筒"}


def _find_first(node, name):
    """在控件树中查找第一个 name 匹配的节点（忽略大小写）。"""
    if not isinstance(node, dict):
        return None
    if (node.get("name") or "").lower() == name.lower():
        return node
    for ch in node.get("children") or []:
        r = _find_first(ch, name)
        if r is not None:
            return r
    return None


def _has_hand_descendant(node) -> bool:
    """该节点的子树里是否还含其他 Hand 节点（用于排除中间容器 Hand）。"""
    for ch in node.get("children") or []:
        if not isinstance(ch, dict):
            continue
        if (ch.get("name") or "").lower() == "hand":
            return True
        if _has_hand_descendant(ch):
            return True
    return False


def extract_hand_nodes(root):
    """沿「游戏→Hand→…→Hand」收集所有手牌 Hand 节点（每张牌）。

    从 Game 子树开始遍历；若找不到 Game，则从整棵树找 Hand。
    只收集**叶子 Hand**（子树里不含其他 Hand），排除中间容器 Hand。
    返回 Hand 节点列表（按树序）。
    """
    game = _find_first(root, "Game")
    base = game if game is not None else root
    hands = []
    def walk(node):
        if not isinstance(node, dict):
            return
        if (node.get("name") or "").lower() == "hand":
            if not _has_hand_descendant(node):
                hands.append(node)
        for ch in node.get("children") or []:
            walk(ch)
    walk(base)
    return hands


def _code_from_text(text):
    """从文本解析牌码（如 '1wan'/'一筒'/'3tong'/'2t' → '1万'/'1筒'/'3筒'/'2条'）。"""
    if not text:
        return None
    import re
    # 0) 手牌-<花色>-<点数>：手牌-筒-1 / 手牌-万-3（Poco 本机手牌纹理）
    m = re.search(r"手牌\s*[-_]\s*(万|条|筒)\s*[-_]\s*(\d)", text)
    if m:
        return "%s%s" % (m.group(2), m.group(1))
    # 0.5) <花色>[-_]<点数>：条-6 / 条6（副露牌面 结算-玩家-条6）
    m = re.search(r"(万|条|筒)\s*[-_]\s*(\d)", text)
    if m:
        return "%s%s" % (m.group(2), m.group(1))
    m = re.search(r"(万|条|筒)(\d)", text)
    if m:
        return "%s%s" % (m.group(2), m.group(1))
    # 1) 数字+中文花色：1万 / 5条 / 9筒
    m = re.search(r"(\d)\s*(万|条|筒)", text)
    if m:
        return "%s%s" % (m.group(1), m.group(2))
    # 2) 中文数字+花色：一万 / 五条
    cn_num = {"一": "1", "二": "2", "三": "3", "四": "4",
              "五": "5", "六": "6", "七": "7", "八": "8", "九": "9"}
    m = re.search(r"([一二三四五六七八九])\s*(万|条|筒)", text)
    if m:
        return "%s%s" % (cn_num[m.group(1)], m.group(2))
    # 3) 花色词+数字：wan3 / tiao_5（花色在前）
    m = re.search(r"(wan|tiao|tong)\s*[_\s-]?\s*(\d)", text, re.I)
    if m:
        return "%s%s" % (m.group(2), _SUIT_CN[m.group(1).lower()])
    # 4) 数字+花色词：3wan / 3tong / 3_tong（数字在前）
    #    必须在「数字+字母」之前匹配，避免 3tong 被 3t 误判为 3条
    m = re.search(r"(\d)\s*[_\s-]?\s*(wan|tiao|tong)", text, re.I)
    if m:
        return "%s%s" % (m.group(1), _SUIT_CN[m.group(2).lower()])
    # 5) 数字+字母：1w / 2t / 3b（最后，兜底）
    m = re.search(r"(\d)\s*([wtb])", text, re.I)
    if m:
        suit = _LETTER_SUIT.get(m.group(2).lower())
        if suit:
            return "%s%s" % (m.group(1), suit)
    return None


def recognize_hand_codes(root):
    """识别手牌码：遍历 Hand 控件，解析每张牌的牌码。

    Returns: [{index, code, name, texture, candidates}]
    """
    hands = extract_hand_nodes(root)
    results = []
    idx = 0

    def collect_texts(n, out):
        if not isinstance(n, dict):
            return
        out.append(str(n.get("name") or ""))
        out.append(str((n.get("payload") or {}).get("texture") or ""))
        for ch in n.get("children") or []:
            collect_texts(ch, out)

    for node in hands:
        kids = node.get("children") or []
        # 手牌容器：子节点是牌（如 本机 Hand 下 13 个 Button 子节点）；
        # 否则 node 本身就是一张牌（每张牌一个 Hand 的老结构）。
        tiles = kids if kids else [node]
        for tile in tiles:
            if not isinstance(tile, dict):
                continue
            texts = []
            collect_texts(tile, texts)
            code = None
            for tx in texts:
                code = _code_from_text(tx)
                if code:
                    break
            idx += 1
            results.append({
                "index": idx,
                "code": code,
                "name": str(tile.get("name") or ""),
                "texture": str((tile.get("payload") or {}).get("texture") or ""),
                "candidates": [t for t in texts if t][:6],
            })
    return results
