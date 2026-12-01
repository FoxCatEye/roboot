import os
import json
import logging
import time
import re
import unicodedata

logger = logging.getLogger(__name__)

CATEGORY1_CN = ["公共", "麻将", "长牌", "扑克"]
CATEGORY1_EN = ["common", "mahjong", "changpai", "poker"]

CATEGORY1_CN2EN = dict(zip(CATEGORY1_CN, CATEGORY1_EN))
CATEGORY1_EN2CN = dict(zip(CATEGORY1_EN, CATEGORY1_CN))

CATEGORY2_CN_MAP = {
    "公共": ["公共"],
    "麻将": ["荣昌麻将", "綦江麻将", "血战麻将", "荣昌幺鸡变", "血战幺鸡麻将", "幺鸡麻将", "宜宾麻将"],
    "长牌": ["幺地人"],
    "扑克": ["斗地主", "跑得快"],
}

CATEGORY2_EN_MAP = {
    "公共": ["common"],
    "麻将": ["rongchang_mahjong", "qijiang_mahjong", "xuezhan_mahjong", "rongchang_yaoji",
            "xuezhan_yaoji_mahjong", "yaoji_mahjong", "yibin_mahjong"],
    "长牌": ["yaodiren"],
    "扑克": ["doudizhu", "paodekuai"],
}

_CN2EN = {}
_EN2CN = {}
for c1_cn, c2_list_cn in CATEGORY2_CN_MAP.items():
    c2_list_en = CATEGORY2_EN_MAP.get(c1_cn, [])
    for cn, en in zip(c2_list_cn, c2_list_en):
        _CN2EN[cn] = en
        _EN2CN[en] = cn


_PINYIN_TABLE = {}

def _load_pinyin_table():
    global _PINYIN_TABLE
    if _PINYIN_TABLE:
        return _PINYIN_TABLE
    try:
        import importlib.util
        spec = importlib.util.find_spec("pypinyin")
        if spec is not None:
            return None
    except Exception:
        pass

    table_path = os.path.join(os.path.dirname(__file__), "..", "data", "pinyin_table.json")
    table_path = os.path.abspath(table_path)
    if os.path.exists(table_path):
        try:
            with open(table_path, "r", encoding="utf-8") as f:
                _PINYIN_TABLE = json.load(f)
        except Exception:
            _PINYIN_TABLE = {}
    return _PINYIN_TABLE


def _cn_to_pinyin(text):
    try:
        from pypinyin import lazy_pinyin, Style
        parts = lazy_pinyin(text, style=Style.NORMAL)
        result = "_".join(parts)
        result = re.sub(r'[^a-zA-Z0-9_]', '', result)
        result = re.sub(r'_+', '_', result).strip('_')
        return result.lower()
    except ImportError:
        pass

    table = _load_pinyin_table()
    if table:
        parts = []
        for ch in text:
            p = table.get(ch)
            if p:
                parts.append(p)
            elif ch.isascii() and ch.isalnum():
                parts.append(ch.lower())
        result = "_".join(parts)
        result = re.sub(r'[^a-zA-Z0-9_]', '', result)
        result = re.sub(r'_+', '_', result).strip('_')
        return result.lower()

    result = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    result = re.sub(r'[^a-zA-Z0-9_]', '_', result)
    result = re.sub(r'_+', '_', result).strip('_')
    return result.lower() if result else "item"


def cn_to_en_dir(cn_name):
    if cn_name in _CN2EN:
        return _CN2EN[cn_name]
    if cn_name in CATEGORY1_CN2EN:
        return CATEGORY1_CN2EN[cn_name]
    return _cn_to_pinyin(cn_name)


def cat1_cn2en(cn):
    return CATEGORY1_CN2EN.get(cn, cn_to_en_dir(cn))


def cat1_en2cn(en):
    if en in CATEGORY1_EN2CN:
        return CATEGORY1_EN2CN[en]
    return en


def cat2_cn2en(cn):
    return _CN2EN.get(cn, cn_to_en_dir(cn))


def cat2_en2cn(en):
    if en in _EN2CN:
        return _EN2CN[en]
    return en


def cat3_cn2en(cn):
    return cn_to_en_dir(cn)


def cat4_cn2en(cn):
    return cn_to_en_dir(cn)


CATEGORY1 = CATEGORY1_CN


class TemplateManager:
    def __init__(self, base_dir):
        self.base_dir = base_dir
        self._ensure_dirs()
        self.meta_file = os.path.join(base_dir, "_meta.json")
        if not os.path.exists(self.meta_file):
            try:
                with open(self.meta_file, "w", encoding="utf-8") as f:
                    json.dump({}, f)
            except PermissionError:
                pass

    def _ensure_dirs(self):
        try:
            os.makedirs(self.base_dir, exist_ok=True)
            for c1_cn, c1_en in zip(CATEGORY1_CN, CATEGORY1_EN):
                c2_list_en = CATEGORY2_EN_MAP.get(c1_cn, [])
                for c2_en in c2_list_en:
                    d = os.path.join(self.base_dir, c1_en, c2_en)
                    os.makedirs(d, exist_ok=True)
        except PermissionError:
            pass

    def _load_meta(self):
        try:
            with open(self.meta_file, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except (json.JSONDecodeError, FileNotFoundError, PermissionError):
            return {}

    def _save_meta(self, meta):
        try:
            with open(self.meta_file, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
        except PermissionError:
            pass

    def _load_categories(self):
        cat_file = os.path.join(self.base_dir, "_categories.json")
        try:
            with open(cat_file, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except (json.JSONDecodeError, FileNotFoundError, PermissionError):
            return {"category1": [], "category2": {}, "category3": {}, "category4": {}}

    # ---- 文件夹 <-> 类型 持久关联 ----

    def _folder_map_file(self):
        return os.path.join(self.base_dir, "_folder_map.json")

    def _load_folder_map(self):
        """返回 {"dirs": {"c1/c2/c3/c4相对路径": "类型1/类型2/类型3/类型4中文名"},
                 "names": {"en名": "cn类型名"}}"""
        try:
            with open(self._folder_map_file(), "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except (json.JSONDecodeError, FileNotFoundError, PermissionError):
            data = {}
        data.setdefault("dirs", {})
        data.setdefault("names", {})
        return data

    def _save_folder_map(self, fmap):
        try:
            with open(self._folder_map_file(), "w", encoding="utf-8") as f:
                json.dump(fmap, f, ensure_ascii=False, indent=2)
        except PermissionError:
            pass

    @staticmethod
    def _dir_key(rel_parts):
        return "/".join(rel_parts)

    @staticmethod
    def _is_cjk(s):
        return any("\u4e00" <= ch <= "\u9fff" for ch in s)

    def _normalize_seg(self, seg, parent_cn_path):
        """非中文段名若与某个已登记的中文名转换结果一致（如 pai_zhang ↔ 牌张），
        纠正为中文名——修复历史上英文名被误登记为类型的问题。"""
        if not seg or self._is_cjk(seg):
            return seg
        level = len(parent_cn_path) + 1
        for cn in self._known_cn_names(level, parent_cn_path):
            if cn == seg or not self._is_cjk(cn):
                continue  # 只以中文名作为规范目标
            try:
                if cn_to_en_dir(cn) == seg:
                    return cn
            except Exception:
                continue
        return seg

    def _en_rel_for_cats(self, cn_parts):
        """根据中文名类型路径计算当前映射下的英文相对路径"""
        parts = [cat1_cn2en(cn_parts[0])]
        if len(cn_parts) > 1 and cn_parts[1]:
            parts.append(cat2_cn2en(cn_parts[1]))
        else:
            return parts
        if len(cn_parts) > 2 and cn_parts[2]:
            parts.append(cn_to_en_dir(cn_parts[2]))
        else:
            return parts
        if len(cn_parts) > 3 and cn_parts[3]:
            parts.append(cn_to_en_dir(cn_parts[3]))
        return parts

    def sync_folder_map(self, stale_paths=None):
        """将已登记类型与磁盘文件夹建立双向关联（_folder_map.json）：
        1. 类型有对应文件夹 → 登记正向关联（支持英文路径与中文原名路径）
        2. 清理指向不存在文件夹的失效关联
        3. 磁盘上未关联的含图文件夹，在同父级下恰好只有一个"丢失了文件夹"的类型时
           自动配对（处理用户在资源管理器里重命名/移动文件夹的场景，避免产生重复类型）
        stale_paths: 可选，失效类型的中文路径集合（"类型1/类型2/..."），这些类型
                     即使 _categories.json 已被清理也参与配对
        返回自动配对的数量"""
        fmap = self._load_folder_map()
        dirs = fmap["dirs"]
        names = fmap["names"]
        cats = self._load_categories()
        changed = False

        # 0. 自愈：清除历史遗留的"英文名当类型"幽灵条目（如 pai_zhang、mian_yang_ma_jiang）
        def _clean_ghost(lst, parent_key=""):
            out = []
            for n in lst:
                if not self._is_cjk(n) and self._normalize_seg(n, tuple(parent_key.split("/")) if parent_key else ()) != n:
                    continue
                out.append(n)
            return out

        new_c1 = _clean_ghost([c for c in cats.get("category1", []) if c])
        new_c2 = {}
        for k, lst in cats.get("category2", {}).items():
            kept = _clean_ghost(lst, k)
            if kept != [c for c in lst if c]:
                changed = True
            new_c2[k] = kept
        new_c3 = {}
        for k, lst in cats.get("category3", {}).items():
            pk = tuple(k.split("/"))
            kept = [self._normalize_seg(n, pk) for n in lst]
            if kept != lst:
                changed = True
            new_c3[k] = kept
        new_c4 = {}
        for k, lst in cats.get("category4", {}).items():
            pk = tuple(k.split("/"))
            kept = [self._normalize_seg(n, pk) for n in lst]
            if kept != lst:
                changed = True
            new_c4[k] = kept
        if new_c1 != [c for c in cats.get("category1", []) if c]:
            changed = True
        cats["category1"] = new_c1
        cats["category2"] = new_c2
        cats["category3"] = new_c3
        cats["category4"] = new_c4
        # 同步清理内存映射中的幽灵名
        for en in list(_EN2CN.keys()):
            cn = _EN2CN[en]
            if en == cn:
                del _EN2CN[en]
        for cn in list(_CN2EN.keys()):
            if not self._is_cjk(cn):
                en = _CN2EN[cn]
                if _EN2CN.get(en) == cn:
                    del _CN2EN[cn]
                    del _EN2CN[en]
        if changed:
            self._save_categories(cats)

        def is_cjk(s):
            return any("\u4e00" <= ch <= "\u9fff" for ch in s)

        # 收集所有已登记类型路径
        reg = []  # [(level, (cn1, cn2, ...)), ...]
        for c1 in cats.get("category1", []):
            reg.append((1, (c1,)))
            for c2 in cats.get("category2", {}).get(c1, []):
                reg.append((2, (c1, c2)))
                for c3 in cats.get("category3", {}).get(f"{c1}/{c2}", []):
                    reg.append((3, (c1, c2, c3)))
                    for c4 in cats.get("category4", {}).get(f"{c1}/{c2}/{c3}", []):
                        reg.append((4, (c1, c2, c3, c4)))

        # 1) 类型 → 文件夹 正向关联 + 失效清理
        #    每个类型可能对应两个磁盘位置：英文路径 或 中文原名路径，任一存在即关联
        valid_keys = set()
        missing = {}  # level -> {parent_key: [cn_tuple, ...]} 文件夹在磁盘上不存在的类型
        for level, cntuple in reg:
            cn_path = "/".join(cntuple)
            rel_en = self._en_rel_for_cats(cntuple)
            key_en = self._dir_key(rel_en)
            key_cn = self._dir_key(list(cntuple))
            found = False
            if os.path.isdir(os.path.join(self.base_dir, *rel_en)):
                valid_keys.add(key_en)
                if dirs.get(key_en) != cn_path:
                    dirs[key_en] = cn_path
                    changed = True
                names.setdefault(rel_en[level - 1], cntuple[-1])
                found = True
            # 中文名目录同样登记（兼容手动建的中文文件夹）
            if os.path.isdir(os.path.join(self.base_dir, *cntuple)):
                valid_keys.add(key_cn)
                if dirs.get(key_cn) != cn_path:
                    dirs[key_cn] = cn_path
                    changed = True
                found = True
            if not found:
                pkey = "/".join(cntuple[:level - 1])
                missing.setdefault(level, {}).setdefault(pkey, []).append(cntuple)

        # 0.9 清理 dirs 中指向"幽灵路径"的关联（如 麻将/公共/pai_zhang）
        for k in list(dirs.keys()):
            cn_path = dirs[k]
            segs = [s for s in cn_path.split("/") if s]
            fixed = []
            parent = ()
            for i, s in enumerate(segs):
                ns = self._normalize_seg(s, parent)
                fixed.append(ns)
                parent = parent + (ns,)
            if fixed != segs:
                if any(fixed):
                    dirs[k] = "/".join(fixed)
                else:
                    del dirs[k]
                changed = True

        # 失效路径（meta 已清理但类型登记可能也被清掉）强制参与配对
        for sp in (stale_paths or []):
            cntuple = tuple(p for p in sp.split("/") if p)
            level = min(len(cntuple), 4)
            # 文件夹仍存在的类型不算缺失（可能只是个别图片被移动）
            if os.path.isdir(os.path.join(self.base_dir, *self._en_rel_for_cats(cntuple))) \
               or os.path.isdir(os.path.join(self.base_dir, *cntuple)):
                continue
            pkey = "/".join(cntuple[:level - 1])
            bucket = missing.setdefault(level, {}).setdefault(pkey, [])
            if cntuple not in bucket:
                bucket.append(cntuple)

        # 清理指向不存在路径的旧关联
        for k in list(dirs.keys()):
            if k not in valid_keys and \
               not os.path.isdir(os.path.join(self.base_dir, *k.split("/"))):
                del dirs[k]
                changed = True

        # 2) 孤儿文件夹（含图片但未关联）→ 同父级唯一缺文件夹类型 自动配对
        img_exts = (".png", ".jpg", ".jpeg")
        img_dirs = set()
        for root, dnames, files in os.walk(self.base_dir):
            dnames[:] = [d for d in dnames if not d.startswith(("_", "crops"))]
            if any(f.lower().endswith(img_exts) for f in files):
                rel_root = os.path.relpath(root, self.base_dir).replace("\\", "/")
                if rel_root != ".":
                    img_dirs.add(rel_root)

        paired = 0
        for dkey in sorted(img_dirs):  # 浅层优先，保证父级先配对
            if dkey in dirs:
                continue
            parts = dkey.split("/")
            level = min(len(parts), 4)
            parent_key = "/".join(parts[:level - 1])
            # 孤儿的父级也必须是已登记类型的有效目录，防止跨树错误配对
            if level > 1 and parent_key not in dirs:
                continue
            # 缺失桶的键是中文类型路径，孤儿文件夹的父键是磁盘名，先转换
            parent_cn_key = dirs.get(parent_key, "") if level > 1 else ""
            cands = missing.get(level, {}).get(parent_cn_key, [])
            cand_src = parent_cn_key
            if not cands:
                # 兼容：缺失桶也可能直接以磁盘父路径为键
                cands = missing.get(level, {}).get(parent_key, [])
                cand_src = parent_key
            if len(cands) == 1:
                cntuple = cands[0]
                dirs[dkey] = "/".join(cntuple)
                if not is_cjk(parts[-1]):
                    names.setdefault(parts[-1], cntuple[-1])
                missing[level][cand_src].remove(cntuple)
                paired += 1
                changed = True

        # 3) 配对后仍缺文件夹的类型 → 判定已被外部删除，自动注销（级联清子级）
        #    （新增类型时会立即创建对应文件夹，因此"已登记但文件夹不存在"
        #      只可能是用户在外部删除了文件夹）
        if missing:
            if self._prune_missing_categories(cats, missing):
                changed = True

        if changed:
            self._save_folder_map(fmap)
            self._save_categories(cats)
        return paired

    def _prune_missing_categories(self, cats, missing):
        """注销所有缺文件夹的类型登记（自底向上，级联清理子级）。返回是否有变更"""
        changed = False

        def rm_from(lst, cn):
            if cn in lst:
                lst.remove(cn)
                return True
            return False

        for level in (4, 3, 2, 1):
            for _pkey, tuples in sorted(missing.get(level, {}).items()):
                for cntuple in tuples:
                    cn = cntuple[-1]
                    if level == 4:
                        key = "/".join(cntuple[:3])
                        lst = cats.get("category4", {}).get(key)
                        if lst and rm_from(lst, cn):
                            changed = True
                    elif level == 3:
                        key = "/".join(cntuple[:2])
                        lst = cats.get("category3", {}).get(key)
                        if lst and rm_from(lst, cn):
                            changed = True
                        c4k = f"{key}/{cn}"
                        if c4k in cats.get("category4", {}):
                            del cats["category4"][c4k]
                            changed = True
                    elif level == 2:
                        p1 = cntuple[0]
                        lst = cats.get("category2", {}).get(p1)
                        if lst and rm_from(lst, cn):
                            changed = True
                        m = CATEGORY2_CN_MAP.get(p1)
                        if m and cn in m:
                            m.remove(cn)
                        prefix = f"{p1}/{cn}"
                        for k in list(cats.get("category3", {}).keys()):
                            if k.startswith(prefix):
                                del cats["category3"][k]
                                changed = True
                        for k in list(cats.get("category4", {}).keys()):
                            if k.startswith(prefix):
                                del cats["category4"][k]
                                changed = True
                    else:
                        cn0 = cntuple[0]
                        if rm_from(cats.get("category1", []), cn0):
                            changed = True
                        if cn0 in cats.get("category2", {}):
                            del cats["category2"][cn0]
                            changed = True
                        CATEGORY2_CN_MAP.pop(cn0, None)
                        en0 = CATEGORY1_CN2EN.pop(cn0, None)
                        if en0:
                            CATEGORY1_EN2CN.pop(en0, None)
                        for k in list(cats.get("category3", {}).keys()):
                            if k.split("/")[0] == cn0:
                                del cats["category3"][k]
                                changed = True
                        for k in list(cats.get("category4", {}).keys()):
                            if k.split("/")[0] == cn0:
                                del cats["category4"][k]
                                changed = True
        return changed

    def _known_cn_names(self, level, parent_cn_path):
        """收集某层级所有已知的中文类型名（内置 + 已登记），用于拼音反查"""
        known = set()
        cats = self._load_categories()
        if level == 1:
            known.update(CATEGORY1_CN)
            known.update(cats.get("category1", []))
        else:
            parent = "/".join(parent_cn_path[:level - 1])
            if level == 2:
                known.update(CATEGORY2_CN_MAP.get(parent_cn_path[0], []))
                known.update(cats.get("category2", {}).get(parent_cn_path[0], []))
            elif level == 3:
                known.update(cats.get("category3", {}).get(parent, []))
            elif level == 4:
                known.update(cats.get("category4", {}).get(parent, []))
        return known

    def _resolve_dir_to_cats(self, rel_parts, fmap):
        """将磁盘相对路径解析为中文名分类元组 (cat1..cat4, 可能含"")。
        优先级: folder_map.dirs 精确关联 > 中文原名直识 > 单名关联 > 内置映射 >
                拼音反查(对已登记类型做正向转换比对) > 原样返回
        解析成功后回写关联，保证下次稳定。"""
        key = self._dir_key(rel_parts)
        dirs = fmap["dirs"]
        names = fmap["names"]

        def is_cjk(s):
            return any("\u4e00" <= ch <= "\u9fff" for ch in s)

        # 1. 精确目录关联
        if key in dirs:
            parts = [p for p in dirs[key].split("/") if p]
            while len(parts) < 4:
                parts.append("")
            return tuple(parts[:4])

        # 2. 逐级解析名称
        def name2cn(seg, parent_cn_path):
            if not seg:
                return ""
            # 2a. 文件夹名本身就是中文 → 直接作为类型名
            if is_cjk(seg):
                return seg
            # 2b. 已记录的单名关联
            if seg in names:
                return names[seg]
            # 2c. 类型1 内置映射
            if not parent_cn_path and seg in CATEGORY1_EN2CN:
                return CATEGORY1_EN2CN[seg]
            # 2d. 类型2 内置映射
            if len(parent_cn_path) == 1:
                builtin = CATEGORY2_CN_MAP.get(parent_cn_path[0], [])
                ben = CATEGORY2_EN_MAP.get(parent_cn_path[0], [])
                for cn, en in zip(builtin, ben):
                    if en == seg:
                        return cn
            # 2e. 缓存映射
            if seg in _EN2CN:
                return _EN2CN[seg]
            # 2f. 拼音反查：对已登记类型逐一做正向转换比对
            level = len(parent_cn_path) + 1
            for cn in self._known_cn_names(level, parent_cn_path):
                if not self._is_cjk(cn):
                    continue
                try:
                    if cn_to_en_dir(cn) == seg:
                        return cn
                except Exception:
                    continue
            # 2g. 反查不到 → 原样返回（新类型）
            return seg

        c1_cn = name2cn(rel_parts[0], ())
        c2_cn = name2cn(rel_parts[1] if len(rel_parts) > 1 else "", (c1_cn,))
        c3_cn = name2cn(rel_parts[2] if len(rel_parts) > 2 else "", (c1_cn, c2_cn))
        c4_cn = name2cn(rel_parts[3] if len(rel_parts) > 3 else "", (c1_cn, c2_cn, c3_cn))

        # 兜底纠正：非中文类型名若能匹配同名中文名（历史幽灵），统一为中文
        c1_cn = self._normalize_seg(c1_cn, ())
        c2_cn = self._normalize_seg(c2_cn, (c1_cn,))
        c3_cn = self._normalize_seg(c3_cn, (c1_cn, c2_cn))
        c4_cn = self._normalize_seg(c4_cn, (c1_cn, c2_cn, c3_cn))

        result = (c1_cn, c2_cn, c3_cn, c4_cn)
        # 回写精确关联（截掉空尾级）与单名关联
        eff = [c for c in result if c]
        dirs[key] = "/".join(eff)
        # 补齐中间祖先目录的关联（如 mahjong/common/pai_zhang），保证配对查父键可用
        for i in range(1, len(eff)):
            anc_key = self._dir_key(rel_parts[:i])
            if anc_key and anc_key not in dirs:
                dirs[anc_key] = "/".join(eff[:i])
        for i, seg in enumerate(rel_parts[:len(eff)]):
            if not is_cjk(seg):
                names.setdefault(seg, eff[i])
        self._fmap_dirty = True
        return result

    def _save_categories(self, cats):
        cat_file = os.path.join(self.base_dir, "_categories.json")
        try:
            with open(cat_file, "w", encoding="utf-8") as f:
                json.dump(cats, f, ensure_ascii=False, indent=2)
        except PermissionError:
            pass

    def get_all_category1(self):
        cats = self._load_categories()
        extra = cats.get("category1", [])
        return CATEGORY1_CN + [c for c in extra if c not in CATEGORY1_CN]

    def get_all_category2(self, category1):
        cats = self._load_categories()
        extra_map = cats.get("category2", {})
        extra = extra_map.get(category1, [])
        builtin = CATEGORY2_CN_MAP.get(category1, [])
        return builtin + [c for c in extra if c not in builtin]

    def get_all_category3(self, category1, category2):
        cats = self._load_categories()
        extra_map = cats.get("category3", {})
        key = f"{category1}/{category2}"
        return extra_map.get(key, [])

    def get_all_category4(self, category1, category2, category3):
        cats = self._load_categories()
        extra_map = cats.get("category4", {})
        key = f"{category1}/{category2}/{category3}"
        return extra_map.get(key, [])

    def add_category1(self, cn_name):
        en_name = cn_to_en_dir(cn_name)
        CATEGORY1_CN2EN[cn_name] = en_name
        CATEGORY1_EN2CN[en_name] = cn_name
        cats = self._load_categories()
        if cn_name not in cats.get("category1", []) and cn_name not in CATEGORY1_CN:
            cats.setdefault("category1", []).append(cn_name)
            self._save_categories(cats)
        d = os.path.join(self.base_dir, en_name)
        os.makedirs(d, exist_ok=True)
        if cn_name not in CATEGORY2_CN_MAP:
            CATEGORY2_CN_MAP[cn_name] = []
        return en_name

    def add_category2(self, category1, cn_name):
        en_name = cn_to_en_dir(cn_name)
        _CN2EN[cn_name] = en_name
        _EN2CN[en_name] = cn_name
        cats = self._load_categories()
        cat2_map = cats.setdefault("category2", {})
        if cn_name not in cat2_map.get(category1, []):
            cat2_map.setdefault(category1, []).append(cn_name)
            self._save_categories(cats)
        if category1 in CATEGORY2_CN_MAP:
            if cn_name not in CATEGORY2_CN_MAP[category1]:
                CATEGORY2_CN_MAP[category1].append(cn_name)
        else:
            CATEGORY2_CN_MAP[category1] = [cn_name]
        c1_en = cat1_cn2en(category1)
        d = os.path.join(self.base_dir, c1_en, en_name)
        os.makedirs(d, exist_ok=True)
        return en_name

    def add_category3(self, category1, category2, cn_name):
        en_name = cn_to_en_dir(cn_name)
        cats = self._load_categories()
        cat3_map = cats.setdefault("category3", {})
        key = f"{category1}/{category2}"
        if cn_name not in cat3_map.get(key, []):
            cat3_map.setdefault(key, []).append(cn_name)
            self._save_categories(cats)
        c1_en = cat1_cn2en(category1)
        c2_en = cat2_cn2en(category2)
        c3_en = en_name
        d = os.path.join(self.base_dir, c1_en, c2_en, c3_en)
        os.makedirs(d, exist_ok=True)
        return en_name

    def add_category4(self, category1, category2, category3, cn_name):
        en_name = cn_to_en_dir(cn_name)
        cats = self._load_categories()
        cat4_map = cats.setdefault("category4", {})
        key = f"{category1}/{category2}/{category3}"
        if cn_name not in cat4_map.get(key, []):
            cat4_map.setdefault(key, []).append(cn_name)
            self._save_categories(cats)
        c1_en = cat1_cn2en(category1)
        c2_en = cat2_cn2en(category2)
        c3_en = cat3_cn2en(category3)
        c4_en = en_name
        d = os.path.join(self.base_dir, c1_en, c2_en, c3_en, c4_en)
        os.makedirs(d, exist_ok=True)
        return en_name

    def get_category2(self, category1):
        return CATEGORY2_CN_MAP.get(category1, [])

    def _effective_categories(self, cat1, cat2, cat3="", cat4=""):
        cats = [cat1, cat2]
        if cat3:
            cats.append(cat3)
            if cat4:
                cats.append(cat4)
        return cats

    def _meta_key(self, cat1, cat2, cat3, cat4, name):
        parts = self._effective_categories(cat1, cat2, cat3, cat4)
        parts.append(name)
        return "/".join(parts)

    def get_template_dir(self, category1_cn, category2_cn, category3_cn="", category4_cn=""):
        parts = [cat1_cn2en(category1_cn), cat2_cn2en(category2_cn)]
        if category3_cn:
            parts.append(cat3_cn2en(category3_cn))
            if category4_cn:
                parts.append(cat4_cn2en(category4_cn))
        return os.path.join(self.base_dir, *parts)

    def template_exists(self, category1, category2, name, category3="", category4=""):
        dest_dir = self.get_template_dir(category1, category2, category3, category4)
        for ext in [".png", ".jpg", ".jpeg"]:
            path = os.path.join(dest_dir, name + ext)
            if os.path.exists(path):
                return path
        return None

    def save_template(self, category1, category2, name, image_path, overwrite=False,
                      threshold=None, keyword=None, category3="", category4=""):
        existing = self.template_exists(category1, category2, name, category3, category4)
        if existing and not overwrite:
            return {"status": "exists", "path": existing}

        dest_dir = self.get_template_dir(category1, category2, category3, category4)
        os.makedirs(dest_dir, exist_ok=True)
        dest_path = os.path.join(dest_dir, name + ".png")

        import shutil
        shutil.copy2(image_path, dest_path)

        meta = self._load_meta()
        key = self._meta_key(category1, category2, category3, category4, name)
        meta[key] = {
            "category1": category1,
            "category2": category2,
            "category3": category3,
            "category4": category4,
            "name": name,
            "keyword": keyword if keyword else name,
            "path": dest_path,
            "threshold": threshold if threshold else 0.8,
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._save_meta(meta)

        return {"status": "saved", "path": dest_path}

    def update_template(self, old_key, category1, category2, name, image_path=None,
                        threshold=None, keyword=None, category3="", category4=""):
        meta = self._load_meta()
        old_info = meta.get(old_key)
        if not old_info:
            return {"status": "error", "msg": "模板不存在"}

        new_key = self._meta_key(category1, category2, category3, category4, name)
        new_dir = self.get_template_dir(category1, category2, category3, category4)
        new_path = os.path.join(new_dir, name + ".png")

        if image_path and image_path != old_info.get("path"):
            import shutil
            os.makedirs(new_dir, exist_ok=True)
            shutil.copy2(image_path, new_path)
            if old_key != new_key or new_path != old_info.get("path"):
                try:
                    os.remove(old_info.get("path", ""))
                except Exception:
                    pass
        elif old_key != new_key:
            try:
                os.makedirs(new_dir, exist_ok=True)
                os.rename(old_info.get("path", ""), new_path)
            except Exception:
                import shutil
                os.makedirs(new_dir, exist_ok=True)
                shutil.copy2(old_info.get("path", ""), new_path)
                try:
                    os.remove(old_info.get("path", ""))
                except Exception:
                    pass

        if old_key != new_key:
            meta.pop(old_key, None)

        meta[new_key] = {
            "category1": category1,
            "category2": category2,
            "category3": category3,
            "category4": category4,
            "name": name,
            "keyword": keyword if keyword is not None else old_info.get("keyword", name),
            "path": new_path,
            "threshold": threshold if threshold else old_info.get("threshold", 0.8),
            "created": old_info.get("created", time.strftime("%Y-%m-%d %H:%M:%S")),
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._save_meta(meta)
        return {"status": "saved", "path": new_path}

    def delete_template(self, category1, category2, name, category3="", category4=""):
        path = self.template_exists(category1, category2, name, category3, category4)
        if path:
            os.remove(path)
            meta = self._load_meta()
            key = self._meta_key(category1, category2, category3, category4, name)
            meta.pop(key, None)
            self._save_meta(meta)
            return True
        return False

    def rename_category(self, level, old_cn, new_cn, parents=()):
        """重命名类型（同步改文件夹名、_categories.json、_meta.json 及映射表）
        level: 1-4; parents: 上级中文名元组（level-1个）
        返回 {"status": "ok", "en": 新英文名} 或 {"status": "error", "msg": ...}
        """
        new_cn = new_cn.strip()
        if not new_cn:
            return {"status": "error", "msg": "名称不能为空"}
        if new_cn == old_cn:
            return {"status": "error", "msg": "新名称与原名称相同"}

        # 计算旧/新目录路径
        parent_en = [cat1_cn2en(parents[0])] if level >= 2 and parents else []
        if level >= 3 and len(parents) >= 2:
            parent_en.append(cat2_cn2en(parents[1]))
        if level >= 4 and len(parents) >= 3:
            parent_en.append(cn_to_en_dir(parents[2]))
        old_en = cn_to_en_dir(old_cn)
        new_en = cn_to_en_dir(new_cn)
        old_dir = os.path.join(self.base_dir, *parent_en, old_en)
        new_dir = os.path.join(self.base_dir, *parent_en, new_en)

        if not os.path.isdir(old_dir):
            return {"status": "error", "msg": f"原文件夹不存在: {old_dir}"}
        if os.path.exists(new_dir):
            return {"status": "error", "msg": f"目标文件夹已存在: {new_en}"}

        # 1. 重命名文件夹（含所有子内容）
        try:
            os.rename(old_dir, new_dir)
        except OSError as e:
            return {"status": "error", "msg": f"重命名文件夹失败: {e}"}

        # 2. 更新 _categories.json
        cats = self._load_categories()
        if level == 1:
            lst = cats.get("category1", [])
            if old_cn in lst:
                lst[lst.index(old_cn)] = new_cn
        else:
            key_map = {2: "category2", 3: "category3", 4: "category4"}[level]
            cats.setdefault(key_map, {})
            if level == 2:
                # category2 以父类型1名为键
                lst = cats.get("category2", {}).get(parents[0], [])
                if old_cn in lst:
                    lst[lst.index(old_cn)] = new_cn
                    cats["category2"][parents[0]] = lst
                # 同步迁移其下 category3 键前缀
                c3 = cats.get("category3", {})
                old_k = f"{parents[0]}/{old_cn}"
                new_k = f"{parents[0]}/{new_cn}"
                if old_k in c3:
                    c3[new_k] = c3.pop(old_k)
                c4 = cats.get("category4", {})
                if old_k in c4:
                    c4[new_k] = c4.pop(old_k)
                for k in list(c4.keys()):
                    if k.startswith(old_k + "/"):
                        c4[new_k + k[len(old_k):]] = c4.pop(k)
            elif level == 3:
                pkey = f"{parents[0]}/{parents[1]}"
                lst = cats.get("category3", {}).get(pkey, [])
                if old_cn in lst:
                    lst[lst.index(old_cn)] = new_cn
                    cats["category3"][pkey] = lst
                # 迁移 category4 键
                c4 = cats.get("category4", {})
                old_k = f"{pkey}/{old_cn}"
                new_k = f"{pkey}/{new_cn}"
                if old_k in c4:
                    c4[new_k] = c4.pop(old_k)
            else:
                pkey = f"{parents[0]}/{parents[1]}/{parents[2]}"
                lst = cats.get("category4", {}).get(pkey, [])
                if old_cn in lst:
                    lst[lst.index(old_cn)] = new_cn
                    cats["category4"][pkey] = lst
        self._save_categories(cats)

        # 3. 更新映射缓存
        if level == 1:
            CATEGORY1_CN2EN.pop(old_cn, None)
            CATEGORY1_EN2CN.pop(old_en, None)
            CATEGORY1_CN2EN[new_cn] = new_en
            CATEGORY1_EN2CN[new_en] = new_cn
            if old_cn in CATEGORY2_CN_MAP:
                CATEGORY2_CN_MAP[new_cn] = CATEGORY2_CN_MAP.pop(old_cn)
        else:
            _CN2EN.pop(old_cn, None)
            _EN2CN.pop(old_en, None)
            _CN2EN[new_cn] = new_en
            _EN2CN[new_en] = new_cn

        # 4. 更新 _meta.json 中受影响的模板条目及文件路径
        meta = self._load_meta()
        changed = False
        idx = level - 1
        for key, info in list(meta.items()):
            vals = [info.get(f"category{i}", "") for i in range(1, 5)]
            match = (len(vals) > idx and vals[idx] == old_cn)
            if not match:
                continue
            new_vals = list(vals)
            new_vals[idx] = new_cn
            full_cats = [new_vals[0], new_vals[1]]
            if new_vals[2]:
                full_cats.append(new_vals[2])
                if new_vals[3]:
                    full_cats.append(new_vals[3])
            name = info.get("name", "")
            en_parts = [cat1_cn2en(full_cats[0])]
            if full_cats[1]:
                en_parts.append(cat2_cn2en(full_cats[1]))
            if full_cats[2]:
                en_parts.append(cn_to_en_dir(full_cats[2]))
            if len(full_cats) > 3 and full_cats[3]:
                en_parts.append(cn_to_en_dir(full_cats[3]))
            new_path = os.path.join(self.base_dir, *en_parts, name + ".png")
            if os.path.exists(info.get("path", "")) and info["path"] != new_path:
                try:
                    os.makedirs(os.path.dirname(new_path), exist_ok=True)
                    import shutil as _sh
                    _sh.move(info["path"], new_path)
                except OSError:
                    pass
            new_key = self._meta_key(full_cats[0], full_cats[1],
                                     full_cats[2] if len(full_cats) > 2 else "",
                                     full_cats[3] if len(full_cats) > 3 else "", name)
            meta.pop(key, None)
            info.update({
                f"category{i}": new_vals[i - 1] for i in range(1, 5)
            })
            info["path"] = new_path
            info["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
            meta[new_key] = info
            changed = True
        if changed:
            self._save_meta(meta)
        return {"status": "ok", "en": new_en}

    def delete_category(self, level, cn_name, parents=()):
        """删除空类型：仅当对应文件夹为空（无任何文件，含子目录也为空）时删除。
        同时清理 _categories.json。返回 (ok, msg)"""
        parent_en = []
        if level >= 2 and len(parents) >= 1:
            parent_en.append(cat1_cn2en(parents[0]))
        if level >= 3 and len(parents) >= 2:
            parent_en.append(cat2_cn2en(parents[1]))
        if level >= 4 and len(parents) >= 3:
            parent_en.append(cn_to_en_dir(parents[2]))
        en_name = cn_to_en_dir(cn_name)
        target = os.path.join(self.base_dir, *parent_en, en_name)

        if not os.path.isdir(target):
            return False, "文件夹不存在"

        # 检查是否为空（递归检查无任何文件）
        for _root, _dirs, files in os.walk(target):
            if files:
                return False, "类型内还有模板文件，不能删除"

        import shutil
        shutil.rmtree(target, ignore_errors=True)

        # 清理 _categories.json
        cats = self._load_categories()
        if level == 1:
            lst = cats.get("category1", [])
            if cn_name in lst:
                lst.remove(cn_name)
            cats["category2"].pop(cn_name, None)
            for k in list(cats.get("category3", {}).keys()):
                if k.split("/")[0] == cn_name:
                    cats["category3"].pop(k, None)
            for k in list(cats.get("category4", {}).keys()):
                if k.split("/")[0] == cn_name:
                    cats["category4"].pop(k, None)
            CATEGORY1_CN2EN.pop(cn_name, None)
            CATEGORY1_EN2CN.pop(en_name, None)
            CATEGORY2_CN_MAP.pop(cn_name, None)
        elif level == 2:
            p = parents[0]
            lst = cats.get("category2", {}).get(p, [])
            if cn_name in lst:
                lst.remove(cn_name)
                cats["category2"][p] = lst
            for k in list(cats.get("category3", {}).keys()):
                if k.startswith(f"{p}/{cn_name}"):
                    cats["category3"].pop(k, None)
            for k in list(cats.get("category4", {}).keys()):
                if k.startswith(f"{p}/{cn_name}"):
                    cats["category4"].pop(k, None)
            _CN2EN.pop(cn_name, None)
            _EN2CN.pop(en_name, None)
        elif level == 3:
            pkey = f"{parents[0]}/{parents[1]}"
            lst = cats.get("category3", {}).get(pkey, [])
            if cn_name in lst:
                lst.remove(cn_name)
                cats["category3"][pkey] = lst
            for k in list(cats.get("category4", {}).keys()):
                if k.startswith(f"{pkey}/{cn_name}"):
                    cats["category4"].pop(k, None)
            _CN2EN.pop(cn_name, None)
            _EN2CN.pop(en_name, None)
        else:
            pkey = f"{parents[0]}/{parents[1]}/{parents[2]}"
            lst = cats.get("category4", {}).get(pkey, [])
            if cn_name in lst:
                lst.remove(cn_name)
                cats["category4"][pkey] = lst
            _CN2EN.pop(cn_name, None)
            _EN2CN.pop(en_name, None)
        self._save_categories(cats)
        return True, "已删除"

    def count_templates_in_category(self, level, cn_name, parents=()):
        """统计某类型下（含子层级）登记在册的模板数量"""
        meta = self._load_meta()
        cnt = 0
        idx = level - 1
        for key, info in meta.items():
            vals = [info.get(f"category{i}", "") for i in range(1, 5)]
            if len(vals) > idx and vals[idx] == cn_name:
                ok_parent = True
                for pi in range(idx):
                    if parents and vals[pi] != parents[pi]:
                        ok_parent = False
                        break
                if ok_parent:
                    cnt += 1
        return cnt

    def list_templates(self, category1=None, category2=None):
        meta = self._load_meta()
        result = []
        for key, info in meta.items():
            if category1 and info.get("category1") != category1:
                continue
            if category2 and info.get("category2") != category2:
                continue
            if not os.path.exists(info.get("path", "")):
                continue
            result.append(info)
        result.sort(key=lambda x: x.get("name", ""))
        return result

    def find_by_name(self, name):
        meta = self._load_meta()
        result = []
        for key, info in meta.items():
            if info.get("name") == name:
                if os.path.exists(info.get("path", "")):
                    result.append(info)
        return result

    def search_in_text(self, text):
        """在文本中搜索匹配的模板（按关键字匹配，支持多关键字用「、」分隔，匹配任意一个即可）"""
        meta = self._load_meta()
        found = {}
        for key, info in meta.items():
            keyword_str = info.get("keyword", "") or info.get("name", "")
            tname = info.get("name", "")
            if not keyword_str:
                continue
            keywords = [k.strip() for k in keyword_str.split("、") if k.strip()]
            for kw in keywords:
                if kw in text:
                    if tname not in found:
                        found[tname] = info
                    break
        return found

    def scan_local_templates(self):
        """扫描本地模板文件夹，将未登记到 _meta.json 的模板图片自动同步进来。
        文件夹与类型通过 _folder_map.json 持久关联：
        - 已关联目录直接使用关联的中文名（文件夹改名后仍对应同一类型）
        - 未关联目录解析后自动写入关联，避免同一类型因文件夹名不同而重复显示
        返回 {"added": 新增数量, "removed": 清理失效条目数量, "skipped": 无法归类的数量}"""
        meta = self._load_meta()
        added = 0
        removed = 0
        skipped = 0

        # 0. 预清理：删除路径失效、或指向程序自身目录之外的条目
        #    （跨版本复制 _meta.json 时，旧绝对路径会残留并导致模板重复显示）
        stale_cat_paths = set()
        base_real = os.path.realpath(self.base_dir)
        for key in list(meta.keys()):
            p = meta[key].get("path", "")
            invalid = (not os.path.exists(p)) or \
                      (not os.path.realpath(p).lower().startswith(base_real.lower()))
            if invalid:
                vals = [meta[key].get(f"category{i}", "") for i in range(1, 5)]
                eff = [v for v in vals if v]
                if len(eff) >= 2:
                    stale_cat_paths.add("/".join(eff))
                meta.pop(key, None)
                removed += 1

        # 0.2 归一化历史条目：分类名为英文幽灵名（如 pai_zhang）→ 改为对应中文名，
        #     键与路径同步迁移，消除同一模板的双套注册
        def _norm_meta_entry(key, info):
            vals = [info.get(f"category{i}", "") for i in range(1, 5)]
            eff = [v for v in vals if v]
            if len(eff) < 2:
                return key, info, False
            fixed = []
            parent = ()
            for v in eff:
                nv = self._normalize_seg(v, parent)
                fixed.append(nv)
                parent = parent + (nv,)
            if fixed == eff:
                return key, info, False
            full = list(fixed) + [""] * (4 - len(fixed))
            name = info.get("name", "")
            new_key = self._meta_key(full[0], full[1], full[2], full[3], name)
            en_parts = [cat1_cn2en(full[0]), cat2_cn2en(full[1])]
            if full[2]:
                en_parts.append(cn_to_en_dir(full[2]))
                if full[3]:
                    en_parts.append(cn_to_en_dir(full[3]))
            new_path = os.path.join(self.base_dir, *en_parts, name + ".png")
            old_path = info.get("path", "")
            if os.path.realpath(old_path).lower() != os.path.realpath(new_path).lower() \
               and os.path.exists(old_path):
                try:
                    os.makedirs(os.path.dirname(new_path), exist_ok=True)
                    import shutil as _sh
                    _sh.move(old_path, new_path)
                except OSError:
                    pass
            info.update({
                f"category{i}": full[i - 1] for i in range(1, 5)
            })
            info["path"] = new_path
            meta[new_key] = info
            return new_key, info, True

        for key in list(meta.keys()):
            new_key, info, ch = _norm_meta_entry(key, meta[key])
            if ch:
                if new_key != key and meta.get(key) is info:
                    del meta[key]
                changed_any = True

        # 0.3 扫描前先做一次关联同步：清理失效关联，并将磁盘孤儿文件夹
        #     与"同父级唯一缺文件夹类型"自动配对。即使 meta 无失效条目
        #     （如空文件夹被改名后放入图片）也能正确配对
        self.sync_folder_map(stale_cat_paths)
        # 1. 扫描磁盘上的图片，补录缺失条目
        valid_exts = (".png", ".jpg", ".jpeg")
        known_paths = {info.get("path") for info in meta.values()}
        fmap = self._load_folder_map()
        self._fmap_dirty = False
        pending_cats = []  # 待登记的分类 (level, cn_name, parents)
        for root, dirs, files in os.walk(self.base_dir):
            dirs[:] = [d for d in dirs if not d.startswith(("_", "crops"))]
            for fname in files:
                if not fname.lower().endswith(valid_exts):
                    continue
                full_path = os.path.join(root, fname)
                if full_path in known_paths:
                    continue
                rel = os.path.relpath(root, self.base_dir).replace("\\", "/").split("/")
                if len(rel) < 2:
                    skipped += 1  # 直接放在 templates 根目录或类型1下，无法归类
                    continue
                cat1_cn, cat2_cn, cat3_cn, cat4_cn = self._resolve_dir_to_cats(rel, fmap)
                # 同步中英文映射（仅非中文文件夹名，避免中文路径污染英文映射）
                if not self._is_cjk(rel[0]):
                    CATEGORY1_CN2EN.setdefault(cat1_cn, rel[0])
                    CATEGORY1_EN2CN.setdefault(rel[0], cat1_cn)
                if len(rel) > 1 and cat2_cn and not self._is_cjk(rel[1]) and cat2_cn != rel[1]:
                    _CN2EN.setdefault(cat2_cn, rel[1])
                    _EN2CN.setdefault(rel[1], cat2_cn)
                # 收集需要登记的分类（含中间层级）
                pending_cats.append((1, cat1_cn, ()))
                pending_cats.append((2, cat2_cn, (cat1_cn,)))
                if cat3_cn:
                    pending_cats.append((3, cat3_cn, (cat1_cn, cat2_cn)))
                if cat4_cn:
                    pending_cats.append((4, cat4_cn, (cat1_cn, cat2_cn, cat3_cn)))
                name = os.path.splitext(fname)[0]
                key = self._meta_key(cat1_cn, cat2_cn, cat3_cn, cat4_cn, name)
                # 默认关键字：牌张类图片（如 3tong）自动转为汉字（3筒）
                default_kw = self._default_keyword(name)
                meta[key] = {
                    "category1": cat1_cn,
                    "category2": cat2_cn,
                    "category3": cat3_cn,
                    "category4": cat4_cn,
                    "name": name,
                    "keyword": meta.get(key, {}).get("keyword") or default_kw,
                    "threshold": meta.get(key, {}).get("threshold", 0.8),
                    "created": meta.get(key, {}).get("created",
                             time.strftime("%Y-%m-%d %H:%M:%S",
                                           time.localtime(os.path.getmtime(full_path)))),
                    "scanned": True,
                    "path": full_path,
                }
                added += 1

        # 3. 登记扫描发现的新分类（去重后逐级登记）
        if pending_cats:
            seen = set()
            cats = None
            for level, cn_name, parents in pending_cats:
                sig = (level, cn_name, parents)
                if sig in seen:
                    continue
                seen.add(sig)
                if cats is None:
                    cats = self._load_categories()
                if self._ensure_category_in(cats, level, cn_name, parents):
                    self._save_categories(cats)

        # 4. 持久化文件夹关联
        if self._fmap_dirty:
            self._save_folder_map(fmap)

        self._save_meta(meta)
        return {"added": added, "removed": removed, "skipped": skipped}

    _KW_SUFFIX = {"tong": "筒", "tiao": "条", "wan": "万"}

    def _default_keyword(self, name):
        """根据模板名推断默认关键字：3tong→3筒、12tiao→12条、9wan→9万，其余原样"""
        m = re.match(r"^(\d+)(tong|tiao|wan)$", name, re.IGNORECASE)
        if not m:
            return name
        return f"{m.group(1)}{self._KW_SUFFIX[m.group(2).lower()]}"

    def _ensure_category_in(self, cats, level, cn_name, parents=()):
        """将分类写入 _categories 数据结构（仅内存，不落盘）。返回是否有变更"""
        changed = False
        if not cn_name:
            return False
        l1 = cats.setdefault("category1", []) if isinstance(cats.get("category1"), list) \
            else cats.setdefault("category1", [])
        if level == 1:
            if cn_name not in l1:
                l1.append(cn_name)
                changed = True
        elif level == 2:
            if parents and parents[0] not in l1:
                l1.append(parents[0])
                changed = True
            m = cats.setdefault("category2", {})
            lst = m.setdefault(parents[0], [])
            if cn_name not in lst:
                lst.append(cn_name)
                changed = True
        elif level == 3:
            if len(parents) >= 2:
                m2 = cats.setdefault("category2", {})
                lst2 = m2.setdefault(parents[0], [])
                if parents[1] not in lst2:
                    lst2.append(parents[1])
                    changed = True
                m = cats.setdefault("category3", {})
                lst = m.setdefault(f"{parents[0]}/{parents[1]}", [])
                if cn_name not in lst:
                    lst.append(cn_name)
                    changed = True
        else:
            if len(parents) >= 3:
                m23 = cats.setdefault("category3", {})
                lst23 = m23.setdefault(f"{parents[0]}/{parents[1]}", [])
                if parents[2] not in lst23:
                    lst23.append(parents[2])
                    changed = True
                m = cats.setdefault("category4", {})
                lst = m.setdefault(f"{parents[0]}/{parents[1]}/{parents[2]}", [])
                if cn_name not in lst:
                    lst.append(cn_name)
                    changed = True
        return changed

    def crop_template(self, source_image_path, crop_rect):
        from core.img_utils import imread
        img = imread(source_image_path)
        if img is None:
            return None
        x1, y1, x2, y2 = crop_rect
        cropped = img[y1:y2, x1:x2]
        return cropped
