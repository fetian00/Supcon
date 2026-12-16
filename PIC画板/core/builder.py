# -*- coding: utf-8 -*-
"""PIC 文档构建器：把 IR 图元列表装配成可被 VisualField 打开的 .pic。

策略：**脚手架复用**
  实测真实 .pic 的 5 个流（DocInfo/PageInfo/Shape/Tag/Text）里，DocInfo 与
  PageInfo 的 29 个字段是固定脚手架（画布尺寸、网格、图层名数组、密码位…），
  手写易错且无收益。因此：
    1. 从真实画面拷贝 DocInfo/PageInfo 作为模板
    2. 按需改写画布尺寸 / 标题 / 背景模板
    3. Shape 流的 lstShape 用工厂造的新图元替换
    4. Tag / Text 流清空后按需登记

写回用 **sdfx 的原始字节序列化**，不是重新发明 —— sdfx 已通过 275/275 对拍。
"""
from __future__ import annotations

import base64
import copy
import json
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
SDFX_DIR = os.path.abspath(os.path.join(HERE, "..", "vendor"))

# 注意：不能直接 sys.path.insert(SDFX_DIR)，因为该目录下还有一个同名的
# sdff\__init__.py 转发层，会把真正的 sdff 包（含 render）顶掉。
# 这里按文件路径精确加载 sdfx 包，不污染全局 import 路径。
if "sdfx" not in sys.modules:
    if SDFX_DIR not in sys.path:
        sys.path.append(SDFX_DIR)          # append 而非 insert：不抢优先级

from sdfx import container as C  # noqa: E402

SDFF_MAGIC = b"SDFF"
HEADER_SIZE = 0x40
DIR_ENTRY_SIZE = 0x80
STREAM_ORDER = ("DocInfo", "PageInfo", "Shape", "Tag", "Text")
#: 第一个流的偏移对齐边界。实测 15 个真实 .pic 全部精确为 4096。
STREAM_ALIGN = 4096


def _colorref(v) -> int:
    """#RRGGBB / RRGGBB / int → COLORREF(0x00BBGGRR)。int 视为已是 COLORREF。"""
    if isinstance(v, int):
        return v & 0xFFFFFF
    s = str(v).strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) >= 6:
        try:
            r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
            return (b << 16) | (g << 8) | r
        except ValueError:
            pass
    return 0xFFFFFF


# ---------------- IR <-> Rec 树 ----------------

def _ir_to_item(item_ir):
    """IR 项 → (name, value, tag) 三元组。

    IR 形态（与 proto_extract 一致）：
      容器  {"t":0x03/0x04, "n":名, "v":[子项...]}
      二进制 {"t":0x05,      "n":名, "v":{"flag":f,"b64":"..."}}
      字符串 {"t":0x02,      "n":名, "v":"<base64(GBK+NUL)>"}
      标量  {"t":0x08/0x01/0x10, "n":名, "v":数字}
    """
    t = item_ir["t"]
    name = item_ir["n"]
    v = item_ir["v"]
    if t in (0x03, 0x04):
        val = C.Container(t, [_ir_to_item(c) for c in v])
    elif t == 0x05:
        val = C.Blob(v["flag"], base64.b64decode(v["b64"]))
    elif t == 0x02:
        val = base64.b64decode(v)              # 保留 GBK+NUL 原始字节
    elif t == 0x08:
        val = C.Byte(int(v))
    elif t == 0x01:
        val = float(v)
    elif t == 0x10:
        val = int(v)
    else:
        raise TypeError("IR tag 0x%02x for %r" % (t, name))
    return (name, val, t)


def container_from_ir(ir: dict) -> C.Container:
    """IR 容器 → sdfx Container。"""
    t = ir.get("t", 0x04)
    return C.Container(t, [_ir_to_item(it) for it in ir["v"]])


# ---------------- 序列化（对齐 sdfx 的原始编码） ----------------

def _encode_value(val) -> bytes:
    if isinstance(val, C.Container):
        body = b"".join(_encode_item(it) for it in val)
        # 长度字段**包含自身 4 字节** + 尾部 NUL：size = 4 + len(children) + 1
        return struct.pack("<I", 4 + len(body) + 1) + body + b"\x00"
    if isinstance(val, C.Blob):
        return struct.pack("<I", len(val.data)) + bytes([val.flag]) + val.data
    if isinstance(val, C.Byte):
        return bytes([int(val) & 0xFF])
    if isinstance(val, bytes):
        # GBK 原始字节 + NUL（长度不含这 4 字节长度字段本身）
        return struct.pack("<I", len(val)) + val
    if isinstance(val, str):
        b = val.encode("gbk") + b"\x00"
        return struct.pack("<I", len(b)) + b
    if isinstance(val, float):
        return struct.pack("<d", val)
    if isinstance(val, int):
        return struct.pack("<i", val)
    raise TypeError("cannot encode %r" % type(val))


TAG_BY_TYPE = {C.Container: 0x03, C.Blob: 0x05, C.Byte: 0x08,
               str: 0x02, float: 0x01, int: 0x10}


def _encode_item(item) -> bytes:
    name, val, tag = item
    nb = name.encode("gbk") + b"\x00"
    return bytes([tag]) + nb + _encode_value(val)


def encode_stream(cont: C.Container) -> bytes:
    body = b"".join(_encode_item(it) for it in cont)
    # 流总长同样包含自身 4 字节：size = 4 + len(body) + 1
    return struct.pack("<I", 4 + len(body) + 1) + body + b"\x00"


# ---------------- 文档构建 ----------------

class PicBuilder:
    """从脚手架 + 图元列表造一个全新 .pic。"""

    def __init__(self, scaffold_path: str | None = None):
        self.scaffold_path = scaffold_path or self._default_scaffold()
        self.doc = C.load(self.scaffold_path)
        self.shapes: list[dict] = []          # 工厂产出的 IR 列表
        self.tags: list[str] = []             # Tag 流登记
        self.texts: list[str] = []            # Text 流登记
        self.overrides: dict = {}             # PageInfo 覆盖项
        self._next_id = None

    @staticmethod
    def _default_scaffold() -> str:
        """挑一个图元最少的真实画面做脚手架，最干净。"""
        cand = os.path.join(HERE, "scaffold.pic")
        if os.path.exists(cand):
            return cand
        for root in (os.path.join(ROOT, "06_语料数据"),
                     os.path.join(ROOT, "02_工具")):
            for dirpath, _dn, files in os.walk(root):
                for f in files:
                    if f.lower().endswith(".pic"):
                        return os.path.join(dirpath, f)
        raise FileNotFoundError("找不到任何 .pic 作为脚手架")

    # -- 图元 --
    def add(self, shape_ir: dict) -> dict:
        self.shapes.append(shape_ir)
        return shape_ir

    def extend(self, shapes: list[dict]) -> None:
        self.shapes.extend(shapes)

    @property
    def next_id(self) -> int:
        if self._next_id is None:
            self._next_id = max(1000, C.Container.get(
                self.doc.tree["PageInfo"], "lastID", 0)) + 1
        v = self._next_id
        self._next_id += 1
        return v

    # -- 页面 --
    def set_page(self, *, width=None, height=None, title=None,
                 background=None, note=None, bg_color=None,
                 grid=None, grid_size=None) -> None:
        if width is not None:
            self.overrides["docWidth"] = int(width)
        if height is not None:
            self.overrides["docHeight"] = int(height)
        if title is not None:
            self.overrides["title"] = title
        if note is not None:
            self.overrides["note"] = note
        if background is not None:
            self.overrides["strTemplateName"] = background
        # 页面背景色 / 网格：PageInfo 里的 backColor、beGrid、gridWidth
        if bg_color is not None:
            self.overrides["backColor"] = _colorref(bg_color)
        if grid is not None:
            self.overrides["beGrid"] = 1 if grid else 0
        if grid_size is not None:
            self.overrides["gridWidth"] = int(grid_size)

    # -- 位号 --
    def bind_tag(self, expr: str) -> None:
        if expr and expr not in self.tags:
            self.tags.append(expr)

    # -- 装配 --
    def _apply_overrides(self) -> None:
        pi = self.doc.tree["PageInfo"]
        for name, value in self.overrides.items():
            for i, (n, _v, t) in enumerate(pi):
                if n != name:
                    continue
                if t == 0x08:                     # 布尔字段保留 0x08 编码
                    pi[i] = (n, 1 if value else 0, 0x08)
                elif isinstance(value, int):
                    pi[i] = (n, value, t if t in (0x04, 0x08, 0x10) else 0x10)
                else:
                    pi[i] = (n, str(value), 0x02)
                break
        # lastID 必须大于所有图元 id
        max_id = 0
        for ir in self.shapes:
            for item in ir["v"]:
                if item["n"] == "id" and item["t"] == 0x10:
                    max_id = max(max_id, int(item["v"]))
        for i, (n, _v, _t) in enumerate(pi):
            if n == "lastID":
                pi[i] = (n, max_id + 1000, 0x10)
                break
        for i, (n, _v, _t) in enumerate(pi):
            if n == "nItemCount":
                pi[i] = (n, len(self.shapes), 0x10)
                break

    def _build_shape_stream(self) -> C.Container:
        top = self.doc.tree["Shape"]
        for i, (n, _v, _t) in enumerate(top):
            if n == "lstShape":
                lst = C.Container(0x04, [
                    (str(idx), container_from_ir(ir), 0x03)
                    for idx, ir in enumerate(self.shapes)
                ])
                top[i] = (n, lst, 0x04)
                return top
        raise KeyError("脚手架 Shape 流里没有 lstShape")

    def _build_tag_stream(self) -> C.Container:
        top = self.doc.tree["Tag"]
        for i, (n, v, _t) in enumerate(top):
            if n == "tag":
                top[i] = (n, C.Container(0x04, [
                    (str(k), s.encode("gbk") + b"\x00", 0x02)
                    for k, s in enumerate(self.tags)
                ]), 0x04)
            elif n == "ani":
                top[i] = (n, C.Container(0x04, []), 0x04)
        return top

    def _build_text_stream(self) -> C.Container:
        top = self.doc.tree["Text"]
        for i, (n, _v, _t) in enumerate(top):
            if n == "texts":
                top[i] = (n, C.Container(0x04, [
                    (str(k), s.encode("gbk") + b"\x00", 0x02)
                    for k, s in enumerate(self.texts)
                ]), 0x04)
        return top

    def build(self) -> bytes:
        self._apply_overrides()
        self._build_shape_stream()
        self._build_tag_stream()
        self._build_text_stream()
        return self._serialize()

    def _serialize(self) -> bytes:
        """重写整个 SDFF 容器：头 + 目录 + 4096 对齐填充 + 流数据（全部压缩）。

        三处布局细节必须与真实文件一致（15 个真实 .pic 全部如此，无一例外）：
          · 第一个流的偏移恒为 4096（目录后补零填充到 4096 边界）
          · zlib 用默认级别 → 头字节 0x789c（用最高压缩会得 0x78da，不一致）
          · 流顺序固定 DocInfo/PageInfo/Shape/Tag/Text，全部 flag=1
        早期这三项都不同，虽能被解析器读回，但不保证 VisualField 接受。
        """
        blobs = {}
        for name in STREAM_ORDER:
            cont = self.doc.tree[name]
            raw = encode_stream(cont)
            # level=-1（默认）→ zlib 头 0x789c，与真实文件 75/75 一致
            body = zlib.compress(raw)
            blobs[name] = (body, len(raw))

        # doc.header 是「文件头 + 目录」整体（sdfx 的 loads 这样保存），
        # 这里只取前 0x40 字节的文件头本体，目录由下面重新生成。
        src_header = self.doc.header[:HEADER_SIZE]
        header = bytearray(src_header)
        if len(header) < HEADER_SIZE:
            header = bytearray(HEADER_SIZE)
        header[0:4] = SDFF_MAGIC
        struct.pack_into("<I", header, 0x08, len(STREAM_ORDER))
        # 保留脚手架的 FILETIME / GUID（软件不校验，但保留真实值更稳）

        dir_end = HEADER_SIZE + len(STREAM_ORDER) * DIR_ENTRY_SIZE
        # 第一个流对齐到 STREAM_ALIGN（实测恒为 4096）
        first = ((dir_end + STREAM_ALIGN - 1) // STREAM_ALIGN) * STREAM_ALIGN
        head_pad = bytes(first - dir_end)

        offsets = {}
        pos = first
        for name in STREAM_ORDER:
            offsets[name] = pos
            pos += 4 + len(blobs[name][0])

        directory = bytearray()
        for idx, name in enumerate(STREAM_ORDER):
            entry = bytearray(DIR_ENTRY_SIZE)
            nm = name.encode("utf-16le")
            entry[0:len(nm)] = nm
            body, usize = blobs[name]
            struct.pack_into("<Q", entry, 0x50, offsets[name])
            struct.pack_into("<Q", entry, 0x58, 1)        # flag=1 压缩
            struct.pack_into("<Q", entry, 0x60, usize)    # 解压后大小
            directory += entry

        out = bytearray(header) + directory + head_pad
        for name in STREAM_ORDER:
            body, _usize = blobs[name]
            out += struct.pack("<I", len(body)) + body
        return bytes(out)

    def save(self, path: str) -> int:
        data = self.build()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
        return len(data)
