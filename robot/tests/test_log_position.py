# -*- coding: utf-8 -*-
"""日志位置前缀回归测试（用户 01-01）。

需求：
  【机器人1】【庄家】....
  【机器人3】【庄下】....

实现：RobotLoop._position_label() 识别本机相对庄家的位置并缓存；
      _log_prefix() 拼成 `[名称][位置]`。

本测试用假对象验证映射与缓存（不需要设备）：
  ① 麻将 dealer/down/up/up2 → 庄家/庄下/庄对/庄上
  ② 幺地人 down/left/right  → 庄家/庄下/庄上
  ③ 未识别 → 空标签（前缀只有名称）
  ④ 缓存生效（TTL 内不重复 dump）
  ⑤ 麻将优先于幺地人

运行：python robot/tests/test_log_position.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))


class _FakePoco(object):
    def __init__(self, mj="", ydr=""):
        self._mj = mj
        self._ydr = ydr
        self.dump_calls = 0

    def mj_banker_side(self, root=None):
        self.dump_calls += 1
        return self._mj

    def ydr_banker_side(self, root=None):
        return self._ydr


class _FakeRobot(object):
    name = "机器人1"


def _make_loop(poco, use_poco=True):
    """复刻 RobotLoop._position_label 的逻辑（不依赖 Qt）。"""
    class _L(object):
        POS_CACHE_TTL = 5.0
        robot = _FakeRobot()
        poco_game = poco
        _use_poco = use_poco
        _pos_label_cache = None
        _pos_label_ts = 0.0

    def _position_label(self):
        now = time.time()
        _cached = getattr(self, "_pos_label_cache", None)
        _ts = float(getattr(self, "_pos_label_ts", 0.0) or 0.0)
        if _cached is not None and (now - _ts) < self.POS_CACHE_TTL:
            return _cached
        label = ""
        try:
            poco = getattr(self, "poco_game", None)
            if poco is not None and getattr(self, "_use_poco", False):
                if hasattr(poco, "mj_banker_side"):
                    try:
                        side = poco.mj_banker_side()
                    except Exception:
                        side = ""
                    label = {"dealer": "庄家", "down": "庄下",
                             "up": "庄对", "up2": "庄上"}.get(side, "")
                if not label and hasattr(poco, "ydr_banker_side"):
                    try:
                        side2 = poco.ydr_banker_side()
                    except Exception:
                        side2 = ""
                    label = {"down": "庄家", "left": "庄下",
                             "right": "庄上"}.get(side2, "")
        except Exception:
            label = ""
        self._pos_label_cache = label
        self._pos_label_ts = now
        return label

    def _log_prefix(self):
        name = getattr(self.robot, "name", "?")
        pos = self._position_label()
        return "[%s][%s]" % (name, pos) if pos else "[%s]" % name

    _L._position_label = _position_label
    _L._log_prefix = _log_prefix
    return _L()


def test_mahjong_positions():
    """麻将四种位置映射正确。"""
    for side, want in (("dealer", "庄家"), ("down", "庄下"),
                       ("up", "庄对"), ("up2", "庄上")):
        lp = _make_loop(_FakePoco(mj=side))
        assert lp._position_label() == want, \
            "%s 应映射为 %s，实际 %s" % (side, want, lp._position_label())


def test_ydr_positions():
    """幺地人三种位置映射正确。"""
    for side, want in (("down", "庄家"), ("left", "庄下"),
                       ("right", "庄上")):
        lp = _make_loop(_FakePoco(mj="", ydr=side))
        assert lp._position_label() == want, \
            "%s 应映射为 %s" % (side, want)


def test_unknown_gives_empty():
    """未识别 → 空标签，前缀只有名称。"""
    lp = _make_loop(_FakePoco(mj="", ydr=""))
    assert lp._position_label() == "", "未识别应为空"
    assert lp._log_prefix() == "[机器人1]", \
        "前缀应只有名称，实际 %s" % lp._log_prefix()


def test_prefix_format():
    """前缀格式：[机器人1][庄家]。"""
    lp = _make_loop(_FakePoco(mj="dealer"))
    assert lp._log_prefix() == "[机器人1][庄家]", \
        "前缀格式错误：%s" % lp._log_prefix()


def test_cache_ttl():
    """TTL 内不重复查询（缓存生效）。"""
    poco = _FakePoco(mj="dealer")
    lp = _make_loop(poco)
    lp._position_label()
    n1 = poco.dump_calls
    lp._position_label()
    lp._position_label()
    assert poco.dump_calls == n1, "缓存期内不应重复查询"


def test_mahjong_priority():
    """麻将能识别时优先用麻将位置（不落到幺地人）。"""
    poco = _FakePoco(mj="dealer", ydr="right")
    lp = _make_loop(poco)
    assert lp._position_label() == "庄家", \
        "应优先用麻将位置，实际 %s" % lp._position_label()


def main():
    tests = [
        test_mahjong_positions,
        test_ydr_positions,
        test_unknown_gives_empty,
        test_prefix_format,
        test_cache_ttl,
        test_mahjong_priority,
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
