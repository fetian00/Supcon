# -*- coding: utf-8 -*-
"""HTTP 全链路验收：覆盖目标里的每一项能力。

跑法（服务需先启动）：
    python http_check.py [port]

覆盖：
  1. health / spec            —— 服务与图元库就绪
  2. 新建 + 保存文档
  3. 预览（基础图元 + Table + Group 嵌套 + 多图层）
  4. 导出 .pic（副本后缀，不覆盖原文件）
  5. 导出产物独立解析器回读（图元数 / 图层 / 嵌套 / Table 字段）
  6. 导入既有 .pic → 再导出（重构闭环）
  7. 前端页面可访问
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:%s"
FAILS = []
quote = urllib.parse.quote


def req(base, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(base + path, data=data, method=method,
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode()[:300]}


def check(label, cond, detail=""):
    mark = "OK  " if cond else "FAIL"
    print("  [%s] %-40s %s" % (mark, label, detail))
    if not cond:
        FAILS.append(label)
    return cond


def main():
    port = sys.argv[1] if len(sys.argv) > 1 else "8139"
    base = BASE % port
    print("=" * 74)
    print("PIC 画板 · HTTP 全链路验收    %s" % base)
    print("=" * 74)

    print("\n[1] 服务与图元库")
    st, h = req(base, "GET", "/api/health")
    check("health 200", st == 200, "kinds=%s" % h.get("shapes_kinds"))
    drawable = h.get("drawable", [])
    for need in ("Rect", "Line", "Polygon", "Ellipse", "Text", "DataLink",
                 "Group", "Pipe", "Bar", "AlmIcon", "Table", "RefTemplate"):
        check("可绘制 %s" % need, need in drawable)

    st, t = req(base, "GET", "/api/templates?q=" + quote("位号面板"))
    check("模板清单接口", st == 200 and (t.get("count") or 0) > 0,
          "位号面板模板 %s 个" % t.get("count"))

    print("\n[2] 新建 / 保存")
    st, j = req(base, "POST", "/api/docs", {"name": "httpcheck",
                                            "page": {"width": 1600, "height": 900}})
    check("新建文档", st == 200 and j.get("ok"))

    doc = {
        "version": 1, "name": "httpcheck",
        "page": {"width": 1600, "height": 900, "title": "HTTP 全链路"},
        "shapes": [
            # 基础五类
            {"kind": "Rect", "geom": {"x1": 80, "y1": 80, "x2": 380, "y2": 220},
             "style": {"fill": "#d0e8ff", "edge": "#004080"}, "layer": 0},
            {"kind": "Ellipse", "geom": {"x1": 420, "y1": 80, "x2": 620, "y2": 220},
             "style": {"fill": "#c0ffc0", "edge": "#006000"}, "layer": 0},
            {"kind": "Polygon",
             "points": [[680, 80], [880, 80], [880, 220], [780, 260], [680, 220]],
             "style": {"fill": "#e0c0ff", "edge": "#400080"}, "layer": 0},
            {"kind": "Line", "points": [[80, 300], [880, 300]],
             "style": {"edge": "#000000", "width": 3}, "layer": 0},
            {"kind": "Text", "geom": {"x": 80, "y": 340}, "text": "HTTP 全链路验收",
             "size": 24, "style": {"fore": "#000080"}, "layer": 0},
            # 工艺图元
            {"kind": "Pipe", "points": [[1000, 80], [1200, 80], [1200, 260]],
             "style": {"back": "#b0b0b0", "width": 12}, "layer": 1},
            {"kind": "Bar", "geom": {"x1": 1300, "y1": 80, "x2": 1340, "y2": 280},
             "tag": "LI1201.PV", "style": {"fill": "#00c000", "edge": "#004000"},
             "layer": 1},
            {"kind": "AlmIcon", "geom": {"x1": 1400, "y1": 80, "x2": 1448, "y2": 116},
             "tag": "TI1301.HH", "layer": 1},
            # 位号联动
            {"kind": "DataLink", "geom": {"x1": 1000, "y1": 320, "x2": 1220, "y2": 356},
             "tag": "PI1101.PV", "text": "PI1101", "layer": 1},
            # Table（191 字段）
            {"kind": "Table", "geom": {"x1": 1000, "y1": 420, "x2": 1400, "y2": 620},
             "rows": 4, "cols": 3,
             "style": {"edge": "#000000", "inline": "#808080"}, "layer": 2},
            # RefTemplate 位号面板（符号库引用型）
            {"kind": "RefTemplate", "geom": {"x": 1450, "y": 420},
             "template": "位号面板\\模拟量1小数位.template",
             "bind": {"AI3_1": "PI3050A"}, "layer": 2},
            {"kind": "RefTemplate", "geom": {"x": 1450, "y": 540},
             "template": "位号面板\\PID回路2小数位.template",
             "bind": {"AIC2_2": "TIC0120"}, "layer": 2},
            # Group 嵌套（Group 里再套 Group）
            {"kind": "Group", "geom": {"x1": 80, "y1": 420, "x2": 600, "y2": 640},
             "layer": 2, "children": [
                 {"kind": "Rect", "geom": {"x1": 80, "y1": 420, "x2": 300, "y2": 540},
                  "style": {"fill": "#ffe0c0", "edge": "#804000"}},
                 {"kind": "Group", "geom": {"x1": 320, "y1": 420, "x2": 600, "y2": 540},
                  "children": [
                      {"kind": "Ellipse",
                       "geom": {"x1": 320, "y1": 420, "x2": 460, "y2": 540},
                       "style": {"fill": "#ffcccc", "edge": "#800000"}},
                      {"kind": "Text", "geom": {"x": 480, "y": 460},
                       "text": "嵌套", "size": 18, "style": {"fore": "#000000"}},
                  ]},
             ]},
        ],
    }
    st, j = req(base, "PUT", "/api/docs/httpcheck", doc)
    check("保存文档", st == 200 and j.get("ok"))

    print("\n[3] 预览渲染")
    st, j = req(base, "POST", "/api/docs/httpcheck/preview", doc)
    svg = j.get("svg", "")
    check("预览 200", st == 200, "pic=%s B svg=%s B" % (j.get("pic_size"), len(svg)))
    body = svg
    import re
    body = re.sub(r'<rect width="\d+" height="\d+" fill="#c0c0c0"/>', "", body, count=1)
    for tag, label in (("<rect", "矩形"), ("<ellipse", "椭圆"), ("<path", "路径"),
                       ("<line", "线段"), ("<text", "文本")):
        check("SVG 含%s" % label, tag in body, "%d 个" % body.count(tag))

    print("\n[4] 导出 .pic")
    st, j = req(base, "POST", "/api/docs/httpcheck/export", doc)
    check("导出 200", st == 200,
          "%s B, %s 图元" % (j.get("size"), j.get("shapes")))
    check("副本后缀", j.get("suffix") == ".ai_draft", j.get("suffix", ""))
    check("不覆盖原文件", str(j.get("written", "")).endswith(".pic.ai_draft"),
          os.path.basename(str(j.get("written", ""))))

    print("\n[5] 导出产物独立解析器回读")
    written = j.get("written")
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    sys.path.insert(0, os.path.join(root, "02_工具", "待评估", "SDFF2XML工具"))
    from sdfx import container as X
    d = X.load(written)
    lst = d.tree["Shape"].get("lstShape")
    check("顶层图元数 = 13", len(lst) == 13, "实得 %d" % len(lst))

    def walk(cont):
        out = []
        for _k, c, _t in cont:
            if not isinstance(c, X.Container):
                continue
            out.append(c)
            sub = c.get("shapes")
            if isinstance(sub, X.Container):
                out.extend(walk(sub))
        return out

    all_shapes = walk(lst)
    kinds = {}
    for c in all_shapes:
        nm = str(c.get("name") or "")
        import re as _re
        kinds[_re.sub(r"\d+$", "", nm)] = kinds.get(_re.sub(r"\d+$", "", nm), 0) + 1
    check("递归图元总数 = 17", len(all_shapes) == 17, str(kinds))
    # 嵌套结构：外层 Group 含 Rect + 内层 Group；内层 Group 含 Ellipse + Text
    check("Group 双层嵌套", kinds.get("Group", 0) == 2, "Group×%d" % kinds.get("Group", 0))
    nested_ok = False
    for c in all_shapes:
        if not str(c.get("name", "")).startswith("Group"):
            continue
        sub = c.get("shapes")
        if not isinstance(sub, X.Container):
            continue
        inner_groups = [x for _k, x, _t in sub
                        if isinstance(x, X.Container)
                        and str(x.get("name", "")).startswith("Group")]
        for ig in inner_groups:
            isub = ig.get("shapes")
            if isinstance(isub, X.Container):
                inner_kinds = {str(x.get("name", "")).rstrip("0123456789")
                               for _k, x, _t in isub}
                if "Ellipse" in inner_kinds and "Text" in inner_kinds:
                    nested_ok = True
    check("Group 内再套 Group", nested_ok)
    check("含 Table", kinds.get("Table", 0) == 1)

    # 图层
    layers = {}
    for c in all_shapes:
        nm = str(c.get("name") or "")
        if nm.startswith(("Pipe", "Bar", "AlmIcon", "DataLink")):
            layers[nm[:6]] = c.get("layer")
    check("layer=1 生效", all(v == 1 for v in layers.values()), str(layers))

    # Table 字段
    tbl = next((c for c in all_shapes if str(c.get("name", "")).startswith("Table")), None)
    check("Table rowNum=4", tbl is not None and tbl.get("rowNum") == 4,
          "rowNum=%s" % (tbl.get("rowNum") if tbl else None))
    check("Table colNum=3", tbl is not None and tbl.get("colNum") == 3,
          "colNum=%s" % (tbl.get("colNum") if tbl else None))
    check("Table 191 字段", tbl is not None and len(tbl.keys()) == 191,
          "%d 字段" % (len(tbl.keys()) if tbl else 0))

    # Tag 流
    tags = d.tree["Tag"].get("tag")
    tag_list = [v.rstrip("\x00") if isinstance(v, str) else v for _n, v, _t in tags]
    check("Tag 流登记位号", "PI1101.PV" in tag_list, str(tag_list))

    # RefTemplate 位号面板
    refs = [c for c in all_shapes
            if str(c.get("name", "")).startswith("RefTemplate")]
    check("含 RefTemplate×2", len(refs) == 2, "实得 %d" % len(refs))
    r0 = refs[0] if refs else None
    check("RefTemplate 模板路径已写",
          r0 is not None and "模拟量" in str(r0.get("strRefTemplatePath")),
          str(r0.get("strRefTemplatePath") if r0 else None))
    check("RefTemplate 替换表生效",
          r0 is not None and (r0.get("nTagReplaceCount") or 0) >= 1,
          "n=%s" % (r0.get("nTagReplaceCount") if r0 else None))
    if r0 is not None:
        pairs = [(r0.get("OldTag%d" % i), r0.get("NewTag%d" % i))
                 for i in range(r0.get("nTagReplaceCount") or 0)]
        check("替换对 AI3_1.PV -> PI3050A.PV",
              ("AI3_1.PV", "PI3050A.PV") in pairs, str(pairs[:3]))
    # 生效表达式必须进 Tag 流
    check("生效表达式进 Tag 流", "PI3050A.PV" in tag_list, str(tag_list))
    check("第二块面板生效表达式", "TIC0120.MV" in tag_list, str(tag_list))

    print("\n[6] 导入既有 .pic → 再导出（重构闭环）")
    corpus = os.path.join(root, "06_语料数据", "工程备份", "_解析输出", "PIC",
                          "预冷系统.pic")
    if os.path.exists(corpus):
        st, imp = req(base, "POST", "/api/import", {"path": corpus})
        check("导入 200", st == 200,
              "%s 图元, 跳过 %s" % (imp.get("imported"), imp.get("skipped")))
        check("导入有图元", (imp.get("imported") or 0) > 0)
        rt = {"version": 1, "name": "rt", "page": imp["page"],
              "shapes": imp["shapes"]}
        st, j2 = req(base, "POST", "/api/docs/rt/preview", rt)
        check("导入后可预览", st == 200, "pic=%s B" % j2.get("pic_size"))
        st, j3 = req(base, "POST", "/api/docs/rt/export", rt)
        check("导入后可导出", st == 200, "%s B" % j3.get("size"))
    else:
        check("语料存在", False, corpus)

    print("\n[7] 前端页面")
    try:
        with urllib.request.urlopen(base + "/", timeout=20) as r:
            html = r.read().decode("utf-8")
        check("index 200", r.status == 200, "%d B" % len(html))
        for key in ("PIC 画板", "btnExport", "btnImport", "layerBar",
                    "shapeList", "TOOLS"):
            check("页面含 %s" % key, key in html)
    except Exception as e:
        check("index 可访问", False, str(e))

    print("\n" + "=" * 74)
    if FAILS:
        print("失败 %d 项: %s" % (len(FAILS), ", ".join(FAILS)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
