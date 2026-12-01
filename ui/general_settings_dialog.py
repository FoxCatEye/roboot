# -*- coding: utf-8 -*-
"""通用设置弹窗：配置等待/重试间隔与界面提速选项。

保存到 app_config.json。**每项的生效范围不同**（用户 11-13 明确标注）：

┌──────────────────────────────┬──────────────┬────────────────────────┐
│ 配置键                        │ 生效范围      │ 说明                    │
├──────────────────────────────┼──────────────┼────────────────────────┤
│ ui.default_wait_seconds      │ 脚本 + 机器人 │ 步骤默认等待 / 操作后等待 │
│ ui.discard_verify_wait       │ **机器人**    │ 出牌校验前额外等待       │
│ ui.discard_retry_count       │ **机器人**    │ 出牌失败重试次数         │
│ screenshot.use_scrcpy        │ 全局          │ 快速截图开关             │
│ ui.touch_retry_count         │ **仅脚本回放**│ 出牌识别失败x次后点"过"  │
│ ui.click_interval            │ **仅脚本回放**│ 多次点击间最小间隔       │
│ ui.retry_interval            │ **仅脚本回放**│ 步骤失败重试等待         │
│ ui.guo_interval              │ **仅脚本回放**│ 点"过"后的等待           │
│ ui.confirm_after_click       │ **仅脚本回放**│ 点击后画面确认提前继续   │
└──────────────────────────────┴──────────────┴────────────────────────┘

注：界面主题已移至执行日志区的下拉框（见 config.themes）
"""
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QFormLayout, QCheckBox,
)
from PySide6.QtCore import Qt
from ui.tips import fmt_secs, show_tip as _show_tip


class GeneralSettingsDialog(QDialog):
    def __init__(self, parent=None, script_engine=None):
        super().__init__(parent)
        self.setWindowTitle("通用设置")
        self.setMinimumSize(420, 300)
        self._script_engine = script_engine
        layout = QVBoxLayout(self)

        form = QFormLayout()
        # ---- 脚本 + 机器人 都生效 ----
        self.wait_edit = QLineEdit()
        self.wait_edit.setText(fmt_secs(self._load("ui.default_wait_seconds", 1)))
        self.wait_edit.setPlaceholderText("默认 1（秒）")
        self.wait_edit.setToolTip(
            "【脚本 + 机器人】都生效\n"
            "· 脚本回放：新建步骤的默认等待时间\n"
            "· 机器人：碰/杠/胡等操作后的统一等待（等动画播完再识别）")
        form.addRow("通用等待秒数:", self.wait_edit)

        # ---- **机器人专用**（用户 11-13 补充的入口）----
        self.discard_wait_edit = QLineEdit()
        self.discard_wait_edit.setText(
            fmt_secs(self._load("ui.discard_verify_wait", 1.0)))
        self.discard_wait_edit.setPlaceholderText("默认 1（秒）")
        self.discard_wait_edit.setToolTip(
            "【仅机器人】出牌校验前的额外等待\n"
            "叠加在「通用等待秒数」之上。\n"
            "出牌动画比碰/杠慢，若不等会误判「出牌失败」并触发多余重试。")
        form.addRow("出牌校验等待(秒):", self.discard_wait_edit)

        self.discard_retry_edit = QLineEdit()
        self.discard_retry_edit.setText(
            str(self._load("ui.discard_retry_count", 3)))
        self.discard_retry_edit.setPlaceholderText("默认 3（次）")
        self.discard_retry_edit.setToolTip(
            "【仅机器人】出牌识别失败后重试几次\n"
            "超过次数仍失败则放弃本轮、按「过」处理。")
        form.addRow("出牌重试次数(机器人):", self.discard_retry_edit)

        # ==================================================================
        # 【已注释】以下 4 项只在「脚本回放」功能里生效，机器人完全不使用。
        #
        # 用户确认（11-13）：脚本回放功能实际未使用（config/scripts.json、
        # config/tasks.json 都不存在），因此这些项**界面不显示、代码不执行**。
        #
        # 若要恢复脚本回放功能，取消下面整段的注释，并同步恢复 `_save()`
        # 里对应的解析与 set_val 调用即可。
        # ------------------------------------------------------------------
        # self.retry_edit = QLineEdit()
        # self.retry_edit.setText(str(self._load("ui.touch_retry_count", 3)))
        # self.retry_edit.setPlaceholderText("默认 3（次）")
        # form.addRow("出牌重试次数(仅脚本):", self.retry_edit)
        #
        # self.click_interval_edit = QLineEdit()
        # self.click_interval_edit.setText(
        #     fmt_secs(self._load("ui.click_interval", 0.1)))
        # self.click_interval_edit.setPlaceholderText("默认 0.1")
        # form.addRow("点击间隔(仅脚本):", self.click_interval_edit)
        #
        # self.retry_interval_edit = QLineEdit()
        # self.retry_interval_edit.setText(
        #     fmt_secs(self._load("ui.retry_interval", 2.0)))
        # self.retry_interval_edit.setPlaceholderText("默认 2")
        # form.addRow("重试间隔(仅脚本):", self.retry_interval_edit)
        #
        # self.guo_interval_edit = QLineEdit()
        # self.guo_interval_edit.setText(
        #     fmt_secs(self._load("ui.guo_interval", 1.0)))
        # self.guo_interval_edit.setPlaceholderText("默认 1")
        # form.addRow("点\"过\"等待(仅脚本):", self.guo_interval_edit)
        # ==================================================================

        # 【已注释】仅脚本回放：点击后画面确认（用户 11-13 禁用）
        # self.confirm_check = QCheckBox(
        #     "点击后画面确认（模板消失即提前继续，不睡满等待）")
        # self.confirm_check.setChecked(
        #     bool(self._load("ui.confirm_after_click", True)))
        layout.addLayout(form)
        # layout.addWidget(self.confirm_check)

        self.scrcpy_check = QCheckBox(
            "scrcpy 快速截图（后台拉流，截图~50ms；关闭则用 raw 截图~1s）【全局生效】")
        self.scrcpy_check.setChecked(bool(self._load("screenshot.use_scrcpy", True)))
        layout.addWidget(self.scrcpy_check)

        hint = QLabel(
            "【生效范围说明】\n"
            "· 脚本 + 机器人：通用等待秒数\n"
            "· 仅机器人：出牌校验等待、出牌重试次数\n"
            "· 全局：scrcpy 快速截图（需 av 解码库，失败自动回退 raw）\n"
            "注：原「出牌重试次数(仅脚本)/点击间隔/重试间隔/点过等待/"
            "画面确认」只服务脚本回放功能，已停用。")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        btn_row = QHBoxLayout()
        save_btn = QPushButton("保存")
        save_btn.clicked.connect(self._save)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.accept)
        btn_row.addStretch()
        btn_row.addWidget(save_btn)
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)

    @staticmethod
    def _load(key, default):
        try:
            from config.app_config import get
            v = get(key)
            return v if v is not None else default
        except Exception:
            return default

    def _save(self):
        def _num(text, name, lo=0.0):
            try:
                v = float(text.strip())
                if v < lo:
                    raise ValueError
                return v
            except ValueError:
                _show_tip(self, f"{name}需为≥{lo}的数字")
                return None

        wait = _num(self.wait_edit.text(), "通用等待秒数")
        if wait is None:
            return
        discard_wait = _num(self.discard_wait_edit.text(), "出牌校验等待", 0)
        if discard_wait is None:
            return
        discard_retry = _num(self.discard_retry_edit.text(),
                             "出牌重试次数(机器人)", 1)
        if discard_retry is None:
            return
        discard_retry = int(discard_retry)
        # 【已注释】仅脚本回放的 4 项（用户 11-13 禁用，界面已不显示）
        # retry = _num(self.retry_edit.text(), "出牌重试次数(仅脚本)", 1)
        # if retry is None:
        #     return
        # retry = int(retry)
        # click_iv = _num(self.click_interval_edit.text(), "点击间隔", 0)
        # if click_iv is None:
        #     return
        # retry_iv = _num(self.retry_interval_edit.text(), "重试间隔", 0)
        # if retry_iv is None:
        #     return
        # guo_iv = _num(self.guo_interval_edit.text(), "点\"过\"等待", 0)
        # if guo_iv is None:
        #     return
        try:
            from config.app_config import set_val, get as _get
            # 读旧默认等待秒数（用于批量更新已有脚本中"等于旧默认值"的步骤）
            old_wait = float(_get("ui.default_wait_seconds", 1) or 1)
            set_val("ui.default_wait_seconds", wait)
            # 【已注释】仅脚本回放的配置写入（用户 11-13 禁用）
            # set_val("ui.touch_retry_count", retry)
            # set_val("ui.click_interval", click_iv)
            # set_val("ui.retry_interval", retry_iv)
            # set_val("ui.guo_interval", guo_iv)
            # set_val("ui.confirm_after_click",
            #         self.confirm_check.isChecked())
            set_val("screenshot.use_scrcpy", self.scrcpy_check.isChecked())
            # **机器人专用**（用户 11-13 补充的入口）
            set_val("ui.discard_verify_wait", discard_wait)
            set_val("ui.discard_retry_count", discard_retry)
            # 【已注释】脚本回放功能未使用（用户 11-13），跳过脚本同步
            # if abs(old_wait - wait) > 1e-9:
            #     changed = self._sync_scripts_wait_seconds(old_wait, wait)
            #     if changed >= 0:
            #         extra = f"，已同步{changed}个脚本"
            #     else:
            #         extra = "（未找到脚本引擎，未同步）"
            # else:
            #     extra = ""
            extra = ""
            # 提示只列**实际生效**的项（仅脚本回放的已注释）
            _show_tip(self,
                      f"已保存（通用等待{fmt_secs(wait)}s，"
                      f"出牌校验等待{fmt_secs(discard_wait)}s，"
                      f"出牌重试{discard_retry}次，"
                      f"scrcpy{'开' if self.scrcpy_check.isChecked() else '关'}）")
            self.accept()
        except Exception as e:
            _show_tip(self, f"保存失败: {e}")

    def _sync_scripts_wait_seconds(self, old_wait, new_wait):
        """遍历所有脚本：wait_seconds 等于旧默认值的步骤改为新默认值（其他值不动）。
        返回更新了多少个脚本。"""
        se = self._script_engine
        if se is None:
            se = getattr(self.parent(), "se", None) if self.parent() else None
        if se is None:
            return -1  # -1 表示未拿到引擎（无法同步）
        try:
            changed = 0
            for script in se.list_scripts():
                updated = False
                for st in script.steps:
                    if getattr(st, "wait_seconds", None) == old_wait:
                        st.wait_seconds = new_wait
                        updated = True
                if updated:
                    se.update_script(script.name, script)
                    changed += 1
            return changed
        except Exception:
            return 0
