import subprocess
import os
import time
import logging
import cv2
from core.img_utils import imread

logger = logging.getLogger(__name__)

# 隐藏 Windows 下子进程的控制台黑窗（用户 11-16）
import sys as _sys
_NW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if _sys.platform == "win32" else 0


class ScreenshotService:
    def __init__(self, adb_wrapper, cache_dir="screenshots", mumu_manager_path=None):
        self.adb = adb_wrapper
        self.mumu_manager_path = mumu_manager_path
        try:
            os.makedirs(cache_dir, exist_ok=True)
            self.cache_dir = cache_dir
        except PermissionError:
            import tempfile
            self.cache_dir = tempfile.gettempdir()
        self._clean_old_screenshots()
        self._phys_display_cache = {}
        self._frame_cache = {}  # serial -> {"hash": int, "path": str, "ts": float}
        self._scrcpy_captures = {}  # serial -> ScrcpyCapture
        self._scrcpy_enabled = self._load_scrcpy_enabled()
        self._scrcpy_starting = set()  # 正在后台启动的 serial
        self._log_cb = None  # 日志回调（写入 GUI 执行日志）
        import threading as _th
        self._scrcpy_lock = _th.Lock()
        # 运行期清理节流状态（见 _maybe_clean）
        self._shot_counter = 0
        self._last_clean_ts = time.time()

    def set_log_callback(self, cb):
        """设置日志回调，scrcpy 状态变化时写入执行日志。"""
        self._log_cb = cb

    @staticmethod
    def _load_scrcpy_enabled():
        try:
            from config.app_config import get
            v = get("screenshot.use_scrcpy")
            return True if v is None else bool(v)
        except Exception:
            return True

    def _diag(self, msg):
        """写诊断到 exe 同级 scrcpy_diag.log（frozen 环境 Python logging 不进 GUI）。"""
        try:
            import sys
            base = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            with open(os.path.join(base, "scrcpy_diag.log"), "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
        except Exception:
            pass

    def prewarm(self, serial):
        """模拟器连接后预热 scrcpy 拉流（后台启动，立即返回不阻塞）。
        首次截图时若已完成则秒回帧；若仍在启动则本次回退 raw。"""
        if not self._scrcpy_enabled:
            return
        try:
            if getattr(self, "_scrcpy_starting", set()) and serial in self._scrcpy_starting:
                return  # 已在启动中
            if self._scrcpy_captures.get(serial) is not None:
                return  # 已预热
            import threading as _th
            if not hasattr(self, "_scrcpy_starting"):
                self._scrcpy_starting = set()
            self._scrcpy_starting.add(serial)
            _th.Thread(target=self._prewarm_worker, args=(serial,), daemon=True).start()
        except Exception:
            pass

    def _prewarm_worker(self, serial):
        """后台线程：执行 scrcpy 启动（直接走 _do，跳过非阻塞守卫），结束后清 starting 标记。"""
        try:
            with self._scrcpy_lock:
                self._do_get_scrcpy_capture(serial)
        finally:
            try:
                self._scrcpy_starting.discard(serial)
            except Exception:
                pass

    def scrcpy_connected(self, serial) -> bool:
        """该 serial 的 scrcpy 拉流是否存活（识别方式连接状态用）。"""
        cap = self._scrcpy_captures.get(serial)
        return bool(cap is not None and cap.is_alive())

    def scrcpy_disconnect(self, serial) -> bool:
        """关闭某 serial 的 scrcpy 拉流（识别方式切换/手动断开用）。"""
        cap = self._scrcpy_captures.pop(serial, None)
        if cap is not None:
            try:
                cap.stop()
            except Exception:
                pass
            logger.info("[scrcpy] 已断开：%s", serial)
            return True
        return False

    def _get_scrcpy_capture(self, serial):
        """按需启动某 serial 的 scrcpy 拉流。非阻塞：若另一线程正在启动则返回 None（回退 raw）。"""
        if not self._scrcpy_enabled:
            return None
        # 有可用缓存 → 直接返回
        cap = self._scrcpy_captures.get(serial)
        if cap is not None and cap.is_alive():
            return cap
        # 另一线程正在启动（prewarm 后台）→ 不等待，本次返回 None 走 raw
        starting = getattr(self, "_scrcpy_starting", set()) or set()
        if serial in starting:
            return None
        # 尝试加锁启动（避免并发重复创建）
        acquired = self._scrcpy_lock.acquire(timeout=0.05)
        if not acquired:
            return None
        try:
            return self._do_get_scrcpy_capture(serial)
        finally:
            self._scrcpy_lock.release()

    def _do_get_scrcpy_capture(self, serial):
        """实际创建 scrcpy 拉流（调用方需已持锁）。"""
        cap = self._scrcpy_captures.get(serial)
        if cap is not None and cap.is_alive():
            return cap
        if cap is not None:
            # 有缓存 cap 但已死 → 记录原因（frame_loop 的 _alive 被置 False）
            self._diag(f"scrcpy 缓存 cap 已死（is_alive=False），重建中")
        try:
            from core.scrcpy_capture import ScrcpyCapture
            jar = self._resolve_scrcpy_jar()
            if not jar:
                self._diag(f"scrcpy 不可用：未找到 scrcpy-server.jar")
                return None
            # 解析游戏实际所在 display_id（多显示模拟器游戏可能在 display>0，如 16832→display 9）
            did = self._get_game_display_id(serial)
            cap = ScrcpyCapture(self.adb.adb_path, serial, jar, display_id=did)
            if cap.start():
                self._scrcpy_captures[serial] = cap
                # 提示 scrcpy 已就绪（写入执行日志，深绿色）
                try:
                    if self._log_cb:
                        self._log_cb(f"scrcpy 快速截图已就绪（{serial}）", "scrcpy")
                except Exception:
                    pass
                return cap
            cap.stop()
            self._diag("scrcpy 不可用：start() 返回 False（详见上方 scrcpy 行）")
            # 就绪失败 → 提示回退 raw（黄色警告）
            try:
                if self._log_cb:
                    self._log_cb(f"scrcpy 启动失败（{serial}），回退 raw 截图", "warn")
            except Exception:
                pass
            return None
        except Exception as e:
            self._diag(f"scrcpy 不可用：异常 {e!r}")
            logger.warning(f"scrcpy 截图不可用（回退 raw）: {e}")
            return None

    def _get_game_display_id(self, serial, package="com.zs.spotred"):
        """解析游戏 app 所在 display_id（dumpsys 慢，缓存 60s）。"""
        now = time.time()
        c = getattr(self, "_game_display_cache", {}).get(serial)
        if c and now - c[1] < 60:
            return c[0]
        did = 0
        try:
            did = int(self.adb.get_app_display_id(serial, package) or 0)
        except Exception:
            did = 0
        if not hasattr(self, "_game_display_cache"):
            self._game_display_cache = {}
        self._game_display_cache[serial] = (did, now)
        return did

    def _resolve_scrcpy_jar(self):
        """定位 scrcpy-server.jar（开发环境/打包环境）。"""
        import sys
        candidates = []
        # 打包后：exe 同级目录
        if getattr(sys, 'frozen', False):
            candidates.append(os.path.join(os.path.dirname(sys.executable), "scrcpy-server.jar"))
        # 开发环境：项目根目录
        candidates.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scrcpy-server.jar"))
        # _MEIPASS 打包资源
        try:
            candidates.append(os.path.join(sys._MEIPASS, "scrcpy-server.jar"))
        except Exception:
            pass
        for p in candidates:
            if os.path.exists(p):
                return p
        return None

    @staticmethod
    def _dhash(bgr, size=8):
        """差值感知哈希：把图缩到 (size+1)x size 灰度，比较相邻列亮度，得 size*size 位。"""
        import cv2
        import numpy as np
        g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        g = cv2.resize(g, (size + 1, size))
        bits = 0
        for r in range(size):
            for c in range(size):
                bits = (bits << 1) | (1 if g[r, c] > g[r, c + 1] else 0)
        return bits

    def is_frame_changed(self, serial, bgr, max_age=2.0):
        """判断当前帧相对该 serial 上次截图是否变化。返回 (changed, cached_path)。

        若在 max_age 秒内且哈希相同，返回 (False, 上次路径) 供复用；否则 (True, None)。
        """
        import time as _t
        cached = self._frame_cache.get(serial)
        if not cached:
            return True, None
        if _t.time() - cached["ts"] > max_age:
            return True, None
        h = self._dhash(bgr)
        if h == cached["hash"]:
            return False, cached["path"]
        return True, None

    def _clean_old_screenshots(self, max_files=20, max_age_sec=300):
        """清理截图缓存。

        两重策略（任一满足就删）：
          1) 数量：只保留最新 max_files 张
          2) 时间：删除超过 max_age_sec 秒（默认 5 分钟）的旧文件

        **必须在运行期间定期调用**（见 _maybe_clean）。
        只在 __init__ 调一次的话，截图会在运行中无限堆积——
        实测跑一上午就堆到 1190 个文件 / 544 MB，既占空间也让
        「按 mtime 排序取最新截图」之类的调试脚本变慢。

        max_files 从 5 提到 20：两个机器人并发截图、以及「提取模版」
        预览都会同时持有截图，保留太少容易把别人刚生成的文件删掉。
        """
        try:
            now = time.time()
            files = [f for f in os.listdir(self.cache_dir)
                     if f.endswith((".png", ".jpg"))]
            if files:
                # 按修改时间从新到旧
                files.sort(
                    key=lambda f: os.path.getmtime(os.path.join(self.cache_dir, f)),
                    reverse=True)
                for idx, f in enumerate(files):
                    fp = os.path.join(self.cache_dir, f)
                    try:
                        too_many = idx >= max_files
                        too_old = (now - os.path.getmtime(fp)) > max_age_sec
                        if too_many or too_old:
                            os.remove(fp)
                    except Exception:
                        # 文件被占用（Windows 上机器人正在读）时跳过，下次再清
                        pass
            # 同步清理 crops/ 子目录（模板裁剪预览，走查报告 TODO）
            crops_dir = os.path.join(self.cache_dir, "crops")
            if os.path.isdir(crops_dir):
                for f in os.listdir(crops_dir):
                    fp = os.path.join(crops_dir, f)
                    if os.path.isfile(fp):
                        try:
                            os.remove(fp)
                        except Exception:
                            pass
        except Exception:
            pass

    def _maybe_clean(self):
        """运行期定期清理截图缓存（带节流）。

        每 50 次截图、或距上次清理满 30 秒，才真正扫一次目录，
        避免每次截图都 os.listdir 拖慢主循环。
        """
        self._shot_counter += 1
        now = time.time()
        if self._shot_counter < 50 and (now - self._last_clean_ts) < 30.0:
            return
        self._shot_counter = 0
        self._last_clean_ts = now
        self._clean_old_screenshots()

    def _get_phys_displays(self, serial):
        now = time.time()
        cached = self._phys_display_cache.get(serial)
        if cached and now - cached["time"] < 30:
            return cached["ids"]
        ids = self.adb.get_physical_display_ids(serial)
        self._phys_display_cache[serial] = {"ids": ids, "time": now}
        return ids

    # 归一化目标尺寸：与模拟器截图一致（模板按这个尺寸截的）
    NORMALIZED_SIZE = (1920, 888)

    def _normalize_frame(self, frame):
        """【已弃用】保留定义仅为兼容，实际不再调用。

        用户决定：真机分辨率不需要归一化，直接用原始帧。
        区域配置改按各设备的**实际截图分辨率**分别校准。

        把 scrcpy 帧缩放到 NORMALIZED_SIZE，让不同设备截图规格统一。

        **直接拉伸**（不是等比缩放+裁剪）：实测真机 2400x1080
        · 等比缩放 + 居中裁剪 → 首选 10/14
        · 直接拉伸到 1920x888  → 首选 13/14（最优）

        原因是模拟器截图本身就是 1920x888，其"应用区"宽高比与整屏不同；
        直接拉伸等价于模拟器渲染时的轻微横向压缩，反而与模板更接近。

        已是 1920x888 的帧原样返回，不做二次编码，避免画质劣化。
        """
        try:
            if frame is None:
                return frame
            import cv2
            h, w = frame.shape[:2]
            tw, th = self.NORMALIZED_SIZE
            if w == tw and h == th:
                return frame
            resized = cv2.resize(frame, (tw, th), interpolation=cv2.INTER_AREA)
            self._diag("截图归一化: %dx%d -> %dx%d (拉伸)" % (w, h, tw, th))
            return resized
        except Exception as e:
            self._diag("截图归一化异常: %r" % (e,))
            return frame

    def take_screenshot(self, serial, display_id=None, emulator_index=None):
        # 运行期清理缓存（内部带节流，约每 30 秒或 50 张才真正扫一次目录）
        try:
            self._maybe_clean()
        except Exception:
            pass
        cache_name = serial.replace(":", "_").replace(".", "_")
        # 用 JPEG 而非 PNG：编码 CPU 开销只有 PNG 的 1/5~1/10，
        # 避免频繁截图把 CPU 吃满导致模拟器掉帧
        local_path = os.path.join(self.cache_dir,
                                  f"{cache_name}_{int(time.time() * 1000)}.jpg")
        remote = "/sdcard/shot.png"

        # 0) 无条件优先 scrcpy：后台持续拉流，截图=读最新帧写 PNG（~0ms 采集）。
        #    scrcpy 抓 display 0 主屏，与物理显示数无关，所有模拟器都可用。
        cap = self._get_scrcpy_capture(serial)
        if cap is not None:
            frame = cap.get_frame()
            if frame is not None:
                try:
                    # **不做归一化**：真机直接用 scrcpy 原始帧。
                    from core.img_utils import imwrite as _imwrite
                    if _imwrite(local_path, frame,
                                [int(cv2.IMWRITE_JPEG_QUALITY), 92]):
                        self._frame_cache[serial] = {
                            "hash": self._dhash(frame), "path": local_path,
                            "ts": time.time(),
                        }
                        logger.info(f"Screenshot (scrcpy): {local_path}")
                        return local_path
                    self._diag(f"scrcpy imwrite 返回 False（{serial}），回退 raw")
                except Exception as e:
                    self._diag(f"scrcpy imwrite 异常（{serial}）: {e!r}")
                    logger.warning(f"scrcpy frame write failed: {e}")
            else:
                # 偶发无帧：本次回退 raw，但不销毁 cap（下次截图仍可复用，避免反复重建）
                self._diag(f"scrcpy 无帧（{serial}，本次回退 raw，保留 cap 供复用）")

        phys_displays = self._get_phys_displays(serial)

        if len(phys_displays) <= 1:
            # 1) 退回 raw 截图（无设备端 PNG 编码，最快），本地解码 RGBA→BGR 写 PNG
            raw = self.adb.screenshot_raw(serial)
            if raw is not None:
                w, h, fmt, pixels = raw
                import numpy as np
                bpp = 4  # RGBA_8888 / RGBX_8888
                expect = w * h * bpp
                if len(pixels) >= expect:
                    try:
                        arr = np.frombuffer(pixels[:expect], dtype=np.uint8).reshape(h, w, bpp)
                        if fmt == 1:  # RGBA_8888
                            bgr = cv2.cvtColor(arr, cv2.COLOR_RGBA2BGR)
                        elif fmt == 2:  # RGBX_8888
                            bgr = cv2.cvtColor(arr, cv2.COLOR_RGBA2BGR)
                        else:
                            bgr = cv2.cvtColor(arr, cv2.COLOR_RGBA2BGR)
                        from core.img_utils import imwrite as _imwrite2
                        if _imwrite2(local_path, bgr,
                                     [int(cv2.IMWRITE_JPEG_QUALITY), 92]):
                            self._frame_cache[serial] = {
                                "hash": self._dhash(bgr), "path": local_path,
                                "ts": time.time(),
                            }
                            logger.info(f"Screenshot (raw): {local_path}")
                            return local_path
                    except Exception as e:
                        logger.warning(f"raw screenshot decode failed: {e}")
            # 2) 退回 exec-out -p（单命令 PNG）
            data = self.adb.screenshot_exec_out(serial)
            if data and len(data) > 1000:
                try:
                    with open(local_path, "wb") as f:
                        f.write(data)
                    logger.info(f"Screenshot (exec-out): {local_path}")
                    return local_path
                except Exception:
                    pass
            # 3) 退回 screencap 存盘 + pull
            ok = self.adb.screenshot(serial, remote, None)
            if ok:
                ok = self.adb.pull(serial, remote, local_path)
            if ok and os.path.exists(local_path) and os.path.getsize(local_path) > 1000:
                logger.info(f"Screenshot (adb default): {local_path}")
                return local_path
            return self._fallback_screenshot(serial, local_path, emulator_index)

        # 注意：这里不要写 import cv2。函数里任何位置的 import 都会让 cv2
        # 在整个函数内被判定成局部变量，导致前面（scrcpy 快速路径）用 cv2 时
        # 抛 UnboundLocalError: local variable 'cv2' referenced before assignment。
        # 模块顶部（第 5 行）已经 import cv2 了。
        best_path = None
        best_score = -1

        for disp in phys_displays:
            phys_id = disp["phys_id"]
            shot_remote = f"/sdcard/shot_{disp['hwc_id']}.png"
            ok = self.adb.screenshot(serial, shot_remote, phys_id)
            if not ok:
                continue
            tmp_local = os.path.join(self.cache_dir, f"{cache_name}_tmp_{disp['hwc_id']}.png")
            ok = self.adb.pull(serial, shot_remote, tmp_local)
            if not ok or not os.path.exists(tmp_local) or os.path.getsize(tmp_local) < 1000:
                continue
            img = imread(tmp_local)
            if img is None:
                continue
            mean_val = img.mean()
            if mean_val < 1:
                continue
            score = mean_val
            if score > best_score:
                best_score = score
                if best_path and os.path.exists(best_path):
                    try:
                        os.remove(best_path)
                    except Exception:
                        pass
                os.rename(tmp_local, local_path)
                best_path = local_path
            else:
                try:
                    os.remove(tmp_local)
                except Exception:
                    pass

        if best_path and os.path.exists(best_path):
            logger.info(f"Screenshot (adb phys display, best score={best_score:.1f}): {best_path}")
            return best_path

        return self._fallback_screenshot(serial, local_path, emulator_index)

    def _fallback_screenshot(self, serial, local_path, emulator_index=None):
        logger.warning("physical display screenshot failed, trying exec-out")
        data = self.adb.screenshot_exec_out(serial)
        if data and len(data) > 1000:
            with open(local_path, "wb") as f:
                f.write(data)
            logger.info(f"Screenshot (exec-out): {local_path}")
            return local_path

        if self.mumu_manager_path and emulator_index is not None:
            logger.warning("all ADB methods failed, trying MuMu manager screenshot")
            return self._mumu_screenshot(serial, emulator_index, local_path)

        logger.error(f"All screenshot methods failed for {serial}")
        return None

    def _mumu_screenshot(self, serial, emulator_index, local_path):
        try:
            cmd = f'"{self.mumu_manager_path}" control -v {emulator_index} tool func --name screenshot'
            r = subprocess.run(cmd, shell=True, capture_output=True, timeout=10,
                               creationflags=_NW)
            if r.returncode != 0:
                logger.warning(f"MuMu screenshot command failed for index {emulator_index}")
                return None

            time.sleep(0.5)

            out, _, _ = self.adb._run(f'-s {serial} shell ls -t /sdcard/Screenshots/MuMu-*.png')
            if not out.strip():
                logger.warning("No MuMu screenshot files found")
                return None

            latest_remote = out.strip().split("\n")[0].strip()
            ok = self.adb.pull(serial, latest_remote, local_path)
            if ok and os.path.exists(local_path) and os.path.getsize(local_path) > 1000:
                logger.info(f"Screenshot (MuMu fallback): {local_path}")
                self.adb._run(f'-s {serial} shell rm "{latest_remote}"')
                return local_path
        except Exception as e:
            logger.error(f"MuMu screenshot error: {e}")
        return None

    def take_screenshot_bytes(self, serial, display_id=None):
        path = self.take_screenshot(serial, display_id)
        if path and os.path.exists(path):
            with open(path, "rb") as f:
                return f.read()
        return None
