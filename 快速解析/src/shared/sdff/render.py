"""场景 → SVG 渲染。
**这是验证工具，不是产品渲染器**——目的是把解析出的几何/颜色/文字画出来，
与真实 DCS 截图并排看，判断解析是否对得上。不追求像素级还原。
设计与保真度分级见 docs/design-rendering.md。
零第三方依赖：SVG 是文本格式，拼字符串就够了。
栅格化（`to_png`）需要可选的 `cairosvg`，惰性 import。
"""
from __future__ import annotations
import base64
import html
import os
import re
import struct
from typing import Any, Iterable, Iterator
from .container import Array
from .shapes import bbox, iter_shapes, shape_tag
#: 组合图元只是容器，画出来会多一圈框
SKIP_PREFIXES = ("Group",)
#: `backStyle` 取这些值表示不填充。忽略它会让后绘制的大底板盖住先绘制的内容
#: （砂磨机页的 Rect1077 是最后一个图元，误填充会遮掉整整一栏）。
NO_FILL_STYLES = (-1, -2)
#: DataLink 的调试描边色（虚线框标出位号绑定位置）
DATALINK_STROKE = "#ff3860"
#: DataLink 未绑实时值时的占位内容形态（`???.??` 这种，只由 ? 和 . 组成）
_PLACEHOLDER_CHARS = set("?.")
#: 页面/模板缺 backColor 时的画布底色。实测两个 .pic 页面分别为 #e9e9e9/#e0e0e0
#: （浅灰画布），黑字（fontColor=0 占多数）与深色描边都按浅底设计——模板的
#: page_info 为空，此前落黑色默认导致黑底黑字整页不可见。
DEFAULT_BACKGROUND = "#e0e0e0"
DEFAULT_FONT = "Noto Sans CJK SC, SimSun, sans-serif"

#: ``ref_bank`` 缓存：(目录绝对路径, (文件数, 最大 mtime)) → {文件名: Document}
#: 一次 ``to_svg`` 之前会扫整个 UserTemplate 并 ``_sdff.load`` 每个文件，工程里
#: 常见 200~1000 个 .template，不缓存每次预览要 1~3 秒。键里的 mtime 让新增/
#: 修改模板自动失效；最多保留 4 个目录（LRU）。``clear_ref_bank_cache()`` 手动清。
_ref_bank_cache: dict = {}
_REF_BANK_CACHE_MAX = 4


def _ref_bank_signature(root: "os.PathLike[str] | str") -> tuple[str, tuple[int, float]]:
    """读出用于缓存键的目录签名：绝对路径 + (文件数, 最大 mtime)。
    不存在的目录返回 ``(abs, (0, 0.0))``——稳定可哈希。"""
    rp = os.fspath(root)
    if not os.path.isdir(rp):
        return (os.path.abspath(rp), (0, 0.0))
    abs_root = os.path.abspath(rp)
    count = 0
    max_mtime = 0.0
    for dirpath, _dirs, files in os.walk(abs_root):
        for name in files:
            if name.lower().endswith(".template"):
                count += 1
                try:
                    mt = os.path.getmtime(os.path.join(dirpath, name))
                except OSError:
                    continue
                if mt > max_mtime:
                    max_mtime = mt
    return (abs_root, (count, max_mtime))


def _get_ref_bank(root: "os.PathLike[str] | str") -> dict[str, Any]:
    """带缓存的 ref_bank 构建。命中即返回；未命中扫目录 + ``_sdff.load`` 全部 .template。"""
    key = _ref_bank_signature(root)
    cached = _ref_bank_cache.get(key)
    if cached is not None:
        return cached
    bank: dict[str, Any] = {}
    if os.path.isdir(key[0]):
        import sdff as _sdff
        for dirpath, _dirs, files in os.walk(key[0]):
            for name in files:
                if not name.lower().endswith(".template"):
                    continue
                path = os.path.join(dirpath, name)
                try:
                    bank[name] = _sdff.load(path)
                except Exception:
                    # 单个模板坏了不应拖累整批；空 entry 让 _expand_ref_template 回退占位
                    pass
    # LRU 插入
    if len(_ref_bank_cache) >= _REF_BANK_CACHE_MAX:
        _ref_bank_cache.pop(next(iter(_ref_bank_cache)))
    _ref_bank_cache[key] = bank
    return bank


def clear_ref_bank_cache() -> None:
    """手动清缓存——比如 ``_sdff.load`` 实现换了、或热重载模板后想强制重读。"""
    _ref_bank_cache.clear()
class RenderOutputCollisionError(ValueError):
    """Raised when more than one input page maps to one output basename."""
    def __init__(self, collisions: dict[str, list[str]]) -> None:
        self.collisions = collisions
        details = "; ".join(
            f"{stem!r}: {', '.join(paths)}"
            for stem, paths in sorted(collisions.items())
        )
        super().__init__(
            "渲染输出文件名冲突（render output name collision）——"
            f"{details}；请使用 --flat 或消除重名输入"
        )
def output_stem(relative_path: str | os.PathLike[str], *, flat: bool = False) -> str:
    """Return the output stem for one relative ``.pic`` path.
    ``sdff render`` historically used only the basename by default.  The
    explicit ``flat`` form preserves the full relative path (with path
    separators replaced) for viewer page IDs.  Keeping this calculation in
    the renderer lets CLI and offline builds run the same collision preflight.
    """
    path = os.fspath(relative_path)
    if flat:
        # ``offline.build`` deliberately stores POSIX relative paths even on
        # Windows; accepting both separators keeps the naming contract
        # platform independent.
        path = path.replace("/", "__").replace("\\", "__")
    else:
        path = path.replace("\\", "/").rsplit("/", 1)[-1]
    return os.path.splitext(path)[0]
def plan_output_stems(
    relative_paths: Iterable[str | os.PathLike[str]], *, flat: bool = False
) -> list[str]:
    """Plan output stems and fail before rendering when names are ambiguous.
    A batch must never report success after silently replacing a page from a
    different source directory.  Callers should run this before loading any
    input or creating the output directory, then pair the returned stems with
    the original paths in their existing stable order.
    """
    stems: list[str] = []
    sources_by_stem: dict[str, list[str]] = {}
    for relative_path in relative_paths:
        display_path = os.fspath(relative_path)
        stem = output_stem(display_path, flat=flat)
        stems.append(stem)
        sources_by_stem.setdefault(stem, []).append(display_path)
    collisions = {
        stem: sources
        for stem, sources in sources_by_stem.items()
        if len(sources) > 1
    }
    if collisions:
        raise RenderOutputCollisionError(collisions)
    return stems
def colorref(value: Any) -> str | None:
    """Windows COLORREF (``0x00BBGGRR``) → ``#RRGGBB``。
    注意是 **BGR** 序，当成 RGB 读会让整张图颜色错位。
    """
    if not isinstance(value, int) or value < 0:
        return None
    blue, green, red = (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF
    return f"#{red:02x}{green:02x}{blue:02x}"
def logfont(shape: dict) -> dict:
    """解 ``logFont``（60 字节 Win32 ``LOGFONTA``）。
    字段布局见 docs/format-spec.md。字号必须取自这里——按包围盒高度估算
    会让长标签明显偏大。
    """
    raw = getattr(shape.get("logFont"), "data", b"")
    if len(raw) < 60:
        return {}
    height, _width, escapement, _orient, weight = struct.unpack_from("<5l", raw, 0)
    italic, _underline, _strike, _charset = struct.unpack_from("<4B", raw, 20)
    face = raw[28:60].split(b"\x00")[0].decode("gbk", "replace")
    return {
        # lfHeight 负值表示字符高度（Win32 约定），取绝对值即像素高
        "size": abs(height) or 12,
        "weight": weight,
        "italic": bool(italic),
        # lfEscapement 单位是 0.1 度
        "angle": -escapement / 10 if escapement else 0.0,
        "face": face or "",
    }
def points(shape: dict) -> list[tuple[int, int]]:
    """``arPoint`` 裸字节 → 坐标序列，每点 2 个 int32。
    旋转图元（``oldAngle``≠0）用 ``arPointRotate``（已应用旋转的最终坐标）——
    否则渲染的是旋转前朝向：.pic 阀门符号（oldAngle≈±175°）会整体朝向错误，
    表现为「水平镜像」。curveX/curveY 控制点本就存在最终（shape bbox）空间，
    与 arPointRotate 配套使用。
    """
    arr = shape.get("arPoint")
    if shape.get("oldAngle"):
        rot = shape.get("arPointRotate")
        if hasattr(rot, "data"):
            arr = rot
    raw = getattr(arr, "data", b"")
    count = shape.get("nCount") or len(raw) // 8
    out = []
    for index in range(int(count)):
        offset = index * 8
        if offset + 8 > len(raw):
            break
        out.append(struct.unpack_from("<ii", raw, offset))
    return out
def _fill(shape: dict) -> str:
    """面图元的可见填充色。

    transparentStyle = -1 才是真透明；backStyle ∈ (-1,-2) 是 brush 类型标记，
    单独出现时表示用填充色单色填充——之前错误地当成不填充，导致塔体/箭头/装饰框
    全变成空心。

    **填充色取哪个字段随文档类型不同**（实测）：

    - **.template（模板图元）**：取 ``backColor``。
      依据：DSFSD.template 的 Rect/Chord 为 fill=#404040 / back=#c0ffc0，
      其内嵌光栅主色正是 #c0ffc0；C_塔_03 的 Rect921 为 fill=#ffffff /
      back=#808080，光栅主色 #8f8f8f ≈ back。模板里 fillColor 恒为 #ffffff，是废字段。

    - **.pic（页面图元）**：取 ``fillColor``，``backColor`` 仅作兜底。
      依据：主换热器.pic 的 Rect11980 是 back=#0000ff / fill=#ffffff，
      VF 里它是白色面板；按 backColor 取色会整块变蓝（旧版 xxxHMI 取的是 fillColor，
      渲染正确）。

    **backColor == 0 视为未设置**（用户 VF 实测）：位号面板模板里
    ``模拟量1/2/3小数位``、``流量位号`` 的底板 Rect 是 backColor=0 / foreColor=0，
    但 VF 里显示为浅灰（画布默认底色），不是纯黑。

    **``transparentStyle`` 非 0 表示不填充**（用户 VF 截图实测）：
      取值分布（.pic 全库）：
        None 8025（无此字段）、0 1734（不透明）、4 87、-1 55、3 39、10 1。
      ``transparentStyle=3`` 的 39 个图元全是 backStyle=-2 的大矩形
      （如 1328,152-1762,317 / 215,641-800,737），VF 里是**虚线区域框**；
      若按实色填充，白色大块会盖住下方所有内容（用户截图「液氮真空贮槽」页
      中央被涂白的正是这类框）。
      ``transparentStyle=-1`` 早已按完全透明处理；其余非 0 值同样视为不填充。
    """
    ts = shape.get("transparentStyle")
    if isinstance(ts, int) and ts != 0:
        # -1 完全透明；3/4/10 等是虚线框/区域标记——统一不填充
        return "none"

    back_raw = shape.get("backColor")
    fill_raw = shape.get("fillColor")

    if _render_ctx["in_template"]:
        # 模板：backColor 优先（fillColor 基本是废字段）
        if isinstance(back_raw, int) and back_raw == 0:
            return colorref(fill_raw) or "none"
        return colorref(back_raw) or colorref(fill_raw) or "none"

    # 页面：fillColor 优先（backColor 常被用作渐变/装饰色，不代表面填充）
    return colorref(fill_raw) or colorref(back_raw) or "none"


def _poly_fill(shape: dict) -> str:
    """Polygon 的可见填充色，同样 backColor 优先（与 `_fill` 一致）。

    实测所有 Polygon 的 fillColor 恒为白，真正的底色在 backColor
    （箭头与管线同色、泵状态菱形灰底、泵白心等）。用 fillColor 会把箭头、
    菱形都画成白——在浅底画布上几乎不可见，正是「箭头空心」的根因。

    ``backColor == 0`` 与 ``_fill`` 一致按「未设置」处理（VF 实测）。
    ``transparentStyle`` 非 0 同样不填充（虚线框/区域标记，见 ``_fill``）。
    """
    ts = shape.get("transparentStyle")
    if isinstance(ts, int) and ts != 0:
        return "none"
    back_raw = shape.get("backColor")
    if isinstance(back_raw, int) and back_raw == 0:
        return colorref(shape.get("fillColor")) or "none"
    return colorref(back_raw) or colorref(shape.get("fillColor")) or "none"


#: FillDirect 渐变方向：1=水平（左→右），2=垂直（上→下）。
#: 与 hmi_extractor 模板批量编辑器（写入方）共同遵守的自洽约定。
_GRAD_HORIZONTAL = 1
_GRAD_VERTICAL = 2

#: Pipe 管线笔帽/连接：圆头圆角。粗管线（nPipeWidth≈20）的拐角只有圆角才顺，
#: 参考 hmi_extractor/sdff/render.py 已验证实现。
PIPE_PEN = ' stroke-linecap="round" stroke-linejoin="round"'


def _first_lstfill_color(shape: dict) -> str | None:
    """lstFill 首段色（Pipe 无 backColor 时的兜底）。"""
    lst = shape.get("lstFill")
    if not isinstance(lst, (list, tuple)) or not lst:
        return None
    first = lst[0]
    if not isinstance(first, dict):
        return None
    c = first.get("color")
    if isinstance(c, int) and c >= 0:
        return colorref(c)
    return None


def _grad_bands(shape: dict) -> list[tuple[float, float, str]] | None:
    """消费 ``lstFill`` 多段色阶 → [(fL, fH, color), ...]（f 为 0..1 相对区间）。
    仅当 lstFill 存在且含 ≥2 个有效分段时返回；单段/无/非法一律 None——
    调用方保持原有单色行为，这是回归不退化的关键开关。
    分段元素为 ``NumericDict``：{dbL, dbH, color}。
    """
    lst = shape.get("lstFill")
    if not isinstance(lst, (list, tuple)):
        return None
    segs: list[tuple[float, float, str]] = []
    for entry in lst:
        if not isinstance(entry, dict):
            return None
        color = colorref(entry.get("color"))
        if color is None:
            return None
        try:
            f_lo = float(entry.get("dbL", 0.0))
            f_hi = float(entry.get("dbH", 1.0))
        except (TypeError, ValueError):
            return None
        segs.append((max(0.0, min(1.0, f_lo)), max(0.0, min(1.0, f_hi)), color))
    if len(segs) < 2:
        return None
    return segs


def _grad_vertical(shape: dict) -> bool:
    """渐变方向：FillDirect==2 为垂直（自上而下色带），否则水平。"""
    return shape.get("FillDirect", _GRAD_HORIZONTAL) == _GRAD_VERTICAL


#: 渐变/网纹 ``<defs>`` id 的共享序号，在 ``to_svg`` 开头重置为 0。
_grad_seq = [0]

#: 当前渲染的是否为「模板文档」。由 ``to_svg`` 按文档结构判定后置位，
#: 供 ``_vf_ramp_bands`` 决定 backStyle ∈ (-1,-2) 的图元是否套渐变。
#: True = .template（有 Image 流、无 PageInfo），False = .pic 页面。
_render_ctx = {"in_template": True}


def _is_template_doc(doc) -> bool:
    """按文档流结构判断是否为 .template。

    .template：``DocInfo / Image / Shape``（无 PageInfo）
    .pic     ：``DocInfo / PageInfo / Shape / Tag / Text``
    仅凭文件扩展名不可靠（OLE2 模板同样叫 .template 但结构不同），
    这里以 PageInfo 是否存在为准。
    """
    streams = getattr(doc, "streams", None) or {}
    if not isinstance(streams, dict):
        return True
    return "PageInfo" not in streams


def _vf_ramp_bands(shape: dict, *, in_template: bool | None = None) -> list[tuple[float, float, str]] | None:
    """VF 默认渐变：``foreColor``(边缘) → ``backColor``(中心) → ``foreColor``(边缘)。

    **仅在渲染 .template 时启用**（``in_template=True``）。用户实测确认：
      - .template 的内嵌缩略图确实按此规则渐变（C_塔_01 光栅
        #9f9f9f…#dbdbdb…#bdbdbd），模板工具重渲染缩略图需要它；
      - **.pic 页面一律不用**——以 100 HMI 原始版为基准，30 个页面全部
        ``linearGradient = 0``（纯色渲染）。开启推断会让每页多出 12~154 个
        渐变，颜色明显异常。**正确性优先**。

    其余不套渐变的条件：
      1. ``backStyle`` ∈ 0~5：GDI 网纹填充，由 ``_hatch_fill`` 处理；
      2. ``fillPercent`` 有值（Bar 液位柱类）；
      3. ``transparentStyle != 0``：虚线框/区域标记，不填充；
      4. ``backColor == 0``：VF 里视为「未设置」。
    """
    if in_template is None:
        in_template = _render_ctx["in_template"]
    if not in_template:
        # .pic 页面：不做任何渐变推断，保持与 100 HMI 基准一致
        return None

    # --- 以下仅 .template 生效 ---
    bs = shape.get("backStyle")
    if isinstance(bs, int) and 0 <= bs <= 5:   # 0~5 GDI 网纹：交给 _hatch_fill
        return None
    fp = shape.get("fillPercent")
    if isinstance(fp, (int, float)) and 0 < float(fp) < 100:  # Bar 液位柱
        return None
    ts = shape.get("transparentStyle")
    if isinstance(ts, int) and ts != 0:         # 虚线框/区域标记 → 不填充、不渐变
        return None
    # backColor=0 视为未设置（VF 实测：位号面板底板 back=0/fore=0 显示为浅灰）
    back_raw = shape.get("backColor")
    if isinstance(back_raw, int) and back_raw == 0:
        return None

    fore = colorref(shape.get("foreColor"))
    back = colorref(shape.get("backColor"))
    if not fore or not back or fore.lower() == back.lower():
        return None
    # 三段：0 边缘 fore、0.5 中心 back、1 边缘 fore（末尾再补一个 stop 兜底）
    return [(0.0, 0.5, fore), (0.5, 1.0, back), (1.0, 1.0, fore)]


#: `backStyle` 0~5 是 Win32 GDI 的画刷（hatch brush）样式——此时面图元不按
#: 渐变/单色填充，而是铺网纹；其余值（-1/-2）表示无画刷样式。
#: 数值与 GDI 的 HS_* 常量一一对应；`nStep` 是网纹线距（世界单位）。
HATCH_STYLES = {
    0: "h",          # HS_HORIZONTAL 横线
    1: "v",          # HS_VERTICAL   竖线
    2: "fd",         # HS_FDIAGONAL  正斜线 "/"
    3: "bd",         # HS_BDIAGONAL  反斜线 "\"
    4: "cross",      # HS_CROSS      十字
    5: "diagcross",  # HS_DIAGCROSS  斜交叉网纹
}

#: 网纹线距的兜底值（实测该库取值 8；nStep < 2 会让图案退化成实心）。
HATCH_DEFAULT_STEP = 8.0


def _hatch_fill(shape: dict) -> tuple[str, str] | None:
    """``backStyle`` ∈ 0~5 的网纹填充 → SVG ``<pattern>``。

    依据（C_填料塔_17 的 Rect1066/Rect1064，backStyle=5、nStep=8，与用户 VF 截图
    逐像素对照）：底色取 ``fillColor``（全库恒为 #ffffff → 白底），网纹线取
    ``foreColor``，线距 = ``nStep`` 世界单位（截图实测 8.1 单位）。此前完全忽略
    ``backStyle``，把这类图元按渐变填充，网纹带被画成了深色实心块。

    返回 ``(defs 片段, fill 值)``；非网纹样式返回 None（调用方走渐变/单色）。
    """
    style = shape.get("backStyle")
    if style not in HATCH_STYLES:
        return None
    step = shape.get("nStep")
    if not isinstance(step, (int, float)) or step < 2:
        step = HATCH_DEFAULT_STEP
    step = float(step)
    line = colorref(shape.get("foreColor")) or "#000000"
    bg = (colorref(shape.get("fillColor")) or colorref(shape.get("backColor"))
          or "#ffffff")
    s = f"{step:.4f}"
    pat = HATCH_STYLES[style]
    d = {
        "h": f"M 0,0 H {s}",
        "v": f"M 0,0 V {s}",
        "fd": f"M 0,{s} L {s},0",
        "bd": f"M 0,0 L {s},{s}",
        "cross": f"M 0,0 H {s} M 0,0 V {s}",
        "diagcross": f"M 0,{s} L {s},0 M 0,0 L {s},{s}",
    }[pat]
    _grad_seq[0] += 1
    pid = f"h{_grad_seq[0]}"
    # data-hatch 是自描述标记：tkinter 预览端不解析 SVG pattern，靠它识别方向族。
    defs = (
        f'<defs><pattern id="{pid}" patternUnits="userSpaceOnUse" data-hatch="{pat}" '
        f'width="{s}" height="{s}">'
        f'<rect x="0" y="0" width="{s}" height="{s}" fill="{bg}"/>'
        f'<path d="{d}" fill="none" stroke="{line}" stroke-width="1"/>'
        f'</pattern></defs>'
    )
    return defs, f"url(#{pid})"


def _grad_fill(shape: dict, x: float, y: float, bw: float, bh: float) -> tuple[str, str] | None:
    """``lstFill`` 多段色阶 → SVG 原生 ``linearGradient`` 平滑渐变。

    DCS 用 GDI 渐变填充（金属高光：暗→亮→暗），并排纯色矩形会因取整产生缝隙
    呈现竖条纹（真实截图对照暴露）。改用 ``<defs><linearGradient>`` + 65 个
    stop，渲染为真正的平滑渐变。

    无 ``lstFill`` 时回退到 VF 运行时规则（``_vf_ramp_bands``）：
    ``foreColor → backColor → foreColor`` 水平渐变——用户 VF 实测确认。
    返回 ``(defs 片段, fill 值)``；两者都无时返回 None（调用方走单色）。
    FillDirect=1 水平（左→右），2 垂直（上→下）。

    ``backStyle`` ∈ 0~5 的网纹图元优先走 ``_hatch_fill``（网纹与渐变互斥）。
    """
    hatch = _hatch_fill(shape)
    if hatch is not None:
        return hatch
    bands = _grad_bands(shape)
    if bands is None:
        bands = _vf_ramp_bands(shape)
    if bands is None:
        return None
    _grad_seq[0] += 1
    gid = f"g{_grad_seq[0]}"
    if _grad_vertical(shape):
        x1, y1, x2, y2 = x, y, x, y + bh
    else:
        x1, y1, x2, y2 = x, y, x + bw, y
    stops = "".join(
        f'<stop offset="{f_lo:.4f}" stop-color="{color}"/>'
        for f_lo, _f_hi, color in bands
    )
    stops += f'<stop offset="1" stop-color="{bands[-1][2]}"/>'
    defs = (f'<defs><linearGradient id="{gid}" gradientUnits="userSpaceOnUse" '
            f'x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}">{stops}</linearGradient></defs>')
    return defs, f"url(#{gid})"


def _opacity(shape: dict) -> str:
    """半透明/透明图元的 SVG opacity 属性。
    bSemiTransparent=1 → 50% 透明；bTransparent=1 → 30% 透明；nAlpha (0~255) → 按值折算。
    返回空串表示不透明（不输出额外属性）。
    """
    if shape.get("bSemiTransparent") == 1:
        return ' fill-opacity="0.5" stroke-opacity="0.5"'
    if shape.get("bTransparent") == 1:
        return ' fill-opacity="0.3" stroke-opacity="0.3"'
    alpha = shape.get("nAlpha")
    if isinstance(alpha, int) and 0 <= alpha < 255:
        op = alpha / 255.0
        return f' fill-opacity="{op:.2f}" stroke-opacity="{op:.2f}"'
    return ""

#: `edgeStyle` 非 0 视为非实线。2 对应 Win32 GDI 的 PS_DOT（点线），
#: 点间距取 `nStep`（实测该库取值 8）；5 仅 3 例（塔顶帽/塔底两个 Rect），
#: 同样按点线画——A/B 实测按点线画比按实线画更接近真实截图（区域差
#: 10.2 vs 11.3），故保留。原值已进 _out.json。
DOTTED_EDGE_STYLES = (2, 5)

def _stroke_attrs(shape: dict) -> str:
    """描边附加属性：点线（edgeStyle=2/5）与点划线（edgeStyle=4）。
    edgeStyle=4 是画面边界框（杭氧通用模板里的 Line8/9/13/14），原生为点划线。
    """
    style = shape.get("edgeStyle") or 0
    if style in DOTTED_EDGE_STYLES:
        step = shape.get("nStep") or 8
        # stroke-linecap=round + 零长 dash 是 SVG 画圆点的标准手法
        return f' stroke-dasharray="0.1,{step}" stroke-linecap="round"'
    if style == 4:  # 点划线（dash-dot）
        return ' stroke-dasharray="8,4,2,4"'
    return ""


def _curve_path(vertices: list[tuple[int, int]], curve_flags) -> str:
    """PolyLine 曲线：按 curve 标记将直线段替换为二次贝塞尔曲线。
    curve 是与顶点数等长的 NumericList，每个元素 0=直线 1=曲线段。
    对于曲线段，取相邻三点 P0, P1, P2，以 P1 为控制点画 Q 曲线。
    """
    if not curve_flags or len(curve_flags) < 2:
        pts = " ".join(f"{x},{y}" for x, y in vertices)
        return f"M {pts.replace(' ', ' L ')}"

    parts = [f"M {vertices[0][0]},{vertices[0][1]}"]
    i = 0
    n = len(vertices)
    while i < n - 1:
        c = curve_flags[i] if i < len(curve_flags) else 0
        if c and i + 2 < n:
            p0 = vertices[i]
            p1 = vertices[i + 1]
            p2 = vertices[i + 2]
            # 二次贝塞尔：控制点 p1，终点 p2
            parts.append(f" Q {p1[0]},{p1[1]} {p2[0]},{p2[1]}")
            i += 2
        else:
            p1 = vertices[i + 1]
            parts.append(f" L {p1[0]},{p1[1]}")
            i += 1
    return " ".join(parts)

def _curve_control_points(shape: dict, vertices: list[tuple[int, int]]) -> list[tuple[float, float]] | None:
    """``curveX``/``curveY`` → 逐顶点圆角控制点（绝对坐标）。

    归一化包围盒 = **shape bbox（startX/startY/endX/endX）**，不是 arPoint 顶点
    bbox——2026-10-16 经真实 DCS 截图与旋转阀门符号双重验证：
    · 阀门（oldAngle≠0）在 shape bbox 下控制点与 arPointRotate 顶点**精确相等**
      （0.01px），用 arPoint bbox 则差 18px；
    · 模板门框/锯齿在 shape bbox 下偏移 0~2px（近直角+圆头端），与真实截图
      一致；arPoint bbox 下 2.5px 属过度圆角。
    实测全库 645 个 curveX 图元：601 个 <0.5px（直边）、43 个 0.5~2px（微圆角），
    无大弧度——curveX/Y 编码的是**细微圆角**而非大幅曲线。
    shape bbox 缺失时回退 arPoint 顶点 bbox。第 n+1 个元素是填充位，忽略；
    任一点 NaN 即整体回退直线。
    """
    import math
    cx, cy = shape.get("curveX"), shape.get("curveY")
    if not (isinstance(cx, Array) and isinstance(cy, Array)):
        return None
    n = len(vertices)
    if n < 2 or len(cx.data) != len(cy.data) or len(cx.data) // 4 < n:
        return None
    fx = struct.unpack(f"<{len(cx.data) // 4}f", cx.data)
    fy = struct.unpack(f"<{len(cy.data) // 4}f", cy.data)
    if not all(math.isfinite(v) for v in fx[:n]) or not all(math.isfinite(v) for v in fy[:n]):
        return None
    sx, sy, ex, ey = (shape.get("startX"), shape.get("startY"),
                      shape.get("endX"), shape.get("endY"))
    if None not in (sx, sy, ex, ey):
        left, top = min(sx, ex), min(sy, ey)
        w, h = abs(ex - sx), abs(ey - sy)
    else:  # 回退：arPoint 顶点 bbox
        xs = [p[0] for p in vertices]
        ys = [p[1] for p in vertices]
        left, top = min(xs), min(ys)
        w, h = max(xs) - left, max(ys) - top
    if w == 0 and h == 0:
        return None
    return [(left + fx[i] * w, top + fy[i] * h) for i in range(n)]


def _quad_path(vertices: list[tuple[int, int]], cps: list[tuple[float, float]], *, closed: bool) -> str:
    """逐顶点**圆角**路径（2026-10-16 模型修正）。

    ``curveX``/``curveY`` 语义：``cp[i]`` 是**顶点 v[i] 的圆角控制点**，不是逐段
    贝塞尔控制点（旧模型把每段画成内凹弧，形态错误——塔帽圆角括号被画成内凹 U，
    用户反馈「两端本来是圆头但水平镜像了」）。对每个顶点，入边切点 A、出边切点 B
    由 cp[i] 投影解出：
      t_in  = (v[i] - cp[i]) · u_in    → A = v[i] - t_in·u_in（在入边上）
      t_out = (cp[i] - v[i]) · u_out   → B = v[i] + t_out·u_out（在出边上）
    路径直线到 A，``Q cp[i]`` 到 B，再直线前进——直角变圆角。
    开式折线两端停留在顶点上，配圆头帽（stroke-linecap=round）即「圆头端」；
    闭合图元（Polygon）从首切点起笔绕一圈 Z，首尾顶角同样圆角。
    cp 与顶点重合时 t=0 退化为直角（直边五边形即此形态，回归兼容）。
    """
    import math
    n = len(vertices)
    if n < 2:
        return ""

    def corner(i: int) -> str:
        """顶点 i 的圆角段 'L A Q cp B'；退化（cp==v）返回 ''。"""
        v = vertices[i]
        c = cps[i]
        prev = vertices[i - 1] if i > 0 else (vertices[n - 1] if closed else None)
        nxt = vertices[i + 1] if i < n - 1 else (vertices[0] if closed else None)
        if prev is None or nxt is None:
            return ""
        din = (v[0] - prev[0], v[1] - prev[1])
        li = math.hypot(*din)
        dout = (nxt[0] - v[0], nxt[1] - v[1])
        lo = math.hypot(*dout)
        if li < 1e-6 or lo < 1e-6:
            return ""
        uin = (din[0] / li, din[1] / li)
        uout = (dout[0] / lo, dout[1] / lo)
        t_in = max(0.0, (v[0] - c[0]) * uin[0] + (v[1] - c[1]) * uin[1])
        t_out = max(0.0, (c[0] - v[0]) * uout[0] + (c[1] - v[1]) * uout[1])
        if t_in < 0.01 and t_out < 0.01:
            # 退化角（cp 落在顶点上）：**必须保留顶点本身**作为直角拐点。
            # 返回空串会跳过该顶点——梯形/多边形丢角（C_塔_01 的 Polygon42
            # 梯形因此被画成三角形）。
            return f" L {v[0]},{v[1]}"
        ax, ay = v[0] - t_in * uin[0], v[1] - t_in * uin[1]
        bx, by = v[0] + t_out * uout[0], v[1] + t_out * uout[1]
        return f" L {ax:.1f},{ay:.1f} Q {c[0]:.1f},{c[1]:.1f} {bx:.1f},{by:.1f}"

    if closed:
        # 闭合：首切点起笔（顶点 0 的出边切点），各顶点圆角，Z 收尾
        v0, c0 = vertices[0], cps[0]
        dout = (vertices[1][0] - v0[0], vertices[1][1] - v0[1])
        lo = math.hypot(*dout) or 1.0
        uout = (dout[0] / lo, dout[1] / lo)
        t0 = max(0.0, (c0[0] - v0[0]) * uout[0] + (c0[1] - v0[1]) * uout[1])
        parts = [f"M {v0[0] + t0 * uout[0]:.1f},{v0[1] + t0 * uout[1]:.1f}"]
        for i in range(1, n):
            parts.append(corner(i))
        parts.append(corner(0))
        parts.append(" Z")
    else:
        # 开式：顶点起止（配圆头帽），中间顶点圆角
        parts = [f"M {vertices[0][0]},{vertices[0][1]}"]
        for i in range(1, n - 1):
            parts.append(corner(i))
        parts.append(f" L {vertices[-1][0]},{vertices[-1][1]}")
    return "".join(parts)


def _merge_attrs(*chunks: str) -> str:
    """拼接若干属性串并丢弃同名属性（先出现者优先）。

    同名属性在 SVG 里非法：ElementTree 会直接报 ``duplicate attribute``，整份
    SVG 都画不出来（C_填料塔_02 就因此预览失败）。虚线段的 ``stroke-linecap``、
    Pipe 的端点帽 ``nEndCap``、圆头折线的圆头帽三者可能撞在同一个属性上。
    """
    seen: set[str] = set()
    parts: list[str] = []
    for chunk in chunks:
        for name, value in re.findall(r'([\w:-]+)="([^"]*)"', chunk):
            if name not in seen:
                seen.add(name)
                parts.append(f' {name}="{value}"')
    return "".join(parts)


def _pen_attrs(shape: dict) -> str:
    """``nEndCap``/``nJoin``（仅 Pipe 出现）→ SVG 笔帽/连接。
    枚举按 Win32 GDI 语义推断：0=默认(flat/miter, 不输出)，1=square/round，
    2=butt/bevel。全库实测均为 0，无法对截图验证，非零值才输出。
    """
    out = ""
    cap = shape.get("nEndCap")
    if cap == 1:
        out += ' stroke-linecap="square"'
    elif cap == 2:
        out += ' stroke-linecap="butt"'
    join = shape.get("nJoin")
    if join == 1:
        out += ' stroke-linejoin="round"'
    elif join == 2:
        out += ' stroke-linejoin="bevel"'
    return out


def _outline_points(shape: dict) -> list[tuple[int, int]]:
    """Chord/SCArc 的轮廓折线顶点（绝对坐标）。
    `pRotatedPtn` 是应用 `oldAngle` 后的顶点，优先用它；
    只有 `oldAngle` 为 0 时两者才相同。rawData 缺失时返回空。
    """
    raw = shape.get("rawData")
    if not isinstance(raw, dict):
        return []
    key = "pRotatedPtn" if shape.get("oldAngle") else "pPoint"
    arr = raw.get(key)
    if arr is None:
        arr = raw.get("pPoint")
    data = getattr(arr, "data", b"")
    return [struct.unpack_from("<ii", data, i * 8)
            for i in range(len(data) // 8)]
def is_placeholder(content: str) -> bool:
    """DataLink 未绑实时值时的占位内容，形如 `???.??`。"""
    return bool(content) and not (set(content) - _PLACEHOLDER_CHARS)
def _text_element(
    shape: dict, box, tag: str | None = None, *, unit: str = "", blank_placeholder: bool = False,
    color: str | None = None,
) -> Iterator[str]:
    content = shape.get("content") or shape.get("caption")
    if blank_placeholder and content and is_placeholder(content):
        # 静态图里 ??? 只是占位，没有信息量。留空、只留单位，读起来干净得多。
        # bDisplayUnit=0 的点位现场也不显示单位，这里跟着不显示。
        content = unit if (unit and shape.get("bDisplayUnit")) else ""
    if not content:
        return
    x, y, width, height = box
    font = logfont(shape)
    size = font.get("size", max(9, min(int(height * 0.8) or 12, 20)))
    color = color or colorref(shape.get("fontColor")) or "#ffffff"
    weight = ' font-weight="bold"' if font.get("weight", 400) >= 600 else ""
    style = ' font-style="italic"' if font.get("italic") else ""
    # 文字基线取包围盒内垂直居中偏下，与 Win32 的 DrawText 默认表现接近
    baseline = y + (height + size) / 2 if height else y + size
    # nAngle：图元级文字旋转（度，绕包围盒中心）。全库实测均为 0，
    # 属防御性实现——非零时按度数旋转，与 logFont 角度叠加为 transform 列表。
    transforms = []
    if font.get("angle"):
        transforms.append(f'rotate({font["angle"]:.1f} {x} {baseline:.0f})')
    angle = shape.get("nAngle")
    if isinstance(angle, (int, float)) and angle % 360:
        transforms.append(f'rotate({angle:.1f} {x + width / 2:.1f} {y + height / 2:.1f})')
    transform = f' transform="{" ".join(transforms)}"' if transforms else ""
    # alignment 取值是 1/2/3（全库无 0）：1=左 2=居中 3=右。
    # 按 0/1/2 理解会让左右对齐的文字互相错位——逻辑图里 BKIN(左脚,1) 与
    # MV(右脚,3) 就是这么叠到一起的。
    anchor = ""
    if shape.get("alignment") == 2:
        anchor, x = ' text-anchor="middle"', x + width / 2
    elif shape.get("alignment") == 3:
        anchor, x = ' text-anchor="end"', x + width
    data = f' data-tag="{html.escape(tag, quote=True)}"' if tag else ""
    # 5.1% 的文字带换行（`冷冻水\n出口` 这种）。不拆行会把几行叠在同一基线上，
    # 渲染出来是糊成一团的乱码，与截图对不上。
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(lines) > 1:
        # 多行时整块垂直居中：首行上移 (n-1)/2 个行高
        baseline -= (len(lines) - 1) * size / 2
    body = "".join(
        f'<tspan x="{x}" dy="{0 if i == 0 else size}">{html.escape(line)}</tspan>'
        for i, line in enumerate(lines)
    )
    yield (
        f'<text x="{x}" y="{baseline:.0f}" font-size="{size}" fill="{color}"'
        f' font-family="{DEFAULT_FONT}"{weight}{style}{anchor}{transform}{data}>'
        f"{body}</text>"
    )
def _translate_tag(replace_map: dict[str, str], value: str) -> str:
    """位号替换：把 template 里的占位 tag 按 RefTemplate 的 Old→New 替换。
    `value` 形如 `PVIEX3_1` 或 `PVIEX3_1.PV`——先精确匹配，再试「前缀.后缀」。
    """
    if not value or not replace_map:
        return value
    if value in replace_map:
        return replace_map[value]
    # 带后缀：PVIEX3_1.PV → 找 PVIEX3_1 映射 + 保留 .PV
    for old, new in replace_map.items():
        if value.startswith(old + "."):
            return new + value[len(old):]
    return value


def _clone_shape(value: Any) -> Any:
    """递归深拷贝一个图元 dict。``Array``/``bytes`` 是不可变字节块，重建 ``Array``
    即可共享底层 data；dict/list 逐层递归。用于隔离开模板里被多实例复用的共享 Document，
    避免原地 `+= posX/posY` 越平移越远（位号面板「跑到画布外」的根因）。
    """
    if isinstance(value, Array):
        return Array(value.flag, value.data)
    if isinstance(value, dict):
        return {k: _clone_shape(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clone_shape(v) for v in value]
    if isinstance(value, tuple):
        return tuple(_clone_shape(v) for v in value)
    return value


_X_COORD_KEYS = ("startX", "endX", "centerX", "posX", "left", "right",
                 "rectLeft", "rectRight")
_Y_COORD_KEYS = ("startY", "endY", "centerY", "posY", "top", "bottom",
                 "rectTop", "rectBottom")
_POINT_KEYS = ("arPoint", "arPointRotate", "pPoint", "pRotatedPtn")


def _shift_points_array(arr: "Array", sw: float, sh: float, dx: float, dy: float) -> "Array":
    """点数组（每点 2 个 int32 的 x,y）整体平移 + 缩放，返回新 ``Array``。"""
    raw = arr.data
    n = len(raw) // 8
    if n == 0:
        return arr
    out = bytearray(raw)
    for i in range(n):
        off = i * 8
        x, y = struct.unpack_from("<ii", raw, off)
        out[off:off + 4] = struct.pack("<i", int(round(x * sw + dx)))
        out[off + 4:off + 8] = struct.pack("<i", int(round(y * sh + dy)))
    return Array(arr.flag, bytes(out))


def _translate_sub_shape(node: Any, sw: float, sh: float, dx: float, dy: float) -> Any:
    """就地平移一个（已深拷贝的）模板子图元的所有坐标：标量坐标键、点数组
    （arPoint 及 rawData 里的 pPoint/pRotatedPtn）、嵌套的 rawData 容器。"""
    if isinstance(node, dict):
        for k in list(node.keys()):
            v = node[k]
            if k in _X_COORD_KEYS and isinstance(v, (int, float)):
                node[k] = int(round(v * sw + dx))
            elif k in _Y_COORD_KEYS and isinstance(v, (int, float)):
                node[k] = int(round(v * sh + dy))
            elif k in _POINT_KEYS and isinstance(v, Array):
                node[k] = _shift_points_array(v, sw, sh, dx, dy)
            elif isinstance(v, (dict, list)):
                _translate_sub_shape(v, sw, sh, dx, dy)
    elif isinstance(node, list):
        for v in node:
            _translate_sub_shape(v, sw, sh, dx, dy)
    return node


def _template_origin(tpl) -> tuple[int, int]:
    """模板内容的左上角（所有子图元 bbox 的最小 x/y）。RefTemplate 的 posX/posY 指
    的是把这个原点放到 (posX,posY)——模板坐标不是「相对 0」，而是绝对坐标（如
    模拟量模板 x∈[541,643]），必须按原点差平移，不能直接 `+= posX`。"""
    ox = oy = None
    for sub in iter_shapes(tpl.shapes):
        b = bbox(sub)
        if b is None:
            continue
        x = min(b[0], b[2])
        y = min(b[1], b[3])
        ox = x if ox is None else min(ox, x)
        oy = y if oy is None else min(oy, y)
    return ox or 0, oy or 0


def _expand_ref_template(shape: dict, bank: dict | None, *,
                         debug_datalink: bool = True,
                         tag_units: dict | None = None,
                         blank_placeholder: bool = False) -> Iterator[str]:
    """展开 RefTemplate 位号面板/阀门：加载被引用的 .template Document，
    把其中每个图元的 tag 按 Old→New 替换、坐标平移到 posX/posY，再 emit。
    `bank` = {模板文件名(如 PID回路1小数位.template): Document}。没有 bank /
    找不到模板时回退为占位框。
    """
    px = shape.get("posX")
    py = shape.get("posY")
    if px is None:
        return
    sw = shape.get("dbScaleW", 1.0) or 1.0
    sh = shape.get("dbScaleH", 1.0) or 1.0
    tpl_path = shape.get("strRefTemplatePath", "")
    tpl_name = tpl_path.replace("\\", "/").rsplit("/", 1)[-1] if tpl_path else ""
    tpl = (bank or {}).get(tpl_name)
    if tpl is None:
        # 没有模板：回退占位框 + 主位号文字
        skip = {"LL", "HH", "F", "H", "L", "%", ""}
        main_tag = ""
        for i in range(30):
            t = shape.get("NewTag%d" % i, "")
            if t and t not in skip and len(t) > 2:
                main_tag = t
                break
        if "PID回路" in tpl_path: tw, th = 86, 62
        elif "模拟量" in tpl_path: tw, th = 68, 62
        elif "PVIEX" in tpl_path: tw, th = 72, 32
        else: tw, th = 70, 30
        yield (f'<rect x="{px}" y="{py}" width="{tw}" height="{th}" '
               f'fill="#f0f0f0" stroke="#c0c0c0" stroke-width="1"/>')
        yield (f'<text x="{px + 4}" y="{py + 12}" font-size="10" fill="#404040" '
               f'font-family="{DEFAULT_FONT}">{main_tag or "?"}</text>')
        return
    # 构建 Old→New 替换表
    replace_map = {}
    for i in range(40):
        old = shape.get("OldTag%d" % i)
        new = shape.get("NewTag%d" % i)
        if old and new and old != new:
            replace_map[old] = new
    # 计算原点差平移量，再对每个子图元深拷贝后平移（避免污染共享模板）
    origin_x, origin_y = _template_origin(tpl)
    dx = px - origin_x * sw
    dy = py - origin_y * sh
    for sub in iter_shapes(tpl.shapes):
        sub = _clone_shape(sub)
        _translate_sub_shape(sub, sw, sh, dx, dy)
        # tag 替换
        for k in ("strDLTag", "strTag", "strTagInitial"):
            if isinstance(sub.get(k), str):
                sub[k] = _translate_tag(replace_map, sub[k])
        # 部分 template 直接把位号写进 content（如 Text content='PVIEX3_1'）
        if isinstance(sub.get("content"), str):
            sub["content"] = _translate_tag(replace_map, sub["content"])
        yield from emit(sub, debug_datalink=debug_datalink, tag_units=tag_units,
                        blank_placeholder=blank_placeholder)


def emit(
    shape: dict,
    *,
    debug_datalink: bool = True,
    tag_units: dict | None = None,
    blank_placeholder: bool = False,
    ref_template_bank: dict | None = None,
) -> Iterator[str]:
    """一个图元 → 若干 SVG 元素。按 ``name`` 前缀分派。
    用 ``name`` 而不是 ``clsid``：实测唯一 clsid 只有 15 个且与 name 前缀
    严格 1:1，``name`` 已经免费给出类型，没必要再建映射表。
    """
    name = shape.get("name", "")
    if name.startswith(SKIP_PREFIXES) or shape.get("bVisible") == 0:
        return
    fill = _fill(shape)
    stroke = colorref(shape.get("edgeColor")) or "none"
    if name.startswith("Pipe") and stroke == "none":
        # Pipe 可见色在 backColor（edgeColor 常缺失）——参考 hmi_extractor
        # 已验证实现：其 backColor 多为 #d4d4d4 浅灰，也有黄/绿/红等流向色。
        # lstFill 首段色兜底，再不行中灰。注：少数 Pipe 的 backColor 为白色，
        # 浅底画布上接近不可见——与参考实现行为一致。
        stroke = colorref(shape.get("backColor")) or _first_lstfill_color(shape) or "#808080"
    width = shape.get("edgeWidth", 1) or 1
    tag = shape_tag(shape)
    op = _opacity(shape)
    vertices = points(shape)
    if vertices and name.startswith(("PolyLine", "Polygon", "Pipe")):
        # Pipe 的 nPipeWidth 是管线自身宽度（实测 20）——之前按 edgeWidth=1 画成
        # 细线，与真实 DCS 的粗管线不符。有值就用它作描边宽。
        if name.startswith("Pipe"):
            pw = shape.get("nPipeWidth")
            if isinstance(pw, (int, float)) and pw > 0:
                width = pw
        pen = PIPE_PEN if name.startswith("Pipe") else ""
        cps = _curve_control_points(shape, vertices)
        vx0, vy0 = min(p[0] for p in vertices), min(p[1] for p in vertices)
        vw, vh = max(p[0] for p in vertices) - vx0, max(p[1] for p in vertices) - vy0
        if name.startswith("Pipe"):
            # 管线是粗描边（stroke-width=nPipeWidth）——金属光泽要走**渐变描边**
            # （stroke="url(#grad)"）。真实截图中管线是灰色金属管，纯白 backColor
            # 会画成白管子。
            # 渐变轴取「渲染包围盒」而非顶点包围盒：竖直管线所有顶点同 x（vw=0），
            # 会让水平渐变轴退化成零长度——按 SVG 规范取末段色，描边塌成单色粗条
            # （VF 截图里是带白高光的浅灰金属管）。按管宽撑开退化的一维等价 VF。
            gx, gy, gw, gh = vx0, vy0, vw, vh
            gwidth = float(width) if isinstance(width, (int, float)) and width else 0.0
            if not _grad_vertical(shape):
                if gw < 1 and gwidth > 0:
                    gx, gw = vx0 - gwidth / 2, gwidth
            elif gh < 1 and gwidth > 0:
                gy, gh = vy0 - gwidth / 2, gwidth
            gstroke = _grad_fill(shape, gx, gy, gw, gh)
            if gstroke is not None:
                yield gstroke[0]
                stroke = gstroke[1]
        if cps is not None:
            # curveX/curveY 优先：模板原生曲线。cp[i] 是顶点圆角控制点
            # （模型见 _quad_path）；Polygon 闭合填充，其余开口不填充。
            # 开式圆角折线两端配圆头帽——用户确认原始形态「两端圆头」。
            closed = name.startswith("Polygon")
            if not pen and not closed:
                pen = ' stroke-linecap="round" stroke-linejoin="round"'
            d = _quad_path(vertices, cps, closed=closed)
            if closed:
                grad = _grad_fill(shape, vx0, vy0, vw, vh)
                if grad is not None:
                    yield grad[0]
                fill = grad[1] if grad is not None else _poly_fill(shape)
            else:
                fill = "none"
            yield (f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{width}"'
                   f'{_merge_attrs(_stroke_attrs(shape), _pen_attrs(shape), pen)}{op}/>')
            return
        coords = " ".join(f"{x},{y}" for x, y in vertices)
        if name.startswith("Polygon"):
            grad = _grad_fill(shape, vx0, vy0, vw, vh)
            if grad is not None:
                yield grad[0]
            yield (f'<polygon points="{coords}" fill="{grad[1] if grad is not None else _poly_fill(shape)}"'
                   f' stroke="{stroke}" stroke-width="{width}"{op}/>')
        elif name.startswith("PolyLine") and shape.get("curve"):
            d = _curve_path(vertices, shape.get("curve"))
            yield f'<path d="{d}" fill="none" stroke="{stroke}" stroke-width="{width}"{_stroke_attrs(shape)}{op}/>'
        else:
            yield f'<polyline points="{coords}" fill="none" stroke="{stroke}" stroke-width="{width}"{pen}{op}/>'
        return
    # RefTemplate 用 posX/posY（无 startX/Y），bbox 拿不到，需在 box 检查前分发
    if name.startswith("RefTempl"):
        yield from _expand_ref_template(shape, ref_template_bank,
                                        debug_datalink=debug_datalink,
                                        tag_units=tag_units,
                                        blank_placeholder=blank_placeholder)
        return
    # 空名字的 OCX 控件（底部导航按钮、AlmCountCtrl 等模板底图）非画面内容，跳过
    if not name:
        return
    box = bbox(shape)
    if not box:
        return
    x0, y0, x1, y1 = box
    x, y = min(x0, x1), min(y0, y1)
    bw, bh = abs(x1 - x0), abs(y1 - y0)
    if name.startswith("Chord"):
        # Chord = 弦 + 一段椭圆弧。pPoint 采样稀疏（十几段）会退化成明显折线
        # （V_分离器_01 的半圆被画成 7 段折线）。改用 SVG A 命令
        # （参考 hmi_extractor/sdff/render.py）：
        #   rx = 弦长/2（水平/垂直半椭圆恒成立）
        #   ry = 弧上离弦最远点到弦的垂直距离（叉积绝对值/弦长）
        #   sweep-flag：叉积判定凸出方向
        pts = _outline_points(shape)
        if len(pts) >= 2:
            valid: list[tuple[int, int]] = []
            for p in pts:
                if not valid or p != valid[-1]:
                    valid.append(p)
            if len(valid) > 1 and valid[0] == valid[-1]:
                valid = valid[:-1]
            if len(valid) >= 2:
                start, end = valid[0], valid[-1]
                dx, dy = end[0] - start[0], end[1] - start[1]
                chord_len = ((dx * dx) + (dy * dy)) ** 0.5
                if chord_len < 1e-6:
                    chord_len = 1e-6
                apex, best_dist = None, -1.0
                for p in valid:
                    perp = abs(dx * (p[1] - start[1]) - dy * (p[0] - start[0])) / chord_len
                    if perp > best_dist:
                        best_dist, apex = perp, p
                if apex is None:
                    apex = valid[len(valid) // 2]
                rx = chord_len / 2
                ry = best_dist
                # sweep-flag：叉积判定凸出方向。SVG 中 sweep=1 表示沿正角度
                # 方向（y 轴向下 → 视觉顺时针）。对从左到右的弦，凸上=顺时针
                # =sweep1；用 (end-start)×(apex-start) 的符号判定：cross<0 为
                # 凸上（y 负方向）。**此前 cross>0→sweep1 判反了**，穹顶被画成
                # 倒扣的碗（C_塔_04 塔顶对照真实截图暴露）。
                cross = dx * (apex[1] - start[1]) - dy * (apex[0] - start[0])
                sweep = 1 if cross < 0 else 0
                d = (f"M {start[0]},{start[1]} "
                     f"A {rx:.2f},{ry:.2f} 0 0,{sweep} {end[0]},{end[1]} Z")
                grad = _grad_fill(shape, x, y, bw, bh)
                if grad is not None:
                    yield grad[0]
                yield (
                    f'<path d="{d}" fill="{grad[1] if grad else fill}"'
                    f' stroke="{stroke}" stroke-width="{width}"{_stroke_attrs(shape)}{op}/>'
                )
                return
        # 顶点缺失时退回整椭圆（不应发生）
    if name.startswith("SCArc"):
        # SCArc 是开口弧（任意角度），保持逐点连线渲染。
        pts = _outline_points(shape)
        if len(pts) >= 2:
            d = "M " + " L ".join(f"{px},{py}" for px, py in pts)
            closed = pts[0] == pts[-1]
            if closed:
                d += " Z"
            yield (
                f'<path d="{d}" fill="{fill if closed else "none"}"'
                f' stroke="{stroke}" stroke-width="{width}"{_stroke_attrs(shape)}{op}/>'
            )
            return
        # 顶点缺失时退回整椭圆（不应发生）
    if name.startswith("Line"):
        # 不画箭头：全库 arrowType 仅 0（2180，=无箭头）与 4（23，语义不明），
        # 无 2/3；此前把 0 误判为有箭头，2180 条线段被误加箭头（用户要求移除；
        # 参考实现 hmi_extractor/sdff/render.py 亦不画箭头）。
        yield f'<line x1="{x0}" y1="{y0}" x2="{x1}" y2="{y1}" stroke="{stroke}" stroke-width="{width}"{_stroke_attrs(shape)}{op}/>'
    elif name.startswith("Ellipse"):
        grad = _grad_fill(shape, x, y, bw, bh)
        if grad is not None:
            yield grad[0]
        yield (
            f'<ellipse cx="{x + bw / 2}" cy="{y + bh / 2}" rx="{bw / 2}" ry="{bh / 2}"'
            f' fill="{grad[1] if grad is not None else fill}"'
            f' stroke="{stroke}" stroke-width="{width}"{_stroke_attrs(shape)}{op}/>'
        )
    elif name.startswith("DataLink"):
        # 整个位号框包成一个 <g>，让框和文字都可点——查看器靠 data-tag 绑交互。
        # data-tag 只出现在 <g> 上，不重复放到 <text>，否则计数自检会翻倍。
        field = tag.split(".", 1)[1] if tag and "." in tag else ""
        attrs = ' class="datalink"'
        if tag:
            attrs += f' data-tag="{html.escape(tag, quote=True)}"'
            if field:
                attrs += f' data-field="{html.escape(field, quote=True)}"'
        yield f"<g{attrs}>"
        if debug_datalink:
            yield (
                f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" fill="none"'
                f' stroke="{DATALINK_STROKE}" stroke-width="1" stroke-dasharray="3,2"/>'
            )
        base = tag.split(".", 1)[0] if tag else ""
        yield from _text_element(
            shape,
            (x, y, bw, bh),
            unit=(tag_units or {}).get(base, ""),
            blank_placeholder=blank_placeholder,
        )
        yield "</g>"
    elif name.startswith("AlmIcon"):
        # 红底白色报警块。数据里只有 strTag + bbox，红色块白话符号是运行期画的。
        # 面板位号状态（tag 以 _A 结尾）显示「?」，其余报警（LAH/LAL/PAL/XA…）显示「!」。
        symbol = "?" if (tag or "").endswith("_A") else "!"
        yield f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" fill="#ff0000"/>'
        yield (
            f'<text x="{x + bw / 2:.0f}" y="{y + (bh + min(bw, bh) - 3) / 2:.0f}"'
            f' font-size="{min(bw, bh) - 4}" text-anchor="middle" fill="#ffffff"'
            f' font-weight="bold" font-family="{DEFAULT_FONT}">{symbol}</text>'
        )
    elif name.startswith("Bar"):
        # 液位柱：白底 + 绿色液位段 + 黑边框。竖直柱绿段在底部。
        # 存在多段 lstFill（写入方=模板批量编辑器的渐变）时整柱按色带渲染，
        # 边框保留（参考 hmi_extractor 的写入/渲染自洽约定）。
        back = colorref(shape.get("backColor")) or "#ffffff"
        level = colorref(shape.get("fillColor")) or "#008000"
        edge = colorref(shape.get("edgeColor")) or "#000000"
        frac = shape.get("fillPercent")
        if isinstance(frac, (int, float)) and 0 < frac <= 1:
            frac = float(frac)
        elif isinstance(frac, (int, float)) and frac > 1:
            frac = float(frac) / 100.0
        else:
            frac = 0.35
        if _grad_bands(shape) is not None:
            grad = _grad_fill(shape, x, y, bw, bh)
            yield grad[0]
            gfill = grad[1]
        else:
            gfill = back
        yield f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" fill="{gfill}"{op}/>'
        if _grad_bands(shape) is None:
            if bh >= bw:  # 竖直：绿段贴着底部向上
                gh = bh * frac
                yield f'<rect x="{x}" y="{y + bh - gh:.0f}" width="{bw}" height="{gh:.0f}" fill="{level}"{op}/>'
            else:  # 水平：绿段从左向右
                gw = bw * frac
                yield f'<rect x="{x}" y="{y}" width="{gw:.0f}" height="{bh}" fill="{level}"{op}/>'
        yield f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" fill="none" stroke="{edge}" stroke-width="1"{op}/>'
    elif name.startswith(("Text", "Button")):
        if name.startswith("Button"):
            # 按钮底色在 backColor，标签在 caption。clrTextNm=0 是正常黑字——
            # 之前按白字画，浅底上几乎不可见（「备切」「空分大联锁」就这样丢的）。
            face = colorref(shape.get("backColor")) or "#d0d0d0"
            btn_stroke = stroke if stroke != "none" else "#000000"
            yield (
                f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}"'
                f' fill="{face}" stroke="{btn_stroke}"{op}/>'
            )
            yield from _text_element(shape, (x, y, bw, bh), tag, color="#000000")
        else:
            yield from _text_element(shape, (x, y, bw, bh), tag)
    elif name.startswith("Image"):
        # 嵌入位图：杭氧 logo 等。pic 数据头部有几个序字段，JPEG 从 FFD8 开始。
        pic = shape.get("pic")
        data = getattr(pic, "data", b"")
        jpeg = b""
        if isinstance(data, bytes):
            s = data.find(b"\xff\xd8")
            e = data.rfind(b"\xff\xd9")
            if 0 <= s < e:
                jpeg = data[s:e + 2]
        if jpeg:
            b64 = base64.b64encode(jpeg).decode("ascii")
            yield (
                f'<image x="{x}" y="{y}" width="{bw}" height="{bh}"'
                f' preserveAspectRatio="none" href="data:image/jpeg;base64,{b64}"/>'
            )
        else:
            yield (
                f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" fill="none"'
                f' stroke="#888" stroke-dasharray="6,3"/>'
            )
    elif name.startswith("RefTempl"):
        # 已在上方 box 检查前处理（posX/posY 无包围盒），此分支不会执行，保留占位
        return
    elif name.startswith("RoundRect"):
        # RoundRect 真实轮廓在 rawData.pPoint（16 个采样点，已含圆角；
        # 经真实 DCS 截图验证）。arCurve 是每顶点圆角参数（同 curveX/Y 语义），
        # pPoint 采样足够密时直接连线即圆角矩形。startX/endX 是垃圾数据。
        pts = _outline_points(shape)
        grad = _grad_fill(shape, x, y, bw, bh)
        if grad is not None:
            yield grad[0]
        gfill = grad[1] if grad is not None else fill
        if len(pts) >= 3:
            d = "M " + " L ".join(f"{px},{py}" for px, py in pts) + " Z"
            yield (
                f'<path d="{d}" fill="{gfill}"'
                f' stroke="{stroke}" stroke-width="{width}"{_stroke_attrs(shape)}{op}/>'
            )
            return
        # 轮廓缺失时退回包围盒矩形
        yield (
            f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" rx="4"'
            f' fill="{gfill}" stroke="{stroke}" stroke-width="{width}"{_stroke_attrs(shape)}{op}/>'
        )
    else:  # Rect / 其它带包围盒的
        grad = _grad_fill(shape, x, y, bw, bh)
        if grad is not None:
            yield grad[0]
        gfill = grad[1] if grad is not None else fill
        yield (
            f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}"'
            f' fill="{gfill}" stroke="{stroke}" stroke-width="{width}"{_stroke_attrs(shape)}{op}/>'
        )
def _embedded_panel(doc, x: float, y: float, ref_w: float, ref_h: float,
                    scale: str = "fit") -> tuple[list[str], float, float] | None:
    """内嵌位图 → **并排**面板（置于 ``(x, y)`` 右侧，按内容框自适应）。

    位图是模板的预览缩略图（156/183 个 SDFF 模板都带，多为 128×128 32bpp）。
    文件里**没有位置信息**，叠加在矢量图上必然错位，因此独立并排显示。

    ``scale``：
    - ``"fit"``（默认）等比缩放到内容框 ``ref_w×ref_h`` 内并居中，
      让光栅与矢量图视觉等大、便于逐项对照；放大上限 4 倍，避免过度模糊。
    - ``"original"`` 原始像素 1:1，保留缩略图真实尺寸。

    BMP 需 Pillow 转 PNG data URI（浏览器对 SVG 内 BMP 支持不稳）；无 Pillow 返回 None。

    返回 ``(SVG 元素, 面板右边界, 面板底边界)``；无可用位图返回 None。
    """
    try:
        from . import embedded as _emb
    except ImportError:  # 非包上下文
        from sdff import embedded as _emb

    items: list[tuple[int, int, str]] = []
    for _stream, _path, arr in _emb.iter_bitmaps(doc):
        bmp = _emb.bitmap_bytes(arr)
        if len(bmp) < 40:
            continue
        w = struct.unpack_from("<i", bmp, 18)[0]
        h = abs(struct.unpack_from("<i", bmp, 22)[0])
        if w <= 0 or h <= 0:
            continue
        uri = _emb.png_data_uri(bmp)
        if uri is None:
            continue
        items.append((w, h, uri))
    if not items:
        return None

    gap = 40
    elems: list[str] = []
    right = x
    cursor_y = y
    for w, h, uri in items:
        if scale == "original":
            factor = 1.0
            dw, dh = float(w), float(h)
        else:
            # 等比缩放到内容框内，最大 4 倍
            factor = min(ref_w / w if w else 1.0,
                         ref_h / h if h else 1.0, 4.0)
            factor = max(factor, 0.05)
            dw, dh = w * factor, h * factor
        px = x + gap + max(0.0, (ref_w - dw) / 2)
        py = cursor_y
        label = f"光栅 {w}×{h}"
        # 字号随内容宽度收缩，避免窄模板上标签溢出面板
        font_size = max(8.0, min(12.0, ref_w / 12))
        elems.append(
            f'<text x="{x + gap}" y="{py + 14}" font-size="{font_size:.1f}" fill="#666"'
            f' font-family="{DEFAULT_FONT}">{label}</text>'
        )
        elems.append(
            f'<image x="{px:.1f}" y="{py + 24:.1f}" width="{dw:.1f}" height="{dh:.1f}" href="{uri}"'
            f' preserveAspectRatio="xMinYMin meet"/>'
        )
        elems.append(
            f'<rect x="{px:.1f}" y="{py + 24:.1f}" width="{dw:.1f}" height="{dh:.1f}"'
            f' fill="none" stroke="#9a9a9a" stroke-width="1" stroke-dasharray="4,3"/>'
        )
        right = max(right, x + gap + ref_w)
        cursor_y = py + 24 + max(dh, ref_h) + 28
    return elems, right, cursor_y


def to_svg(
    doc,
    template=None,
    *,
    debug_datalink: bool = True,
    tag_units: dict | None = None,
    blank_placeholder: bool = False,
    pic_path: str | os.PathLike[str] | None = None,
    ref_template_dir: str | os.PathLike[str] | None = None,
    show_embedded: bool = True,
    embedded_scale: str = "fit",
) -> str:
    """一页 → SVG 字符串。
    `template` 是该页引用的背景模板 Document（``PageInfo.strTemplateName``）。
    **模板先画、本页后画**——30/31 页都引用"杭氧通用模板"，不合并会丢底部页签栏/LOG0。
    z-order 就是文档顺序，后绘制的盖先绘制的。
    `pic_path` 可选——.pic 文件路径，用于按 strTemplateName 自动搜模板文件（找不到时
    template 保持 None，不报错）。
    `ref_template_dir` 可选——UserTemplate 根目录（含 位号面板/、阀门/ 等子目录），
    用于按 RefTemplate 的 strRefTemplatePath 加载 .template 展开位号面板与阀门。
    目录内会递归收集 *.template，以文件名建索引。
    `show_embedded` 默认开启——把 Image 流的内嵌位图（模板预览缩略图）也画进 SVG；
    传 False 可仅隐藏渲染（不修改解析数据）。位图在文件里**没有位置信息**，
    统一置于内容包围盒右侧（并排，不叠加）；`embedded_scale` 控制尺寸：
    `"fit"`（默认）等比缩放到内容框内居中，`"original"` 原始像素 1:1。
    需 Pillow 转 PNG data URI（浏览器对 SVG 内 BMP 支持不稳），无 Pillow 时跳过。
    """
    # 渐变/网纹的 defs id 每次渲染从 1 重新编号：既避免跨次调用无限累加
    # （原实现 `g13_...`），也保证同一文档两次渲染输出完全一致。
    _grad_seq[0] = 0
    # 标记本次渲染的文档类型：.template 的面图元（含 backStyle=-2）按 VF 规则
    # 画 fore→back→fore 渐变；.pic 页面的同类图元是纯色块，不套渐变。
    _render_ctx["in_template"] = _is_template_doc(doc)
    if template is None:
        actual_path = pic_path or getattr(doc, "path", None)
        tpl_name = doc.page_info.get("strTemplateName", "")
        if tpl_name and actual_path:
            try:
                from pathlib import Path
                pic_dir = Path(actual_path).parent
                for root in [pic_dir, pic_dir.parent, pic_dir.parent.parent]:
                    matches = list(root.rglob(tpl_name))
                    if matches:
                        import sdff as _sdff
                        template = _sdff.load(str(matches[0]))
                        break
            except Exception:
                pass
    width = doc.page_info.get("docWidth")
    height = doc.page_info.get("docHeight")
    background = colorref(doc.page_info.get("backColor")) or DEFAULT_BACKGROUND
    # UserTemplate 未显式传入时，从 pic 路径自动推断：pic 通常位于 …/PIC/ 或
    # …/HMI/OA0/PIC/，UserTemplate 在同级或上级的 UserTemplate/ 目录。
    if ref_template_dir is None:
        auto_path = pic_path or getattr(doc, "path", None)
        if auto_path:
            from pathlib import Path as _P
            _base = _P(auto_path).parent
            for _root in (_base, _base.parent, _base.parent.parent, _base.parent.parent.parent):
                _ut = _root / "UserTemplate"
                if _ut.is_dir():
                    ref_template_dir = _ut
                    break
    # 收集 RefTemplate 需要的 .template 位号面板/阀门模板（按 文件名 建索引，带缓存）
    ref_bank = None
    if ref_template_dir:
        ref_bank = _get_ref_bank(ref_template_dir) or None
    body: list[str] = []
    # 内容包围盒（bbox + arPoint 顶点）。模板的 page_info 为空、内容坐标远离
    # 原点（实测 y≈7000），无页面尺寸时用它做 viewBox，否则 1920×960 画布外的
    # 内容全被裁掉——打开 SVG 是一片空白/纯底色。
    ex = [None, None, None, None]  # minx, miny, maxx, maxy

    def _track(shape: dict) -> None:
        pts: list[tuple[int, int]] = []
        b = bbox(shape)
        if b:
            pts += [(b[0], b[1]), (b[2], b[3])]
        a = shape.get("arPoint")
        if isinstance(a, Array):
            for i in range(len(a.data) // 8):
                pts.append(struct.unpack_from("<ii", a.data, i * 8))
        for x, y in pts:
            if ex[0] is None or x < ex[0]:
                ex[0] = x
            if ex[1] is None or y < ex[1]:
                ex[1] = y
            if ex[2] is None or x > ex[2]:
                ex[2] = x
            if ex[3] is None or y > ex[3]:
                ex[3] = y

    for source in (template, doc):
        if source is None:
            continue
        shapes = list(iter_shapes(source.shapes))
        # **不按 layer 排序**：z-order 就是文档顺序（后绘制的盖先绘制的）。
        # 反例：后备液氮贮存系统_充车泵_真空贮槽.pic 里 Rect10234（1154×583
        # 红蓝渐变大框）是文档第 0 个图元、layer=1；若按 layer 排序会被挪到最后，
        # 渐变块就盖住了整页全部内容（用户截图里「液氮真空贮槽」页被红蓝/白色
        # 大块遮住）。其余 157 个图元 layer=0，排序后顺序全乱。
        for shape in shapes:
            _track(shape)
            body.extend(
                emit(
                    shape,
                    debug_datalink=debug_datalink,
                    tag_units=tag_units,
                    blank_placeholder=blank_placeholder,
                    ref_template_bank=ref_bank,
                )
            )
    if width is None or height is None:
        # 无页面尺寸（模板）：viewBox = 内容包围盒 + 25px 边距
        if ex[0] is not None:
            pad = 25
            vx, vy = ex[0] - pad, ex[1] - pad
            vw, vh = ex[2] - ex[0] + 2 * pad, ex[3] - ex[1] + 2 * pad
        else:
            vx = vy = 0
            vw, vh = 1920, 960
        # 内嵌光栅并排在内容右侧，画布同步扩宽，避免与矢量图重叠
        if show_embedded and ex[0] is not None:
            panel = _embedded_panel(doc, vx + vw, vy,
                                    ex[2] - ex[0], ex[3] - ex[1], embedded_scale)
            if panel is not None:
                elems, right, bottom = panel
                body.extend(elems)
                vw = max(vw, right - vx + pad)
                vh = max(vh, bottom - vy + pad)
        width, height = vw, vh
        view = f"{vx} {vy} {vw} {vh}"
        bg = f'<rect x="{vx}" y="{vy}" width="{vw}" height="{vh}" fill="{background}"/>'
    else:
        # 页面模式（.pic）：内嵌光栅同样并排在右侧，扩展画布避免裁切
        if show_embedded and ex[0] is not None:
            panel = _embedded_panel(doc, width, 0,
                                    ex[2] - ex[0], ex[3] - ex[1], embedded_scale)
            if panel is not None:
                elems, right, bottom = panel
                body.extend(elems)
                width = max(width, right)
                height = max(height, bottom)
        view = f"0 0 {width} {height}"
        bg = f'<rect width="{width}" height="{height}" fill="{background}"/>'
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="{view}">',
        bg,
        *body,
        "</svg>",
    ]
    return "".join(parts)
def to_png(svg: str, path: str, width: int | None = None) -> None:
    """栅格化。需要可选依赖 `cairosvg`（`pip install "sdff-tools[render]"`）。"""
    try:
        import cairosvg
    except ImportError as exc:  # pragma: no cover - 取决于是否装了 extra
        raise RuntimeError(
            '栅格化需要 cairosvg：pip install "sdff-tools[render]"'
        ) from exc
    cairosvg.svg2png(bytestring=svg.encode("utf-8"), write_to=path, output_width=width)
def to_atlas(pages: list[tuple[str, str]], columns: int = 3, gap: int = 40) -> str:
    """把多页 SVG 拼成一张。`pages` = [(标题, 单页 SVG)]。
    用**嵌套 `<svg>`** 而不是 `<g transform>`：嵌套 svg 自带 `viewBox` 裁剪，
    单页内容不会溢出格子；`<g transform>` 没有裁剪，超出画布的图元会串到邻格。
    每格上方留一条标题带，所以格高 = 页高 + 标题带高。
    """
    if not pages:
        return '<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0"/>'
    label_h = 44
    cell_w, cell_h = 1920, 960
    columns = max(1, columns)
    rows = (len(pages) + columns - 1) // columns
    total_w = columns * cell_w + (columns + 1) * gap
    total_h = rows * (cell_h + label_h) + (rows + 1) * gap
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="{total_h}" '
        f'viewBox="0 0 {total_w} {total_h}">',
        f'<rect width="{total_w}" height="{total_h}" fill="#141414"/>',
    ]
    for index, (title, svg) in enumerate(pages):
        col, row = index % columns, index // columns
        x = gap + col * (cell_w + gap)
        y = gap + row * (cell_h + label_h + gap)
        parts.append(
            f'<text x="{x}" y="{y + 28}" font-size="26" fill="#7bd" font-weight="bold"'
            f' font-family="{DEFAULT_FONT}">{html.escape(title)}</text>'
        )
        inner = svg.split(">", 1)[1].rsplit("</svg>", 1)[0]
        parts.append(
            f'<svg x="{x}" y="{y + label_h}" width="{cell_w}" height="{cell_h}"'
            f' viewBox="0 0 {cell_w} {cell_h}">{inner}</svg>'
        )
        parts.append(
            f'<rect x="{x}" y="{y + label_h}" width="{cell_w}" height="{cell_h}"'
            ' fill="none" stroke="#333"/>'
        )
    parts.append("</svg>")
    return "".join(parts)
