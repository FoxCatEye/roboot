import json
import os
import sys
import threading


def _get_app_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


_BASE_DIR = _get_app_dir()


def _get_config_path():
    # 允许用环境变量指定配置文件（测试隔离用，避免误改用户真实配置）
    override = os.environ.get("APP_CONFIG_PATH")
    if override:
        return os.path.abspath(override)
    if getattr(sys, 'frozen', False):
        # 用户配置始终存于 exe 同级目录 config/app_config.json（随版本迁移）。
        # 首次启动（该文件尚不存在）时，从打包资源里复制默认值过去。
        # PyInstaller onedir 模式下 sys._MEIPASS 可能指向 _internal/ 或未设置，
        # 用候选路径列表 + 存在性检查兜底。
        local = os.path.join(_BASE_DIR, "config", "app_config.json")
        if not os.path.exists(local):
            try:
                os.makedirs(os.path.dirname(local), exist_ok=True)
                candidates = []
                meipass = getattr(sys, '_MEIPASS', None)
                if meipass:
                    candidates.append(os.path.join(meipass, "config", "app_config.json"))
                    candidates.append(os.path.join(meipass, "_internal", "config", "app_config.json"))
                exe_dir = os.path.dirname(sys.executable)
                candidates.append(os.path.join(exe_dir, "config", "app_config.json"))
                candidates.append(os.path.join(exe_dir, "_internal", "config", "app_config.json"))
                for bundled in candidates:
                    if os.path.exists(bundled):
                        with open(bundled, "r", encoding="utf-8-sig") as src:
                            data = src.read()
                        with open(local, "w", encoding="utf-8") as dst:
                            dst.write(data)
                        break
            except Exception:
                pass
        return local
    return os.path.join(_BASE_DIR, "config", "app_config.json")


_CONFIG_PATH = _get_config_path()

_lock = threading.RLock()  # RLock：set_val 内部会再次调用 _load（也拿锁），需可重入
_cache = None
_cache_mtime = None


def _file_mtime():
    try:
        return os.path.getmtime(_CONFIG_PATH)
    except OSError:
        return None


def _load():
    """加载配置。

    缓存命中直接返回；但会校验文件 mtime——若磁盘上的配置文件被其它进程
    （如调试脚本、另一个实例）改过，就重新读取，避免用旧缓存把别人的改动覆盖掉。
    文件不存在或 JSON 损坏时回退空 dict，不抛异常。
    """
    global _cache, _cache_mtime
    with _lock:
        mtime = _file_mtime()
        if _cache is not None and mtime == _cache_mtime:
            return _cache
        try:
            with open(_CONFIG_PATH, "r", encoding="utf-8-sig") as f:
                _cache = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            _cache = {}
        _cache_mtime = mtime
        return _cache

def get(key, default=None):
    cfg = _load()
    parts = key.split(".")
    val = cfg
    for p in parts:
        if isinstance(val, dict) and p in val:
            val = val[p]
        else:
            return default
    return val

def set_val(key, value):
    with _lock:
        cfg = _load()
        parts = key.split(".")
        for p in parts[:-1]:
            if p not in cfg:
                cfg[p] = {}
            cfg = cfg[p]
        cfg[parts[-1]] = value
    save()

def save():
    """原子写：先写 .tmp 再 os.replace，避免写一半被杀导致 JSON 损坏。"""
    with _lock:
        data = _load()
        tmp = _CONFIG_PATH + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            os.replace(tmp, _CONFIG_PATH)
            global _cache_mtime
            _cache_mtime = _file_mtime()
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass
            raise

def base_dir():
    return _BASE_DIR

def full_path(rel):
    return os.path.join(_BASE_DIR, rel.replace("/", os.sep))
