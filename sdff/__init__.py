"""sdff（精简版）— 仅供「模板处理工具」使用。

只保留模板解析 / 渲染 / 颜色字段修改所需模块：
``container`` / ``shapes`` / ``render`` / ``embedded`` / ``ole2_parser`` / ``template_ops``。
原项目中的 ``edit`` / ``rebuild`` / ``export_xml`` / ``template_audit`` 不在此包内。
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
from .render import colorref, emit, logfont, to_svg
from .shapes import (
    bbox,
    iter_shapes,
    shape_tag,
)
__version__ = "0.4.0rc11-standalone"
__all__ = [
    "Array",
    "Byte",
    "Document",
    "NumericDict",
    "NumericList",
    "SdffError",
    "bbox",
    "colorref",
    "dumps",
    "emit",
    "iter_shapes",
    "load",
    "loads",
    "logfont",
    "parse_stream",
    "read_raw_streams",
    "shape_tag",
    "to_svg",
    "write",
]
