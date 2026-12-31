import subprocess
import sys
import time
import json
import re
import logging
from typing import Optional, Tuple
from core.adb_wrapper import ADBWrapper

logger = logging.getLogger(__name__)

# **隐藏 Windows 下 adb 调用的黑色控制台窗口**（用户 11-16）：
# `core/adb_wrapper.py` 里早就这么做了，但本文件直接调 subprocess.run 的
# 6 处都没加 → robot 区点一次「连接」会弹出 7 个黑窗（3 台设备实测），
# 数量多于设备数，正是这些 forward 子进程造成的。
if sys.platform == "win32":
    _NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
else:
    _NO_WINDOW = 0


class EmulatorInstance:
    """一个可被机器人绑定的设备（模拟器或真机）。

    **设备类型**（2026-11-03 新增真机支持）：
        device_type = "emulator"  模拟器，serial 形如 127.0.0.1:16736
        device_type = "phone"     真机，serial 形如 WDHVB20901007856（USB 直连）

    **索引约定**：
        模拟器索引用 MuMu 的 index（0,1,2...）
        真机索引用 **负数**（-1, -2 ...），避免与模拟器索引冲突，
        且序列化到 robot_list.json 时也不会与模拟器撞号。
    """

    def __init__(self, index, name, adb_port, pid, state,
                 serial=None, device_type="emulator"):
        self.index = index
        self.name = name
        self.adb_port = adb_port
        self.pid = pid
        self.state = state
        self.device_type = device_type
        # 模拟器：serial 由 adb_port 拼出；真机：serial 直接给（USB serial）
        if device_type == "phone":
            self.serial = serial
        else:
            self.serial = f"127.0.0.1:{adb_port}" if adb_port else None
        self.connected = False
        self.display_id = None
        self.touch_device = None
        self.touch_x_max = 0
        self.touch_y_max = 0
        # 真机专属：挖孔/导航栏导致的**应用区偏移**（像素，左上角）
        # 真机折叠屏左边可能有 78px 的挖孔区，应用实际渲染区更窄。
        self.app_inset_left = 0
        self.app_inset_top = 0
        # Poco 控件树连接状态（识别方式 = Poco 模式时使用）。
        # 由 EmulatorManager.poco_connect/poco_disconnect 维护；
        # 切换识别方式时必须断开，Poco 连接需手动重建。
        self.poco_connected = False
        self.poco_game = None
        # 该设备占用的**本机** Poco 端口（多设备必须各不相同，见 poco_connect）
        self.poco_port = None

    @property
    def is_phone(self) -> bool:
        return self.device_type == "phone"

    def to_dict(self):
        return {
            "index": self.index,
            "name": self.name,
            "adb_port": self.adb_port,
            "pid": self.pid,
            "state": self.state,
            "serial": self.serial,
            "connected": self.connected,
            "display_id": self.display_id,
            "device_type": self.device_type,
        }


class EmulatorManager:
    # Poco 本机端口池：每台设备一个独占端口（设备内端口固定 5001）
    POCO_PORT_BASE = 5001
    POCO_PORT_SPAN = 50
    # `adb forward` 增删是全局状态，批量连接并发调用必须串行
    import threading as _threading_mod
    _poco_fw_lock = _threading_mod.Lock()
    # **forward 列表缓存**（用户 11-13 优化）：
    #   批量连接时一次 `adb forward --list` 的结果，供同批设备复用，
    #   避免每台设备各自 list（实测 3 台要 6 次 list）。
    #   结构: {"ts": float, "text": str}
    _poco_fw_cache = {}
    _POCO_FW_CACHE_TTL = 2.0      # 秒；同批连接窗口内复用
    # **批次号**（用户 11-16 B 优化）：同一次批量连接共用一个批次号，
    # 批次内 `forward --list` 只真实执行一次。
    _poco_fw_batch = 0

    def __init__(self, adb_wrapper, manager_path, screenshot_service=None):
        self.adb = adb_wrapper
        self.manager_path = manager_path
        self.instances = {}
        # 截图服务引用（供 Poco 连接时读取屏幕尺寸用，可选）
        self.screenshot_service = screenshot_service
        self._display_cache = {}  # index -> (display_id, timestamp)
        self._size_cache = {}  # index -> (w, h)  设备物理分辨率
        # 真机索引的稳定映射：serial -> index（负数）。
        # 同一台真机永远拿同一个索引，机器人绑定才不会漂移。
        self._phone_index_map = {}
        # 未授权/离线真机：serial → adb 状态（供 UI 提示）
        self._unauthorized_phones = {}
        # Poco 本机端口分配表：serial -> port（多设备同时连接不互相覆盖）
        self._poco_port_map = {}

    def refresh(self):
        """刷新设备列表。

        **模拟器与真机分开处理**（2026-11-03 修复）：
            原来整个函数体在一个 try 里，MuMuManager 查询失败
            （MuMu 未启动 / 路径不对 / JSON 解析异常）就会走 except，
            `self.instances` 不更新 → **真机也一起消失** →
            UI 设备列表为空 → 点「连接」没反应（实测复现）。
            现在两个来源各自独立 try，互不影响。
        """
        instances = {}
        try:
            # 参数用列表形式、不经 shell（用户 12-18 实测）：管理器路径含空格，
            # 拼成带引号的字符串交给 shell 会偶发失败或输出为空，导致
            # "Expecting value" 解析错误 → 实例列表为空 → 模拟器区不显示设备。
            cmd = [self.manager_path, "info", "-v", "all"]
            r = subprocess.run(cmd, capture_output=True, timeout=15,
                               creationflags=_NO_WINDOW)
            output = r.stdout.decode("utf-8", errors="replace")
            if not output.strip():
                r = subprocess.run(cmd, capture_output=True, timeout=20,
                                   creationflags=_NO_WINDOW)
                output = r.stdout.decode("utf-8", errors="replace")

            import json
            data = json.loads(output)
            for idx_str, info in data.items():
                try:
                    idx = int(idx_str)
                except ValueError:
                    continue

                state = info.get("player_state", "")
                if not state and info.get("is_process_started"):
                    state = "start_finished" if info.get("is_android_started") else "starting"

                inst = EmulatorInstance(
                    idx,
                    info.get("name", ""),
                    info.get("adb_port"),
                    info.get("pid"),
                    state,
                )
                if idx in self.instances and self.instances[idx].connected:
                    inst.connected = True
                    inst.display_id = self.instances[idx].display_id
                    inst.touch_device = self.instances[idx].touch_device
                    inst.touch_x_max = self.instances[idx].touch_x_max
                    inst.touch_y_max = self.instances[idx].touch_y_max
                instances[idx] = inst
        except Exception as e:
            logger.error(f"Failed to refresh emulator instances: {e}")

        # **adb 实例扫描**（用户 12-31）：不依赖 MuMu。
        #   打包版换电脑后 mumu.* 路径不存在（或对方用的根本不是 MuMu）→
        #   MuMuManager 调不起来 → 刷新 0 个实例。
        #   这里直接把 adb devices 里处于 device 状态的模拟器收进来：
        #     127.0.0.1:端口 / localhost:端口 / emulator-XXXX
        try:
            self._merge_adb_emulators(instances)
        except Exception as e:
            logger.warning("adb 扫描模拟器失败：%s", e)

        # 真机独立合并：模拟器查询失败也要能发现真机
        try:
            self._merge_phones(instances)
        except Exception as e:
            logger.warning("合并真机失败：%s", e)

        self._unauthorized_phones = {}
        self.instances = instances
        return list(self.instances.values())

    def _merge_adb_emulators(self, instances):
        """用 `adb devices` 扫出运行中的模拟器（不依赖 MuMu，换模拟器也能用）。

        用户 12-31：打包版到其他电脑，config 里的 mumu.* 是开发机路径
        （或者对方用的根本不是 MuMu）→ MuMuManager 调不起来 → 刷新 0 个实例。
        这里直接把 adb 里处于 device 状态的模拟器 serial 收进来：
          · 127.0.0.1:端口 / localhost:端口  → adb_port = 端口
          · emulator-XXXX                     → adb_port = None（adb 已直连）
        索引：
          · MuMu 12 的端口 = 16384 + 32*i → 反推出 i（与 MuMuManager 的 index 一致）
          · 其他模拟器用端口号当索引（唯一、稳定）
          · emulator-XXXX 用 XXXX
        已被 MuMuManager 收录的 serial 不重复添加。
        """
        try:
            devs = self.adb.devices(detailed=True)
        except Exception as e:
            logger.debug("adb devices 失败：%s", e)
            return
        known = set()
        for _inst in instances.values():
            _ser = getattr(_inst, "serial", None)
            if _ser:
                known.add(_ser)
        for d in devs or []:
            serial = str(d.get("serial", "") or "")
            state = str(d.get("state", "") or "")
            if not serial or state != "device":
                continue
            is_tcp = serial.startswith("127.0.0.1:") or serial.startswith("localhost:")
            is_emu = serial.startswith("emulator-")
            if not (is_tcp or is_emu):
                continue
            if serial in known:
                continue
            port = None
            idx = None
            if is_tcp:
                try:
                    port = int(serial.split(":")[-1])
                except Exception:
                    port = None
                if port and 16384 <= port < 16384 + 32 * 64 and (port - 16384) % 32 == 0:
                    idx = (port - 16384) // 32          # MuMu 12：16384 + 32*i
                elif port:
                    idx = port                          # 其他模拟器：端口当索引
            else:
                try:
                    idx = int(serial.split("-")[-1])
                except Exception:
                    idx = None
            if idx is None or idx in instances:
                continue
            inst = EmulatorInstance(idx, "模拟器(%s)" % serial, port, None,
                                    "start_finished")
            inst.serial = serial
            instances[idx] = inst
            logger.info("[adb扫描] 发现运行中的模拟器：%s（index=%s）",
                        serial, idx)

    def _merge_phones(self, instances):
        """把 USB 直连的真机并入 instances（索引为负数）。

        真机与模拟器的区别：
            模拟器 serial = 127.0.0.1:xxxxx，需要 `adb connect`
            真机   serial = USB serial，直接可用

        **索引必须稳定**：同一台真机永远拿同一个 index，
        否则机器人绑定的 emulator_indexes 会指向另一台设备。
        用 self._phone_index_map（serial -> index）保证。
        """
        try:
            # **含未授权/离线设备**（用户 11-30：新手机首次连接时
            # adb 状态是 unauthorized → 之前被过滤 → 刷新不出来）
            try:
                phones = self.adb.list_phones(include_unauthorized=True)
            except TypeError:
                phones = self.adb.list_phones()
        except Exception as e:
            logger.debug("列出真机失败：%s", e)
            return
        if not phones:
            return

        # ① 先给每台真机确定目标索引
        #    已映射的直接沿用；未映射的分配一个未被占用的负数
        taken = set(self._phone_index_map.values())
        target = {}
        for d in phones:
            serial = d.get("serial", "")
            if not serial:
                continue
            idx = self._phone_index_map.get(serial)
            if idx is None:
                idx = -1
                while idx in taken:
                    idx -= 1
                taken.add(idx)
            target[serial] = idx

        # ② 一次性更新映射表
        self._phone_index_map.update(target)

        # ③ 建立/更新实例
        for d in phones:
            serial = d.get("serial", "")
            if not serial or serial not in target:
                continue
            idx = target[serial]
            model = d.get("model") or d.get("device") or "真机"
            # **从旧实例表 self.instances 里找**（不是新字典 instances，
            # 否则永远找不到，connected 状态每次 refresh 都被冲掉）。
            old_inst = None
            for k, o in self.instances.items():
                if getattr(o, "is_phone", False) and o.serial == serial:
                    old_inst = o
                    break
            _adb_state = d.get("state", "device")
            if old_inst is None:
                inst = EmulatorInstance(idx, model, None, None, "start_finished",
                                        serial=serial, device_type="phone")
                instances[idx] = inst
                if _adb_state != "device":
                    # **未授权/离线**：显示出来 + 标记（用户要能看到它）
                    # state 保持 "start_finished"——UI 只显示这个状态的
                    # 设备，改成 unauthorized 会让它彻底不显示。
                    inst.adb_state = _adb_state
                    self._unauthorized_phones[serial] = _adb_state
                    logger.warning("发现未授权设备：%s（状态 %s）"
                                   "—— 请在手机上确认「允许 USB 调试」",
                                   serial, _adb_state)
                else:
                    logger.info("发现真机：%s（索引 %d，型号 %s）",
                                serial, idx, model)
            else:
                inst = old_inst
                inst.index = idx
                inst.name = model
                inst.state = "start_finished"
                # **刷新未授权状态**（设备授权后会从 unauthorized 变
                # device → 必须清掉旧标记，否则一直显示"未授权"）
                if _adb_state == "device":
                    if hasattr(inst, "adb_state"):
                        inst.adb_state = ""
                else:
                    inst.adb_state = _adb_state
                # **保留连接状态**：refresh 重建实例时不能把已连接的设备
                # 变回未连接（UI 点「连接」后会立刻 refresh，
                # 不保留的话状态栏会显示"0 个已连接"，看起来像没连上）。
                #
                # 语义与模拟器一致：**用户点过「连接」且设备仍在线**才算已连接。
                # 不能只看 USB 在线（插着就是 True），
                # 否则从没点过连接的真机会显示成「已连接」。
                try:
                    online = self.adb.is_connected(serial)
                except Exception:
                    online = True
                inst.connected = bool(inst.connected and online)
                instances[idx] = inst

    def get_running(self):
        return [i for i in self.instances.values() if i.state == "start_finished"]

    def get_connected(self):
        return [i for i in self.instances.values() if i.connected]

    def connect(self, index):
        inst = self.instances.get(index)
        if not inst:
            return False
        # 真机：USB 直连，无需 adb connect，只要状态是 device 就行
        if getattr(inst, "is_phone", False):
            ok = self.adb.is_connected(inst.serial)
            if ok:
                inst.connected = True
                inst.display_id = None
                inst.touch_device = None
                try:
                    l, t = self.adb.get_app_insets(inst.serial)
                    inst.app_inset_left = int(l or 0)
                    inst.app_inset_top = int(t or 0)
                except Exception:
                    pass
                logger.info("真机 %s 已连接（%dx%d 挖孔偏移 %d,%d）",
                            inst.serial, 0, 0,
                            inst.app_inset_left, inst.app_inset_top)
                # **模拟器区连接成功 → 后台预热 scrcpy**（用户 11-16）
                self._prewarm_scrcpy(inst.serial)
            else:
                logger.warning("真机 %s 未就绪（USB 未授权或已拔出）", inst.serial)
            return ok
        # **adb 扫描到的 emulator-XXXX**：adb 已直连，无需 adb connect
        if not inst.adb_port and str(getattr(inst, "serial", "") or "").startswith("emulator-"):
            ok = self.adb.is_connected(inst.serial)
            if ok:
                inst.connected = True
                inst.display_id = None
                inst.touch_device = None
                self._prewarm_scrcpy(inst.serial)
            return ok
        if not inst.adb_port:
            return False
        ok = self.adb.connect(inst.adb_port)
        if ok:
            inst.connected = True
            inst.display_id = None
            inst.touch_device = None
            # **模拟器区连接成功 → 后台预热 scrcpy**（用户 11-16）：
            # 用户实际是在【模拟器】区点「连接」，那只是 adb connect。
            # 不预热的话，首次点【控件树】要现场冷启动：
            #   dumpsys 解析 display_id（0.5~2s）+ scrcpy 拉流启动（1~3s）
            # 合计 3.5s 左右；第二次点同一台就 0.03s（缓存命中）。
            # 这里在 adb 连接成功后立刻后台预热点，用户无感。
            self._prewarm_scrcpy(inst.serial)
        return ok

    def _prewarm_scrcpy(self, serial: str) -> None:
        """后台预热某台设备的 scrcpy 拉流（失败不影响主流程）。

        对应 `ScreenshotService.prewarm()` —— 该方法内部起 daemon 线程，
        **立即返回**（实测 0.026s），不会阻塞连接。
        """
        if not serial:
            return
        if not self._scrcpy_allowed():
            return
        try:
            ss = getattr(self, "screenshot_service", None)
            _pre = getattr(ss, "prewarm", None)
            if callable(_pre):
                _pre(serial)
                logger.info("[scrcpy] 已提交后台预热：%s", serial)
        except Exception as e:
            logger.debug("[scrcpy] 预热提交失败（%s）：%s", serial, e)

    def _scrcpy_allowed(self) -> bool:
        """当前识别方式是否需要 scrcpy（用户 12-17 明确）。

        · **识图模式**：靠 scrcpy 拉帧做模板匹配 → 需要；
        · **Poco 模式**：只走 JSON-RPC 控件树，**完全不碰 scrcpy**。

        原来 `connect()`（模拟器区【连接】）和 `poco_connect()`（机器人区
        【连接】）都**无条件**预热 scrcpy —— 于是 Poco 模式下也在拉流，
        切换绑定设备时新旧会话抢 adb forward，打出
        「scrcpy 握手失败: video socket 关闭」（实测 18:24:33）。
        """
        try:
            from config.app_config import get as _cfg
            _mode = str(_cfg("robot.recog_mode", "poco") or "").lower()
            return _mode != "poco"
        except Exception:
            return True

    def disconnect(self, index):
        inst = self.instances.get(index)
        if not inst:
            return False
        # **断开要连 Poco 一起断**（用户 12-17）：
        # 模拟器区的「断开」按钮只调了 adb disconnect，Poco 控件树连接还留着
        # → UI 显示未连接、实际上 Poco 仍占着端口，再点「连接」也是空操作，
        # 看起来就是"点断开没反应"。这里把 Poco 一并断掉。
        try:
            if getattr(inst, "poco_connected", False) or inst.poco_game is not None:
                self.poco_disconnect(inst.serial)
        except Exception as e:
            logger.warning("断开 Poco 失败（%s）：%s", inst.serial, e)
        # 真机是 USB 直连，没有 adb disconnect 可用
        if not getattr(inst, "is_phone", False) and inst.adb_port:
            self.adb.disconnect(inst.adb_port)
        inst.connected = False
        # **同时停掉该设备的 scrcpy 拉流**（用户 12-17）：
        # 切换机器人绑定设备时，旧设备的 scrcpy 会话不会自己退出，
        # 它会继续占着 adb forward；新设备再预热时两边抢端口 →
        # 出现 "scrcpy 握手失败: video socket 关闭"。
        try:
            if self._scrcpy_allowed():
                _ss = getattr(self, "screenshot_service", None)
                _dc = getattr(_ss, "scrcpy_disconnect", None)
                if callable(_dc):
                    _dc(inst.serial)
        except Exception as e:
            logger.debug("断开 scrcpy 失败（%s）：%s", inst.serial, e)
        # 清理该模拟器的长驻 shell 通道
        try:
            self.adb.close_channel(inst.serial)
        except Exception:
            pass
        return True

    # ------------------------------------------------------------------
    # Poco 控件树连接（识别方式 = Poco 模式）
    # ------------------------------------------------------------------
    def _find_inst_by_serial(self, serial: Optional[str] = None):
        """按 serial 找模拟器实例；serial 为空时返回 None。"""
        if not serial:
            return None
        for inst in self.instances.values():
            if inst.serial == serial:
                return inst
        return None

    def poco_connect(self, serial: str) -> Tuple[bool, str]:
        """建立某台设备的 Poco 控件树连接（每设备独立本机端口）。

        用户需求（11-12）：支持多设备同时连接。

        **端口分配**（关键修复）：
          `adb forward tcp:5001 tcp:5001` 的**本机端口是全局独占**的，
          所有设备都映射到 5001 时，后连的会覆盖先连的 →
          第 1 台的请求实际转发到第 2 台设备上（点错设备，比连不上更危险）。
          改为每设备分配独立本机端口（5001、5002、5003…），
          设备内端口固定仍为 5001。

        流程：分配本机端口 → adb forward → PocoGameProvider(port=…).connect()
        连接实例保存在 EmulatorInstance.poco_game 上，供绑定该设备的
        所有机器人共享（避免每个 RobotLoop 各自连接造成启动卡顿）。

        Returns: (ok, msg)
        """
        inst = self._find_inst_by_serial(serial)
        if inst is None:
            return (False, "模拟器未找到：%s" % serial)
        # **Poco 连上 ≠ adb 已连**（用户 12-17 修复）
        #
        # `_click_at()` 只认 `inst.connected`，而这个标志**只在**
        # `EmulatorManager.connect(index)` 里被置 True —— 该方法已无 UI 调用者
        # （批量连接走的是 Poco，不碰它）。结果就是实测到的怪象：
        #   控件树读得到（Poco 已连），但每一次点击都被拒：
        #   [ERROR] 点击失败：模拟器 14 未连接 adb（inst=True connected=False）
        # → 该机器人每手都失败、牌型禁用表被点满，整台废掉。
        # 这里在建立 Poco 连接时顺手把 adb 连接补齐（幂等，约 0.2s）。
        try:
            if not getattr(inst, "connected", False):
                if getattr(inst, "is_phone", False):
                    # **真机**（用户 12-17）：USB 直连，不需要 adb connect，
                    # 只要 adb 状态是 device 就算已连接 —— 否则
                    # `_click_at()` 会一直报「真机 -1 未连接 adb」。
                    if self.adb.is_connected(inst.serial):
                        inst.connected = True
                        inst.display_id = None
                        inst.touch_device = None
                        logger.info("真机 %s 随 Poco 连接标记为已连接",
                                    inst.serial)
                    else:
                        logger.warning("真机 %s 未就绪（USB 未授权/已拔出），"
                                       "点击会被拒", inst.serial)
                elif getattr(inst, "adb_port", None):
                    if self.adb.connect(inst.adb_port):
                        inst.connected = True
                        inst.display_id = None
                        inst.touch_device = None
                        logger.info("模拟器 %d 随 Poco 连接补齐 adb（port=%s）",
                                    inst.index, inst.adb_port)
                    else:
                        logger.warning("模拟器 %d 补 adb 失败（port=%s），"
                                       "点击会被拒", inst.index, inst.adb_port)
        except Exception as _e:
            logger.warning("补齐 adb 连接异常（%s）：%s", serial, _e)
        # 已连接则直接返回成功（幂等）
        if getattr(inst, "poco_connected", False) and inst.poco_game is not None:
            return (True, "Poco 已连接")
        # 1) 分配本机端口（优先复用该设备已记录的端口，保证重连一致）
        try:
            port = self._alloc_poco_port(serial)
        except Exception as e:
            return (False, "分配 Poco 端口失败：%s" % e)
        if port is None:
            return (False, "无可用本机端口（5001~5049 已用尽）")
        # 2) adb forward（本机 port → 设备内 5001）
        #
        # **必须先清掉该 serial 的所有旧 Poco 映射**（用户 11-12 实测）：
        # 老版本每个设备都写过 `tcp:5001`，残留映射会与本次分配的端口
        # 抢同一个本机端口 → 后连的覆盖先连的 → 前一台的 Poco 直接断掉
        # （实测 16736 的映射被 16832 用 5001 覆盖，导致 16832 也连不上）。
        try:
            import subprocess
            adb_path = getattr(self.adb, "adb_path", "adb") if self.adb else "adb"

            def _list_fw(force: bool = False):
                """取 adb forward 列表。

                **带缓存**（用户 11-13 优化）：批量连接时三台设备都在锁内
                各调一次 `--list`，实测总共 6 次。改为锁内共享一份缓存，
                同批连接只需 1 次真实调用。
                force=True 时强制重新取（用于最终校验）。
                """
                import time as _t
                _c = EmulatorManager._poco_fw_cache
                _now = _t.time()
                # **B 优化**（用户 11-16）：除了 TTL，再按「批次号」复用。
                # 批量连接三台时，若首台耗时超过 TTL(2s)，第二台会重新 list
                # → 又多一次子进程。批次号相同就强制复用，同批只做 1 次 list。
                _batch = EmulatorManager._poco_fw_batch
                if (not force and _c.get("text") is not None
                        and (_c.get("batch") == _batch
                             or _now - _c.get("ts", 0) < self._POCO_FW_CACHE_TTL)):
                    return _c["text"]
                try:
                    lr = subprocess.run([adb_path, "forward", "--list"],
                                        capture_output=True, timeout=3,
                                        creationflags=_NO_WINDOW)
                    _txt = (lr.stdout or b"").decode("utf-8", "replace")
                    _c["text"] = _txt
                    _c["ts"] = _now
                    _c["batch"] = EmulatorManager._poco_fw_batch
                    return _txt
                except Exception:
                    return _c.get("text") or ""

            # **必须串行**（用户 11-12）：批量连接是多线程并发调本函数，
            # 而 `adb forward` 的增删是全局状态。并发时 A 线程刚建好映射，
            # B 线程的"清理+重建"会把它覆盖/删掉。
            #
            # **同时要控制子进程次数**（用户 11-12 超时问题）：
            # 原来对每条旧映射都单独跑一次 `--remove`，本机有 5 台模拟器、
            # 每台多条映射时子进程数激增，锁内累积导致后面的设备
            # `adb forward` 超时（实测 16832/16768 连续 6s 超时）。
            # 现在改为：一次 `--remove-all`（只清本 serial）
            # + 一次 `forward` 建立 + 一次 `--list` 校验 = 固定 3 次。
            with self._poco_fw_lock:
                # ① 只清掉该 serial 的 **tcp→tcp** 旧映射（保留 scrcpy 的
                #    localabstract，避免影响截图）。先取一次列表，
                #    再逐条 remove —— 子进程数 = 1 + 旧Poco映射数 + 2。
                _out = _list_fw()
                _old_ports = []
                _conflict = []      # 其他设备占用了本机目标端口的映射
                _want = "tcp:%d" % port
                _already_ok = False  # A：映射已正确，无需删除/重建
                for _line in _out.splitlines():
                    _parts = _line.split()
                    if len(_parts) < 3:
                        continue
                    _s, _lp, _rp = _parts[0], _parts[1], _parts[2]
                    if not (_lp.startswith("tcp:") and _rp.startswith("tcp:")):
                        continue
                    if _s == serial:
                        # **A 优化**（用户 11-16）：若旧映射恰好就是
                        # 「本次要用的端口 → 设备内 5001」，说明已经是对的，
                        # 不需要删除重建 → 省掉 1 次 remove + 1 次 forward。
                        if _lp == _want and _rp == "tcp:5001":
                            _already_ok = True
                            continue
                        # 端口变过 → 旧映射要清
                        _old_ports.append(_lp)
                    elif _lp == _want:
                        # **其他设备占了我要用的本机端口** → 必须清掉，
                        # 否则本次 forward 会把它的映射覆盖/或反过来被它覆盖
                        # （实测 11-13：16768 同时占了 5001 和 5003，
                        #   导致机器人1 的 5001 映射消失、两台读到同一份控件树）
                        _conflict.append((_s, _lp))
                for _s2, _lp in _conflict:
                    try:
                        subprocess.run([adb_path, "-s", _s2, "forward",
                                        "--remove", _lp],
                                       capture_output=True, timeout=10,
                                       creationflags=_NO_WINDOW)
                    except Exception:
                        pass
                    logger.warning("[Poco] 端口 %s 原被 %s 占用，已清理", _lp, _s2)
                if _old_ports:
                    for _lp in _old_ports:
                        try:
                            subprocess.run([adb_path, "-s", serial, "forward",
                                            "--remove", _lp],
                                           capture_output=True, timeout=10,
                                           creationflags=_NO_WINDOW)
                        except Exception:
                            pass
                    # **B 优化**（用户 11-16）：改成**增量更新**缓存 ——
                    # 只从缓存文本里删掉刚被 remove 的那几行，而不是整个清空。
                    # 清空会让同批次后续设备重新 --list（实测冷启动 7 次都降不下来）。
                    try:
                        _c = EmulatorManager._poco_fw_cache
                        if _c.get("text") is not None:
                            _keep = []
                            for _ln in _c["text"].splitlines():
                                _pp = _ln.split()
                                _drop = (len(_pp) >= 3 and _pp[0] == serial
                                         and _pp[1] in _old_ports)
                                if not _drop:
                                    _keep.append(_ln)
                            _c["text"] = "\n".join(_keep) + ("\n" if _keep else "")
                            _c["batch"] = EmulatorManager._poco_fw_batch
                    except Exception:
                        pass
                        pass
                # **A 优化**：映射已正确 → 跳过建立（省 1 次子进程）
                if _already_ok and not _conflict and not _old_ports:
                    logger.debug(
                        "[Poco] %s 的映射 %s→tcp:5001 已存在且正确，跳过重建",
                        serial, _want)
                    return self._finish_poco_connect(inst, serial, port)
                # ② 建立本设备独立端口映射
                try:
                    r = subprocess.run([adb_path, "-s", serial, "forward",
                                        "tcp:%d" % port, "tcp:5001"],
                                       capture_output=True, timeout=20,
                                       creationflags=_NO_WINDOW)
                except subprocess.TimeoutExpired:
                    return (False, "adb forward 超时（%s 端口 %d）"
                            % (serial, port))
                if r.returncode != 0:
                    return (False, "adb forward tcp:%d 失败（%s）：%s"
                            % (port, serial,
                               (r.stderr or b"").decode("utf-8", "replace").strip()))
                # **建立成功后立即更新缓存**（用户 11-13 优化）：
                # 把本设备的映射直接写进缓存的列表文本里，
                # 这样校验段和后续设备都能直接命中，无需再 --list。
                try:
                    _c = EmulatorManager._poco_fw_cache
                    _lines = [ln for ln in (_c.get("text") or "").splitlines()
                              if ln.split() and not (
                                  len(ln.split()) >= 3
                                  and ln.split()[0] == serial
                                  and ln.split()[1].startswith("tcp:")
                                  and ln.split()[2].startswith("tcp:"))]
                    _lines.append("%s tcp:%d tcp:5001" % (serial, port))
                    _c["text"] = ("\n").join(_lines) + ("\n" if _lines else "")
                    import time as _t2
                    _c["ts"] = _t2.time()
                    # B 优化：更新后的缓存带当前批次号，否则下一台 batch 判断失败会重新 list
                    _c["batch"] = EmulatorManager._poco_fw_batch
                except Exception:
                    pass
                # ③ 校验映射确实存在且指向本设备。
                #
                # **必须重试**（用户 11-12 实测）：`adb forward` 返回 rc=0
                # 后，adb 服务端的映射表可能还没刷新完，立刻 list 会看不到
                # 刚建的那条 → 误判"未生效"（实测 16768 端口 5003 报未生效，
                # 但事后 `adb forward --list` 里明明有）。
                # **校验优化**（用户 11-13）：`adb forward` 返回 rc=0 后，
                # 本地缓存里的映射列表其实已经可以判断（我们刚建立的就是它）。
                # 原来每次都重新 --list（最多 4 轮），实测 3 台共 6 次 list。
                # 现在：先用**缓存**判断（0 次子进程）；判定失败才强制刷新重试。
                # **B 优化**（用户 11-16）：用**已更新的缓存**做校验。
                # 原来用 `_out`（进锁时的旧快照）→ 刚建的映射不在里面 →
                # 判失败 → 强制 --list 重试 → 每台多 1 次 list（3 台多 3 次）。
                _chk = (EmulatorManager._poco_fw_cache.get("text")
                        or _out)
                _ok_fw = any(
                    (_ln.split()[0] == serial
                     and len(_ln.split()) >= 3
                     and _ln.split()[1] == "tcp:%d" % port)
                    for _ln in _chk.splitlines() if _ln.split())
                _out2 = _chk
                if not _ok_fw:
                    # 缓存里没有 → 强制刷新，最多 3 轮（真异常时才走这里）
                    for _try in range(3):
                        _out2 = _list_fw(force=True)
                        _ok_fw = any(
                            (_ln.split()[0] == serial
                             and len(_ln.split()) >= 3
                             and _ln.split()[1] == "tcp:%d" % port)
                            for _ln in _out2.splitlines() if _ln.split())
                        if _ok_fw:
                            break
                        import time as _time
                        _time.sleep(0.25)
                if not _ok_fw:
                    return (False, "adb forward 校验失败：serial=%s 端口 %d 未生效"
                            % (serial, port))
                # ④ **交叉校验**：同一 serial 不能占多个 Poco 端口，
                #    否则会出现"两台机器人读到同一份控件树"（实测 11-13）。
                _same_serial = []
                for _ln in _out2.splitlines():
                    _pp = _ln.split()
                    if (len(_pp) >= 3 and _pp[0] == serial
                            and _pp[1].startswith("tcp:")
                            and _pp[2].startswith("tcp:")):
                        _same_serial.append(_pp[1])
                if len(_same_serial) > 1:
                    logger.warning(
                        "[Poco] %s 存在多条 tcp 映射 %s（应仅 1 条），"
                        "清理多余的", serial, _same_serial)
                    for _lp in _same_serial:
                        if _lp == "tcp:%d" % port:
                            continue
                        try:
                            subprocess.run([adb_path, "-s", serial, "forward",
                                            "--remove", _lp],
                                           capture_output=True, timeout=8,
                                           creationflags=_NO_WINDOW)
                        except Exception:
                            pass
        except Exception as e:
            return (False, "adb forward 异常：%s" % e)
        # 3) Poco 连接（收尾逻辑抽成方法，供 A 优化的捷径复用）
        return self._finish_poco_connect(inst, serial, port)

    def _finish_poco_connect(self, inst, serial: str, port: int) -> Tuple[bool, str]:
        """建立 Poco 连接并做收尾（预热 scrcpy 等）。

        抽成独立方法的原因（用户 11-16 A 优化）：
          若 `adb forward` 的映射**已经正确存在**，就跳过 remove/forward，
          直接从「_list_fw 校验」跳到这一步 —— 两条路径共用同一收尾。
        """
        try:
            from robot.poco_game_provider import PocoGameProvider
            pg = PocoGameProvider(serial=serial,
                                  screenshot_service=self.screenshot_service,
                                  port=port)
            ok, err = pg.connect()
            if not ok:
                try:
                    pg.close()
                except Exception:
                    pass
                return (False, "Poco 连接失败（端口 %d）：%s" % (port, err))
            inst.poco_game = pg
            inst.poco_connected = True
            inst.poco_port = port
            self._poco_port_map[serial] = port
            logger.info("[Poco] 连接成功：%s（本机端口 %d）", serial, port)
            # **Poco 模式不预热 scrcpy**（用户 12-17 明确）：
            # scrcpy 只在**识图模式**下才连接，而且由机器人区【连接】触发；
            # Poco 只走 JSON-RPC 控件树，与截图管线是两套东西。
            # 原来这里无条件预热 → Poco 模式也在拉流，切换设备时和新会话
            # 抢 adb forward，打出「scrcpy 握手失败: video socket 关闭」。
            # （`_prewarm_scrcpy()` 内部已按识别方式拦一道，这里直接不调，
            #   避免日志里出现无意义的 "[scrcpy] 已提交后台预热"。）
            return (True, "连接成功（端口 %d）" % port)
        except Exception as e:
            logger.warning("[Poco] 连接异常：%s：%s", serial, e)
            return (False, "Poco 连接异常：%s" % e)

    def _alloc_poco_port(self, serial: str) -> Optional[int]:
        """给某设备分配一个独占的本机端口（5001 起，**分配即占用**）。

        规则：
          1) 该设备之前分配过且端口没被**本进程**分给别人 → 复用（重连一致）
          2) 否则从 5001 往上找第一个没被本进程分配的端口

        **分配时立即写入 `_poco_port_map`**（用户 11-12）：批量连接是多线程
        并发，若等连接成功后才登记，两个线程会拿到同一个端口
        → adb forward 互相覆盖（实测三台并发只有 1 台连上）。

        **不要用 bind 探测端口占用**：`adb forward` 自身的监听会让端口
        显示"已占用"，探测会把 5001 误判不可用 → 跳去 5002 却连不上，
        报「Poco 响应头不完整」。真正的冲突由 adb forward 返回码反映。
        """
        with self._poco_fw_lock:
            _map = self._poco_port_map
            old = _map.get(serial)
            if old:
                in_use_by_other = any(
                    p == old and s != serial for s, p in _map.items())
                if not in_use_by_other:
                    return int(old)
            used = set(int(p) for s, p in _map.items() if s != serial)
            for p in range(self.POCO_PORT_BASE,
                           self.POCO_PORT_BASE + self.POCO_PORT_SPAN):
                if p in used:
                    continue
                _map[serial] = p     # 立即占用，防并发重复分配
                return p
            return None


    def poco_disconnect(self, serial: str) -> bool:
        """断开某台设备的 Poco 控件树连接（释放本机端口与 forward）。"""
        inst = self._find_inst_by_serial(serial)
        if inst is None:
            return False
        port = getattr(inst, "poco_port", None) or self._poco_port_map.get(serial)
        try:
            if inst.poco_game is not None:
                inst.poco_game.close()
        except Exception:
            pass
        inst.poco_game = None
        inst.poco_connected = False
        inst.poco_port = None
        # 释放端口记录，让别的设备可以复用
        self._poco_port_map.pop(serial, None)
        # 清掉该设备的 forward 映射，避免残留占用
        if port:
            try:
                import subprocess
                adb_path = getattr(self.adb, "adb_path", "adb") if self.adb else "adb"
                subprocess.run([adb_path, "-s", serial, "forward",
                                "--remove", "tcp:%d" % int(port)],
                               capture_output=True, timeout=4,
                               creationflags=_NO_WINDOW)
            except Exception:
                pass
        # 映射已变 → 缓存立即失效
        try:
            EmulatorManager._poco_fw_cache.pop("text", None)
            EmulatorManager._poco_fw_cache.pop("ts", None)
        except Exception:
            pass
        logger.info("[Poco] 已断开：%s（端口 %s）", serial, port)
        return True

    def poco_is_connected(self, serial: str) -> bool:
        inst = self._find_inst_by_serial(serial)
        if inst is None:
            return False
        return bool(getattr(inst, "poco_connected", False)
                    and inst.poco_game is not None)

    def poco_get_game(self, serial: str):
        """取某台设备的共享 PocoGameProvider；未连接返回 None。"""
        inst = self._find_inst_by_serial(serial)
        if inst is None:
            return None
        if not getattr(inst, "poco_connected", False):
            return None
        return inst.poco_game

    def get_display_id(self, index, package=None):
        """取 app 所在 display id。

        **不传包名**（用户 12-11）：`adb.get_app_display_id` 在 package 为 None 时
        会走「取当前前台 app 的 display（排除 launcher）」的兜底分支 —— 这与
        包名无关，**任何项目/任何游戏都适用**。

        之前硬编码麻将包名 `com.zs.spotred`，对幺地人（`com.ykgame.hlqp`）
        查不到 → 返回 0（桌面）→ 点击落到桌面 → 牌打不出去
        → **无限重复出牌**。
        """
        inst = self.instances.get(index)
        if not inst or not inst.connected:
            return 0
        # **缓存为 0 时不复用**（用户 12-11）：0 表示"查不到"（不是有效
        # display），复用它会让点击一直落到桌面。
        if inst.display_id is not None and inst.display_id != 0:
            return inst.display_id
        did = self.adb.get_app_display_id(inst.serial, package)
        inst.display_id = did
        return did

    def refresh_display_id(self, index, package=None, ttl=30):
        """获取 app 所在 display id。dumpsys activity 较慢，缓存 30 秒避免每次 touch 前重复查询。"""
        import time
        inst = self.instances.get(index)
        if not inst or not inst.connected:
            return 0
        now = time.time()
        cached = self._display_cache.get(index)
        # **缓存为 0 时不复用**（用户 12-11）：0 = 查不到，复用会让
        # 点击一直落到桌面。
        if cached and (now - cached[1]) < ttl and cached[0] != 0:
            return cached[0]
        try:
            did = self.adb.get_app_display_id(inst.serial, package)
        except Exception:
            did = 0
        inst.display_id = did
        self._display_cache[index] = (did, now)
        return did

    def get_touch_device(self, index):
        inst = self.instances.get(index)
        if not inst or not inst.connected:
            return None
        if inst.touch_device is not None:
            return inst.touch_device
        dev = self.adb.get_touch_device(inst.serial)
        inst.touch_device = dev
        if dev:
            x_max, y_max = self.adb.get_touch_ranges(inst.serial, dev)
            inst.touch_x_max = x_max
            inst.touch_y_max = y_max
        return dev

    def get_screen_size(self, index):
        """返回设备横屏物理分辨率 (w, h)，带缓存。取不到返回 (0, 0)。

        注意：wm size 报的是竖屏口径（如 1080x2340），横屏使用需交换。
        这里统一返回"横屏"顺序（w >= h），方便与截图坐标换算。
        """
        cached = self._size_cache.get(index)
        if cached:
            return cached
        inst = self.instances.get(index)
        if inst is None or not inst.serial:
            return (0, 0)
        try:
            pw, ph = self.adb.get_screen_size(inst.serial)
        except Exception:
            return (0, 0)
        if pw <= 0 or ph <= 0:
            return (0, 0)
        size = (max(pw, ph), min(pw, ph))
        self._size_cache[index] = size
        return size

    def clear_size_cache(self, index=None):
        if index is None:
            self._size_cache.clear()
        else:
            self._size_cache.pop(index, None)

    def click(self, index, x, y, display_id=None, use_sendevent=False,
              screen_w=1920, screen_h=1080, times=1):
        """在设备上点击。

        Args:
            index: 设备索引
            x, y: 设备坐标（横屏逻辑坐标）
            display_id: 目标 display
            use_sendevent: 是否优先 sendevent（真机上无效，会自动退回）
            screen_w, screen_h: 截图分辨率
            times: 1=单击，2=双击

        **真机特殊处理**：
            sendevent 在真机不可用（设备节点属 root:input，shell 无权限）；
            而 input tap 太慢（0.45~0.6 秒/次），双击间隔超过安卓阈值。
            所以真机双击改用 `input motionevent DOWN/UP` 连发。
        """
        inst = self.instances.get(index)
        if not inst or not inst.connected:
            return False

        is_phone = bool(getattr(inst, "is_phone", False))

        # ① 真机双击：motionevent 连发（唯一可行方案）
        if is_phone and int(times) >= 2:
            try:
                self.adb.input_double_click(inst.serial, x, y, display_id)
                return True
            except Exception as e:
                logger.warning("真机双击失败，退回 input swipe：%s", e)

        # ①-2 **模拟器双击也要用 motionevent 连发**（用户 12-16）
        #   原来模拟器双击走下面 ③ 的循环 = 两次**独立** `input swipe`，
        #   每次 0.3~0.5 秒 → 间隔远超安卓双击阈值 0.3 秒
        #   → **游戏根本不认双击** → 出牌无效 → 反复双击同一张牌
        #   （实测机器人2：1707 次出牌里 1516 次是 1~2 秒内重复同一张，
        #    占 89%）。
        #   `input_double_click` 把两组 DOWN/UP 放进**同一条 shell 命令**，
        #   进程启动开销只付一次 → 间隔 < 0.3 秒，游戏能识别。
        if not is_phone and int(times) >= 2 and not use_sendevent:
            try:
                self.adb.input_double_click(inst.serial, x, y, display_id)
                return True
            except Exception as e:
                logger.warning("模拟器双击失败，退回 swipe 循环：%s", e)

        # ② sendevent 通道（模拟器多屏场景；真机上会因权限失败）
        if use_sendevent and not is_phone:
            dev = self.get_touch_device(index)
            if dev:
                try:
                    rot = self.adb.get_rotation(inst.serial)
                except Exception:
                    rot = 1
                self.adb.sendevent_touch(
                    inst.serial, dev, x, y,
                    inst.touch_x_max, inst.touch_y_max,
                    screen_w=screen_w, screen_h=screen_h,
                    rotation=rot,
                )
                return True

        # ③ 单击
        #
        # **真机必须用 input tap（短按）**：
        #   input swipe x y x y 100 是"按住 100ms"，游戏识别成拖拽/长按，
        #   麻将按钮只响应短按 → 真机上表现为"点不准/没点中"
        #   （实测 13:57：swipe 全屏变化 279912px 误触，tap 仅 31959px 正常）
        #   模拟器上 swipe 100ms 恰被当点击，所以一直正常，保持不变。
        if display_id is None:
            display_id = inst.display_id
        if is_phone:
            self.adb.input_tap(inst.serial, x, y, display_id)
            return True

        n = max(1, int(times))
        for i in range(n):
            if i:
                time.sleep(0.08)
            self.adb.input_swipe(inst.serial, x, y, 100, display_id)
        return True

    def start_app(self, index, package="com.zs.spotred", activity="com.unity3d.player.UnityPlayerActivity"):
        inst = self.instances.get(index)
        if not inst or not inst.connected:
            return False
        self.adb.start_app(inst.serial, package, activity)
        return True

    def stop_app(self, index, package="com.zs.spotred"):
        inst = self.instances.get(index)
        if not inst or not inst.connected:
            return False
        self.adb.stop_app(inst.serial, package)
        return True
