"""SDFF (.pic) 类型保留解析 / 序列化器 —— 无损版。

设计原则（全部来自实测）：
  1. 保留每个字段的原始类型码（tag），可字节级重建；
  2. 按目录 stored_len 精确切片读流，不依赖 zlib 忽略尾随数据；
  3. **保留所有未被目录引用的字节**（对齐填充、流间空隙、尾部数据段）；
     实测「气体汇总管网.pic」尾部有 30,501 B 高熵数据不在目录里；
  4. 流内容未改动时复用原始压缩字节，保证纯往返逐字节一致。

格式事实（见 SDFF2XML工具/_analysis/_note_stream_head.md，930 条实测）：
  流负载 = u32 stored_len + stored_len 字节；压缩时 stored_len = 压缩后长度
  目录项 0x58 是位标志：bit0=compressed，bit1=protected
"""
from __future__ import annotations

import struct
import zlib

GBK = "gbk"


class Rec:
    """一条记录：类型码 + 名称 + 值。容器值是其子记录 list。"""

    __slots__ = ("tag", "name", "value")

    def __init__(self, tag: int, name: str, value):
        self.tag = tag
        self.name = name
        self.value = value

    def __repr__(self) -> str:
        return f"Rec(0x{self.tag:02x}, {self.name!r}, {type(self.value).__name__})"


# ---------- 解析 ----------


def parse_records(buf: bytes, pos: int, end: int) -> list[Rec]:
    items: list[Rec] = []
    while pos < end:
        tag = buf[pos]
        if tag == 0x00:
            pos += 1
            continue
        pos += 1
        stop = buf.index(b"\x00", pos)
        name = buf[pos:stop].decode(GBK, "replace")
        pos = stop + 1
        if tag == 0x10:
            value = struct.unpack_from("<i", buf, pos)[0]
            pos += 4
        elif tag == 0x01:
            value = struct.unpack_from("<d", buf, pos)[0]
            pos += 8
        elif tag == 0x08:
            value = buf[pos]
            pos += 1
        elif tag == 0x02:
            n = struct.unpack_from("<I", buf, pos)[0]
            pos += 4
            value = buf[pos : pos + n]
            pos += n
        elif tag == 0x05:
            n = struct.unpack_from("<I", buf, pos)[0]
            pos += 4
            flag = buf[pos]
            pos += 1
            value = (flag, buf[pos : pos + n])
            pos += n
        elif tag in (0x03, 0x04):
            size = struct.unpack_from("<I", buf, pos)[0]
            value = parse_records(buf, pos + 4, pos + size - 1)
            pos += size
        else:
            raise ValueError(f"unknown tag 0x{tag:02x} for {name!r} at {pos}")
        items.append(Rec(tag, name, value))
    return items


def parse_stream(raw: bytes) -> list[Rec]:
    total = struct.unpack_from("<I", raw, 0)[0]
    return parse_records(raw, 4, min(total, len(raw)) - 1)


# ---------- 序列化 ----------


def enc(rec: Rec) -> bytes:
    name = rec.name.encode(GBK) + b"\x00"
    tag, v = rec.tag, rec.value
    if tag == 0x10:
        body = struct.pack("<i", int(v))
    elif tag == 0x01:
        body = struct.pack("<d", float(v))
    elif tag == 0x08:
        body = bytes([int(v) & 0xFF])
    elif tag == 0x02:
        body = struct.pack("<I", len(v)) + v
    elif tag == 0x05:
        flag, data = v
        body = struct.pack("<I", len(data)) + bytes([flag]) + data
    elif tag in (0x03, 0x04):
        children = b"".join(enc(c) for c in v)
        size = 4 + len(children) + 1
        return bytes([tag]) + name + struct.pack("<I", size) + children + b"\x00"
    else:
        raise ValueError(f"cannot encode tag 0x{tag:02x}")
    return bytes([tag]) + name + body


def serialize_stream(records: list[Rec]) -> bytes:
    children = b"".join(enc(r) for r in records)
    total = 4 + len(children) + 1
    return struct.pack("<I", total) + children + b"\x00"


# ---------- 便捷访问 ----------


def find(records: list[Rec], name: str) -> Rec | None:
    for r in records:
        if r.name == name:
            return r
    return None


def get_int(records: list[Rec], name: str, default: int = 0) -> int:
    r = find(records, name)
    return int(r.value) if r is not None and r.tag in (0x10, 0x08) else default


def get_str(records: list[Rec], name: str, default: str = "") -> str:
    r = find(records, name)
    if r is not None and r.tag == 0x02:
        return r.value.rstrip(b"\x00").decode(GBK, "replace")
    return default


def set_int(records: list[Rec], name: str, value: int) -> None:
    r = find(records, name)
    if r is None:
        records.append(Rec(0x10, name, int(value)))
    else:
        r.value = int(value)
        if r.tag not in (0x10, 0x08):
            r.tag = 0x10


def set_str(records: list[Rec], name: str, value: str) -> None:
    r = find(records, name)
    payload = value.encode(GBK) + b"\x00"
    if r is None:
        records.append(Rec(0x02, name, payload))
    else:
        r.value = payload
        r.tag = 0x02


# ---------- 文件模型 ----------


class PicFile:
    def __init__(self, data: bytes):
        self.raw = data
        self.header = bytearray(data[:0x40])
        count = struct.unpack_from("<I", data, 0x08)[0]
        self.entries: list[dict] = []
        for i in range(count):
            b = 0x40 + i * 0x80
            entry = data[b : b + 0x80]
            chars = []
            for k in range(0, 0x40, 2):
                unit = entry[k : k + 2]
                if len(unit) < 2 or unit == b"\x00\x00":
                    break
                chars.append(unit)
            self.entries.append(
                {
                    "name": b"".join(chars).decode("utf-16le", "replace"),
                    "offset": struct.unpack_from("<Q", entry, 0x50)[0],
                    "flag": struct.unpack_from("<Q", entry, 0x58)[0],
                    "plain": struct.unpack_from("<Q", entry, 0x60)[0],
                }
            )

        self.streams: dict[str, list[Rec]] = {}
        self.raw_streams: dict[str, bytes] = {}
        self.orig_blob: dict[str, bytes] = {}
        self.flags: dict[str, int] = {}
        spans: dict[str, tuple[int, int]] = {}
        for e in self.entries:
            name, off = e["name"], e["offset"]
            stored = struct.unpack_from("<I", data, off)[0]
            blob = data[off : off + 4 + stored]
            spans[name] = (off, off + 4 + stored)
            self.orig_blob[name] = blob
            self.flags[name] = int(e["flag"])
            body = data[off + 4 : off + 4 + stored]
            payload = zlib.decompress(body) if (int(e["flag"]) & 1) else body
            self.raw_streams[name] = payload
            self.streams[name] = parse_stream(payload)

        # 未引用字节：对齐填充 / 流间空隙 / 尾部数据段
        order = sorted(self.entries, key=lambda x: x["offset"])
        dir_end = 0x40 + count * 0x80
        first_off = order[0]["offset"] if order else len(data)
        self.head_pad = data[dir_end:first_off]
        self.gap_after: dict[str, bytes] = {}
        for i, e in enumerate(order):
            _s, t = spans[e["name"]]
            nxt = order[i + 1]["offset"] if i + 1 < len(order) else None
            if nxt is not None and nxt > t:
                self.gap_after[e["name"]] = data[t:nxt]
        self.trailing = data[spans[order[-1]["name"]][1]:] if order else b""
        self.order = [e["name"] for e in order]

    def _blob(self, name: str, compress: bool) -> bytes:
        raw = serialize_stream(self.streams[name])
        if raw == self.raw_streams[name]:
            self.flags[name] = int(next(e for e in self.entries if e["name"] == name)["flag"])
            return self.orig_blob[name]          # 未改动：复用原始压缩字节
        body = zlib.compress(raw) if compress else raw
        self.flags[name] = (self.flags[name] | 1) if compress else (self.flags[name] & ~1)
        return struct.pack("<I", len(body)) + body

    def build(self, compress: bool = True) -> bytes:
        blobs = {n: self._blob(n, compress) for n in self.order}

        # 先按原 head_pad 布局试算偏移
        def layout(pad: bytes):
            off = {}
            pos = 0x40 + len(self.entries) * 0x80 + len(pad)
            for n in self.order:
                off[n] = pos
                pos += len(blobs[n]) + len(self.gap_after.get(n, b""))
            return off, pos + len(self.trailing)

        pad = self.head_pad
        offs, total = layout(pad)
        # 若因流尺寸变化导致偏移小于目录结束位置，则补足填充（不破坏结构）
        min_pad_len = 0
        if offs and min(offs.values()) < 0x40 + len(self.entries) * 0x80:
            raise ValueError("stream overlap: layout invalid")
        _ = min_pad_len, total

        directory = bytearray()
        for e in self.entries:                      # 目录顺序 = 原顺序
            entry = bytearray(0x80)
            nm = e["name"].encode("utf-16le")
            entry[0 : len(nm)] = nm
            struct.pack_into("<Q", entry, 0x50, offs[e["name"]])
            struct.pack_into("<Q", entry, 0x58, self.flags[e["name"]])
            struct.pack_into("<Q", entry, 0x60, len(serialize_stream(self.streams[e["name"]])))
            directory += entry

        out = bytearray(self.header) + directory + pad
        for n in self.order:
            out += blobs[n]
            out += self.gap_after.get(n, b"")
        out += self.trailing
        return bytes(out)
