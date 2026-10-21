# -*- coding: utf-8 -*-
"""把 ``render.py`` 生成的 SVG 画到 tkinter Canvas 上。

**为什么不用 cairosvg**：那需要本机装 libcairo，打包进 exe 更麻烦。
这里只认 ``render.py`` 自己会吐的那一小撮元素——rect / ellipse / line /
polygon / polyline / path(M L H V Q C Z) / text+tspan / linearGradient——
用 Canvas 原生图元重绘，保持零第三方依赖，且任意窗口尺寸都是矢量清晰的。

保真度取舍：
* 渐变填充：矩形按色阶分段画横/竖条带（VF 的面渐变就是水平条带，视觉一致）；
  其它图元取渐变中点色，不做逐像素裁剪。
* 网纹填充（``<pattern>``，即 VF 的 GDI 画刷）：把网纹线当无限直线与图元
  多边形求交后逐段画线（Canvas 无裁剪，见 ``_hatch``）。
* 透明度（opacity / fill-opacity）：Canvas 无 alpha，直接忽略。
* 描边虚线：``stroke-dasharray`` 转成 Canvas dash。
"""
from __future__ import annotations

import math
import re
import tkinter.font as tkfont
import xml.etree.ElementTree as ET

_NUM = re.compile(r"-?\d*\.?\d+(?:[eE][-+]?\d+)?")
_CMD = re.compile(r"[MmLlHhVvQqCcZzAaSsTt]")

#: 渐变分段数：够平滑，又不会把 Canvas item 撑爆
_GRAD_BANDS = 28

#: 网纹线宽（用户单位，render.py 的 pattern 固定 stroke-width="1"）
_HATCH_WIDTH = 1.0


def _tag(elem) -> str:
    return elem.tag.rsplit("}", 1)[-1]


def _f(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _hex(color: str) -> str:
    """#RRGGBB 规范化；不认识的直接回退黑色。"""
    color = (color or "").strip()
    if color.startswith("#"):
        if len(color) == 4:  # #abc
            return "#" + "".join(c * 2 for c in color[1:])
        if len(color) == 7:
            return color.lower()
    return "#000000"


def _is_none(color: str) -> bool:
    return color in ("", "none", "transparent", None)


class SvgPreview:
    """SVG → Canvas 渲染器，绑定在给定的 Canvas 上，随窗口尺寸自适应。"""

    def __init__(self, canvas, padding: int = 16, background: str = "#ffffff"):
        self.canvas = canvas
        self.padding = padding
        self.background = background
        self._root = None
        self._grads: dict[str, tuple] = {}
        self._patterns: dict[str, tuple] = {}
        self._viewbox = (0.0, 0.0, 1.0, 1.0)
        self._families = set(tkfont.families(canvas))
        self._resize_job = None
        self._message: str | None = None
        canvas.bind("<Configure>", self._on_resize, add="+")

    # ---------------- 对外 ----------------
    def show_svg(self, svg: str) -> None:
        self._message = None
        try:
            self._root = ET.fromstring(svg)
        except ET.ParseError as exc:
            self._root = None
            self.show_message(f"SVG 解析失败：{exc}")
            return
        self._grads = self._collect_gradients(self._root)
        self._patterns = self._collect_patterns(self._root)
        self._viewbox = self._read_viewbox(self._root)
        self.redraw()

    def show_message(self, text: str) -> None:
        self._root = None
        self._message = text
        self.redraw()

    def redraw(self) -> None:
        canvas = self.canvas
        canvas.delete("all")
        width = max(canvas.winfo_width(), 1)
        height = max(canvas.winfo_height(), 1)
        canvas.configure(background=self.background)
        if self._root is None:
            canvas.create_text(width / 2, height / 2, text=self._message or "",
                               fill="#8a8a8a", font=("Microsoft YaHei UI", -12),
                               width=max(width - 60, 80), justify="center")
            return

        vx, vy, vw, vh = self._viewbox
        pad = self.padding
        scale = min((width - 2 * pad) / vw, (height - 2 * pad) / vh)
        if scale <= 0:
            return
        ox = (width - vw * scale) / 2 - vx * scale
        oy = (height - vh * scale) / 2 - vy * scale
        self._sx, self._sy, self._scale = ox, oy, scale
        for child in list(self._root):
            self._draw(child)

    # ---------------- 坐标 ----------------
    def _x(self, value) -> float:
        return self._sx + _f(value) * self._scale

    def _y(self, value) -> float:
        return self._sy + _f(value) * self._scale

    def _l(self, value) -> float:
        return _f(value) * self._scale

    # ---------------- 解析辅助 ----------------
    @staticmethod
    def _read_viewbox(root) -> tuple[float, float, float, float]:
        raw = root.get("viewBox") or ""
        parts = [_f(p) for p in re.split(r"[\s,]+", raw.strip()) if p]
        if len(parts) == 4 and parts[2] > 0 and parts[3] > 0:
            return parts[0], parts[1], parts[2], parts[3]
        return 0.0, 0.0, _f(root.get("width"), 1) or 1, _f(root.get("height"), 1) or 1

    @staticmethod
    def _collect_gradients(root) -> dict[str, tuple]:
        grads = {}
        for elem in root.iter():
            if _tag(elem) != "linearGradient":
                continue
            stops = []
            for stop in elem:
                if _tag(stop) != "stop":
                    continue
                offset = stop.get("offset", "0")
                offset = _f(offset.rstrip("%")) / (100 if offset.endswith("%") else 1)
                stops.append((max(0.0, min(1.0, offset)), _hex(stop.get("stop-color", "#000000"))))
            if not stops:
                continue
            grads[elem.get("id", "")] = (
                _f(elem.get("x1")), _f(elem.get("y1")),
                _f(elem.get("x2")), _f(elem.get("y2")),
                sorted(stops),
            )
        return grads

    @staticmethod
    def _grad_at(stops: list, t: float) -> str:
        t = max(0.0, min(1.0, t))
        if t <= stops[0][0]:
            return stops[0][1]
        if t >= stops[-1][0]:
            return stops[-1][1]
        for (o0, c0), (o1, c1) in zip(stops, stops[1:]):
            if o0 <= t <= o1:
                span = o1 - o0
                k = 0.0 if span <= 0 else (t - o0) / span
                return _mix(c0, c1, k)
        return stops[-1][1]

    @staticmethod
    def _collect_patterns(root) -> dict[str, tuple]:
        """``<pattern>``（render.py 的网纹填充）→ id: (步距, 底色, 线色, 方向族)。

        Canvas 不能平铺图案，这里只登记参数，实际由 ``_hatch`` 用多边形扫描线
        裁剪绘制。方向族直接读 render.py 写入的 ``data-hatch``（h/v/fd/bd/
        cross/diagcross），省得去反解 pattern 内部的 path。
        """
        pats = {}
        for elem in root.iter():
            if _tag(elem) != "pattern":
                continue
            kind = elem.get("data-hatch")
            if not kind:
                continue
            bg, line = "#ffffff", "#000000"
            for ch in elem:
                t = _tag(ch)
                if t == "rect":
                    bg = _hex(ch.get("fill", "#ffffff"))
                elif t == "path":
                    line = _hex(ch.get("stroke", "#000000"))
            pats[elem.get("id", "")] = (
                _f(elem.get("width"), 8.0) or 8.0, bg, line, kind,
            )
        return pats

    def _fill_of(self, elem) -> tuple[str, tuple | None, tuple | None]:
        """返回 (实色, 渐变描述, 网纹描述)。后两者非空时实色仅作兜底。"""
        raw = (elem.get("fill") or "").strip()
        if _is_none(raw):
            return "none", None, None
        if raw.startswith("url(#"):
            gid = raw[5:].rstrip(")")
            pat = self._patterns.get(gid)
            if pat is not None:
                return pat[1], None, pat
            grad = self._grads.get(gid)
            if grad:
                return self._grad_at(grad[4], 0.5), grad, None
            return "none", None, None
        return _hex(raw), None, None

    def _font_for(self, family: str, size_px: float) -> tuple:
        candidates = [f.strip().strip("'\"") for f in (family or "").split(",")]
        chosen = None
        for name in candidates:
            if name in self._families:
                chosen = name
                break
        if chosen is None:
            for fallback in ("SimSun", "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"):
                if fallback in self._families:
                    chosen = fallback
                    break
        return (chosen or "TkDefaultFont", -max(6, int(round(size_px))))

    # ---------------- 绘制 ----------------
    def _draw(self, elem) -> None:
        name = _tag(elem)
        if name in ("defs", "title", "desc", "metadata", "style"):
            return
        if name == "g":
            for child in list(elem):
                self._draw(child)
            return

        handler = getattr(self, f"_draw_{name}", None)
        if handler is None:
            return
        try:
            handler(elem)
        except (ValueError, TypeError):
            return

    def _stroke_kwargs(self, elem) -> dict:
        stroke = elem.get("stroke")
        if _is_none(stroke):
            return {"outline": "", "width": 0}
        width = max(1.0, self._l(elem.get("stroke-width", 1)))
        kwargs = {"outline": _hex(stroke), "width": width}
        dash = elem.get("stroke-dasharray")
        if dash and dash not in ("none", ""):
            parts = [_f(p) * self._scale for p in re.split(r"[\s,]+", dash.strip()) if p]
            if parts and all(p > 0 for p in parts):
                kwargs["dash"] = tuple(max(1, int(round(p))) for p in parts)
        return kwargs

    def _stroke_grad_of(self, elem) -> tuple | None:
        """描边为 ``url(#grad)`` 时返回渐变定义（管线金属光泽），否则 None。

        render.py 只对 ``Pipe`` 用渐变描边：管线画成粗描边，用「暗边→亮心→暗边」
        的横向渐变做出圆柱金属管的高光（见 VF 真实截图）。
        """
        raw = (elem.get("stroke") or "").strip()
        if raw.startswith("url(#"):
            return self._grads.get(raw[5:].rstrip(")"))
        return None

    def _paint_stroke(self, device, elem, *, closed: bool = False, dash=None) -> None:
        """把一条描边画到 Canvas；渐变描边（管线）用同心分层近似金属管高光。

        Canvas 不能沿描边方向铺渐变，于是由外到内逐层收窄并取渐变色——外层取
        边缘色、最内层取中心色，叠出「暗边→亮心」的圆柱感（对照 VF 截图里
        带白色高光的浅灰金属管，单色会画成扁平色条）。
        """
        grad = self._stroke_grad_of(elem)
        stroke = self._stroke_kwargs(elem)
        width = stroke.get("width") or 0
        if width <= 0:
            return
        pts = device + [device[0]] if closed else device
        if grad is None:
            if not stroke.get("outline"):
                return
            kwargs = {"fill": stroke["outline"], "width": width}
            if dash:
                kwargs["dash"] = dash
            self.canvas.create_line(pts, **kwargs)
            return
        stops = grad[4]
        layers = 5
        for i in range(layers):
            t = 0.5 * i / (layers - 1)
            w = max(1.0, width * (1 - i / layers))
            self.canvas.create_line(pts, fill=self._grad_at(stops, t), width=w,
                                    capstyle="round", joinstyle="round")

    def _draw_rect(self, elem) -> None:
        x, y = _f(elem.get("x")), _f(elem.get("y"))
        w, h = _f(elem.get("width")), _f(elem.get("height"))
        if w <= 0 or h <= 0:
            return
        color, grad, pat = self._fill_of(elem)
        stroke = self._stroke_kwargs(elem)
        if pat is not None:
            self._hatch([(self._x(x), self._y(y)), (self._x(x + w), self._y(y)),
                         (self._x(x + w), self._y(y + h)), (self._x(x), self._y(y + h))],
                        pat, stroke)
            if stroke.get("outline"):
                self.canvas.create_rectangle(self._x(x), self._y(y), self._x(x + w), self._y(y + h),
                                             fill="", **{k: v for k, v in stroke.items() if k != "dash"})
            return
        if grad is not None:
            self._draw_rect_gradient(x, y, w, h, grad)
            if stroke.get("outline"):
                self.canvas.create_rectangle(self._x(x), self._y(y), self._x(x + w), self._y(y + h),
                                             fill="", **stroke)
            return
        self.canvas.create_rectangle(self._x(x), self._y(y), self._x(x + w), self._y(y + h),
                                     fill="" if color == "none" else color, **stroke)

    def _draw_rect_gradient(self, x, y, w, h, grad) -> None:
        gx1, gy1, gx2, gy2, stops = grad
        horizontal = abs(gx2 - gx1) >= abs(gy2 - gy1)
        # 渐变轴之外的部分按 SVG 的 pad 规则补端色
        if horizontal:
            span = gx2 - gx1
            if abs(span) < 1e-6:
                self.canvas.create_rectangle(self._x(x), self._y(y), self._x(x + w), self._y(y + h),
                                             fill=self._grad_at(stops, 0.5), outline="")
                return
            for i in range(_GRAD_BANDS):
                t0, t1 = i / _GRAD_BANDS, (i + 1) / _GRAD_BANDS
                bx0 = gx1 + span * t0
                bx1 = gx1 + span * t1
                left, right = max(bx0, x), min(bx1, x + w)
                if right <= left:
                    continue
                self.canvas.create_rectangle(self._x(left), self._y(y), self._x(right),
                                             self._y(y + h),
                                             fill=self._grad_at(stops, (t0 + t1) / 2), outline="")
            if x < min(gx1, gx2):
                edge = stops[0][1] if gx1 < gx2 else stops[-1][1]
                self.canvas.create_rectangle(self._x(x), self._y(y), self._x(min(gx1, gx2)),
                                             self._y(y + h), fill=edge, outline="")
            if x + w > max(gx1, gx2):
                edge = stops[-1][1] if gx1 < gx2 else stops[0][1]
                self.canvas.create_rectangle(self._x(max(gx1, gx2)), self._y(y),
                                             self._x(x + w), self._y(y + h), fill=edge, outline="")
        else:
            span = gy2 - gy1
            if abs(span) < 1e-6:
                self.canvas.create_rectangle(self._x(x), self._y(y), self._x(x + w), self._y(y + h),
                                             fill=self._grad_at(stops, 0.5), outline="")
                return
            for i in range(_GRAD_BANDS):
                t0, t1 = i / _GRAD_BANDS, (i + 1) / _GRAD_BANDS
                by0 = gy1 + span * t0
                by1 = gy1 + span * t1
                top, bottom = max(by0, y), min(by1, y + h)
                if bottom <= top:
                    continue
                self.canvas.create_rectangle(self._x(x), self._y(top), self._x(x + w),
                                             self._y(bottom),
                                             fill=self._grad_at(stops, (t0 + t1) / 2), outline="")

    def _draw_ellipse(self, elem) -> None:
        cx, cy = _f(elem.get("cx")), _f(elem.get("cy"))
        rx, ry = _f(elem.get("rx")), _f(elem.get("ry"))
        if rx <= 0 or ry <= 0:
            return
        color, _grad, pat = self._fill_of(elem)
        stroke = self._stroke_kwargs(elem)
        if pat is not None:
            self._hatch(self._ellipse_poly(cx, cy, rx, ry), pat, stroke)
            return
        self.canvas.create_oval(self._x(cx - rx), self._y(cy - ry), self._x(cx + rx), self._y(cy + ry),
                                fill="" if color == "none" else color, **stroke)

    def _ellipse_poly(self, cx, cy, rx, ry, n: int = 48) -> list[tuple[float, float]]:
        """椭圆按 n 段折线采样（设备坐标），供网纹裁剪用。"""
        return [
            (self._x(cx + rx * math.cos(2 * math.pi * i / n)),
             self._y(cy + ry * math.sin(2 * math.pi * i / n)))
            for i in range(n)
        ]

    def _draw_circle(self, elem) -> None:
        r = _f(elem.get("r"))
        elem.set("rx", str(r))
        elem.set("ry", str(r))
        self._draw_ellipse(elem)

    def _draw_line(self, elem) -> None:
        stroke = self._stroke_kwargs(elem)
        if not stroke.get("outline") and self._stroke_grad_of(elem) is None:
            return
        self._paint_stroke([(self._x(elem.get("x1")), self._y(elem.get("y1"))),
                            (self._x(elem.get("x2")), self._y(elem.get("y2")))],
                           elem, dash=stroke.get("dash"))

    def _points_of(self, elem) -> list[tuple[float, float]]:
        raw = elem.get("points") or ""
        nums = [_f(n) for n in _NUM.findall(raw)]
        return [(self._x(nums[i]), self._y(nums[i + 1])) for i in range(0, len(nums) - 1, 2)]

    def _draw_polygon(self, elem) -> None:
        pts = self._points_of(elem)
        if len(pts) < 3:
            return
        color, _grad, pat = self._fill_of(elem)
        stroke = self._stroke_kwargs(elem)
        if pat is not None:
            self._hatch(pts, pat, stroke)
            return
        if self._stroke_grad_of(elem) is not None:
            # 闭合管线：填充照常，描边走金属管分层
            self.canvas.create_polygon(pts, fill="" if color == "none" else color, outline="")
            self._paint_stroke(pts, elem, closed=True)
            return
        self.canvas.create_polygon(pts, fill="" if color == "none" else color, **stroke)

    def _draw_polyline(self, elem) -> None:
        pts = self._points_of(elem)
        if len(pts) < 2:
            return
        stroke = self._stroke_kwargs(elem)
        if not stroke.get("outline") and self._stroke_grad_of(elem) is None:
            return
        self._paint_stroke(pts, elem, dash=stroke.get("dash"))

    def _draw_path(self, elem) -> None:
        d = elem.get("d") or ""
        subpaths = _flatten_path(d)
        if not subpaths:
            return
        color, _grad, pat = self._fill_of(elem)
        stroke = self._stroke_kwargs(elem)
        has_grad = self._stroke_grad_of(elem) is not None
        for pts, closed in subpaths:
            if len(pts) < 2:
                continue
            device = [(self._x(px), self._y(py)) for px, py in pts]
            if closed and pat is not None:
                self._hatch(device, pat, stroke)
            elif closed and color != "none":
                kwargs = dict(stroke)
                self.canvas.create_polygon(device, fill=color, **kwargs)
            else:
                if not stroke.get("outline") and not has_grad:
                    continue
                self._paint_stroke(device, elem, closed=closed, dash=stroke.get("dash"))

    def _hatch(self, poly, pat, stroke) -> None:
        """网纹（SVG ``<pattern>``）填充多边形：先铺底色，再画经裁剪的网纹线。

        Canvas 既不支持图案平铺，也没有裁剪路径，所以把各方向族的网纹线当作
        无限直线，与多边形边求交、按奇偶规则取交段，逐段画线——等价于把
        pattern 裁进多边形内。render.py 的 pattern 定义在 userSpaceOnUse 且
        原点在 (0,0)，故设备空间线距 = 步距 × 缩放。
        """
        fams = {
            "h": ((0.0, 1.0),),
            "v": ((1.0, 0.0),),
            "fd": ((1.0, 1.0),),
            "bd": ((-1.0, 1.0),),
            "cross": ((0.0, 1.0), (1.0, 0.0)),
            "diagcross": ((1.0, 1.0), (-1.0, 1.0)),
        }.get(pat[3])
        if len(poly) < 3 or fams is None:
            return
        step, bg, line, _kind = pat
        base = {k: v for k, v in stroke.items() if k != "dash"}
        base["fill"], base["outline"] = bg, ""
        self.canvas.create_polygon(poly, **base)
        d = step * self._scale
        if d < 1.5 or not line:
            return
        # 方向族 → 直线族 a*X + b*Y = c0 + k*d 的常数初值
        c0 = {
            (0.0, 1.0): self._sy,              # y = k*d
            (1.0, 0.0): self._sx,              # x = k*d
            (1.0, 1.0): self._sx + self._sy,   # x + y = k*d
            (-1.0, 1.0): self._sy - self._sx,  # y - x = k*d
        }
        width = max(1.0, self._l(_HATCH_WIDTH))
        for a, b in fams:
            base = c0[(a, b)]
            values = [a * px + b * py for px, py in poly]
            for k in range(math.floor((min(values) - base) / d),
                           math.ceil((max(values) - base) / d) + 1):
                for (x0, y0), (x1, y1) in self._line_spans(poly, a, b, base + k * d):
                    self.canvas.create_line(x0, y0, x1, y1, fill=line, width=width)

    @staticmethod
    def _line_spans(poly, a, b, c) -> list:
        """直线 a*X + b*Y = c 落在多边形内的若干线段（奇偶规则）。"""
        n2 = a * a + b * b
        fx, fy = c * a / n2, c * b / n2     # 直线上的垂足
        tx, ty = -b, a                      # 直线方向
        cross = []
        n = len(poly)
        for i in range(n):
            ax, ay = poly[i]
            bx, by = poly[(i + 1) % n]
            ex, ey = bx - ax, by - ay
            den = tx * ey - ty * ex
            if abs(den) < 1e-9:             # 与该边平行
                continue
            wx, wy = fx - ax, fy - ay
            s = (tx * wy - ty * wx) / den
            if 0.0 <= s <= 1.0:
                cross.append((ex * wy - ey * wx) / den)
        cross.sort()
        return [
            ((fx + cross[i] * tx, fy + cross[i] * ty),
             (fx + cross[i + 1] * tx, fy + cross[i + 1] * ty))
            for i in range(0, len(cross) - 1, 2)
            if cross[i + 1] - cross[i] >= 0.5
        ]

    def _draw_text(self, elem) -> None:
        base_x, base_y = _f(elem.get("x")), _f(elem.get("y"))
        size = self._l(elem.get("font-size", 12))
        color = _hex(elem.get("fill", "#000000"))
        family = self._font_for(elem.get("font-family", ""), size)
        angle = 0.0
        transform = elem.get("transform") or ""
        if transform.startswith("rotate("):
            angle = -_f(transform[7:].split(",")[0].split()[0])  # Tk 逆时针为正

        tspans = [c for c in list(elem) if _tag(c) == "tspan"]
        if tspans:
            dy = 0.0
            for ts in tspans:
                dy += _f(ts.get("dy"))
                content = "".join(ts.itertext())
                if not content.strip():
                    continue
                self._text_item(_f(ts.get("x", base_x)), base_y + dy, content, family, color, angle)
        else:
            content = "".join(elem.itertext())
            if content.strip():
                self._text_item(base_x, base_y, content, family, color, angle)

    def _text_item(self, x, y, content, family, color, angle) -> None:
        kwargs = {
            "text": content,
            "fill": color,
            "font": family,
            "anchor": "sw",
        }
        if abs(angle) > 0.01:
            kwargs["angle"] = angle
        self.canvas.create_text(self._x(x), self._y(y), **kwargs)


def _mix(c0: str, c1: str, k: float) -> str:
    a = tuple(int(c0[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(c1[i:i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(f"{round(a[i] + (b[i] - a[i]) * k):02x}" for i in range(3))


def _flatten_path(d: str) -> list[tuple[list[tuple[float, float]], bool]]:
    """把 path 的 d 展开成折线：曲线按 12 段采样，够看。"""
    tokens = re.findall(r"[MmLlHhVvQqCcZzAaSsTt]|-?\d*\.?\d+(?:[eE][-+]?\d+)?", d)
    if not tokens:
        return []
    paths: list[tuple[list[tuple[float, float]], bool]] = []
    current: list[tuple[float, float]] = []
    closed = False
    cx = cy = 0.0
    start = (0.0, 0.0)
    i = 0
    cmd = "M"

    def flush():
        nonlocal current, closed
        if len(current) >= 2:
            paths.append((current, closed))
        current = []
        closed = False

    while i < len(tokens):
        token = tokens[i]
        if _CMD.fullmatch(token):
            cmd = token
            i += 1
            if cmd in "Zz":
                if current:
                    closed = True
                    flush()
                    cx, cy = start
                continue
            continue

        def take(count):
            nonlocal i
            values = [float(v) for v in tokens[i:i + count]]
            i += count
            return values

        try:
            if cmd in "Mm":
                if current:
                    flush()
                x, y = take(2)
                if cmd == "m":
                    x, y = cx + x, cy + y
                cx, cy = x, y
                start = (x, y)
                current = [(x, y)]
                cmd = "L" if cmd == "M" else "l"
            elif cmd in "Ll":
                x, y = take(2)
                if cmd == "l":
                    x, y = cx + x, cy + y
                cx, cy = x, y
                current.append((x, y))
            elif cmd in "Hh":
                (x,) = take(1)
                if cmd == "h":
                    x += cx
                cx = x
                current.append((cx, cy))
            elif cmd in "Vv":
                (y,) = take(1)
                if cmd == "v":
                    y += cy
                cy = y
                current.append((cx, cy))
            elif cmd in "Qq":
                qx, qy, x, y = take(4)
                if cmd == "q":
                    qx, qy, x, y = cx + qx, cy + qy, cx + x, cy + y
                for step in range(1, 13):
                    t = step / 12
                    mt = 1 - t
                    current.append((mt * mt * cx + 2 * mt * t * qx + t * t * x,
                                    mt * mt * cy + 2 * mt * t * qy + t * t * y))
                cx, cy = x, y
            elif cmd in "Cc":
                c1x, c1y, c2x, c2y, x, y = take(6)
                if cmd == "c":
                    c1x, c1y = cx + c1x, cy + c1y
                    c2x, c2y = cx + c2x, cy + c2y
                    x, y = cx + x, cy + y
                for step in range(1, 13):
                    t = step / 12
                    mt = 1 - t
                    current.append((
                        mt ** 3 * cx + 3 * mt * mt * t * c1x + 3 * mt * t * t * c2x + t ** 3 * x,
                        mt ** 3 * cy + 3 * mt * mt * t * c1y + 3 * mt * t * t * c2y + t ** 3 * y,
                    ))
                cx, cy = x, y
            elif cmd in "Aa":
                rx, ry, phi, large_arc, sweep, x, y = take(7)
                if cmd == "a":
                    x, y = cx + x, cy + y
                # 退化：rx/ry 为 0 或 a 退化为线段
                if rx <= 0 or ry <= 0:
                    cx, cy = x, y
                    current.append((x, y))
                else:
                    for px, py in _arc_to_polyline(cx, cy, rx, ry, phi,
                                                   large_arc, sweep, x, y):
                        current.append((px, py))
                    cx, cy = x, y
            else:
                i += 1
        except (ValueError, IndexError):
            break

    flush()
    return paths


def _arc_to_polyline(x1: float, y1: float, rx: float, ry: float, phi_deg: float,
                      large_arc: float, sweep: float, x2: float, y2: float,
                      steps: int = 24):
    """SVG ``A`` 命令 → 折线点列。endpoint-to-center 转换按 F.6.4 规范。

    ``phi_deg`` 是 x 轴旋转（度），``large_arc``/``sweep`` 是 0/1 标志。
    起点/终点重合时按规范给 rx/ry 加一个微扰，避免无解。
    半径过小、圆心无法容纳端点时按规范放大 rx/ry（这里直接放大，不丢弧）。
    """
    import math
    if abs(x2 - x1) < 1e-9 and abs(y2 - y1) < 1e-9:
        return []
    rx, ry = abs(rx), abs(ry)
    if rx < 1e-9 or ry < 1e-9:
        return [(x2, y2)]
    phi = math.radians(phi_deg)
    cosp, sinp = math.cos(phi), math.sin(phi)
    # 1. 把端点变换到 (rx, ry) 单位圆下的局部坐标（除以半径 + 旋转）
    dx, dy = (x1 - x2) / 2.0, (y1 - y2) / 2.0
    x1p = cosp * dx + sinp * dy
    y1p = -sinp * dx + cosp * dy
    x1p /= rx
    y1p /= ry
    # 2. 按规范修正半径（端距超过当前 rx/ry 椭圆容量时放大；阈值取 1）
    lam = x1p * x1p + y1p * y1p
    if lam > 1:
        sq = math.sqrt(lam)
        rx *= sq
        ry *= sq
    # 3. 局部圆心 (cx', cy')
    s = max(0.0, (1.0 / max(lam, 1e-9) - 1.0))  # 防 0；lam=1 → s=0
    sq = math.sqrt(max(0.0, s))
    sign = -1 if large_arc == sweep else 1
    cxp = sign * sq * x1p
    cyp = sign * sq * y1p
    # 4. 圆心变换回原坐标
    cx = cosp * cxp * rx - sinp * cyp * ry + (x1 + x2) / 2.0
    cy = sinp * cxp * rx + cosp * cyp * ry + (y1 + y2) / 2.0
    # 5. 起止角（参数化椭圆上的点 = rx·cosθ, ry·sinθ）
    def angle(ux, uy, vx, vy):
        dot = ux * vx + uy * vy
        norm = math.hypot(ux, uy) * math.hypot(vx, vy)
        if norm < 1e-9:
            return 0.0
        a = math.acos(max(-1.0, min(1.0, dot / norm)))
        return -a if (ux * vy - uy * vx) < 0 else a
    theta1 = angle(1, 0, (x1 - cx) / rx, (y1 - cy) / ry)
    delta = angle((x1 - cx) / rx, (y1 - cy) / ry,
                  (-(x1 - cx)) / rx, (-(y1 - cy)) / ry)
    if sweep == 0 and delta > 0:
        delta -= 2 * math.pi
    elif sweep == 1 and delta < 0:
        delta += 2 * math.pi
    # 6. 沿参数化椭圆采样（steps 段 = steps+1 个点；端点已在外层补，不重复）
    pts = []
    for i in range(1, steps + 1):
        t = theta1 + delta * (i / steps)
        ex, ey = math.cos(t) * rx, math.sin(t) * ry
        # 旋回 phi + 平移到圆心
        px = math.cos(phi) * ex - math.sin(phi) * ey + cx
        py = math.sin(phi) * ex + math.cos(phi) * ey + cy
        pts.append((px, py))
    return pts


def _on_resize(self, _event=None):
    if self._resize_job is not None:
        try:
            self.canvas.after_cancel(self._resize_job)
        except Exception:
            pass
    self._resize_job = self.canvas.after(90, self._redraw_after_resize)


def _redraw_after_resize(self):
    self._resize_job = None
    self.redraw()


SvgPreview._on_resize = _on_resize
SvgPreview._redraw_after_resize = _redraw_after_resize
