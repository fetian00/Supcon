# -*- coding: utf-8 -*-
"""VF Web 化后端：FastAPI 服务，复用 sdff 包提供 .pic 加载/导出 API。

启动：
    python -m uvicorn web.backend.main:app --reload --port 8000
"""
from __future__ import annotations
import os
import sys
import threading
from pathlib import Path
from typing import Any

# 让后端能直接 import 项目根目录的 sdff 包
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import sdff
from sdff import load, write, EditSession, dumps
from sdff.container import Array, Byte, NumericList, NumericDict
from sdff.shapes import iter_shapes, shape_tag, bbox, TAG_FIELDS
from sdff.render import colorref

#: 可编辑的颜色字段（COLORREF，BGR 序）→ 前端可 UE 编辑
#: 注意：foreColor 必须包含在内——「去3D化」要把 backColor 与 foreColor 同设白色，
#: 若遗漏会导致字符串未转成 COLORREF，写回后 VF 无法识别（文件损坏）。
COLOR_FIELDS = ("fillColor", "backColor", "edgeColor", "foreColor", "fontColor")
#: 可编辑的文本字段
TEXT_FIELDS = ("content", "caption")


def _jsonable(value):
    """把 sdff 解析出的值转成 JSON 可序列化形式。"""
    if isinstance(value, Array):
        return {"__array__": True, "flag": value.flag, "hex": value.data.hex()}
    if isinstance(value, (Byte,)):
        return int(value)
    if isinstance(value, (NumericList, NumericDict)):
        return _jsonable(list(value) if isinstance(value, list) else dict(value))
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, bytes):
        return value.hex()
    return value

app = FastAPI(title="VF Web Backend", version="0.1.0")
# CORS 只放行本机来源：前端由本服务同源提供（127.0.0.1 / localhost 任意端口）。
# 不再使用 "*"——否则任意网页都能借浏览器驱动本机服务读写工程文件（2026-11-23 修复）。
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$",
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _host_guard(request, call_next):
    """只接受 Host 为本机的请求，阻断 DNS rebinding 类攻击。

    CORS 只约束「带 Origin 的跨域请求」，防不住 DNS rebinding（浏览器认为
    同源、Host 却是攻击者域名），所以在应用层再校验一次 Host。
    """
    host = request.headers.get("host", "")
    hostname = host.rsplit(":", 1)[0].strip("[]").lower()
    if hostname not in ("127.0.0.1", "localhost", "::1"):
        return JSONResponse(
            status_code=403,
            content={"detail": f"forbidden host: {hostname}"})
    return await call_next(request)

# 工作区：.pic 文件所在的目录。默认为 ROOT/PIC用例，可由
# `一键解析.pyw` 交付时通过 /api/workspace 切换为本次解析的输出目录，
# 也可用环境变量 VF_WORKSPACE 覆盖（便于后端单独启动/自测）。
#: 列举 .pic 时要跳过的子目录——BGTemplate 里也是 .pic（背景模板），
#: 不排除会把模板当成画面卡片列出来。
_EXCLUDED_DIRS = ("BGTemplate",)


def _default_workspace() -> Path:
    env = os.environ.get("VF_WORKSPACE", "").strip()
    return Path(env) if env else (ROOT / "PIC用例")


_WORKSPACE: Path = _default_workspace()
# uvicorn 多线程读写 _WORKSPACE 的简单互斥（修复：模块级可变全局无同步）
_WS_LOCK = threading.Lock()
# 保存串行化：并发 save 同一 .pic 时避免「读-改-写」竞态互相覆盖
_SAVE_LOCK = threading.Lock()


def get_workspace() -> Path:
    with _WS_LOCK:
        return _WORKSPACE


def set_workspace(path: str | os.PathLike[str]) -> Path:
    """切换工作区；目录不存在时抛 400。返回规整后的绝对路径。"""
    global _WORKSPACE
    p = Path(path).expanduser().resolve()
    if not p.is_dir():
        raise HTTPException(status_code=400, detail=f"workspace not a directory: {p}")
    with _WS_LOCK:
        _WORKSPACE = p
    return p


def _is_excluded(p: Path) -> bool:
    """路径的任一段落在 _EXCLUDED_DIRS 中即视为排除（大小写不敏感）。"""
    parts = {seg.lower() for seg in p.parts}
    return any(d.lower() in parts for d in _EXCLUDED_DIRS)


class ShapePatch(BaseModel):
    """图素修改请求。

    三种模式可任意组合（同时给出则按 平移 → 字段 的顺序都应用）：
    - 位置平移：dx + dy（拖拽移动图素）
    - 字段修改：field + value（如改位号、改颜色、改文本）
    - 两者皆可：先平移再改字段，一条 patch 表达一次复合编辑
    """
    shape_id: int
    field: str | None = None
    value: Any = None
    dx: int | None = None
    dy: int | None = None


class SaveRequest(BaseModel):
    """保存请求：一组字段修改。"""
    patches: list[ShapePatch]


class WorkspaceRequest(BaseModel):
    """工作区切换请求：目标目录绝对路径（由一键解析交付时调用）。"""
    root: str


def _hex_to_colorref(value: str) -> int:
    """前端颜色选择器返回 `#RRGGBB` → 转回 Windows COLORREF (0x00BBGGRR)。

    严格校验：任何无法解析的输入都抛 ValueError，绝不把字符串写进二进制字段
    （写进去会让 .pic 在 VisualField 里无法打开）。
    """
    v = value.lstrip("#").strip()
    if len(v) != 6:
        raise ValueError(f"颜色格式须为 #RRGGBB，收到 {value!r}")
    try:
        r, g, b = int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
    except ValueError as exc:
        raise ValueError(f"颜色值含非法十六进制字符：{value!r}") from exc
    return (b << 16) | (g << 8) | r


def _coerce_value(field: str, value: Any) -> Any:
    """字段写入前的类型规整：颜色字段强制 hex → COLORREF，其余原样。

    颜色字段若收到非 hex 字符串，直接抛错而不是原样写入——
    写错类型会产生 VF 打不开的 .pic 文件。
    """
    if field in COLOR_FIELDS:
        if isinstance(value, str):
            return _hex_to_colorref(value)
        if not isinstance(value, int):
            raise ValueError(f"{field} 需要整数 COLORREF 或 #RRGGBB，收到 {type(value).__name__}")
    return value


def _find_pic(name: str) -> Path:
    """按文件名在工作区查找 .pic。

    查找顺序：``ws/name`` → ``ws/PIC/name`` → 递归兜底。
    递归兜底时排除 BGTemplate（背景模板本身是 .pic，不能被当作画面）。

    安全：name 必须是纯文件名——含路径分隔符、盘符或 ``..`` 的输入一律 400，
    防止 ``..\\..\\`` 穿越到工作区外读写任意文件（2026-11-23 修复）。
    """
    if (not name or name in (".", "..")
            or any(sep in name for sep in ("/", "\\", ":"))
            or ".." in name):
        raise HTTPException(status_code=400, detail=f"illegal pic name: {name}")
    ws = get_workspace()
    ws_root = ws.resolve()
    candidates = [ws / name, ws / "PIC" / name]
    # 允许只传 stem（无扩展名）
    if not name.lower().endswith(".pic"):
        candidates += [ws / f"{name}.pic", ws / "PIC" / f"{name}.pic"]
    for p in candidates:
        if p.is_file():
            # 双保险：即使未来候选规则变化，也确保解析结果不逃出工作区
            rp = p.resolve()
            if rp != ws_root and ws_root not in rp.parents:
                raise HTTPException(
                    status_code=400, detail=f"pic outside workspace: {name}")
            return p
    # 兜底：递归按 basename 精确匹配（rglob 限定在工作区内，天然无穿越）
    target = name if name.lower().endswith(".pic") else f"{name}.pic"
    for p in ws.rglob("*.pic"):
        if p.name == target and not _is_excluded(p):
            return p
    raise HTTPException(status_code=404, detail=f"pic not found: {name}")


def _load_doc(name: str, p: Path | None = None):
    """加载 .pic：优先从 .ai_draft（累积修改），否则从原文件。

    p 可传入已解析好的路径，避免调用方与本函数各查一次 _find_pic。
    """
    p = p if p is not None else _find_pic(name)
    draft = p.with_suffix(p.suffix + ".ai_draft")
    source = draft if draft.exists() else p
    return load(str(source)), source


@app.get("/api/pic/list")
def list_pics():
    """列出工作区下的 .pic 文件（递归，排除 BGTemplate 里的背景模板）。

    返回 basename 形式的文件名（去重排序），前端据此显示画面卡片。
    """
    ws = get_workspace()
    names: set[str] = set()
    for p in ws.rglob("*.pic"):
        if _is_excluded(p):
            continue
        names.add(p.name)
    return {"pics": sorted(names)}


@app.get("/api/pic/{name}/info")
def pic_info(name: str):
    """返回 .pic 的基本信息 + 图素列表（结构化，供前端编辑）。"""
    p = _find_pic(name)
    doc, source = _load_doc(name, p)

    shapes = []
    for s in iter_shapes(doc.shapes):
        box = bbox(s)
        # 颜色字段：返回带 hex 与 raw 的结构，前端可直接用 color picker + 写回原始 int
        colors = {}
        for f in COLOR_FIELDS:
            v = s.get(f)
            if isinstance(v, int):
                colors[f] = {"raw": v, "hex": colorref(v) or "#000000"}
        # 文本字段
        texts = {f: s[f] for f in TEXT_FIELDS if isinstance(s.get(f), str)}
        shapes.append({
            "id": s.get("id"),
            "name": s.get("name", ""),
            "clsid": str(s.get("clsid")) if s.get("clsid") is not None else None,
            "left": box[0] if box else None,
            "top": box[1] if box else None,
            "right": box[2] if box else None,
            "bottom": box[3] if box else None,
            "tag": shape_tag(s),
            "fields": {
                f: s[f] for f in TAG_FIELDS if f in s
            },
            "colors": colors,
            "texts": texts,
        })

    result = {
        "name": p.name,
        "source": source.name,
        "page_info": _jsonable(doc.page_info),
        "shape_count": len(shapes),
        "tag_count": sum(1 for s in shapes if s["tag"]),
        "shapes": _jsonable(shapes),
    }
    return JSONResponse(content=result)


@app.get("/api/pic/{name}/svg")
def pic_svg(name: str):
    """返回 .pic 渲染后的 SVG 字符串（查看模式）。

    传入 pic_path 让渲染器按同级目录自动搜索背景模板（BGTemplate）；
    工作区存在 UserTemplate/ 时显式指定位号面板/阀门等外部模板目录，
    否则这些动态图素会渲染缺失。
    """
    p = _find_pic(name)
    doc, source = _load_doc(name, p)
    user_tpl = get_workspace() / "UserTemplate"
    svg = sdff.to_svg(
        doc,
        pic_path=str(p),
        ref_template_dir=str(user_tpl) if user_tpl.is_dir() else None,
    )
    return JSONResponse(content={
        "name": p.name,
        "source": source.name,
        "width": doc.page_info.get("docWidth", 1920),
        "height": doc.page_info.get("docHeight", 960),
        "svg": svg,
    })


@app.post("/api/pic/{name}/save")
def pic_save(name: str, req: SaveRequest):
    """应用一组字段修改并写回 .pic（写到 .ai_draft，不覆盖原文件）。

    多次保存会累积修改：优先从 .ai_draft 加载，首次保存才从原 .pic 加载。
    全程持 _SAVE_LOCK 串行化；落盘走临时文件 + os.replace 原子替换，
    避免并发保存竞态与写一半崩溃留下损坏的 draft。
    """
    p = _find_pic(name)
    out_path = p.with_suffix(p.suffix + ".ai_draft")

    with _SAVE_LOCK:
        # 优先从 .ai_draft 加载（累积之前的修改），否则从原文件加载
        source = out_path if out_path.exists() else p
        doc = load(str(source))
        sess = EditSession(doc)

        # 按 shape id 建立索引
        shape_by_id = {s.get("id"): s for s in iter_shapes(doc.shapes)}

        for patch in req.patches:
            shape = shape_by_id.get(patch.shape_id)
            if shape is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"shape id {patch.shape_id} not found")
            # 位置平移模式（可与字段修改同时存在）
            if patch.dx is not None or patch.dy is not None:
                sess.move_shape(shape, patch.dx or 0, patch.dy or 0)
            # 字段修改模式
            if patch.field is not None:
                try:
                    value = _coerce_value(patch.field, patch.value)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                sess.set_field(shape, patch.field, value)

        info = sess.validate()
        tmp = out_path.with_name(out_path.name + ".tmp")
        try:
            sess.save(str(tmp), as_draft=False)
            os.replace(tmp, out_path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    return {
        "written": str(out_path),
        "size": out_path.stat().st_size,
        "validation": info,
        "applied_patches": len(req.patches),
        "source": source.name,
    }


@app.get("/api/workspace")
def workspace_get():
    """查询当前工作区路径。"""
    ws = get_workspace()
    return {"root": str(ws), "exists": ws.is_dir()}


@app.post("/api/workspace")
def workspace_set(req: WorkspaceRequest):
    """切换工作区（一键解析交付本次输出目录时调用）。"""
    p = set_workspace(req.root)
    return {"root": str(p), "exists": p.is_dir()}


@app.get("/api/health")
def health():
    return {"status": "ok", "sdff_version": sdff.__version__}


# 挂载前端静态文件（如果有 dist 目录）
DIST = ROOT / "web" / "frontend" / "dist"
if DIST.exists():
    app.mount("/", StaticFiles(directory=str(DIST), html=True), name="frontend")
