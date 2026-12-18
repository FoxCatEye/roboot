# -*- coding: utf-8 -*-
"""綦江麻将：**鸡牌统计**记录器 + 网页报表（用户 12-17）。

口径（用户给定）：
  · 每个机器人，在**有人胡牌 → 进入小局结算界面**时，读自己手牌里的鸡牌数上报；
  · 调查员（调度器）按「小局 × 机器人」记账；
  · 停止后生成网页报表，**并标注该小局是谁胡的**。

鸡牌数 = 手牌（OverPanel/…/Cards/Hands）下"有 State 的牌张"
       + 胡牌（…/Cards/HuCard/Card1）下"有 State 的牌张"；
       **HuCard/CardJi 下的 State 不计**（见 provider.qj_ji_count）。

运行：python robot/tests/test_qj_stats.py
"""
from __future__ import annotations

import io
import json
import logging
import os
import time
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class QjStatsRecorder(object):
    """綦江麻将鸡牌统计。

    · `max_rounds=0` → 不设上限（直到手动停止）；
    · `max_rounds=N` → 统计到第 N 小局后自动停止。
    """

    def __init__(self, max_rounds: int = 0):
        self.max_rounds = max(0, int(max_rounds or 0))
        self.robot_ids: List[str] = []
        self.started = 0.0
        self.finished = 0.0
        # {round_no: {robot_id: {"ji": int, "hu": bool}}}
        self.rows: Dict[int, Dict[str, dict]] = {}

    # ------------------------------------------------------------ 生命周期
    def start(self, robot_ids: List[str],
              max_rounds: Optional[int] = None) -> None:
        if max_rounds is not None:
            self.max_rounds = max(0, int(max_rounds or 0))
        self.robot_ids = list(robot_ids or [])
        self.rows = {}
        self.started = time.time()
        self.finished = 0.0

    def finish(self) -> None:
        if not self.finished:
            self.finished = time.time()

    # ------------------------------------------------------------ 记账
    def record(self, robot_id: str, round_no: int, ji: int,
               is_hu: bool = False) -> bool:
        """记录某台机器人在某小局的鸡牌数。返回 True 表示写入了新数据。"""
        if not robot_id or int(round_no) <= 0 or int(ji) < 0:
            return False
        row = self.rows.setdefault(int(round_no), {})
        old = row.get(robot_id)
        item = {"ji": int(ji), "hu": bool(is_hu)}
        if old == item:
            return False
        row[robot_id] = item
        # 有人胡牌 → 该小局唯一
        if is_hu:
            for _rid, _it in row.items():
                if _rid != robot_id:
                    _it["hu"] = False
        return True

    def hu_of(self, round_no: int) -> str:
        """该小局谁胡的（robot_id，未知返回 ""）。"""
        for _rid, _it in (self.rows.get(int(round_no)) or {}).items():
            if _it.get("hu"):
                return _rid
        return ""

    def round_complete(self, round_no: int) -> bool:
        """该小局所有机器人都上报了吗（用于日志提示）。"""
        row = self.rows.get(int(round_no)) or {}
        return bool(self.robot_ids) and all(
            _rid in row for _rid in self.robot_ids)

    def rounds_done(self) -> int:
        """已有数据的（且完整的）小局数。"""
        if not self.robot_ids:
            return len(self.rows)
        return sum(1 for r in self.rows if self.round_complete(r))

    def should_stop(self) -> bool:
        """达到上限 → 该停了（0 = 不设上限）。"""
        return bool(self.max_rounds) and self.rounds_done() >= self.max_rounds

    def max_zero_streak(self, robot_id: str) -> int:
        """某台机器人**最高连续无鸡次数**（用户 12-18）。

        按小局号升序统计：鸡牌数 == 0 记一次，遇到 >0 清零，取历史最大。
        """
        best = cur = 0
        for rnd in sorted(self.rows):
            it = self.rows[rnd].get(robot_id) or {}
            if it.get("ji") is None:
                continue
            if int(it.get("ji", 0)) == 0:
                cur += 1
                best = max(best, cur)
            else:
                cur = 0
        return best

    def zero_streak_now(self, robot_id: str) -> int:
        """某台机器人**当前**连续无鸡次数（末尾连续 0 的个数）。"""
        cur = 0
        for rnd in sorted(self.rows):
            it = self.rows[rnd].get(robot_id) or {}
            if it.get("ji") is None:
                continue
            cur = cur + 1 if int(it.get("ji", 0)) == 0 else 0
        return cur

    def total_of(self, robot_id: str) -> int:
        return sum(int(it.get("ji", 0))
                   for row in self.rows.values()
                   for rid, it in row.items() if rid == robot_id)

    # ------------------------------------------------------------ 导出
    def to_dict(self) -> dict:
        return {
            "project": "qijiang_mahjong",
            "kind": "ji_stats",
            "max_rounds": self.max_rounds,
            "robot_ids": list(self.robot_ids),
            "started": self.started,
            "finished": self.finished or time.time(),
            "rows": {str(k): v for k, v in sorted(self.rows.items())},
        }

    def save_json(self, path: str) -> bool:
        try:
            with io.open(path, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, ensure_ascii=False, indent=1)
            return True
        except Exception as e:
            logger.warning("[綦江统计] 保存 json 失败：%s", e)
            return False

    def summary_line(self) -> str:
        return ("綦江鸡牌统计：%d 小局 / %d 台 / 上限=%s"
                % (self.rounds_done(), len(self.robot_ids),
                   self.max_rounds or "不限"))


def build_html(rec: QjStatsRecorder, title: str = "綦江麻将鸡牌统计",
               names: Optional[dict] = None) -> str:
    """生成网页报表（小局 × 机器人，**标注胡牌者**，末尾合计）。"""
    ids = list(rec.robot_ids) or sorted(
        {rid for row in rec.rows.values() for rid in row})
    # **表头用机器人名称**（用户 12-18）：robot_1 → 机器人1
    nm = dict(names or {})
    rounds = sorted(rec.rows)
    head = "".join("<th>%s</th>" % _e(nm.get(rid) or _short(rid))
                   for rid in ids)
    body = []
    for r in rounds:
        row = rec.rows.get(r) or {}
        hu = rec.hu_of(r)
        cells = []
        for rid in ids:
            it = row.get(rid) or {}
            ji = it.get("ji")
            mark = " 🐔胡" if rid == hu else ""
            cells.append("<td>%s%s</td>"
                         % ("-" if ji is None else _e(str(ji)), mark))
        body.append("<tr><td>第 %d 局</td>%s</tr>" % (r, "".join(cells)))
    if not body:
        body.append("<tr><td colspan=\"%d\">（暂无数据）</td></tr>"
                    % (len(ids) + 1))
    totals = []
    for rid in ids:
        hu_n = sum(1 for r in rounds if rec.hu_of(r) == rid)
        totals.append("<td>%d 张%s<br>最高连续无鸡 %d 次</td>"
                      % (rec.total_of(rid),
                         "（胡 %d 次）" % hu_n if hu_n else "",
                         rec.max_zero_streak(rid)))
    dur = max(0, int((rec.finished or time.time()) - (rec.started or 0)))
    return """<!doctype html><html><head><meta charset="utf-8">
<title>%(title)s</title>
<style>
body{font-family:"Microsoft YaHei",Arial,sans-serif;background:#f5f6f8;margin:24px;color:#222}
h1{font-size:20px;margin:0 0 6px}
.meta{color:#666;font-size:13px;margin-bottom:14px}
table{border-collapse:collapse;background:#fff;box-shadow:0 1px 4px rgba(0,0,0,.08)}
th,td{border:1px solid #dfe3e8;padding:7px 14px;font-size:14px;text-align:center}
th{background:#eef2f7}
tr:nth-child(even) td{background:#fafbfc}
tr.total td{background:#eef7ee;font-weight:bold}
</style></head><body>
<h1>%(title)s</h1>
<div class="meta">%(meta)s</div>
<table><tr><th>小局</th>%(head)s</tr>%(body)s
<tr class="total"><td>合计</td>%(totals)s</tr></table>
</body></html>""" % {
        "title": _e(title),
        "meta": _e("共 %d 小局 · %d 台机器人 · 上限 %s · 用时 %d 分钟"
                   % (len(rounds), len(ids), rec.max_rounds or "不限",
                      dur // 60)),
        "head": head,
        "body": "".join(body),
        "totals": "".join(totals),
    }


def _e(s: str) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def _short(rid: str) -> str:
    return str(rid)


def save_html(rec: QjStatsRecorder, path: str,
              title: str = "綦江麻将鸡牌统计",
              names: Optional[dict] = None) -> Optional[str]:
    try:
        d = os.path.dirname(os.path.abspath(path))
        if d and not os.path.isdir(d):
            os.makedirs(d)
        with io.open(path, "w", encoding="utf-8") as f:
            f.write(build_html(rec, title, names))
        return path
    except Exception as e:
        logger.warning("[綦江统计] 保存报表失败：%s", e)
        return None


def default_report_path(prefix: str = "qj_stats") -> str:
    root = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    name = "%s_%s.html" % (prefix, time.strftime("%Y%m%d_%H%M%S"))
    return os.path.join(root, "logs", name)


def open_in_browser(path: str) -> bool:
    try:
        os.startfile(path)      # Windows
        return True
    except Exception:
        try:
            import webbrowser
            return bool(webbrowser.open(path))
        except Exception:
            return False
