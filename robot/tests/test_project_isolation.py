# -*- coding: utf-8 -*-
"""项目隔离验证（用户 12-02 方案A）。

要求：各项目代码/函数**不共用**，避免互相影响。
唯一允许共用：base.py（ProjectHandler 基类 + 注册表）。

本测试是**护栏**：以后若有人再把流程抽成共用 Mixin，这里会失败。

覆盖：
  ① 不存在 mahjong_flow / baoting_flow / blood_battle_flow 模块
  ② 各项目 handler 不继承任何 Mixin（只有 ProjectHandler）
  ③ 每个项目的流程方法是**定义在自己文件里**的
  ④ 项目之间的方法对象互不相同（不是同一个函数对象）
  ⑤ base.py 仍然存在且提供注册表（允许共用）

运行：python robot/tests/test_project_isolation.py
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.projects import _HANDLERS, get_handler  # noqa: E402

_PROJ_DIR = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "projects")

_FLOW_MODULES = ["mahjong_flow", "baoting_flow", "blood_battle_flow"]


def test_flow_modules_removed():
    """① 三个共用 flow 模块已删除（文件不存在、不可导入）。"""
    for name in _FLOW_MODULES:
        path = os.path.join(_PROJ_DIR, name + ".py")
        assert not os.path.exists(path), \
            "共用模块 %s.py 应已删除（用户 12-02 方案A）" % name
        mod = "robot.projects." + name
        assert mod not in sys.modules, \
            "%s 不应被导入" % mod


def test_no_mixin_inheritance():
    """② 各 handler 不继承 Mixin（基类只有 ProjectHandler）。"""
    for pid, h in _HANDLERS.items():
        bases = [b.__name__ for b in h.__class__.__bases__]
        for bad in ("MahjongFlowMixin", "BloodBattleMixin",
                    "RongchangBaotingMixin"):
            assert bad not in bases, \
                "%s 不应继承 %s（实际基类 %s）" % (pid, bad, bases)
        assert "ProjectHandler" in bases, \
            "%s 应继承 ProjectHandler（实际 %s）" % (pid, bases)


def test_flow_methods_defined_in_own_file():
    """③ 流程方法定义在项目自己的文件里。"""
    _flow = ("step_exchange", "step_dingque", "step_baoting",
             "try_baoting", "should_continue_blood_battle")
    checked = 0
    for pid, h in _HANDLERS.items():
        cls_file = os.path.basename(inspect.getfile(h.__class__))
        for m in _flow:
            fn = getattr(h.__class__, m, None)
            if fn is None:
                continue
            # 方法所在的类必须是本项目的类
            owner = getattr(fn, "__qualname__", "").split(".")[0]
            assert owner == h.__class__.__name__, \
                "%s 的 %s 来自 %s（应定义在 %s 里）" % (
                    pid, m, owner, h.__class__.__name__)
            assert cls_file.startswith("mj_"), \
                "%s 应在 mj_*.py 里，实际 %s" % (pid, cls_file)
            checked += 1
    assert checked >= 10, "应检查到至少 10 个流程方法，实际 %d" % checked


def test_methods_not_shared_objects():
    """④ 不同项目的同名方法**不是同一个函数对象**（真正独立）。"""
    pairs = [
        ("qijiang_mahjong", "rongchang_mahjong"),
        ("rongchang_mahjong", "rongchang_yaojibian"),
        ("rongchang_mahjong", "xuezhan_mahjong"),
    ]
    for a, b in pairs:
        ha, hb = get_handler(a), get_handler(b)
        for m in ("step_exchange", "step_dingque", "step_baoting"):
            fa = getattr(ha.__class__, m, None)
            fb = getattr(hb.__class__, m, None)
            if fa is None or fb is None:
                continue
            assert fa is not fb, \
                "%s 与 %s 的 %s 是同一个函数对象（未隔离）" % (a, b, m)


def test_base_still_shared():
    """⑤ base.py 仍存在（基类 + 注册表允许共用）。"""
    path = os.path.join(_PROJ_DIR, "base.py")
    assert os.path.exists(path), "base.py 必须保留（注册表机制）"
    from robot.projects.base import ProjectHandler, HandlerContext
    assert ProjectHandler is not None
    assert HandlerContext is not None
    assert len(_HANDLERS) == 6, "应有 6 个项目注册，实际 %d" % len(_HANDLERS)


def test_edit_one_does_not_affect_other():
    """⑥ 改动一个项目的方法不影响另一个（用猴子补丁验证）。"""
    ha = get_handler("qijiang_mahjong")
    hb = get_handler("rongchang_mahjong")
    orig_b = hb.__class__.step_exchange

    def _fake(self, ctx):
        return "patched"

    ha.__class__.step_exchange = _fake
    try:
        assert hb.__class__.step_exchange is orig_b, \
            "改綦江的方法不应影响荣昌"
    finally:
        del ha.__class__.step_exchange


def main():
    tests = [
        test_flow_modules_removed,
        test_no_mixin_inheritance,
        test_flow_methods_defined_in_own_file,
        test_methods_not_shared_objects,
        test_base_still_shared,
        test_edit_one_does_not_affect_other,
    ]
    failed = 0
    for t in tests:
        try:
            t()
            print("  [PASS] %s" % t.__name__)
        except AssertionError as e:
            failed += 1
            print("  [FAIL] %s: %s" % (t.__name__, e))
    print("=" * 44)
    print("通过 %d / 失败 %d / 总数 %d"
          % (len(tests) - failed, failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
