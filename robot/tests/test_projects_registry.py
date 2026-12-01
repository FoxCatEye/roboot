# -*- coding: utf-8 -*-
"""项目隔离注册表回归测试（步骤 1 骨架，纯逻辑不需要设备）。

覆盖：
  ① 基类方法全部"未实现"（返回 None/False）
  ② register / get_handler 按项目 id 注册与获取
  ③ handler_implements：基类占位方法不算实现；子类覆盖才算
  ④ 未知项目 id → None
  ⑤ HandlerContext 从 loop 提取字段

运行：python robot/tests/test_projects_registry.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from robot.projects import (  # noqa: E402
    HandlerContext, ProjectHandler, register, get_handler,
    handler_implements, _HANDLERS,
)


class _DummyHandler(ProjectHandler):
    id = "dummy_proj"

    def decide_discard(self, ctx):
        return ("tex_1", "测试理由")


class _Dummy:
    robot = "R"
    scheduler = None
    poco_game = None
    kb = None
    _use_poco = True


def test_base_methods_are_placeholders():
    """基类方法全部返回 None/False（占位）。"""
    h = ProjectHandler()
    ctx = HandlerContext(_Dummy())
    assert h.decide_discard(ctx) is None
    assert h.decide_action(ctx) is None
    assert h.detect_phase(ctx) is None
    assert h.on_hu(ctx) is None
    assert h.pre_game_phase(ctx) is None
    assert h.settle_flow(ctx) is None


def test_register_and_get():
    """注册与获取。"""
    before = len(_HANDLERS)
    h = _DummyHandler()
    register(h)
    assert len(_HANDLERS) == before + 1
    got = get_handler("dummy_proj")
    assert got is h, "get_handler 应返回注册的实例"
    # 清理（不污染其他测试）
    _HANDLERS.pop("dummy_proj", None)


def test_implements_detection():
    """基类占位不算实现；子类覆盖才算。"""
    h = _DummyHandler()
    assert handler_implements(h, "decide_discard"), \
        "子类覆盖了 decide_discard，应算实现"
    assert not handler_implements(h, "decide_action"), \
        "子类没覆盖 decide_action（基类占位），不算实现"
    assert not handler_implements(h, "on_hu"), \
        "基类占位 on_hu 不算实现"
    assert not handler_implements(None, "decide_discard"), \
        "handler 为 None 时应返回 False"


def test_unknown_project_returns_none():
    """未知项目 id → None。"""
    assert get_handler("no_such_project") is None
    assert get_handler("") is None


def test_context_fields():
    """HandlerContext 从 loop 提取字段。"""
    d = _Dummy()
    ctx = HandlerContext(d)
    assert ctx.robot == "R"
    assert ctx.use_poco is True


def test_register_requires_id():
    """没有 id 的 handler 注册应报错。"""
    class _NoId(ProjectHandler):
        pass
    try:
        register(_NoId())
        raise AssertionError("无 id 注册应抛 ValueError")
    except ValueError:
        pass


def main():
    tests = [
        test_base_methods_are_placeholders,
        test_register_and_get,
        test_implements_detection,
        test_unknown_project_returns_none,
        test_context_fields,
        test_register_requires_id,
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
