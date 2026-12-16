# -*- coding: utf-8 -*-
"""模板处理工具：解析 / 应用内预览 / 改 4 个颜色字段 / 一键去3D化。

只处理 FONT / BACK / EDGE / FORE 四个颜色字段；内嵌光栅不显示、不修改。
「去3D化」= 把 backColor 与 foreColor 都设为白色，消除 VF 的
foreColor → backColor → foreColor 立体渐变，画面变平面。

文件列表支持按住左键拖动框选；右键菜单可批量「去3D化 / 按当前字段修改」，
批量结果统一输出到桌面「模板处理结果」文件夹并自动打开。

SDFF 支持写回；OLE2 仅解析与预览。
预览用 tkinter Canvas 重绘 SVG（sdff.preview），不依赖浏览器、不需要第三方库。
"""
from __future__ import annotations

import os
import sys
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk

# 打包成 exe 后 __file__ 指向 PyInstaller 的临时解压目录，
# 输出目录必须落在 exe 所在位置，否则退出即丢。
if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
    SRC = ROOT
else:
    # 源码在 src\ 下，输出目录仍落在工具根，与 exe 版共用同一处 output\
    SRC = Path(__file__).resolve().parent
    ROOT = SRC.parent
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _desktop_dir() -> Path:
    """真实桌面路径：SHGetFolderPathW（兼容 OneDrive 重定向），失败回退 ~/Desktop。"""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        # 0 = CSIDL_DESKTOP
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0, None, 0, buf) == 0:
            p = Path(buf.value)
            if p.is_dir():
                return p
    except Exception:
        pass
    return Path.home() / "Desktop"


#: 右键批量操作（去3D化 / 批量修改）统一输出到桌面上的这个文件夹
BATCH_OUTPUT_DIR = _desktop_dir() / "模板处理结果"

from sdff.preview import SvgPreview
from sdff.template_ops import (
    COLOR_FIELD_INFO,
    apply_color_fields,
    color_field_stats,
    load_template,
    process_template,
    render_template,
    template_summary,
)

# sdfx：纯标准库 SDFF 解析/导出器，逐字节复刻原厂 SDFF2XMLD.exe + SDFFD.dll。
# 用于「导出 XML」功能——输出 SDFF 原始结构，并额外支持 OLE2 容器。
# 缺失时导出功能降级为提示，不影响其它功能。
try:
    from sdfx import container as sdfx_container
    from sdfx import xml_writer as sdfx_xml
    SDFX_OK = True
except Exception as _sdfx_err:      # pragma: no cover - 仅在包缺失时触发
    sdfx_container = None
    sdfx_xml = None
    SDFX_OK = False
    _SDFX_ERR = _sdfx_err
else:
    _SDFX_ERR = None

SUPPORTED = {".template"}
DEFAULT_ON = {"backColor", "edgeColor", "foreColor"}
FIELD_ROWS = 5

# ---------- Notion Style 设计令牌 ----------
BG          = "#f7f6f3"   # 主背景：暖白
BG_PANEL    = "#ffffff"   # 卡片/面板：纯白
BG_SUBTLE   = "#f1efec"   # 按钮常态底色：比卡片白稍暗，才看得出是按钮
BG_HOVER    = "#e4e1dc"   # 块高亮：悬停（比常态更深）
BG_ACTIVE   = "#d6d2cb"   # 块高亮：按下
BORDER      = "#d6d3cd"   # 控件描边：明显灰，保证按钮边界可见
BORDER_SOFT = "#ebebeb"   # 卡片细分隔线
TEXT        = "#37352f"   # 主文字
TEXT_MUTED  = "#787774"   # 次要文字
TEXT_FAINT  = "#9b9a97"   # 辅助文字
ACCENT      = "#2eaadc"   # Notion 蓝，仅用于选中态与输入聚焦
SELECT_BG   = "#e8e7e3"   # 列表选中：淡灰（避免高饱和色块）
PRIMARY_BG  = "#37352f"   # 主按钮：深墨色实心
PRIMARY_FG  = "#ffffff"   # 主按钮文字
OK          = "#2e7d32"
WARN        = "#b45309"
DANGER      = "#e03e3e"

# 系统字体栈：跨平台一致；ttk 不一定支持 tuple fallback，所以只取首项
UI_FAMILY       = "Segoe UI"
MONO_FAMILY     = "Consolas"
UI_FONT         = (UI_FAMILY, 9)
UI_FONT_SM      = (UI_FAMILY, 8)
UI_FONT_LG      = (UI_FAMILY, 13)
UI_FONT_TITLE   = (UI_FAMILY, 14, "bold")
UI_FONT_BOLD    = (UI_FAMILY, 9, "bold")
MONO_FONT       = (MONO_FAMILY, 9)
MONO_FONT_SM    = (MONO_FAMILY, 8)


# ============================================================
# 卡片容器：用两层 tk.Frame 模拟 1px 边框 + 圆角阴影的 Notion 卡片。
#   - 外层 1px = BORDER
#   - 内层 BG_PANEL 内容区
# 不用 ttk 的原因是 clam 在 Windows 上的 frame 边框不可控，
# 而我们只要 1px 灰线，自己用 Frame 反而最稳。
# ============================================================
def make_card(parent, padx: int = 0, pady: int = 0):
    """返回 (border_frame, body_frame)。"""
    border = tk.Frame(parent, bg=BORDER, bd=0)
    body = tk.Frame(border, bg=BG_PANEL, bd=0)
    body.pack(fill="both", expand=True, padx=1, pady=1)
    if padx or pady:
        body.pack_propagate(False)  # 由调用方控制尺寸
        body.configure(padx=padx, pady=pady)  # 仅作为视觉提示，实际间隔由子组件控制
    return border, body


def apply_ttk_style(root: tk.Tk):
    """一次性配置所有 ttk 样式。clam 基底，完全无渐变。"""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    # Frame / Label 基底
    style.configure("TFrame", background=BG)
    style.configure("Plain.TFrame", background=BG)
    style.configure("Card.TFrame", background=BG_PANEL)

    # 文字
    style.configure("Title.TLabel", background=BG, foreground=TEXT, font=UI_FONT_TITLE)
    style.configure("Subtitle.TLabel", background=BG, foreground=TEXT_MUTED, font=UI_FONT)
    style.configure("Section.TLabel", background=BG_PANEL, foreground=TEXT, font=UI_FONT_BOLD)
    style.configure("Field.TLabel", background=BG_PANEL, foreground=TEXT, font=UI_FONT)
    style.configure("Muted.TLabel", background=BG_PANEL, foreground=TEXT_MUTED, font=UI_FONT)
    style.configure("Mono.TLabel", background=BG_PANEL, foreground=TEXT, font=MONO_FONT)
    style.configure("MonoMuted.TLabel", background=BG_PANEL, foreground=TEXT_MUTED, font=MONO_FONT_SM)
    style.configure("Header.TLabel", background=BG_PANEL, foreground=TEXT_FAINT, font=UI_FONT_SM)
    style.configure("Status.TLabel", background=BG_PANEL, foreground=TEXT_MUTED,
                    font=UI_FONT_SM, padding=(10, 8, 10, 8))

    # 按钮：常态用浅灰底 + 明确描边，与白色卡片拉开层次；hover/按下再加深
    btn_kwargs = dict(
        background=BG_SUBTLE, foreground=TEXT,
        bordercolor=BORDER, borderwidth=1,
        focusthickness=0, focuscolor=BG_SUBTLE,
        relief="flat", padding=(12, 5),
        font=UI_FONT,
    )
    style.configure("Plain.TButton", **btn_kwargs)
    style.configure("Primary.TButton", **btn_kwargs)
    # 主按钮：深墨实心，白字，一眼看出是主操作
    style.configure("Primary.TButton",
                    background=PRIMARY_BG, foreground=PRIMARY_FG,
                    bordercolor=PRIMARY_BG,
                    font=(UI_FAMILY, 9, "bold"))
    style.map("Plain.TButton",
              background=[("active", BG_HOVER), ("pressed", BG_ACTIVE),
                          ("disabled", BG_SUBTLE)],
              foreground=[("disabled", TEXT_FAINT)],
              bordercolor=[("active", TEXT_MUTED), ("pressed", TEXT),
                           ("!focus", BORDER), ("focus", BORDER)])
    style.map("Primary.TButton",
              background=[("active", "#4a4741"), ("pressed", "#24221e"),
                          ("disabled", BG_SUBTLE)],
              foreground=[("disabled", TEXT_FAINT)],
              bordercolor=[("disabled", BORDER), ("!disabled", PRIMARY_BG)])

    # 去3D化锁定态：底色变灰，边框变深，像按下去的样子
    style.configure("ToggleLocked.TButton",
                    background=BG_ACTIVE, foreground=TEXT,
                    bordercolor=TEXT, borderwidth=1,
                    focusthickness=0, focuscolor=BG_ACTIVE,
                    relief="flat", padding=(12, 5),
                    font=(UI_FAMILY, 9, "bold"))

    # 输入框：浅底 + 灰框，和白色卡片区分
    style.configure("Plain.TEntry",
                    fieldbackground=BG_SUBTLE, foreground=TEXT,
                    bordercolor=BORDER, borderwidth=1, relief="flat",
                    insertcolor=TEXT, padding=(6, 4, 6, 4),
                    font=UI_FONT)
    style.map("Plain.TEntry",
              bordercolor=[("focus", ACCENT), ("!focus", BORDER)],
              fieldbackground=[("focus", BG_PANEL), ("!focus", BG_SUBTLE),
                               ("disabled", BG)])

    # 复选框：去掉方框阴影，淡化背景
    style.configure("Plain.TCheckbutton",
                    background=BG_PANEL, foreground=TEXT,
                    focuscolor=BG_PANEL, borderwidth=0, relief="flat",
                    indicatorcolor=BG_PANEL, indicatordiameter=14,
                    padding=(0, 2, 0, 2), font=UI_FONT)
    style.map("Plain.TCheckbutton",
              background=[("active", BG_PANEL), ("pressed", BG_PANEL)],
              foreground=[("disabled", TEXT_FAINT)],
              indicatorcolor=[("selected", TEXT), ("!selected", BORDER)])

    # 滚动条
    style.configure("Plain.Vertical.TScrollbar",
                    background=BG_PANEL, troughcolor=BG,
                    bordercolor=BORDER, arrowcolor=TEXT_MUTED,
                    gripcount=0, relief="flat", borderwidth=1)


class ToolTip:
    """Notion 风格 tooltip：白底淡边框，无大阴影。"""

    def __init__(self, widget: tk.Widget, text: str, delay: int = 400):
        self.widget = widget
        self.text = text
        self.delay = delay
        self._after_id = None
        self._win: tk.Toplevel | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None):
        self._cancel()
        self._after_id = self.widget.after(self.delay, self._show)

    def _cancel(self):
        if self._after_id:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _show(self):
        if self._win is not None or not self.text:
            return
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 8
        win = tk.Toplevel(self.widget)
        win.wm_overrideredirect(True)
        win.wm_geometry(f"+{x}+{y}")
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        tk.Label(win, text=self.text, justify="left",
                 background=BG_PANEL, foreground=TEXT,
                 borderwidth=1, relief="solid",
                 highlightbackground=BORDER, highlightthickness=1,
                 wraplength=280, font=UI_FONT,
                 padx=10, pady=6).pack()
        self._win = win

    def _hide(self, _event=None):
        self._cancel()
        if self._win is not None:
            self._win.destroy()
            self._win = None


class TemplateProcessor:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("模板处理工具")
        self.root.geometry("1240x780")
        self.root.minsize(1020, 640)
        self.root.configure(background=BG)
        self.paths: list[Path] = []
        self.current: Path | None = None
        self.current_fmt = ""
        #: 当前模板的已解析 Document（原始副本，未应用任何颜色覆盖）。
        #: ``_draw_preview`` 每次从这里 deepcopy 一份再 ``apply_color_fields``，
        #: 避免重复 ``load_template`` 解析。
        self.current_doc = None
        self.field_vars: dict[str, dict] = {}
        self._tooltips: list[ToolTip] = []
        self._row_widgets: list[tk.Widget] = []
        self._preview_job = None
        #: 去3D化锁定状态：True 时 BACK 与 FORE 联动，同值同色，默认白色
        self._flatten_locked = False
        #: 框选状态：锚点行 / 是否正在拖动框选
        self._marquee_anchor = -1
        self._marquee_dragging = False
        #: 锁定前 BACK / FORE 的原始值，解锁时恢复
        self._flatten_backup: dict[str, str] = {}
        #: 去罗马化按钮的 widget 引用（需要动态切换外观）
        self._btn_flat: ttk.Button | None = None
        self.output_dir = tk.StringVar(value=str(ROOT / "output" / "template_processed"))
        apply_ttk_style(root)
        self._build()
        self._static_tip_count = len(self._tooltips)

    def _tip(self, widget: tk.Widget, text: str) -> None:
        self._tooltips.append(ToolTip(widget, text))

    # ---------------- 布局 ----------------
    def _build(self):
        outer = ttk.Frame(self.root, style="Plain.TFrame", padding=(16, 14, 16, 12))
        outer.pack(fill="both", expand=True)

        # ---- 顶部条：标题 + 副标题 ----
        header = ttk.Frame(outer, style="Plain.TFrame")
        header.pack(fill="x", pady=(0, 12))
        ttk.Label(header, text="模板处理工具", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text="颜色 / 去3D化 / 应用并另存",
                  style="Subtitle.TLabel").pack(side="left", padx=(10, 0))

        # ---- 主体三栏：左 / 中 / 右 ----
        body = ttk.Frame(outer, style="Plain.TFrame")
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, minsize=232)
        body.columnconfigure(1, weight=1)
        body.columnconfigure(2, minsize=384)
        body.rowconfigure(0, weight=1)

        self._build_left(body)
        self._build_center(body)
        self._build_right(body)

        # ---- 底部：输出目录 + 日志卡片 ----
        bottom = ttk.Frame(outer, style="Plain.TFrame")
        bottom.pack(fill="x", pady=(12, 0))
        ttk.Label(bottom, text="输出目录", style="Subtitle.TLabel").pack(side="left")
        entry_out = ttk.Entry(bottom, textvariable=self.output_dir, style="Plain.TEntry")
        entry_out.pack(side="left", fill="x", expand=True, padx=(8, 6))
        btn_pick = ttk.Button(bottom, text="…", style="Plain.TButton", width=3,
                              command=self._choose_output)
        btn_pick.pack(side="left")
        self._tip(entry_out, "处理结果保存位置，源文件不会被覆盖")
        self._tip(btn_pick, "选择输出目录")

        log_border, log_body = make_card(outer)
        log_border.pack(fill="x", pady=(8, 0))
        self.log = tk.Text(log_body, height=5, wrap="word", font=MONO_FONT,
                           borderwidth=0, relief="flat", highlightthickness=0,
                           background=BG_PANEL, foreground=TEXT,
                           padx=12, pady=10, state="disabled")
        self.log.tag_configure("muted", foreground=TEXT_MUTED)
        self.log.tag_configure("ok", foreground=OK)
        self.log.tag_configure("warn", foreground=WARN)
        self.log.tag_configure("err", foreground=DANGER)
        self.log.pack(fill="both", expand=True)

    # ---------------- 左：文件 ----------------
    def _build_left(self, parent):
        border, left = make_card(parent)
        border.grid(row=0, column=0, sticky="nsw", padx=(0, 12))
        # 内层 padding
        left.configure(padx=12, pady=10)

        # 顶部按钮组：三等分
        bar = ttk.Frame(left, style="Card.TFrame")
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        bar.columnconfigure(0, weight=1)
        bar.columnconfigure(1, weight=1)
        bar.columnconfigure(2, weight=1)
        btn_add = ttk.Button(bar, text="添加文件", style="Plain.TButton",
                             command=self._add_files)
        btn_add.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        btn_dir = ttk.Button(bar, text="添加目录", style="Plain.TButton",
                             command=self._add_dir)
        btn_dir.grid(row=0, column=1, sticky="ew", padx=4)
        btn_clear = ttk.Button(bar, text="清空", style="Plain.TButton",
                               command=self._clear)
        btn_clear.grid(row=0, column=2, sticky="ew", padx=(4, 0))
        self._tip(btn_add, "选择一个或多个 .template 文件")
        self._tip(btn_dir, "递归载入某个目录下所有 .template")
        self._tip(btn_clear, "清空列表与预览")

        # 文件列表：卡片内，无自己的边框
        list_holder = ttk.Frame(left, style="Card.TFrame")
        list_holder.grid(row=1, column=0, sticky="nsew")
        left.rowconfigure(1, weight=1)

        self.listbox = tk.Listbox(list_holder,
                                  activestyle="none",
                                  exportselection=False,
                                  selectmode=tk.EXTENDED,
                                  font=UI_FONT,
                                  borderwidth=0, relief="flat",
                                  highlightthickness=0,
                                  background=BG_PANEL,
                                  foreground=TEXT,
                                  selectbackground=SELECT_BG,
                                  selectforeground=TEXT)
        self.listbox.pack(fill="both", expand=True, padx=2, pady=2)
        self.listbox.bind("<<ListboxSelect>>", self._selected)
        # 右键弹出上下文菜单（批量去3D化 / 批量修改）
        self.listbox.bind("<Button-3>", self._on_right_click)
        # 按住左键拖动框选：按下记录锚点，拖动实时框选，松开收尾
        self.listbox.bind("<Button-1>", self._marquee_start, add="+")
        self.listbox.bind("<B1-Motion>", self._marquee_drag, add="+")
        self.listbox.bind("<ButtonRelease-1>", self._marquee_end, add="+")

        self.status = ttk.Label(left, text="尚未选择模板",
                                style="Status.TLabel", wraplength=200,
                                anchor="w", justify="left")
        self.status.grid(row=2, column=0, sticky="ew", pady=(8, 0))

    # ---------------- 中：预览 ----------------
    def _build_center(self, parent):
        border, center = make_card(parent)
        border.grid(row=0, column=1, sticky="nsew", padx=(0, 12))
        center.rowconfigure(0, weight=1)
        center.columnconfigure(0, weight=1)
        # 画布占满内层；卡片自身的 1px 边框即视觉边界，不再叠 highlight
        self.canvas = tk.Canvas(center, bg=BG_PANEL, bd=0, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=1, pady=1)
        self.preview = SvgPreview(self.canvas)
        self.preview.show_message("点击左侧文件查看预览")

    # ---------------- 右：字段 ----------------
    def _build_right(self, parent):
        border, right = make_card(parent)
        border.grid(row=0, column=2, sticky="nse")
        right.configure(padx=14, pady=12)
        right.columnconfigure(0, weight=1)

        ttk.Label(right, text="颜色字段", style="Section.TLabel").grid(
            row=0, column=0, sticky="ew")

        self.table = ttk.Frame(right, style="Card.TFrame")
        self.table.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self.table.columnconfigure(0, minsize=22)
        self.table.columnconfigure(1, minsize=92)
        self.table.columnconfigure(2, minsize=104)
        self.table.columnconfigure(3, minsize=86)
        self.table.columnconfigure(4, minsize=22)

        headers = ("", "字段", "当前值", "新颜色", "")
        for col, text in enumerate(headers):
            ttk.Label(self.table, text=text, style="Header.TLabel",
                      anchor="w").grid(
                row=0, column=col, sticky="ew",
                padx=(0 if col in (0, 4) else 0, 0), pady=(0, 6))
        for row in range(1, FIELD_ROWS + 1):
            self.table.rowconfigure(row, minsize=30)
        self._show_placeholder()

        # 主操作按钮：去3D化 / 应用并另存（预览是自动的，不再给按钮）
        btns = ttk.Frame(right, style="Card.TFrame")
        btns.grid(row=2, column=0, sticky="ew", pady=(18, 0))
        btns.columnconfigure(0, weight=1)
        btns.columnconfigure(1, weight=1)
        self._btn_flat = ttk.Button(btns, text="去3D化", style="Plain.TButton",
                                    command=self._flatten)
        self._btn_flat.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        btn_apply = ttk.Button(btns, text="应用并另存", style="Primary.TButton",
                               command=self._process)
        btn_apply.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self._tip(self._btn_flat, "锁定 backColor 与 foreColor 联动为白色\n再次点击解锁恢复原值")
        self._tip(btn_apply, "按当前勾选的颜色字段另存副本，原文件不动")

        # 次行：缩略图同步开关
        #   .template 内嵌 Image 流（128×128 BMP）就是 VF 预览用的缩略图。
        #   只改 Shape 颜色的话，缩略图仍是旧样子。实测：
        #     · 删掉 Image 流 → VF 里没有缩略图（不可用）
        #     · 像素拍平     → 近似，细节不符
        #     · 按改后画面重渲染 → 与画面完全一致（采用）
        self.sync_thumb = tk.BooleanVar(value=True)
        thumb_row = ttk.Frame(right, style="Card.TFrame")
        thumb_row.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        chk_thumb = ttk.Checkbutton(
            thumb_row, text="同步更新缩略图（与改后画面一致）",
            variable=self.sync_thumb, style="Plain.TCheckbutton",
        )
        chk_thumb.pack(anchor="w")
        self._tip(
            chk_thumb,
            "勾选：按修改后的画面重新渲染缩略图，导入 VF 后预览一致\n"
            "不勾选：保留原缩略图（VF 预览仍是旧颜色）")

        # 再下行：打开输出文件夹（跟随底部「输出目录」）
        btns2 = ttk.Frame(right, style="Card.TFrame")
        btns2.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        btns2.columnconfigure(0, weight=1)
        btn_open = ttk.Button(btns2, text="打开文件夹", style="Plain.TButton",
                              command=self._open_output_dir)
        btn_open.grid(row=0, column=0, sticky="ew")
        self._tip(btn_open, "在资源管理器中打开当前输出目录")

        # ---- 最下方：导出 XML（调用官方 SDFF2XML 工具）----
        # 官方 SDFF2XMLD.exe 是 VisualField 同源的解析程序，能输出完整的
        # SDFF 原始结构（DocInfo / PageInfo / Image / Shape / Tag / Text），
        # 包括自研解析器尚未覆盖的字段。用它做「原始结构导出」的兜底。
        sep = ttk.Separator(right, orient="horizontal")
        sep.grid(row=5, column=0, sticky="ew", pady=(14, 10))

        ttk.Label(right, text="导出 XML", style="Section.TLabel").grid(
            row=6, column=0, sticky="ew")

        btns3 = ttk.Frame(right, style="Card.TFrame")
        btns3.grid(row=7, column=0, sticky="ew", pady=(8, 0))
        btns3.columnconfigure(0, weight=1)
        self._btn_export_xml = ttk.Button(
            btns3, text="导出为 XML", style="Plain.TButton",
            command=self._export_xml)
        self._btn_export_xml.grid(row=0, column=0, sticky="ew")
        self._tip(
            self._btn_export_xml,
            "调用官方 SDFF2XML 工具，把当前模板的完整 SDFF 结构导出为 XML\n"
            "输出到「输出目录/XML/」，含 Shape/Tag/Text 全部原始字段")

        lbl_hint = ttk.Label(
            right, text="原始结构 · 与 VisualField 同源解析",
            style="Subtitle.TLabel", wraplength=350, justify="left")
        lbl_hint.grid(row=8, column=0, sticky="ew", pady=(4, 0))

    # ---------------- 日志 ----------------
    def _append_log(self, text: str):
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n", ("muted",))
        self.log.see("end")
        self.log.configure(state="disabled")

    # ---------------- 文件 ----------------
    def _add_files(self):
        chosen = filedialog.askopenfilenames(title="选择 .template 文件",
                                             filetypes=[("模板文件", "*.template"), ("所有文件", "*.*")])
        self._add_paths(Path(p) for p in chosen)

    def _add_dir(self):
        chosen = filedialog.askdirectory(title="选择含 .template 文件的目录")
        if chosen:
            self._add_paths(Path(chosen).rglob("*.template"))

    def _add_paths(self, paths):
        known = {str(p.resolve()).casefold() for p in self.paths}
        added = 0
        for path in paths:
            if path.is_file() and path.suffix.lower() in SUPPORTED and str(path.resolve()).casefold() not in known:
                self.paths.append(path)
                known.add(str(path.resolve()).casefold())
                self.listbox.insert("end", path.name)
                added += 1
        self.status.config(text=f"已载入 {len(self.paths)} 个（新增 {added}）")
        if added:
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(len(self.paths) - added)
            self._selected()

    def _clear(self):
        self.paths.clear()
        self.listbox.delete(0, "end")
        self.current = None
        self.current_fmt = ""
        self.current_doc = None
        # 清空时重置去3D化锁定
        if self._flatten_locked:
            self._flatten_locked = False
            self._flatten_backup.clear()
            if self._btn_flat is not None:
                self._btn_flat.configure(style="Plain.TButton")
        self.status.config(text="尚未选择模板")
        self._render_field_rows({})
        self.preview.show_message("点击左侧文件查看预览")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    # ---------------- 选择与解析 ----------------
    def _selected(self, _event=None):
        selection = self.listbox.curselection()
        if not selection:
            return
        self.current = self.paths[selection[0]]
        # 切换模板时重置去3D化锁定（新模板原始值不同，旧备份无意义）
        if self._flatten_locked:
            self._flatten_locked = False
            self._flatten_backup.clear()
            if self._btn_flat is not None:
                self._btn_flat.configure(style="Plain.TButton")
        self.status.config(text=f"{self.current.parent.name} / {self.current.name}")
        try:
            doc, fmt = load_template(self.current)
            # 缓存原始 doc；_draw_preview 用 deepcopy 取工作副本（避免重复解析）
            self.current_doc = doc
            self.current_fmt = fmt
            summary = template_summary(doc, fmt)
            stats = color_field_stats(doc)
            self._append_log(
                f"文件：{self.current}\n格式：{fmt}\n图元数：{summary['shape_count']}")
            self._render_field_rows(stats)
            self._draw_preview()
        except Exception as exc:
            self.current_doc = None
            self.current_fmt = ""
            self._render_field_rows({})
            self._append_log(f"文件：{self.current}\n解析失败：{exc}")
            self.preview.show_message(f"解析失败\n{exc}")

    # ---------------- 颜色字段 ----------------
    def _clear_rows(self):
        for widget in self._row_widgets:
            widget.destroy()
        self._row_widgets.clear()
        del self._tooltips[self._static_tip_count:]

    def _show_placeholder(self):
        label = ttk.Label(self.table, text="选择左侧文件后显示字段",
                          style="Muted.TLabel")
        label.grid(row=1, column=0, columnspan=5, sticky="w", pady=8)
        self._row_widgets.append(label)

    def _render_field_rows(self, stats: dict):
        self._clear_rows()
        self.field_vars.clear()
        if not stats:
            self._show_placeholder()
            return

        fields = [(f, COLOR_FIELD_INFO[f]) for f in COLOR_FIELD_INFO if f in stats]
        for index, (field, desc) in enumerate(fields):
            info = stats[field]
            top_value, top_count = info["values"][0]
            checked = tk.BooleanVar(value=field in DEFAULT_ON)
            value_var = tk.StringVar(value=top_value if top_value.startswith("#") else "#ffffff")
            row = index + 1

            box = ttk.Checkbutton(self.table, variable=checked, style="Plain.TCheckbutton",
                                  command=self._schedule_preview)
            box.grid(row=row, column=0, sticky="w", pady=3)
            name = ttk.Label(self.table, text=field, style="Mono.TLabel", anchor="w")
            name.grid(row=row, column=1, sticky="ew", padx=(0, 10), pady=3)
            current = ttk.Label(self.table, text=f"{top_value} ×{top_count}",
                                style="MonoMuted.TLabel", anchor="w")
            current.grid(row=row, column=2, sticky="ew", padx=(0, 10), pady=3)
            entry = ttk.Entry(self.table, textvariable=value_var, width=8,
                              style="Plain.TEntry")
            entry.grid(row=row, column=3, sticky="w", padx=(0, 10), pady=3)
            swatch = tk.Label(self.table, width=2, relief="solid", borderwidth=1,
                              background=top_value if top_value.startswith("#") else "#ffffff")
            swatch.grid(row=row, column=4, sticky="w", pady=3)
            swatch.bind("<Button-1>", lambda _e, v=value_var, s=swatch: self._pick_color(v, s))
            self._tip(name, f"{field} — {desc}")
            self._tip(swatch, "点击选择颜色")
            self._row_widgets.extend([box, name, current, entry, swatch])

            def _sync(*_a, v=value_var, s=swatch, field_name=field):
                color = v.get().strip()
                if len(color) == 7 and color.startswith("#"):
                    try:
                        s.configure(background=color)
                    except tk.TclError:
                        pass
                # 去3D化锁定：BACK ↔ FORE 联动
                if self._flatten_locked and field_name in ("backColor", "foreColor"):
                    other = "foreColor" if field_name == "backColor" else "backColor"
                    other_widgets = self.field_vars.get(other)
                    if other_widgets and other_widgets["value"].get().strip() != color:
                        other_widgets["value"].set(color)
                self._schedule_preview()
            value_var.trace_add("write", _sync)

            self.field_vars[field] = {"checked": checked, "value": value_var}

    def _pick_color(self, value_var: tk.StringVar, swatch: tk.Label):
        initial = value_var.get().strip() or "#ffffff"
        chosen = colorchooser.askcolor(color=initial, title="选择颜色")
        if chosen and chosen[1]:
            value_var.set(chosen[1])
            swatch.configure(background=chosen[1])

    def _preview_colors(self) -> dict[str, str]:
        """预览用：只取勾选且格式合法的字段，非法值直接跳过。"""
        colors = {}
        for field, widgets in self.field_vars.items():
            if not widgets["checked"].get():
                continue
            value = widgets["value"].get().strip()
            if len(value) == 7 and value.startswith("#"):
                colors[field] = value
        return colors

    def _collect_colors(self) -> dict[str, str]:
        colors = {}
        for field, widgets in self.field_vars.items():
            if not widgets["checked"].get():
                continue
            value = widgets["value"].get().strip()
            if len(value) != 7 or not value.startswith("#"):
                raise ValueError(f"{field} 的颜色格式须为 #RRGGBB，当前为「{value}」")
            colors[field] = value
        if not colors:
            raise ValueError("至少勾选一个要修改的颜色字段。")
        return colors

    def _flatten(self):
        """去3D化 toggle：点击锁定 BACK+FORE 联动（默认白色），再次点击解锁恢复。"""
        if not self.field_vars:
            messagebox.showinfo("提示", "请先选择一个模板。")
            return
        if self._flatten_locked:
            self._unlock_flatten()
        else:
            self._lock_flatten()

    def _lock_flatten(self):
        """锁定：记录原始值 → 勾选 + 白色 → 按钮变按下去的样子。"""
        self._flatten_locked = True
        for field in ("backColor", "foreColor"):
            widgets = self.field_vars.get(field)
            if widgets:
                # 记录原始值
                self._flatten_backup[field] = widgets["value"].get().strip()
                widgets["checked"].set(True)
                widgets["value"].set("#ffffff")
        if self._btn_flat is not None:
            self._btn_flat.configure(style="ToggleLocked.TButton")
        self._append_log("去3D化：已锁定 backColor / foreColor → #ffffff（联动模式）")
        self._draw_preview()

    def _unlock_flatten(self):
        """解锁：恢复原始值 → 按钮恢复正常样式。"""
        self._flatten_locked = False
        for field in ("backColor", "foreColor"):
            widgets = self.field_vars.get(field)
            if widgets:
                original = self._flatten_backup.get(field, "#ffffff")
                widgets["value"].set(original)
        self._flatten_backup.clear()
        if self._btn_flat is not None:
            self._btn_flat.configure(style="Plain.TButton")
        self._append_log("去3D化：已解锁，backColor / foreColor 恢复原值")
        self._draw_preview()

    # ---------------- 框选 ----------------
    def _marquee_start(self, event):
        """左键按下：记录框选起点（列表行号与像素 y），尚未开始拖动。"""
        self._marquee_anchor = self.listbox.nearest(event.y)
        self._marquee_dragging = False

    def _marquee_drag(self, event):
        """拖动中：从锚点行到当前行做连续框选；一旦真正拖动即接管网选。"""
        if self._marquee_anchor < 0:
            return
        current = self.listbox.nearest(event.y)
        if not self._marquee_dragging:
            # 鼠标移动跨行才算框选，普通点击仍走 tk 原生单选逻辑
            if current == self._marquee_anchor:
                return
            self._marquee_dragging = True
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_anchor(self._marquee_anchor)
        lo, hi = sorted((self._marquee_anchor, current))
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(lo, hi)
        self.listbox.activate(current)
        # 让最近一次选择可见（自动滚动）
        self.listbox.see(current)

    def _marquee_end(self, _event):
        """松开左键：框选结束，触发一次 <<ListboxSelect>> 通知预览刷新。"""
        if self._marquee_dragging:
            self._marquee_dragging = False
            self.listbox.event_generate("<<ListboxSelect>>")

    def _on_right_click(self, event):
        """右键点击：若点中的项不在已选范围则单选它 → 弹出批量操作菜单。"""
        index = self.listbox.nearest(event.y)
        if index < 0 or index >= self.listbox.size():
            return
        # 若右键点中的项不在已选中范围，清空原选中只选这一项
        selected = set(self.listbox.curselection())
        if index not in selected:
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(index)
        self.listbox.activate(index)
        # 弹出菜单
        # 注意：tk.Menu 不支持 highlightthickness/bd 等参数，传了会 TclError，
        # 且 windowed exe 下异常被静默吞掉 → 表现为「右键没反应」。
        menu = tk.Menu(self.root, tearoff=0,
                       background=BG_PANEL, foreground=TEXT,
                       activebackground=BG_HOVER, activeforeground=TEXT,
                       borderwidth=1, relief="solid",
                       font=UI_FONT, activeborderwidth=0)
        count = len(self.listbox.curselection())
        menu.add_command(label=f"批量去3D化（{count} 个文件）", command=self._batch_flatten)
        menu.add_command(label=f"按当前字段批量修改（{count} 个文件）", command=self._batch_apply)
        menu.add_separator()
        menu.add_command(label="打开输出文件夹", command=lambda: self._open_batch_dir())
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _open_batch_dir(self, target: Path | None = None):
        """打开批量输出文件夹（默认取可写目录，不存在则先创建）。"""
        directory = target if target is not None else self._resolve_batch_dir()
        if directory is None:
            messagebox.showerror("打开失败", "找不到可写的输出目录。")
            return
        try:
            directory.mkdir(parents=True, exist_ok=True)
            os.startfile(directory)  # noqa: P104 - Windows only
        except Exception as exc:
            messagebox.showerror("打开失败", f"无法打开输出文件夹：\n{directory}\n\n{exc}")

    def _batch_flatten(self):
        """批量去3D化：选中文件 backColor/foreColor → #ffffff，输出到桌面文件夹。"""
        selection = self.listbox.curselection()
        if not selection:
            messagebox.showinfo("提示", "请先选择要处理的文件。")
            return
        self._batch_run({"backColor": "#ffffff", "foreColor": "#ffffff"},
                        title="批量去3D化")

    def _batch_apply(self):
        """按右侧字段表当前勾选与颜色值批量修改选中文件，输出到桌面文件夹。"""
        try:
            colors = self._collect_colors()
        except Exception as exc:
            messagebox.showerror("颜色参数错误", str(exc))
            return
        self._batch_run(colors, title="批量修改")

    def _batch_run(self, colors: dict[str, str], title: str):
        """批量处理公共流程：逐个 process_template → 汇总日志 + 弹窗 + 打开输出目录。"""
        selection = self.listbox.curselection()
        if not selection:
            messagebox.showinfo("提示", "请先选择要处理的文件。")
            return
        targets = [self.paths[i] for i in selection]

        # 输出目录：桌面「模板处理结果」优先；不可写时回退到程序目录 / 临时目录。
        out_dir = self._resolve_batch_dir()
        if out_dir is None:
            messagebox.showerror(
                "无法创建输出目录",
                "以下位置都无法写入：\n"
                f"  1. {BATCH_OUTPUT_DIR}\n"
                f"  2. {ROOT / 'output' / 'batch'}\n"
                f"  3. 系统临时目录\n\n"
                "请检查杀毒软件是否拦截了文件夹创建。")
            return

        action = "render" if self.sync_thumb.get() else "keep"
        done, failed = [], []
        thumbs_removed = 0
        for path in targets:
            try:
                target, counts, removed = process_template(
                    path, out_dir, colors, raster_action=action)
                thumbs_removed += removed
                done.append(target.name)
            except Exception as exc:
                failed.append(f"{path.name}: {exc}")
        lines = [f"{title}完成 → 输出目录：{out_dir}"]
        if done:
            lines.append(f"成功 {len(done)} 个（缩略图已同步 {thumbs_removed} 个）：" if action == "render"
                         else f"成功 {len(done)} 个：")
            lines += [f"  {n}" for n in done]
        if failed:
            lines.append(f"失败 {len(failed)} 个：")
            lines += [f"  {f}" for f in failed]
        result = "\n".join(lines)
        self._append_log(result)
        (messagebox.showinfo if done else messagebox.showwarning)(f"{title}结果", result)
        if done:
            self._open_batch_dir(out_dir)

    # ---------------- 批量输出目录 ----------------
    def _resolve_batch_dir(self) -> Path | None:
        """找一个可写的批量输出目录。

        优先桌面「模板处理结果」；桌面被安全软件/策略拦截时依次回退：
          1. 桌面\\模板处理结果
          2. 程序目录\\output\\batch
          3. 系统临时目录\\模板处理结果
        全部失败返回 None。
        """
        import tempfile

        candidates = [
            BATCH_OUTPUT_DIR,
            ROOT / "output" / "batch",
            Path(tempfile.gettempdir()) / "模板处理结果",
        ]
        for cand in candidates:
            try:
                cand.mkdir(parents=True, exist_ok=True)
                # 实测写入能力（mkdir 成功不代表能写文件）
                probe = cand / f".write_probe_{os.getpid()}"
                probe.write_bytes(b"ok")
                probe.unlink(missing_ok=True)
                if cand != BATCH_OUTPUT_DIR:
                    self._append_log(f"[提示] 桌面输出目录不可写，已改用：{cand}")
                return cand
            except Exception as exc:
                self._append_log(f"[提示] 输出目录不可用：{cand}（{exc}）")
                continue
        return None

    # ---------------- 预览 ----------------
    def _schedule_preview(self, *_):
        if self._preview_job is not None:
            try:
                self.root.after_cancel(self._preview_job)
            except tk.TclError:
                pass
        self._preview_job = self.root.after(200, self._draw_preview)

    def _draw_preview(self):
        self._preview_job = None
        if not self.current or self.current_doc is None:
            self.preview.show_message("点击左侧文件查看预览")
            return
        try:
            # 从缓存的原始 doc deepcopy 工作副本，避免重复 load_template + 解析
            import copy as _copy
            doc = _copy.deepcopy(self.current_doc)
            colors = self._preview_colors()
            if colors:
                apply_color_fields(doc, colors)
            svg = render_template(doc, self.current_fmt, show_embedded=False)
            self.preview.show_svg(svg)
        except Exception as exc:
            self.preview.show_message(f"预览失败\n{exc}")

    # ---------------- 输出 ----------------
    def _choose_output(self):
        directory = filedialog.askdirectory(title="选择处理结果输出目录",
                                            initialdir=self.output_dir.get())
        if directory:
            self.output_dir.set(directory)

    def _open_output_dir(self):
        """打开底部「输出目录」指向的文件夹（不存在则先创建）。"""
        raw = self.output_dir.get().strip()
        target = Path(raw) if raw else (ROOT / "output" / "template_processed")
        try:
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(target)
        except Exception as exc:
            messagebox.showerror("打开失败", f"无法打开输出目录：\n{target}\n\n{exc}")

    # ---------------- 导出 XML（sdfx 纯 Python 实现） ----------------
    def _export_xml(self):
        """把选中模板导出为 SDFF 原始结构 XML。

        实现说明：
          · 使用内置的 ``sdfx`` 包（纯标准库，171 KB），它逐字节复刻了原厂
            ``SDFF2XMLD.exe`` + ``SDFFD.dll`` 的读取与导出行为，
            已在 275 个真实文件上验证与原 exe 输出 **275/275 完全一致**。
          · 比调用原厂 exe 更可靠：exe 是 2022 年的调试版（依赖 4 个 debug DLL，
            共 4.8 MB），对部分文件会挂起或崩溃；sdfx 单文件仅需 3~35 ms。
          · **额外支持 OLE2 容器**（原 exe 不支持），输出语义化 XML。

        输出位置：「输出目录/XML/<模板名>.xml」（UTF-8 保存，兼容 gb2312 声明）
        """
        selection = self.listbox.curselection()
        if not selection:
            messagebox.showinfo("提示", "请先选择要导出的模板文件。")
            return

        if not SDFX_OK:
            messagebox.showerror(
                "导出功能不可用",
                f"未找到 sdfx 导出模块。\n\n{_SDFX_ERR}\n\n"
                "请确认程序目录下的 sdfx/ 文件夹完整。")
            self._append_log(f"[导出] sdfx 不可用：{_SDFX_ERR}")
            return

        raw = self.output_dir.get().strip()
        out_root = Path(raw) if raw else (ROOT / "output" / "template_processed")
        xml_dir = out_root / "XML"
        try:
            xml_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            messagebox.showerror("创建目录失败", f"{xml_dir}\n\n{exc}")
            return

        targets = [self.paths[i] for i in selection]
        self._append_log(f"导出 XML：{len(targets)} 个 → {xml_dir}")

        done, failed = [], []
        for src in targets:
            dst = xml_dir / f"{src.stem}.xml"
            try:
                doc = sdfx_container.load(str(src))
                sdfx_xml.write(doc, dst, source_path=str(src))
                if dst.is_file() and dst.stat().st_size > 0:
                    done.append(dst.name)
                    self._append_log(
                        f"  OK  {dst.name}  ({dst.stat().st_size:,} B)")
                else:
                    failed.append(f"{src.name}: 输出为空")
            except Exception as exc:
                failed.append(f"{src.name}: {exc}")
                self._append_log(f"  FAIL  {src.name}: {exc}")

        if failed:
            for f in failed:
                self._append_log(f"  FAIL  {f}")

        summary = f"成功 {len(done)} 个" + (f"，失败 {len(failed)} 个" if failed else "")

        if done and not failed:
            messagebox.showinfo(
                "导出完成",
                f"{summary}\n\n"
                f"输出目录：\n{xml_dir}\n\n"
                "内容为 SDFF 原始结构（DocInfo / PageInfo / Image / Shape / Tag / Text）")
            try:
                os.startfile(xml_dir)   # noqa: P104 - Windows only
            except Exception:
                pass
        elif done:
            detail = "\n".join(failed[:5])
            messagebox.showwarning(
                "部分成功",
                f"{summary}\n\n失败项：\n{detail}\n\n输出目录：\n{xml_dir}")
        else:
            detail = "\n".join(failed[:5])
            messagebox.showerror(
                "导出失败",
                f"{summary}\n\n{detail}\n\n"
                "可能原因：文件损坏 / 不是 SDFF 或 OLE2 格式")

    def _process(self):
        selection = self.listbox.curselection()
        targets = ([self.paths[i] for i in selection] if selection
                   else ([self.current] if self.current else []))
        if not targets:
            messagebox.showinfo("提示", "请先选择一个或多个模板。")
            return
        try:
            colors = self._collect_colors()
        except Exception as exc:
            messagebox.showerror("颜色参数错误", str(exc))
            return

        # 重建缩略图：删除内嵌 Image 流，VF 打开时按新颜色重建预览
        action = "render" if self.sync_thumb.get() else "keep"
        done, skipped, failed = [], [], []
        for path in targets:
            try:
                target, counts, removed = process_template(
                    path, self.output_dir.get(), colors, raster_action=action)
                summary = ", ".join(f"{f} {n}" for f, n in counts.items() if n)
                thumb_note = "，缩略图已同步" if removed else ""
                done.append(f"{target.name}（{summary or '无字段变更'}{thumb_note}）")
            except ValueError as exc:
                skipped.append(f"{path.name}：{exc}")
            except Exception as exc:
                failed.append(f"{path.name}：{exc}")

        lines = []
        if done:
            lines.append(f"完成 {len(done)} 个：")
            lines += [f"  {item}" for item in done]
        if skipped:
            lines.append(f"跳过 {len(skipped)} 个：")
            lines += [f"  {item}" for item in skipped]
        if failed:
            lines.append(f"失败 {len(failed)} 个：")
            lines += [f"  {item}" for item in failed]
        result = "\n".join(lines) or "没有可处理的项目。"
        self._append_log(result)
        (messagebox.showinfo if done else messagebox.showwarning)("处理结果", result)


def _install_exception_hook(root: tk.Tk):
    """兜底：Tk 回调里未捕获的异常不再静默吞掉。

    windowed 打包版没有 stderr，过去 `tk.Menu(highlightthickness=0)` 这类
    构造错误会表现为「点了没反应」且查不到原因（R12）。这里统一弹窗 + 写日志文件。
    """
    def _handler(exc_type, exc_value, exc_tb):
        import traceback
        detail = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            log_path = ROOT / "错误日志.txt"
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(detail + "\n" + "-" * 60 + "\n")
        except Exception:
            log_path = None
        msg = f"{exc_type.__name__}: {exc_value}"
        if log_path is not None:
            msg += f"\n\n详细信息已写入：{log_path}"
        try:
            messagebox.showerror("程序错误", msg)
        except Exception:
            pass
    root.report_callback_exception = _handler


def main():
    root = tk.Tk()
    _install_exception_hook(root)
    TemplateProcessor(root)
    root.mainloop()


if __name__ == "__main__":
    main()