# -*- coding: utf-8 -*-
"""robot 包入口。

对外暴露：
    - Robot, RobotLoop          # 机器人核心
    - RobotManager              # 多机器人管理
    - DecisionEngine            # 决策引擎
    - StrategyEngine            # 策略引擎
    - KnowledgeBase             # 知识库加载
    - GameSnapshot, Decision    # 数据结构
"""
from .robot_main import Robot, RobotLoop
from .manager import RobotManager
from .engine.decision import DecisionEngine
from .engine.strategy import StrategyEngine
from .engine.state import GameSnapshot, Decision, DiscardCandidate
from .knowledge_base import KnowledgeBase

__all__ = [
    "Robot", "RobotLoop", "RobotManager",
    "DecisionEngine", "StrategyEngine", "KnowledgeBase",
    "GameSnapshot", "Decision", "DiscardCandidate",
]

__version__ = "0.1.0"
