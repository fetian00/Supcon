# -*- coding: utf-8 -*-
"""SDFF → XML 写入器：复刻 SDFF2XMLD.exe 的输出。

已实测确认的规则（186 个真实文件 + 人工构造边界样例）：

1. 文件头
   `<?xml version="1.0" encoding="gb2312" ?>` + CRLF
   `<!-- exported from <源文件全路径> by Sdff2Xml -->` + CRLF
   `<SDFF uuid="<guid>" time="<YYYY-M-DTH:M:S.mmm>">` + CRLF
   `</SDFF>` + CRLF（文件以一个 CRLF 结束）

2. 缩进：每层一个 TAB；换行 CRLF。

3. Section
   `<Section name="X" compressed="true|false" protected="ture|false">`
     compressed ← 目录项 flag & 1
     protected  ← 目录项 flag & 2（原文把 true 写成 ture，逐字复刻）

4. 容器输出
   tag 0x03 → `<item name="K" type="3">` + `<Object>` …… `</Object>` + `</item>`
   tag 0x04 → `<item name="K" type="4">` + `<Array>`  …… `</Array>`  + `</item>`
   **注意**：0x04 的 `<Array>` 内若是"带名字段"（字典语义），子项仍输出 `name` 属性；
   实测 `<Array>` 里既有 `<item type="2">`（无名）也有 `<item name="k1" type="16">`。
   原程序不区分「数字键/字符串键」，只看 tag。

5. 标量
   type="16" int32  → 十进制，有符号
   type="1"  double → C 的 "%g"（6 位有效数字），指数写成 e+006 / e-005 三位指数
   type="8"  byte   → 非 0 写 true，0 写 false
   type="2"  string → 原文（只做 4 个字符转义）
   type="5"  blob   → 大写十六进制，无分隔

6. 字符串转义（**只有 4 个**，不转义换行/制表符）
   & → &amp;   < → &lt;   > → &gt;   ' → &apos;   " → &quot;
   实测：`a<b>c&d'e"f` → `a&lt;b&gt;c&amp;d&apos;e&quot;f`
   实测：字符串里的 \r / \n / \t **原样输出**（不额外插入 \r），
   于是源串 "A\r\nB" 在 XML 里成为 "A\r\r\nB"（XML 声明为 gb2312，读回时按
   XML 规范会把 \r\n 归一为 \n，语义上仍是 2 个换行前的形态）。

7. 字段顺序
   原程序按「类 schema 顺序」输出（与文件内顺序无关，且同名字段在不同容器里
   位置不同）。本写入器**默认按文件原始顺序**输出——语义等价、可 diff；
   另提供 `schema_order=True` 用实测推导的类顺序表复刻原程序。
"""
from __future__ import annotations

import math

from . import container as C

ENCODING = "gb2312"

TYPE_MAP = {0x10: "16", 0x01: "1", 0x08: "8", 0x02: "2", 0x05: "5",
            0x03: "3", 0x04: "4"}

_UNESC = (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"),
          ("'", "&apos;"), ('"', "&quot;"))


def escape(text: str) -> str:
    """字符串转义 + 换行展开，**完全复刻原程序的可见行为**。

    原程序两点行为（186 个真实文件 + 人工构造边界样例实测）：
      1. 只转义 5 个字符：& < > ' "
      2. 文件以**文本模式**写出，CRT 把每个 \\n 转成 \\r\\n
         （所以源串 "A\\r\\nB" 落盘成 "A\\r\\r\\nB"；孤立 \\r 不受影响）
    """
    for a, b in _UNESC:
        text = text.replace(a, b)
    return text.replace("\n", "\r\n")


def fmt_double(v: float) -> str:
    """C printf("%g") 的复刻：6 位有效数字，指数至少两位（C 是三位，如 e+006）。"""
    if v != v:                       # NaN
        return "nan"
    if math.isinf(v):
        return "inf" if v > 0 else "-inf"
    # Python 的 %g 与 C 基本一致；差别只在指数位数
    s = "%g" % v
    if "e" in s:
        mant, exp = s.split("e")
        sign = "-" if exp.startswith("-") else "+"
        digits = exp.lstrip("+-").lstrip("0") or "0"
        s = "%se%s%03d" % (mant, sign, int(digits)) if sign == "+" else \
            "%se%s%03d" % (mant, sign, int(digits))
    return s


def fmt_scalar(tag: int, value) -> str:
    if tag == 0x10:
        return str(int(value))
    if tag == 0x01:
        return fmt_double(float(value))
    if tag == 0x08:
        return "true" if int(value) else "false"
    if tag == 0x02:
        return escape(value)
    return ""


def fmt_blob(blob: C.Blob) -> str:
    return blob.data.hex().upper()


class XmlWriter:
    def __init__(self, *, schema_order: bool = False, class_orders: dict | None = None,
                 indent: str = "\t", newline: str = "\r\n",
                 collapse_duplicates: bool = True) -> None:
        self.schema_order = schema_order
        self.class_orders = class_orders or {}
        self.indent = indent
        self.newline = newline
        # 原程序把字段存进哈希表，同名字段互相覆盖 → 重复项只保留**最后一个**。
        # 实测 产品管线.pic / 后备液氮贮存系统_低压.pic / 氧氮精馏.pic 三个文件
        # 里各有 2 个容器带重复 oldAngle，原 exe 各少输出 4 项。
        self.collapse_duplicates = collapse_duplicates

    def _dedupe(self, items):
        if not self.collapse_duplicates:
            return items
        seen = {}
        for idx, (name, value, tag) in enumerate(items):
            seen[name] = idx          # 最后出现的胜出
        if len(seen) == len(items):
            return items
        return [it for i, it in enumerate(items) if seen[it[0]] == i]

    # ---- 排序 ----
    def _ordered(self, node: C.Container, section: str):
        items = self._dedupe(list(node))
        if not self.schema_order:
            return items
        cls = None
        for name, value, tag in items:
            if name == "clsid" and tag == 0x05:
                cls = value.data.hex().upper()
                break
        key = "%s|%s" % (section, cls or "")
        order = self.class_orders.get(key, {}).get("order")
        if not order:
            return items
        pos = {n: i for i, n in enumerate(order)}
        return sorted(items, key=lambda it: (pos.get(it[0], len(pos)), items.index(it)))

    # ---- 输出 ----
    def _emit(self, out: list, node: C.Container, depth: int, section: str,
              wrapper: str, show_names: bool = True) -> None:
        pad = self.indent * depth
        out.append(pad + "<%s>" % wrapper)
        for name, value, tag in self._ordered(node, section):
            t = TYPE_MAP.get(tag, "?")
            # 只有 tag 0x03（Object）里的字段才写 name 属性；
            # tag 0x04（Array）里的字段一律不写 name（原程序实测如此，
            # 即使该字段在文件里是有名字的字典项）。
            attr = ' name="%s"' % escape(name) if (show_names and name is not None) else ""
            if tag in (0x03, 0x04):
                inner = "Object" if tag == 0x03 else "Array"
                out.append(pad + self.indent + '<item%s type="%s">' % (attr, t))
                self._emit(out, value, depth + 2, section, inner,
                           show_names=(tag == 0x03))
                out.append(pad + self.indent + "</item>")
            elif tag == 0x05:
                out.append(pad + self.indent
                           + '<item%s type="5">%s</item>'
                           % (attr, fmt_blob(value)))
            else:
                out.append(pad + self.indent
                           + '<item%s type="%s">%s</item>'
                           % (attr, t, fmt_scalar(tag, value)))
        out.append(pad + "</%s>" % wrapper)

    def dumps(self, doc: C.Document, source_path: str | None = None,
              newline_at_eof: bool = True) -> str:
        nl = self.newline
        out = ['<?xml version="1.0" encoding="gb2312" ?>',
               "<!-- exported from %s by Sdff2Xml -->"
               % (source_path if source_path is not None else (doc.path or "")),
               '<SDFF uuid="%s" time="%s">'
               % (C.guid_text(doc.guid), C.created_text(doc))]
        for name in doc.order:
            st = doc.streams[name]
            out.append('%s<Section name="%s" compressed="%s" protected="%s">'
                       % (self.indent, escape(name),
                          "true" if st.compressed else "false",
                          "ture" if st.protected else "false"))
            tree = doc.tree.get(name)
            if tree is not None:
                self._emit(out, tree, 2, name, "Object")
            out.append("%s</Section>" % self.indent)
        out.append("</SDFF>")
        text = nl.join(out)
        if newline_at_eof:
            text += nl
        return text

    def dump_bytes(self, doc: C.Document, source_path: str | None = None) -> bytes:
        return self.dumps(doc, source_path).encode(ENCODING, "replace")


def dumps(doc: C.Document, source_path: str | None = None, **kw) -> str:
    return XmlWriter(**kw).dumps(doc, source_path)


def write(doc: C.Document, path, source_path: str | None = None, **kw) -> None:
    with open(path, "wb") as fh:
        fh.write(XmlWriter(**kw).dump_bytes(doc, source_path))
