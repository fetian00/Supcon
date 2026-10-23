"""sdff — DCS 流程图 (`.pic`，内部魔数 `SDFF`) 与工程点表解析器。
    >>> from sdff import load
    >>> doc = load("喷雾干燥.pic")
    >>> doc.page_info["docWidth"], len(doc.shapes)
    (1920, 494)
格式规格见 docs/format-spec.md，逆向过程与结论见 docs/research-notes.md。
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
from .edit import EditSession
from .rebuild import dump_value, restore_value, shape_from_raw, svg_from_page
from .render import colorref, emit, logfont, to_svg
from .shapes import (
    PageExtract,
    TagBinding,
    bbox,
    extract_page,
    iter_shapes,
    referenced_tags,
    shape_tag,
)
__version__ = "0.4.0rc11"
__all__ = [
    "Array",
    "Byte",
    "Document",
    "EditSession",
    "NumericDict",
    "NumericList",
    "PageExtract",
    "SdffError",
    "TagBinding",
    "bbox",
    "dump_value",
    "dumps",
    "emit",
    "extract_page",
    "iter_shapes",
    "load",
    "logfont",
    "loads",
    "parse_stream",
    "read_raw_streams",
    "referenced_tags",
    "restore_value",
    "shape_from_raw",
    "shape_tag",
    "svg_from_page",
    "to_svg",
    "write",
]