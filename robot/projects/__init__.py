# -*- coding: utf-8 -*-
"""项目处理器注册表（用户 12-01 项目隔离重构）。

用法（框架侧）：
    from robot.projects import get_handler
    handler = get_handler(self.kb.id)
    if handler is not None and handler.implements("decide_discard"):
        tex, why = handler.decide_discard(ctx)

迁移路径（渐进，每步可独立回滚）：
    步骤 2  robot/projects/yaodiren.py  —— 幺地人决策
    步骤 3  幺地人流程
    步骤 4  robot/projects/mahjong.py   —— 麻将专属
    步骤 5  robot/projects/pdk.py       —— 扑克专属
"""
from __future__ import annotations

from typing import Dict, Optional

from robot.projects.base import HandlerContext, ProjectHandler

_HANDLERS: Dict[str, ProjectHandler] = {}


def register(handler: ProjectHandler) -> None:
    """注册项目处理器（按 handler.id）。"""
    if not getattr(handler, "id", ""):
        raise ValueError("ProjectHandler 缺少 id")
    _HANDLERS[handler.id] = handler


def get_handler(project_id: str) -> Optional[ProjectHandler]:
    """按知识库项目 id 取处理器；未注册返回 None。"""
    if not project_id:
        return None
    return _HANDLERS.get(str(project_id))


def handler_implements(handler: Optional[ProjectHandler], method: str) -> bool:
    """handler 是否**真正实现**了某方法。

    基类方法一律返回 None/False（占位）——不能算"实现"。
    判据：子类覆盖了该方法（type(handler).method 不是 ProjectHandler 的）。
    """
    if handler is None:
        return False
    try:
        fn = getattr(type(handler), method, None)
        base_fn = getattr(ProjectHandler, method, None)
        return fn is not None and fn is not base_fn
    except Exception:
        return False


# ------------------------------------------------------------------
# 内置项目处理器注册（步骤 2：幺地人）
# ------------------------------------------------------------------


def _register_builtin() -> None:
    """注册内置项目处理器（模块加载时执行一次）。"""
    try:
        from robot.projects.yaodiren import YaodirenHandler
        register(YaodirenHandler())
    except Exception as _e:      # pragma: no cover
        pass
    # **扑克**（步骤 5，用户 01-01）
    try:
        from robot.projects.pdk import PdkHandler
        register(PdkHandler())
    except Exception as _e:      # pragma: no cover
        import logging
        logging.getLogger(__name__).warning(
            "PdkHandler 注册失败（回落现有逻辑）：%s", _e)

    # **麻将：每个项目独立文件**（用户 12-01：不要放到一起）
    _mj = [
        ("robot.projects.mj_qijiang", "QijiangMahjongHandler"),
        ("robot.projects.mj_rongchang", "RongchangMahjongHandler"),
        ("robot.projects.mj_rongchang_yaojibian",
         "RongchangYaojibianHandler"),
        ("robot.projects.mj_xuezhan", "XuezhanMahjongHandler"),
    ]
    for _mod, _cls in _mj:
        try:
            _m = __import__(_mod, fromlist=[_cls])
            register(getattr(_m, _cls)())
        except Exception as _e:      # pragma: no cover
            import logging
            logging.getLogger(__name__).warning(
                "%s 注册失败（回落现有逻辑）：%s", _cls, _e)


_register_builtin()


# 导出（供框架 import）
__all__ = ["HandlerContext", "ProjectHandler", "register",
           "get_handler", "handler_implements", "_HANDLERS"]
