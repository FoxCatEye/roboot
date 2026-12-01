# -*- coding: utf-8 -*-
"""ScreenshotSnapshotProvider：从模拟器截图自动识别牌局，提供 GameSnapshot。

工作流程：
    1. next() 时，通过 EmulatorManager 获取模拟器 serial
    2. 通过 ScreenshotService 截取当前屏幕
    3. 通过 MahjongRecognizer 识别牌面
    4. 返回 GameSnapshot

使用方式：
    provider = ScreenshotSnapshotProvider(
        emulator_manager=em,
        screenshot_service=ss,
        recognizer=recognizer,
        emulator_indexes=[1],  # 绑定的模拟器索引
        ui_regions=...,        # 项目配置中的区域定义
    )
"""
from __future__ import annotations

import logging
from typing import List, Optional

from robot.engine.state import GameSnapshot

logger = logging.getLogger(__name__)


class ScreenshotSnapshotProvider:
    """从模拟器截图自动识别牌局的快照提供者。"""

    def __init__(self,
                 emulator_manager,
                 screenshot_service,
                 recognizer,
                 emulator_indexes: Optional[List[int]] = None,
                 ui_regions: Optional[dict] = None):
        self.em = emulator_manager
        self.ss = screenshot_service
        self.recognizer = recognizer
        self.emulator_indexes = emulator_indexes or []
        self.ui_regions = ui_regions or {}
        self._last_snapshot: Optional[GameSnapshot] = None
        self._last_error: str = ""
        self._last_screenshot: str = ""
        self._last_size = (0, 0)
        self._last_index = None
        # 上一次是否真的从已连接模拟器拿到了画面（False = 模拟器没连）
        self._source_ok = False

    def next(self, emulator_index: int, project_id: str,
             light: bool = False, n_melds: int = 0) -> Optional[GameSnapshot]:
        """获取最新快照：截图 → 识别 → 返回。

        Args:
            emulator_index: 首选模拟器索引（若提供，优先尝试该模拟器）
            project_id: 项目 ID（用于日志）
            light: 轻量模式——只截图不识别（探测回合用，省 CPU）。
                   返回 None，但会更新 _last_screenshot / _last_size。
            n_melds: 本局自家副露（碰/杠）数量，用于把手牌区左侧的副露剔除。
        """
        # 构建要尝试的模拟器列表：首选 + 绑定的 + 所有已连接的
        candidates = []
        if emulator_index:
            candidates.append(emulator_index)
        candidates.extend(self.emulator_indexes)
        # 如果没有指定任何模拟器，尝试所有已连接的
        if not self.emulator_indexes:
            candidates.extend(self.em.instances.keys())
        # 去重
        seen = set()
        ordered = []
        for idx in candidates:
            if idx not in seen:
                seen.add(idx)
                ordered.append(idx)

        # 遍历候选模拟器，找到第一个能识别出手牌的
        for idx in ordered:
            try:
                inst = self.em.instances.get(idx)
                if inst is None:
                    continue
                if not inst.connected:
                    continue

                serial = inst.serial
                if not serial:
                    continue

                # 设置区域上下文：真机用 regions_phone.json，
                # 模拟器用 regions.json（两者可同时运行）
                try:
                    from robot.region_store import set_context_serial
                    set_context_serial(serial)
                except Exception:
                    pass

                # 截图
                screenshot_path = self.ss.take_screenshot(serial)
                if not screenshot_path:
                    logger.debug("模拟器 %d 截图失败", idx)
                    continue
                self._source_ok = True

                # 识别（区域定义实时读取，用户改了「识别区域设置」立即生效）
                self._last_screenshot = screenshot_path
                if light:
                    # 轻量模式：只截图，不做牌面匹配（省 CPU，探测回合用）
                    self._last_size = tuple(
                        getattr(self.recognizer, "last_image_size", (0, 0)) or (0, 0))
                    self._last_index = idx
                    return None
                snapshot = self.recognizer.recognize(screenshot_path,
                                                     self._current_ui_regions(),
                                                     n_melds=n_melds)
                self._last_size = tuple(getattr(self.recognizer, "last_image_size", (0, 0)) or (0, 0))
                if snapshot is not None:
                    self._last_snapshot = snapshot
                    self._last_index = idx
                    self._last_error = ""
                    logger.info("模拟器 %d 识别成功: %d 手牌 + %d 牌河",
                                idx, len(snapshot.hand), len(snapshot.discards))
                    return snapshot
                else:
                    self._last_error = "未识别到手牌"
                    logger.debug("模拟器 %d 未识别到手牌", idx)

            except Exception as e:
                logger.warning("模拟器 %d 识别异常: %s", idx, e)
                self._last_error = str(e)

        # 所有候选都没能截到图：说明模拟器没连接 / 截图不可用。
        # 这个标志用来让上层区分"真的没轮到"和"根本没画面"，避免空转刷日志。
        self._source_ok = False
        if self._last_error:
            logger.debug("所有模拟器识别失败: %s", self._last_error)
        return None

    def source_ok(self) -> bool:
        """上一次取图是否真的从某个已连接模拟器拿到了画面。

        False 通常表示绑定的模拟器没连接（例如执行区选了两个机器人，
        但只连了一个模拟器）。
        """
        return bool(getattr(self, "_source_ok", False))

    def get_last_snapshot(self) -> Optional[GameSnapshot]:
        """返回上次成功识别的快照（缓存）。"""
        return self._last_snapshot

    def get_last_error(self) -> str:
        """返回上次的错误信息。"""
        return self._last_error

    def _current_ui_regions(self) -> dict:
        """取当前生效的区域定义。

        「识别区域设置」(RegionStore) 优先于项目配置里的 ui_regions，
        这样用户在界面上改区域后无需重启即可生效。
        """
        regions = dict(self.ui_regions or {})
        try:
            from robot.region_store import RegionStore
            st = RegionStore()
            r = st.get_rect("hand")
            if r:
                regions["hand_area"] = list(r)
            r = st.get_rect("turn_prompt")
            if r:
                regions["turn_prompt_area"] = list(r)
        except Exception:
            pass
        return regions

    def get_last_screenshot(self) -> str:
        """返回最近一次截图路径（用于检测"请出牌"提示）。"""
        return self._last_screenshot

    def get_last_size(self) -> tuple:
        """返回最近一次截图的 (宽, 高)。"""
        return self._last_size

    def get_last_index(self):
        """返回最近一次识别成功所用的模拟器索引（None 表示未知）。"""
        return self._last_index
