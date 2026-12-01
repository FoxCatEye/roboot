# -*- coding: utf-8 -*-
"""幺地人统计报表（HTML 网页表格）。

## 输出格式（用户 11-17 指定）

            机器人1                |          机器人2
        可打   番数   吐火          |      可打   番数   吐火
    第1局   1     -      -          |        0      4      -
    第2局   1     3      -          |        1      -      1
    ...

## 列含义

- **可打**：1 = 卯数≥7 且 坨数≥33(闲)/34(庄)；0 = 不可打
- **番数**：理论番 = 幺地人三牌番 + 吐火番（软吐/硬吐各 1 番）；< 3 记 "-"
- **吐火**：软吐×1 + 硬吐×1（每个吐火算 1）；无则 "-"
"""
import html
import logging
import os
import time
from typing import Dict, List, Optional

from robot.stats import ydr_cards as C

logger = logging.getLogger(__name__)


_CSS = """
body { font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
       background:#f5f6f8; margin:0; padding:24px; color:#222; }
h1 { font-size:20px; margin:0 0 6px; }
.meta { color:#666; font-size:13px; margin-bottom:18px; }
table { border-collapse:collapse; background:#fff;
        box-shadow:0 1px 4px rgba(0,0,0,.08); }
th, td { border:1px solid #d8dce3; padding:7px 14px;
         text-align:center; font-size:14px; }
th.robot { background:#e8eefc; font-weight:600; }
th.sub   { background:#f2f5fb; font-weight:500; color:#444; }
td.round { background:#fafbfd; font-weight:600; color:#555; }
td.yes   { color:#1a7f37; font-weight:600; }
td.no    { color:#c0392b; font-weight:600; }
td.dash  { color:#aaa; }
.sep     { border-left:2px solid #9aa7c7 !important; }
.footer  { margin-top:16px; color:#888; font-size:12px; }
.total   { margin-top:18px; padding:12px 16px; background:#fff;
           border:1px solid #d8dce3; border-left:4px solid #1a7f37;
           font-size:14px; line-height:1.9; }
.total b { color:#1a7f37; }
"""


def _cell(val: str, cls: str = "") -> str:
    v = html.escape(str(val))
    if v == "-":
        cls = "dash"
    return '<td class="%s">%s</td>' % (cls, v) if cls else "<td>%s</td>" % v


def build_html(recorder, title: str = "幺地人统计报表") -> str:
    """由 YdrRecorder 生成 HTML 文本。"""
    robot_ids: List[str] = list(getattr(recorder, "_robot_ids", []) or [])
    if not robot_ids:
        # 从记录里推断
        seen = []
        for per in (getattr(recorder, "records", {}) or {}).values():
            for rid in per:
                if rid not in seen:
                    seen.append(rid)
        robot_ids = sorted(seen)

    records: Dict[int, dict] = getattr(recorder, "records", {}) or {}
    max_rounds = int(getattr(recorder, "max_rounds", 0) or 0)

    # 实际有数据的最大局号
    last = 0
    for k, per in records.items():
        if per:
            last = max(last, int(k))
    rounds = sorted(r for r in records if records[r]) or list(range(1, 1))

    # ---------- 表头 ----------
    head1 = ['<th class="round" rowspan="2">局数</th>']
    head2 = []
    for i, rid in enumerate(robot_ids):
        sep = ' sep' if i == 0 else ''
        head1.append('<th class="robot%s" colspan="3">机器人%d</th>'
                     % (sep, i + 1))
        for j, sub in enumerate(("可打", "番数", "吐火")):
            cls = "sub" + (" sep" if (i == 0 and j == 0) else "")
            head2.append('<th class="%s">%s</th>' % (cls, sub))

    # ---------- 表体 ----------
    body = []
    for r in rounds:
        per = records.get(r, {})
        row = ['<td class="round">第%d局</td>' % r]
        for i, rid in enumerate(robot_ids):
            d = per.get(rid) or {}
            sep = " sep" if i == 0 else ""
            if not d:
                row.append('<td class="dash%s">-</td>' % sep)
                row.append('<td class="dash">-</td>')
                row.append('<td class="dash">-</td>')
                continue
            cp = int(d.get("can_play", 0) or 0)
            row.append(_cell(str(cp), ("yes" if cp else "no") + sep))
            row.append(_cell(d.get("fan_text", "-")))
            row.append(_cell(d.get("tuhuo_text", "-")))
        body.append("<tr>%s</tr>" % "".join(row))

    # ---------- 统计汇总 ----------
    total_games = len([r for r in rounds if records.get(r)])
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    meta = ("共 %d 台机器人 · 记录 %d 局%s · 生成于 %s"
            % (len(robot_ids), total_games,
               ("（上限 %d 局）" % max_rounds) if max_rounds else "（不限局数）", ts))

    # ---------- 总统计（用户 11-18）----------
    # n = **实际记录局数 × 人数**
    #   （用户 11-18 修正：即使用户设置了 20 局，只跑了 3 局就手动停止，
    #     也应按 3×人数 算，而不是 20×人数）
    # x = 可打总次数、y = 番牌≥3 次数、z = 有吐火次数
    _n_players = len(robot_ids)
    _n_rounds = total_games if total_games > 0 else 0
    n = max(1, _n_rounds * _n_players) if _n_players else 1

    x = y = z = 0
    for r in rounds:
        for rid in robot_ids:
            d = (records.get(r) or {}).get(rid)
            if not d:
                continue
            x += int(d.get("can_play", 0) or 0)
            if str(d.get("fan_text", "-")) != "-":
                y += 1
            if str(d.get("tuhuo_text", "-")) != "-":
                z += 1

    def _pct(v: int) -> str:
        try:
            return "%d/%d（%.0f%%）" % (v, n, v * 100.0 / n)
        except Exception:
            return "%d/%d（-）" % (v, n)

    # 每台机器人的可打率（保留，作为明细参考）
    stats = []
    for i, rid in enumerate(robot_ids):
        _t = _ok = 0
        for r in rounds:
            d = (records.get(r) or {}).get(rid)
            if not d:
                continue
            _t += 1
            _ok += int(d.get("can_play", 0) or 0)
        rate = ("%.0f%%" % (_ok * 100.0 / _t)) if _t else "-"
        stats.append("机器人%d：可打 %d/%d（%s）" % (i + 1, _ok, _t, rate))

    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>%s</title><style>%s</style></head><body>
<h1>%s</h1>
<div class="meta">%s</div>
<table>
<thead>
<tr>%s</tr>
<tr>%s</tr>
</thead>
<tbody>
%s
</tbody>
</table>
<div class="total">
<b>总统计</b>（n = %d 局 × %d 人 = %d）<br>
可打：<b>%s</b>　番牌：<b>%s</b>　吐火：<b>%s</b>
</div>
<div class="footer">%s<br>
可打：1=卯数≥7且坨数≥33(闲)/34(庄)；番数：理论番=幺地人三牌番+吐火番（软吐/硬吐各1番），&lt;3 记 -；
吐火：软吐×1+硬吐×1（每个吐火算1），无则 -</div>
</body></html>""" % (
        html.escape(title), _CSS, html.escape(title), html.escape(meta),
        "".join(head1), "".join(head2),
        "\n".join(body) if body else '<tr><td colspan="99" class="dash">（暂无数据）</td></tr>',
        _n_rounds, _n_players, n,
        _pct(x), _pct(y), _pct(z),
        " · ".join(stats) if stats else "",
    )


def save_html(recorder, path: str, title: str = "幺地人统计报表") -> Optional[str]:
    """生成 HTML 并写入文件，返回绝对路径。"""
    try:
        text = build_html(recorder, title)
        d = os.path.dirname(os.path.abspath(path))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        logger.info("[幺地人统计] 报表已生成：%s", path)
        return os.path.abspath(path)
    except Exception as e:
        logger.warning("[幺地人统计] 生成报表失败：%s", e)
        return None


def open_in_browser(path: str) -> bool:
    """用系统默认浏览器打开报表。"""
    try:
        import webbrowser
        return bool(webbrowser.open("file:///" + os.path.abspath(path).replace("\\", "/")))
    except Exception as e:
        logger.debug("[幺地人统计] 打开浏览器失败：%s", e)
        return False


def default_report_path(prefix: str = "ydr_stats") -> str:
    """默认报表路径：logs/ydr_stats_YYYYmmdd_HHMMSS.html"""
    # 本文件在 robot/stats/ 下 → 需向上退 3 层才到项目根
    #   robot/stats/report_html.py
    #   ↑1 robot/stats  ↑2 robot  ↑3 项目根
    _root = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    base = os.path.join(_root, "logs")
    return os.path.join(base, "%s_%s.html" % (prefix, time.strftime("%Y%m%d_%H%M%S")))
