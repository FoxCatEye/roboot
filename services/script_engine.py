import json
import os
import time
import logging
import re
from core.img_utils import imread

logger = logging.getLogger(__name__)


class ScriptStep:
    def __init__(self, action, template_name=None, x=None, y=None,
                 wait_seconds=1, note="", emulator_index=None,
                 context_var=None, role_names=None, click_count=1,
                 payload=None):
        self.action = action
        self.template_name = template_name
        self.x = x
        self.y = y
        self.wait_seconds = wait_seconds
        self.note = note
        self.emulator_index = emulator_index
        self.context_var = context_var
        self.role_names = role_names
        self.click_count = click_count
        self.payload = payload

    def to_dict(self):
        return {
            "action": self.action,
            "template_name": self.template_name,
            "x": self.x,
            "y": self.y,
            "wait_seconds": self.wait_seconds,
            "note": self.note,
            "emulator_index": self.emulator_index,
            "context_var": self.context_var,
            "role_names": self.role_names,
            "click_count": self.click_count,
            "payload": self.payload,
        }

    @staticmethod
    def from_dict(d):
        return ScriptStep(
            d.get("action"),
            d.get("template_name"),
            d.get("x"),
            d.get("y"),
            d.get("wait_seconds", 1),
            d.get("note", ""),
            d.get("emulator_index"),
            d.get("context_var"),
            d.get("role_names"),
            d.get("click_count", 1),
            d.get("payload"),
        )


class Script:
    def __init__(self, name, steps=None, description="", script_type="normal", images=None):
        self.name = name
        self.steps = steps or []
        self.description = description
        self.script_type = script_type  # "normal", "general", "replay"
        self.images = images or []  # 参考图相对路径列表，如 ["_images/xxx.png"]

    def to_dict(self):
        d = {
            "name": self.name,
            "description": self.description,
            "script_type": self.script_type,
            "steps": [s.to_dict() for s in self.steps],
        }
        if self.images:
            d["images"] = self.images
        return d

    @staticmethod
    def from_dict(d):
        return Script(
            d.get("name", ""),
            [ScriptStep.from_dict(s) for s in d.get("steps", [])],
            d.get("description", ""),
            d.get("script_type", "normal"),
            d.get("images", []),
        )


class ScriptEngine:
    def __init__(self, template_manager, script_dir):
        self.tm = template_manager
        self.script_dir = script_dir
        self._runtime_context = {}
        self._click_interval = 0.1
        self._retry_interval = 2.0
        self._guo_interval = 1.0
        self._confirm_enabled = True
        try:
            os.makedirs(script_dir, exist_ok=True)
        except PermissionError:
            pass

    @staticmethod
    def _normalize_role(r):
        """角色词 → 角色名："庄"→庄；"闲家"→闲1；"闲N"→闲N"""
        if r == "庄":
            return "庄"
        if r == "闲家":
            return "闲1"
        if r.startswith("闲"):
            m = re.search(r'闲\s*(\d+)', r)
            if m:
                return "闲" + m.group(1)
        return None

    def generate_from_text(self, text, emulator_indices=None):
        found = self.tm.search_in_text(text)
        if not found:
            return None

        template_names = list(found.keys())
        template_names.sort(key=lambda n: -len(n))

        segments = re.split(r'[，,。；;\n]+', text)
        segments = [s.strip() for s in segments if s.strip()]

        steps = []
        current_emulator = None
        # 角色识别："庄" / "闲1" / "闲2" / "闲家"(→闲1)
        role_used = []  # 记录用到的角色名（按出现顺序）
        seg_role = None  # 当前分段命中的角色名（None=未指定，用 current_emulator）

        def _normalize_role(r):
            # "庄" → "庄"；"闲家" → "闲1"；"闲2" → "闲2"
            if r == "庄":
                return "庄"
            if r == "闲家":
                return "闲1"
            if r.startswith("闲") and r[1:].isdigit():
                return r
            return None

        for seg in segments:
            em_match = re.search(r'(?:模拟器|玩家)\s*(\d+)', seg)
            if em_match:
                em_num = int(em_match.group(1))
                if emulator_indices and em_num >= 1 and em_num <= len(emulator_indices):
                    current_emulator = emulator_indices[em_num - 1]
                else:
                    current_emulator = em_num
                seg_role = None  # 显式指定模拟器时不用角色
            else:
                # 角色识别：闲家/闲N 优先于 庄（避免"闲\s*\d*"误吞"闲"）
                # 若本段未提角色词，则沿用上一个步骤的角色（seg_role 保持不变）
                role_match = re.search(r'闲家|闲\s*(\d+)|庄', seg)
                if role_match:
                    raw = role_match.group(0)
                    norm = self._normalize_role(raw)
                    if norm:
                        seg_role = norm
                        if norm not in role_used:
                            role_used.append(norm)
                    # 角色词无法归一化（如单独"闲"）时，保持上一段角色

            found_in_seg = []
            for tname in template_names:
                keyword_str = found[tname].get("keyword", tname)
                keywords = [k.strip() for k in keyword_str.split("、") if k.strip()]
                if not keywords:
                    keywords = [keyword_str]
                for kw in keywords:
                    # 角色词本身（庄/闲家/闲N）不作为要点击的模板
                    if kw in ("庄", "闲家") or (kw.startswith("闲") and kw[1:].isdigit()):
                        continue
                    idx = seg.find(kw)
                    while idx != -1:
                        found_in_seg.append((idx, tname, kw))
                        idx = seg.find(kw, idx + 1)
            found_in_seg.sort(key=lambda x: x[0])

            for pos, tname, kw in found_in_seg:
                wait = 1 if len(steps) > 0 else 0
                # 命中角色词的分段：用 @角色 动态引用模拟器；否则用显式模拟器
                if seg_role:
                    em_ref = "@" + seg_role
                else:
                    em_ref = current_emulator
                # 点击次数："打"→2次；"点击"→1次
                click_count = 2 if "打" in seg else 1
                steps.append(ScriptStep(
                    "touch", template_name=tname,
                    wait_seconds=wait, note=f"点击\"{kw}\"",
                    emulator_index=em_ref, click_count=click_count
                ))

            if not found_in_seg:
                if "等待" in seg or "wait" in seg.lower():
                    nums = re.findall(r'\d+', seg)
                    secs = int(nums[0]) if nums else 3
                    steps.append(ScriptStep("wait", wait_seconds=secs, note=seg, emulator_index=current_emulator))
                elif "截图" in seg:
                    steps.append(ScriptStep("screenshot", note=seg, emulator_index=current_emulator))
                elif "启动" in seg and ("app" in seg.lower() or "应用" in seg):
                    steps.append(ScriptStep("start_app", note=seg, emulator_index=current_emulator))

        # 若描述中出现角色词，在最前面插入 bind_role 步骤，按区域绑定这些角色
        if role_used:
            steps.insert(0, ScriptStep(
                "bind_role", template_name="庄", role_names=role_used,
                wait_seconds=0, note="识别庄家/闲家所在模拟器并绑定"))
            # 把角色引用的模拟器语义固定：bind_role 用"庄"模板按区域识别

        desc = text.strip()
        return Script("脚本_" + time.strftime("%Y%m%d_%H%M%S"), steps, desc)

    def generate_from_text_detailed(self, text):
        found = self.tm.search_in_text(text)
        if not found:
            return None

        tokens = re.split(r'[，,。；;->→\s]+', text)
        tokens = [t.strip() for t in tokens if t.strip()]

        steps = []
        for i, token in enumerate(tokens):
            matched = False
            for name, info in found.items():
                keyword_str = info.get("keyword", name)
                keywords = [k.strip() for k in keyword_str.split("、") if k.strip()]
                if not keywords:
                    keywords = [keyword_str]
                for kw in keywords:
                    if kw in token or token in kw:
                        wait = 1 if i > 0 else 0
                        steps.append(ScriptStep(
                            "touch", template_name=name,
                            wait_seconds=wait, note=f"点击\"{kw}\"",
                            emulator_index=None
                        ))
                        matched = True
                        break
                if matched:
                    break
            if not matched:
                if "等待" in token or "wait" in token.lower():
                    nums = re.findall(r'\d+', token)
                    secs = int(nums[0]) if nums else 3
                    steps.append(ScriptStep("wait", wait_seconds=secs, note=token))
                elif "截图" in token:
                    steps.append(ScriptStep("screenshot", note=token))
                elif "启动" in token:
                    steps.append(ScriptStep("start_app", note=token))

        desc = text.strip()
        return Script("脚本_" + time.strftime("%Y%m%d_%H%M%S"), steps, desc)

    def save_script(self, script):
        path = os.path.join(self.script_dir, script.name + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(script.to_dict(), f, ensure_ascii=False, indent=2)
        return path

    def update_script(self, old_name, script):
        old_path = os.path.join(self.script_dir, old_name + ".json")
        if os.path.exists(old_path) and old_name != script.name:
            try:
                os.remove(old_path)
            except Exception:
                pass
        return self.save_script(script)

    def load_script(self, path):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            return Script.from_dict(data)
        except (json.JSONDecodeError, FileNotFoundError):
            return None

    def list_scripts(self):
        result = []
        if not os.path.exists(self.script_dir):
            return result
        for fn in os.listdir(self.script_dir):
            if fn.endswith(".json"):
                s = self.load_script(os.path.join(self.script_dir, fn))
                if s:
                    result.append(s)
        result.sort(key=lambda x: x.name)
        return result

    def delete_script(self, name):
        path = os.path.join(self.script_dir, name + ".json")
        if not os.path.exists(path):
            return False
        # 先加载脚本获取图片引用，清理对应图片文件
        try:
            script = self.load_script(path)
            if script and script.images:
                base = os.path.dirname(self.script_dir)
                for rel in script.images:
                    img_path = os.path.join(base, rel)
                    if os.path.exists(img_path):
                        os.remove(img_path)
        except Exception:
            pass
        os.remove(path)
        return True

    def _resolve_template(self, template_name):
        """解析模板：优先按模板 name（文件名）精确匹配，找不到再按关键字匹配。
        返回 (info_dict, template_path, threshold) 或 (None, None, None)。
        用于 bind_role/select_emulator 等需要按"庄"等关键字定位模板的场景。"""
        if not template_name:
            return None, None, None
        # 1) 按 name 精确匹配
        info_list = self.tm.find_by_name(template_name)
        if info_list:
            info = info_list[0]
            return info, info.get("path"), info.get("threshold", 0.8)
        # 2) 按关键字匹配（如"庄" → zhuang 模板）
        found = self.tm.search_in_text(template_name)
        if found:
            # search_in_text 返回 {name: info}
            best_name = max(found.keys(), key=lambda n: len(n))
            info = found[best_name]
            return info, info.get("path"), info.get("threshold", 0.8)
        return None, None, None

    def _resolve_emulator_index(self, em_index, emulator_manager):
        """解析模拟器索引：
        - 若为 "@变量名"：从运行时上下文取该变量的值（动态选模拟器）
        - 否则：先直接匹配，再按已连接顺序映射（1=第一个，2=第二个）"""
        if isinstance(em_index, str) and em_index.startswith("@"):
            var_name = em_index[1:]
            val = self._runtime_context.get(var_name)
            if val is None:
                return None
            em_index = val
            inst = emulator_manager.instances.get(em_index)
            if inst and inst.connected:
                return em_index
            return None

        inst = emulator_manager.instances.get(em_index)
        if inst and inst.connected:
            return em_index

        connected = sorted(
            [i.index for i in emulator_manager.instances.values() if i.connected]
        )
        if em_index is not None and 1 <= em_index <= len(connected):
            return connected[em_index - 1]

        return None

    def _tick(self, name):
        """记录当前步骤一个阶段的耗时（毫秒），追加到 self._timings。"""
        import time as _t
        now = _t.perf_counter()
        if not hasattr(self, "_t_last"):
            self._t_last = now
        self._timings.append((name, int((now - self._t_last) * 1000)))
        self._t_last = now

    def execute_step(self, step, emulator_manager, screenshot_service, cv_matcher):
        import time as _t
        self._t_last = _t.perf_counter()
        self._timings = []
        em_index = step.emulator_index

        if step.action == "wait":
            self._tick("wait_sleep")
            time.sleep(step.wait_seconds)
            return True, f"等待{step.wait_seconds}秒"

        # 摸牌识别：在"摸牌"区域(ROI)内找牌张模板。
        # 直接在 ROI 内匹配（避免误匹配到手牌区/出牌区的同张牌）；
        # 找不到则自动点"过"，最多 max_draw_retries 次。
        if step.action == "draw_card":
            if not step.template_name:
                return False, "draw_card 步骤缺少 template_name（牌张名）"
            t_info, t_path, t_th = self._resolve_template(step.template_name)
            if not t_info or not t_path:
                return False, f"模板\"{step.template_name}\"未找到"
            # 读摸牌区域配置
            try:
                from config.app_config import get as _cfg_get
                regions = _cfg_get("ui.role_regions") or {}
                draw_roi = regions.get("摸牌")
            except Exception:
                draw_roi = None
            # 解析目标模拟器
            target = self._resolve_emulator_index(em_index, emulator_manager) if em_index is not None else None
            if target is None:
                return False, "draw_card 步骤未指定或无效模拟器"
            inst = emulator_manager.instances.get(target)
            if not inst or not inst.connected:
                return False, f"模拟器[{target}]未连接"
            display_id = None
            try:
                display_id = emulator_manager.refresh_display_id(target)
            except Exception:
                pass

            max_draw_retries = 3
            for attempt in range(1, max_draw_retries + 1):
                shot = screenshot_service.take_screenshot(inst.serial, display_id, emulator_index=target)
                self._tick("截图")
                if not shot:
                    return False, "截图失败"
                # 有摸牌区域：只在区域内匹配；无区域：全图匹配
                match = cv_matcher.find_best(shot, t_path, threshold=t_th, roi=draw_roi)
                self._tick("匹配")
                if match:
                    if step.wait_seconds > 0:
                        time.sleep(step.wait_seconds)
                    self._tick("确认/等待")
                    return True, f"[{target}]摸牌\"{step.template_name}\" at ({match.get('x')},{match.get('y')}) conf={match['conf']:.3f}"
                # 未找到 → 尝试点"过"，然后重新找
                if attempt < max_draw_retries:
                    clicked, guo_msg = self._try_click_guo(step, emulator_manager, screenshot_service, cv_matcher)
                    self._tick("点过")
                    if not clicked:
                        # 没有"过"按钮，等待后继续
                        time.sleep(self._guo_interval)
                    else:
                        time.sleep(self._guo_interval)  # 等待"过"生效
                else:
                    return False, f"摸牌\"{step.template_name}\"在{max_draw_retries}次内未识别到（已尝试点\"过\"）"

        # 调配牌：调用 http://{host}:8080/dealer 按回放牌库配置房间。
        # 房间号取 payload.room_id；若以 "@" 开头则从运行时上下文读取（如 "@room_id"）。
        if step.action == "deal_cards":
            from services.dealer_client import deal_cards as _deal
            payload = step.payload or {}
            room_id = payload.get("room_id")
            if isinstance(room_id, str) and room_id.startswith("@"):
                room_id = self._runtime_context.get(room_id[1:])
            if room_id is None and step.template_name:
                v = str(step.template_name)
                if v.startswith("@"):
                    v = self._runtime_context.get(v[1:], v)
                if str(v).isdigit():
                    room_id = int(v)
            cards = payload.get("cards", "")
            host = payload.get("host", "") or "192.168.31.227"
            if room_id is None:
                return False, "deal_cards 步骤缺少房间号（payload.room_id 或 @变量）"
            if not cards:
                return False, "deal_cards 步骤缺少牌库（payload.cards）"
            ok, msg = _deal(room_id, cards, host=host)
            if not ok:
                return False, msg
            if step.wait_seconds > 0:
                time.sleep(step.wait_seconds)
            return True, f"配牌 room={room_id}: {msg}"

        # 获取房间号（剪贴板方案）：
        #   1) 若步骤指定 copy_template（如"复制房间号"按钮），先对目标模拟器截图匹配并点击该按钮
        #   2) MuMu 模拟器与 Windows 共享剪贴板 → 读取 Windows 剪贴板文本
        #   3) 从文本中提取连续数字作为房间号，存入 context_var
        if step.action == "get_room_id":
            if not step.context_var:
                return False, "get_room_id 步骤缺少 context_var"
            target = self._resolve_emulator_index(step.emulator_index, emulator_manager) if step.emulator_index is not None else None

            # 1) 若配置了"复制房间号"按钮模板，先点击它
            payload = getattr(step, "payload", None) or {}
            copy_tpl_name = payload.get("copy_template") if isinstance(payload, dict) else None
            if not copy_tpl_name and step.template_name:
                copy_tpl_name = step.template_name
            if copy_tpl_name and target is not None:
                inst = emulator_manager.instances.get(target)
                if inst and inst.connected:
                    display_id = None
                    try:
                        display_id = emulator_manager.refresh_display_id(target)
                    except Exception:
                        pass
                    shot = screenshot_service.take_screenshot(inst.serial, display_id, emulator_index=target)
                    if not shot:
                        return False, f"模拟器[{target}]截图失败（无法点击\"复制房间号\"按钮）"
                    t_info, t_path, t_th = self._resolve_template(copy_tpl_name)
                    if not t_info or not t_path:
                        return False, f"模板\"{copy_tpl_name}\"未找到（无法点击\"复制房间号\"按钮）"
                    m = cv_matcher.find_best(shot, t_path, threshold=t_th)
                    if not m:
                        return False, f"截图内未找到\"复制房间号\"按钮（模板: {copy_tpl_name}），" \
                                      f"剪贴板不会更新，无法获取新房间号"
                    use_sendevent = False
                    td = emulator_manager.get_touch_device(target)
                    if td and display_id and display_id != 0:
                        use_sendevent = True
                    emulator_manager.click(target, m["x"], m["y"], display_id, use_sendevent)
                    time.sleep(0.8)  # 等复制生效

            # 2) 读取 Windows 剪贴板（带重试 + 序列号校验）
            import re as _re
            text = ""
            try:
                import win32clipboard
                # 记录读取前的序列号，用于检测"读的过程中被其他程序覆盖"
                seq_before = win32clipboard.GetClipboardSequenceNumber()

                # 循环重试打开剪贴板：OpenClipboard 被别的进程占用时会抛 WinError，
                # 最多重试 10 次，每次间隔 50ms（总预算 500ms）
                opened = False
                for _attempt in range(10):
                    try:
                        win32clipboard.OpenClipboard()
                        opened = True
                        break
                    except Exception:
                        time.sleep(0.05)
                if not opened:
                    return False, "读取剪贴板失败: 剪贴板被其他程序占用"

                try:
                    if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                        text = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) or ""
                    elif win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_TEXT):
                        text = win32clipboard.GetClipboardData(win32clipboard.CF_TEXT) or ""
                finally:
                    win32clipboard.CloseClipboard()

                # 校验序列号：若读取期间被覆盖，序列号会变，直接拒绝（防写错号到 deal_cards）
                seq_after = win32clipboard.GetClipboardSequenceNumber()
                if seq_after != seq_before:
                    return False, "剪贴板在读取期间被其他程序覆盖，请重试"
            except Exception as e:
                return False, f"读取剪贴板失败: {e}"

            text = str(text).strip()
            if not text:
                return False, "剪贴板为空（确认已点击复制房间号）"
            # 3) 提取连续数字（房间号通常 4-8 位纯数字）
            nums = _re.findall(r'\d{4,8}', text)
            if not nums:
                return False, f"剪贴板中未找到房间号: {text[:50]!r}"
            # 优先 5-6 位；否则取尾部数字（房间号一般在文本末尾）
            room_id_val = None
            for n in nums:
                if 5 <= len(n) <= 6:
                    room_id_val = int(n)
                    break
            if room_id_val is None:
                room_id_val = int(nums[-1])
            self._runtime_context[step.context_var] = room_id_val
            if step.wait_seconds > 0:
                time.sleep(step.wait_seconds)
            # 附带剪贴板原文（截断），便于排查取到错误房间号的情况
            return True, f"获取房间号: {room_id_val} → 变量 {step.context_var}（剪贴板: {text[:40]!r}）"

        # 动态选择模拟器：扫描所有已连接模拟器，识别目标模板出现在哪台，
        # 把命中的模拟器索引存入上下文变量（context_var）。
        # 用于"庄家随机"等场景：先识别谁匹配某特征，再决定后续步骤操作哪台。
        if step.action == "select_emulator":
            if not step.template_name:
                return False, "select_emulator 步骤缺少 template_name"
            if not step.context_var:
                return False, "select_emulator 步骤缺少 context_var"
            template_info, template_path, template_threshold = self._resolve_template(step.template_name)
            if not template_info or not template_path:
                return False, f"模板\"{step.template_name}\"未找到"

            connected = sorted(
                [i.index for i in emulator_manager.instances.values() if i.connected]
            )
            found_idx = None
            found_msg = None
            for idx in connected:
                inst = emulator_manager.instances.get(idx)
                if not inst or not inst.connected:
                    continue
                try:
                    display_id = emulator_manager.refresh_display_id(idx)
                except Exception:
                    display_id = None
                shot_path = screenshot_service.take_screenshot(
                    inst.serial, display_id, emulator_index=idx)
                if not shot_path:
                    found_msg = f"模拟器[{idx}]截图失败"
                    continue
                match = cv_matcher.find_best(
                    shot_path, template_path, threshold=template_threshold)
                if match:
                    found_idx = idx
                    found_msg = f"识别到\"{step.template_name}\"在模拟器[{idx}] conf={match['conf']:.3f}"
                    break
                else:
                    found_msg = f"模拟器[{idx}]未匹配到\"{step.template_name}\""
            if found_idx is None:
                return False, f"所有模拟器均未识别到\"{step.template_name}\" ({found_msg})"
            self._runtime_context[step.context_var] = found_idx
            if step.wait_seconds > 0:
                time.sleep(step.wait_seconds)
            return True, f"{found_msg} → 已存入变量 {step.context_var}={found_idx}"

        # 区域角色绑定：扫描所有已连接模拟器，识别目标模板（如"庄"字），
        # 根据匹配位置落在哪个角色区域（ui.role_regions），把模拟器绑定到对应角色变量。
        # 用于"庄家随机"场景：庄家模拟器的"庄"字在自己区域（固定位置），
        # 闲家模拟器的"庄"字在其他区域——按位置区分谁能'庄'/'闲N'。
        if step.action == "bind_role":
            if not step.template_name:
                return False, "bind_role 步骤缺少 template_name"
            if not step.role_names:
                return False, "bind_role 步骤缺少 role_names"
            try:
                from config.app_config import get as _cfg_get
                role_regions = _cfg_get("ui.role_regions") or {}
            except Exception:
                role_regions = {}
            if not role_regions:
                return False, "未配置识别区域（ui.role_regions），请先在界面设置"
            for rn in step.role_names:
                if rn not in role_regions:
                    return False, f"角色\"{rn}\"未配置识别区域"

            template_info, template_path, template_threshold = self._resolve_template(step.template_name)
            if not template_info or not template_path:
                return False, f"模板\"{step.template_name}\"未找到"

            connected = sorted(
                [i.index for i in emulator_manager.instances.values() if i.connected]
            )

            def _in_region(px, py, region):
                x1, y1, x2, y2 = region
                return x1 <= px <= x2 and y1 <= py <= y2

            bound = {}  # role -> emulator_index
            messages = []
            for idx in connected:
                inst = emulator_manager.instances.get(idx)
                if not inst or not inst.connected:
                    continue
                try:
                    display_id = emulator_manager.refresh_display_id(idx)
                except Exception:
                    display_id = None
                shot_path = screenshot_service.take_screenshot(
                    inst.serial, display_id, emulator_index=idx)
                if not shot_path:
                    messages.append(f"模拟器[{idx}]截图失败")
                    continue
                match = cv_matcher.find_best(
                    shot_path, template_path, threshold=template_threshold)
                if not match:
                    messages.append(f"模拟器[{idx}]未匹配到\"{step.template_name}\"")
                    continue
                px = match.get("orig_x", match.get("x", 0))
                py = match.get("orig_y", match.get("y", 0))
                hit_role = None
                for rn in step.role_names:
                    if _in_region(px, py, role_regions[rn]):
                        hit_role = rn
                        break
                if hit_role:
                    bound[hit_role] = idx
                    messages.append(
                        f"模拟器[{idx}]的\"{step.template_name}\"落在[{hit_role}]区域"
                        f" ({px},{py}) conf={match['conf']:.3f}")
                else:
                    messages.append(
                        f"模拟器[{idx}]的\"{step.template_name}\"位置({px},{py})不属任何角色区域")

            missing = [rn for rn in step.role_names if rn not in bound]
            if missing:
                return False, f"角色 {missing} 未绑定到任何模拟器（{'; '.join(messages)}）"
            for rn, idx in bound.items():
                self._runtime_context[rn] = idx
            if step.wait_seconds > 0:
                time.sleep(step.wait_seconds)
            return True, "角色绑定成功: " + ", ".join(f"{rn}={bound[rn]}" for rn in step.role_names)

        if em_index is None:
            return False, f"步骤\"{step.note}\"未指定模拟器"

        resolved = self._resolve_emulator_index(em_index, emulator_manager)
        if resolved is None:
            return False, f"模拟器[{em_index}]未连接"

        em_index = resolved
        inst = emulator_manager.instances.get(em_index)
        if not inst or not inst.connected:
            return False, f"模拟器[{em_index}]未连接"

        display_id = emulator_manager.refresh_display_id(em_index)

        if step.action == "touch":
            template_info = self.tm.find_by_name(step.template_name)
            if not template_info:
                return False, f"模板\"{step.template_name}\"未找到"
            template_path = template_info[0]["path"]
            template_threshold = template_info[0].get("threshold", 0.8)

            shot_path = screenshot_service.take_screenshot(inst.serial, display_id, emulator_index=em_index)
            self._tick("截图")
            if not shot_path:
                return False, "截图失败"

            # 若步骤标记了"出牌"区域（payload.region == "出牌"）且用户配置了"出牌"识别区域，
            # 先在区域内匹配（更快更准），区域内找不到再全图找（兼容未框选/界面变化）。
            region_name = None
            try:
                pld = step.payload or {}
                region_name = pld.get("region") if isinstance(pld, dict) else None
            except Exception:
                region_name = None
            out_roi = None
            if region_name == "出牌":
                try:
                    from config.app_config import get as _cfg_get2
                    regions = _cfg_get2("ui.role_regions") or {}
                    out_roi = regions.get("出牌")
                except Exception:
                    out_roi = None

            match = None
            if out_roi:
                match = cv_matcher.find_best(shot_path, template_path,
                                             threshold=template_threshold, roi=out_roi)
            if not match:
                match = cv_matcher.find_best(shot_path, template_path, threshold=template_threshold)
            self._tick("匹配")
            if not match:
                return False, f"模板\"{step.template_name}\"未匹配到"

            use_sendevent = False
            touch_dev = emulator_manager.get_touch_device(em_index)
            if touch_dev and display_id and display_id != 0:
                use_sendevent = True
            self._tick("取触摸设备")

            click_count = getattr(step, "click_count", 1) or 1
            for _ in range(max(1, click_count)):
                emulator_manager.click(
                    em_index, match["x"], match["y"],
                    display_id, use_sendevent
                )
                if click_count > 1:
                    time.sleep(self._click_interval)  # 多次点击间留小间隔（可配置）
            self._tick("点击")

            if step.wait_seconds > 0 and self._confirm_enabled:
                # 方案A：条件确认——点击后轮询截图，模板在原位置附近消失即提前继续，
                # 不必睡满 wait_seconds；未确认则最多等满 wait_seconds。
                confirmed = False
                poll_step = max(0.05, min(0.2, step.wait_seconds / 5.0))
                deadline = time.time() + step.wait_seconds
                # ROI 需能装下模板（点击点是模板中心，四周留模板一半+余量）
                _timg = imread(template_path)
                _th = _timg.shape[0] if _timg is not None else 128
                _tw = _timg.shape[1] if _timg is not None else 182
                _pad = max(_th, _tw) // 2 + 40
                near_roi = [
                    max(0, match["x"] - _pad), max(0, match["y"] - _pad),
                    match["x"] + _pad, match["y"] + _pad,
                ]
                while time.time() < deadline:
                    time.sleep(poll_step)
                    try:
                        shot2 = screenshot_service.take_screenshot(
                            inst.serial, display_id, emulator_index=em_index)
                        if not shot2:
                            break
                        m2 = cv_matcher.find_best(shot2, template_path,
                                                  threshold=template_threshold, roi=near_roi)
                        if not m2:
                            confirmed = True
                            break
                    except Exception:
                        break
                if not confirmed:
                    time.sleep(max(0.0, deadline - time.time()))
            elif step.wait_seconds > 0:
                time.sleep(step.wait_seconds)
            self._tick("确认/等待")
            times = f" x{click_count}" if click_count > 1 else ""
            return True, f"[{em_index}]点击\"{step.template_name}\" at ({match['x']},{match['y']}) conf={match['conf']:.3f}{times}"

        elif step.action == "start_app":
            emulator_manager.start_app(em_index)
            time.sleep(15)
            return True, f"[{em_index}]启动APP"

        elif step.action == "screenshot":
            shot_path = screenshot_service.take_screenshot(inst.serial, display_id, emulator_index=em_index)
            return True, f"[{em_index}]截图: {shot_path}"

        return False, f"未知操作: {step.action}"

    def _try_click_guo(self, step, emulator_manager, screenshot_service, cv_matcher):
        """在步骤连续失败后，尝试在目标模拟器上找并点击"过"按钮。

        返回 (clicked: bool, msg: str)。点击"过"成功返回 True。
        适用于 touch（出牌）与 draw_card（摸牌）等失败回退场景。
        """
        # 解析目标模拟器（emulator_index 可能是 @变量 或 数字）
        target = None
        if step.emulator_index is not None:
            target = self._resolve_emulator_index(step.emulator_index, emulator_manager)
        if target is None:
            return False, "无目标模拟器"
        inst = emulator_manager.instances.get(target)
        if not inst or not inst.connected:
            return False, f"模拟器[{target}]未连接"

        # 找"过"模板（guo）
        info = self.tm.find_by_name("guo")
        if not info:
            return False, "未配置\"过\"模板(guo)"
        tpath = info[0]["path"]
        tth = info[0].get("threshold", 0.8)

        display_id = None
        try:
            display_id = emulator_manager.refresh_display_id(target)
        except Exception:
            pass
        shot = screenshot_service.take_screenshot(inst.serial, display_id, emulator_index=target)
        if not shot:
            return False, "截图失败"
        m = cv_matcher.find_best(shot, tpath, threshold=tth)
        if not m:
            return False, "未找到\"过\"按钮"
        use_sendevent = False
        td = emulator_manager.get_touch_device(target)
        if td and display_id and display_id != 0:
            use_sendevent = True
        emulator_manager.click(target, m["x"], m["y"], display_id, use_sendevent)
        time.sleep(self._guo_interval)
        return True, f"点击\"过\"按钮（模拟器[{target}]）"

    def execute_script(self, script, emulator_manager, screenshot_service, cv_matcher,
                       callback=None, max_retries=None, should_stop=None):
        """执行脚本。

        should_stop: 可选的可调用对象，返回 True 表示应停止执行（如用户点"停止"）。
        停止后已执行步骤保留，未执行部分不再继续，返回已执行的结果。
        """
        results = []
        self._runtime_context = {}  # 每次脚本执行开始时重置运行时上下文
        # 从 app_config 读取通用设置（出牌重试次数、等待间隔）
        try:
            from config.app_config import get as _cfg_get
            if max_retries is None:
                mr = _cfg_get("ui.touch_retry_count")
                max_retries = int(mr) if mr else 3
            self._click_interval = float(_cfg_get("ui.click_interval") or 0.1)
            self._retry_interval = float(_cfg_get("ui.retry_interval") or 2.0)
            self._guo_interval = float(_cfg_get("ui.guo_interval") or 1.0)
            self._confirm_enabled = bool(_cfg_get("ui.confirm_after_click"))
        except Exception:
            if max_retries is None:
                max_retries = 3
            self._click_interval = 0.1
            self._retry_interval = 2.0
            self._guo_interval = 1.0
            self._confirm_enabled = True
        stopped = False
        for i, step in enumerate(script.steps):
            # 每步开始前检查停止标志
            if should_stop is not None:
                try:
                    if should_stop():
                        stopped = True
                except Exception:
                    pass
            if stopped:
                if callback:
                    callback(i, len(script.steps), "已手动停止，中断执行")
                results.append({"ok": False, "msg": "已手动停止", "step": step.to_dict()})
                break
            if callback:
                em_label = f"[{step.emulator_index}]" if step.emulator_index is not None else "[未指定]"
                callback(i, len(script.steps), f"{em_label} {step.note}")
            ok, msg = False, ""
            for attempt in range(1, max_retries + 1):
                ok, msg = self.execute_step(step, emulator_manager, screenshot_service, cv_matcher)
                if ok:
                    break
                if attempt < max_retries:
                    if callback:
                        callback(i, len(script.steps), f"第{attempt}次失败: {msg}，重试中({attempt+1}/{max_retries})...")
                    time.sleep(self._retry_interval)
            # 输出本步骤耗时明细（毫秒）
            if callback and getattr(self, "_timings", None):
                parts = " → ".join(f"{name}:{ms}ms" for name, ms in self._timings)
                callback(i, len(script.steps), f"⏱ {parts}")
            # 连续 max_retries 次失败：若是 touch（出牌）步骤，尝试点击"过"按钮，
            # 点"过"后重新执行当前步骤（最多重试 guo_max_retries 轮）
            if not ok and step.action == "touch":
                guo_max_retries = 3
                for _g in range(guo_max_retries):
                    clicked, guo_msg = self._try_click_guo(step, emulator_manager, screenshot_service, cv_matcher)
                    if not clicked:
                        break
                    if callback:
                        callback(i, len(script.steps), guo_msg)
                    time.sleep(self._guo_interval)  # 等待"过"生效
                    ok, msg = self.execute_step(step, emulator_manager, screenshot_service, cv_matcher)
                    if ok:
                        if callback:
                            callback(i, len(script.steps), f"点击\"过\"后重新出牌成功: {msg}")
                        break
            results.append({"ok": ok, "msg": msg, "step": step.to_dict()})
            if not ok:
                if callback:
                    callback(i, len(script.steps), f"重试{max_retries}次仍失败: {msg}，暂停执行")
                break
        return results


class Task:
    def __init__(self, name, script_names=None):
        self.name = name
        self.script_names = script_names or []

    def to_dict(self):
        return {"name": self.name, "scripts": self.script_names}

    @staticmethod
    def from_dict(d):
        return Task(d.get("name", ""), d.get("scripts", []))


class TaskEngine:
    def __init__(self, task_dir):
        self.task_dir = task_dir
        try:
            os.makedirs(task_dir, exist_ok=True)
        except PermissionError:
            pass

    def save_task(self, task):
        path = os.path.join(self.task_dir, task.name + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(task.to_dict(), f, ensure_ascii=False, indent=2)
        return path

    def update_task(self, old_name, task):
        old_path = os.path.join(self.task_dir, old_name + ".json")
        if os.path.exists(old_path) and old_name != task.name:
            try:
                os.remove(old_path)
            except Exception:
                pass
        return self.save_task(task)

    def load_task(self, path):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            return Task.from_dict(data)
        except (json.JSONDecodeError, FileNotFoundError):
            return None

    def list_tasks(self):
        result = []
        if not os.path.exists(self.task_dir):
            return result
        for fn in os.listdir(self.task_dir):
            if fn.endswith(".json"):
                t = self.load_task(os.path.join(self.task_dir, fn))
                if t:
                    result.append(t)
        result.sort(key=lambda x: x.name)
        return result

    def delete_task(self, name):
        path = os.path.join(self.task_dir, name + ".json")
        if os.path.exists(path):
            os.remove(path)
            return True
        return False
