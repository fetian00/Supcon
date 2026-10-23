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
