# -*- coding: utf-8 -*-
"""端到端验收：模拟前端文档 JSON → 渲染 SVG → 导出 .pic → 回读校验。

不依赖 HTTP 服务，直接调用后端同一套函数，保证逻辑一致。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.abspath(os.path.join(HERE, ".."))
ROOT = os.path.abspath(os.path.join(TOOL, "..", ".."))
sys.path.insert(0, os.path.join(TOOL, "core"))
sys.path.insert(0, os.path.join(ROOT, "02_工具", "待评估", "Web画布_编辑功能块"))
sys.path.append(os.path.join(ROOT, "02_工具", "待评估", "SDFF2XML工具"))
sys.path.insert(0, os.path.join(TOOL, "web", "backend"))

import main as B                                     # noqa: E402
from sdfx import container as C                      # noqa: E402

DOC = {
    "version": 1,
    "name": "e2e_demo",
    "page": {"width": 1920, "height": 960, "title": "空分车间 1# 预冷系统"},
    "shapes": [
        {"kind": "Panel", "geom": {"x1": 60, "y1": 80, "x2": 700, "y2": 300},
         "caption": "预冷系统", "style": {"fill": "#f0f0f0", "edge": "#606060"}},
        {"kind": "Rect", "geom": {"x1": 100, "y1": 140, "x2": 300, "y2": 240},
         "style": {"fill": "#d0e8ff", "edge": "#004080"}},
        {"kind": "RoundRect", "geom": {"x1": 340, "y1": 140, "x2": 540, "y2": 240},
         "radius": 14, "style": {"fill": "#ffe0c0", "edge": "#804000"}},
        {"kind": "Ellipse", "geom": {"x1": 580, "y1": 150, "x2": 680, "y2": 230},
         "style": {"fill": "#c0ffc0", "edge": "#006000"}},
        {"kind": "Polygon", "points": [[820, 120], [1000, 120], [1000, 260], [900, 300],
                                       [820, 260]],
         "style": {"fill": "#e0c0ff", "edge": "#400080"}},
        {"kind": "Line", "points": [[100, 340], [900, 340]],
         "style": {"edge": "#000000", "width": 2}},
        {"kind": "PolyLine", "points": [[100, 400], [300, 480], [500, 420], [700, 520]],
         "style": {"edge": "#a00000", "width": 3}},
        {"kind": "Pipe", "points": [[1100, 400], [1300, 400], [1300, 560]],
         "style": {"back": "#b0b0b0", "width": 12}},
        {"kind": "Text", "geom": {"x": 100, "y": 600}, "text": "1# 预冷泵 P-101A",
         "size": 22, "style": {"fore": "#000080"}},
        {"kind": "DataLink", "geom": {"x1": 420, "y1": 600, "x2": 620, "y2": 632},
         "tag": "PI1101.PV", "text": "PI1101", "style": {"edge": "#808080"}},
        {"kind": "Bar", "geom": {"x1": 700, "y1": 600, "x2": 740, "y2": 760},
         "tag": "LI1201.PV", "style": {"fill": "#00c000", "edge": "#004000"}},
        {"kind": "AlmIcon", "geom": {"x1": 800, "y1": 600, "x2": 848, "y2": 636},
         "tag": "TI1301.HH"},
        {"kind": "Button", "geom": {"x1": 900, "y1": 600, "x2": 1060, "y2": 644},
         "caption": "泵启动"},
        {"kind": "Chord", "geom": {"x1": 1100, "y1": 600, "x2": 1240, "y2": 740},
         "style": {"fill": "#ffe0e0", "edge": "#800000"}},
        {"kind": "SCArc", "geom": {"x1": 1280, "y1": 600, "x2": 1420, "y2": 740},
         "style": {"edge": "#008080"}},
        {"kind": "Panel", "geom": {"x1": 60, "y1": 820, "x2": 600, "y2": 920},
         "caption": "操作面板"},
        # Table：191 字段工艺图元，render.py 不绘制，但必须能生成且回读正确
        {"kind": "Table", "geom": {"x1": 1100, "y1": 780, "x2": 1450, "y2": 900},
         "rows": 3, "cols": 4, "style": {"edge": "#000000", "inline": "#808080"}},
    ],
}


def main():
    print("=== 1. 文档 -> .pic 字节 ===")
    data = B._build_pic(DOC)
    print("  pic 大小: %d B" % len(data))

    out = os.path.join(TOOL, "_spike", "e2e_demo.pic.ai_draft")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "wb") as fh:
        fh.write(data)
    print("  写出: %s" % out)

    print("\n=== 2. 独立解析器回读 ===")
    doc = C.load(out)
    lst = doc.tree["Shape"].get("lstShape")
    names = [cont.get("name") for _k, cont, _t in lst]
    print("  图元数: %d" % len(lst))
    for n in names:
        print("    - %s" % n)
    assert len(lst) == len(DOC["shapes"]), \
        "图元数不符: %d != %d" % (len(lst), len(DOC["shapes"]))
    ids = [cont.get("id") for _k, cont, _t in lst]
    assert len(set(ids)) == len(ids), "id 重复"

    print("\n=== 3. Tag 流登记 ===")
    tags = doc.tree["Tag"].get("tag")
    tag_list = [v.rstrip("\x00") if isinstance(v, str)
                else v.rstrip(b"\x00").decode("gbk") for _n, v, _t in tags]
    print("  Tag 条目: %s" % tag_list)
    assert "PI1101.PV" in tag_list, "PI1101.PV 未登记"
    assert "LI1201.PV" in tag_list, "LI1201.PV 未登记"

    print("\n=== 4. 渲染 SVG ===")
    svg = B._render_svg(data)
    svg_path = os.path.join(TOOL, "_spike", "e2e_demo.svg")
    with open(svg_path, "w", encoding="utf-8") as fh:
        fh.write(svg)
    print("  svg 大小: %d B" % len(svg))

    print("\n=== 5. 渲染内容断言 ===")
    checks = [
        ("<rect", "矩形类"),
        ("<ellipse", "椭圆"),
        ("<path", "多边形/折线/圆角矩形"),
        ("<line", "线段"),
        ("<text", "文本"),
        ("预冷泵 P-101A", "文本内容"),
        ("<linearGradient", "渐变（RoundRect/Chord 可能产生）"),
    ]
    ok = True
    for needle, desc in checks:
        hit = needle in svg
        if needle == "<linearGradient":
            print("  %-28s %s (非必需)" % (desc, "有" if hit else "无"))
            continue
        print("  %-28s %s" % (desc, "[OK]" if hit else "[FAIL]"))
        ok = ok and hit

    print("\n%s" % ("*** 端到端通过 ***" if ok else "*** 端到端失败 ***"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
