# -*- coding: utf-8 -*-
"""全图元回归：每类图元都要能生成 → 解析 → 渲染。

为什么必须做：curveX 那次事故说明「字段写进去 + 解析器能读」不足以证明
正确 —— 必须让 render.py 真画一遍并断言输出形态。本文件对工厂的每个
方法都建一个样本，逐个断言 SVG 里出现了预期的几何输出。

用法：python regress.py [--keep]
退出码 0 全通过。
"""
from __future__ import annotations

import os
import re
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.abspath(os.path.join(HERE, ".."))
ROOT = os.path.abspath(os.path.join(TOOL, "..", ".."))
# sdff（含 render.py）优先 快速解析/shared，旧 Web画布 包已清理仅作回退。
# SDFF2XML工具 下有同名 sdff 转发层，一律 append 到末尾，绝不 insert 到最前。
for _cand in (
    os.path.join(ROOT, "02_工具", "快速解析", "shared"),
    os.path.join(ROOT, "02_工具", "待评估", "Web画布_编辑功能块"),
):
    if os.path.isdir(os.path.join(_cand, "sdff")):
        sys.path.insert(0, _cand)
        break
sys.path.insert(0, os.path.join(TOOL, "core"))
sys.path.append(os.path.join(ROOT, "02_工具", "待评估", "SDFF2XML工具"))

import factory as F                                      # noqa: E402
from builder import PicBuilder                           # noqa: E402

from sdff import render as R                             # noqa: E402
from sdff import container as S                          # noqa: E402
from sdfx import container as C                          # noqa: E402

OUT_DIR = os.path.join(TOOL, "_spike", "regress")


# ---------------- 用例定义 ----------------
# (名称, 造图元函数, [(SVG 片段, 必须存在?)...])
CASES = []


def case(name, must, must_not=(), *, render=True, fields=()):
    """注册一个回归用例。

    render=True   —— 断言 SVG（剔除背景后）必须出现 / 不得出现指定片段
    render=False  —— render.py 不支持的图元（Plate/Table/Group），
                     改为断言**写进 .pic 的字段**正确，不检查渲染
    fields        —— render=False 时校验的字段：[(字段名, 期望值), ...]
    """
    def deco(fn):
        CASES.append((name, fn, list(must), list(must_not), render, list(fields)))
        return fn
    return deco


@case("rect", ["<rect x=\"100\" y=\"100\" width=\"300\" height=\"160\"",
               "fill=\"#e0e0e0\"", "stroke=\"#000000\""])
def _rect(fx, sid):
    return fx.rect(sid, 100, 100, 400, 260, fill="#e0e0e0", edge="#000000")


@case("ellipse", ["cx=\"600.0\" cy=\"170.0\" rx=\"100.0\" ry=\"70.0\"",
                  "fill=\"#ffcc00\""])
def _ellipse(fx, sid):
    return fx.ellipse(sid, 500, 100, 700, 240, fill="#ffcc00", edge="#333333")


@case("line", ["x1=\"100\" y1=\"400\" x2=\"800\" y2=\"400\"", "stroke=\"#0000ff\""])
def _line(fx, sid):
    return fx.line(sid, 100, 400, 800, 400, edge="#0000ff", width=3)


@case("text", ["1# 主换热器", "fill=\"#ff0000\""])
def _text(fx, sid):
    return fx.text(sid, 120, 300, "1# 主换热器", size=20, color="#ff0000")


@case("polygon", ["M 900.0,100.0 L 1100,180 L 1020,360 L 860,300 L 900,100 Z"],
      # 早期 curveX 写成 0 时会出现这种假曲线
      must_not=["Q 860.0,100.0"])
def _polygon(fx, sid):
    return fx.polygon(sid, [(900, 100), (1100, 180), (1020, 360), (860, 300)],
                      fill="#00a0a0", edge="#000000")


@case("polyline", ["M 200,600 L 400,700 L 600,620 L 800,760"])
def _polyline(fx, sid):
    return fx.polyline(sid, [(200, 600), (400, 700), (600, 620), (800, 760)],
                       edge="#800000", width=2)


@case("round_rect", ["<path d=\"M 100,108", "L 392,100", "L 108,260"],
      # 不能画到原型来源画面的旧坐标 (381,341)
      must_not=["381,341", "496,349"])
def _round_rect(fx, sid):
    return fx.round_rect(sid, 100, 100, 400, 260, fill="#d0d0d0", edge="#111111",
                         radius=8)


@case("chord", ["<path"])
def _chord(fx, sid):
    return fx.chord(sid, 100, 100, 400, 260, fill="#8080ff", edge="#000000")


@case("sc_arc", ["<path"])
def _sc_arc(fx, sid):
    return fx.sc_arc(sid, 100, 100, 400, 260, edge="#008000")


@case("bar", ["<rect"])
def _bar(fx, sid):
    return fx.bar(sid, 100, 100, 180, 400, tag="AI3001.PV",
                  fill="#00ff00", edge="#000000")


@case("alm_icon", ["<rect"])
def _alm_icon(fx, sid):
    return fx.alm_icon(sid, 100, 100, 148, 136, tag="AI3001.HH")


@case("plate", [],
      render=False,
      fields=[("posX", 100), ("posY", 300),
              ("strPlatepath", "G_HY_2OO3\\panels\\2OO3_LL.pnl")])
def _plate(fx, sid):
    # Plate 是符号库引用型：只有 posX/posY，没有 startX/endX
    return fx.plate(sid, 100, 300,
                    plate_path="G_HY_2OO3\\panels\\2OO3_LL.pnl",
                    tag="2OO3_TL_011203")


@case("panel", ["<rect"])
def _panel(fx, sid):
    return fx.panel(sid, 100, 100, 500, 300, caption="控制面板")


@case("button", ["<rect"])
def _button(fx, sid):
    return fx.button(sid, 100, 100, 220, 140, caption="确认")


@case("data_link", ["<text"])
def _data_link(fx, sid):
    return fx.data_link(sid, 100, 100, 260, 130, tag="AI3001.PV", content="PV")


@case("pipe", ["<path"])
def _pipe(fx, sid):
    return fx.pipe(sid, [(200, 600), (400, 700), (600, 620)], width=10,
                   back="#c0c0c0")


@case("group", ["<rect", "<ellipse"])
def _group(fx, sid):
    a = fx.rect(sid + 1, 100, 100, 300, 200, fill="#e0e0e0", edge="#000000")
    b = fx.ellipse(sid + 2, 400, 100, 600, 200, fill="#ffcc00", edge="#333333")
    return fx.group(sid, 100, 100, 600, 200, [a, b])


@case("table", [],
      render=False,
      fields=[("rowNum", 4), ("colNum", 3), ("rowHeight", 50), ("colWidth", 100),
              ("cellID0", 0), ("cellID11", 11)])
def _table(fx, sid):
    # Table 191 字段；render.py 不画它，只校验结构
    return fx.table(sid, 100, 100, 400, 300, rows=4, cols=3,
                    edge="#000000", inline="#808080")


# ---------------- 执行 ----------------

def strip_background(svg: str) -> str:
    """去掉画布背景 rect，只留图元本体。

    背景永远是第一个 <rect width="W" height="H" fill="#c0c0c0"/>。
    不剔除它，`"<rect" in svg` 这类断言对任何图元都恒真 —— Plate 曾因此
    假通过（实际 render.py 根本不画 Plate，SVG 里只有背景）。
    """
    import re
    return re.sub(r'<rect width="\d+" height="\d+" fill="#c0c0c0"/>', "", svg, count=1)


def run():
    os.makedirs(OUT_DIR, exist_ok=True)
    bank = F.ProtoBank()
    fx = F.ShapeFactory(bank)

    print("原型库: %d 种图元\n" % len(bank.kinds()))

    passed = failed = 0
    failures = []

    for name, builder, must, must_not, do_render, field_checks in CASES:
        label = "%-12s" % name
        try:
            # 每个用例独立成页，避免互相干扰
            b = PicBuilder()
            b.set_page(width=1280, height=800, title=name)
            sid = b.next_id
            ir = builder(fx, sid)
            b.add(ir)
            path = os.path.join(OUT_DIR, "%s.pic" % name)
            b.save(path)

            # 1) 独立解析器回读（sdfx：严格版，用于结构断言）
            doc = C.load(path)
            lst = doc.tree["Shape"].get("lstShape")
            if len(lst) != 1:
                raise AssertionError("lstShape 项数=%d，期望 1" % len(lst))

            # 1b) 结构字段校验（render=False 的图元走这条）
            if field_checks:
                _key, cont, _tag = lst[0]
                bad = []
                for fname, want in field_checks:
                    got = cont.get(fname)
                    if isinstance(got, str):
                        got = got.rstrip("\x00")
                    if got != want:
                        bad.append("%s: 期望 %r 实得 %r" % (fname, want, got))
                if bad:
                    raise AssertionError("字段不符 → " + "; ".join(bad))

            if do_render:
                # 2) 渲染（render.py 要的是 sdff.Document，不是 sdfx.Document）
                sdoc = S.load(path)
                svg = R.to_svg(sdoc)
                body = strip_background(svg)

                # 3) 断言（在剔除背景后的 body 上做）
                missing = [n for n in must if n not in body]
                unexpected = [n for n in must_not if n in body]
                if missing:
                    raise AssertionError("图元未画出，缺少: %s" % missing[:3])
                if unexpected:
                    raise AssertionError("出现不该有的: %s" % unexpected[:3])
            else:
                svg = R.to_svg(S.load(path))
                with open(os.path.join(OUT_DIR, "%s.svg" % name), "w",
                          encoding="utf-8") as fh:
                    fh.write(svg)
                print("%s [OK*]  %d B pic（render.py 不支持该类型，已校验字段）"
                      % (label, os.path.getsize(path)))
                passed += 1
                continue

            with open(os.path.join(OUT_DIR, "%s.svg" % name), "w",
                      encoding="utf-8") as fh:
                fh.write(svg)
            print("%s [OK]   %d B pic / %d B svg" % (label, os.path.getsize(path), len(svg)))
            passed += 1
        except Exception as exc:
            print("%s [FAIL] %s" % (label, exc))
            failures.append((name, exc))
            traceback.print_exc()
            failed += 1

    print("\n%s" % ("=" * 60))
    print("通过 %d / 共 %d" % (passed, passed + failed))
    if failures:
        print("\n失败项:")
        for n, e in failures:
            print("  - %-12s %s" % (n, e))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
