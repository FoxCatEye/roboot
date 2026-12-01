# -*- coding: utf-8 -*-
"""抓帧工具（参谋模式专用，只读，不做任何输入注入）。

背景：项目内 adb_wrapper.get_app_display_id() 在多屏 MuMu 上返回 0 或 6，
是 `input` 用的 displayId，但 `screencap -d` 需要的是 SurfaceFlinger 的
uniqueId（一串大数）。因此这里绕开项目封装，直接用 adb exec-out 抓帧。

用法:
    python capture.py                 # 抓 左1(16736) 和 右2(16832)
    python capture.py 16736           # 只抓指定端口
    python capture.py --one 16832     # 同上
"""
import os
import sys
import struct
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(HERE, "shots")
PY = r".\.python\python.exe"

# adb 可执行文件：项目配置里读不到就退回 PATH
def _adb_path():
    try:
        sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
        from core.config import get  # 项目自带配置读取
        p = get("mumu.adb_path")
        if p and os.path.exists(p):
            return p
    except Exception:
        pass
    return "adb"

ADB = _adb_path()
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# 端口 -> (标签, 是否已知 game 的 SurfaceFlinger uniqueId)
TARGETS = {
    16736: "左1_荣昌2人_566218",
    16832: "右2_荣昌幺鸡变4人_766868",
}


def _run(cmd, timeout=20):
    """跑一条命令，返回 stdout bytes。列表参数避免 shell 注入。"""
    try:
        r = subprocess.run(cmd, shell=False, capture_output=True,
                           timeout=timeout, creationflags=NO_WINDOW)
        return r.stdout
    except Exception as e:
        print("  [!] %s: %s" % (" ".join(str(c) for c in cmd[:4]), e))
        return b""


def png_raw(serial, display_unique=None):
    """抓一帧 PNG。display_unique 传 SurfaceFlinger uniqueId 或 None。"""
    args = [ADB, "-s", serial, "exec-out", "screencap"]
    if display_unique is not None:
        args += ["-d", str(display_unique)]
    args.append("-p")
    out = _run(args, timeout=25)
    if out and out[:8] == b"\x89PNG\r\n\x1a\n":
        return out
    return None


def raw_frame(serial):
    """无 -p 的原始像素：省掉设备端 PNG 编码，返回 (w,h,pixels)。"""
    out = _run([ADB, "-s", serial, "exec-out", "screencap"], timeout=25)
    if len(out) < 16:
        return None
    w, h, fmt = struct.unpack_from("<III", out, 0)
    return w, h, out[16:]


def list_displays(serial):
    """返回 [(displayId, uniqueId, 名称)]，用于诊断多屏机型。"""
    out = _run([ADB, "-s", serial, "shell", "dumpsys", "SurfaceFlinger",
                "--display-id"], timeout=20).decode("utf-8", "ignore")
    res = []
    for line in out.splitlines():
        if "Display" in line and ":" in line:
            res.append(line.strip())
    return res


def grab(port, tag=None):
    """抓指定端口的最新帧，返回 (png_bytes, 文件名, 尺寸)。"""
    os.makedirs(SHOTS, exist_ok=True)
    serial = "127.0.0.1:%d" % port
    ok = _run([ADB, "connect", serial], timeout=15)
    print("connect %s: %s" % (serial, ok.decode("utf-8", "ignore").strip()))

    tag = tag or TARGETS.get(port, "emu_%d" % port)
    png = png_raw(serial)
    note = "exec-out screencap -p (无 display 参数)"
    if png is None:
        # 单屏无效时，尝试从 SurfaceFlinger 列表里挑出 non-default 的 uniqueId
        print("  默认抓帧失败，尝试枚举 display...")
        for d in list_displays(serial):
            print("    ", d)
        png = png_raw(serial)
    if png is None:
        print("  [!] %d 抓帧失败" % port)
        return None
    path = os.path.join(SHOTS, "now_%d.png" % port)
    with open(path, "wb") as f:
        f.write(png)
    # 用 cv2 确认尺寸
    try:
        import cv2
        im = cv2.imdecode(png, cv2.IMREAD_COLOR)
        w, h = im.shape[1], im.shape[0]
    except Exception:
        w = h = -1
    print("  OK %dx%d  %s  <- %s" % (w, h, os.path.basename(path), note))
    return path


def main():
    ports = [int(a) for a in sys.argv[1:] if a.isdigit()]
    if not ports:
        ports = sorted(TARGETS)
    for p in ports:
        grab(p)


if __name__ == "__main__":
    main()
