# -*- coding: utf-8 -*-
"""机器人知识库。

设计要点：
    - 主项目 E:\\Test_project\\test，知识库位于 E:\\Test_project\\knowledge base
    - 每个项目一份 config.json（结构化规则 + 策略 + UI 区域），保存在 robot/knowledge_base/projects/
    - 知识库的 Markdown 文档保留在原始路径，作为人类可读参考，不直接进决策链
    - tiles.Rules 对象在 load 时构建，方便直接给 advisor.tiles 使用
"""
import json
import os
import sys
import logging
from dataclasses import dataclass, field, asdict
from typing import Optional, Dict, List, Any

from robot.paths import kb_root, load_tiles

logger = logging.getLogger(__name__)

def _locate_projects_dir() -> str:
    """定位知识库 projects 目录。

    打包后必须优先用 **exe 同级** 的 robot/knowledge_base/projects，
    因为那是用户会改、且随版本迁移的那份；
    _internal 里的只是只读副本，路径也可能根本不存在。
    """
    try:
        from robot.paths import app_dir, _bundled_dir
        rel = os.path.join("robot", "knowledge_base", "projects")
        candidates = [os.path.join(app_dir(), rel)]
        if getattr(sys, "frozen", False):
            candidates.append(os.path.join(_bundled_dir(), rel))
            candidates.append(os.path.join(_bundled_dir(), "_internal", rel))
    except Exception:
        candidates = []
    candidates.append(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "projects"))
    for c in candidates:
        try:
            if os.path.isdir(c):
                return c
        except Exception:
            continue
    return candidates[0] if candidates else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "projects")


PROJECTS_DIR = _locate_projects_dir()


@dataclass
class ProjectConfig:
    """单个项目（如荣昌麻将）的知识库配置。"""
    id: str
    name: str
    description: str = ""

    # --- 麻将规则段：映射到 advisor.tiles.Rules ---
    rules: Dict[str, Any] = field(default_factory=dict)

    # --- 策略段 ---
    strategy: Dict[str, Any] = field(default_factory=dict)

    # --- UI 识别区域段（机器人视觉定位用） ---
    ui_regions: Dict[str, Any] = field(default_factory=dict)

    # --- 行为控制段 ---
    behavior: Dict[str, Any] = field(default_factory=lambda: {
        "dry_run": True,
        "alert_on_failure": True,
        "max_decisions_per_second": 1,
    })

    # --- 人类可读参考文档（Markdown 相对/绝对路径列表） ---
    docs: List[str] = field(default_factory=list)

    # --- 按人数分档的规则（如血战麻将：2人筒条 / 3-4人筒条万+定缺） ---
    # 结构：{"2": {...}, "3": {...}, "4": {...}}，为空表示不区分人数
    rules_by_player_count: Dict[str, Any] = field(default_factory=dict)
    # 当前人数（2/3/4），用于从 rules_by_player_count 里选档。
    # None 表示由运行时决定（通常取执行区机器人数量）。
    player_count: Optional[int] = None

    # --- 从 JSON 加载 ---
    @classmethod
    def from_json(cls, path: str) -> "ProjectConfig":
        with open(path, "r", encoding="utf-8-sig") as f:
            d = json.load(f)
        return cls.from_dict(d, source_path=path)

    @classmethod
    def from_dict(cls, d: dict, source_path: str = "") -> "ProjectConfig":
        return cls(
            id=str(d.get("id", "")),
            name=str(d.get("name", "")),
            description=d.get("description", ""),
            rules=d.get("rules") or {},
            strategy=d.get("strategy") or {},
            ui_regions=d.get("ui_regions") or {},
            behavior=d.get("behavior") or {
                "dry_run": True,
                "alert_on_failure": True,
                "max_decisions_per_second": 1,
            },
            docs=list(d.get("docs") or []),
            rules_by_player_count=d.get("rules_by_player_count") or {},
            player_count=(int(d["player_count"]) if d.get("player_count") else None),
        )

    def to_dict(self) -> dict:
        return asdict(self)

    # --- 规则对象工厂 ---
    def effective_rules(self, player_count: Optional[int] = None) -> Dict[str, Any]:
        """按人数取实际生效的规则段。

        优先级：
            1) rules_by_player_count 里对应人数的档位
            2) 否则回退到 rules 段
        """
        if not self.rules_by_player_count:
            return dict(self.rules)
        n = player_count if player_count is not None else self.player_count
        n = int(n) if n else 2
        r = self.rules_by_player_count.get(str(n))
        if r is None:
            # 人数不在配置里：取最接近的档位（向下取，再向上）
            keys = sorted(int(k) for k in self.rules_by_player_count.keys())
            if not keys:
                return dict(self.rules)
            pick = keys[0]
            for k in keys:
                if k <= n:
                    pick = k
            r = self.rules_by_player_count.get(str(pick)) or {}
        merged = dict(self.rules)
        merged.update(r)
        return merged

    def has_dingque(self, player_count: Optional[int] = None) -> bool:
        """当前人数是否需要定缺流程。"""
        return bool(self.effective_rules(player_count).get("has_dingque"))

    def build_rules(self, tiles=None):
        """按 self.rules 段构造一个 advisor.tiles.Rules 对象。"""
        t = tiles or load_tiles()
        # 用按人数解析后的规则，支持血战这类按人数分档的项目
        r = self.effective_rules()
        return t.Rules(
            active_suits=tuple(r.get("active_suits", (0, 1, 2))),
            missing_suit=r.get("missing_suit", False),
            flowers=r.get("flowers", False),
            seven_pairs=r.get("seven_pairs", True),
            four_per_kind=r.get("four_per_kind", 4),
            total_tiles=r.get("total_tiles"),
            laizi=tuple(r.get("laizi") or ()),
            win_pattern=r.get("win_pattern", "standard"),
            win_pattern_desc=r.get("win_pattern_desc", ""),
            fanji_flow=r.get("fanji_flow", False),
        )

    # --- 常用策略快捷访问 ---
    @property
    def is_dry_run(self) -> bool:
        return bool(self.behavior.get("dry_run", True))

    @property
    def forbidden_tiles(self) -> List[int]:
        return list(self.strategy.get("forbidden_tiles", []) or [])

    @property
    def style(self) -> str:
        return self.strategy.get("style", "balanced")


class KnowledgeBase:
    """项目配置注册表。

    初始化即扫描 projects/ 下所有 .json 文件；每次访问 build_rules 都返回新的 Rules 对象，
    调用方可自由修改不影响缓存。
    """

    def __init__(self, projects_dir: Optional[str] = None):
        self.projects_dir = projects_dir or PROJECTS_DIR
        self._projects: Dict[str, ProjectConfig] = {}
        self.load_all()

    # ------------------------------------------------------------------

    def load_all(self) -> None:
        """扫描 projects/ 下 .json 全部加载。"""
        self._projects.clear()
        if not os.path.isdir(self.projects_dir):
            logger.warning("知识库 projects 目录不存在：%s", self.projects_dir)
            return
        for name in sorted(os.listdir(self.projects_dir)):
            if not name.endswith(".json"):
                continue
            full = os.path.join(self.projects_dir, name)
            try:
                cfg = ProjectConfig.from_json(full)
                if cfg.id:
                    self._projects[cfg.id] = cfg
            except Exception as e:
                logger.error("加载项目配置失败 %s: %s", name, e)

    def get(self, project_id: str) -> Optional[ProjectConfig]:
        return self._projects.get(project_id)

    def list_ids(self) -> List[str]:
        return sorted(self._projects.keys())

    def list_all(self) -> List[ProjectConfig]:
        return [self._projects[k] for k in sorted(self._projects.keys())]

    # ------------------------------------------------------------------

    @staticmethod
    def project_config_path(project_id: str) -> str:
        """根据项目 id 推算 config.json 路径（约定：<id>.json 或 <id>_<name>.json 之一）。"""
        return os.path.join(PROJECTS_DIR, project_id + ".json")

    @staticmethod
    def kb_markdown_paths(project_id: str, project_config: Optional[ProjectConfig] = None) -> List[str]:
        """返回该项目在外部知识库目录下的候选 Markdown 路径（存在性由调用方判断）。"""
        if project_config is not None and project_config.docs:
            return list(project_config.docs)
        # 默认查找：knowledge base/麻将/<中文名>/*.md
        return []
