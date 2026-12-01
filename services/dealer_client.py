# -*- coding: utf-8 -*-
"""麻将配牌客户端：调用 http://{host}:{port}/dealer 配置牌局。

协议（dealer.html）：
    GET http://{host}:{port}/dealer?data=<base64>
    body = ByteBuffer:
        writeInt(mod)     = 1
        writeInt(act)     = 2
        writeInt(roomid)  = 房间号
        writeUTF(cards)   = 牌库字符串（如 "0106,0207,..."）
    data 参数为 URL-safe Base64（去掉 = 填充）。

端口规则：
    host = 192.168.31.130 → 11016
    其他                          → 8080
"""
import base64
import logging
import struct
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

DEFAULT_HOST = "192.168.31.227"
PORT_BY_HOST = {
    "192.168.31.130": 11016,
}


def _host_port(host):
    host = (host or DEFAULT_HOST).strip()
    return host, PORT_BY_HOST.get(host, 8080)


def normalize_cards(cards):
    """规范化牌库字符串格式。

    每个以逗号分隔的牌码：
      - 4 位纯数字（如 "0101"）→ 加 "0x" 前缀（"0x0101"）
      - 已是 "0x" 开头（如 "0x0101"）→ 保持不变
      - 其他格式 → 原样保留
    """
    if not cards:
        return cards
    import re
    tokens = [t.strip() for t in str(cards).split(",")]
    out = []
    for t in tokens:
        if not t:
            continue
        if re.fullmatch(r'\d{4}', t):
            out.append("0x" + t)
        else:
            out.append(t)
    return ",".join(out)


def build_payload(roomid, cards):
    """按协议构造 data 参数的 URL-safe base64 字符串。"""
    cards_utf8 = (cards or "").encode("utf-8")
    buf = struct.pack(">III", 1, 2, int(roomid))
    buf += struct.pack(">I", len(cards_utf8)) + cards_utf8
    return base64.urlsafe_b64encode(buf).decode("ascii").rstrip("=")


def deal_cards(roomid, cards, host=DEFAULT_HOST, timeout=8):
    """调配牌。返回 (ok, msg)。"""
    try:
        roomid = int(roomid)
    except (TypeError, ValueError):
        return False, f"房间号无效: {roomid!r}"
    host, port = _host_port(host)
    cards = normalize_cards(cards)  # 牌库格式规范化（4位数字 → 0x前缀）
    data = build_payload(roomid, cards)
    url = f"http://{host}:{port}/dealer?data={urllib.parse.quote(data)}"
    logger.info("deal cards: %s (room=%s cards=%d字)", url, roomid, len(cards or ""))
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
        # 服务端返回 base64 编码的 UTF 消息
        try:
            msg_bytes = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
            msg = msg_bytes.decode("utf-8")
        except Exception:
            msg = body
        if body:
            return True, f"配牌成功: {msg}"
        return False, "配牌服务无响应"
    except Exception as e:
        return False, f"配牌请求失败: {e}"