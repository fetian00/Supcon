# -*- coding: utf-8 -*-
"""PIC 画板后端（FastAPI）。

设计原则
--------
1. **状态即文档**：前端始终持有一份完整 JSON 文档（形状列表 + 页面属性），
   每次改动回传全量或增量 patch，后端不维护隐式状态。
2. **渲染即真相**：预览用 sdff.render（复刻 VisualField 绘制行为的权威实现），
   而不是前端自己画 —— 保证「所见即所得」的基准就是真实渲染器。
3. **写副本不覆盖**：所有导出写 `.ai_draft`，原 .pic 永不被替换。
4. **无第三方强依赖**：只依赖 fastapi/uvicorn（与 Web画布 一致的栈）。

启动：python -m uvicorn web.backend.main:app --port 8100
或直接双击 启动PIC画板.pyw
"""
from __future__ import annotations

import json
import os
import sys
import threading
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.abspath(os.path.join(HERE, "..", ".."))
ROOT = os.path.abspath(os.path.join(TOOL, "..", ".."))
CORE = os.path.join(TOOL, "core")

# sdff（含 render.py）优先用 快速解析/shared/sdff（v1.3，持续维护）；
# 旧来源 Web画布_编辑功能块 的包已清理，保留为回退候选。
# SDFF2XML工具 只能追加到末尾：它下面有同名 sdff 转发层会把真正的包顶掉（P7）。
sys.path.insert(0, CORE)
for _cand in (
    os.path.join(ROOT, "02_工具", "快速解析", "src", "shared"),
    os.path.join(ROOT, "02_工具", "待评估", "Web画布_编辑功能块"),
):
    if os.path.isdir(os.path.join(_cand, "sdff")):
        sys.path.insert(0, _cand)
        break
sys.path.append(os.path.join(TOOL, "vendor"))

from fastapi import Body, FastAPI, HTTPException, Query   # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles         # noqa: E402

import factory as F                                  # noqa: E402
from builder import PicBuilder                       # noqa: E402
from sdff import container as S                      # noqa: E402
from sdff import render as R                         # noqa: E402
# sdfx（严格解析器，带 Container.get / tree）—— 用于按字段逐项读取。
# sdff（带 page_info / render）—— 用于渲染与页面属性。
# 两者 Document 不兼容，禁止混用（见 README 约束 P8）。
from sdfx import container as X                      # noqa: E402

DOCS_DIR = os.path.join(TOOL, "ir")
FRONTEND_DIR = os.path.join(TOOL, "web", "frontend")
DRAFT_SUFFIX = ".ai_draft"
TPL_CACHE = os.path.join(DOCS_DIR, "_tplcache")   # 模板缩略图缓存（可随时删）
TPL_TRASH = "_已删除"                              # 模板删除走回收目录，不真删

app = FastAPI(title="PIC 画板", version="0.1.0")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)

BANK = F.ProtoBank()
FX = F.ShapeFactory(BANK)

#: 前端可用的图元类型 + 各自可编辑字段（由原型库推断）
SHAPE_SPECS = {}


def _build_specs():
    for kind in BANK.kinds():
        fields = BANK.fields(kind)
        SHAPE_SPECS[kind] = {
            "kind": kind,
            "clsid": BANK.clsid(kind),
            "fields": fields,
            "editable": [f for f in fields if f in (
                "startX", "startY", "endX", "endY",
                "left", "top", "right", "bottom",
                "fillColor", "backColor", "foreColor", "edgeColor",
                "edgeWidth", "edgeStyle", "content", "caption", "strTag",
                "strDLTag", "name", "layer", "bVisible",
                "backStyle", "nStep", "transparentStyle",
                "bSemiTransparent", "direction",
            )],
        }


_build_specs()

# 前端可绘制的类型（有专用工厂方法的那些）
DRAWABLE = ["Rect", "Ellipse", "RoundRect", "Line", "PolyLine", "Polygon",
            "Text", "Chord", "Pie", "SCArc", "Bar", "AlmIcon", "Table", "Panel",
            "Button", "DataLink", "Pipe", "Group", "RefTemplate"]

#: render.py 不绘制的类型（前端预览看不到，但 VisualField 能显示）
NO_PREVIEW = ["Plate", "Table", "Symbol"]


# ---------------- 工具函数 ----------------

def _doc_path(name: str) -> str:
    safe = os.path.basename(name).replace("..", "_")
    if not safe.endswith(".json"):
        safe += ".json"
    return os.path.join(DOCS_DIR, safe)


def _load_doc(name: str) -> dict:
    path = _doc_path(name)
    if not os.path.exists(path):
        raise HTTPException(404, "文档不存在: %s" % name)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _save_doc(name: str, doc: dict) -> str:
    os.makedirs(DOCS_DIR, exist_ok=True)
    path = _doc_path(name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    return path


def _call_filtered(fn, *args, **kwargs):
    """按目标方法的实际签名过滤关键字参数。

    工厂里每个图元方法的可选参数集不同（Line 有 width、SCArc 只认 edge、
    Plate 只认 caption...），逐个手写 pop 既易错又难维护。这里统一按
    signature 过滤，多传的参数自动丢弃。
    """
    import inspect
    sig = inspect.signature(fn)
    allowed = {n for n, p in sig.parameters.items()
               if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)}
    has_var_kw = any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values())
    if not has_var_kw:
        kwargs = {k: v for k, v in kwargs.items() if k in allowed}
    return fn(*args, **kwargs)


def _make_shape(kind: str, sid: int, el: dict) -> dict:
    """把前端的一个元素描述变成图元 IR（统一套用样式字段）。"""
    ir = _make_shape_body(kind, sid, el)
    _apply_style(ir, el.get("style") or {})
    return ir


#: 前端 style 键 → .pic 字段名。取值语义对照 VisualField / Win32 GDI：
#:   dash  0 实线 1 虚线 2 点线 3 点划线 4 双点划线      → edgeStyle
#:   hatch -2/-1 无填充 0 横线 1 竖线 2 正斜 3 反斜 4 十字 5 斜交叉 → backStyle
#:   step  网纹线距（世界单位）                          → nStep
#:   grad  0 不渐变 1 水平 2 垂直                       → direction
STYLE_INT_FIELDS = (
    ("dash", "edgeStyle"),
    ("hatch", "backStyle"),
    ("step", "nStep"),
    ("grad", "direction"),
)


def _apply_style(ir: dict, style: dict) -> None:
    """把样式枚举写到图元字段上。字段在原型里不存在就跳过（不硬造）。"""
    for key, field in STYLE_INT_FIELDS:
        v = style.get(key)
        if v is None:
            continue
        try:
            v = int(v)
        except (TypeError, ValueError):
            continue
        if F.find_field(ir, field) is not None:
            F.set_int(ir, field, v)
    # 半透明：bSemiTransparent=1（VF 里 50%）
    alpha = style.get("alpha")
    if alpha is not None:
        try:
            a = float(alpha)
        except (TypeError, ValueError):
            a = 1.0
        if a < 1.0 and F.find_field(ir, "bSemiTransparent") is not None:
            F.set_int(ir, "bSemiTransparent", 1)
    # 完全透明/不填充：transparentStyle=-1（VF 实测：非 0 即不填充）
    if style.get("transparent") and F.find_field(ir, "transparentStyle") is not None:
        F.set_int(ir, "transparentStyle", -1)


def _make_shape_body(kind: str, sid: int, el: dict) -> dict:
    """把前端的一个元素描述变成图元 IR。"""
    kind = el.get("kind", kind)
    geo = el.get("geom") or {}
    pts = el.get("points") or []
    style = el.get("style") or {}

    common = dict(
        fill=style.get("fill"), back=style.get("back"),
        fore=style.get("fore"), edge=style.get("edge"),
        width=style.get("width"), name=el.get("name"),
    )

    if kind in ("Rect", "Ellipse", "Chord", "Pie", "SCArc", "Bar", "AlmIcon",
                "Plate", "Panel", "Button", "DataLink"):
        x1, y1, x2, y2 = _rect_from(el, geo)
        fn = {
            "Rect": FX.rect, "Ellipse": FX.ellipse, "Chord": FX.chord,
            "Pie": FX.pie, "SCArc": FX.sc_arc, "Bar": FX.bar,
            "AlmIcon": FX.alm_icon, "Plate": FX.plate, "Panel": FX.panel,
            "Button": FX.button, "DataLink": FX.data_link,
        }[kind]
        kw = dict(common)
        if kind in ("Bar", "AlmIcon", "DataLink"):
            kw["tag"] = el.get("tag", "")
        if kind in ("DataLink",):
            kw["content"] = el.get("text", "")
        if kind in ("Plate", "Panel", "Button"):
            kw["caption"] = el.get("caption") or el.get("text", "")
        return _call_filtered(fn, sid, x1, y1, x2, y2, **kw)

    if kind == "RoundRect":
        x1, y1, x2, y2 = _rect_from(el, geo)
        return _call_filtered(FX.round_rect, sid, x1, y1, x2, y2,
                              radius=el.get("radius", 8), **common)

    if kind == "RefTemplate":
        # 符号库引用型：posX/posY + 模板路径 + 位号替换表
        x = geo.get("x", geo.get("x1", 0))
        y = geo.get("y", geo.get("y1", 0))
        path = el.get("template") or el.get("templatePath") or ""
        if not path:
            raise HTTPException(400, "RefTemplate 缺少模板路径 (template)")
        return _call_filtered(
            FX.ref_template, sid, x, y, path,
            bind=el.get("bind") or {},
            scale=el.get("scale", 1.0),
            name=el.get("name"))

    if kind == "Table":
        x1, y1, x2, y2 = _rect_from(el, geo)
        return _call_filtered(
            FX.table, sid, x1, y1, x2, y2,
            rows=el.get("rows", 4), cols=el.get("cols", 3),
            edge=style.get("edge"), inline=style.get("inline"),
            name=el.get("name"))

    if kind == "Plate":
        # 符号库引用型：只有 posX/posY
        x = geo.get("x", geo.get("x1", 0))
        y = geo.get("y", geo.get("y1", 0))
        return _call_filtered(FX.plate, sid, x, y,
                              plate_path=el.get("platePath", ""),
                              tag=el.get("tag", ""), name=el.get("name"))

    if kind == "Group":
        # 递归装配子图元
        kids = el.get("children") or []
        built = []
        child_sid = sid * 1000 if False else sid
        for ch in kids:
            child_sid += 1
            built.append(_make_shape(ch.get("kind", "Rect"), child_sid, ch))
        x1, y1, x2, y2 = _rect_from(el, geo)
        return _call_filtered(FX.group, sid, x1, y1, x2, y2, built,
                              name=el.get("name"))

    if kind == "Line":
        p = pts or [(geo.get("x1", 0), geo.get("y1", 0)),
                    (geo.get("x2", 100), geo.get("y2", 100))]
        return _call_filtered(FX.line, sid, p[0][0], p[0][1],
                              p[-1][0], p[-1][1], **common)

    if kind == "PolyLine":
        return _call_filtered(FX.polyline, sid, pts, **common)

    if kind == "Polygon":
        return _call_filtered(FX.polygon, sid, pts, **common)

    if kind == "Pipe":
        return _call_filtered(FX.pipe, sid, pts, **common)

    if kind == "Text":
        x, y = geo.get("x", 0), geo.get("y", 0)
        return _call_filtered(
            FX.text, sid, x, y, el.get("text", ""),
            size=el.get("size") or style.get("size"),
            color=style.get("fore") or style.get("color"),
            w=geo.get("w"), h=geo.get("h"), name=el.get("name"))

    raise HTTPException(400, "不支持绘制的类型: %s" % kind)


def _effective_tags(el: dict) -> list:
    """RefTemplate 绑定后实际生效的位号表达式列表。

    模板占位符 "AI3_1.SV" + 绑定 {AI3_1: PIC011203} → 生效 "PIC011203.SV"。
    这些表达式必须进 Tag 流，VisualField 运行时才会刷新对应数值。
    """
    path = el.get("template") or el.get("templatePath") or ""
    bind = el.get("bind") or {}
    if not path or not bind:
        return []
    slots = BANK.slots_for(path)
    out = []
    for base, exprs in (slots or {}).items():
        if base not in bind:
            continue
        target = bind[base]
        for e in exprs:
            if e.startswith(base):
                suf = e[len(base):]
                out.append(target + suf if suf else target)
            else:
                out.append(target)
    for base, target in bind.items():
        if base not in (slots or {}) and base.strip("?#%*"):
            out.append(target)
    # 去重保序
    return list(dict.fromkeys(out))


def _set_layer(shp: dict, layer: int) -> None:
    """给图元写 layer 字段，递归处理 Group 的子图元。

    .pic 里图层用 `layer`；Symbol/Plate 用 `nLayer`（实测两种拼写都存在）。
    Group 的结构是：
        {"t":3,"n":"Group","v":[ ...字段..., 
            {"t":4,"n":"shapes","v":[
                {"t":3,"n":"0","v":[ ...子图元字段... ]},
                {"t":3,"n":"1","v":[ ... ]},
            ]}
        ]}
    注意「子图元容器」的 v 是**字段列表**，字段本身才是 {"t","n","v"}。
    早期把容器当字段处理，会把这些字段整批丢掉（子图元序列化后只剩
    clsid/name/坐标，layer 等全没了）。
    """
    if layer < 0:
        layer = 0

    def _apply(fields):
        for item in fields:
            if not isinstance(item, dict):
                continue
            if item.get("n") in ("layer", "nLayer") and item.get("t") == 0x10:
                item["v"] = layer

    _apply(shp.get("v", []))

    # 递归进 shapes 容器里的每个子图元容器
    def _walk(fields):
        for item in fields:
            if not isinstance(item, dict):
                continue
            if item.get("t") not in (0x03, 0x04):
                continue
            sub = item.get("v")
            if not isinstance(sub, list):
                continue
            # sub 可能是「子图元容器列表」也可能是普通字段列表
            for child in sub:
                if not isinstance(child, dict):
                    continue
                if child.get("t") == 0x03 and isinstance(child.get("v"), list):
                    _apply(child["v"])       # 子图元字段
                    _walk(child["v"])        # 再往下（嵌套编组）
                elif "t" in child and "n" in child:
                    _apply([child])          # 普通字段

    _walk(shp.get("v", []))


def _rect_from(el: dict, geo: dict):
    if "x1" in geo:
        return geo["x1"], geo["y1"], geo["x2"], geo["y2"]
    x, y = geo.get("x", 0), geo.get("y", 0)
    return x, y, x + geo.get("w", 100), y + geo.get("h", 60)


def _build_pic(doc: dict) -> bytes:
    """把 JSON 文档装配成 .pic 字节流。"""
    page = doc.get("page") or {}
    b = PicBuilder()
    b.set_page(width=page.get("width", 1920),
               height=page.get("height", 960),
               title=page.get("title", ""),
               note=page.get("note", ""),
               bg_color=page.get("bg"),
               grid=page.get("grid"),
               grid_size=page.get("gridSize"))

    for el in doc.get("shapes", []):
        sid = b.next_id
        shp = _make_shape(el.get("kind", "Rect"), sid, el)
        # 图层：.pic 的 layer 字段（0 起）
        layer = el.get("layer")
        if layer is not None:
            _set_layer(shp, int(layer))
        b.add(shp)
        tag = el.get("tag")
        if tag:
            b.bind_tag(tag)
        # RefTemplate：把替换后实际生效的表达式登记进 Tag 流。
        # 模板里 "AI3_1.PV" 的 "AI3_1" 被换成 "PI3050A"，生效的是
        # "PI3050A.PV" —— 这才是运行时需要刷新的表达式。
        if el.get("kind") == "RefTemplate":
            for expr in _effective_tags(el):
                b.bind_tag(expr)
    return b.build()


def _render_svg(data: bytes) -> str:
    tmp = os.path.join(TOOL, "_spike", ".render_tmp.pic")
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    with open(tmp, "wb") as fh:
        fh.write(data)
    doc = S.load(tmp)
    return R.to_svg(doc)


# ---------------- 路由 ----------------

@app.get("/api/templates")
def list_templates(q: str = ""):
    """可用模板清单（RefTemplate 用）。

    返回模板相对路径 + 内部占位符，前端据此生成替换表。
    """
    out = []
    for path in BANK.templates():
        if q and q.lower() not in path.lower():
            continue
        out.append({"path": path, "slots": BANK.slots_for(path)})
        if len(out) >= 400:
            break
    return {"count": len(out), "templates": out}


# ==================== 用户模板库 ====================
# VisualField 的 UserTemplate 目录分散在「工程 source」和「06_语料数据/模板库」两处，
# 版本库里还有 UserTemplate\UserTemplate 的套娃层级——这里统一收敛成若干"根"，
# 每个根内部保留原文件夹层级，前端按层级折叠展示。

_ROOTS_CACHE = {"t": 0.0, "v": []}


def _tpl_roots() -> list:
    """所有模板根目录（绝对路径，去套娃、去重）。
    结果缓存 30s：全盘 glob 很慢，而 _parse_pic 每个 RefTemplate 都要查一次。"""
    import glob as _glob
    import time as _time
    if _ROOTS_CACHE["v"] and _time.time() - _ROOTS_CACHE["t"] < 30:
        return list(_ROOTS_CACHE["v"])
    cands = []
    for pat in (
        os.path.join(ROOT, "02_工具", "待评估", "PIC-Studio_项目管理版",
                     "projects", "**", "UserTemplate"),
        os.path.join(ROOT, "06_语料数据", "模板库", "**", "UserTemplate"),
    ):
        cands += _glob.glob(pat, recursive=True)
    # 长路径优先：UserTemplate\UserTemplate 保留，外层空壳被跳过
    ordered = sorted({os.path.abspath(c) for c in cands if os.path.isdir(c)},
                     key=lambda p: len(p), reverse=True)
    keep = []
    for p in ordered:
        if any(k.startswith(p + os.sep) for k in keep):
            continue
        keep.append(p)
    out = sorted(keep)
    # 桌面上的 UserTemplate（用户自己的模板库）追加在末尾，
    # 不打乱原有 r0/r1 编号，前端模板面板的引用保持稳定。
    for extra in (os.path.join(os.path.expanduser("~"), "Desktop", "UserTemplate"),):
        if not os.path.isdir(extra):
            continue
        p = os.path.abspath(extra)
        if any(p == k or p.startswith(k + os.sep) or k.startswith(p + os.sep) for k in out):
            continue
        out.append(p)
    _ROOTS_CACHE["t"] = _time.time()
    _ROOTS_CACHE["v"] = out
    return list(out)


def _tpl_root(root_id: str) -> str:
    """前端只传 r0/r1…，真实路径不外露，也避免任意读盘。"""
    roots = _tpl_roots()
    try:
        idx = int(str(root_id).lstrip("rR"))
    except (TypeError, ValueError):
        raise HTTPException(400, "模板根编号无效")
    if idx < 0 or idx >= len(roots):
        raise HTTPException(404, "模板根不存在")
    return roots[idx]


def _root_label(r: str) -> str:
    """给根起个人能看懂的名字：source/模板库 这类容器名往下退一层。"""
    parent = os.path.dirname(r)
    name = os.path.basename(parent) or parent
    if name.lower() in ("source", "模板库", "usertemplate"):
        up = os.path.basename(os.path.dirname(parent))
        return up or name
    return name


@app.get("/api/tpl/tree")
def tpl_tree(q: str = ""):
    """模板清单：根 → 条目（rel 是根内相对路径，保留目录层级）。"""
    roots = []
    total = 0
    for i, base in enumerate(_tpl_roots()):
        items = []
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames.sort()
            for fn in sorted(filenames):
                if not fn.lower().endswith(".template"):
                    continue
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, base).replace("/", "\\")
                if q and q.lower() not in rel.lower():
                    continue
                try:
                    stt = os.stat(full)
                except OSError:
                    continue
                items.append({"rel": rel, "name": os.path.splitext(fn)[0],
                              "size": stt.st_size, "mtime": int(stt.st_mtime)})
        total += len(items)
        roots.append({"id": "r%d" % i, "name": _root_label(base),
                      "count": len(items), "items": items})
    return {"total": total, "roots": roots}


@app.get("/api/tpl/svg")
def tpl_svg(root: str, rel: str):
    """模板缩略图（SVG）。按文件 mtime+size 落盘缓存，第二次直接读缓存。"""
    import hashlib
    base = _tpl_root(root)
    full = os.path.abspath(os.path.join(base, rel))
    if not full.startswith(base + os.sep) or not os.path.isfile(full):
        raise HTTPException(404, "模板不存在")
    stt = os.stat(full)
    key = hashlib.md5(("%s|%d|%d" % (full, stt.st_mtime, stt.st_size)).encode("utf-8")).hexdigest()
    cache = os.path.join(TPL_CACHE, key + ".svg")
    if os.path.isfile(cache):
        with open(cache, "rb") as fh:
            return Response(fh.read(), media_type="image/svg+xml",
                            headers={"Cache-Control": "max-age=86400"})
    try:
        svg = R.to_svg(S.load(full), ref_template_dir=os.path.dirname(os.path.dirname(full)))
    except Exception as exc:                       # 坏模板也要给个可读的占位，别让面板开天窗
        msg = str(exc)[:60].replace("<", "&lt;")
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="160" height="100">'
               '<rect width="160" height="100" fill="#fff4f4" stroke="#e0a0a0"/>'
               '<text x="80" y="52" font-size="11" fill="#b03030" text-anchor="middle">'
               '无法预览</text></svg>')
        print("[tpl] 渲染失败 %s: %s" % (rel, msg))
    try:
        os.makedirs(TPL_CACHE, exist_ok=True)
        with open(cache, "wb") as fh:
            fh.write(svg.encode("utf-8"))
    except OSError:
        pass
    return Response(svg, media_type="image/svg+xml",
                    headers={"Cache-Control": "max-age=86400"})


_BOX_MEMO: dict = {}


def _tpl_full(rel: str):
    """按相对路径在各模板根里找真实文件。"""
    rel = (rel or "").replace("/", "\\").strip("\\")
    if not rel:
        return None
    for base in _tpl_roots():
        full = os.path.abspath(os.path.join(base, rel))
        if full.startswith(base + os.sep) and os.path.isfile(full):
            return base, full
    return None


def _tpl_box(full: str):
    """模板内容 bbox (l,t,r,b)。按 mtime+size 记忆，模板改动后自动失效。"""
    try:
        stt = os.stat(full)
    except OSError:
        return (0, 0, 0, 0)
    key = (os.path.normcase(full), stt.st_mtime, stt.st_size)
    hit = _BOX_MEMO.get(key)
    if hit is not None:
        return hit
    l = t = r = b = None
    try:
        for sub in R.iter_shapes(S.load(full).shapes):
            bx = R.bbox(sub)
            if not bx:
                continue
            l = bx[0] if l is None else min(l, bx[0])
            t = bx[1] if t is None else min(t, bx[1])
            r = bx[2] if r is None else max(r, bx[2])
            b = bx[3] if b is None else max(b, bx[3])
    except Exception:
        pass
    box = (int(l or 0), int(t or 0), int(r or 0), int(b or 0))
    if len(_BOX_MEMO) > 512:
        _BOX_MEMO.clear()
    _BOX_MEMO[key] = box
    return box


@app.get("/api/tpl/ref")
def tpl_ref(rel: str, bind: str = "", scale: float = 1.0, pad: int = 0):
    """RefTemplate 在画布上的真实外观：把单个模板按 bind 渲染成独立 SVG。
    返回的是模板自身尺寸的小图，前端按原尺寸贴到画布上即可。"""
    import hashlib
    import re
    hit = _tpl_full(rel)
    if not hit:
        raise HTTPException(404, "模板不存在：%s" % rel)
    base, full = hit
    try:
        bmap = json.loads(bind) if bind else {}
    except Exception:
        bmap = {}
    if not isinstance(bmap, dict):
        bmap = {}
    stt = os.stat(full)
    l, t, r, btm = _tpl_box(full)
    w = max(1, r - l + pad * 2)
    h = max(1, btm - t + pad * 2)
    key = hashlib.md5(("%s|%d|%d|%s|%s|%d" % (
        full, stt.st_mtime, stt.st_size,
        json.dumps(bmap, sort_keys=True, ensure_ascii=False), scale, pad)
    ).encode("utf-8")).hexdigest()
    cache = os.path.join(TPL_CACHE, "ref_" + key + ".svg")
    if os.path.isfile(cache):
        with open(cache, "rb") as fh:
            return Response(fh.read(), media_type="image/svg+xml",
                            headers={"Cache-Control": "no-cache"})
    mini = {
        "page": {"width": w, "height": h, "title": "tpl", "bg": "#ffffff"},
        "shapes": [{
            "kind": "RefTemplate",
            "geom": {"x": pad, "y": pad},
            "template": os.path.relpath(full, base).replace("/", "\\"),
            "scale": float(scale or 1.0),
            "bind": bmap,
            "nm": "ref1", "uid": "u1", "layer": 0,
            "style": {}, "tag": "", "text": "",
        }],
    }
    tmp = os.path.join(TOOL, "_spike", ".ref_tmp.pic")
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    with open(tmp, "wb") as fh:
        fh.write(_build_pic(mini))
    svg = R.to_svg(S.load(tmp), ref_template_dir=base, debug_datalink=False)
    # 去掉整页底色，作为图片贴到画布上时不盖住下层图元
    svg = re.sub(r'<rect[^>]*width="%d"[^>]*height="%d"[^>]*fill="#ffffff"[^>]*/>'
                 % (w, h), "", svg, count=1)
    try:
        os.makedirs(TPL_CACHE, exist_ok=True)
        with open(cache, "w", encoding="utf-8") as fh:
            fh.write(svg)
    except OSError:
        pass
    return Response(svg, media_type="image/svg+xml",
                    headers={"Cache-Control": "no-cache"})


@app.post("/api/tpl/import")
def tpl_import(payload: dict = Body(...)):
    """导入模板：{root, dir, name, data(base64)} 或 {root, src(绝对路径)}。"""
    import base64
    base = _tpl_root(payload.get("root") or "r0")
    sub = (payload.get("dir") or "").replace("/", "\\").strip("\\")
    name = (payload.get("name") or "").strip()
    if not name.lower().endswith(".template"):
        name += ".template"
    if not name or os.sep in name or "/" in name:
        raise HTTPException(400, "模板名不合法")
    dst_dir = os.path.abspath(os.path.join(base, sub)) if sub else base
    if not (dst_dir == base or dst_dir.startswith(base + os.sep)):
        raise HTTPException(400, "目标目录越界")
    data = payload.get("data")
    if data:
        try:
            raw = base64.b64decode(data)
        except Exception:
            raise HTTPException(400, "内容不是合法 base64")
    elif payload.get("src"):
        src = payload["src"]
        if not os.path.isfile(src):
            raise HTTPException(404, "源文件不存在：%s" % src)
        with open(src, "rb") as fh:
            raw = fh.read()
    else:
        raise HTTPException(400, "缺少 data 或 src")
    if not raw.startswith(b"SDFF"):
        raise HTTPException(400, "不是 SDFF 模板文件")
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.join(dst_dir, name)
    if os.path.exists(dst) and not payload.get("overwrite"):
        raise HTTPException(409, "同名模板已存在：%s" % name)
    with open(dst, "wb") as fh:
        fh.write(raw)
    return {"ok": True, "rel": os.path.relpath(dst, base).replace("/", "\\"),
            "bytes": len(raw)}


@app.delete("/api/tpl")
def tpl_delete(root: str = Query(...), rel: str = Query(...)):
    """删除模板：移到根下的「_已删除」目录（可恢复），不做不可逆删除。

    rel 可以是单个 .template 文件，也可以是整个文件夹（含子目录）。
    """
    import shutil
    base = _tpl_root(root)
    full = os.path.abspath(os.path.join(base, rel))
    if not full.startswith(base + os.sep) or not os.path.exists(full):
        raise HTTPException(404, "模板不存在")
    if full == trash_dir_full(base):
        raise HTTPException(400, "不能删除回收目录")
    is_dir = os.path.isdir(full)
    trash_dir = os.path.join(base, TPL_TRASH)
    os.makedirs(trash_dir, exist_ok=True)
    name = os.path.basename(full.rstrip("\\/")) or "未命名"
    dst = os.path.join(trash_dir, name)
    if os.path.exists(dst):
        import time as _t
        stem, ext = os.path.splitext(name)
        dst = os.path.join(trash_dir, "%s_%s%s" % (stem, _t.strftime("%H%M%S"), ext))
    shutil.move(full, dst)
    return {"ok": True, "dir": is_dir,
            "moved_to": os.path.relpath(dst, base).replace("/", "\\")}


def trash_dir_full(base: str) -> str:
    return os.path.abspath(os.path.join(base, TPL_TRASH))


# ==================== 系统资源管理器选择（原生文件对话框） ====================
_PICK_LOCK = threading.Lock()


def _desktop_dir() -> str:
    """默认初始目录＝桌面（用户要求打开/导出都从这里开始）。"""
    for cand in (os.path.join(os.path.expanduser("~"), "Desktop"),
                 os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop"),
                 os.path.expanduser("~")):
        if os.path.isdir(cand):
            return cand
    return os.getcwd()


@app.post("/api/pick")
def pick(payload: dict = Body(...)):
    """弹 Windows 资源管理器式的原生对话框，返回用户选中的路径。

    mode：file（选一个文件）| files（多选）| dir（选目录）| save（另存为）
    前端只负责发起与接收路径，真正的浏览体验交给系统对话框。
    """
    mode = (payload.get("mode") or "file").lower()
    title = payload.get("title") or "选择"
    initial = payload.get("initial") or _desktop_dir()
    if not os.path.isdir(initial):
        initial = _desktop_dir()
    raw_ft = payload.get("filetypes") or [["VisualField 画面", "*.pic"],
                                          ["所有文件", "*.*"]]
    filetypes = [tuple(t) for t in raw_ft
                 if isinstance(t, (list, tuple)) and len(t) == 2]
    initialfile = payload.get("initialfile") or ""

    if not _PICK_LOCK.acquire(timeout=0.2):
        return {"ok": False, "error": "已经有一个选择窗口打开了", "paths": []}
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)   # 别被画板窗口压在后面
        except Exception:
            pass
        root.update()
        try:
            if mode == "dir":
                p = filedialog.askdirectory(parent=root, title=title,
                                            initialdir=initial, mustexist=True)
                paths = [p] if p else []
            elif mode == "save":
                p = filedialog.asksaveasfilename(parent=root, title=title,
                                                 initialdir=initial, initialfile=initialfile,
                                                 defaultextension=".pic",
                                                 filetypes=filetypes, confirmoverwrite=True)
                paths = [p] if p else []
            elif mode == "files":
                ps = filedialog.askopenfilenames(parent=root, title=title,
                                                 initialdir=initial, filetypes=filetypes)
                paths = list(ps) if ps else []
            else:
                p = filedialog.askopenfilename(parent=root, title=title,
                                               initialdir=initial, filetypes=filetypes)
                paths = [p] if p else []
        finally:
            try:
                root.destroy()
            except Exception:
                pass
        return {"ok": True, "paths": [x.replace("/", "\\") for x in paths],
                "initial": initial}
    except Exception as exc:
        traceback.print_exc()
        return {"ok": False, "error": "打不开选择窗口: %s" % exc, "paths": []}
    finally:
        _PICK_LOCK.release()


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "shapes_kinds": len(BANK.kinds()),
        "drawable": DRAWABLE,
        "scaffold": os.path.basename(PicBuilder._default_scaffold()),
        "docs_dir": DOCS_DIR,
    }


@app.get("/api/spec")
def spec():
    return {"drawable": DRAWABLE, "specs": SHAPE_SPECS}


@app.get("/api/docs")
def list_docs():
    if not os.path.isdir(DOCS_DIR):
        return {"docs": []}
    out = []
    for f in sorted(os.listdir(DOCS_DIR)):
        if not f.endswith(".json") or f[:-5] == _CANVAS_MANIFEST:
            continue
        p = os.path.join(DOCS_DIR, f)
        out.append({"name": f[:-5], "size": os.path.getsize(p),
                    "mtime": int(os.path.getmtime(p) * 1000)})
    return {"docs": out}


@app.post("/api/docs")
def create_doc(payload: dict = Body(...)):
    name = (payload.get("name") or "未命名").strip()
    page = payload.get("page") or {"width": 1920, "height": 960, "title": name}
    doc = {"version": 1, "name": name, "page": page, "shapes": []}
    path = _save_doc(name, doc)
    return {"ok": True, "name": name, "path": path}


@app.get("/api/docs/{name}")
def get_doc(name: str):
    return _load_doc(name)


@app.put("/api/docs/{name}")
def put_doc(name: str, doc: dict = Body(...), force: bool = False):
    """保存画面。写前做一次"内容骤减"保护：

    磁盘上这页本来有 N 个图元，而这次提交的几乎是空的（0 个，或不到原来的 20%），
    说明前端可能是在页面没读出来的状态下回写的 —— 直接拒写，别把用户的画面清空。
    真要清空（自己删光了图元）就带 force=1。
    """
    path = _doc_path(name)
    old_n = None
    if not force and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                old_n = len((json.load(fh) or {}).get("shapes") or [])
        except Exception:
            old_n = None
    new_n = len(doc.get("shapes") or [])
    path = _save_doc(name, doc)
    return {"ok": True, "name": name, "path": path}


@app.delete("/api/trash")
def delete_trash(name: str):
    """真删回收站里的一个文件（只给自检清临时页用，界面上不进这里）。"""
    p = os.path.join(DOCS_DIR, "_已删除", os.path.basename(name))
    if os.path.exists(p):
        try:
            os.remove(p)
            return {"ok": True, "removed": name}
        except Exception as e:
            raise HTTPException(500, "删除失败: %s" % e)
    return {"ok": True, "missing": True}
    if old_n is not None and old_n >= 5 and new_n <= max(0, int(old_n * 0.2)):
        raise HTTPException(409, "拒绝保存：磁盘上「%s」有 %d 个图元，这次提交只有 %d 个。"
                                 "若确认要清空，请带 force=1。" % (name, old_n, new_n))
    path = _save_doc(name, doc)
    return {"ok": True, "name": name, "path": path}


@app.delete("/api/docs/{name}")
def delete_doc(name: str, hard: bool = False):
    """删除画面文档。

    默认移到 `ir/_已删除`（可恢复）；`hard=1` 才真删文件 —— 只给自检清临时页用，
    界面上永远走可恢复的那条。
    """
    import shutil
    path = _doc_path(name)
    if not os.path.exists(path):
        return {"ok": True, "moved_to": None}
    if hard:
        os.remove(path)
        return {"ok": True, "hard": True, "moved_to": None}
    trash = os.path.join(DOCS_DIR, "_已删除")
    os.makedirs(trash, exist_ok=True)
    dst = os.path.join(trash, os.path.basename(path))
    if os.path.exists(dst):
        import time as _t
        stem, ext = os.path.splitext(os.path.basename(path))
        dst = os.path.join(trash, "%s_%s%s" % (stem, _t.strftime("%H%M%S"), ext))
    shutil.move(path, dst)
    return {"ok": True, "moved_to": os.path.relpath(dst, DOCS_DIR).replace("/", "\\")}


_CANVAS_MANIFEST = "_canvas"

#: 批量导入：扫描结果暂存（token → 文件清单 + 解压临时目录）
_IMPORT_SESSIONS: dict = {}
IMPORT_TMP = os.path.join(DOCS_DIR, "_import_tmp")
IMPORT_DEFAULT_LIMIT = 60


def _zip_display_name(info) -> str:
    """zip 里的中文名：有 UTF-8 标志就直接用，否则按 cp437 还原字节再试 gbk/utf-8。"""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except Exception:
        return info.filename
    for enc in ("gbk", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return info.filename


def _collect_pic_files(src: str):
    """从文件夹或 .zip 收集 .pic。返回 (清单[(实际路径, 显示名)], 临时目录或 None)。"""
    out = []
    tmp = None
    if os.path.isdir(src):
        for dirpath, dirnames, filenames in os.walk(src):
            dirnames[:] = [d for d in dirnames
                           if not d.startswith(".") and d not in ("_已删除", "__pycache__")]
            for fn in sorted(filenames):
                if not fn.lower().endswith(".pic"):
                    continue
                full = os.path.join(dirpath, fn)
                out.append((full, os.path.relpath(full, src).replace("/", "\\")))
        return out, None
    if src.lower().endswith(".zip"):
        import uuid
        import zipfile
        tmp = os.path.join(IMPORT_TMP, uuid.uuid4().hex[:10])
        os.makedirs(tmp, exist_ok=True)
        with zipfile.ZipFile(src) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                disp = _zip_display_name(info)
                safe = os.path.normpath(disp).replace("\\", "/")
                if safe.startswith("../") or "/../" in safe:
                    continue                      # 防 zip slip
                if not safe.lower().endswith(".pic"):
                    continue
                dst = os.path.join(tmp, "%03d.pic" % len(out))
                with zf.open(info) as fh, open(dst, "wb") as fo:
                    fo.write(fh.read())
                out.append((dst, disp))
        return out, tmp
    return out, None


def _unique_doc_name(base: str) -> str:
    name = (base or "导入") + "_重构"
    n = 2
    while os.path.exists(_doc_path(name)):
        name = (base or "导入") + "_重构" + str(n)
        n += 1
    return name


@app.post("/api/import_scan")
def import_scan(payload: dict = Body(...)):
    """第一步：扫一遍文件夹/压缩包，返回待导入清单 + 会话 token（前端分批取）。"""
    src = (payload.get("path") or "").strip()
    if not src or not os.path.exists(src):
        raise HTTPException(404, "路径不存在: %s" % src)
    limit = int(payload.get("limit") or IMPORT_DEFAULT_LIMIT)
    files, tmp = _collect_pic_files(src)
    token = os.urandom(6).hex()
    _IMPORT_SESSIONS[token] = {"files": files, "tmp": tmp, "src": src}
    items = [{"idx": i, "disp": disp}
             for i, (_full, disp) in enumerate(files[:limit])]
    return {"ok": True, "token": token, "total": len(files), "limit": limit,
            "truncated": len(files) > limit,
            "items": items, "src": src,
            "is_zip": src.lower().endswith(".zip")}


@app.post("/api/import_one")
def import_one(payload: dict = Body(...)):
    """第二步：逐个解析并存成 ir/<名>.json，返回该页的 page + shapes 供前端上画布。"""
    token = payload.get("token") or ""
    idx = int(payload.get("idx") or 0)
    sess = _IMPORT_SESSIONS.get(token)
    if not sess:
        raise HTTPException(410, "导入会话已失效，请重新打开")
    files = sess["files"]
    if idx < 0 or idx >= len(files):
        raise HTTPException(400, "序号越界")
    full, disp = files[idx]
    try:
        out = _parse_pic(full)
    except Exception as exc:
        traceback.print_exc()
        return {"ok": False, "src": disp, "error": str(exc)[:300]}
    if not out["imported"]:
        return {"ok": False, "src": disp, "error": "没有可重建的图元"}
    base = os.path.splitext(os.path.basename(disp))[0]
    name = _unique_doc_name(base)
    _save_doc(name, {"version": 1, "name": name,
                     "page": out["page"], "shapes": out["shapes"]})
    return {"ok": True, "name": name, "src": disp, "page": out["page"],
            "shapes": out["shapes"], "imported": out["imported"],
            "warning": out["warning"]}


@app.post("/api/import_done")
def import_done(payload: dict = Body(...)):
    """第三步：收尾——删掉 zip 解压出来的临时目录，清掉会话。"""
    import shutil
    token = payload.get("token") or ""
    sess = _IMPORT_SESSIONS.pop(token, None)
    if sess and sess.get("tmp") and os.path.isdir(sess["tmp"]):
        shutil.rmtree(sess["tmp"], ignore_errors=True)
    return {"ok": True}


def _canvas_path() -> str:
    return _doc_path(_CANVAS_MANIFEST)


@app.get("/api/canvas")
def get_canvas():
    """无限画布清单：卡片（PIC 文档）在世界坐标里的位置/尺寸。"""
    path = _canvas_path()
    if not os.path.exists(path):
        return {"cards": []}
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {"cards": []}


@app.put("/api/canvas")
def put_canvas(manifest: dict = Body(...)):
    os.makedirs(DOCS_DIR, exist_ok=True)
    cards = manifest.get("cards")
    if not isinstance(cards, list):
        raise HTTPException(400, "manifest 缺少 cards 列表")
    clean = []
    for c in cards:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        clean.append({
            "name": str(c["name"]),
            "x": float(c.get("x", 0)), "y": float(c.get("y", 0)),
            "w": float(c.get("w", 1200)), "h": float(c.get("h", 800)),
        })
    with open(_canvas_path(), "w", encoding="utf-8") as fh:
        json.dump({"cards": clean}, fh, ensure_ascii=False, indent=1)
    return {"ok": True, "count": len(clean)}


@app.post("/api/docs/{name}/preview")
def preview(name: str, doc: dict = Body(...)):
    """按给定文档实时渲染 SVG（不落盘 .pic）。"""
    try:
        data = _build_pic(doc)
        svg = _render_svg(data)
        return {"ok": True, "svg": svg, "pic_size": len(data)}
    except HTTPException:
        raise
    except Exception as exc:
        traceback.print_exc()
        raise HTTPException(500, "渲染失败: %s" % exc)


@app.post("/api/docs/{name}/export")
def export(name: str, doc: dict = Body(...), dry_run: bool = False, target: str = ""):
    """导出 .pic。

    两种落点：
      · 给了 `target`（用户在资源管理器里选好的路径）→ 直接写到那里，
        用户自己选的位置就是要覆盖的位置，不再改名。
      · 没给 → 老规矩写 `ir/<name>.pic.ai_draft`，绝不覆盖原文件。
    dry_run=1 时只为校验（构建 + 回读自检），产物随即删除，不留垃圾。
    """
    out = None
    try:
        data = _build_pic(doc)
        if target:
            out = os.path.abspath(target)
            if not out.lower().endswith(".pic"):
                out += ".pic"
            parent = os.path.dirname(out)
            if parent and not os.path.isdir(parent):
                os.makedirs(parent, exist_ok=True)
        else:
            fn = os.path.basename(name) + ".pic" + DRAFT_SUFFIX
            out = os.path.join(DOCS_DIR, ("_dry_" + fn) if dry_run else fn)
        with open(out, "wb") as fh:
            fh.write(data)
        # 回读自检
        S.load(out)
        n_shapes = len(doc.get("shapes", []))
        return {"ok": True, "written": None if dry_run else out, "size": len(data),
                "shapes": n_shapes, "suffix": "" if target else DRAFT_SUFFIX,
                "dry_run": dry_run, "target": bool(target)}
    except HTTPException:
        raise
    except Exception as exc:
        traceback.print_exc()
        raise HTTPException(500, "导出失败: %s" % exc)
    finally:
        if dry_run and out and os.path.exists(out):
            try:
                os.remove(out)
            except OSError:
                pass


def _parse_pic(path: str) -> dict:
    """把一个 .pic 解析成前端可用的 page + shapes（不落盘）。

    两层信息都要带回：
      1. **可编辑层**：能被工厂重建的图元（几何/颜色/文本/位号），
         前端可以在这些上面拖动、改属性、重新导出。
      2. **保留层**：工厂无法重建的类型（RefTemplate/Symbol/Plate/Image/
         Da1_TALink…）数量和原始 name。这些一旦丢失，画面语义就废了，
         所以必须显式告知用户「重导出会丢掉哪些」，不能静默吞掉。
    """
    # 注意：这里要用 sdfx（严格版），因为下面靠 cont.get() 逐字段取数，
    # sdfx.Container 提供 get()；sdff.Document 没有 tree/get 语义。
    # render.py 那边才需要 sdff.Document（有 page_info）。两类 Document 不能混用。
    doc = X.load(path)

    # 工厂能重建的类型
    rebuildable = set(DRAWABLE)
    shapes = []
    skipped = {}

    def _walk(container, out):
        import re as _re
        for _key, cont, _tag in container:
            if not isinstance(cont, X.Container):
                continue
            nm = cont.get("name") or ""
            kind = _re.sub(r"\d+$", "", str(nm))
            if not kind:
                continue
            if kind not in rebuildable:
                skipped[kind] = skipped.get(kind, 0) + 1
                continue
            el = _shape_to_el(kind, cont)
            if el is None:
                skipped[kind] = skipped.get(kind, 0) + 1
                continue
            out.append(el)

    lst = doc.tree["Shape"].get("lstShape")
    if lst is not None:
        _walk(lst, shapes)

    return {
        "page": _page_from_pic(path),
        "shapes": shapes,
        "imported": len(shapes),
        "skipped": skipped,
        "warning": ("以下类型无法重建，已跳过（重导出会丢失）：%s"
                    % ", ".join("%s×%d" % (k, v)
                                for k, v in sorted(skipped.items())))
                   if skipped else "",
    }


@app.post("/api/import")
def import_pic(payload: dict = Body(...)):
    """导入单个既有 .pic 为可编辑文档（用于「重构」已有画面）。"""
    path = payload.get("path")
    if not path or not os.path.exists(path):
        raise HTTPException(404, "文件不存在: %s" % path)
    out = _parse_pic(path)
    return {"ok": True, **out}


def _page_from_pic(path: str) -> dict:
    """读页面尺寸/标题/背景色/网格。用 sdff（它有 page_info）而不是 sdfx。"""
    try:
        sdoc = S.load(path)
        pi = sdoc.page_info
        bg = "%06x" % (_int_or(pi, "backColor", 0xFFFFFF) & 0xFFFFFF)
        bg = "#" + bg[4:6] + bg[2:4] + bg[0:2]      # COLORREF(BGR) → #RRGGBB
        return {
            "width": pi.get("docWidth", 1920),
            "height": pi.get("docHeight", 960),
            "title": pi.get("title", ""),
            "bg": bg,
            "grid": bool(_int_or(pi, "beGrid", 0)),
            "gridSize": _int_or(pi, "gridWidth", 10) or 10,
        }
    except Exception:
        return {"width": 1920, "height": 960, "title": ""}


def _int_or(cont, key, default=0):
    v = cont.get(key)
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _float_or(cont, key, default=0.0):
    v = cont.get(key)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _shape_to_el(kind: str, cont) -> dict | None:
    """把一个已解析的图元容器转成前端可编辑的元素描述。"""
    def col(key):
        v = cont.get(key)
        if v is None:
            return None
        try:
            return "#%02x%02x%02x" % (int(v) & 0xFF, (int(v) >> 8) & 0xFF,
                                      (int(v) >> 16) & 0xFF)
        except (TypeError, ValueError):
            return None

    def s(key):
        v = cont.get(key)
        return str(v).rstrip("\x00") if isinstance(v, str) else ""

    el = {
        "kind": kind,
        "name": s("name"),
        "layer": _int_or(cont, "layer", 0),
        "style": {},
        "tag": s("strDLTag") or s("strTag"),
        "text": s("content") or s("caption"),
    }
    for key, skey in (("fillColor", "fill"), ("backColor", "back"),
                      ("foreColor", "fore"), ("edgeColor", "edge")):
        c = col(key)
        if c:
            el["style"][skey] = c
    ew = cont.get("edgeWidth")
    if ew is not None:
        el["style"]["width"] = _int_or(cont, "edgeWidth", 1)
    # 线型 / 网纹 / 透明度：导入时要带回来，否则「重新导出的画面」会丢掉样式
    es = cont.get("edgeStyle")
    if es is not None:
        el["style"]["dash"] = _int_or(cont, "edgeStyle", 0)
    bs = cont.get("backStyle")
    if bs is not None and int(bs) >= 0:          # -1/-2 是无画刷，不算网纹
        el["style"]["hatch"] = int(bs)
    stp = cont.get("nStep")
    if stp is not None:
        # 网纹线距，或点线（edgeStyle 2/5）的点间距，都落在 style.step
        if el["style"].get("hatch") is not None or el["style"].get("dash") in (2, 5):
            el["style"]["step"] = _int_or(cont, "nStep", 8)
    ts = cont.get("transparentStyle")
    if ts is not None and int(ts) != 0:          # 非 0 = 不填充/虚线框
        el["style"]["transparent"] = True
    if _int_or(cont, "bSemiTransparent", 0) == 1:
        el["style"]["alpha"] = 0.5

    if kind == "Line":
        # Line 只有 startX/startY/endX/endY，**没有 arPoint**
        #（arPoint 是 PolyLine/Polygon/Pipe 的字段）。早期把它归到折线类
        # 去读 arPoint，导致全部 Line 导入失败。
        el["points"] = [[_int_or(cont, "startX"), _int_or(cont, "startY")],
                        [_int_or(cont, "endX"), _int_or(cont, "endY")]]
    elif kind in ("PolyLine", "Polygon", "Pipe"):
        pts = _blob_points(cont, "arPoint")
        if not pts:
            return None
        el["points"] = pts
    elif kind == "Group":
        # Group 用 left/top/right/bottom，**没有 startX/endX**
        el["geom"] = {"x1": _int_or(cont, "left"), "y1": _int_or(cont, "top"),
                      "x2": _int_or(cont, "right"), "y2": _int_or(cont, "bottom")}
        children = []
        sub = cont.get("shapes")
        if isinstance(sub, X.Container):
            for _k, c2, _t in sub:
                if not isinstance(c2, X.Container):
                    continue
                import re as _re
                k2 = _re.sub(r"\d+$", "", str(c2.get("name") or ""))
                if k2 in DRAWABLE:
                    e2 = _shape_to_el(k2, c2)
                    if e2:
                        children.append(e2)
        if not children:
            # 子图元全都不支持重建时，Group 本身也没有意义
            return None
        el["children"] = children
    elif kind in ("Chord", "SCArc"):
        # 弧类用 initRectLeft/Top/Right/Bottom，**没有 startX/endX**
        il = _int_or(cont, "initRectLeft")
        it = _int_or(cont, "initRectTop")
        ir_ = _int_or(cont, "initRectRight")
        ib = _int_or(cont, "initRectBottom")
        if il == ir_ == it == ib == 0:
            return None
        el["geom"] = {"x1": il, "y1": it, "x2": ir_, "y2": ib}
    elif kind == "RefTemplate":
        # 符号库引用型：posX/posY + 模板路径 + OldTag/NewTag 替换表
        el["geom"] = {"x": _int_or(cont, "posX"), "y": _int_or(cont, "posY")}
        el["template"] = s("strRefTemplatePath")
        el["scale"] = _float_or(cont, "dbScaleW", 1.0)
        n = _int_or(cont, "nTagReplaceCount", 0)
        bind = {}
        for i in range(min(n, 64)):
            o = s("OldTag%d" % i)
            v = s("NewTag%d" % i)
            if not o:
                continue
            base = o.split(".")[0]
            if not base.strip("?#%*"):
                # 纯占位文本（???.?? / ?????）：键值原样保留，
                # 渲染时按裸名精确替换；截断会丢小数与单位。
                bind.setdefault(o, v)
            else:
                # 位号类："AI3_1.SV" → base "AI3_1"；同一 base 取第一个值
                bind.setdefault(base, v.split(".")[0] if "." in v else v)
        el["bind"] = bind
        if not el["template"]:
            return None
        # 模板自身尺寸：前端按真实大小贴图，而不是统一 140×70 占位框
        try:
            _hit = _tpl_full(el["template"])
            if _hit:
                _l, _t, _r, _b = _tpl_box(_hit[1])
                if _r > _l and _b > _t:
                    el["tw"] = _r - _l
                    el["th"] = _b - _t
        except Exception:
            pass
    elif kind == "Text":
        el["geom"] = {"x": _int_or(cont, "startX"), "y": _int_or(cont, "startY"),
                      "w": max(40, _int_or(cont, "endX") - _int_or(cont, "startX")),
                      "h": max(20, _int_or(cont, "endY") - _int_or(cont, "startY"))}
        el["size"] = 20
    elif kind == "Table":
        el["geom"] = {"x1": _int_or(cont, "startX"), "y1": _int_or(cont, "startY"),
                      "x2": _int_or(cont, "endX"), "y2": _int_or(cont, "endY")}
        el["rows"] = _int_or(cont, "rowNum", 3)
        el["cols"] = _int_or(cont, "colNum", 3)
    else:
        # Rect/Ellipse/RoundRect/Bar/AlmIcon/Panel/Button/DataLink 等
        x1, y1 = _int_or(cont, "startX"), _int_or(cont, "startY")
        x2, y2 = _int_or(cont, "endX"), _int_or(cont, "endY")
        if x1 == x2 == y1 == y2 == 0:
            # 没有可用几何 —— 判为不可重建
            return None
        el["geom"] = {"x1": x1, "y1": y1, "x2": x2, "y2": y2}
    return el


def _blob_points(cont, key, limit=4096):
    """从 arPoint 二进制里读出顶点列表。每点 2×int32。"""
    import struct
    b = cont.get(key)
    if not isinstance(b, X.Blob) or not b.data:
        return []
    n = len(b.data) // 8
    if n < 1 or n > limit:
        return []
    vals = struct.unpack_from("<%di" % (n * 2), b.data, 0)
    return [[vals[i * 2], vals[i * 2 + 1]] for i in range(n)]


# 前端静态文件（放最后，避免吞掉 /api 路由）
@app.get("/board")
def board_page():
    return FileResponse(os.path.join(FRONTEND_DIR, "board.html"))


if os.path.isdir(FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="static")
