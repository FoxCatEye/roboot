import re
import shlex
import subprocess
import logging
import time
import threading
import sys

logger = logging.getLogger(__name__)

# Windows 下隐藏 adb 调用弹出的 cmd 窗口
if sys.platform == "win32":
    _NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
else:
    _NO_WINDOW = 0


class ShellChannel:
    """每个已连接模拟器保活一个 `adb shell` 交互通道。

    通过 stdin 发送命令、读 stdout（用结束标记分隔输出），避免每次命令都 spawn 一个 adb 子进程。
    """

    END_MARK = "__ADB_DONE_%d__"

    def __init__(self, adb_path, serial, timeout=30):
        self.adb_path = adb_path
        self.serial = serial
        self.timeout = timeout
        self._lock = threading.Lock()
        self._proc = None
        self._marker = self.END_MARK % int(time.time() * 1000)
        self._alive = True

    def _start(self):
        try:
            self._proc = subprocess.Popen(
                [self.adb_path, "-s", self.serial, "shell"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,  # 无缓冲，确保命令/输出即时
                creationflags=_NO_WINDOW,
            )
            self._alive = True
            return True
        except Exception:
            self._proc = None
            self._alive = False
            return False

    def send(self, cmd, timeout=None):
        """发送一条 shell 命令，返回其 stdout 文本（不含结束标记）。失败返回 None。"""
        timeout = timeout or self.timeout
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                if not self._start():
                    return None
            marker = self._marker
            line = f"{cmd}; echo {marker}"
            try:
                self._proc.stdin.write((line + "\n").encode("utf-8"))
                self._proc.stdin.flush()
            except Exception:
                self._alive = False
                return None
            # 读输出直到出现结束标记
            out_lines = []
            deadline = time.time() + timeout
            try:
                while time.time() < deadline:
                    line = self._proc.stdout.readline()
                    if not line:
                        self._alive = False
                        break
                    text = line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if text == marker:
                        break
                    out_lines.append(text)
            except Exception:
                self._alive = False
                return None
            return "\n".join(out_lines)

    def is_alive(self):
        return self._alive and self._proc is not None and self._proc.poll() is None

    def close(self):
        with self._lock:
            self._alive = False
            if self._proc is not None:
                try:
                    self._proc.stdin.close()
                except Exception:
                    pass
                try:
                    self._proc.kill()
                except Exception:
                    pass
                self._proc = None


class ADBWrapper:
    def __init__(self, adb_path):
        self.adb_path = adb_path
        self._channels = {}  # serial -> ShellChannel
        self._channels_lock = threading.Lock()

    def _channel(self, serial):
        """按需获取某模拟器的交互通道（无则创建）。"""
        with self._channels_lock:
            ch = self._channels.get(serial)
            if ch is None or not ch.is_alive():
                ch = ShellChannel(self.adb_path, serial)
                if ch._start():
                    self._channels[serial] = ch
                else:
                    return None
            return ch

    def shell_channel_send(self, serial, cmd, timeout=None):
        """走通道发送 shell 命令（成功返回输出文本；失败/无通道返回 None）。"""
        ch = self._channel(serial)
        if ch is None:
            return None
        out = ch.send(cmd, timeout)
        if out is None and not ch.is_alive():
            # 通道失效，移除以便下次重建
            with self._channels_lock:
                self._channels.pop(serial, None)
        return out

    def close_channel(self, serial):
        with self._channels_lock:
            ch = self._channels.pop(serial, None)
            if ch:
                ch.close()

    def close_all_channels(self):
        with self._channels_lock:
            for ch in self._channels.values():
                try:
                    ch.close()
                except Exception:
                    pass
            self._channels.clear()

    def _run(self, args, timeout=15):
        # shell=False + shlex.split 防命令注入：serial/package/activity 若含 shell 元字符不会被解析
        cmd = [self.adb_path] + shlex.split(args)
        try:
            r = subprocess.run(cmd, shell=False, capture_output=True, timeout=timeout,
                               creationflags=_NO_WINDOW)
            return r.stdout.decode("utf-8", errors="replace"), r.stderr.decode("utf-8", errors="replace"), r.returncode
        except subprocess.TimeoutExpired:
            return "", "timeout", -1

    def connect(self, port):
        out, err, rc = self._run(f"connect 127.0.0.1:{port}")
        return "connected" in out or "already" in out

    def disconnect(self, port):
        self._run(f"disconnect 127.0.0.1:{port}")

    def get_app_insets(self, serial):
        """应用显示区偏移（挖孔/导航栏），返回横屏口径 (left, top) 像素。

        实测：
            MXW-AN00   real 2400x1080   app 2322x1080   -> 宽差 78（挖孔在左）
            M2103K19C  real 2400x1080   app 无匹配记录  -> 差 0

        注意 app 区必须**高度与 real 一致**：
            M2103K19C 有 app 2297x2253 的分屏记录，按面积最大会选错。
        """
        try:
            out, _, _ = self._run(f"-s {serial} shell dumpsys display")
        except Exception:
            return (0, 0)
        if not out:
            return (0, 0)

        # ① real：取面积最大的横屏口径
        rw = rh = 0
        for m in re.finditer(r"\breal\s+(\d+)\s*x\s*(\d+)", out):
            a, b = int(m.group(1)), int(m.group(2))
            w, h = (a, b) if a >= b else (b, a)
            if w * h > rw * rh:
                rw, rh = w, h
        if rw <= 0 or rh <= 0:
            return (0, 0)

        # ② app：高度 == rh，宽 <= rw，取面积最大
        aw = ah = 0
        for m in re.finditer(r"\bapp\s+(\d+)\s*x\s*(\d+)", out):
            a, b = int(m.group(1)), int(m.group(2))
            w, h = (a, b) if a >= b else (b, a)
            if h != rh or w > rw:
                continue
            # 排除小窗口/分屏：app 宽应接近 real 宽（差 < 25%）
            if w < rw * 0.75:
                continue
            # 取**最小**的：dumpsys 里同时有完整尺寸(2400x1080)
            # 和实际应用区(2322x1080)，后者才是要用的。
            if aw <= 0 or w * h < aw * ah:
                aw, ah = w, h
        if aw <= 0:
            return (0, 0)

        return (max(0, rw - aw), max(0, rh - ah))

    def devices(self, detailed=False):
        """列出 adb 设备。detailed=True 时解析型号信息（devices -l）。"""
        out, _, _ = self._run("devices -l" if detailed else "devices")
        result = []
        for line in out.strip().split("\n")[1:]:
            line = line.strip()
            if not line:
                continue
            if detailed:
                bits = line.split()
                if len(bits) < 2:
                    continue
                item = {"serial": bits[0], "state": bits[1]}
                for kv in bits[2:]:
                    if ":" in kv:
                        k, v = kv.split(":", 1)
                        item[k] = v
            else:
                parts = line.split("\t")
                if len(parts) != 2:
                    continue
                item = {"serial": parts[0], "state": parts[1]}
            result.append(item)
        return result

    def list_phones(self, include_unauthorized=False):
        """列出 USB 直连真机（排除 127.0.0.1: / emulator- 开头的模拟器）。

        **新设备首次连接**（用户 11-30 报告：刷新不出来）：
        手机首次插入时 adb 状态是 `unauthorized`（手机弹「允许 USB 调试」
        待确认）→ 之前被 `state != "device"` 过滤掉 → 设备列表里根本
        没有这台手机，用户以为"刷新不出来"。

        include_unauthorized=True 时**一并返回未授权/离线设备**
        （带 state 标记），由 UI 提示"请在手机上确认授权"。
        """
        out = []
        try:
            for d in self.devices(detailed=True):
                serial = d.get("serial", "")
                if not serial:
                    continue
                if serial.startswith("127.0.0.1:") or serial.startswith("emulator-"):
                    continue
                state = d.get("state", "")
                if state != "device":
                    if not include_unauthorized:
                        continue
                    if state not in ("unauthorized", "offline"):
                        continue
                out.append(d)
        except Exception as e:
            logger.warning("列出真机失败：%s", e)
        return out

    def is_connected(self, serial) -> bool:
        """某 serial 是否处于 device 状态。"""
        try:
            for d in self.devices():
                if d.get("serial") == serial:
                    return d.get("state") == "device"
        except Exception:
            pass
        return False

    def get_rotation(self, serial):
        """当前显示旋转角（0/1/2/3）。取不到返回 0。"""
        try:
            out, _, _ = self._run(f"-s {serial} shell dumpsys display")
        except Exception:
            return 0
        for line in (out or "").split("\n"):
            if "mCurrentOrientation" in line:
                try:
                    return int(line.split("=")[1].split()[0])
                except Exception:
                    return 0
        return 0

    def start_app(self, serial, package, activity):
        self._run(f'-s {serial} shell am start -n {package}/{activity}')

    def stop_app(self, serial, package):
        self._run(f'-s {serial} shell am force-stop {package}')

    def get_top_activity(self, serial):
        out, _, _ = self._run(f'-s {serial} shell dumpsys activity activities')
        for line in out.split("\n"):
            if "topResumedActivity" in line or "mResumedActivity" in line:
                return line.strip()
        return ""

    def get_app_display_id(self, serial, package=None):
        out, _, _ = self._run(f'-s {serial} shell dumpsys activity activities')
        current_display = None
        package_display = None
        app_display = None
        for line in out.split("\n"):
            if "Display #" in line:
                try:
                    current_display = int(line.split("#")[1].split(" ")[0])
                except (ValueError, IndexError):
                    pass
            if "topResumedActivity" in line or "mResumedActivity" in line:
                if package and package in line and current_display is not None:
                    package_display = current_display
                elif app_display is None and current_display is not None and "launcher" not in line.lower():
                    app_display = current_display
        if package_display is not None:
            return package_display
        if app_display is not None:
            return app_display
        if package:
            display_ids = []
            current_display = None
            for line in out.split("\n"):
                if "Display #" in line:
                    try:
                        current_display = int(line.split("#")[1].split(" ")[0])
                    except (ValueError, IndexError):
                        pass
                if package in line and current_display is not None:
                    if current_display not in display_ids:
                        display_ids.append(current_display)
            return display_ids[0] if display_ids else 0
        return 0

    def get_displays(self, serial):
        out, _, _ = self._run(f'-s {serial} shell dumpsys display')
        ids = []
        for line in out.split("\n"):
            if "displayId=" in line:
                try:
                    did = int(line.split("displayId=")[1].split(",")[0].split(" ")[0])
                    if did not in ids:
                        ids.append(did)
                except (ValueError, IndexError):
                    pass
        return ids

    def get_physical_display_ids(self, serial):
        out, _, _ = self._run(f'-s {serial} shell dumpsys SurfaceFlinger --display-id')
        ids = []
        for line in out.split("\n"):
            if "Display " in line and "HWC display" in line:
                try:
                    phys_id = line.split("Display ")[1].split(" ")[0]
                    hwc_str = line.split("HWC display ")[1].split(")")[0]
                    hwc_id = int(hwc_str)
                    ids.append({"hwc_id": hwc_id, "phys_id": phys_id})
                except (ValueError, IndexError):
                    pass
        return ids

    def screenshot(self, serial, remote_path="/sdcard/shot.png", display_id=None):
        if display_id is not None:
            out, err, rc = self._run(f'-s {serial} shell screencap -d {display_id} -p {remote_path}')
        else:
            out, err, rc = self._run(f'-s {serial} shell screencap -p {remote_path}')
        return rc == 0

    def screenshot_exec_out(self, serial):
        # shell=False + 列表参数防注入
        cmd = [self.adb_path, "-s", serial, "exec-out", "screencap", "-p"]
        try:
            r = subprocess.run(cmd, shell=False, capture_output=True, timeout=15,
                               creationflags=_NO_WINDOW)
            if r.returncode == 0 and len(r.stdout) > 1000:
                return r.stdout
        except subprocess.TimeoutExpired:
            pass
        return None

    def screenshot_raw(self, serial):
        """无 -p 的 raw 截图：exec-out screencap，返回 (w, h, format, pixels_bytes)。

        避免设备端 PNG 编码（慢），返回原始像素由本地解码。失败返回 None。
        """
        import struct
        # shell=False + 列表参数防注入
        cmd = [self.adb_path, "-s", serial, "exec-out", "screencap"]
        try:
            r = subprocess.run(cmd, shell=False, capture_output=True, timeout=15,
                               creationflags=_NO_WINDOW)
        except subprocess.TimeoutExpired:
            return None
        if r.returncode != 0 or len(r.stdout) < 16:
            return None
        w, h, fmt = struct.unpack_from('<III', r.stdout, 0)
        pixels = r.stdout[16:]  # 16 字节头（w,h,format,colorspace）
        return w, h, fmt, pixels

    def pull(self, serial, remote, local):
        out, err, rc = self._run(f'-s {serial} pull "{remote}" "{local}"')
        return rc == 0

    def input_swipe(self, serial, x, y, duration_ms=100, display_id=None):
        # 优先走长驻 shell 通道（免每次 spawn），失败则退回 _run
        if display_id is not None and display_id != 0:
            cmd = f'input -d {display_id} swipe {x} {y} {x} {y} {duration_ms}'
        else:
            cmd = f'input swipe {x} {y} {x} {y} {duration_ms}'
        out = self.shell_channel_send(serial, cmd, timeout=10)
        if out is not None:
            return
        if display_id is not None and display_id != 0:
            self._run(f'-s {serial} shell input -d {display_id} swipe {x} {y} {x} {y} {duration_ms}')
        else:
            self._run(f'-s {serial} shell input swipe {x} {y} {x} {y} {duration_ms}')

    def input_tap(self, serial, x, y, display_id=None):
        self.input_swipe(serial, x, y, 50, display_id)

    def input_double_click(self, serial, x, y, display_id=None, gap=0.0):
        """真机专用双击：一条命令里连发 DOWN/UP 两组。

        为什么不用 input tap：
            单次 input tap 要 0.45~0.6 秒（启动 Java 进程），
            两次间隔 0.529 秒 > 安卓双击阈值 0.3 秒 → 游戏不认双击。

        为什么不用 sendevent：
            /dev/input/eventX 属 root:input，shell 写会 Permission denied
            （Android 11+ 收紧，实测真机如此）。

        input motionevent DOWN/UP 一组约 0.2 秒，一条 shell 命令里连发两组，
        进程启动开销只付一次，实测能成功触发双击。
        """
        d = f" -d {display_id}" if (display_id not in (None, 0)) else ""
        seq = (f"input{d} motionevent DOWN {x} {y}; "
               f"input{d} motionevent UP {x} {y}; ")
        if gap and gap > 0:
            seq += f"sleep {gap}; "
        seq += (f"input{d} motionevent DOWN {x} {y}; "
                f"input{d} motionevent UP {x} {y}")
        # **直接走 _run，不用长驻通道**：
        # 真机上长驻 shell 通道的第二次 injectInputEvent 会报
        # SecurityException: INJECT_EVENTS permission（实测），
        # 且返回 None 时无法判断命令到底执行没有 —— 若再 _run 一次
        # 会变成点两遍。这里用单次 spawn，行为确定。
        try:
            self._run(f"-s {serial} shell {seq}", timeout=20)
        except Exception:
            pass

    def get_screen_size(self, serial):
        """返回设备物理分辨率 (w, h)（wm size 原样，竖屏时 w<h）。取不到 (0, 0)。"""
        try:
            out, _, _ = self._run(f'-s {serial} shell wm size')
        except Exception:
            return (0, 0)
        m = re.search(r'Override size:\s*(\d+)x(\d+)', out or '')
        if not m:
            m = re.search(r'Physical size:\s*(\d+)x(\d+)', out or '')
        if not m:
            return (0, 0)
        try:
            return (int(m.group(1)), int(m.group(2)))
        except Exception:
            return (0, 0)

    def _parse_touch_devices(self, out):
        """从 getevent -lp 解析触摸设备。

        必须按 "add device N: /dev/input/eventX" 切块 ——
        不能用 split("\\n\\n")，因为各设备之间只有单换行，
        整段会被当成一块，返回第一个 event（真机上是音量键！）。

        量程解析也必须**精确锚定行**，否则惰性正则会命中
        ABS_MT_TRACKING_ID 的 max（真机实测被解析成 (0,10)）。
        """
        devices = []
        if not out:
            return devices
        cur = None
        for line in out.split("\n"):
            m = re.search(r"add device \d+:\s*(/dev/input/event\d+)", line)
            if m:
                if cur is not None:
                    devices.append(cur)
                cur = {"path": m.group(1), "x_max": 0, "y_max": 0}
                continue
            if cur is None:
                continue
            if "ABS_MT_POSITION_X" in line:
                mx = re.search(r",\s*max\s+(\d+)", line)
                if mx:
                    cur["x_max"] = int(mx.group(1))
            elif "ABS_MT_POSITION_Y" in line:
                my = re.search(r",\s*max\s+(\d+)", line)
                if my:
                    cur["y_max"] = int(my.group(1))
        if cur is not None:
            devices.append(cur)
        return [d for d in devices if d["x_max"] > 0 and d["y_max"] > 0]

    def _touch_devices(self, serial):
        try:
            out, _, _ = self._run(f'-s {serial} shell getevent -lp')
        except Exception:
            out = ""
        devs = self._parse_touch_devices(out)
        if not devs:
            try:
                out2, _, _ = self._run(f'-s {serial} shell getevent -p')
            except Exception:
                out2 = ""
            devs = self._parse_touch_devices(out2)
        return devs

    def get_touch_device(self, serial):
        """返回触摸屏设备节点（如 /dev/input/event2），找不到返回 None。"""
        devs = self._touch_devices(serial)
        return devs[0]["path"] if devs else None

    def get_touch_ranges(self, serial, touch_device=None):
        """返回触摸设备量程 (x_max, y_max)。取不到返回 (0, 0)。"""
        devs = self._touch_devices(serial)
        if not devs:
            return (0, 0)
        if touch_device:
            for d in devs:
                if d["path"] == touch_device:
                    return (d["x_max"], d["y_max"])
        return (devs[0]["x_max"], devs[0]["y_max"])

    def sendevent_touch(self, serial, touch_device, x, y, x_max, y_max,
                        screen_w=1920, screen_h=1080,
                        rotation=None):
        """直接用 sendevent 注入一次点击（比 input 快 5 倍，满足双击间隔）。

        坐标映射（实测 MXW-AN00，横屏逻辑 2400x1080，raw 量程 1079x2399）：
            逻辑(1004, 974) -> raw(105, 1003)
            即 raw_x = (dev_h - y) * x_max / dev_h
               raw_y = x * y_max / dev_w

        验证方式：对手牌区的影响与 input tap 同量级（25099 vs 34730 px），
        其余三种映射（不交换/只交换/交换+反转y）全为 0。

        物理含义：设备天然竖屏，横屏时
            横屏 x 轴 ← 竖屏 y 轴
            横屏 y 轴 ← 竖屏 x 轴（反向）
        """
        if not touch_device or x_max == 0 or y_max == 0:
            self.input_swipe(serial, x, y)
            return

        # screen_w/screen_h 传进来是**横屏逻辑尺寸**（如 2400x1080）
        dev_w, dev_h = int(screen_w), int(screen_h)
        if dev_w <= 0 or dev_h <= 0:
            dev_w, dev_h = 1920, 1080

        if rotation is None:
            rotation = 1          # 真机横屏默认 1

        if rotation in (1, 3):
            # 横屏：轴向交换，x 轴反向
            tx = int((dev_h - y) * x_max / float(dev_h))
            ty = int(x * y_max / float(dev_w))
        else:
            # 竖屏：直接按比例
            tx = int(x * x_max / float(dev_w))
            ty = int(y * y_max / float(dev_h))

        # 边界保护
        tx = max(0, min(int(x_max), tx))
        ty = max(0, min(int(y_max), ty))
        cmds = [
            f'3 57 0',
            f'3 53 {tx}',
            f'3 54 {ty}',
            f'0 0 0',
            f'3 57 4294967295',
            f'0 0 0',
        ]
        # 一次性拼成多行命令走通道（免多次 spawn）
        joined = "; ".join(f"sendevent {touch_device} {c}" for c in cmds)
        out = self.shell_channel_send(serial, joined, timeout=10)
        if out is None:
            for c in cmds:
                self._run(f'-s {serial} shell sendevent {touch_device} {c}', timeout=5)

    def send_long_press(self, serial, touch_device, x, y, x_max, y_max, duration_ms=100, screen_w=1920, screen_h=1080, display_id=None):
        if not touch_device or x_max == 0 or y_max == 0:
            self.input_swipe(serial, x, y, duration_ms, display_id)
            return
        tx = int(x * x_max / screen_w)
        ty = int(y * y_max / screen_h)
        cmds_down = [
            f'3 57 0',
            f'3 53 {tx}',
            f'3 54 {ty}',
            f'0 0 0',
        ]
        # 按下（走通道）
        joined = "; ".join(f"sendevent {touch_device} {c}" for c in cmds_down)
        out = self.shell_channel_send(serial, joined, timeout=10)
        if out is None:
            for c in cmds_down:
                self._run(f'-s {serial} shell sendevent {touch_device} {c}', timeout=5)
        time.sleep(duration_ms / 1000.0)
        cmds_up = [
            f'3 57 4294967295',
            f'0 0 0',
        ]
        joined_up = "; ".join(f"sendevent {touch_device} {c}" for c in cmds_up)
        out2 = self.shell_channel_send(serial, joined_up, timeout=10)
        if out2 is None:
            for c in cmds_up:
                self._run(f'-s {serial} shell sendevent {touch_device} {c}', timeout=5)

    def shell(self, serial, cmd_str):
        return self._run(f'-s {serial} shell {cmd_str}')
