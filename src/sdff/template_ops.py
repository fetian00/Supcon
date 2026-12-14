"""模板统一处理的可复用操作：解析、预览、颜色字段修改与安全另存。"""
from __future__ import annotations

import struct
from pathlib import Path

from . import embedded
from .container import Array, load as load_sdff, write
from .ole2_parser import OLE2_MAGIC, load_ole2_template
from .render import colorref, to_svg
from .shapes import iter_shapes

#: 工具只处理这四个颜色字段（其余字段如 fillColor/gradientEdgeColor 经 VF 实测无效果，不再暴露）
COLOR_FIELD_INFO: dict[str, str] = {
    "backColor": "面填充主色（Rect/Ellipse/Chord 正面）+ Pipe 管线主色 + 箭头",
    "edgeColor": "描边色（轮廓线）",
    "foreColor": "前景色；渐变边缘色、Pipe 兜底描边",
    "fontColor": "文字颜色（Text / DataLink 标签）",
}
#: 非颜色但影响可见性的字段（只读展示）
STYLE_FIELD_INFO: dict[str, str] = {
    "transparentStyle": "-1 = 完全透明；其余值按填充色绘制",
    "fillPercent": "填充比例（0~100，Bar 类图元）",
}

DEFAULT_COLORS = {
    "backColor": "#ffffff",
    "edgeColor": "#000000",
    "foreColor": "#808080",
    "fontColor": "#000000",
}
COLOR_FIELDS = tuple(DEFAULT_COLORS)


def flatten_3d(colors: dict[str, str]) -> dict[str, str]:
    """「去3D化」——把 backColor 与 foreColor 都设为白色，消除立体渐变。

    VF 实测：无 lstFill 时面图元按 ``foreColor → backColor → foreColor`` 渲染水平渐变。
    两者都设为白色后渐变退化为纯白平面，只剩 ``edgeColor`` 描边，即「去3D化」。
    """
    merged = dict(colors)
    merged["backColor"] = "#ffffff"
    merged["foreColor"] = "#ffffff"
    return merged


def load_template(path: str | Path):
    """按魔数解析 SDFF 或 OLE2 模板。"""
    p = Path(path)
    magic = p.read_bytes()[:8]
    if magic[:4] == b"SDFF":
        return load_sdff(str(p)), "SDFF"
    if magic == OLE2_MAGIC:
        return load_ole2_template(p), "OLE2"
    raise ValueError(f"不支持的模板格式：{p}")


def _ole2_preview_doc(doc):
    """将 OLE2 解析出的 BMP 包装为渲染器可消费的 Image 流（仅内存预览）。"""
    bitmap = getattr(doc, "bitmap", b"")
    if bitmap[:2] != b"BM":
        return doc
    # Image 流的 SDFF 表示为 u32 长度前缀 + BMP 数据；这里仅用于 SVG 预览。
    doc.streams = {"Image": {"image": Array(0, struct.pack("<I", len(bitmap)) + bitmap)}}
    return doc


def render_template(doc, fmt: str, embedded_scale: str = "fit",
                    show_embedded: bool = True) -> str:
    """输出 SVG。OLE2 位图仅临时适配用于预览。

    ``show_embedded`` 控制是否绘制内嵌光栅（工具界面默认关掉，只看矢量）；
    ``embedded_scale`` 透传：``"fit"`` 自适应缩放、``"original"`` 原始像素。
    """
    if fmt == "OLE2":
        doc = _ole2_preview_doc(doc)
    return to_svg(doc, show_embedded=show_embedded, embedded_scale=embedded_scale)


def template_summary(doc, fmt: str) -> dict:
    """解析摘要：格式、图元数、流和内嵌位图信息。"""
    shapes = list(iter_shapes(doc.shapes))
    bitmaps = []
    if fmt == "SDFF":
        for stream, path, arr in embedded.iter_bitmaps(doc):
            bmp = embedded.bitmap_bytes(arr)
            w = struct.unpack_from("<i", bmp, 18)[0] if len(bmp) >= 26 else 0
            h = abs(struct.unpack_from("<i", bmp, 22)[0]) if len(bmp) >= 26 else 0
            bitmaps.append({"stream": stream, "path": path, "bytes": len(bmp), "width": w, "height": h})
    else:
        bmp = getattr(doc, "bitmap", b"")
        if bmp[:2] == b"BM":
            w = struct.unpack_from("<i", bmp, 18)[0] if len(bmp) >= 26 else 0
            h = abs(struct.unpack_from("<i", bmp, 22)[0]) if len(bmp) >= 26 else 0
            bitmaps.append({"stream": "Bitmap", "path": "", "bytes": len(bmp), "width": w, "height": h})
    return {
        "format": fmt,
        "shape_count": len(shapes),
        "streams": list(getattr(doc, "streams", {}).keys()) if fmt == "SDFF" else ["Shape", "Bitmap", "Contents"],
        "bitmaps": bitmaps,
    }


def color_field_stats(doc) -> dict[str, dict]:
    """统计每个颜色/样式字段：出现次数、取值分布（按颜色值归并）。

    返回 ``{field: {"count": n, "values": [(hex|str, 次数), ...]}}``，
    按出现次数降序。用于调试面板展示「改哪个字段会影响哪些图元」。
    """
    stats: dict[str, dict] = {}
    for field in list(COLOR_FIELD_INFO) + list(STYLE_FIELD_INFO):
        counts: dict[str, int] = {}
        total = 0
        for shape in iter_shapes(doc.shapes):
            if field not in shape:
                continue
            total += 1
            value = shape[field]
            if field in COLOR_FIELD_INFO and isinstance(value, int):
                key = colorref(value) or f"0x{value:08x}"
            else:
                key = str(value)
            counts[key] = counts.get(key, 0) + 1
        if total:
            stats[field] = {
                "count": total,
                "values": sorted(counts.items(), key=lambda kv: -kv[1]),
            }
    return stats


def _colorref(hex_color: str) -> int:
    """#RRGGBB 转 Windows COLORREF (0x00BBGGRR)。"""
    value = hex_color.strip()
    if len(value) != 7 or value[0] != "#":
        raise ValueError(f"颜色格式须为 #RRGGBB：{hex_color}")
    try:
        r, g, b = (int(value[i:i + 2], 16) for i in (1, 3, 5))
    except ValueError as exc:
        raise ValueError(f"颜色格式须为 #RRGGBB：{hex_color}") from exc
    return (b << 16) | (g << 8) | r


def apply_color_fields(doc, colors: dict[str, str]) -> dict[str, int]:
    """按字段批量改色；只改文件中已存在的字段，不新增缺失字段。

    ``colors`` = ``{字段名: "#RRGGBB"}``，字段须属于 ``COLOR_FIELD_INFO``。
    返回 ``{字段名: 改动图元数}``。
    """
    unknown = set(colors) - set(COLOR_FIELD_INFO)
    if unknown:
        raise ValueError(f"不支持的颜色字段：{', '.join(sorted(unknown))}")
    converted = {field: _colorref(value) for field, value in colors.items()}
    counts = {field: 0 for field in converted}
    for shape in iter_shapes(doc.shapes):
        for field, value in converted.items():
            if field in shape:
                shape[field] = value
                counts[field] += 1
    return counts


#: 渐变相关字段。``lstFill`` 是色阶本体，``FillType``/``FillDirect`` 是它的控制字段。
GRADIENT_FIELDS = ("lstFill", "FillType", "FillDirect")


def remove_gradient_fields(doc, *, include_control: bool = True) -> dict[str, int]:
    """删除渐变字段，就地修改 ``doc``。返回 ``{字段: 删除数}``。

    ``include_control=True``（默认）时连同 ``FillType``/``FillDirect`` 一起删除——
    它们只在 ``lstFill`` 存在时有意义，留着会误导后续编辑。
    删除后渲染自动回退为单色（``backColor``）。
    """
    fields = GRADIENT_FIELDS if include_control else ("lstFill",)
    counts = {field: 0 for field in fields}
    for shape in iter_shapes(doc.shapes):
        for field in fields:
            if field in shape:
                del shape[field]
                counts[field] += 1
    return counts


# 兼容旧调用名
apply_colors = apply_color_fields


def _unique_output_path(output_dir: Path, source: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    candidate = output_dir / f"{source.stem}_processed{source.suffix}"
    index = 2
    while candidate.exists():
        candidate = output_dir / f"{source.stem}_processed_{index}{source.suffix}"
        index += 1
    return candidate


def _load_bmp_from_image(path: Path) -> bytes:
    """任意图片 → 标准 BMP 字节（统一转 32bpp BMP，供 Image 流写入）。"""
    from io import BytesIO

    from PIL import Image

    im = Image.open(path)
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGB")
    buf = BytesIO()
    im.save(buf, "BMP")
    return buf.getvalue()


def process_template(
    source: str | Path,
    output_dir: str | Path,
    colors: dict[str, str] | None = None,
    *,
    raster_action: str = "keep",
    raster_image: str | Path | None = None,
    thumb_flatten_threshold: float = 200.0,
    thumb_supersample: int = 4,
) -> tuple[Path, dict[str, int], int]:
    """修改 SDFF 模板并另存新副本；拒绝无法安全写回的 OLE2。

    ``raster_action``：
    - ``"keep"``（默认）原样保留内嵌光栅；
    - ``"render"`` **按修改后的模板重新渲染缩略图并写回**——效果与改后的画面
      完全一致（推荐）。需要 Pillow + Chrome/Edge；不可用时自动降级为 ``"recolor"``；
    - ``"recolor"`` 保持原缩略图的几何，仅把 3D 渐变按亮度拍平（像素级近似）；
    - ``"remove"`` 删除 Image 流（**注意：实测 VF 不会重建，预览会空白**）；
    - ``"replace"`` 用 ``raster_image`` 指定的图片替换（自动转 BMP）。

    ``thumb_flatten_threshold``：``recolor`` 模式的亮度阈值（0~255），默认 200。
    ``thumb_supersample``：``render`` 模式的超采样倍率，默认 4（越大描边越实）。

    返回 ``(输出路径, {字段: 改动数}, 更新的光栅数)``。
    """
    source = Path(source)
    doc, fmt = load_template(source)
    if fmt != "SDFF":
        raise ValueError("OLE2 模板目前只支持解析和预览；安全修改/删除需要 OLE2 写回器，未对原文件做改动。")
    if raster_action not in ("keep", "render", "recolor", "remove", "replace"):
        raise ValueError(f"未知的光栅操作：{raster_action}")

    counts = apply_color_fields(doc, colors or DEFAULT_COLORS)
    had_raster = bool(list(embedded.iter_bitmaps(doc)))
    removed = 0

    if raster_action == "remove":
        removed = embedded.remove_bitmaps(doc)
    elif raster_action == "render":
        # 按改后的模板重新渲染缩略图（效果与画面一致）
        new_bmp = embedded.build_thumbnail_bmp(doc, size=128,
                                               supersample=thumb_supersample)
        if new_bmp is None:
            # 无 Pillow/浏览器 → 降级为像素拍平
            for stream, path, arr in list(embedded.iter_bitmaps(doc)):
                old_bmp = embedded.bitmap_bytes(arr)
                flat, _n = embedded.recolor_3d_to_flat(
                    old_bmp, threshold=thumb_flatten_threshold)
                embedded.set_bitmap(doc, stream, path, flat)
                removed += 1
                break
        else:
            for stream, path, _arr in list(embedded.iter_bitmaps(doc)):
                embedded.set_bitmap(doc, stream, path, new_bmp)
                removed += 1
                break
    elif raster_action == "recolor":
        # 保持 Image 流，只把缩略图里的渐变拍平
        for stream, path, arr in list(embedded.iter_bitmaps(doc)):
            old_bmp = embedded.bitmap_bytes(arr)
            new_bmp, _n = embedded.recolor_3d_to_flat(
                old_bmp, threshold=thumb_flatten_threshold)
            embedded.set_bitmap(doc, stream, path, new_bmp)
            removed += 1
            break
    elif raster_action == "replace":
        if raster_image is None:
            raise ValueError("替换光栅需要提供图片路径")
        new_bmp = _load_bmp_from_image(Path(raster_image))
        for stream, path, _arr in list(embedded.iter_bitmaps(doc)):
            embedded.set_bitmap(doc, stream, path, new_bmp)
            break

    target = _unique_output_path(Path(output_dir), source)
    write(doc, str(target))

    # 写后校验：可重新解析、图元数一致、光栅状态符合所选操作。
    check = load_sdff(str(target))
    if len(list(iter_shapes(check.shapes))) != len(list(iter_shapes(doc.shapes))):
        target.unlink(missing_ok=True)
        raise RuntimeError("写后校验失败：图元数量不一致，输出副本已清理。")
    has_raster = bool(list(embedded.iter_bitmaps(check)))
    if raster_action == "remove":
        raster_ok = not has_raster
    elif raster_action in ("replace", "recolor", "render"):
        raster_ok = has_raster          # 必须仍保留 Image 流
    else:
        raster_ok = has_raster == had_raster
    if not raster_ok:
        target.unlink(missing_ok=True)
        raise RuntimeError("写后校验失败：内嵌光栅状态与操作不符，输出副本已清理。")
    return target, counts, removed
