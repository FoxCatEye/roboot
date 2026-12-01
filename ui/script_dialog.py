import json
import os
import time
from pathlib import Path
from PySide6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPlainTextEdit,
    QPushButton, QListWidget, QListWidgetItem,
    QTableWidget, QTableWidgetItem, QComboBox, QHeaderView,
    QAbstractItemView, QSplitter, QWidget, QLineEdit, QFormLayout,
    QRadioButton, QButtonGroup
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIntValidator
from services.script_engine import Script, ScriptStep
from config import themes
from ui.tips import fmt_secs, show_tip
from ui.image_paste import ImagePasteTextEdit, ThumbnailStrip, PasteManager


class ScriptDialog(QDialog):
    script_saved = Signal()

    def __init__(self, script_engine, emulator_manager, template_manager=None,
                 edit_script=None, script_type="normal", parent=None):
        super().__init__(parent)
        self.se = script_engine
        self.em = emulator_manager
        self.tm = template_manager
        self.edit_script = edit_script
        self.default_script_type = script_type
        self._generated_script = None
        self._pm = PasteManager()

        if edit_script:
            self.setWindowTitle("编辑脚本")
        else:
            self.setWindowTitle("新增脚本")
        self.setMinimumSize(1275, 975)
        self._init_ui()
        if edit_script:
            self._load_script(edit_script)
        else:
            if script_type == "general":
                self.rb_general.setChecked(True)
            elif script_type == "replay":
                self.rb_replay.setChecked(True)
            else:
                self.rb_normal.setChecked(True)

    def _init_ui(self):
        layout = QVBoxLayout(self)

        # 顶部：脚本名称
        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("脚本名称:"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("脚本名称")
        if not self.edit_script:
            self.name_edit.setText("脚本_" + time.strftime("%Y%m%d_%H%M%S"))
        top_row.addWidget(self.name_edit, 1)
        layout.addLayout(top_row)

        # 主体：左右两栏
        body = QHBoxLayout()

        # 左：脚本类型 + 回放参数 + 输入描述 + 生成
        left = QVBoxLayout()
        type_row = QHBoxLayout()
        type_row.addWidget(QLabel("脚本类型:"))
        self.rb_normal = QRadioButton("普通脚本")
        self.rb_general = QRadioButton("通用脚本")
        self.rb_replay = QRadioButton("回放脚本")
        self.type_group = QButtonGroup(self)
        self.type_group.addButton(self.rb_normal)
        self.type_group.addButton(self.rb_general)
        self.type_group.addButton(self.rb_replay)
        type_row.addWidget(self.rb_normal)
        type_row.addWidget(self.rb_general)
        type_row.addWidget(self.rb_replay)
        type_row.addStretch()
        left.addLayout(type_row)

        # 回放参数（仅"回放脚本"类型显示）
        self.replay_widget = QWidget()
        replay_lay = QVBoxLayout(self.replay_widget)
        replay_lay.setContentsMargins(0, 0, 0, 0)
        replay_lay.setSpacing(4)

        replay_form = QHBoxLayout()
        replay_form.addWidget(QLabel("回放码:"))
        self.uid_edit = QLineEdit()
        self.uid_edit.setPlaceholderText("例如 10003208")
        replay_form.addWidget(self.uid_edit, 2)
        replay_form.addWidget(QLabel("服务器:"))
        self.env_combo = QComboBox()
        self.env_combo.addItem("测试服", "local")
        self.env_combo.addItem("正式服", "prod")
        replay_form.addWidget(self.env_combo)
        replay_lay.addLayout(replay_form)

        replay_form2 = QHBoxLayout()
        replay_form2.addWidget(QLabel("游戏:"))
        self.game_combo = QComboBox()
        self.game_combo.addItems(["麻将", "长牌", "扑克"])
        replay_form2.addWidget(self.game_combo)
        replay_form2.addWidget(QLabel("提交服务器:"))
        self.host_combo = QComboBox()
        self.host_combo.setFixedWidth(180)
        replay_form2.addWidget(self.host_combo)
        replay_lay.addLayout(replay_form2)
        left.addWidget(self.replay_widget)

                # 各游戏对应的提交服务器选项（精简为常用：130/227）
        self.games = {
            "麻将": [
                ("192.168.31.130", "服务器-130"),
                ("192.168.31.227", "服务器-227"),
            ],
            "长牌": [
                ("192.168.31.130", "本地LS服"),
                ("192.168.31.227", "测试服-227"),
            ],
            "扑克": [
                ("192.168.31.130", "本地服-130"),
                ("192.168.31.227", "本地服-227"),
            ],
        }
        self._update_host_combo()
        self.game_combo.currentIndexChanged.connect(self._update_host_combo)

        # 类型切换：仅回放脚本显示回放参数
        self.rb_normal.toggled.connect(self._update_replay_visible)
        self.rb_general.toggled.connect(self._update_replay_visible)
        self.rb_replay.toggled.connect(self._update_replay_visible)

        self.desc_label = QLabel("输入操作描述（用逗号或顿号分隔），点击生成脚本。支持 Ctrl+V 粘贴截图作为参考图:")
        left.addWidget(self.desc_label)
        self.input_edit = ImagePasteTextEdit(self._pm)
        self.input_edit.setPlaceholderText("例如：模拟器1点击更多茶馆，进入我的茶馆界面，模拟器2点击新华茶馆\n\nCtrl+V 粘贴截图作为参考图，步骤文本中自动插入 [图N] 标记。")
        self.input_edit.setMinimumHeight(120)
        self.input_edit.image_pasted.connect(self._on_image_pasted)
        left.addWidget(self.input_edit, 1)

        # 缩略图条：显示粘贴的参考图
        self.thumbnail_strip = ThumbnailStrip()
        self.thumbnail_strip.thumbnail_removed.connect(self._on_thumbnail_removed)
        left.addWidget(self.thumbnail_strip)

        gen_row = QHBoxLayout()
        self.gen_btn = QPushButton("生成脚本")
        self.gen_btn.clicked.connect(self._generate)
        gen_row.addStretch()
        gen_row.addWidget(self.gen_btn)
        left.addLayout(gen_row)

        body.addLayout(left, 1)

        # 右：脚本步骤 + JSON + 保存
        right = QVBoxLayout()
        right.addWidget(QLabel("脚本步骤（每步可选择不同模拟器）:"))
        self.step_table = QTableWidget(0, 5)
        self.step_table.setHorizontalHeaderLabels(["序号", "操作描述", "模板", "等待(秒)", "执行模拟器"])
        self.step_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.step_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.step_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.step_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Fixed)
        self.step_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Fixed)
        self.step_table.setColumnWidth(0, 50)
        self.step_table.setColumnWidth(3, 70)
        self.step_table.setColumnWidth(4, 160)
        self.step_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.step_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.step_table.setMinimumHeight(200)
        right.addWidget(self.step_table, 3)

        right.addWidget(QLabel("脚本JSON（可编辑）:"))
        self.script_edit = QPlainTextEdit()
        self.script_edit.setPlaceholderText("生成的脚本将显示在这里...")
        right.addWidget(self.script_edit, 2)

        btn_row = QHBoxLayout()
        self.save_btn = QPushButton("保存脚本" if not self.edit_script else "保存修改")
        self.save_btn.clicked.connect(self._save)
        self.save_btn.setEnabled(False)
        btn_row.addStretch()
        btn_row.addWidget(self.save_btn)
        right.addLayout(btn_row)

        body.addLayout(right, 3)
        layout.addLayout(body, 1)
        self._update_replay_visible()

    def _get_connected_emulators(self):
        result = {}
        for inst in self.em.instances.values():
            if inst.connected:
                result[inst.index] = inst.name
        return result

    def _load_script(self, script):
        self.name_edit.setText(script.name)
        stype = getattr(script, 'script_type', 'normal')
        if stype == "general":
            self.rb_general.setChecked(True)
        elif stype == "replay":
            self.rb_replay.setChecked(True)
        else:
            self.rb_normal.setChecked(True)
        if script.description:
            self.input_edit.setPlainText(script.description)
        # 恢复已保存的参考图缩略图
        images = getattr(script, 'images', None) or []
        if images:
            img_refs = []
            base = self._pm.base_dir
            for i, rel in enumerate(images, 1):
                full = base / rel
                if full.exists():
                    img_refs.append((str(full), i))
            if img_refs:
                self.input_edit.set_images(img_refs)
                self.thumbnail_strip.set_images(img_refs)
        self._generated_script = script
        self._populate_step_table(script)
        self._update_json_edit(script)
        self.save_btn.setEnabled(True)

    def _update_replay_visible(self):
        """仅"回放码脚本"类型显示回放参数区（操作描述常驻显示）"""
        is_replay = self.rb_replay.isChecked()
        self.replay_widget.setVisible(is_replay)

    def _on_image_pasted(self, path: str, idx: int):
        """图片粘贴回调：更新缩略图条。"""
        self.thumbnail_strip._add_thumbnail(path, idx)

    def _on_thumbnail_removed(self, idx: int):
        """缩略图移除回调：同步更新输入文本中的 [图N] 标记。"""
        text = self.input_edit.toPlainText()
        text = text.replace(f"[图{idx}]", "")
        self.input_edit.setPlainText(text)
        # 同步更新 ImagePasteTextEdit 的内部引用
        self.input_edit._cached_images = [
            (p, i) for p, i in self.input_edit._cached_images if i != idx
        ]

    def _update_host_combo(self):
        """根据游戏类型刷新"提交服务器"下拉框选项"""
        game = self.game_combo.currentText()
        items = self.games.get(game, [("192.168.31.227", "默认服务器")])
        self.host_combo.clear()
        for value, label in items:
            self.host_combo.addItem(label, value)
        # 默认选中 227（若有）
        idx = self.host_combo.findData("192.168.31.227")
        if idx >= 0:
            self.host_combo.setCurrentIndex(idx)

    def _generate(self):
        # 回放码脚本：拉取回放数据并生成脚本
        if self.rb_replay.isChecked():
            from services.replay_client import fetch_replay, GAME_ALIAS
            from services.replay_script_builder import build_replay_script
            uid_text = self.uid_edit.text().strip() if hasattr(self, 'uid_edit') else ""
            if not uid_text or not uid_text.isdigit():
                show_tip(self, "请输入有效的回放码（数字）")
                return
            game_cn = self.game_combo.currentText()
            game = GAME_ALIAS.get(game_cn, "mj")
            env = self.env_combo.currentData() or "local"
            host = self.host_combo.currentData() or "192.168.31.227"
            try:
                result = fetch_replay(uid_text, game=game, env=env)
            except Exception as e:
                show_tip(self, f"获取回放数据失败:\n{e}")
                return
            # 把回放分析文本填入操作描述（照搬分析）
            try:
                lines = [result.meta.text] if result.meta.text else []
                for st in result.steps:
                    lines.append(st.text)
                self.input_edit.setPlainText("\n".join(lines))
            except Exception:
                pass
            try:
                script = build_replay_script(
                    result, self.tm, create_desk_template=None,
                    deal_server=f"http://{host}", game_type=game)
            except Exception as e:
                show_tip(self, f"生成回放脚本失败:\n{e}")
                return
            script.name = self.name_edit.text().strip() or script.name
            script.script_type = "replay"
            self._generated_script = script
            self._populate_step_table(script)
            self._update_json_edit(script)
            self.save_btn.setEnabled(True)
            return

        # 普通/通用脚本：文字生成
        text = self.input_edit.toPlainText().strip()
        if not text:
            show_tip(self, "请输入操作描述")
            return

        connected = self._get_connected_emulators()
        em_indices = sorted(connected.keys())

        # 检测配牌码格式（bug库格式）：0xHHHH,0xHHHH,...
        import re
        dealer_match = re.search(
            r'((?:0x[0-9a-fA-F]{4},?){3,})',
            text, re.MULTILINE
        )
        dealer_code = ""
        if dealer_match:
            dealer_code = dealer_match.group(1).rstrip(",")
            # 复制到剪贴板供配牌器使用
            QApplication.clipboard().setText(dealer_code)
            show_tip(self, f"配牌码已复制到剪贴板（{len(dealer_code.split(','))} 项）\n请粘贴到配牌器数据栏")

        # 检测手牌描述格式（bug库格式）：手牌：XXX 自摸：YYY
        from services.dealer_code import generate_dealer_code
        if not dealer_code:
            dealer_info = generate_dealer_code(text)
            if dealer_info:
                dealer_code = dealer_info["code"]
                QApplication.clipboard().setText(dealer_code)
                show_tip(self, f"从手牌描述生成配牌码成功\n{len(dealer_code.split(','))} 项，已复制到剪贴板")

        # 提取复现步骤（移除配牌码和手牌描述部分）
        steps_text = text
        if dealer_code:
            steps_text = re.sub(
                r'(?:配牌码[：:]?\s*|手牌[：:]?\s*)[^0x\u4e00-\u9fa5\d]*'
                r'(?:0x[0-9a-fA-F]{4}(?:,\s*0x[0-9a-fA-F]{4})*)',
                '', text
            )
            steps_text = re.sub(
                r'(?:手牌[：:]?\s*[\u4e00-\u9fa5\d\s]+)'
                r'(?:\s*自摸[：:]?\s*[\u4e00-\u9fa5\d\s]+)?',
                '', text
            )
            steps_text = steps_text.strip()

        # 如果只有配牌码/手牌没有步骤，提示用户
        if not steps_text or len(steps_text) < 5:
            if dealer_code:
                show_tip(self, "已生成配牌码并复制到剪贴板\n\n请在描述中补充复现步骤（如：点击准备、点击开局等）")
                return
            else:
                show_tip(self, "描述太短，请输入操作描述")
                return

        script = self.se.generate_from_text(steps_text, emulator_indices=em_indices)
        if not script:
            show_tip(self, "未在描述中找到匹配的模板名称\n\n提示：描述中需要包含模板名称（如「点击准备」「点击开局」）")
            return

        script.name = self.name_edit.text().strip() or script.name
        # 将粘贴的参考图从缓存提升到永久目录，并关联到脚本
        script.images = self._promote_images()
        # 将配牌码存入脚本描述（便于查看/复用）
        if dealer_code:
            script.description = f"[配牌码 {len(dealer_code.split(','))} 项]\n{dealer_code}\n\n[复现步骤]\n{steps_text}"
        self._generated_script = script
        self._populate_step_table(script)
        self._update_json_edit(script)
        self.save_btn.setEnabled(True)

    def _promote_images(self) -> list[str]:
        """将粘贴缓存中的图片提升到 scripts/_images/，返回永久相对路径列表。"""
        cached = self.input_edit.cached_images()
        if not cached:
            return []
        paths = self._pm.promote([p for p, _ in cached])
        return paths

    def _populate_step_table(self, script):
        connected = self._get_connected_emulators()

        self.step_table.setRowCount(len(script.steps))
        for i, step in enumerate(script.steps):
            idx_item = QTableWidgetItem(str(i + 1))
            idx_item.setTextAlignment(Qt.AlignCenter)
            self.step_table.setItem(i, 0, idx_item)

            note_item = QTableWidgetItem(step.note)
            note_item.setForeground(QColor(themes.color("table_note")))
            self.step_table.setItem(i, 1, note_item)

            # 模板列：select_emulator 显示"识别XX → 存变量YY"
            if step.action == "select_emulator":
                tpl_item = QTableWidgetItem(f"识别[{step.template_name}] → 存@{step.context_var}")
                tpl_item.setForeground(QColor(themes.color("table_tpl")))
                self.step_table.setItem(i, 2, tpl_item)
            elif step.action == "bind_role":
                roles = ", ".join(step.role_names or [])
                tpl_item = QTableWidgetItem(f"按区域绑定 [{step.template_name}] → {roles}")
                tpl_item.setForeground(QColor(themes.color("table_tpl")))
                self.step_table.setItem(i, 2, tpl_item)
            else:
                tpl_item = QTableWidgetItem(step.template_name or "-")
                tpl_item.setForeground(QColor(themes.color("table_note2")))
                self.step_table.setItem(i, 2, tpl_item)

            wait_edit = QLineEdit()
            wait_edit.setText(fmt_secs(step.wait_seconds))
            wait_edit.setPlaceholderText("秒")
            wait_edit.setFixedWidth(50)
            wait_edit.setValidator(QIntValidator(0, 60, wait_edit))
            wait_edit.textChanged.connect(lambda text, r=i: self._on_wait_text_changed(r, text))
            self.step_table.setCellWidget(i, 3, wait_edit)

            # 执行模拟器列：select_emulator 不需要选模拟器（扫描所有已连接）
            combo = QComboBox()
            combo.addItem("未指定", None)
            for em_idx, em_name in sorted(connected.items()):
                combo.addItem(f"[{em_idx}] {em_name}", em_idx)
            combo.setCurrentIndex(0)
            if step.action in ("select_emulator", "bind_role"):
                combo.addItem("自动识别(全部)", "@all")
                combo.setCurrentIndex(combo.count() - 1)
                combo.setEnabled(False)
            elif isinstance(step.emulator_index, str) and step.emulator_index.startswith("@"):
                combo.addItem(f"@{step.emulator_index[1:]}", step.emulator_index)
                combo.setCurrentIndex(combo.count() - 1)
            elif step.emulator_index is not None:
                for j in range(combo.count()):
                    if combo.itemData(j) == step.emulator_index:
                        combo.setCurrentIndex(j)
                        break

            combo.currentIndexChanged.connect(lambda _, r=i: self._on_emu_changed(r))
            self.step_table.setCellWidget(i, 4, combo)

    def _on_emu_changed(self, row):
        if not self._generated_script or row >= len(self._generated_script.steps):
            return
        step = self._generated_script.steps[row]
        if step.action == "select_emulator":
            return
        combo = self.step_table.cellWidget(row, 4)
        if combo:
            em_idx = combo.currentData()
            self._generated_script.steps[row].emulator_index = em_idx
            self._update_json_edit(self._generated_script)

    def _on_wait_text_changed(self, row, text):
        if not self._generated_script or row >= len(self._generated_script.steps):
            return
        try:
            value = int(text.strip()) if text.strip() else 0
        except ValueError:
            return
        if 0 <= value <= 60:
            self._generated_script.steps[row].wait_seconds = value
            self._update_json_edit(self._generated_script)

    def _update_json_edit(self, script):
        script_json = json.dumps(script.to_dict(), ensure_ascii=False, indent=2)
        self.script_edit.setPlainText(script_json)

    def _save(self):
        if not self._generated_script:
            return

        name = self.name_edit.text().strip()
        if not name:
            show_tip(self, "请输入脚本名称")
            return

        text = self.script_edit.toPlainText().strip()
        try:
            data = json.loads(text)
            script = Script.from_dict(data)
        except json.JSONDecodeError:
            lines = text.strip().split("\n")
            steps = []
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                if "->" in line or "-->" in line:
                    parts = line.replace("-->", "->").split("->")
                    for p in parts:
                        p = p.strip()
                        if p:
                            steps.append(ScriptStep("touch", template_name=p, wait_seconds=1, note=f"点击\"{p}\""))
                else:
                    steps.append(ScriptStep("touch", template_name=line, wait_seconds=1, note=f"点击\"{line}\""))
            script = Script(name, steps)

        script.name = name
        if self.rb_replay.isChecked():
            script.script_type = "replay"
        elif self.rb_general.isChecked():
            script.script_type = "general"
        else:
            script.script_type = "normal"
        # 保存操作描述（回放脚本编辑时若分析工具连不上，可复用已保存的描述）
        try:
            script.description = self.input_edit.toPlainText().strip()
        except Exception:
            pass
        # 确保粘贴的参考图已提升（新建时 _generate 已提升，编辑时可能新增）
        new_imgs = self._promote_images()
        if new_imgs:
            existing = list(script.images or [])
            for p in new_imgs:
                if p not in existing:
                    existing.append(p)
            script.images = existing

        if self.edit_script:
            old_name = self.edit_script.name
            path = self.se.update_script(old_name, script)
        else:
            path = self.se.save_script(script)

        if path:
            show_tip(self, "脚本已保存")
            self.script_saved.emit()
            self.accept()
        else:
            show_tip(self, "保存失败")
