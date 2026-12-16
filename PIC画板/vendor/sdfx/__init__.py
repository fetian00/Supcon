# -*- coding: utf-8 -*-
"""sdfx —— SDFF（SUPCON DCS 流程图 .pic / .template）解析与导出工具。

纯标准库实现，逐字节复刻原厂 `SDFF2XMLD.exe` + `SDFFD.dll` 的读取与导出行为。

    from sdfx import container, xml_writer, json_writer
    doc = container.load("AX186101.pic")
    open("a.xml", "wb").write(xml_writer.XmlWriter().dump_bytes(doc, "AX186101.pic"))
    json_writer.write(doc, "a.json")

命令行： `python -m sdfx --help`
"""
from . import container                     # noqa: F401
from . import json_writer                   # noqa: F401
from . import xml_writer                    # noqa: F401

__version__ = "1.0.0"
__all__ = ["container", "json_writer", "xml_writer", "cli", "render_adapter",
           "__version__"]
