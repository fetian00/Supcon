# -*- coding: utf-8 -*-
"""从真实语料里提取「图元原型库」。

为什么需要原型库：
  .pic 里每个图元 = clsid(16B) + name + 若干字段。字段集随类型固定，
  clsid 每种类型唯一。从零作图时不能让 AI/前端手写这些常量 —— 必须
  从真实样本里抄一份字段完备的模板，改语义字段（坐标/颜色/文本）即可。

产出 proto_bank.json：
  {
    "version": 1,
    "sources": {...},
    "shapes": { "Rect": {"clsid": "<hex>", "ir": {...}, "seen": 3837, "fields": [...]}, ... },
    "scaffold": {"b64": "<完整最小 .pic 的 base64>"}
  }

IR 形态与 组态画面生成器/pic_ir.py 一致（{"t","n","v"} 递归），
好处是可以直接复用它的 _json_to_rec 转回 Rec 树。
"""
from __future__ import annotations

import base64
import collections
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "02_工具", "待评估", "SDFF2XML工具"))

from sdfx import container as C  # noqa: E402

CORPUS_DIRS = [
    os.path.join(ROOT, "06_语料数据"),
    os.path.join(ROOT, "02_工具"),
]

#: 几何归一化字段 —— 提取原型时清零，保证原型是「原点处的干净样本」
GEOM_FIELDS = (
    "startX", "startY", "endX", "endY",
    "centerX", "centerY", "oldAngle",
    "left", "top", "right", "bottom",
    "initRectLeft", "initRectTop", "initRectRight", "initRectBottom",
)


def _blob_to_json(b: C.Blob):
    return {"flag": b.flag, "b64": base64.b64encode(b.data).decode()}


def _val_to_ir(val):
    """sdfx 容器值 → IR dict。保留 tag，保证字节级重建。"""
    if isinstance(val, C.Container):
        return {"t": val.tag, "n": None, "v": [_item_to_ir(x) for x in val]}
    if isinstance(val, C.Blob):
        return {"t": 0x05, "n": None, "v": _blob_to_json(val)}
    if isinstance(val, C.Byte):
        return {"t": 0x08, "n": None, "v": int(val)}
    if isinstance(val, str):
        return {"t": 0x02, "n": None, "v": base64.b64encode(val.encode("gbk")).decode()}
    if isinstance(val, float):
        return {"t": 0x01, "n": None, "v": val}
    if isinstance(val, int):
        return {"t": 0x10, "n": None, "v": int(val)}
    raise TypeError("unhandled %r" % type(val))


def _item_to_ir(item):
    name, val, tag = item
    ir = _val_to_ir(val)
    ir["n"] = name
    if ir["t"] != tag:            # 容器/二进制保留原始 tag
        ir["t"] = tag
    return ir


def shape_to_ir(cont: C.Container) -> dict:
    return {"t": cont.tag, "n": None, "v": [_item_to_ir(it) for it in cont]}


def _shape_kind(cont: C.Container):
    nm = cont.get("name")
    if not isinstance(nm, str) or not nm:
        return None
    return re.sub(r"\d+$", "", nm)


def _zero_geom(ir: dict) -> None:
    """把几何字段清零 —— 原型必须是原点处的模板，不能带别的画面的坐标。"""
    for item in ir["v"]:
        if item["n"] in GEOM_FIELDS:
            if item["t"] == 0x10:
                item["v"] = 0
            elif item["t"] == 0x01:
                item["v"] = 0.0


def _iter_shapes(cont):
    for _name, val, _tag in cont:
        if not isinstance(val, C.Container):
            continue
        yield val
        yield from _iter_shapes(val)


def collect(dirs):
    files = []
    for d in dirs:
        files += glob.glob(os.path.join(d, "**", "*.pic"), recursive=True)
    files = sorted(set(files))

    shapes = {}                                    # kind -> {"ir", "clsid", "count"}
    field_sets = collections.defaultdict(set)
    field_order = {}                               # kind -> 最长字段顺序（最完备样本）
    ok = fail = 0
    pages = 0

    for f in files:
        try:
            doc = C.load(f)
        except Exception:
            fail += 1
            continue
        ok += 1
        sh = doc.tree.get("Shape")
        if sh is None:
            continue
        pages += 1
        for cont in _iter_shapes(sh):
            kind = _shape_kind(cont)
            if not kind:
                continue
            cl = cont.get("clsid")
            clsid = cl.data.hex() if isinstance(cl, C.Blob) else ""
            keys = [n for n, _v, _t in cont]
            field_sets[kind].update(keys)
            # 选字段最多的样本做原型
            if kind not in shapes or len(keys) > len(shapes[kind]["fields"]):
                ir = shape_to_ir(cont)
                _zero_geom(ir)
                shapes[kind] = {
                    "clsid": clsid,
                    "ir": ir,
                    "source": os.path.relpath(f, ROOT),
                    "fields": keys,
                }
                field_order[kind] = keys
            shapes[kind].setdefault("count", 0)
            shapes[kind]["count"] += 1

    return {
        "files_total": len(files),
        "files_ok": ok,
        "files_fail": fail,
        "pages": pages,
        "shapes": shapes,
        "field_sets": {k: sorted(v) for k, v in field_sets.items()},
    }


def collect_tpl_slots():
    """扫真实 .template，建立「模板路径 → 内部占位符」索引。

    为什么需要：RefTemplate 的替换表（OldTag/NewTag）必须与模板内部的
    占位符**精确对应**。模板里的占位符形如 `AI3_1.PV`、`PIDEX3_1.MV`，
    软件对模板字符串做**子串替换**，所以 NewTag 要写裸位号。
    不知道模板里有哪些占位符，就无法生成正确的替换对。
    """
    import collections
    roots = []
    # 1) 工程目录下的 UserTemplate（位号面板等模板在这里）
    for pat in (
        os.path.join(ROOT, "02_工具", "待评估", "PIC-Studio_项目管理版",
                     "projects", "**", "UserTemplate"),
        os.path.join(ROOT, "06_语料数据", "模板库", "**", "UserTemplate"),
    ):
        roots += glob.glob(pat, recursive=True)
    roots = sorted(set(os.path.abspath(r) for r in roots))

    slots = {}
    scanned = 0
    for root in roots:
        for tf in glob.glob(os.path.join(root, "**", "*.template"),
                            recursive=True):
            rel = os.path.relpath(tf, root).replace("/", "\\")
            if rel in slots:
                continue
            try:
                doc = C.load(tf)
            except Exception:
                continue
            exprs = collections.defaultdict(set)

            def scan(cont):
                for _k, c, _t in cont:
                    if not isinstance(c, C.Container):
                        continue
                    for f in ("strDLTag", "strTag"):
                        v = c.get(f)
                        if isinstance(v, str) and v:
                            base = v.split(".")[0]
                            exprs[base].add(v)
                    scan(c)

            sh = doc.tree.get("Shape")
            if sh is not None:
                scan(sh)
            if exprs:
                slots[rel] = {k: sorted(v) for k, v in exprs.items()}
                scanned += 1
    return {"roots": roots, "count": scanned, "slots": slots}


def main():
    res = collect(CORPUS_DIRS)
    print("语料 .pic: %d 个（解析成功 %d / 失败 %d），含图元页 %d"
          % (res["files_total"], res["files_ok"], res["files_fail"], res["pages"]))
    print("\n=== 图元原型 ===")
    print("%-16s %8s %5s %s" % ("类型", "出现次数", "字段", "clsid"))
    for kind, info in sorted(res["shapes"].items(), key=lambda kv: -kv[1]["count"]):
        print("%-16s %8d %5d %s"
              % (kind, info["count"], len(info["fields"]), info["clsid"][:16]))

    print("\n=== 模板占位符索引 ===")
    tpl = collect_tpl_slots()
    print("扫描根: %s" % "\n         ".join(tpl["roots"]))
    print("模板数: %d" % tpl["count"])
    for k in sorted(tpl["slots"])[:8]:
        print("  %-46s %s" % (k[:46], list(tpl["slots"][k])[:6]))

    out = os.path.join(HERE, "proto_bank.json")
    payload = {
        "version": 2,
        "generated_from": "06_语料数据 + 02_工具",
        "stats": {k: res[k] for k in ("files_total", "files_ok", "files_fail", "pages")},
        "shapes": res["shapes"],
        "field_sets": res["field_sets"],
        "tpl_slots": tpl["slots"],
    }
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False)
    print("\n写出 %s (%.1f KB)" % (out, os.path.getsize(out) / 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
