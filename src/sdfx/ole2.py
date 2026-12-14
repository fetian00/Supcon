# -*- coding: utf-8 -*-
"""OLE2 复合文档 `.template` 支持（SDFF 之外的第二套格式）。

`UserTemplate\\` 下的 148 个 `.template` 魔数是 `D0CF11E0`（OLE2 CFB），
不是 SDFF 容器。原厂 `SDFF2XMLD.exe` **也不支持**（实测 exit=2，只写 148 字节头）。

因此这类文件**没有"原厂保真"目标**，本模块输出的是**语义化 XML**：
与 sdfx 的 SDFF 输出格式不同，但字段完整、类型明确、可直接给脚本消费。

底层解析复用 `sdffcore/ole2_parser.py`（纯 stdlib，解 FAT/DIFAT/目录树）。
"""
from __future__ import annotations

import os

from . import container as C

OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def is_ole2(path) -> bool:
    with open(path, "rb") as fh:
        return fh.read(8) == OLE2_MAGIC


def _parser():
    import sdffcore.ole2_parser as O
    return O


def load_ole2(path):
    """返回 OleDoc（有 .shapes / .page_info / .bitmap / .contents）。"""
    return _parser().load_ole2_template(path)


def _esc(text: str) -> str:
    for a, b in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;")):
        text = text.replace(a, b)
    return text


def _fmt(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        from .xml_writer import fmt_double
        return fmt_double(value)
    return str(value)


def document_to_xml(doc, source=None, *, indent: str = "  ") -> str:
    """OleDoc → 语义化 XML（UTF-8，2 空格缩进）。

    结构：
        <document format="OLE2" source="...">
          <page-info .../>
          <shapes total="N">
            <shape name=... type=... id=...> <fields> <field .../> </fields> </shape>
          </shapes>
          <bitmap bytes="..." width="..." height="..."/>
          <contents>...</contents>
        </document>
    """
    import struct

    out = []
    src = source if source is not None else getattr(doc, "path", "")
    out.append('<?xml version="1.0" encoding="utf-8"?>')
    out.append('<document format="OLE2" source="%s">' % _esc(str(src)))

    pi = getattr(doc, "page_info", None) or {}
    out.append('%s<page-info count="%d"/>' % (indent, len(pi)))

    shapes = list(getattr(doc, "shapes", []) or [])
    out.append('%s<shapes total="%d">' % (indent, len(shapes)))
    for sh in shapes:
        name = sh.get("name", "")
        stype = ""
        for p in ("Group", "Rect", "Line", "Text", "Pipe", "PolyLine", "Polygon",
                  "Ellipse", "Chord", "SCArc", "Button", "Image", "DataLink",
                  "AlmIcon", "RoundRect", "RefTempl", "Bar"):
            if str(name).startswith(p):
                stype = p
                break
        attrs = ['name="%s"' % _esc(str(name))]
        if stype:
            attrs.append('type="%s"' % stype)
        if "id" in sh:
            attrs.append('id="%s"' % _esc(str(sh["id"])))
        out.append("%s%s<shape %s>" % (indent, indent, " ".join(attrs)))
        out.append("%s%s%s<fields>" % (indent, indent, indent))
        for k in sorted(sh.keys()):
            v = sh[k]
            t = ("float" if isinstance(v, float)
                 else "bool" if isinstance(v, bool)
                 else "int" if isinstance(v, int)
                 else "str")
            out.append('%s%s%s%s<field name="%s" type="%s">%s</field>'
                       % (indent, indent, indent, indent, _esc(str(k)), t, _esc(_fmt(v))))
        out.append("%s%s%s</fields>" % (indent, indent, indent))
        out.append("%s%s</shape>" % (indent, indent))
    out.append("%s</shapes>" % indent)

    bmp = getattr(doc, "bitmap", b"") or b""
    # OLE2 的 bitmap 字段前面有一段前缀（长度 u32 + "R01.01.template" 之类文件名，
    # 实测 R01.01 是 23 字节），真 BMP 从第一个 'BM' 开始。这里先定位再解析。
    bm_pos = bmp.find(b"BM") if bmp else -1
    real = bmp[bm_pos:] if bm_pos >= 0 else b""
    if len(real) >= 26 and real[:2] == b"BM":
        w = struct.unpack_from("<i", real, 18)[0]
        h = abs(struct.unpack_from("<i", real, 22)[0])
        bpp = struct.unpack_from("<H", real, 28)[0] if len(real) >= 30 else 0
        out.append('%s<bitmap bytes="%d" prefix="%d" width="%d" height="%d" '
                   'bits_per_pixel="%d"/>'
                   % (indent, len(real), bm_pos, w, h, bpp))
    elif bmp:
        out.append('%s<bitmap bytes="%d" prefix="%d"/>' % (indent, len(bmp), bm_pos))

    contents = getattr(doc, "contents", "") or ""
    if contents:
        out.append("%s<contents>%s</contents>" % (indent, _esc(contents)))

    out.append("</document>")
    return "\n".join(out) + "\n"


def document_to_dict(doc) -> dict:
    """OleDoc → JSON 友好 dict。"""
    import struct
    shapes = list(getattr(doc, "shapes", []) or [])
    bmp = getattr(doc, "bitmap", b"") or b""
    bm_pos = bmp.find(b"BM") if bmp else -1
    bitmap = {"bytes": len(bmp), "prefix": bm_pos}
    if bm_pos >= 0 and len(bmp) - bm_pos >= 26:
        real = bmp[bm_pos:]
        bitmap.update({
            "bmp_bytes": len(real),
            "width": struct.unpack_from("<i", real, 18)[0],
            "height": abs(struct.unpack_from("<i", real, 22)[0]),
            "bits_per_pixel": struct.unpack_from("<H", real, 28)[0] if len(real) >= 30 else 0,
        })
    return {
        "_meta": {
            "source": str(getattr(doc, "path", "")),
            "format": "OLE2",
            "shape_count": len(shapes),
        },
        "page_info": dict(getattr(doc, "page_info", {}) or {}),
        "shapes": [dict(s) for s in shapes],
        "bitmap": bitmap,
        "contents": getattr(doc, "contents", "") or "",
    }


def write_xml(doc, path, source=None) -> None:
    text = document_to_xml(doc, source)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def write_json(doc, path) -> None:
    import json
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(document_to_dict(doc), fh, ensure_ascii=False, indent=2)
        fh.write("\n")
