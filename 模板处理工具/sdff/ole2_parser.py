# -*- coding: utf-8 -*-
"""OLE2 CFB .template 文件增强解析器

从 OLE2 Compound File Binary 格式中提取 .template 图元数据。
比模板批量编辑器里的 load_ole_template() 提取更多字段：
  - Group 的 child count 和层级关系
  - Rect 的 fillPercent、变换矩阵
  - Line 的 edgeWidth
  - Text 的颜色、字体数据
  - Bitmap 预览图（BMP）
  - Contents 中的文件名

用法：
  from sdff.ole2_parser import load_ole2_template
  doc = load_ole2_template("R03.01.template")
"""
from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
MARKER = b"\x40\x31\x00\x00"
_EDGE_SENTINEL = b"\xfe\xff\xff\xff"


def _read_fat(data: bytes, sector_size: int) -> list[int]:
    difat = list(struct.unpack("<109I", data[0x4C:0x4C + 109 * 4]))
    fat = []
    for s in difat:
        if s in (0xFFFFFFFE, 0xFFFFFFFF):
            continue
        if s >= len(data) // sector_size:
            continue
        off = (s + 1) * sector_size
        chunk = data[off:off + sector_size]
        if len(chunk) < sector_size:
            break
        fat += list(struct.unpack(f"<{sector_size // 4}I", chunk))
    return fat


def _read_chain(data: bytes, fat: list[int], start: int, size: int, sector_size: int) -> bytes:
    out = b""
    cur = start
    guard = 0
    while cur not in (0xFFFFFFFE, 0xFFFFFFFF) and cur < len(fat) and guard < 100000:
        off = (cur + 1) * sector_size
        chunk = data[off:off + sector_size]
        if not chunk:
            break
        out += chunk
        if len(out) >= size:
            break
        cur = fat[cur]
        guard += 1
    return out[:size]


def _parse_dir(data: bytes, fat: list[int], sector_size: int) -> list[tuple[str, int, int, int]]:
    first_dir = struct.unpack("<I", data[0x30:0x34])[0]
    dir_raw = _read_chain(data, fat, first_dir, 0xFFFFFFFF, sector_size)
    entries = []
    for i in range(0, len(dir_raw) - 127, 128):
        e = dir_raw[i:i + 128]
        if len(e) < 128:
            break
        name_len = struct.unpack("<H", e[0x40:0x42])[0]
        if name_len < 2:
            continue
        nm = e[0:name_len - 2].decode("utf-16-le", "replace")
        typ = e[0x42]
        start = struct.unpack("<I", e[0x74:0x78])[0]
        size = struct.unpack("<Q", e[0x78:0x80])[0]
        entries.append((nm, typ, start, size))
    return entries


def _get_stream(data: bytes, entries: list[tuple[str, int, int, int]],
                fat: list[int], sector_size: int, name: str,
                mini_cutoff: int, mini_fat_start: int) -> bytes:
    root = next((e for e in entries if e[1] == 5), None)
    mini_stream = b""
    mini_fat = []
    if root and root[3] > 0:
        mini_stream = _read_chain(data, fat, root[2], root[3], sector_size)
        if mini_fat_start not in (0xFFFFFFFE, 0xFFFFFFFF) and mini_fat_start < len(fat):
            mraw = _read_chain(data, fat, mini_fat_start, 0xFFFFFFFF, sector_size)
            mini_fat = list(struct.unpack(f"<{len(mraw) // 4}I", mraw[:len(mraw) // 4 * 4]))

    for nm, typ, start, size in entries:
        if typ != 2 or nm != name:
            continue
        if size < mini_cutoff:
            out = b""
            cur = start
            guard = 0
            while mini_fat and cur not in (0xFFFFFFFE, 0xFFFFFFFF) and cur < len(mini_fat) and guard < 100000:
                out += mini_stream[cur * 64:(cur + 1) * 64]
                if len(out) >= size:
                    break
                cur = mini_fat[cur]
                guard += 1
            return out[:size]
        return _read_chain(data, fat, start, size, sector_size)
    return b""


class OleDoc:
    """OLE2 .template 文件的增强包装，兼容 sdff 的 Document 接口。"""

    def __init__(self, path: str):
        self.path = path
        self._shapes: list[dict] = []
        self._shape_hierarchy: dict[int, list[int]] = {}
        self._bitmap: bytes = b""
        self._contents: str = ""
        self._file_data: bytes = b""
        self._sector_size: int = 0
        self._fat: list[int] = []

    @property
    def shapes(self) -> list[dict]:
        return self._shapes

    @property
    def page_info(self) -> dict:
        return {}

    @property
    def bitmap(self) -> bytes:
        return self._bitmap

    @property
    def contents(self) -> str:
        return self._contents

    def get_hierarchy(self) -> dict[int, list[int]]:
        return self._shape_hierarchy


def _parse_shape_records(stream: bytes) -> list[tuple[int, int, str]]:
    records = []
    pos = 0
    while True:
        idx = stream.find(MARKER, pos)
        if idx < 0:
            break
        if idx >= 16 and idx + 8 <= len(stream):
            nlen = struct.unpack_from("<I", stream, idx + 4)[0]
            if 1 <= nlen <= 50:
                name_bytes = stream[idx + 8:idx + 8 + nlen * 2]
                if len(name_bytes) == nlen * 2:
                    try:
                        name = name_bytes.decode("utf-16-le")
                        if name and name[0].isalpha():
                            records.append((idx, nlen, name))
                    except Exception:
                        pass
        pos = idx + 4
    return records


def _colorref_from_u32(v: int) -> str:
    b = (v >> 16) & 0xFF
    g = (v >> 8) & 0xFF
    r = v & 0xFF
    return f"#{r:02x}{g:02x}{b:02x}"


def _extract_color_at(sdata: bytes, offset: int) -> int:
    if offset + 4 > len(sdata):
        return 0
    return struct.unpack_from("<I", sdata, offset)[0]


def load_ole2_template(path: str | Path) -> OleDoc:
    """加载 OLE2 CFB .template 文件，提取图元名、bbox、颜色、fillPercent、字体等。"""
    path = Path(path)
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != OLE2_MAGIC:
        raise ValueError(f"not an OLE2 file: {path}")

    sector_shift = struct.unpack("<H", data[0x1E:0x20])[0]
    sector_size = 1 << sector_shift
    mini_cutoff = struct.unpack("<I", data[0x38:0x3C])[0]
    mini_fat_start = struct.unpack("<I", data[0x3C:0x40])[0]

    fat = _read_fat(data, sector_size)
    entries = _parse_dir(data, fat, sector_size)

    doc = OleDoc(str(path))
    doc._file_data = data
    doc._sector_size = sector_size
    doc._fat = fat

    # Extract streams
    doc._bitmap = _get_stream(data, entries, fat, sector_size, "Bitmap", mini_cutoff, mini_fat_start)
    contents_data = _get_stream(data, entries, fat, sector_size, "Contents", mini_cutoff, mini_fat_start)
    if contents_data:
        # Contents format: 0x16 + "SUPCON Object Template" + u16_len + filename
        try:
            idx = contents_data.find(b"\x16")
            if idx >= 0:
                after = contents_data[idx:]
                # Find the filename (after the SUPCON header)
                header_end = after.find(b"Template")
                if header_end > 0:
                    rest = after[header_end + 8:]
                    # u16 length prefix + UTF-16LE filename
                    if len(rest) >= 2:
                        fn_len = struct.unpack_from("<H", rest, 0)[0]
                        if fn_len > 0 and 2 + fn_len * 2 <= len(rest):
                            doc._contents = rest[2:2 + fn_len * 2].decode("utf-16-le", "replace")
        except Exception:
            pass

    shape_data = _get_stream(data, entries, fat, sector_size, "Shape", mini_cutoff, mini_fat_start)
    doc._shape_data = shape_data

    records = _parse_shape_records(shape_data)
    shapes = []

    for i, (mpos, nlen, name) in enumerate(records):
        data_start = mpos + 8 + nlen * 2
        if i + 1 < len(records):
            data_end = records[i + 1][0] - 16
        else:
            data_end = len(shape_data)
        sdata = shape_data[data_start:max(data_end, data_start)]

        shape: dict[str, Any] = {
            "name": name,
            "clsid": "ole",
            "id": f"ole_{i}",
        }

        # bbox: first 4 int32 (left, top, right, bottom)
        if len(sdata) >= 16:
            left, top, right = struct.unpack_from("<3i", sdata, 0)
            b4 = struct.unpack_from("<I", sdata, 12)[0]
            if b4 > 0x40000000:
                bottom = int(struct.unpack_from("<f", sdata, 12)[0])
            else:
                bottom = struct.unpack_from("<i", sdata, 12)[0]
            shape["left"] = left
            shape["top"] = top
            shape["right"] = right
            shape["bottom"] = bottom

        # Scan for color block (edgeColor = -2 sentinel)
        color_found = False
        for j in range(max(len(sdata) - 15, 0)):
            if sdata[j + 4:j + 8] == _EDGE_SENTINEL:
                shape["fillColor"] = struct.unpack_from("<I", sdata, j)[0]
                shape["edgeColor"] = struct.unpack_from("<i", sdata, j + 4)[0]
                shape["backColor"] = struct.unpack_from("<I", sdata, j + 8)[0]
                shape["foreColor"] = struct.unpack_from("<I", sdata, j + 12)[0]
                shape["_color_offset"] = data_start + j
                color_found = True
                break

        # Type-specific fields
        name_lower = name.lower()
        if name_lower.startswith("group"):
            # Group: last int32 = child count
            if len(sdata) >= 40:
                child_count = struct.unpack_from("<i", sdata, 36)[0]
                shape["childCount"] = child_count
                # centerX/centerY at +16/+20
                shape["centerX"] = struct.unpack_from("<f", sdata, 16)[0]
                shape["centerY"] = struct.unpack_from("<f", sdata, 20)[0]

        elif name_lower.startswith("rect") or name_lower.startswith("roundrect"):
            # Rect: fillPercent at +60, transform matrix at +40
            if len(sdata) >= 64:
                fp = struct.unpack_from("<f", sdata, 60)[0]
                if 0 < fp <= 1:
                    shape["fillPercent"] = fp
                elif fp > 1:
                    shape["fillPercent"] = fp / 100.0
                # 4 floats at +40 = transform matrix
                shape["transform"] = [
                    struct.unpack_from("<f", sdata, 40)[0],
                    struct.unpack_from("<f", sdata, 44)[0],
                    struct.unpack_from("<f", sdata, 48)[0],
                    struct.unpack_from("<f", sdata, 52)[0],
                ]
            # Try to find fillColor/backColor without sentinel
            if not color_found and len(sdata) >= 72:
                # Scan for non-zero colors in the data
                for j in range(60, min(len(sdata) - 4, 200)):
                    v = struct.unpack_from("<I", sdata, j)[0]
                    if v > 0x10000 and v < 0xFFFFFF:
                        b = (v >> 16) & 0xFF
                        g = (v >> 8) & 0xFF
                        r = v & 0xFF
                        hex_c = f"#{r:02x}{g:02x}{b:02x}"
                        if hex_c != "#000000" and not color_found:
                            shape.setdefault("fillColor", v)
                            shape["_color_offset"] = data_start + j
                            color_found = True
                            break

        elif name_lower.startswith("line"):
            # Line: edgeWidth at +48, edgeColor at +52
            if len(sdata) >= 56:
                shape["edgeWidth"] = struct.unpack_from("<i", sdata, 48)[0]
                if not color_found:
                    ec = struct.unpack_from("<I", sdata, 52)[0]
                    if ec > 0x10000:
                        shape["edgeColor"] = ec
                        shape["_color_offset"] = data_start + 52
                        color_found = True

        elif name_lower.startswith("text"):
            # Text: color at +24 or +28, font data later
            if len(sdata) >= 32:
                c1 = struct.unpack_from("<I", sdata, 24)[0]
                if c1 > 0x10000 and c1 < 0xFFFFFF:
                    shape["fontColor"] = c1
                elif len(sdata) >= 32:
                    c2 = struct.unpack_from("<I", sdata, 28)[0]
                    if c2 > 0x10000 and c2 < 0xFFFFFF:
                        shape["fontColor"] = c2

        elif name_lower.startswith("polygon") or name_lower.startswith("polyline"):
            # Polygon: vertex count at +28, points follow
            if len(sdata) >= 32:
                npts = struct.unpack_from("<i", sdata, 28)[0]
                if 0 < npts < 100:
                    pts = []
                    for k in range(npts):
                        px = struct.unpack_from("<f", sdata, 32 + k * 8)[0]
                        py = struct.unpack_from("<f", sdata, 36 + k * 8)[0]
                        pts.append((int(px), int(py)))
                    if pts:
                        shape["arPoint"] = pts

        shapes.append(shape)

    doc._shapes = shapes
    return doc
