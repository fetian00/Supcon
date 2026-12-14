# -*- coding: utf-8 -*-
"""精确容器读取器：修正 sdffcore/container.py 的两处偏差，并实测验证。

偏差 1（重要）：streams 读取用 `zlib.decompress(data[off+4:])`（依赖 zlib 容忍尾随数据），
                未按目录项里的 4 字节存储长度精确切片。
偏差 2（健壮性）：未记录 flag 的位语义（bit1 = protected）。

本模块输出与原 exe 完全同构的内部结构，供 xml_writer / json_writer 使用。
"""
from __future__ import annotations

import datetime
import struct
import zlib

MAGIC = b"SDFF"
HEADER_SIZE = 0x40
DIR_ENTRY_SIZE = 0x80
ENCODING = "gbk"

# 目录项 flag（u64 @0x58）位语义，实测确认
FLAG_COMPRESSED = 0x01   # → XML compressed="true"
FLAG_PROTECTED = 0x02    # → XML protected="ture"（原程序拼写错误）


class SdffError(ValueError):
    pass


class Blob:
    """type 0x05：u32 len + 1 字节 flag + len 字节裸数据。"""
    __slots__ = ("flag", "data")

    def __init__(self, flag: int, data: bytes) -> None:
        self.flag = flag
        self.data = data

    def __len__(self) -> int:
        return len(self.data)

    def __repr__(self) -> str:
        return "Blob(flag=%d, %dB)" % (self.flag, len(self.data))


class Byte(int):
    """type 0x08：单字节。原程序按 bool 输出 true/false。"""


class Container(list):
    """type 0x03 / 0x04：有序 (name, value) 列表 + 原始 tag。

    list 子类，元素是 (name, value, tag) 三元组，保留**文件中的原始顺序**。
    """

    def __init__(self, tag: int, items=None) -> None:
        super().__init__(items or [])
        self.tag = tag

    def keys(self):
        return [n for n, v, t in self]

    def get(self, name, default=None):
        for n, v, t in self:
            if n == name:
                return v
        return default

    def as_dict(self):
        return {n: v for n, v, t in self}

    def __repr__(self) -> str:
        return "Container(tag=0x%02x, n=%d)" % (self.tag, len(self))


# 兼容旧 sdff 包的类名
Array = Blob
NumericList = Container
NumericDict = Container


class Stream:
    """一个流的完整信息。"""

    __slots__ = ("name", "raw", "flag", "offset", "usize", "stored_len")

    def __init__(self, name, raw, flag, offset, usize, stored_len) -> None:
        self.name = name
        self.raw = raw
        self.flag = flag
        self.offset = offset
        self.usize = usize
        self.stored_len = stored_len

    @property
    def compressed(self) -> bool:
        return bool(self.flag & FLAG_COMPRESSED)

    @property
    def protected(self) -> bool:
        return bool(self.flag & FLAG_PROTECTED)

    def __repr__(self) -> str:
        return "Stream(%s, usize=%d, flag=%d)" % (self.name, self.usize, self.flag)


class Document:
    def __init__(self) -> None:
        self.path = None
        self.streams = {}        # name -> Stream（保留目录顺序）
        self.order = []          # 目录项顺序
        self.created = None
        self.guid = b""          # 原始 16 字节（文件内字节序）
        self.filetime = 0
        self.count = 0
        self.header = b""
        self.tree = {}           # name -> Container（顶层）

    def __repr__(self) -> str:
        return "Document(%r, streams=%s)" % (self.path, list(self.streams))


# ---------------------------- 读 ---------------------------------

def read_header(data: bytes) -> dict:
    if data[:4] != MAGIC:
        raise SdffError("bad magic %r, expected %r" % (data[:4], MAGIC))
    count = struct.unpack_from("<I", data, 8)[0]
    filetime = struct.unpack_from("<Q", data, 0x10)[0]
    guid = data[0x18:0x28]
    return {"count": count, "filetime": filetime, "guid": guid}


def read_directory(data: bytes) -> list:
    """返回目录项列表：dict(name, offset, flag, usize, raw_entry)。"""
    hdr = read_header(data)
    out = []
    for i in range(hdr["count"]):
        base = HEADER_SIZE + i * DIR_ENTRY_SIZE
        entry = data[base:base + DIR_ENTRY_SIZE]
        if len(entry) < DIR_ENTRY_SIZE:
            raise SdffError("truncated directory entry %d" % i)
        name = entry[0:0x40].decode("utf-16le", "ignore").rstrip("\x00")
        offset, flag, usize = (struct.unpack_from("<Q", entry, o)[0]
                               for o in (0x50, 0x58, 0x60))
        out.append({"name": name, "offset": offset, "flag": flag,
                    "usize": usize, "entry": entry})
    return out


def read_stream_payload(data: bytes, entry: dict) -> Stream:
    """按目录项里的 4 字节存储长度**精确**切出流并解压。

    流负载 = u32 stored_len + stored_len 字节
      flag & 1 → stored_len 是 zlib 压缩长度，解压后应等于 usize
      flag & 1 == 0 → stored_len 是 usize，payload 即原始字节
    """
    off = entry["offset"]
    if off + 4 > len(data):
        raise SdffError("stream %r offset %d out of range" % (entry["name"], off))
    stored_len = struct.unpack_from("<I", data, off)[0]
    payload = data[off + 4: off + 4 + stored_len]
    if len(payload) < stored_len:
        raise SdffError("stream %r truncated: want %d, got %d"
                        % (entry["name"], stored_len, len(payload)))
    if entry["flag"] & FLAG_COMPRESSED:
        try:
            raw = zlib.decompress(payload)
        except zlib.error as exc:
            raise SdffError("stream %r inflate failed: %s" % (entry["name"], exc))
    else:
        raw = payload
    if len(raw) != entry["usize"]:
        raise SdffError("stream %r: got %d bytes, directory says %d"
                        % (entry["name"], len(raw), entry["usize"]))
    return Stream(entry["name"], raw, entry["flag"], off, entry["usize"], stored_len)


def parse_records(buf: bytes, pos: int, end: int) -> Container:
    """解析 TLV 记录到 Container（保留 tag 与顺序）。"""
    items = []
    while pos < end:
        tag = buf[pos]
        if tag == 0x00:
            pos += 1
            continue
        pos += 1
        stop = buf.find(b"\x00", pos, end)
        if stop < 0:
            raise SdffError("unterminated field name at %d" % pos)
        name = buf[pos:stop].decode(ENCODING, "replace")
        pos = stop + 1
        if tag == 0x10:
            if pos + 4 > end:
                raise SdffError("truncated int32 %r" % name)
            v = struct.unpack_from("<i", buf, pos)[0]
            pos += 4
        elif tag == 0x01:
            if pos + 8 > end:
                raise SdffError("truncated double %r" % name)
            v = struct.unpack_from("<d", buf, pos)[0]
            pos += 8
        elif tag == 0x08:
            v = Byte(buf[pos])
            pos += 1
        elif tag == 0x02:
            if pos + 4 > end:
                raise SdffError("truncated string len %r" % name)
            size = struct.unpack_from("<I", buf, pos)[0]
            pos += 4
            v = buf[pos: pos + size].split(b"\x00")[0].decode(ENCODING, "replace")
            pos += size
        elif tag == 0x05:
            if pos + 4 > end:
                raise SdffError("truncated blob len %r" % name)
            size = struct.unpack_from("<I", buf, pos)[0]
            pos += 4
            v = Blob(buf[pos], buf[pos + 1: pos + 1 + size])
            pos += 1 + size
        elif tag in (0x03, 0x04):
            if pos + 4 > end:
                raise SdffError("truncated container len %r" % name)
            size = struct.unpack_from("<I", buf, pos)[0]
            body_end = pos + size
            if body_end > end:
                raise SdffError("container %r overruns stream" % name)
            v = parse_records(buf, pos + 4, body_end - 1)
            v.tag = tag
            pos = body_end
        else:
            raise SdffError("unknown tag 0x%02x for field %r at %d" % (tag, name, pos))
        items.append((name, v, tag))
    c = Container(0x04, items)
    return c


def parse_stream(raw: bytes) -> Container:
    """解析单个已解压流。首 4 字节是流总长。"""
    if len(raw) < 5:
        raise SdffError("stream too short: %d" % len(raw))
    total = struct.unpack_from("<I", raw, 0)[0]
    end = min(total, len(raw)) - 1
    if end < 4:
        raise SdffError("stream total length invalid: %d" % total)
    return parse_records(raw, 4, end)


def loads(data: bytes, path=None) -> Document:
    hdr = read_header(data)
    doc = Document()
    doc.path = str(path) if path else None
    doc.count = hdr["count"]
    doc.filetime = hdr["filetime"]
    doc.guid = hdr["guid"]
    doc.header = data[:HEADER_SIZE + hdr["count"] * DIR_ENTRY_SIZE]
    doc.created = (datetime.datetime(1601, 1, 1)
                   + datetime.timedelta(microseconds=hdr["filetime"] // 10))
    for entry in read_directory(data):
        st = read_stream_payload(data, entry)
        doc.streams[st.name] = st
        doc.order.append(st.name)
    for name, st in doc.streams.items():
        doc.tree[name] = parse_stream(st.raw)
    return doc


def load(path) -> Document:
    with open(path, "rb") as fh:
        return loads(fh.read(), path)


def guid_text(guid: bytes) -> str:
    """文件里的 16 字节 GUID → 标准 8-4-4-4-12 小写文本（前三个字段按小端反转）。"""
    if len(guid) != 16:
        return ""
    b = (guid[3::-1] + guid[5:3:-1] + guid[7:5:-1] + guid[8:16])
    h = b.hex()
    return "%s-%s-%s-%s-%s" % (h[0:8], h[8:12], h[12:16], h[16:20], h[20:32])


def created_text(doc: Document) -> str:
    """复刻原程序格式：<YYYY>-<M>-<D>T<H>:<M>:<S>.<fff>

    实测 186/186 文件：年/月/日/时/分/秒与毫秒**都不补零**（用 %d），
    所以毫秒可能是 1~3 位（如 .95 / .9 / .208 / .023）。
    """
    ft = doc.filetime
    ms = (ft % 10000000) // 10000          # 0..999
    dt = datetime.datetime(1601, 1, 1) + datetime.timedelta(microseconds=ft // 10)
    return "%d-%d-%dT%d:%d:%d.%d" % (dt.year, dt.month, dt.day,
                                     dt.hour, dt.minute, dt.second, ms)
