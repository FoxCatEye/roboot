# -*- coding: utf-8 -*-
"""幺地人统计记录器：按局记录手牌 + 「过」计数。

## 流程（用户 11-17 给出的例子）

    点击开始 → 检查是否已开局 → 未开局 → 点【准备】 → 开局
      → 记录机器人1手牌 → 记录2 → 记录3
      → 所有玩家已记录 → 全员点过
      → 第2局开始 → 记录1 → 记录2 → 记录3 → 全员点过 …

## 关键点

**「过」是依次询问，不是同时** —— 所以必须用**计数**判断
所有玩家是否都点过：每台机器人点过一次就 +1，凑满总人数即进入下一局。

## 记录时机

用户确认：**发牌后 / 点过前**记录一次（反映"是否可以起牌"）。
同一局同一机器人只记第一次，避免重复。
"""
import json
import logging
import os
import time
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class YdrRecorder(object):
    """按局统计幺地人手牌。"""

    def __init__(self, max_rounds: int = 0):
        """max_rounds = 0 表示**无上限**（只有手动停止才结束）。"""
        self.max_rounds = max(0, int(max_rounds or 0))
        self.reset()

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def reset(self) -> None:
        self.round_no = 0                      # 当前局号（1 起）
        self.records: Dict[int, Dict[str, dict]] = {}   # {局号: {robot_id: stat}}
        self._guo: Dict[int, set] = {}          # {局号: {已点过的 robot_id}}
        self._ready: set = set()                # 已准备的机器人
        self._robot_ids: List[str] = []
        self.started = False
        self.finished = False
        self._ts_start = 0.0
        # 当前局开始时刻（用于过滤切局残留点击）
        self._round_started_ts = 0.0

    def start(self, robot_ids: List[str], max_rounds: Optional[int] = None) -> None:
        """开始统计。"""
        self.reset()
        self._robot_ids = list(robot_ids or [])
        if max_rounds is not None:
            self.max_rounds = max(0, int(max_rounds or 0))
        self.round_no = 1
        self.records[1] = {}
        self._guo[1] = set()
        import time as _t
        self._round_started_ts = _t.time()
        self.started = True
        self._ts_start = time.time()
        logger.info("[幺地人统计] 开始：%d 台机器人，%s",
                    len(self._robot_ids),
                    ("最多 %d 局" % self.max_rounds) if self.max_rounds > 0
                    else "不限局数（手动停止才结束）")

    def finish(self) -> None:
        self.finished = True
        logger.info("[幺地人统计] 结束：共记录 %d 局", len(self.records))

    @property
    def total_players(self) -> int:
        return len(self._robot_ids)

    # ------------------------------------------------------------------
    # 准备
    # ------------------------------------------------------------------

    def mark_ready(self, robot_id: str) -> bool:
        """上报已准备。Returns: 是否全员已准备。"""
        self._ready.add(str(robot_id))
        return len(self._ready) >= self.total_players > 0

    def all_ready(self) -> bool:
        return self.total_players > 0 and len(self._ready) >= self.total_players

    # ------------------------------------------------------------------
    # 手牌记录
    # ------------------------------------------------------------------

    def record_hand(self, robot_id: str, hand: List, stat: dict) -> bool:
        """记录一台机器人的手牌统计。

        同一局同一机器人**只记第一次**（发牌后 / 点过前）。

        Returns: True 表示本次真的记下了（之前没记过）
        """
        rid = str(robot_id)
        cur = self.round_no
        self.records.setdefault(cur, {})
        if rid in self.records[cur]:
            return False        # 已记过，跳过
        self.records[cur][rid] = {
            "hand": list(hand or []),
            "tuo": stat.get("tuo", 0),
            "mao": stat.get("mao", 0),
            "can_play": stat.get("can_play", 0),
            "fan": stat.get("fan", 0),
            "fan_text": stat.get("fan_text", "-"),
            "tuhuo": stat.get("tuhuo", 0),
            "tuhuo_text": stat.get("tuhuo_text", "-"),
            "soft": stat.get("soft", 0),
            "hard": stat.get("hard", 0),
            "ts": time.time(),
        }
        return True

    def all_recorded(self) -> bool:
        """本局所有机器人都已记录手牌。"""
        cur = self.records.get(self.round_no, {})
        return self.total_players > 0 and len(cur) >= self.total_players

    def recorded_count(self) -> int:
        return len(self.records.get(self.round_no, {}))

    # ------------------------------------------------------------------
    # 「过」计数（依次询问 → 必须计数）
    # ------------------------------------------------------------------

    def on_guo(self, robot_id: str, require_recorded: bool = False) -> bool:
        """某机器人点了【过】。

        Args:
            require_recorded: 是否要求"本局已记录手牌"才计数。
                **默认 False**（用户 11-19 修正）：
                  最初设为 True 是为了过滤"上局残留点击"，但实测
                  手牌读取偶尔失败 → 该机器人的「过」被永久忽略
                  → 卡死在 2/3 无法推进（06:21~07:02 死锁）。
                  现在改为：**实际点击成功后一律计入**，
                  残留点击问题由 `_ydr_step` 里的"本局已点过则跳过点击"
                  来规避（点过就不再点，自然不会误加）。

        Returns: True 表示全员都已点过 → 可以进入下一局
        """
        rid = str(robot_id)
        cur = self.round_no
        self._guo.setdefault(cur, set())
        if rid in self._guo[cur]:
            return self.all_guo()      # 重复点过不算新的
        if require_recorded:
            if rid not in (self.records.get(cur) or {}):
                logger.debug(
                    "[幺地人统计] 第 %d 局：%s 点过但本局未记录手牌 → 忽略",
                    cur, rid)
                return self.all_guo()
        # **过滤切局瞬间的残留点击**（用户 11-19）：
        # 局号刚推进 1.5 秒内，若该机器人本局还没记录手牌，
        # 说明这是上一局界面的残留【过】按钮 → 忽略。
        import time as _t
        _started = float(getattr(self, "_round_started_ts", 0.0) or 0.0)
        if _started > 0 and (_t.time() - _started) < 1.5:
            if rid not in (self.records.get(cur) or {}):
                logger.debug(
                    "[幺地人统计] 第 %d 局：%s 切局 %.1fs 内点过且未记录手牌 "
                    "→ 视为上局残留，忽略",
                    cur, rid, _t.time() - _started)
                return self.all_guo()
        self._guo[cur].add(rid)
        logger.info("[幺地人统计] 第 %d 局：%s 点过（%d/%d）",
                    cur, rid, len(self._guo[cur]), self.total_players)
        return self.all_guo()

    def all_guo(self) -> bool:
        """本局全员是否都已点过。"""
        cur = self.round_no
        return (self.total_players > 0
                and len(self._guo.get(cur, set())) >= self.total_players)

    def round_stalled(self, timeout: float = 120.0) -> bool:
        """本局是否卡太久（用户 11-19 兜底）。

        若某台机器人因掉线/手牌读不到等原因始终不点「过」，
        会导致整局卡死。超过 timeout 秒仍未收齐 → 返回 True，
        调用方可强制推进到下一局。
        """
        import time as _t
        started = float(getattr(self, "_round_started_ts", 0.0) or 0.0)
        if started <= 0:
            return False
        return (_t.time() - started) >= float(timeout or 120.0)

    def guo_count(self) -> int:
        return len(self._guo.get(self.round_no, set()))

    # ------------------------------------------------------------------
    # 进入下一局
    # ------------------------------------------------------------------

    def next_round(self) -> bool:
        """进入下一局。

        Returns: True 表示还有局可记；False 表示已达上限
        """
        # **max_rounds <= 0 表示无上限**（用户 11-18）
        if self.max_rounds > 0 and self.round_no >= self.max_rounds:
            logger.info("[幺地人统计] 已达 %d 局上限", self.max_rounds)
            return False
        self.round_no += 1
        self.records.setdefault(self.round_no, {})
        self._guo.setdefault(self.round_no, set())
        # **记录切局时刻**（用户 11-19）：用于识别"上局残留点击"。
        # 切局后 1.5 秒内的「过」视为残留（界面还没刷新），不予计数。
        import time as _t
        self._round_started_ts = _t.time()
        if self.max_rounds > 0:
            logger.info("[幺地人统计] 进入第 %d/%d 局",
                        self.round_no, self.max_rounds)
        else:
            logger.info("[幺地人统计] 进入第 %d 局（不限）", self.round_no)
        return True

    def should_finish(self) -> bool:
        """是否该结束统计（局数用尽 或 已 finish）。"""
        if self.finished:
            return True
        # 无上限时永不自动结束
        if self.max_rounds <= 0:
            return False
        return self.round_no >= self.max_rounds

    # ------------------------------------------------------------------
    # 导出
    # ------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "max_rounds": self.max_rounds,
            "round_no": self.round_no,
            "robot_ids": list(self._robot_ids),
            "started": self.started,
            "finished": self.finished,
            "ts_start": self._ts_start,
            "records": {str(k): v for k, v in self.records.items()},
        }

    def save_json(self, path: str) -> bool:
        try:
            d = os.path.dirname(os.path.abspath(path))
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)
            logger.info("[幺地人统计] 已保存 %s", path)
            return True
        except Exception as e:
            logger.warning("[幺地人统计] 保存失败：%s", e)
            return False

    # ------------------------------------------------------------------

    def summary_line(self) -> str:
        _r = ("%d" % self.round_no) if self.max_rounds <= 0 else \
             ("%d/%d" % (self.round_no, self.max_rounds))
        return ("第 %s 局 | 已记录 %d/%d 台 | 已点过 %d/%d 台"
                % (_r,
                   self.recorded_count(), self.total_players,
                   self.guo_count(), self.total_players))
