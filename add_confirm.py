# -*- coding: utf-8 -*-
"""在 RobotManager 中增加「再来一局确认」机制（用户 11-13）。

需求：
    其他机器人找不到「同意」按钮时，需要**回问点「再来一局」的那台**：
      · 确认点击成功 → 通知其他机器人**重新检查邀请框**（可能只是还没弹出来）
      · 确认点击失败 → 让那台**重新点**「再来一局」，然后再通知大家点同意

实现：
    · `request_again_confirm(asker)`：其他机器人发起确认请求
    · `take_again_confirm_request()`：检查员取走待处理请求（取走即清空）
    · `reply_again_confirm(ok, actor)`：检查员回复结果
    · `again_confirm_result()`：其他机器人读取结果
"""
import io

P = "robot/manager.py"
src = io.open(P, encoding="utf-8").read()

anchor = "    def force_advance_by_button(self, robot_id: str, button: str) -> bool:"

block = '''    # ------------------------------------------------------------------
    # 「再来一局」点击确认机制（用户 11-13）
    #
    # 场景：检查员点完「再来一局」后通知大家点「同意」，
    # 但其他机器人可能**找不到「同意」按钮**（邀请框还没弹出来，
    # 或者检查员那次其实没点成功）。
    #
    # 处理：点不到「同意」的机器人**回问检查员**要一个确认：
    #   · 检查员确认成功 → 大家重新检查邀请框（再等等就会弹）
    #   · 检查员确认失败 → 检查员**重新点**「再来一局」，然后重新通知
    # ------------------------------------------------------------------

    def request_again_confirm(self, asker: str = "") -> bool:
        """其他机器人请求检查员确认「再来一局」是否点成功。

        Returns: True 表示请求已登记（同一次只会登记一次，避免刷屏）
        """
        with self._notify_cv:
            if self._again_confirm_pending:
                return False
            self._again_confirm_pending = True
            self._again_confirm_asker = asker or ""
            self._again_confirm_gen = int(
                getattr(self, "_again_confirm_gen", 0)) + 1
            self._notify_cv.notify_all()
        logger.info("[重开局] %s 请求确认「再来一局」是否点成功", asker or "-")
        return True

    def take_again_confirm_request(self):
        """检查员取走待处理的确认请求（取走即清空）。

        Returns: 请求方 robot_id，没有请求返回 None
        """
        with self._notify_cv:
            if not self._again_confirm_pending:
                return None
            who = self._again_confirm_asker
            self._again_confirm_pending = False
            self._again_confirm_asker = ""
            return who or "?"

    def reply_again_confirm(self, ok: bool, actor: str = "") -> None:
        """检查员回复确认结果。

        Args:
            ok: True=「再来一局」已点成功；False=没点成功（需要重点）
        """
        with self._notify_cv:
            self._again_confirm_ok = bool(ok)
            self._again_confirm_by = actor or ""
            self._again_confirm_ready = True
            self._again_confirm_gen = int(
                getattr(self, "_again_confirm_gen", 0)) + 1
            self._notify_cv.notify_all()
        logger.info("[重开局] 确认结果：再来一局%s（%s）",
                    "已点成功" if ok else "未点成功，需重新点击", actor or "-")

    def again_confirm_result(self):
        """其他机器人读取确认结果。

        Returns: (ready, ok)
            ready=False → 还没有结果
            ready=True, ok=True  → 已点成功，重新检查邀请框
            ready=True, ok=False → 没点成功，等检查员重新点击
        """
        with self._notify_cv:
            return (bool(getattr(self, "_again_confirm_ready", False)),
                    bool(getattr(self, "_again_confirm_ok", False)))

    def wait_again_confirm(self, timeout: float = 3.0):
        """等待检查员确认结果（带超时）。

        Returns: (ready, ok)
        """
        with self._notify_cv:
            if not getattr(self, "_again_confirm_ready", False):
                self._notify_cv.wait(timeout)
            return (bool(getattr(self, "_again_confirm_ready", False)),
                    bool(getattr(self, "_again_confirm_ok", False)))

    def clear_again_confirm(self) -> None:
        """新一轮重开局 → 清空确认状态。"""
        with self._notify_cv:
            self._again_confirm_pending = False
            self._again_confirm_asker = ""
            self._again_confirm_ready = False
            self._again_confirm_ok = False
            self._again_confirm_by = ""

    def force_advance_by_button(self, robot_id: str, button: str) -> bool:'''

assert anchor in src, "未找到 force_advance_by_button 锚点"
src = src.replace(anchor, block + anchor, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("已在 RobotManager 加确认机制")
