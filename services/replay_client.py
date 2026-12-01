# -*- coding: utf-8 -*-
"""回放分析客户端：从 http://192.168.31.130:8900/api/replay 拉取回放数据（SSE 流）。

接口说明（回放分析工具）：
    GET /api/replay?env={local|test|prod}&game={mj|poker|cp}&uid={回放码}
返回 SSE 事件流：
    event: meta  data: {"uid":..,"room":..,"game":"四川血战2人","banker":"座位1 xxx",
                        "cardsHex":"0106,...","text":"...玩家/牌库文本..."}
    event: step  data: {"seq":3,"text":"#003 step=1 座位1 七三七 出牌 7筒"}
    event: done  data: {"count":13}
"""
import json
import logging
import socket
import time
import urllib.error
import urllib.request
import urllib.parse

logger = logging.getLogger(__name__)

REPLAY_BASE = "http://192.168.31.130:8900"

# 游戏标识：mj=麻将  poker=扑克  cp=长牌
GAME_ALIAS = {"麻将": "mj", "长牌": "cp", "扑克": "poker"}


class ReplayMeta:
    def __init__(self, uid, room, game, banker, cards_hex, text):
        self.uid = uid
        self.room = room          # 房间号（回放记录中的房间）
        self.game = game          # 游戏名，如 "四川血战2人"
        self.banker = banker      # 庄家描述，如 "座位1 七三七"
        self.cards_hex = cards_hex  # 牌库（逗号分隔的十六进制牌码）
        self.text = text          # meta 的完整文本

    @property
    def banker_seat(self):
        """从 banker 描述解析座位号：'座位1 七三七' -> 1"""
        if not self.banker:
            return None
        import re
        m = re.search(r'座位\s*(\d+)', self.banker)
        return int(m.group(1)) if m else None

    @property
    def players(self):
        """解析玩家列表：从 text 提取 '座位0 xxx uid=xxx' 行 -> [(seat, name, uid), ...]"""
        import re
        players = []
        for line in (self.text or "").splitlines():
            line = line.strip()
            if not line.startswith("座位"):
                continue
            m = re.match(r'座位(\d+)\s+(\S+)\s+uid=(\d+)', line)
            if m:
                players.append((int(m.group(1)), m.group(2), int(m.group(3))))
        return players

    def __repr__(self):
        return (f"ReplayMeta(uid={self.uid}, room={self.room}, game={self.game!r}, "
                f"banker={self.banker!r}, cards={len(self.cards_hex.split(',')) if self.cards_hex else 0}张)")


class ReplayStep:
    def __init__(self, seq, text):
        self.seq = seq
        self.text = text

    def __repr__(self):
        return f"ReplayStep(seq={self.seq}, text={self.text!r})"


class ReplayResult:
    def __init__(self, meta, steps):
        self.meta = meta
        self.steps = steps

    def __repr__(self):
        return f"ReplayResult(meta={self.meta!r}, steps={len(self.steps)})"


def fetch_replay(uid, game="mj", env="local", base=None, timeout=8):
    """拉取并解析回放数据。返回 ReplayResult；失败抛异常。

    用流式分块读取，避免 SSE 长连接或缓慢吐字导致 urllib 的 timeout 形同虚设
    （urlopen 的 timeout 是 socket 空闲超时，不是总超时）。总耗时超过 timeout 即抛 TimeoutError。
    """
    base = base or REPLAY_BASE
    params = urllib.parse.urlencode({"env": env, "game": game, "uid": uid})
    url = f"{base}/api/replay?{params}"
    logger.info("fetch replay: %s", url)

    req = urllib.request.Request(url, headers={"Accept": "text/event-stream"})
    deadline = time.time() + timeout
    body_parts = []
    total = 0
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
        try:
            while True:
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise TimeoutError(
                        f"回放拉取总超时（>{timeout}s，已收 {total} 字节，可能服务器未正常结束 SSE 流）")
                try:
                    chunk = resp.read(8192)
                except socket.timeout:
                    raise TimeoutError(
                        f"回放拉取 socket 空闲超时（>{timeout}s，已收 {total} 字节）")
                if not chunk:
                    break  # EOF：服务器正常关闭
                body_parts.append(chunk)
                total += len(chunk)
                # 已收到 done 事件或 body 足够大，视为流结束，避免继续等 EOF
                if b"event: done" in chunk or total > 4 * 1024 * 1024:  # 4 MB 保护
                    # 尝试把剩余缓冲读一小段再断
                    break
        finally:
            try:
                resp.close()
            except Exception:
                pass
    except TimeoutError:
        raise
    except urllib.error.HTTPError as e:
        # HTTP 错误码：读取 body 作为错误信息，但限制大小
        err_body = b""
        try:
            err_body = e.read(4096)
        except Exception:
            pass
        raise RuntimeError(
            f"回放服务器返回 HTTP {e.code}: {err_body.decode('utf-8', errors='replace')[:500]!r}"
        ) from e

    body_bytes = b"".join(body_parts)
    # errors='replace' 防止非 UTF-8 字节导致 UnicodeDecodeError
    body = body_bytes.decode("utf-8", errors="replace")
    return parse_sse(body)


def parse_sse(body):
    """解析 SSE 文本（event:/data: 行）为 ReplayResult。"""
    meta = None
    steps = []
    current_event = None
    data_lines = []

    def flush():
        nonlocal current_event, data_lines, meta
        if current_event is None or not data_lines:
            data_lines = []
            current_event = None
            return
        try:
            payload = json.loads("\n".join(data_lines))
        except Exception:
            payload = {"text": "\n".join(data_lines)}
        if current_event == "meta" and meta is None:
            meta = ReplayMeta(
                payload.get("uid"),
                payload.get("room"),
                payload.get("game"),
                payload.get("banker"),
                payload.get("cardsHex", ""),
                payload.get("text", ""),
            )
        elif current_event == "step":
            steps.append(ReplayStep(payload.get("seq"), payload.get("text", "")))
        data_lines = []
        current_event = None

    for line in body.splitlines():
        line = line.rstrip("\r")
        if not line.strip():
            flush()
            continue
        if line.startswith("event:"):
            flush()
            current_event = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:"):].strip())
    flush()

    if meta is None:
        raise ValueError("回放数据未包含 meta 信息（可能回放码无效或游戏类型不符）")

    def _step_sort_key(s):
        """seq 缺失时用 text 里的 '#NNN' 前缀；仍缺则排到最后。"""
        if isinstance(s.seq, (int, float)):
            return s.seq
        import re
        m = re.search(r'#(\d+)', s.text or '')
        return int(m.group(1)) if m else float('inf')

    steps.sort(key=_step_sort_key)
    return ReplayResult(meta, steps)