"""sdff（线段工具精简版）—— 只保留解析与写回所需的最小模块。

只含 ``container`` / ``shapes`` 两个模块：
  · container：SDFF 容器与 TLV 属性树（可读可写）
  · shapes   ：图元遍历

原包的 ``render`` / ``preview`` / ``embedded`` / ``template_ops`` /
``ole2_parser`` 等在此不包含（本工具无预览、不处理缩略图、不支持 OLE2 写回）。
"""
from .container import (
    Array,
    Byte,
    Document,
    NumericDict,
    NumericList,
    SdffError,
    dumps,
    load,
    loads,
    parse_stream,
    read_raw_streams,
    write,
)
from .shapes import (
    bbox,
    iter_shapes,
    shape_tag,
)

__version__ = "0.4.0rc11-linemod"
__all__ = [
    "Array",
    "Byte",
    "Document",
    "NumericDict",
    "NumericList",
    "SdffError",
    "bbox",
    "dumps",
    "iter_shapes",
    "load",
    "loads",
    "parse_stream",
    "read_raw_streams",
    "shape_tag",
    "write",
]
