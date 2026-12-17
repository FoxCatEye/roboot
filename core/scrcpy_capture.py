# -*- coding: utf-8 -*-
"""scrcpy 快速截图服务：后台持续拉流 H.264 解码，截图=读最新帧（~0ms）。

依赖：PyAV (av) 解码 H.264；scrcpy-server.jar (v3.1，支持 Android 14/15)。

协议（v3.x）：
    video socket: dummy(1B) → 设备名(64B) → codec名(4B "h264")
                  → width(4B BE) → height(4B BE)
                  → codec config(Annex B: 00000001 67[SPS] ... 00000001 68[PPS] ...)
                  → 帧(4B BE 长度 + H.264 数据)
    control socket: 第二条连接（触发 server 开始推流）
"""
import logging
import os
import socket
import struct
import subprocess
import threading
import time
import sys

logger = logging.getLogger(__name__)

# Windows 下隐藏 adb 调用弹出的 cmd 窗口
if sys.platform == "win32":
    _NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
else:
    _NO_WINDOW = 0

# 诊断日志：写 scrcpy 失败原因到 exe 同级 scrcpy_diag.log（frozen 环境 Python logging 不进 GUI）
def _diag(msg):
    try:
        import sys
        base = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(base, "scrcpy_diag.log"), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    except Exception:
        pass

# 延迟导入 av，避免未安装时影响主程序启动。
# 先显式把 av.libs 加入 DLL 搜索路径（frozen 环境 delvewheel patch 可能失效）。
_AV_IMPORT_ERR = None
try:
    _av_dir = os.path.dirname(os.path.abspath(__file__))
    _candidates = []
    for _base in [os.path.dirname(_av_dir), os.path.dirname(os.path.dirname(_av_dir))]:
        _candidates.append(os.path.join(_base, "av.libs"))
    try:
        import sys as _sys
        if hasattr(_sys, "_MEIPASS"):
            _candidates.append(os.path.join(_sys._MEIPASS, "av.libs"))
            _candidates.append(os.path.join(_sys._MEIPASS, "av", "libs"))
    except Exception:
        pass
    for _c in _candidates:
        if os.path.isdir(_c):
            try:
                os.add_dll_directory(_c)
            except Exception:
                pass
    import av
    _HAS_AV = True
except Exception as _e:
    _HAS_AV = False
    _AV_IMPORT_ERR = repr(_e)


class ScrcpyCapture:
    def __init__(self, adb_path, serial, jar_local, max_width=1920,
                 bitrate=2000000, display_id=0, max_fps=5):
        self.adb_path = adb_path
        self.serial = serial
        self.jar_local = jar_local
        self.jar_remote = "/data/local/tmp/scrcpy-server.jar"
        self.max_width = max_width
        self.bitrate = bitrate
        self.display_id = display_id
        # 机器人每 ~800ms 才截一次图，5fps 足够；
        # 不限帧（max_fps=0）会让设备端持续满帧编码，拖垮模拟器画面
        self.max_fps = max_fps
        self._server_proc = None
        self._video_socket = None
        self._control_socket = None
        self._thread = None
        self._lock = threading.Lock()
        self._latest = None  # BGR ndarray
        self._alive = False
        self._codec = None
        self._width = 0
        self._height = 0

    # ---- 生命周期 ----
    def start(self):
        """推送 jar、起 server、连双 socket、开始后台解码。返回是否成功。"""
        if not _HAS_AV:
            _diag(f"scrcpy 不可用：av 导入失败 {_AV_IMPORT_ERR}")
            logger.error(f"PyAV (av) 导入失败: {_AV_IMPORT_ERR}")
            return False
        try:
            if not os.path.exists(self.jar_local):
                _diag(f"scrcpy 不可用：jar 不存在 {self.jar_local}")
                return False
            if not self._push_jar():
                _diag("scrcpy 不可用：push jar 失败")
                return False
            if not self._start_server():
                _diag("scrcpy 不可用：起 server 失败")
                self.stop()  # 兜底清理：_server_proc 可能已被创建（Popen）
                return False
            # 连接/握手加重试（server 首次启动可能未就绪，等 1.5s 重连）
            connected = False
            for _try in range(3):
                if self._connect():
                    connected = True
                    break
                _diag(f"scrcpy 连接/握手失败，重试 {_try+1}/3")
                time.sleep(1.5)
            if not connected:
                _diag("scrcpy 不可用：连接/握手失败（重试3次）")
                self.stop()  # Popen 已启动但连接失败，必须清理防孤儿
                return False
            self._alive = True
            self._thread = threading.Thread(target=self._frame_loop, daemon=True)
            self._thread.start()
            # 等首帧（最多 5s）
            deadline = time.time() + 5
            while time.time() < deadline:
                with self._lock:
                    if self._latest is not None:
                        _diag(f"scrcpy 启动成功，首帧 {self._width}x{self._height}")
                        return True
                time.sleep(0.05)
            _diag("scrcpy 首帧超时（5s）")
            logger.warning("scrcpy 首帧超时（5s）")
            # 超时无帧：清理 Popen + sockets + 后台线程（防孤儿进程/线程）
            if self._latest is None:
                self.stop()
                return False
            return True
        except Exception as e:
            _diag(f"scrcpy start 异常: {e!r}")
            logger.error(f"scrcpy start 失败: {e}")
            self.stop()
            return False

    def stop(self):
        self._alive = False
        for s in (self._video_socket, self._control_socket):
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass
        self._video_socket = None
        self._control_socket = None
        if self._server_proc is not None:
            proc = self._server_proc
            self._server_proc = None
            try:
                proc.terminate()
            except Exception:
                pass
            # 等它真的死掉，避免 app_process 起在设备上残留成孤儿；
            # terminate 超时后 kill 兜底，仍超时忽略（daemon thread 会随进程退出清理）
            try:
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass

    def is_alive(self):
        return self._alive

    # ---- 截图接口 ----
    def get_frame(self):
        """返回最新 BGR ndarray 或 None。"""
        with self._lock:
            return self._latest

    def get_size(self):
        return (self._width, self._height)

    # ---- 内部 ----
    def _adb(self, *args, timeout=20):
        try:
            r = subprocess.run([self.adb_path, "-s", self.serial] + list(args),
                               capture_output=True, timeout=timeout,
                               creationflags=_NO_WINDOW)
            return r.returncode
        except Exception:
            return -1

    def _push_jar(self):
        if not os.path.exists(self.jar_local):
            logger.error(f"scrcpy-server.jar 不存在: {self.jar_local}")
            return False
        return self._adb("push", self.jar_local, self.jar_remote) == 0

    def _start_server(self):
        # 先清理设备端残留的 scrcpy server（避免 abstract socket 冲突）
        self._adb("shell", "pkill", "-f", "com.genymobile.scrcpy.Server", timeout=10)
        time.sleep(0.3)
        server_cmd = [
            "CLASSPATH=%s" % self.jar_remote, "app_process", "/",
            "com.genymobile.scrcpy.Server",
            "3.1", "log_level=info", "max_size=%d" % self.max_width,
            "video_bit_rate=%d" % self.bitrate, "max_fps=%d" % self.max_fps,
            "tunnel_forward=true", "send_frame_meta=false", "control=true",
            "display_id=%d" % self.display_id, "show_touches=false", "stay_awake=false",
            "power_off_on_close=false", "clipboard_autosync=false",
            "downsize_on_error=true", "cleanup=true", "power_on=true",
            "audio=false", "video_codec=h264", "video_source=display",
        ]
        try:
            self._server_proc = subprocess.Popen(
                [self.adb_path, "-s", self.serial, "shell"] + server_cmd,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=_NO_WINDOW)
            time.sleep(1.5)
            return True
        except Exception as e:
            logger.error(f"scrcpy server 启动失败: {e}")
            return False

    def _connect(self):
        # 两个独立端口 forward 到同一 abstract socket
        import random
        base = random.randint(27000, 28000)
        p1, p2 = base, base + 1
        if self._adb("forward", "tcp:%d" % p1, "localabstract:scrcpy") != 0:
            return False
        if self._adb("forward", "tcp:%d" % p2, "localabstract:scrcpy") != 0:
            self._adb("forward", "--remove", "tcp:%d" % p1)
            return False
        self._fwd_ports = (p1, p2)
        try:
            self._video_socket = socket.create_connection(("127.0.0.1", p1), timeout=5)
            self._video_socket.settimeout(5)
            self._control_socket = socket.create_connection(("127.0.0.1", p2), timeout=5)
            self._control_socket.settimeout(5)
        except Exception as e:
            logger.error(f"scrcpy socket 连接失败: {e}")
            self._cleanup_connect()
            return False

        # 握手
        try:
            self._recv_exact(1)          # dummy
            self._recv_exact(64)         # 设备名
            codec_name = self._recv_exact(4).decode("ascii", errors="replace")
            w = struct.unpack(">I", self._recv_exact(4))[0]
            h = struct.unpack(">I", self._recv_exact(4))[0]
            self._width, self._height = w, h
            logger.info(f"scrcpy 握手成功: codec={codec_name} {w}x{h}")
            # 读 codec config（Annex B：SPS + PPS）
            self._codec = av.CodecContext.create("h264", "r")
            self._read_config()
            return True
        except Exception as e:
            # **不要用 ERROR**（用户 12-17）：切换绑定设备/重连时，
            # 旧的 scrcpy 会话正在关闭、adb forward 还没重建，
            # 第一次握手常会拿到 "video socket 关闭"，紧接着重试就成功
            # （实测 18:24:33 失败 → 18:24:35 成功）。
            # 打成 ERROR 会让人以为程序崩了。真正 3 次都失败时，
            # 调用方会打 "scrcpy 不可用：连接/握手失败（重试3次）"（ERROR）。
            logger.warning(f"scrcpy 握手失败（会自动重试）: {e}")
            self._cleanup_connect()
            return False

    def _cleanup_connect(self):
        """连接失败时清理 socket 和 forward 端口，避免重试残留。"""
        for s in (self._video_socket, self._control_socket):
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass
        self._video_socket = None
        self._control_socket = None
        for p in getattr(self, "_fwd_ports", ()) or ():
            try:
                self._adb("forward", "--remove", "tcp:%d" % p, timeout=10)
            except Exception:
                pass
        self._fwd_ports = None

    def _recv_exact(self, n):
        s = self._video_socket
        data = b""
        while len(data) < n:
            c = s.recv(n - len(data))
            if not c:
                raise ConnectionError("video socket 关闭")
            data += c
        return data

    def _read_config(self):
        """读取 codec config（SPS/PPS，Annex B 裸流），喂给解码器。

        由于 sendFrameMeta=false，视频流无长度前缀，是连续 Annex B 裸流，
        直接把原始字节交给 FFmpeg 解析器（它会自己分割 NAL）。
        """
        buf = b""
        deadline = time.time() + 3
        while time.time() < deadline:
            try:
                c = self._video_socket.recv(8192)
                if not c:
                    break
                buf += c
                # 收到 SPS(0x67) 和 PPS(0x68) 即可开始
                if b"\x00\x00\x00\x01\x67" in buf and b"\x00\x00\x00\x01\x68" in buf:
                    break
            except socket.timeout:
                break
        if buf:
            try:
                for pkt in self._codec.parse(buf):
                    self._codec.decode(pkt)
            except Exception:
                pass

    def _frame_loop(self):
        """后台读帧循环：读裸 Annex B H.264 字节流，交给 FFmpeg 解析器，解码后缓存最新帧。"""
        codec = self._codec
        while self._alive:
            try:
                data = self._video_socket.recv(65536)
                if not data:
                    time.sleep(0.005)
                    continue
                for pkt in codec.parse(data):
                    for frame in codec.decode(pkt):
                        arr = frame.to_ndarray(format="bgr24")
                        with self._lock:
                            self._latest = arr
            except socket.timeout:
                continue
            except (ConnectionError, OSError) as e:
                _diag(f"scrcpy 帧循环断开（{self.serial}）: {e!r}")
                self._alive = False
                break
            except Exception as e:
                _diag(f"scrcpy 帧循环异常（{self.serial}）: {e!r}")
                # 通用异常也置 _alive=False 并退出，避免持续异常（如 SPS/PPS 缺失
                # 导致 codec.parse/decode 反复报错）造成 100ms/sleep 的 busy-loop。
                # 上层 ScreenshotService 检测到 scrcpy 死亡后会走 raw 回退路径。
                self._alive = False
                break
