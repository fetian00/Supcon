# -*- coding: utf-8 -*-
"""渲染验收：用现有 render.py 把生成的 .pic 转 SVG。

为什么这一步是关键：
  解析器能读 ≠ 打得到。render.py 是复刻 VisualField 绘制行为的权威实现
  （275/275 对拍 + 渐变/网纹/RefTemplate 全支持）。它能无异常渲染出图，
  说明我们造的图元字段是完整且自洽的。
"""
from __future__ import annotations

import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.abspath(os.path.join(HERE, ".."))
ROOT = os.path.abspath(os.path.join(TOOL, "..", ".."))

# render.py 依赖同包的 container/shapes/embedded，用像素级同源的一份
sys.path.insert(0, os.path.join(ROOT, "02_工具", "待评估", "Web画布_编辑功能块"))

from sdff import container as C  # noqa: E402
from sdff import render as R      # noqa: E402


def main():
    pic = os.path.join(HERE, "spike.pic")
    if not os.path.exists(pic):
        print("先跑 smoke.py 生成 spike.pic")
        return 2
    doc = C.load(pic)

    print("=== sdff.render 渲染 ===")
    try:
        svg = R.to_svg(doc, template_root=None)
    except TypeError:
        try:
            svg = R.to_svg(doc)
        except Exception:
            traceback.print_exc()
            return 1
    except Exception:
        traceback.print_exc()
        return 1

    out = os.path.join(HERE, "spike.svg")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(svg)
    print("写出 %s (%d B)" % (out, len(svg)))

    # 断言：每种图元都产生了对应的 SVG 元素
    # render.py 对 Polygon/PolyLine 统一输出 <path>（不是 <polygon>/<polyline>），
    # 所以按「路径 d 里是否含预期顶点」来断言，而不是按标签名。
    checks = {
        "rect": ("<rect", True),
        "ellipse": ("<ellipse", True),
        "line": ("<line", True),
        "text": ("主换热器", True),
        # 多边形顶点序列（尖角、无 Q 曲线命令；render 会在 Z 前显式回到首点）
        "polygon": ("L 1100,180 L 1020,360 L 860,300 L 900,100 Z", True),
        # 折线顶点序列
        "polyline": ("M 200,600 L 400,700 L 600,620 L 800,760", True),
        # 多边形不应再出现二次贝塞尔弧（早期 curveX 写错的症状）
        "polygon_no_bogus_curve": ("Q 860.0,100.0", False),
    }
    ok = True
    print("\n=== 元素断言 ===")
    for k, (needle, want) in checks.items():
        hit = needle in svg
        good = (hit == want)
        print("  %-22s %-40s %s" % (k, needle[:38], "[OK]" if good else "[FAIL]"))
        if not good:
            ok = False

    print("\n=== SVG 统计 ===")
    print("  总长 %d B, 元素数 %d, 渐变 %d, 颜色出现 %d 种"
          % (len(svg), svg.count("<"), svg.count("Gradient"),
             len({w for w in svg.split('"') if w.startswith("#") and len(w) == 7})))

    print("\n%s" % ("*** 渲染通过 ***" if ok else "*** 渲染有缺失 ***"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
