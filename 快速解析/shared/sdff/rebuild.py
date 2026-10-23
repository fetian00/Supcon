"""_out.json 无损重建：JSON → shape dict → SVG。

职责一对：
- ``dump_value()`` / ``restore_value()``：可逆序列化器。``Array``（裸字节块）
  与 ``bytes`` 转 hex 字典，还原时按 flag 重建——``_out.json`` 因此成为
  ``.pic`` 的无损中间格式，文件里解出来的信息全部在 JSON 里。
- ``svg_from_page()``：从 ``_out.json`` 的页对象重建 SVG，与
  ``render.to_svg`` **共用同一个 ``emit()``**——「直接渲染」与「JSON 重建」
  两条链路产出同构，图片还原度只取决于解析器，不取决于走哪条路。

用法：
    from sdff import svg_from_page
    page = json.loads(Path("预冷系统_out.json").read_text(encoding="utf-8"))
    svg = svg_from_page(page)
"""
from __future__ import annotations
from typing import Any
from .container import Array
from .render import DEFAULT_BACKGROUND, emit


def dump_value(value: Any) -> Any:
    """Python 值 → JSON 可序列化值（``Array``/``bytes`` 转 hex，可逆）。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Array):
        return {"__array__": True, "flag": int(value.flag),
                "len": len(value.data), "hex": value.data.hex()}
    if isinstance(value, (bytes, bytearray)):
        return {"__bytes__": True, "len": len(value), "hex": bytes(value).hex()}
    if isinstance(value, dict):
        return {str(k): dump_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [dump_value(v) for v in value]
    return str(value)


def restore_value(value: Any) -> Any:
    """``dump_value()`` 的逆变换。"""
    if isinstance(value, dict):
        if value.get("__array__"):
            return Array(int(value.get("flag") or 0),
                         bytes.fromhex(value.get("hex") or ""))
        if value.get("__bytes__"):
            return bytes.fromhex(value.get("hex") or "")
        return {k: restore_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [restore_value(v) for v in value]
    return value


def shape_from_raw(raw: dict) -> dict:
    """_out.json 里一个图元的 ``raw`` 字段 → 原始 shape dict（``emit()`` 可直接消费）。"""
    return {k: restore_value(v) for k, v in raw.items()}


def svg_from_page(
    page: dict,
    *,
    debug_datalink: bool = True,
    blank_placeholder: bool = False,
    tag_units: dict | None = None,
) -> str:
    """_out.json 的页对象 → SVG 字符串。z-order 就是 ``shapes`` 列表顺序。"""
    width = page.get("docWidth") or 1920
    height = page.get("docHeight") or 960
    background = page.get("background_color") or DEFAULT_BACKGROUND
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        f'<rect width="{width}" height="{height}" fill="{background}"/>',
    ]
    for item in page.get("shapes") or []:
        raw = item.get("raw") if isinstance(item, dict) else None
        if not raw:
            continue
        shape = shape_from_raw(raw)
        parts.extend(
            emit(
                shape,
                debug_datalink=debug_datalink,
                tag_units=tag_units,
                blank_placeholder=blank_placeholder,
            )
        )
    parts.append("</svg>")
    return "".join(parts)
