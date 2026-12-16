# -*- coding: utf-8 -*-
"""SDFF → JSON 导出。

设计（与 XML 输出互补，不是替代）：
  * UTF-8，`ensure_ascii=False`，缩进 2，便于人读与二次开发
  * **保留类型信息**：每个字段标 sdf 类型（1=double, 2=str, 3=object, 4=array,
    5=bytes, 8=byte, 16=int32）
  * **保留原始顺序**：与文件字节一致（XML 那份按类 schema 排序，这里不排）
  * 字节块给 hex + 长度 + 尝试解码（int32 / 坐标点 / LOGFONT / 颜色）
  * 顶层附 `_meta`：文件路径、GUID、FILETIME、流目录（偏移/flag/usize）

用法：
    from sdfx import json_writer
    data = json_writer.document_to_dict(doc)
    json_writer.write(doc, "out.json")
"""
from __future__ import annotations

import json

from . import container as C

TYPE_NAMES = {
    0x01: "double",
    0x02: "string",
    0x03: "object",
    0x04: "array",
    0x05: "bytes",
    0x08: "byte",
    0x10: "int32",
}

TAG_OF_NAME = {
    0x01: 0x01, 0x02: 0x02, 0x03: 0x03, 0x04: 0x04,
    0x05: 0x05, 0x08: 0x08, 0x10: 0x10,
}


def _blob_dict(blob: C.Blob, field_name: str | None = None) -> dict:
    """字节块 → 结构化描述（尽量给出语义解读）。"""
    data = blob.data
    out = {
        "type": "bytes",
        "flag": blob.flag,
        "len": len(data),
        "hex": data.hex().upper(),
    }
    # 常见语义：4 字节整数数组 / 8 字节点数组 / 颜色 / 字体
    if len(data) % 4 == 0 and data:
        import struct
        n = len(data) // 4
        ints = list(struct.unpack_from("<%di" % n, data))
        out["as_int32"] = ints
        if field_name in ("arPoint", "arPointRotate", "pPoint", "pRotatedPtn"):
            if len(data) % 8 == 0:
                out["as_points"] = [{"x": ints[i], "y": ints[i + 1]}
                                    for i in range(0, n, 2)]
        if field_name == "logFont" and len(data) >= 0x3C:
            # LOGFONTW：lfHeight, lfWidth, ..., lfFaceName（UTF-16）
            try:
                face = data[0x28:0x28 + 32].decode("utf-16le", "ignore").rstrip("\x00")
            except Exception:
                face = ""
            out["logfont"] = {
                "height": ints[0],
                "width": ints[1],
                "weight": ints[4] if n > 4 else None,
                "face": face,
            }
    return out


def _node_to_list(node: C.Container) -> list:
    """Container → [(name, value, tag)] 的 JSON 友好描述。"""
    out = []
    for name, value, tag in node:
        out.append(_field_dict(name, value, tag))
    return out


def _field_dict(name, value, tag) -> dict:
    tname = TYPE_NAMES.get(tag, "unknown")
    d = {"name": name, "type": tname}
    if tag == 0x01:
        d["value"] = float(value)
    elif tag == 0x02:
        d["value"] = value
    elif tag == 0x10:
        d["value"] = int(value)
    elif tag == 0x08:
        d["value"] = bool(value)
        d["raw"] = int(value)
    elif tag == 0x05:
        d.update(_blob_dict(value, name))
        d.pop("type", None)
        d["type"] = "bytes"
    elif tag in (0x03, 0x04):
        d["tag"] = tag
        d["fields"] = _node_to_list(value)
    return d


def document_to_dict(doc: C.Document) -> dict:
    """Document → 可 json.dump 的 dict。"""
    out = {
        "_meta": {
            "source": doc.path,
            "format": "SDFF",
            "uuid": C.guid_text(doc.guid),
            "uuid_raw_hex": doc.guid.hex().upper(),
            "created": doc.created.isoformat(sep=" ") if doc.created else None,
            "created_text": C.created_text(doc),
            "filetime": doc.filetime,
            "file_size": None,
            "stream_count": len(doc.order),
        },
        "streams": [],
    }
    for name in doc.order:
        st = doc.streams[name]
        node = doc.tree.get(name)
        out["streams"].append({
            "name": name,
            "offset": st.offset,
            "flag": st.flag,
            "compressed": st.compressed,
            "protected": st.protected,
            "usize": st.usize,
            "stored_len": st.stored_len,
            "fields": _node_to_list(node) if node is not None else [],
        })
    return out


def dumps(doc: C.Document, *, indent: int = 2) -> str:
    return json.dumps(document_to_dict(doc), ensure_ascii=False, indent=indent)


def write(doc: C.Document, path, *, indent: int = 2) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(dumps(doc, indent=indent))
        fh.write("\n")
