# -*- coding: utf-8 -*-
"""解析 xmind 流程图，导出结构化流程（主基调）。"""
import json
import os
import zipfile

X = r"C:\Users\ZS-204\Desktop\幺地人流程.xmind"
OUT = r"E:\Test_project\new-robot\_xmind_flow.txt"

with zipfile.ZipFile(X) as z:
    names = z.namelist()
    content = None
    for n in names:
        if n in ("content.json", "content.xml"):
            content = z.read(n).decode("utf-8", "replace")
            break
    if content is None:
        raise SystemExit("no content file: %s" % names[:10])

L = []
if content.strip().startswith(("[", "{")):
    data = json.loads(content)
    L.append("=== XMind JSON ===")
    for sheet in data:
        L.append("--- Sheet: %s ---" % sheet.get("title", ""))
        root = sheet.get("rootTopic") or {}
        L.append("ROOT: %s" % root.get("title", ""))

        def walk(topic, depth=1):
            title = topic.get("title", "")
            note = ""
            n = topic.get("notes") or {}
            if isinstance(n, dict):
                pl = n.get("plain") or {}
                note = (pl.get("content") or "") if isinstance(pl, dict) else ""
            L.append("%s- %s%s" % ("  " * depth, title,
                                    ("  [note:%s]" % note[:60]) if note else ""))
            children = (topic.get("children") or {}).get("attached") or []
            for c in children:
                walk(c, depth + 1)

        walk(root)
else:
    L.append("=== XMind XML (前 200 行) ===")
    L.extend(content.split("\n")[:200])

with open(OUT, "w", encoding="utf-8") as f:
    f.write("\n".join(L))
print("written", OUT, len(L), "lines")
