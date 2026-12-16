# -*- coding: utf-8 -*-
"""把 sdfx.container.Document 适配成 sdffcore.render 需要的接口。

render 需要 doc.shapes / doc.page_info / doc.streams[name] 是 dict，
含 Array 类（有 .data/.flag）、Byte 等。
"""
from __future__ import annotations

from . import container as C

# render 里的 isinstance 判断用的是 sdffcore.container.Array / Byte
import sys
import os

_CORE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "sdffcore")
if _CORE not in sys.path:
    sys.path.insert(0, _CORE)

try:
    from sdffcore import container as _SC   # noqa: E402
    _HAS_CORE = True
except Exception:                            # pragma: no cover
    _SC = None
    _HAS_CORE = False


def _to_core(value):
    """sdfx 值 → sdffcore 值（保持类型身份，render 才能识别）。"""
    if not _HAS_CORE:
        return value
    if isinstance(value, C.Blob):
        return _SC.Array(value.flag, value.data)
    if isinstance(value, C.Byte):
        return _SC.Byte(int(value))
    if isinstance(value, C.Container):
        if value.tag == 0x03:
            if all(n.isdigit() for n, v, t in value if n is not None):
                nl = _SC.NumericList()
                nl._orig_tag = 0x03
                for n, v, t in value:
                    nl.append(_to_core(v))
                return nl
            nd = _SC.NumericDict()
            nd._orig_tag = 0x03
            for n, v, t in value:
                nd[n] = _to_core(v)
            return nd
        if all(n.isdigit() for n, v, t in value if n is not None):
            nl = _SC.NumericList()
            nl._orig_tag = 0x04
            for n, v, t in value:
                nl.append(_to_core(v))
            return nl
        nd = _SC.NumericDict()
        nd._orig_tag = 0x04
        for n, v, t in value:
            nd[n] = _to_core(v)
        return nd
    return value


class RenderDocument:
    """render.to_svg 需要的 duck-type Document。"""

    def __init__(self, doc: C.Document) -> None:
        self._doc = doc
        self.path = doc.path
        self.created = doc.created
        self.guid = doc.guid
        self.streams = {}
        for name, tree in doc.tree.items():
            ordered = {}
            for n, v, t in tree:
                if n is None:
                    continue
                ordered[n] = _to_core(v)
            self.streams[name] = ordered

    @property
    def doc_info(self):
        return self.streams.get("DocInfo") or {}

    @property
    def page_info(self):
        return self.streams.get("PageInfo") or {}

    @property
    def shapes(self):
        return (self.streams.get("Shape") or {}).get("lstShape", [])

    @property
    def tags(self):
        return self.streams.get("Tag") or {}

    @property
    def texts(self):
        return (self.streams.get("Text") or {}).get("texts", [])

    def __repr__(self):
        return "RenderDocument(%r, shapes=%d)" % (self.path, len(self.shapes))


def to_svg(doc: C.Document, **kw) -> str:
    from sdffcore.render import to_svg as _to_svg
    return _to_svg(RenderDocument(doc), **kw)
