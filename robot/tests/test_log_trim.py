# -*- coding: utf-8 -*-
"""启动日志截断回归测试（用户 12-02）。

需求：重启应用时删除旧日志，只保留最近 100 条。

覆盖：
  ① 超过 100 条 → 只留最后 100 条
  ② 不足 100 条 → 全部保留
  ③ 文件不存在 → 返回 None（不报错）
  ④ 保留的是**最新**的（末行不变）
  ⑤ 截断后文件可正常追加

运行：python robot/tests/test_log_trim.py
"""
import io
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from main import _trim_log_file, _LOG_KEEP_LINES  # noqa: E402


def _write_log(path, n):
    """写 n 行测试日志，返回 (首行, 末行)。"""
    lines = ["2026-12-02 10:00:%02d [INFO] test: 第 %d 条" % (i % 60, i)
             for i in range(n)]
    with io.open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return lines[0], lines[-1]


def _read_lines(path):
    with io.open(path, encoding="utf-8") as f:
        return [ln.rstrip("\n") for ln in f if ln.strip()]


def test_keep_last_100():
    """超过 100 条 → 只留最后 100 条。"""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "app.log")
        first, last = _write_log(p, 500)
        r = _trim_log_file(p)
        assert r is not None, "应返回统计信息"
        old, new, n = r
        assert n == _LOG_KEEP_LINES, "应保留 100 条，实际 %d" % n
        rows = _read_lines(p)
        assert len(rows) == 100, "文件应有 100 行，实际 %d" % len(rows)
        assert rows[-1] == last, "末行应是最新的那条"
        assert first not in rows, "最早的行应被删除"


def test_less_than_100_keeps_all():
    """不足 100 条 → 全部保留。"""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "app.log")
        _write_log(p, 30)
        r = _trim_log_file(p)
        assert r is not None
        assert r[2] == 30, "应保留 30 条，实际 %d" % r[2]
        assert len(_read_lines(p)) == 30


def test_missing_file_returns_none():
    """文件不存在 → None（不抛异常）。"""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "no_such.log")
        assert _trim_log_file(p) is None


def test_latest_lines_preserved():
    """保留的必须是**最新**的 100 条（顺序不变）。"""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "app.log")
        _write_log(p, 250)
        before = _read_lines(p)[-100:]
        _trim_log_file(p)
        after = _read_lines(p)
        assert after == before, "保留内容应与原文件最后 100 行完全一致"


def test_can_append_after_trim():
    """截断后文件可正常追加（日志继续写入）。"""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "app.log")
        _write_log(p, 200)
        _trim_log_file(p)
        with io.open(p, "a", encoding="utf-8") as f:
            f.write("2026-12-02 12:00:00 [INFO] test: 新日志\n")
        rows = _read_lines(p)
        assert len(rows) == 101, "应有 101 行，实际 %d" % len(rows)
        assert "新日志" in rows[-1]


def test_crlf_tolerated():
    """CRLF 行尾也能正确截断（Windows 常见）。"""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "app.log")
        with io.open(p, "wb") as f:
            for i in range(150):
                f.write(("line-%d" % i).encode() + b"\r\n")
        r = _trim_log_file(p)
        assert r is not None and r[2] == 100, "CRLF 应保留 100 条，实际 %s" % (
            r[2] if r else None)


def main():
    tests = [
        test_keep_last_100,
        test_less_than_100_keeps_all,
        test_missing_file_returns_none,
        test_latest_lines_preserved,
        test_can_append_after_trim,
        test_crlf_tolerated,
    ]
    failed = 0
    for t in tests:
        try:
            t()
            print("  [PASS] %s" % t.__name__)
        except AssertionError as e:
            failed += 1
            print("  [FAIL] %s: %s" % (t.__name__, e))
    print("=" * 40)
    print("通过 %d / 失败 %d / 总数 %d"
          % (len(tests) - failed, failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
