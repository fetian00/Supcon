"""SDFF 容器与 TLV 属性树解析（纯 stdlib）。
DCS 流程图 `.pic` 文件的底层格式，规格见 docs/format-spec.md。
本模块只负责「字节 → Python 对象」，不做任何领域解释。
"""
from __future__ import annotations
import datetime
import struct
import zlib
from typing import Any

MAGIC = b"SDFF"
HEADER_SIZE = 0x40
DIR_ENTRY_SIZE = 0x80

#: 已知流名。文件里出现顺序即目录顺序。
#: `Image` 是嵌入位图流（模板里常见，如 A1.template 的 65KB 流）——
#: 早期白名单漏了它，写回时整条流被丢弃（round-trip 丢数据）。
STREAM_NAMES = ("DocInfo", "PageInfo", "Shape", "Image", "Tag", "Text")

#: 属性树里字符串的编码。组态软件是简体中文 Windows 程序。
ENCODING = "gbk"


class SdffError(ValueError):
    """SDFF 文件结构不符合预期。"""


class Array:
    """type 0x05 原始字节块（坐标数组 / GUID / LOGFONT 等）。
    未做二次解释——语义随宿主字段变化，交给上层按 ``owner`` 决定怎么读。
    """

    __slots__ = ("flag", "data")

    def __init__(self, flag: int, data: bytes) -> None:
        self.flag = flag
        self.data = data

    def as_int32(self) -> list[int]:
        n = len(self.data) // 4
        return list(struct.unpack_from(f"<{n}i", self.data))

    def as_float32(self) -> list[float]:
        n = len(self.data) // 4
        return list(struct.unpack_from(f"<{n}f", self.data))

    def __len__(self) -> int:
        return len(self.data)

    def to_tlv_payload(self) -> bytes:
        """Array → 1 字节 flag + data（TLV 0x05 的负载部分）。"""
        return bytes([self.flag]) + self.data

    def __eq__(self, other) -> bool:
        return (isinstance(other, Array)
                and self.flag == other.flag and self.data == other.data)

    def __hash__(self) -> int:
        return hash((self.flag, self.data))

    def __repr__(self) -> str:
        return f"Array(flag={self.flag}, {len(self.data)}B)"


class Byte(int):
    """type 0x08 byte 字段。int 子类以保留原 tag 信息，写入时仍按 0x08。

    与普通 int（写入 0x10 int32）区分；bool 与 byte 在格式上都是 0x08 单字节，
    解析时统一用 Byte 表示，重写时字节一致——语义解释交给上层。
    """
    pass


class NumericList(list):
    """数字键容器（0x03 或 0x04 + 数字键 "0"/"1"/...）。

    VF 在不同位置混用 0x03 (list) 与 0x04 (dict) 标签存储数字键数组，
    必须按原 tag 重写才能保证 round-trip 字节一致。``_orig_tag`` 缺省 0x04
    （用户构造的新 list 也按 0x04 写，这是最常见的约定）。
    """

    def __repr__(self) -> str:
        tag = getattr(self, "_orig_tag", 0x04)
        return f"NumericList(_orig_tag=0x{tag:02x}, {super().__repr__()})"


class NumericDict(dict):
    """任意键容器（0x03 或 0x04 + 任意键）。

    与 NumericList 对称：原文件里某些 dict 语义容器用 0x03 tag
    （如 shape 子项），需保留原 tag 才能保证 round-trip 字节一致。
    ``_orig_tag`` 缺省 0x04（用户构造的新 dict 也按 0x04 写）。
    """

    def __repr__(self) -> str:
        tag = getattr(self, "_orig_tag", 0x04)
        return f"NumericDict(_orig_tag=0x{tag:02x}, {super().__repr__()})"


class Document:
    """一个 `.pic` 文件的全部内容。"""

    __slots__ = ("path", "streams", "created", "guid", "_raw_header",
                 "_raw_blob_heads", "_raw_filetime", "_raw_trailing")

    def __init__(self, path, streams, created, guid, _raw_header=None,
                 _raw_blob_heads=None, _raw_filetime=None,
                 _raw_trailing: bytes = b"") -> None:
        self.path = path
        self.streams = streams
        self.created = created
        self.guid = guid
        self._raw_trailing = _raw_trailing
        # 缓存原文件头 + 目录项字节（不含流负载），用于 round-trip
        # 写入时若存在则复用其"未知字段"，只重算 offset/flag/usize。
        self._raw_header = _raw_header
        # {流名: (原负载头 4 字节, 原 payload 长度)}。负载头语义**因文件版本而异**
        # （实测 A1 存压缩后长度、C_塔_06 存 usize），无法统一推断，
        # payload 长度未变时原样保留才能 round-trip 字节一致。
        self._raw_blob_heads = _raw_blob_heads or {}
        # 原始 FILETIME（100ns 精度）。datetime 只到微秒，解析时 filetime//10
        # 丢了最后一位，回写重算必然差 1 字节——保留原值才能 round-trip 一致。
        self._raw_filetime = _raw_filetime

    # 五个流的便捷访问；缺失时返回空容器而不是 KeyError,
    # 因为部分模板文件确实不含 Tag / Text。
    @property
    def doc_info(self) -> dict:
        return self.streams.get("DocInfo") or {}

    @property
    def page_info(self) -> dict:
        return self.streams.get("PageInfo") or {}

    @property
    def shapes(self) -> list:
        return (self.streams.get("Shape") or {}).get("lstShape", [])

    @property
    def tags(self) -> dict:
        return self.streams.get("Tag") or {}

    @property
    def texts(self) -> list:
        return (self.streams.get("Text") or {}).get("texts", [])

    def __repr__(self) -> str:
        return f"Document({self.path!r}, shapes={len(self.shapes)})"


def read_raw_streams(data: bytes) -> dict[str, bytes]:
    """解开容器与 zlib，返回 {流名: 解压后的字节}。"""
    if data[:4] != MAGIC:
        raise SdffError(f"bad magic {data[:4]!r}, expected {MAGIC!r}")
    count = struct.unpack_from("<I", data, 8)[0]
    out: dict[str, bytes] = {}
    for i in range(count):
        base = HEADER_SIZE + i * DIR_ENTRY_SIZE
        name = data[base : base + 0x40].decode("utf-16le").rstrip("\x00")
        offset, flag, usize = (
            struct.unpack_from("<Q", data, base + off)[0] for off in (0x50, 0x58, 0x60)
        )
        # 负载前 4 字节重复了未压缩长度，zlib 流紧随其后。
        if flag == 1:
            raw = zlib.decompress(data[offset + 4 :])
        else:
            raw = data[offset + 4 : offset + 4 + usize]
        if len(raw) != usize:
            raise SdffError(f"stream {name!r}: got {len(raw)} bytes, header says {usize}")
        out[name] = raw
    return out


def _parse_records(buf: bytes, pos: int, end: int) -> list[tuple[str, Any]]:
    items: list[tuple[str, Any]] = []
    while pos < end:
        tag = buf[pos]
        if tag == 0x00:  # 容器终止符，也用作尾部填充
            pos += 1
            continue
        pos += 1
        stop = buf.index(b"\x00", pos)
        name = buf[pos:stop].decode(ENCODING, "replace")
        pos = stop + 1
        if tag == 0x10:  # int32
            value = struct.unpack_from("<i", buf, pos)[0]
            pos += 4
        elif tag == 0x01:  # double
            value = struct.unpack_from("<d", buf, pos)[0]
            pos += 8
        elif tag == 0x08:  # byte / bool
            value = Byte(buf[pos])
            pos += 1
        elif tag == 0x02:  # 字符串：u32 字节数（含结尾 NUL）
            size = struct.unpack_from("<I", buf, pos)[0]
            pos += 4
            value = buf[pos : pos + size].split(b"\x00")[0].decode(ENCODING, "replace")
            pos += size
        elif tag == 0x05:  # 数组：u32 字节数 + 1 字节 flag + 裸数据
            size = struct.unpack_from("<I", buf, pos)[0]
            pos += 4
            value = Array(buf[pos], buf[pos + 1 : pos + 1 + size])
            pos += 1 + size
        elif tag in (0x03, 0x04):  # 容器
            # size 从自身长度字段起算，容器最后一个字节是 0x00 终止符。
            size = struct.unpack_from("<I", buf, pos)[0]
            sub_items = _parse_records(buf, pos + 4, pos + size - 1)
            value = _collapse(sub_items, container_tag=tag)
            pos += size
        else:
            raise SdffError(f"unknown type 0x{tag:02x} for field {name!r} at offset {pos}")
        items.append((name, value))
    return items


def _collapse(items: list[tuple[str, Any]], *, container_tag: int = 0x04):
    """键全是十进制数字的容器还原成 NumericList，其余成 NumericDict。
    两者都保留 _orig_tag 以支持 round-trip 字节一致。
    空容器按 container_tag 区分：0x03 → NumericList，0x04 → NumericDict。
    """
    if items:
        if all(key.isdigit() for key, _ in items):
            nl = NumericList(value for _, value in items)
            nl._orig_tag = container_tag
            return nl
        nd = NumericDict(items)
        nd._orig_tag = container_tag
        return nd
    if container_tag == 0x03:
        nl = NumericList()
        nl._orig_tag = 0x03
        return nl
    nd = NumericDict()
    nd._orig_tag = 0x04
    return nd


def parse_stream(raw: bytes):
    """解析单个解压后的流。首 4 字节是流总长度。"""
    total = struct.unpack_from("<I", raw, 0)[0]
    return _collapse(_parse_records(raw, 4, min(total, len(raw)) - 1))


def loads(data: bytes, path: str | None = None) -> Document:
    """从字节解析一个 `.pic`。"""
    filetime = struct.unpack_from("<Q", data, 0x10)[0]
    created = datetime.datetime(1601, 1, 1) + datetime.timedelta(microseconds=filetime // 10)
    guid = data[0x18:0x28]
    count = struct.unpack_from("<I", data, 8)[0]
    # 缓存原文件头 + 全部目录项字节（round-trip 用），不含流负载
    raw_header = data[: HEADER_SIZE + count * DIR_ENTRY_SIZE]
    # 记录每个流的负载头 4 字节 + payload 长度（见 Document._raw_blob_heads）
    raw_blob_heads: dict[str, tuple[bytes, int]] = {}
    for i in range(count):
        base = HEADER_SIZE + i * DIR_ENTRY_SIZE
        nm = data[base:base + 0x40].decode("utf-16le", "ignore").rstrip("\x00")
        off = struct.unpack_from("<Q", data, base + 0x50)[0]
        nxt = (struct.unpack_from("<Q", data, HEADER_SIZE + (i + 1) * DIR_ENTRY_SIZE + 0x50)[0]
               if i + 1 < count else len(data))
        if nm:
            raw_blob_heads[nm] = (data[off:off + 4], max(0, nxt - off - 4))
    streams = {name: parse_stream(raw) for name, raw in read_raw_streams(data).items()}
    doc = Document(path, streams, created, guid, _raw_header=raw_header,
                   _raw_blob_heads=raw_blob_heads, _raw_filetime=filetime)
    # 尾部未引用数据：真实 .pic 常见（实测 2052.pic 有 20KB+），
    # 不保留会在写回时整块丢失。逐流计算真实结束位置（zlib 流以
    # decompressobj 的 unused_data 精确截断），取最大值之后的全是尾部。
    covered_end = 0
    for i in range(count):
        base = HEADER_SIZE + i * DIR_ENTRY_SIZE
        off = struct.unpack_from("<Q", data, base + 0x50)[0]
        flag = struct.unpack_from("<Q", data, base + 0x58)[0]
        usize = struct.unpack_from("<Q", data, base + 0x60)[0]
        if flag == 1 and off + 4 <= len(data):
            d = zlib.decompressobj()
            d.decompress(data[off + 4:])
            end = len(data) - len(d.unused_data)
        else:
            end = off + 4 + usize
        covered_end = max(covered_end, end)
    doc._raw_trailing = data[covered_end:] if covered_end < len(data) else b""
    return doc


def load(path) -> Document:
    """从磁盘解析一个 `.pic`。"""
    with open(path, "rb") as fh:
        return loads(fh.read(), str(path))


# =========================== 写入方向 ===========================

def _serialize_value(name: str, value: Any) -> bytes:
    """单个 (name, value) → TLV bytes（含 tag + name + value）。

    与 ``_parse_records`` 严格互逆：
      bool/Byte → 0x08 ; int32 → 0x10 ; double → 0x01 ; str → 0x02 ;
      Array → 0x05 ; dict/list → 0x04（数字键容器约定）。
    """
    name_bytes = name.encode(ENCODING, "replace") + b"\x00"

    # 注意：bool 与 Byte 都是 int 的子类，必须先判
    if isinstance(value, bool):
        return bytes([0x08]) + name_bytes + bytes([1 if value else 0])
    if isinstance(value, Byte):
        return bytes([0x08]) + name_bytes + bytes([value & 0xFF])
    if isinstance(value, int):
        return bytes([0x10]) + name_bytes + struct.pack("<i", value)
    if isinstance(value, float):
        return bytes([0x01]) + name_bytes + struct.pack("<d", value)
    if isinstance(value, str):
        encoded = value.encode(ENCODING, "replace") + b"\x00"
        return bytes([0x02]) + name_bytes + struct.pack("<I", len(encoded)) + encoded
    if isinstance(value, Array):
        # 0x05: u32 size（裸数据长度） + 1 byte flag + data
        return (bytes([0x05]) + name_bytes
                + struct.pack("<I", len(value.data))
                + value.to_tlv_payload())
    if isinstance(value, NumericDict):
        # NumericDict 按保留的 _orig_tag 重写（0x03 或 0x04）
        tag = getattr(value, "_orig_tag", 0x04)
        body = _serialize_records(list(value.items()))
        size = 4 + len(body) + 1
        return bytes([tag]) + name_bytes + struct.pack("<I", size) + body + b"\x00"
    if isinstance(value, NumericList):
        # NumericList 按保留的 _orig_tag 重写（0x03 或 0x04）
        tag = getattr(value, "_orig_tag", 0x04)
        items = [(str(i), v) for i, v in enumerate(value)]
        body = _serialize_records(items)
        size = 4 + len(body) + 1
        return bytes([tag]) + name_bytes + struct.pack("<I", size) + body + b"\x00"
    if isinstance(value, dict):
        # 普通 dict（用户构造）默认按 0x04 写
        body = _serialize_records(list(value.items()))
        size = 4 + len(body) + 1  # u32 size 字段 + body + 0x00 终止符
        return bytes([0x04]) + name_bytes + struct.pack("<I", size) + body + b"\x00"
    if isinstance(value, list):
        # 普通 list（用户构造）默认按 0x04 写（VF 数字键容器最常见的约定）
        items = [(str(i), v) for i, v in enumerate(value)]
        body = _serialize_records(items)
        size = 4 + len(body) + 1
        return bytes([0x04]) + name_bytes + struct.pack("<I", size) + body + b"\x00"
    if isinstance(value, (bytes, bytearray)):
        # 不应该出现在 TLV 顶层；用 Array(flag=0, data=...) 包裹
        raise SdffError(
            f"raw bytes not allowed at TLV top level, wrap with Array: {name!r}")
    raise SdffError(
        f"unknown type for {name!r}: {type(value).__name__}")


def _serialize_records(items: list[tuple[str, Any]]) -> bytes:
    """list[(name, value)] → TLV bytes（多个 TLV 项拼接）。"""
    return b"".join(_serialize_value(name, value) for name, value in items)


def _build_stream(stream_data: Any) -> bytes:
    """dict/list → 单个流的完整字节（u32 total + body + 0x00）。

    与 ``parse_stream`` 互逆：parse_stream 里 ``total = u32``, 然后从 4 到
    ``min(total, len)-1`` 解析（end exclusive），最后 1 字节是 0x00 终止符。
    所以 ``total = 4 + len(body) + 1``。
    """
    if isinstance(stream_data, dict):
        items = list(stream_data.items())
    elif isinstance(stream_data, list):
        items = [(str(i), v) for i, v in enumerate(stream_data)]
    else:
        raise SdffError(f"invalid stream type: {type(stream_data).__name__}")

    body = _serialize_records(items)
    total = 4 + len(body) + 1
    return struct.pack("<I", total) + body + b"\x00"


def _dir_entry_name(entry: bytes) -> str:
    """目录项里的流名（UTF-16LE，位于 0x00~0x40）。

    必须整体 decode 再 rstrip 零字节——**不能按 ``b"\\x00\\x00"`` 切分**：
    UTF-16LE 里相邻字符会跨字符形成 ``00 00``（如 ``6f 00|00 00``），
    按字节切会把 "o" 的高字节切掉，得到 ``DocInf`` 这种残名，
    进而匹配不上 ``doc.streams`` 的键，流顺序被打乱。
    """
    return entry[0:0x40].decode("utf-16le", "ignore").rstrip("\x00")


def _build_doc_bytes(doc: Document, *, raw_header: bytes | None = None,
                     blob_heads: dict | None = None) -> bytes:
    """Document → 完整 .pic 字节流。

    ``raw_header`` 非空时复用其文件头 + 目录项的"未知字段"（魔数后的填充字节、
    GUID 后的填充字节、目录项名字后的 16 字节、usize 后的 24 字节等），只重算
    offset/flag/usize——保证 round-trip 字节一致。

    **流顺序按原文件目录项顺序**（不按 STREAM_NAMES 重排），原文件里的未知流
    也一并保留；STREAM_NAMES 只用于补新流。
    **目录项的名字字段总是按实际流名重写**——早期实现整块复用原目录项，
    一旦流数量/顺序变化（如漏写 Image 流后 Shape 前移一位），就会出现
    "数据配上别的流名"的错配，重新解析时图元整树丢失（A1.template round-trip
    曾 4 图元 → 0 图元）。
    """
    # 1. 流顺序：原目录项顺序优先（保留未知流名），再补 STREAM_NAMES，最后补遗漏
    blob_heads = blob_heads or {}
    order: list[str] = []
    raw_entries: dict[str, bytes] = {}
    raw_count = 0
    if raw_header and len(raw_header) >= HEADER_SIZE:
        raw_count = (len(raw_header) - HEADER_SIZE) // DIR_ENTRY_SIZE
        for i in range(raw_count):
            entry = raw_header[HEADER_SIZE + i * DIR_ENTRY_SIZE:
                               HEADER_SIZE + (i + 1) * DIR_ENTRY_SIZE]
            nm = _dir_entry_name(entry)
            if nm and nm not in raw_entries:
                order.append(nm)
                raw_entries[nm] = entry
    for nm in STREAM_NAMES:
        if nm not in order:
            order.append(nm)
    for nm in doc.streams:
        if nm not in order:
            order.append(nm)

    # 只序列化 doc 里真实存在的流
    streams_out: dict[str, bytes] = {}
    for name in order:
        if name in doc.streams:
            streams_out[name] = _build_stream(doc.streams[name])

    count = len(streams_out)

    # 2. 计算每个流的 offset + zlib 压缩
    header_size = HEADER_SIZE
    dir_size = count * DIR_ENTRY_SIZE
    data_start = header_size + dir_size
    # 数据区起始：**保留原文件首流 offset**。实测两种布局——部分文件 4KB 对齐
    # （首流 offset=4096，目录区后 3648B 全 0 填充），部分紧排（offset=448）。
    # 重算成 header+dir 会丢掉对齐填充，round-trip 字节不一致。
    if raw_entries:
        orig_starts = [struct.unpack_from("<Q", e, 0x50)[0]
                       for e in raw_entries.values()]
        if orig_starts:
            data_start = max(data_start, min(orig_starts))
    pad_len = data_start - header_size - dir_size

    dir_entries: list[bytes] = []
    stream_blobs: list[bytes] = []
    offset = data_start

    for name, raw_bytes in streams_out.items():
        usize = len(raw_bytes)
        compressed = zlib.compress(raw_bytes)
        # 压缩决策**沿用原文件目录项的 flag**：原文件并非"压缩后更小就压"
        # （如 C_塔_06 的 DocInfo 压缩后 65B < 67B 却仍存原始），重新决策会
        # 导致 round-trip 字节不一致。无原目录项（新增流）时才自行判断。
        src = raw_entries.get(name)
        if src is not None:
            flag = int(struct.unpack_from("<Q", src, 0x58)[0])
            payload = compressed if flag == 1 else raw_bytes
        elif len(compressed) < usize:
            payload = compressed
            flag = 1
        else:
            payload = raw_bytes
            flag = 0
        # 流负载：4 字节头 + 实际数据。头字段语义**因文件版本而异**
        # （A1 存压缩后长度、C_塔_06 存 usize），读取端（read_raw_streams）
        # 忽略它；payload 长度未变时原样保留原头，保证 round-trip 字节一致；
        # 变了（内容被编辑）则写 payload 长度。
        orig = blob_heads.get(name)
        if orig is not None and orig[1] == len(payload):
            head = orig[0]
        else:
            head = struct.pack("<I", len(payload))
        blob = head + payload
        stream_blobs.append(blob)

        # 目录项 0x80 字节：复用**同名**原目录项的未知字节，名字始终重写
        entry = bytearray(src) if src else bytearray(DIR_ENTRY_SIZE)
        entry[0:0x40] = b"\x00" * 0x40
        name_utf16 = name.encode("utf-16le")[:0x40]
        entry[0:len(name_utf16)] = name_utf16

        # 始终重算 offset/flag/usize（u64 在 0x50/0x58/0x60）
        struct.pack_into("<Q", entry, 0x50, offset)
        struct.pack_into("<Q", entry, 0x58, flag)
        struct.pack_into("<Q", entry, 0x60, usize)
        dir_entries.append(bytes(entry))

        offset += len(blob)

    # 3. 文件头
    if raw_header and len(raw_header) >= header_size:
        header = bytearray(raw_header[:header_size])
    else:
        header = bytearray(header_size)
        header[0:4] = MAGIC

    # 始终重算 count（u32 在 0x08）
    struct.pack_into("<I", header, 0x08, count)
    # FILETIME（u64 在 0x10）：优先用原值（100ns 精度，重算会丢最后一位）
    raw_ft = getattr(doc, "_raw_filetime", None)
    if raw_ft is not None:
        struct.pack_into("<Q", header, 0x10, raw_ft)
    elif doc.created:
        delta = doc.created - datetime.datetime(1601, 1, 1)
        struct.pack_into("<Q", header, 0x10,
                         delta.days * 864000000000 + delta.seconds * 10000000
                         + delta.microseconds * 10)
    # GUID（16 字节在 0x18）
    if doc.guid:
        header[0x18:0x28] = doc.guid

    return (bytes(header) + b"".join(dir_entries)
            + b"\x00" * max(0, pad_len) + b"".join(stream_blobs)
            + getattr(doc, "_raw_trailing", b""))


def dumps(doc: Document) -> bytes:
    """Document → .pic 字节（保留 round-trip 一致性）。"""
    raw_header = getattr(doc, "_raw_header", None)
    blob_heads = getattr(doc, "_raw_blob_heads", None)
    return _build_doc_bytes(doc, raw_header=raw_header, blob_heads=blob_heads)


def write(doc: Document, path, *, preserve_header: bool = True) -> None:
    """Document → 写到磁盘。

    ``preserve_header=True``（默认）时复用 ``doc._raw_header`` 保证 round-trip
    字节一致；False 时用默认值重建文件头/目录项。
    """
    raw_header = getattr(doc, "_raw_header", None) if preserve_header else None
    blob_heads = getattr(doc, "_raw_blob_heads", None) if preserve_header else None
    data = _build_doc_bytes(doc, raw_header=raw_header, blob_heads=blob_heads)
    with open(path, "wb") as fh:
        fh.write(data)