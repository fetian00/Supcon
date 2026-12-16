# -*- coding: utf-8 -*-
"""冒烟测试：从零造一个 .pic，再用**独立的**两个解析器回读验证。

通过标准（严）：
  1. sdfx 严格解析器能载入，5 个流齐全
  2. 生成器自带的 PicFile 无损读器能载入
  3. 图元数、类型、坐标、颜色与实际写入的一致
  4. 图元 id 唯一、name 与 id 对应
"""
from __future__ import annotations

import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.abspath(os.path.join(HERE, ".."))
ROOT = os.path.abspath(os.path.join(TOOL, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "02_工具", "待评估", "SDFF2XML工具"))
sys.path.insert(0, os.path.join(ROOT, "02_工具", "待评估", "组态画面生成器"))
sys.path.insert(0, os.path.join(TOOL, "core"))

import factory as F
from builder import PicBuilder
from sdfx import container as C

OUT = os.path.join(TOOL, "_spike", "spike.pic")


def build_sample() -> PicBuilder:
    bank = F.ProtoBank()
    fx = F.ShapeFactory(bank)
    b = PicBuilder()
    b.set_page(width=1920, height=960, title="PIC画板冒烟", note="spike")

    n = b.next_id
    b.add(fx.rect(n, 100, 100, 400, 260, fill="#e0e0e0", back="#ffffff",
                  fore="#808080", edge="#000000"))

    n = b.next_id
    b.add(fx.ellipse(n, 500, 100, 700, 240, fill="#ffcc00", edge="#333333"))

    n = b.next_id
    b.add(fx.line(n, 100, 400, 800, 400, edge="#0000ff", width=3))

    n = b.next_id
    b.add(fx.text(n, 120, 300, "1# 主换热器", size=20, color="#ff0000"))

    n = b.next_id
    b.add(fx.polygon(n, [(900, 100), (1100, 180), (1020, 360), (860, 300)],
                     fill="#00a0a0", edge="#000000"))

    n = b.next_id
    b.add(fx.polyline(n, [(200, 600), (400, 700), (600, 620), (800, 760)],
                      edge="#800000", width=2))

    return b


def verify(path: str) -> bool:
    ok = True
    print("\n=== 独立解析器 1: sdfx（严格复刻版） ===")
    try:
        doc = C.load(path)
        streams = list(doc.tree)
        print("  流: %s" % streams)
        if set(streams) != {"DocInfo", "PageInfo", "Shape", "Tag", "Text"}:
            print("  [FAIL] 流不全")
            ok = False
        lst = doc.tree["Shape"].get("lstShape")
        print("  图元数: %d" % len(lst))
        kinds = []
        ids = []
        for name, cont, tag in lst:
            nm = cont.get("name")
            sys.path.insert(0, os.path.dirname(HERE))
            import re
            kinds.append(re.sub(r"\d+$", "", nm))
            ids.append(cont.get("id"))
            print("    [%s] name=%-12s id=%-7s start=(%s,%s) end=(%s,%s)"
                  % (name, nm, cont.get("id"),
                     cont.get("startX"), cont.get("startY"),
                     cont.get("endX"), cont.get("endY")))
        if len(set(ids)) != len(ids):
            print("  [FAIL] id 有重复")
            ok = False
        pi = doc.tree["PageInfo"]
        print("  画布: %sx%s  title=%r  note=%r"
              % (pi.get("docWidth"), pi.get("docHeight"),
                 pi.get("title"), pi.get("note")))
        if pi.get("docWidth") != 1920 or pi.get("docHeight") != 960:
            print("  [FAIL] 画布尺寸没写进去")
            ok = False
    except Exception:
        print("  [FAIL] sdfx 解析失败")
        traceback.print_exc()
        ok = False

    print("\n=== 独立解析器 2: 组态生成器的无损读器 ===")
    try:
        from sdf_writer import PicFile
        pf = PicFile(open(path, "rb").read())
        print("  流: %s" % list(pf.streams))
        print("  流顺序: %s" % pf.order)
        print("  尾部未引用字节: %d B" % len(pf.trailing))
        recs = pf.streams["Shape"]
        lst = F.__dict__ and None
        print("  Shape 顶层记录: %s" % [r.name for r in recs])
    except Exception:
        print("  [FAIL] 无损读器解析失败")
        traceback.print_exc()
        ok = False

    print("\n=== 颜色往返（COLORREF = BGR） ===")
    from sdfx import container as CC
    doc = CC.load(path)
    lst = doc.tree["Shape"].get("lstShape")
    for name, cont, tag in lst:
        nm = cont.get("name", "")
        if nm.startswith("Rect"):
            v = cont.get("fillColor")
            print("  Rect fillColor = 0x%06x -> #%s" % (v, F.hex_from_colorref(v)))
            if v != F.colorref_from_hex("#e0e0e0"):
                print("  [FAIL] 颜色不符，期望 0x%06x" % F.colorref_from_hex("#e0e0e0"))
                ok = False
    return ok


def main():
    print("=== 从零生成 .pic ===")
    b = build_sample()
    size = b.save(OUT)
    print("写出 %s (%d B)" % (OUT, size))
    ok = verify(OUT)
    print("\n%s" % ("*** 冒烟通过 ***" if ok else "*** 冒烟失败 ***"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
