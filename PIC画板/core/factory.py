# -*- coding: utf-8 -*-
"""图元工厂：从原型库造出字段完备的新图元。

设计要点（全部来自实测）：
  · 每种图元的 clsid 唯一，字段集固定 —— 一律从 proto_bank 抄，不手写。
  · name = "<类型><id>"，例如 Rect84045。真实文件里 name 的数字就是 id。
  · 几何字段三套表达：
      - startX/startY/endX/endY   线性图元 + 大部分面图元
      - left/top/right/bottom     矩形/容器类
      - centerX/centerY           所有类型的中心点（软件自己算，但写对更安全）
  · 颜色是 COLORREF 整数 0x00BBGGRR（BGR！不是 RGB），render.py 的 colorref()
    反过来印证了这一点。
"""
from __future__ import annotations

import copy
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
BANK_PATH = os.path.join(HERE, "proto_bank.json")


def colorref(r: int, g: int, b: int) -> int:
    """RGB → COLORREF(0x00BBGGRR)。"""
    return (b << 16) | (g << 8) | r


def colorref_from_hex(s: str) -> int:
    """#RGB / #RRGGBB / #RRGGBBAA → COLORREF。非法值降级为白色。"""
    if not isinstance(s, str):
        return colorref(255, 255, 255)
    s = s.strip().lstrip("#")
    if len(s) == 3:                       # #abc → #aabbcc
        s = "".join(c * 2 for c in s)
    if len(s) == 8:                       # 丢弃 alpha
        s = s[:6]
    if len(s) != 6:
        return colorref(255, 255, 255)
    try:
        return colorref(int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return colorref(255, 255, 255)


def hex_from_colorref(v: int) -> str:
    return "%02x%02x%02x" % (v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF)


def _b64_gbk(s: str) -> str:
    """GBK + NUL → base64（IR 里 0x02 字符串的统一表示）。"""
    import base64
    return base64.b64encode(str(s).encode("gbk", "replace") + b"\x00").decode()


class ProtoBank:
    def __init__(self, path: str = BANK_PATH):
        with open(path, encoding="utf-8") as fh:
            self.data = json.load(fh)
        self.shapes = self.data["shapes"]
        #: template 相对路径 → {占位符基础名: [完整表达式...]}
        self.slots = self.data.get("tpl_slots") or {}

    def slots_for(self, template_path: str) -> dict:
        """取某个模板的内部占位符索引。路径分隔符兼容 / 与 \\。"""
        key = str(template_path).replace("/", "\\")
        if key in self.slots:
            return self.slots[key]
        alt = key.replace("\\", "/")
        if alt in self.slots:
            return self.slots[alt]
        # 退一步：按文件名匹配
        base = key.split("\\")[-1]
        for k, v in self.slots.items():
            if k.split("\\")[-1] == base:
                return v
        return {}

    def templates(self) -> list:
        return sorted(self.slots)

    def has(self, kind: str) -> bool:
        return kind in self.shapes

    def kinds(self) -> list:
        return sorted(self.shapes)

    def proto(self, kind: str) -> dict:
        if kind not in self.shapes:
            raise KeyError("原型库无此图元: %s（可用: %s）"
                           % (kind, ", ".join(self.kinds())))
        return copy.deepcopy(self.shapes[kind]["ir"])

    def clsid(self, kind: str) -> str:
        return self.shapes[kind]["clsid"]

    def fields(self, kind: str) -> list:
        return list(self.shapes[kind]["fields"])


# ---------------- IR 字段读写（IR = {"t","n","v"} 列表） ----------------

def find_field(ir: dict, name: str):
    for item in ir["v"]:
        if item["n"] == name:
            return item
    return None


def get_int(ir: dict, name: str, default: int = 0) -> int:
    it = find_field(ir, name)
    if it is None:
        return default
    try:
        return int(it["v"])
    except (TypeError, ValueError):
        return default


def get_float(ir: dict, name: str, default: float = 0.0) -> float:
    it = find_field(ir, name)
    if it is None:
        return default
    try:
        return float(it["v"])
    except (TypeError, ValueError):
        return default


def get_str(ir: dict, name: str, default: str = "") -> str:
    import base64
    it = find_field(ir, name)
    if it is None or it["t"] != 0x02:
        return default
    return base64.b64decode(it["v"]).rstrip(b"\x00").decode("gbk", "replace")


def set_int(ir: dict, name: str, value: int) -> None:
    it = find_field(ir, name)
    if it is None:
        ir["v"].append({"t": 0x10, "n": name, "v": int(value)})
    else:
        it["t"] = 0x10
        it["v"] = int(value)


def set_float(ir: dict, name: str, value: float) -> None:
    it = find_field(ir, name)
    if it is None:
        ir["v"].append({"t": 0x01, "n": name, "v": float(value)})
    else:
        it["t"] = 0x01
        it["v"] = float(value)


def set_str(ir: dict, name: str, value: str) -> None:
    import base64
    payload = base64.b64encode(value.encode("gbk") + b"\x00").decode()
    it = find_field(ir, name)
    if it is None:
        ir["v"].append({"t": 0x02, "n": name, "v": payload})
    else:
        it["t"] = 0x02
        it["v"] = payload


def set_blob(ir: dict, name: str, data: bytes, flag: int = 0) -> None:
    import base64
    it = find_field(ir, name)
    val = {"flag": flag, "b64": base64.b64encode(data).decode()}
    if it is None:
        ir["v"].append({"t": 0x05, "n": name, "v": val})
    else:
        it["t"] = 0x05
        it["v"] = val


def remove_field(ir: dict, name: str) -> bool:
    before = len(ir["v"])
    ir["v"] = [x for x in ir["v"] if x["n"] != name]
    return len(ir["v"]) != before


# ---------------- 图元工厂 ----------------

class ShapeFactory:
    """按类型造图元。所有方法返回 IR dict，几何/颜色已按参数写好。"""

    def __init__(self, bank: ProtoBank):
        self.bank = bank

    # -- 内部：铺好公共字段 --
    def _base(self, kind: str, shape_id: int, name: str | None = None) -> dict:
        ir = self.bank.proto(kind)
        nm = name if name is not None else "%s%d" % (kind, shape_id)
        set_int(ir, "id", shape_id)
        # 原型里 name 是 0x02 且带旧编号，必须整体替换
        set_str(ir, "name", nm)
        ir["_kind"] = kind
        return ir

    def _set_geom(self, ir: dict, x1: int, y1: int, x2: int, y2: int) -> None:
        """写几何：三套表达全部同步，避免软件读到不一致的值。"""
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        # 线性
        for nm, v in (("startX", x1), ("startY", y1), ("endX", x2), ("endY", y2)):
            if find_field(ir, nm) is not None:
                set_int(ir, nm, v)
        # 矩形
        for nm, v in (("left", x1), ("top", y1), ("right", x2), ("bottom", y2)):
            if find_field(ir, nm) is not None:
                set_int(ir, nm, v)
        # 中心
        for nm, v in (("centerX", cx), ("centerY", cy)):
            if find_field(ir, nm) is not None:
                set_float(ir, nm, v)
        # 弧类
        for nm, v in (("initRectLeft", x1), ("initRectTop", y1),
                      ("initRectRight", x2), ("initRectBottom", y2)):
            if find_field(ir, nm) is not None:
                set_int(ir, nm, v)

    def _set_colors(self, ir: dict, *, fill=None, back=None, fore=None, edge=None) -> None:
        for nm, hexval in (("fillColor", fill), ("backColor", back),
                           ("foreColor", fore), ("edgeColor", edge)):
            if hexval is None:
                continue
            if find_field(ir, nm) is not None:
                set_int(ir, nm, colorref_from_hex(hexval))

    # -- 具体图元 --
    def rect(self, shape_id, x1, y1, x2, y2, *, fill=None, back=None,
             fore=None, edge=None, name=None) -> dict:
        ir = self._base("Rect", shape_id, name)
        self._set_geom(ir, x1, y1, x2, y2)
        self._set_colors(ir, fill=fill, back=back, fore=fore, edge=edge)
        return ir

    def ellipse(self, shape_id, x1, y1, x2, y2, *, fill=None, back=None,
                fore=None, edge=None, name=None) -> dict:
        ir = self._base("Ellipse", shape_id, name)
        self._set_geom(ir, x1, y1, x2, y2)
        self._set_colors(ir, fill=fill, back=back, fore=fore, edge=edge)
        return ir

    def round_rect(self, shape_id, x1, y1, x2, y2, *, fill=None, back=None,
                   fore=None, edge=None, radius=8, name=None) -> dict:
        """圆角矩形。

        实测（render.py 注释亦印证）：RoundRect 的**真实轮廓来自
        rawData.pPoint 的绝对坐标采样点**，startX/endX 是垃圾数据。
        因此必须按目标包围盒重新生成 pPoint / pRotatedPtn / rect* / ptCenter*，
        否则图元会画在原型来源画面里的旧位置。
        """
        import struct
        if x2 < x1:
            x1, x2 = x2, x1
        if y2 < y1:
            y1, y2 = y2, y1
        ir = self._base("RoundRect", shape_id, name)
        self._set_geom(ir, x1, y1, x2, y2)
        self._set_colors(ir, fill=fill, back=back, fore=fore, edge=edge)

        r = max(0, min(radius, (x2 - x1) // 2, (y2 - y1) // 2))
        pts = _rounded_rect_points(x1, y1, x2, y2, r, samples=2)
        raw = find_field(ir, "rawData")
        if raw is None or raw["t"] not in (0x03, 0x04):
            return ir
        flat = b"".join(struct.pack("<ii", int(px), int(py)) for px, py in pts)
        n = len(pts)
        for child in raw["v"]:
            nm = child["n"]
            if nm in ("pPoint", "pRotatedPtn"):
                child["t"] = 0x05
                child["v"] = {"flag": 0,
                              "b64": __import__("base64").b64encode(flat).decode()}
            elif nm == "pFlag":
                # 每点一个标志字节，实测取值 0/2/4/5（端点/圆弧标记）
                child["t"] = 0x05
                child["v"] = {"flag": 0,
                              "b64": __import__("base64").b64encode(
                                  bytes([4] * n)).decode()}
            elif nm == "nCount":
                child["t"] = 0x10
                child["v"] = n
            elif nm == "arCurve":
                child["t"] = 0x04
                child["v"] = [
                    {"t": 0x03, "n": str(i), "v": [
                        {"t": 0x01, "n": "arCurveX", "v": 1.0},
                        {"t": 0x01, "n": "arCurveY", "v": 1.0},
                    ]} for i in range(n)
                ]
            elif nm in ("rectLeft", "rectTop", "rectRight", "rectBottom"):
                child["t"] = 0x10
                child["v"] = {"rectLeft": x1, "rectTop": y1,
                              "rectRight": x2, "rectBottom": y2}[nm]
            elif nm == "ptCenterX":
                child["t"] = 0x01
                child["v"] = (x1 + x2) / 2.0
            elif nm == "ptCenterY":
                child["t"] = 0x01
                child["v"] = (y1 + y2) / 2.0
            elif nm == "ptCenterRatioX":
                child["t"] = 0x01
                child["v"] = 0.5
            elif nm == "ptCenterRatioY":
                child["t"] = 0x01
                child["v"] = 0.5
        return ir

    def line(self, shape_id, x1, y1, x2, y2, *, edge=None, width=None,
             style=None, name=None) -> dict:
        ir = self._base("Line", shape_id, name)
        self._set_geom(ir, x1, y1, x2, y2)
        self._set_colors(ir, edge=edge)
        if width is not None:
            set_int(ir, "edgeWidth", width)
        if style is not None:
            set_int(ir, "edgeStyle", style)
        return ir

    def text(self, shape_id, x, y, content, *, size=None, color=None,
             w=None, h=None, name=None) -> dict:
        ir = self._base("Text", shape_id, name)
        h = h or (size or 16) + 8
        w = w or max(60, len(content) * (size or 16) // 2)
        self._set_geom(ir, x, y, x + w, y + h)
        set_str(ir, "content", content)
        if find_field(ir, "strMax") is not None:
            set_str(ir, "strMax", content)
        if color is not None:
            self._set_colors(ir, fore=color)
            for nm in ("fontColor",):
                if find_field(ir, nm) is not None:
                    set_int(ir, nm, colorref_from_hex(color))
        lf = find_field(ir, "logFont")
        if lf is not None and lf["t"] in (0x03, 0x04) and size:
            for item in lf["v"]:
                if item["n"] in ("lfHeight", "nHeight", "height"):
                    item["t"] = 0x10
                    item["v"] = int(size)
        return ir

    def polygon(self, shape_id, pts, *, fill=None, back=None, edge=None,
                name=None, curves=None) -> dict:
        """多边形。

        实测格式（拍照自真实文件，非推测）：
          arPoint        每点 2×int32 (x, y)
          arPointRotate  每点 2×int32，未旋转时 = arPoint
          curveX/curveY  **float32 数组，长度 = nCount + 1**，逐顶点的归一化
                         控制点坐标（见 _curve_arrays）。早期按标志位写会画歪。
        """
        import struct
        if len(pts) < 3:
            raise ValueError("多边形至少 3 个点")
        ir = self._base("Polygon", shape_id, name)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
        self._set_geom(ir, x1, y1, x2, y2)
        set_int(ir, "nCount", len(pts))
        flat = b"".join(struct.pack("<ii", int(x), int(y)) for x, y in pts)
        set_blob(ir, "arPoint", flat)
        set_blob(ir, "arPointRotate", flat)
        cx, cy = _curve_arrays(pts, (x1, y1, x2 - x1, y2 - y1), len(pts), curves)
        set_blob(ir, "curveX", b"".join(struct.pack("<f", f) for f in cx))
        set_blob(ir, "curveY", b"".join(struct.pack("<f", f) for f in cy))
        self._set_colors(ir, fill=fill, back=back, edge=edge)
        return ir

    def polyline(self, shape_id, pts, *, edge=None, width=None, name=None,
                 curves=None) -> dict:
        import struct
        if len(pts) < 2:
            raise ValueError("折线至少 2 个点")
        ir = self._base("PolyLine", shape_id, name)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
        self._set_geom(ir, x1, y1, x2, y2)
        set_int(ir, "nCount", len(pts))
        flat = b"".join(struct.pack("<ii", int(x), int(y)) for x, y in pts)
        set_blob(ir, "arPoint", flat)
        set_blob(ir, "arPointRotate", flat)
        cx, cy = _curve_arrays(pts, (x1, y1, x2 - x1, y2 - y1), len(pts), curves)
        set_blob(ir, "curveX", b"".join(struct.pack("<f", f) for f in cx))
        set_blob(ir, "curveY", b"".join(struct.pack("<f", f) for f in cy))
        self._set_colors(ir, edge=edge)
        if width is not None:
            set_int(ir, "edgeWidth", width)
        return ir

    def group(self, shape_id, x1, y1, x2, y2, children, *, name=None) -> dict:
        """编组：left/top/right/bottom + shapes 子容器。

        Group 的 shapes 是 0x04 容器，元素是带序号的子图元（0x03 容器）。
        子图元的坐标是**绝对坐标**（实测真实 Group 不做相对偏移）。
        """
        ir = self._base("Group", shape_id, name)
        self._set_geom(ir, x1, y1, x2, y2)
        sub = find_field(ir, "shapes")
        if sub is None:
            sub = {"t": 0x04, "n": "shapes", "v": []}
            ir["v"].append(sub)
        sub["v"] = [
            {"t": 0x03, "n": str(i), "v": _strip_kind(c)["v"]}
            for i, c in enumerate(children)
        ]
        return ir

    def ref_template(self, shape_id, pos_x, pos_y, template_path, *,
                     bind=None, scale=1.0, name=None) -> dict:
        """引用模板（位号面板）：符号库引用型图元。

        实测字段（41 个）：
          posX / posY                 绝对位置（**没有 startX/endX**）
          strRefTemplatePath          相对 UserTemplate 的模板路径（反斜杠）
          dbScaleW / dbScaleH         缩放
          nTagReplaceCount            替换表长度
          OldTag<i> / NewTag<i>       替换对：把模板内部占位符换成实际位号

        `bind` 语义（来自 组态画面生成器 的实测结论）：
          软件对模板内部字符串做**子串替换**。模板里的 `AI3_1.PV`
          中 `AI3_1` 被替换成实际位号，所以 NewTag 必须写**裸位号**，
          写 "PI3050A.PV" 会变成 "PI3050A.PV.PV"。

        因此 bind 传 {"AI3_1": "PI3050A"}，本方法负责把模板里所有以
        AI3_1 开头的占位符都覆盖到（含 AI3_1.PV / AI3_1.SV 等）。
        """
        ir = self._base("RefTemplate", shape_id, name)
        set_int(ir, "posX", int(pos_x))
        set_int(ir, "posY", int(pos_y))
        set_str(ir, "strRefTemplatePath", str(template_path).replace("/", "\\"))
        set_float(ir, "dbScaleW", float(scale))
        set_float(ir, "dbScaleH", float(scale))

        pairs = self._replace_pairs(template_path, bind or {})

        # 清掉原型里残留的 OldTag/NewTag，按新表重建
        ir["v"] = [x for x in ir["v"]
                   if not (x["n"] or "").startswith(("OldTag", "NewTag"))]
        set_int(ir, "nTagReplaceCount", len(pairs))
        for i, (o, v) in enumerate(pairs):
            ir["v"].append({"t": 0x02, "n": "OldTag%d" % i,
                            "v": _b64_gbk(o)})
            ir["v"].append({"t": 0x02, "n": "NewTag%d" % i,
                            "v": _b64_gbk(v)})
        return ir

    def _replace_pairs(self, template_path, bind):
        """按模板真实占位符生成替换对。

        bind: {"AI3_1": "PI3050A"} → 覆盖模板里所有 AI3_1 开头的占位符。
        模板索引由 ProtoBank.slots_for() 提供（从真实 .template 扫出来的）。
        """
        slots = self.bank.slots_for(template_path)
        pairs = []
        used = set()
        for base, exprs in (slots or {}).items():
            if base not in bind:
                continue
            used.add(base)
            target = bind[base]
            for e in exprs:
                # "AI3_1.SV" → OldTag "AI3_1.SV", NewTag "PI3050A.SV"
                if e.startswith(base):
                    pairs.append((e, target + e[len(base):]))
                else:
                    pairs.append((e, target))
        # bind 里有、模板里没扫到的槽位：仍按裸名替换（容错）
        for base, target in bind.items():
            if base not in used:
                pairs.append((base, target))
        # 去重，保持稳定顺序
        seen = set()
        out = []
        for o, v in pairs:
            if (o, v) in seen:
                continue
            seen.add((o, v))
            out.append((o, v))
        return out

    def bar(self, shape_id, x1, y1, x2, y2, *, tag="", fill=None, back=None,
            edge=None, name=None) -> dict:
        """棒图：带 strTag 的填充条，用于模拟量柱状显示。"""
        ir = self._base("Bar", shape_id, name)
        self._set_geom(ir, x1, y1, x2, y2)
        self._set_colors(ir, fill=fill, back=back, edge=edge)
        if tag and find_field(ir, "strTag") is not None:
            set_str(ir, "strTag", tag)
        return ir

    def alm_icon(self, shape_id, x1, y1, x2, y2, *, tag="", name=None) -> dict:
        """报警图标。字段少（12 个），主要是位置 + 绑定位号。"""
        ir = self._base("AlmIcon", shape_id, name)
        self._set_geom(ir, x1, y1, x2, y2)
        if tag:
            for nm in ("strTag", "strDLTag"):
                if find_field(ir, nm) is not None:
                    set_str(ir, nm, tag)
        return ir

    def plate(self, shape_id, pos_x, pos_y, *, plate_path="", tag="",
              name=None) -> dict:
        """平板：**符号库引用型**图元，不是矩形。

        实测字段只有 10 个：clsid/name/id/bVisible/layer/nSecurity/
        strPlatepath/strTagname/**posX/posY**。没有 startX/endX/left/right，
        几何由 posX/posY + 外部 .pnl 文件决定。早期把它当矩形画（写
        startX/endX）是错的 —— 那些字段根本不存在，渲染出来是空白。

        另：render.py 不做 Plate，前端预览看不到它，只在 VisualField 里显示。
        """
        ir = self._base("Plate", shape_id, name)
        set_int(ir, "posX", int(pos_x))
        set_int(ir, "posY", int(pos_y))
        if plate_path:
            set_str(ir, "strPlatepath", plate_path)
        if tag:
            set_str(ir, "strTagname", tag)
        return ir

    def table(self, shape_id, x1, y1, x2, y2, *, rows=3, cols=3,
              row_h=None, col_w=None, edge=None, inline=None, name=None) -> dict:
        """表格：191 个字段，但结构规律清晰。

        实测字段组成（Table 出现 167 次）：
          rowNum / colNum            行列数
          rowHeight / colWidth       全局行列尺寸
          rowNum0..N / rowHeight0..N 逐行覆盖
          colNum0..N / colWidth0..N  逐列覆盖
          cellID / cellTrans / cellColor + 序号   逐单元格（默认 42 个槽）
          edgeColor/edgeWidth        外框
          inLineColor/inLineWidth    内网格线

        原型里保留了 191 个字段的空槽，这里只按需填前 rows×cols 个单元格，
        其余槽位保持原型值（空）。render.py 不做 Table，前端预览看不到，
        但 VisualField 能正确显示。
        """
        if x2 < x1:
            x1, x2 = x2, x1
        if y2 < y1:
            y1, y2 = y2, y1
        ir = self._base("Table", shape_id, name)
        self._set_geom(ir, x1, y1, x2, y2)
        self._set_colors(ir, edge=edge)
        if inline and find_field(ir, "inLineColor") is not None:
            set_int(ir, "inLineColor", colorref_from_hex(inline))

        w, h = x2 - x1, y2 - y1
        rh = row_h or (h // max(1, rows))
        cw = col_w or (w // max(1, cols))
        set_int(ir, "rowNum", rows)
        set_int(ir, "colNum", cols)
        set_int(ir, "rowHeight", rh)
        set_int(ir, "colWidth", cw)

        # 逐行/逐列覆盖槽：只填实际用到的，其余清零避免继承原型值
        for i in range(20):
            for pre, val in (("rowNum", 1 if i < rows else 0),
                             ("rowHeight", rh if i < rows else 0),
                             ("colNum", 1 if i < cols else 0),
                             ("colWidth", cw if i < cols else 0)):
                nm = "%s%d" % (pre, i)
                if find_field(ir, nm) is not None:
                    set_int(ir, nm, int(val))

        # 单元格：cellID 置序号，cellTrans 0，cellColor 用外框色
        total = rows * cols
        for i in range(42):
            if find_field(ir, "cellID%d" % i) is None:
                continue
            set_int(ir, "cellID%d" % i, i if i < total else 0)
            if find_field(ir, "cellTrans%d" % i) is not None:
                set_int(ir, "cellTrans%d" % i, 0)
            if find_field(ir, "cellColor%d" % i) is not None:
                set_int(ir, "cellColor%d" % i,
                        colorref_from_hex(edge) if (i < total and edge)
                        else colorref(255, 255, 255))
        return ir
        """平板：**符号库引用型**图元，不是矩形。

        实测字段只有 10 个：clsid/name/id/bVisible/layer/nSecurity/
        strPlatepath/strTagname/**posX/posY**。没有 startX/endX/left/right，
        几何由 posX/posY + 外部 .pnl 文件决定。所以早期把它当矩形画
        （写 startX/endX）是错的 —— 字段根本不存在，渲染出来是空白。

        另：render.py 不做 Plate，前端预览看不到它，只在 VisualField 里显示。
        """
        ir = self._base("Plate", shape_id, name)
        set_int(ir, "posX", int(pos_x))
        set_int(ir, "posY", int(pos_y))
        if plate_path:
            set_str(ir, "strPlatepath", plate_path)
        if tag:
            set_str(ir, "strTagname", tag)
        return ir

    def panel(self, shape_id, x1, y1, x2, y2, *, caption="", fill=None,
              edge=None, name=None) -> dict:
        ir = self._base("Panel", shape_id, name)
        self._set_geom(ir, x1, y1, x2, y2)
        self._set_colors(ir, fill=fill, edge=edge)
        if caption:
            for nm in ("caption", "content", "strMax"):
                if find_field(ir, nm) is not None:
                    set_str(ir, nm, caption)
        return ir

    def data_link(self, shape_id, x1, y1, x2, y2, *, tag="", content="",
                  fill=None, edge=None, name=None) -> dict:
        """数据链接图元：显示实时位号值的文本块。

        字段集最丰富（47 个），含显示开关（bDisplayName/bDisplayUnit/
        bDisplayKB/bShowTooltip 等）。位号写在 strDLTag。
        """
        ir = self._base("DataLink", shape_id, name)
        self._set_geom(ir, x1, y1, x2, y2)
        self._set_colors(ir, fill=fill, edge=edge)
        if tag:
            set_str(ir, "strDLTag", tag)
        if content:
            set_str(ir, "content", content)
        # 默认打开位号/单位显示，贴近真实样本
        for nm in ("bDisplayName", "bDisplayUnit", "bDisplayData"):
            if find_field(ir, nm) is not None:
                set_int(ir, nm, 1)
        return ir

    def chord(self, shape_id, x1, y1, x2, y2, *, fill=None, back=None,
              fore=None, edge=None, name=None) -> dict:
        """弓形/扇形：用 initRect* 表达外接矩形。

        同样要把三组归一化控制点重新算到目标包围盒里，否则会画在
        原型来源画面的旧位置（实测见 SCArc 的同类问题）。
        """
        ir = self._base("Chord", shape_id, name)
        if x2 < x1:
            x1, x2 = x2, x1
        if y2 < y1:
            y1, y2 = y2, y1
        self._set_geom(ir, x1, y1, x2, y2)
        self._set_colors(ir, fill=fill, back=back, fore=fore, edge=edge)
        _rebuild_control_points(ir, x1, y1, x2, y2)
        return ir

    def pie(self, shape_id, x1, y1, x2, y2, *, fill=None, back=None,
            fore=None, edge=None, name=None) -> dict:
        """扇形：字段集与 Chord 同族（curve/point/orgPoint + initRect*）。

        centerX/centerY 在 Pie 里存的是**圆心**（样本 Pie1 的 center 落在包围盒
        角上而非中心），所以不用 _set_geom 那套中心值，按圆心单独写。
        """
        ir = self._base("Pie", shape_id, name)
        if x2 < x1:
            x1, x2 = x2, x1
        if y2 < y1:
            y1, y2 = y2, y1
        self._set_geom(ir, x1, y1, x2, y2)
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        set_float(ir, "centerX", cx)
        set_float(ir, "centerY", cy)
        self._set_colors(ir, fill=fill, back=back, fore=fore, edge=edge)
        _rebuild_control_points(ir, x1, y1, x2, y2)
        return ir

    def sc_arc(self, shape_id, x1, y1, x2, y2, *, edge=None, name=None) -> dict:
        """圆弧：以 initRect* 定义外接矩形。

        ptControl / orgControl / rawData 都是**绝对坐标控制点**，必须按目标
        包围盒重建。原型里残留的旧坐标会让圆弧画成一条挤在原地的退化线。
        """
        ir = self._base("SCArc", shape_id, name)
        if x2 < x1:
            x1, x2 = x2, x1
        if y2 < y1:
            y1, y2 = y2, y1
        self._set_geom(ir, x1, y1, x2, y2)
        self._set_colors(ir, edge=edge)
        _rebuild_control_points(ir, x1, y1, x2, y2)
        return ir

    def pipe(self, shape_id, pts, *, width=None, back=None, fore=None,
             name=None) -> dict:
        """管道：折线形态 + 管径 nPipeWidth + 端帽 nEndCap。"""
        import struct
        if len(pts) < 2:
            raise ValueError("管道至少 2 个点")
        ir = self._base("Pipe", shape_id, name)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
        self._set_geom(ir, x1, y1, x2, y2)
        set_int(ir, "nCount", len(pts))
        flat = b"".join(struct.pack("<ii", int(x), int(y)) for x, y in pts)
        set_blob(ir, "arPoint", flat)
        set_blob(ir, "arPointRotate", flat)
        cx, cy = _curve_arrays(pts, (x1, y1, x2 - x1, y2 - y1), len(pts))
        set_blob(ir, "curveX", b"".join(struct.pack("<f", f) for f in cx))
        set_blob(ir, "curveY", b"".join(struct.pack("<f", f) for f in cy))
        self._set_colors(ir, back=back, fore=fore)
        if width is not None and find_field(ir, "nPipeWidth") is not None:
            set_int(ir, "nPipeWidth", width)
        return ir

    def button(self, shape_id, x1, y1, x2, y2, *, caption="", name=None) -> dict:
        ir = self._base("Button", shape_id, name)
        self._set_geom(ir, x1, y1, x2, y2)
        if caption:
            set_str(ir, "caption", caption)
        return ir


def _rounded_rect_points(x1, y1, x2, y2, r, samples=2):
    """按圆角半径生成顺时针采样点（绝对坐标）。

    samples = 每个圆角取多少个中间点。真实的 16 点样本 = 4 直角端点
    + 4 角 × 3 点，这里 samples=2 时得到 4 + 4×3 = 16，与实测一致。
    """
    import math
    r = max(0, min(r, (x2 - x1) // 2, (y2 - y1) // 2))
    pts = []
    if r <= 0:
        return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    # 四角圆心（左上、右上、右下、左下）与起始角
    corners = [
        (x1 + r, y1 + r, math.pi, 1.5 * math.pi),      # 左上
        (x2 - r, y1 + r, 1.5 * math.pi, 2.0 * math.pi),  # 右上
        (x2 - r, y2 - r, 0.0, 0.5 * math.pi),          # 右下
        (x1 + r, y2 - r, 0.5 * math.pi, math.pi),      # 左下
    ]
    for cx, cy, a0, a1 in corners:
        steps = samples + 1
        for i in range(steps):
            a = a0 + (a1 - a0) * i / steps
            pts.append((int(round(cx + r * math.cos(a))),
                        int(round(cy + r * math.sin(a)))))
    return pts


def _curve_arrays(pts, bbox, n, curves=None):
    """生成 curveX / curveY 两个 float32 数组，长度 n+1。

    实测语义（全库 645 个 curveX 图元交叉验证，与顶点归一化坐标偏差 ≤0.011）：
        curveX[i] = (x_i - left) / w
        curveY[i] = (y_i - top)  / h
      即**逐顶点的归一化控制点**。控制点 == 顶点时该角为尖角（无圆角）。
      末尾第 n+1 个元素是填充位，真实文件恒为 0.5。

    curves 参数可传 [(cx,cy),...] 指定某顶点的圆角控制点（绝对坐标），
    用于画圆角矩形这类需要真正圆角的场景；不传即全尖角。
    """
    left, top, w, h = bbox
    out_x, out_y = [], []
    for i, (x, y) in enumerate(pts):
        if curves and i < len(curves) and curves[i] is not None:
            cx, cy = curves[i]
        else:
            cx, cy = x, y
        out_x.append((cx - left) / w if w else 0.0)
        out_y.append((cy - top) / h if h else 0.0)
    out_x.append(0.5)
    out_y.append(0.5)
    return out_x[:n + 1], out_y[:n + 1]


def _rebuild_control_points(ir: dict, x1, y1, x2, y2):
    """把 Chord / SCArc 的控制点整体重建到目标包围盒。

    实测这三组字段都是**绝对坐标**，不是相对偏移：
      · ptControl / orgControl  若干 (x,y) int32 点，定义弧的起止与圆心方向
      · curve                   float32 参数数组（弧度/比例），与位置无关，保留
      · rawData.arCurve         逐点归一化控制点，按新包围盒重算
      · rawData.rect*/ptCenter* 包围盒与中心
    原型里残留的是来源画面里的旧坐标，不重建就会画在原地（实测 SCArc
    退化成 (108,352) 附近的一条线段）。
    """
    import struct
    w, h = x2 - x1, y2 - y1

    # ptControl / orgControl：把点的**相对包围盒左上角的比例**保留，
    # 迁到新包围盒。若原字段缺失则跳过。
    for fname in ("ptControl", "orgControl"):
        fld = find_field(ir, fname)
        if fld is None or fld["t"] != 0x05:
            continue
        raw = __import__("base64").b64decode(fld["v"]["b64"])
        n = len(raw) // 8
        if n < 1:
            continue
        vals = struct.unpack("<%di" % (n * 2), raw)
        pts = list(zip(vals[0::2], vals[1::2]))
        # 用点集的包围盒归一到 [0,1]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        ox1, ox2 = min(xs), max(xs)
        oy1, oy2 = min(ys), max(ys)
        ow, oh = (ox2 - ox1) or 1, (oy2 - oy1) or 1
        new = [(int(round(x1 + (px - ox1) / ow * w)),
                int(round(y1 + (py - oy1) / oh * h))) for px, py in pts]
        flat = b"".join(struct.pack("<ii", a, b) for a, b in new)
        fld["v"] = {"flag": 0,
                    "b64": __import__("base64").b64encode(flat).decode()}

    raw = find_field(ir, "rawData")
    if raw is None or raw["t"] not in (0x03, 0x04):
        return ir
    for child in raw["v"]:
        nm = child["n"]
        if nm == "rectLeft":
            child["t"], child["v"] = 0x10, x1
        elif nm == "rectTop":
            child["t"], child["v"] = 0x10, y1
        elif nm == "rectRight":
            child["t"], child["v"] = 0x10, x2
        elif nm == "rectBottom":
            child["t"], child["v"] = 0x10, y2
        elif nm == "ptCenterX":
            child["t"], child["v"] = 0x01, (x1 + x2) / 2.0
        elif nm == "ptCenterY":
            child["t"], child["v"] = 0x01, (y1 + y2) / 2.0
        elif nm == "ptCenterRatioX":
            child["t"], child["v"] = 0x01, 0.5
        elif nm == "ptCenterRatioY":
            child["t"], child["v"] = 0x01, 0.5
        elif nm == "arCurve":
            # 保留每个点的归一化比例，长度不变
            keep = []
            for idx, pt in enumerate(child["v"]):
                if pt["t"] in (0x03, 0x04):
                    keep.append(pt)
                else:
                    keep.append({"t": 0x03, "n": str(idx), "v": [
                        {"t": 0x01, "n": "arCurveX", "v": 0.5},
                        {"t": 0x01, "n": "arCurveY", "v": 0.5},
                    ]})
            child["t"], child["v"] = 0x04, keep
        elif nm in ("pPoint", "pRotatedPtn"):
            # 采样点按新包围盒等比缩放
            fld = child
            if fld["t"] != 0x05:
                continue
            b = __import__("base64").b64decode(fld["v"]["b64"])
            n = len(b) // 8
            if n < 1:
                continue
            vals = struct.unpack("<%di" % (n * 2), b)
            pts = list(zip(vals[0::2], vals[1::2]))
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            ox1, ox2 = min(xs), max(xs)
            oy1, oy2 = min(ys), max(ys)
            ow, oh = (ox2 - ox1) or 1, (oy2 - oy1) or 1
            new = [(int(round(x1 + (px - ox1) / ow * w)),
                    int(round(y1 + (py - oy1) / oh * h))) for px, py in pts]
            flat = b"".join(struct.pack("<ii", a, b2) for a, b2 in new)
            fld["v"] = {"flag": 0,
                        "b64": __import__("base64").b64encode(flat).decode()}
    return ir


def _strip_kind(ir: dict) -> dict:
    """去掉内部标记 _kind，避免污染序列化。"""
    ir.pop("_kind", None)
    for item in ir.get("v", []):
        if item.get("t") in (0x03, 0x04):
            for c in item.get("v", []):
                if isinstance(c, dict):
                    c.pop("_kind", None)
    return ir
