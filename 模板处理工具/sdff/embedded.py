# -*- coding: utf-8 -*-
"""内嵌位图（Image 流）的提取与替换。

SDFF 容器的 Image 流里存的是容器 ``Array``：**前 4 字节是 BMP 字节数**
（u32 LE，如 A1 的 ``36 00 01 00`` = 65590），后面紧跟标准 BMP 文件字节。

**重要边界**：Shape 流负责矢量绘制，Image 只是预览缩略图——
改这张位图只改预览外观，不改图元的实际绘制。要改画面请改 shape 的
``fillColor``/``backColor``/``edgeColor``/``foreColor``。

用法::

    # 导出内嵌位图
    python -m sdff.embedded "C:\\...\\A1.template" -o output/
    # → output/A1_Image_image.bmp

Python API::

    from sdff import load
    from sdff import embedded
    doc = load("A1.template")
    for stream, path, arr in embedded.iter_bitmaps(doc):
        bmp = embedded.bitmap_bytes(arr)          # 标准 BMP 字节
        ...
    doc.streams[stream] = embedded.set_bitmap(doc, stream, path, new_bmp)
"""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

if __package__ and __package__ != "sdff":
    from .container import Array
else:
    from sdff.container import Array

#: Array 数据里 BMP 之前的长度前缀（u32 LE）
SIZE_PREFIX = 4


def _iter_arrays(value, path: str = ""):
    """递归遍历 NumericDict/NumericList，产出 (路径, Array)。"""
    if isinstance(value, Array):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _iter_arrays(v, f"{path}/{k}" if path else str(k))
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            yield from _iter_arrays(v, f"{path}[{i}]")


def iter_bitmaps(doc):
    """遍历文档里所有内嵌位图 → (流名, Array 路径, Array)。"""
    for stream_name, value in (getattr(doc, "streams", None) or {}).items():
        for path, arr in _iter_arrays(value):
            data = arr.data
            if len(data) > SIZE_PREFIX and data[SIZE_PREFIX:SIZE_PREFIX + 2] == b"BM":
                yield stream_name, path, arr


def bitmap_bytes(arr: Array) -> bytes:
    """Array → 标准 BMP 字节（去掉 4 字节长度前缀）。"""
    return arr.data[SIZE_PREFIX:]


def bmp_size(bmp: bytes) -> int:
    """BMP 头里的声明文件大小（校验用）。"""
    return struct.unpack_from("<I", bmp, 2)[0] if len(bmp) >= 6 else -1


def set_bitmap(doc, stream_name: str, path: str, new_bmp: bytes) -> Array:
    """把 ``stream_name`` 流里 ``path`` 处的位图替换为 ``new_bmp``（标准 BMP 字节），
    自动写入正确的长度前缀。返回新 Array（已就地赋回 doc.streams）。

    路径仅支持点分键（如 ``image``、``a/b``）；含 ``[i]`` 的数组下标暂不支持。
    """
    stream = doc.streams[stream_name]
    keys = path.split("/") if path else []
    node = stream
    for k in keys[:-1]:
        node = node[k]
    old = node[keys[-1]]
    new = Array(old.flag, struct.pack("<I", len(new_bmp)) + new_bmp)
    node[keys[-1]] = new
    return new


def bmp_geometry(bmp: bytes) -> tuple[int, int, int, int, int, int]:
    """解析 BMP 关键几何参数 → (数据偏移, 宽, 高, 位深, 行字节数, 每像素字节)。"""
    off = struct.unpack_from("<I", bmp, 10)[0]
    w = struct.unpack_from("<i", bmp, 18)[0]
    h = abs(struct.unpack_from("<i", bmp, 22)[0])
    bpp = struct.unpack_from("<H", bmp, 28)[0]
    row_bytes = ((w * bpp + 31) // 32) * 4
    return off, w, h, bpp, row_bytes, bpp // 8


def _luma(r: int, g: int, b: int) -> float:
    """BT.601 亮度（0~255）。"""
    return 0.299 * r + 0.587 * g + 0.114 * b


def recolor_bitmap(bmp: bytes, color_map: dict[tuple[int, int, int], tuple[int, int, int]],
                   *, tolerance: int = 0) -> tuple[bytes, int]:
    """按 RGB 精确/近似匹配替换 BMP 像素颜色。

    ``color_map``: ``{(r,g,b) 原色: (r,g,b) 新色}``。
    ``tolerance``: 允许的通道最大偏差（0 = 精确匹配）。
    返回 ``(新 BMP 字节, 改动像素数)``；BMP 尺寸/格式完全不变。
    """
    if bmp[:2] != b"BM":
        return bmp, 0
    off, w, h, bpp, row_bytes, px_bytes = bmp_geometry(bmp)
    if px_bytes < 3:
        return bmp, 0
    buf = bytearray(bmp)
    changed = 0
    for y in range(h):
        for x in range(w):
            base = off + y * row_bytes + x * px_bytes
            if base + 3 > len(buf):
                continue
            b, g, r = buf[base], buf[base + 1], buf[base + 2]
            for (or_, og, ob), (nr, ng, nb) in color_map.items():
                if (abs(r - or_) <= tolerance
                        and abs(g - og) <= tolerance
                        and abs(b - ob) <= tolerance):
                    buf[base], buf[base + 1], buf[base + 2] = nb, ng, nr
                    changed += 1
                    break
    return bytes(buf), changed


def flatten_bitmap(bmp: bytes, *, threshold: float = 200.0,
                   target: tuple[int, int, int] = (255, 255, 255)) -> tuple[bytes, int]:
    """把亮度 ≥ ``threshold`` 的像素统一刷成 ``target`` 色（用于消除 3D 渐变）。

    VF 生成的缩略图里，面图元的立体渐变会展开成几十种中间灰色，
    而模板本身只定义少数几种颜色。若只按精确色替换，渐变残留会很明显；
    按亮度阈值批量刷白，视觉效果最接近「去3D化」。

    返回 ``(新 BMP 字节, 改动像素数)``。
    """
    if bmp[:2] != b"BM":
        return bmp, 0
    off, w, h, bpp, row_bytes, px_bytes = bmp_geometry(bmp)
    if px_bytes < 3:
        return bmp, 0
    buf = bytearray(bmp)
    tr, tg, tb = target
    changed = 0
    for y in range(h):
        for x in range(w):
            base = off + y * row_bytes + x * px_bytes
            if base + 3 > len(buf):
                continue
            b, g, r = buf[base], buf[base + 1], buf[base + 2]
            if _luma(r, g, b) >= threshold:
                buf[base], buf[base + 1], buf[base + 2] = tb, tg, tr
                changed += 1
    return bytes(buf), changed


def recolor_3d_to_flat(bmp: bytes, fore: tuple[int, int, int] | None = None,
                       back: tuple[int, int, int] | None = None,
                       *, threshold: float = 200.0) -> tuple[bytes, int]:
    """把缩略图里的 3D 渐变「拍平」——针对去3D化场景。

    VF 面板图元的渐变规则是 ``fore(边缘) → back(中心) → fore(边缘)``，
    缩略图里因此出现大量介于 fore/back 之间的中间灰度。

    本函数把亮度 ≥ ``threshold`` 的像素统一刷白，让塔体/容器看起来是平面白底
    （保留低亮度描边）。``fore``/``back`` 参数保留以便将来做更精细的区间映射。
    """
    return flatten_bitmap(bmp, threshold=threshold)


#: 无头浏览器候选路径（按优先级）。用于把 SVG 渲染成缩略图。
_BROWSER_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def find_headless_browser() -> str | None:
    """找一个可用的无头浏览器（Chrome / Edge），用于 SVG→PNG 渲染。"""
    import os
    for p in _BROWSER_CANDIDATES:
        if os.path.isfile(p):
            return p
    return None


def render_svg_to_bmp(svg: str, size: int = 128, *, supersample: int = 4,
                      browser: str | None = None) -> bytes | None:
    """把 SVG 渲染成 ``size×size`` 的 32bpp BMP（VF 缩略图格式）。

    用无头浏览器渲染（Chrome/Edge），先按 ``supersample`` 倍放大绘制再缩小，
    让 1px 描边不会因抗锯齿而糊掉。白底合成（与 VF 缩略图一致）。

    依赖 Pillow 与 Chrome/Edge；任一缺失返回 None（调用方自行降级）。
    """
    import subprocess
    import tempfile
    from io import BytesIO

    try:
        from PIL import Image
    except ImportError:
        return None

    exe = browser or find_headless_browser()
    if not exe:
        return None

    px = max(size, size * max(1, supersample))
    try:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            svg_path = td_path / "t.svg"
            png_path = td_path / "t.png"
            svg_path.write_text(svg, encoding="utf-8")
            subprocess.run(
                [exe, "--headless", "--disable-gpu", "--no-sandbox",
                 "--hide-scrollbars",
                 f"--screenshot={png_path}",
                 f"--window-size={px},{px}",
                 "--default-background-color=00000000",
                 str(svg_path.resolve().as_uri())],
                capture_output=True, timeout=90, check=False)
            if not png_path.exists():
                return None
            im = Image.open(BytesIO(png_path.read_bytes()))
    except Exception:
        return None

    # 白底合成（缩略图原为不透明白底）
    bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
    if im.mode == "RGBA":
        bg.paste(im, (0, 0), im)
    else:
        bg.paste(im.convert("RGB"), (0, 0))

    if bg.size != (size, size):
        bg = bg.resize((size, size), Image.LANCZOS)

    buf = BytesIO()
    bg.convert("RGB").save(buf, "BMP")
    return buf.getvalue()


def build_thumbnail_bmp(doc, size: int = 128, *, pad_ratio: float = 0.06,
                        supersample: int = 4,
                        visible_fill: str = "#ebebeb",
                        stroke_px: float = 1.0) -> bytes | None:
    """按 ``doc`` 当前状态渲染出一张 ``size×size`` 缩略图 BMP。

    关键处理（均已实测验证）：
      1. ``to_svg(doc, show_embedded=False)`` —— 不画内嵌位图面板（否则多出占位框）
      2. 去掉页面灰底矩形 —— 原缩略图无底色
      3. **白色填充改成极浅灰 ``visible_fill``** —— 去3D化后 back/fore 都是
         #ffffff，纯白在白底上看不见，缩略图会显得「空」
      4. 按图元包围盒等比缩放、居中、留 ``pad_ratio`` 边距
      5. **描边按缩放比加粗** —— 世界坐标 1 单位缩到 128px 后不足 1 设备像素，
         会被抗锯齿稀释到几乎看不见
      6. 无头浏览器 ``supersample`` 倍超采样渲染 → 白底合成 → 缩到 size → BMP

    返回 BMP 字节；缺少 Pillow/浏览器时返回 None。
    """
    import re

    if __package__ and __package__ != "sdff":
        from .render import to_svg
        from .shapes import bbox, iter_shapes
    else:
        from sdff.render import to_svg
        from sdff.shapes import bbox, iter_shapes

    svg = to_svg(doc, show_embedded=False)
    # 1) 移除页面灰底（只看图元内容）
    svg = re.sub(r'<rect[^>]*fill="#e0e0e0"[^>]*/>', "", svg, count=1)

    # 2) 让「白到白」的渐变可见
    #    去3D化后 back/fore 同色（都是 #ffffff），渐变两端同白 → 渲染为纯白，
    #    在白底缩略图上等于消失。把这类渐变的所有 stop 换成 visible_fill。
    if visible_fill.lower() != "#ffffff":
        def _recolor_white_gradient(m: re.Match) -> str:
            body = m.group(0)
            stops = re.findall(r'stop-color="([^"]+)"', body)
            if stops and all(s.lower() in ("#ffffff", "#fff", "white") for s in stops):
                return re.sub(r'stop-color="[^"]+"',
                              f'stop-color="{visible_fill}"', body)
            return body

        svg = re.sub(r"<linearGradient[^>]*>.*?</linearGradient>",
                     _recolor_white_gradient, svg, flags=re.S)
        # 纯白实色填充同样换成可见色
        svg = svg.replace('fill="#ffffff"', f'fill="{visible_fill}"')

    boxes = [bbox(s) for s in iter_shapes(doc.shapes)]
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[2] for b in boxes)
    y1 = max(b[3] for b in boxes)
    cw, ch = max(1.0, float(x1 - x0)), max(1.0, float(y1 - y0))

    side = max(cw, ch) * (1 + pad_ratio * 2)
    vx = x0 + cw / 2 - side / 2
    vy = y0 + ch / 2 - side / 2

    # 3) 描边加粗：让 1 世界单位 ≈ stroke_px 设备像素（超采样尺度下）
    ss = max(1, supersample)
    px = max(size, size * ss)
    scale = px / side if side > 0 else 1.0
    if scale > 0:
        factor = max(1.0, stroke_px * ss / scale)
        if factor > 1.0:
            svg = re.sub(r'stroke-width="([\d.]+)"',
                         lambda m: f'stroke-width="{float(m.group(1)) * factor:.2f}"',
                         svg)

    svg = re.sub(
        r"<svg[^>]*>",
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="{vx:.4f} {vy:.4f} {side:.4f} {side:.4f}" '
        f'width="{px}" height="{px}">',
        svg, count=1)

    return render_svg_to_bmp(svg, size=size, supersample=supersample)


def png_data_uri(bmp: bytes) -> str | None:
    """BMP 字节 → PNG data URI（供 SVG ``<image href>`` 内嵌）。

    浏览器对 SVG 里的 BMP data URI 支持不稳，统一转 PNG。
    依赖 Pillow；未安装时返回 None（调用方自行跳过）。
    """
    try:
        import base64
        import io

        from PIL import Image
    except ImportError:
        return None
    im = Image.open(io.BytesIO(bmp))
    if im.mode not in ("RGB", "RGBA", "L", "P"):
        im = im.convert("RGB")
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def remove_bitmaps(doc) -> int:
    """删除文档里所有内嵌位图（整个 Image 流），就地修改 ``doc.streams``。

    返回删除的流数（0 或 1）。删除后：
    - 文件不再含 Image 流（体积减少 ~65KB/128×128 位图）；
    - Shape 流（矢量图元）完全不动；
    - 保存时流数从 3 变 2，``_build_doc_bytes`` 会按原目录顺序重排并重算 offset。

    注意：Image 是模板预览缩略图，删除后 DCS 打开该模板一般无碍
    （.pic 页面本身就没有 Image 流），但建议先用副本验证再替换原文件。
    """
    streams = getattr(doc, "streams", None)
    if not isinstance(streams, dict):
        return 0
    removed = 0
    for name in list(streams.keys()):
        if name == "Image":
            del streams[name]
            removed += 1
    return removed


def main() -> None:
    ap = argparse.ArgumentParser(description="导出/删除 SDFF 内嵌位图（Image 流）")
    ap.add_argument("path", help=".template / .pic 文件")
    ap.add_argument("-o", "--out", default="output", help="输出目录（默认 output）")
    ap.add_argument("--remove", action="store_true",
                    help="删除内嵌位图后另存（默认输出 <名>_noimg.template，不覆盖原文件）")
    args = ap.parse_args()

    if __package__ and __package__ != "sdff":
        from . import load as _load
        from .container import write
        from .ole2_parser import load_ole2_template
    else:
        from sdff import load as _load
        from sdff.container import write
        from sdff.ole2_parser import load_ole2_template

    p = Path(args.path)
    head = p.read_bytes()[:4]
    if head != b"SDFF":
        print(f"跳过（仅支持 SDFF 格式）: {p.name}")
        return
    doc = _load(str(p))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    if args.remove:
        before = [(s, p_, a) for s, p_, a in iter_bitmaps(doc)]
        removed = remove_bitmaps(doc)
        if not removed:
            print(f"{p.name}: 没有内嵌位图，无需删除")
            return
        target = out / f"{p.stem}_noimg.template"
        write(doc, str(target))
        # 回读校验：无 Image 流
        back = _load(str(target))
        ok = not list(iter_bitmaps(back))
        sizes = "+".join(str(len(bitmap_bytes(a))) for _, _, a in before)
        print(f"{target}")
        print(f"  原 {p.stat().st_size} B → 现 {target.stat().st_size} B"
              f"（删除 {removed} 个位图流，共 {sizes} B）")
        print(f"  回读校验: 无内嵌位图={ok}")
        return

    found = 0
    for stream, path, arr in iter_bitmaps(doc):
        bmp = bitmap_bytes(arr)
        target = out / f"{p.stem}_{stream}_{path.replace('/', '_') or 'root'}.bmp"
        target.write_bytes(bmp)
        print(f"{target}  ({len(bmp)} B, 声明大小 {bmp_size(bmp)} B)")
        found += 1
    print(f"共导出 {found} 个内嵌位图 → {out}")


if __name__ == "__main__":
    main()
