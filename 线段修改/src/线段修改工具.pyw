# -*- coding: utf-8 -*-
"""线段批量修改工具 —— 按颜色/宽度组合批量改 Line 图元。

用法：双击运行，添加文件/目录 → 自动扫描出文件中实际使用的颜色与宽度 →
在上表选择一组「改前」值，设置「改后」颜色/宽度 → 应用并另存。

设计原则：
  · 只动 edgeColor / edgeWidth 两个字段，其它一切不改（最小改动）
  · 添加即扫描：按「颜色 + 宽度」分组统计，改前值全部来自文件本身
  · 只处理 SDFF 容器（.template / .pic）；OLE2 只读，跳过并提示
  · 源文件永不覆盖；同名输出自动加序号
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk

# 打包成 exe 后 __file__ 指向临时解压目录，输出必须落在 exe 旁边
if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _early_crash(exc_type, exc_value, exc_tb):
    """导入期/启动期崩溃记录（windowed exe 无 stderr，PyInstaller 只弹 Error 框）。"""
    import traceback
    try:
        with open(ROOT / "启动错误.txt", "w", encoding="utf-8") as fh:
            fh.write("".join(traceback.format_exception(exc_type, exc_value, exc_tb)))
    except Exception:
        pass


sys.excepthook = _early_crash

from sdff import load
from sdff.container import write as container_write
from sdff.shapes import iter_shapes

# ---------- 设计令牌（Notion 风格）----------
BG = "#f7f6f3"
BG_PANEL = "#ffffff"
BG_SUBTLE = "#f1efec"
BORDER = "#d6d3cd"
TEXT = "#37352f"
TEXT_MUTED = "#7a756e"
ACCENT = "#2eaadc"
OK = "#0f7b3f"
WARN = "#a35b00"
DANGER = "#c0392b"

UI_FONT = ("Microsoft YaHei UI", 9)
UI_FONT_BOLD = ("Microsoft YaHei UI", 9, "bold")
UI_FONT_TITLE = ("Microsoft YaHei UI", 15, "bold")
MONO_FONT = ("Consolas", 9)

SUPPORTED = {".template", ".pic"}
OLE2_MAGIC = b"\xd0\xcf\x11\xe0"
SETTINGS_FILE = ROOT / "线段修改设置.json"
DEFAULT_OUTPUT = ROOT / "output" / "line_processed"

PRESET_COLORS = ("#000000", "#ffffff", "#ff0000", "#00a000",
                 "#0000ff", "#ffff00", "#00a6a6", "#808080")

STATE_TEXT = {
    "reading": "读取中…",
    "ready": "就绪",
    "empty": "无线段",
    "ole2": "OLE2 只读",
    "error": "读取失败",
    "done": "完成",
    "failed": "失败",
    "skipped": "跳过",
}
STATE_TAG = {
    "ready": "",
    "empty": "muted",
    "ole2": "warn",
    "error": "fail",
    "done": "ok",
    "failed": "fail",
    "skipped": "muted",
}

#: (edgeColor, edgeWidth) → 线段条数
StyleKey = tuple[int, int]
#: 改后值（None 表示保持原值）
MappingValue = tuple[int | None, int | None]


def _hex_to_colorref(hex_color: str) -> int:
    """#RRGGBB → Windows COLORREF (0x00BBGGRR)。"""
    v = hex_color.strip().lstrip("#")
    if len(v) != 6 or any(c not in "0123456789abcdefABCDEF" for c in v):
        raise ValueError(f"颜色格式须为 #RRGGBB，收到 {hex_color!r}")
    r, g, b = int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
    return (b << 16) | (g << 8) | r


def _colorref_to_hex(value: int) -> str:
    """Windows COLORREF → #RRGGBB（大写）。"""
    return f"#{value & 0xFF:02X}{(value >> 8) & 0xFF:02X}{(value >> 16) & 0xFF:02X}"


def _normalize_hex(text: str) -> str:
    v = text.strip().lstrip("#")
    if len(v) != 6 or any(c not in "0123456789abcdefABCDEF" for c in v):
        raise ValueError(f"颜色格式须为 #RRGGBB，收到 {text!r}")
    return "#" + v.lower()


def _dir_label(path: Path) -> str:
    return path.parent.name or str(path.parent)


def _unique_name(name: str, used: set[str]) -> str:
    """同一批次内避免同名输出互相覆盖。"""
    if name.casefold() not in used:
        used.add(name.casefold())
        return name
    stem, ext = os.path.splitext(name)
    index = 2
    while f"{stem} ({index}){ext}".casefold() in used:
        index += 1
    candidate = f"{stem} ({index}){ext}"
    used.add(candidate.casefold())
    return candidate


def _read_settings() -> dict:
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _line_styles(doc) -> dict[StyleKey, int]:
    """统计文档里 Line 图元的 (edgeColor, edgeWidth) 组合。"""
    styles: dict[StyleKey, int] = {}
    for shape in iter_shapes(doc.shapes):
        if not str(shape.get("name", "")).startswith("Line"):
            continue
        key = (int(shape.get("edgeColor", 0)), int(shape.get("edgeWidth", 1)))
        styles[key] = styles.get(key, 0) + 1
    return styles


def apply_to_document(doc, mapping: dict[StyleKey, MappingValue]) -> dict:
    """按「原始颜色+宽度」映射，就地修改 Line 图元的 edgeColor / edgeWidth。

    返回 {"lines": 该文档 Line 总数, "color_changed": n, "width_changed": n}
    """
    lines = 0
    color_changed = 0
    width_changed = 0

    for shape in iter_shapes(doc.shapes):
        if not str(shape.get("name", "")).startswith("Line"):
            continue
        lines += 1
        key = (int(shape.get("edgeColor", 0)), int(shape.get("edgeWidth", 1)))
        change = mapping.get(key)
        if change is None:
            continue
        new_color, new_width = change
        if new_color is not None and shape.get("edgeColor") != new_color:
            shape["edgeColor"] = new_color
            color_changed += 1
        if new_width is not None and shape.get("edgeWidth") != new_width:
            shape["edgeWidth"] = new_width
            width_changed += 1

    return {"lines": lines,
            "color_changed": color_changed,
            "width_changed": width_changed}


@dataclass
class FileItem:
    path: Path
    lines: int | None = None
    state: str = "reading"
    detail: str = ""
    output: Path | None = None
    styles: dict[StyleKey, int] = field(default_factory=dict)


class LineToolApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.items: dict[str, FileItem] = {}
        self._iid_of: dict[str, str] = {}
        self._key_of: dict[str, str] = {}
        self._next_iid = 0

        self.mappings: dict[StyleKey, MappingValue] = {}
        self._style_key_of: dict[str, StyleKey] = {}
        self._style_iid: dict[StyleKey, str] = {}
        self._style_id: dict[StyleKey, int] = {}
        self._current_style: StyleKey | None = None
        self._editor_active = False
        self._editor_error = False
        self._loading_row = False

        self.busy = False
        self._events: queue.Queue = queue.Queue()
        self._scan_jobs: queue.Queue = queue.Queue()
        self._scan_pending = 0

        root.title("线段批量修改工具")
        root.geometry("1040x700")
        root.minsize(1000, 680)
        root.configure(background=BG)

        self._setup_style()
        self._build_ui()
        self._clear_editor()
        self._refresh_action()

        root.protocol("WM_DELETE_WINDOW", self._on_close)
        threading.Thread(target=self._scan_worker, daemon=True).start()
        root.after(80, self._poll_events)

    # ---------------- 样式 ----------------
    def _setup_style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure("TFrame", background=BG)
        style.configure("Plain.TFrame", background=BG)
        style.configure("Card.TFrame", background=BORDER)

        style.configure("Title.TLabel", background=BG, foreground=TEXT,
                        font=UI_FONT_TITLE)
        style.configure("Subtitle.TLabel", background=BG, foreground=TEXT_MUTED,
                        font=UI_FONT)
        style.configure("Section.TLabel", background=BG_PANEL, foreground=TEXT,
                        font=UI_FONT_BOLD)
        style.configure("Muted.TLabel", background=BG_PANEL,
                        foreground=TEXT_MUTED, font=UI_FONT)
        style.configure("Inset.TLabel", background=BG_SUBTLE,
                        foreground=TEXT_MUTED, font=UI_FONT)
        style.configure("InsetBold.TLabel", background=BG_SUBTLE,
                        foreground=TEXT, font=UI_FONT_BOLD)

        style.configure("Plain.TButton", background=BG_SUBTLE, foreground=TEXT,
                        bordercolor=BORDER, borderwidth=1, padding=(10, 4),
                        font=UI_FONT, relief="flat")
        style.map("Plain.TButton",
                  background=[("active", "#e4e1dc"), ("pressed", "#d6d2cb")],
                  foreground=[("disabled", "#b3aea6")])

        style.configure("Primary.TButton", background=TEXT, foreground="#ffffff",
                        bordercolor=TEXT, borderwidth=1, padding=(12, 6),
                        font=UI_FONT_BOLD, relief="flat")
        style.map("Primary.TButton",
                  background=[("active", "#4a4741"), ("pressed", "#24221e"),
                              ("disabled", "#c9c5bf")],
                  foreground=[("disabled", "#ffffff")])

        style.configure("Plain.TEntry", fieldbackground=BG_PANEL,
                        foreground=TEXT, bordercolor=BORDER, borderwidth=1,
                        padding=(6, 3))
        style.configure("Plain.TSpinbox", fieldbackground=BG_PANEL,
                        foreground=TEXT, bordercolor=BORDER, borderwidth=1,
                        arrowcolor=TEXT_MUTED, padding=(6, 3))

        style.configure("Treeview", background=BG_PANEL,
                        fieldbackground=BG_PANEL, foreground=TEXT,
                        borderwidth=0, rowheight=24, font=UI_FONT)
        style.configure("Treeview.Heading", background=BG_SUBTLE,
                        foreground=TEXT_MUTED, font=UI_FONT, relief="flat",
                        borderwidth=0, padding=(4, 4))
        style.map("Treeview",
                  background=[("selected", "#e8e7e3")],
                  foreground=[("selected", TEXT)])
        style.map("Treeview.Heading",
                  background=[("active", "#e4e1dc")])

        style.configure("Slim.Horizontal.TProgressbar", troughcolor=BG_SUBTLE,
                        background=ACCENT, bordercolor=BG_PANEL,
                        lightcolor=ACCENT, darkcolor=ACCENT, thickness=4)

    def _make_card(self, parent):
        """两层 Frame 模拟 1px 边框 + 白底内容区。"""
        border = ttk.Frame(parent, style="Card.TFrame")
        body = tk.Frame(border, background=BG_PANEL, borderwidth=0)
        body.pack(fill="both", expand=True, padx=1, pady=1)
        return border, body

    # ---------------- 界面 ----------------
    def _build_ui(self):
        outer = ttk.Frame(self.root, style="Plain.TFrame", padding=(16, 14, 16, 12))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)

        header = ttk.Frame(outer, style="Plain.TFrame")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        ttk.Label(header, text="线段批量修改",
                  style="Title.TLabel").pack(side="left")
        ttk.Label(header, text="按文件中的颜色 / 宽度分组修改 · 源文件不覆盖",
                  style="Subtitle.TLabel").pack(side="left", padx=(10, 0))

        body = ttk.Frame(outer, style="Plain.TFrame")
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=0, minsize=400)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        self._build_files(body)
        self._build_mapping(body)

        bottom = ttk.Frame(outer, style="Plain.TFrame")
        bottom.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        ttk.Label(bottom, text="输出目录",
                  style="Subtitle.TLabel").pack(side="left")
        self.output_dir = tk.StringVar(
            value=str(self._read_output_setting()))
        ttk.Entry(bottom, textvariable=self.output_dir,
                  style="Plain.TEntry").pack(side="left", fill="x",
                                            expand=True, padx=(8, 6))
        ttk.Button(bottom, text="…", style="Plain.TButton", width=3,
                   command=self._choose_output).pack(side="left")

        self.progress_row = ttk.Frame(outer, style="Plain.TFrame")
        self.progress_row.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self.progress_row.grid_remove()
        self.progress = ttk.Progressbar(self.progress_row, mode="determinate",
                                        maximum=1, value=0,
                                        style="Slim.Horizontal.TProgressbar")
        self.progress.pack(side="left", fill="x", expand=True, pady=2)
        self.progress_label = tk.Label(self.progress_row, text="", font=UI_FONT,
                                       background=BG, foreground=TEXT_MUTED,
                                       anchor="e", width=10)
        self.progress_label.pack(side="left")

        log_border, log_body = self._make_card(outer)
        log_border.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        self.log = tk.Text(log_body, height=3, wrap="word", font=MONO_FONT,
                           borderwidth=0, relief="flat", highlightthickness=0,
                           background=BG_PANEL, foreground=TEXT,
                           padx=12, pady=8, state="disabled")
        self.log.pack(fill="both", expand=True)
        for tag, color in (("ok", OK), ("warn", WARN),
                           ("fail", DANGER), ("muted", TEXT_MUTED)):
            self.log.tag_configure(tag, foreground=color)

    def _read_output_setting(self) -> str:
        value = _read_settings().get("output")
        return value if isinstance(value, str) and value.strip() else str(
            DEFAULT_OUTPUT)

    def _build_files(self, parent):
        border, left = self._make_card(parent)
        border.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        left.configure(padx=12, pady=10)

        bar = tk.Frame(left, background=BG_PANEL)
        bar.pack(fill="x", pady=(0, 8))
        self.add_file_btn = ttk.Button(bar, text="添加文件",
                                       style="Plain.TButton",
                                       command=self._add_files)
        self.add_file_btn.pack(side="left", padx=(0, 6))
        self.add_dir_btn = ttk.Button(bar, text="添加目录",
                                      style="Plain.TButton",
                                      command=self._add_dir)
        self.add_dir_btn.pack(side="left", padx=(0, 6))
        self.remove_btn = ttk.Button(bar, text="移除选中",
                                     style="Plain.TButton",
                                     command=self._remove_selected)
        self.remove_btn.pack(side="left", padx=(0, 6))
        self.clear_btn = ttk.Button(bar, text="清空",
                                    style="Plain.TButton",
                                    command=self._clear)
        self.clear_btn.pack(side="left")

        holder = tk.Frame(left, background=BG_PANEL,
                          highlightbackground=BORDER, highlightthickness=1,
                          borderwidth=0)
        holder.pack(fill="both", expand=True)

        columns = ("file", "lines", "state", "dir")
        self.tree = ttk.Treeview(holder, columns=columns, show="headings",
                                 selectmode="extended")
        self.tree.heading("file", text="文件", anchor="w")
        self.tree.heading("lines", text="线段", anchor="e")
        self.tree.heading("state", text="状态", anchor="w")
        self.tree.heading("dir", text="目录", anchor="w")
        self.tree.column("file", width=160, minwidth=120, stretch=True,
                         anchor="w")
        self.tree.column("lines", width=46, minwidth=42, stretch=False,
                         anchor="e")
        self.tree.column("state", width=72, minwidth=64, stretch=False,
                         anchor="w")
        self.tree.column("dir", width=90, minwidth=60, stretch=False,
                         anchor="w")
        self.tree.tag_configure("ok", foreground=OK)
        self.tree.tag_configure("warn", foreground=WARN)
        self.tree.tag_configure("fail", foreground=DANGER)
        self.tree.tag_configure("muted", foreground=TEXT_MUTED)

        vsb = ttk.Scrollbar(holder, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self.tree.bind("<<TreeviewSelect>>", self._on_file_select)
        self.tree.bind("<Delete>", lambda _e: self._remove_selected())
        self.tree.bind("<Control-a>", self._select_all)
        self.tree.bind("<Double-1>", self._show_file_details)

        self.scope = tk.Label(left, text="尚未添加文件", font=UI_FONT,
                              background=BG_PANEL, foreground=TEXT_MUTED,
                              anchor="w", justify="left")
        self.scope.pack(fill="x", pady=(8, 0))

    def _build_mapping(self, parent):
        border, right = self._make_card(parent)
        border.grid(row=0, column=1, sticky="nsew")
        right.configure(padx=14, pady=12)

        actions = tk.Frame(right, background=BG_PANEL)
        actions.pack(side="bottom", fill="x")
        ttk.Button(actions, text="打开输出文件夹", style="Plain.TButton",
                   command=self._open_output).pack(side="bottom", fill="x",
                                                   pady=(6, 0))
        self.apply_btn = ttk.Button(actions, text="应用并另存",
                                    style="Primary.TButton",
                                    command=self._process)
        self.apply_btn.pack(side="bottom", fill="x")
        tk.Frame(actions, background=BORDER, height=1).pack(
            side="bottom", fill="x", pady=(0, 10))

        ttk.Label(right, text="颜色映射", style="Section.TLabel").pack(
            anchor="w", pady=(0, 8))

        holder = tk.Frame(right, background=BG_PANEL,
                          highlightbackground=BORDER, highlightthickness=1,
                          borderwidth=0)
        holder.pack(fill="x")

        columns = ("id", "count", "old_color", "old_width",
                   "new_color", "new_width", "state", "spacer")
        self.mapping_tree = ttk.Treeview(holder, columns=columns,
                                         show="headings", height=6,
                                         selectmode="browse")
        headings = (("id", "ID", "center", 30),
                    ("count", "条数", "e", 40),
                    ("old_color", "修改前颜色", "w", 86),
                    ("old_width", "修改前宽度", "e", 78),
                    ("new_color", "修改后颜色", "w", 86),
                    ("new_width", "修改后宽度", "e", 78),
                    ("state", "状态", "w", 62))
        for column, text, anchor, width in headings:
            self.mapping_tree.heading(column, text=text, anchor=anchor)
            self.mapping_tree.column(column, width=width, minwidth=width,
                                     stretch=False, anchor=anchor)
        self.mapping_tree.heading("spacer", text="")
        self.mapping_tree.column("spacer", width=10, minwidth=1,
                                 stretch=True)
        self.mapping_tree.tag_configure("changed", background=BG_SUBTLE)

        vsb = ttk.Scrollbar(holder, orient="vertical",
                            command=self.mapping_tree.yview)
        self.mapping_tree.configure(yscrollcommand=vsb.set)
        self.mapping_tree.pack(side="left", fill="x", expand=True)
        vsb.pack(side="right", fill="y")
        self.mapping_tree.bind("<<TreeviewSelect>>", self._on_style_select)

        self.map_scope = tk.Label(right, text="", font=UI_FONT,
                                  background=BG_PANEL,
                                  foreground=TEXT_MUTED, anchor="w",
                                  justify="left", wraplength=520)
        self.map_scope.pack(fill="x", pady=(8, 0))

        self._build_editor(right)

    def _build_editor(self, parent):
        panel = tk.Frame(parent, background=BG_SUBTLE,
                         highlightbackground=BORDER, highlightthickness=1)
        panel.pack(fill="x", pady=(10, 0))
        inner = tk.Frame(panel, background=BG_SUBTLE)
        inner.pack(fill="x", padx=10, pady=8)

        head = tk.Frame(inner, background=BG_SUBTLE)
        head.pack(fill="x")
        ttk.Label(head, text="修改后", style="InsetBold.TLabel").pack(
            side="left")
        self.origin_label = ttk.Label(head, text="原 —",
                                      style="Inset.TLabel")
        self.origin_label.pack(side="right")
        self.origin_swatch = tk.Label(head, text="", width=2, height=1,
                                      background=BG_SUBTLE, relief="flat",
                                      borderwidth=0, highlightthickness=1,
                                      highlightbackground=BORDER)
        self.origin_swatch.pack(side="right", padx=(0, 6))

        row1 = tk.Frame(inner, background=BG_SUBTLE)
        row1.pack(fill="x", pady=(6, 0))

        self.map_use_color = tk.BooleanVar(value=False)
        self.map_color_check = tk.Checkbutton(
            row1, text="改色", variable=self.map_use_color,
            command=self._on_editor_change, font=UI_FONT,
            background=BG_SUBTLE, foreground=TEXT,
            activebackground=BG_SUBTLE, selectcolor=BG_SUBTLE,
            borderwidth=0, highlightthickness=0)
        self.map_color_check.pack(side="left")

        self.map_color_var = tk.StringVar(value="#000000")
        self.map_color_entry = ttk.Entry(row1, textvariable=self.map_color_var,
                                         width=9, style="Plain.TEntry")
        self.map_color_entry.pack(side="left", padx=(6, 4))

        self.map_swatch = tk.Label(row1, text="", width=3, height=1,
                                   background="#000000", relief="flat",
                                   borderwidth=0, highlightthickness=1,
                                   highlightbackground=BORDER, cursor="hand2")
        self.map_swatch.pack(side="left", padx=(0, 4))
        self.map_swatch.bind("<Button-1>", lambda _e: self._pick_mapping_color())

        self.map_pick_btn = ttk.Button(row1, text="选色", width=4,
                                       style="Plain.TButton",
                                       command=self._pick_mapping_color)
        self.map_pick_btn.pack(side="left")

        tk.Label(row1, text="常用", font=UI_FONT, background=BG_SUBTLE,
                 foreground=TEXT_MUTED).pack(side="left", padx=(10, 5))
        self.presets = []
        for color in PRESET_COLORS:
            chip = tk.Frame(row1, background=color, width=16, height=16,
                            highlightthickness=1, highlightbackground=BORDER,
                            borderwidth=0, cursor="hand2")
            chip.pack(side="left", padx=(0, 3))
            chip.pack_propagate(False)
            chip.bind("<Button-1>", lambda _e, c=color: self._apply_preset(c))
            chip.bind("<Enter>", lambda _e, w=chip: w.configure(
                highlightbackground=ACCENT))
            chip.bind("<Leave>", lambda _e, w=chip: w.configure(
                highlightbackground=BORDER))
            self.presets.append(chip)

        row2 = tk.Frame(inner, background=BG_SUBTLE)
        row2.pack(fill="x", pady=(8, 0))

        self.map_use_width = tk.BooleanVar(value=False)
        self.map_width_check = tk.Checkbutton(
            row2, text="改宽", variable=self.map_use_width,
            command=self._on_editor_change, font=UI_FONT,
            background=BG_SUBTLE, foreground=TEXT,
            activebackground=BG_SUBTLE, selectcolor=BG_SUBTLE,
            borderwidth=0, highlightthickness=0)
        self.map_width_check.pack(side="left")

        self.map_width_var = tk.StringVar(value="1")
        self.map_width_spin = ttk.Spinbox(row2, from_=1, to=10, width=5,
                                          textvariable=self.map_width_var,
                                          style="Plain.TSpinbox",
                                          command=self._on_editor_change)
        self.map_width_spin.pack(side="left", padx=(6, 4))
        tk.Label(row2, text="px（1~10）", font=UI_FONT, background=BG_SUBTLE,
                 foreground=TEXT_MUTED).pack(side="left")

        self.map_clear_btn = ttk.Button(row2, text="清除此行",
                                        style="Plain.TButton",
                                        command=self._clear_row_mapping)
        self.map_clear_btn.pack(side="right")

        self.map_hint = tk.Label(inner, text=" ", font=UI_FONT,
                                 background=BG_SUBTLE, foreground=DANGER,
                                 anchor="w", justify="left", wraplength=520)
        self.map_hint.pack(fill="x", pady=(6, 0))

        self.map_color_var.trace_add("write", lambda *_: self._on_editor_change())
        self.map_width_var.trace_add("write", lambda *_: self._on_editor_change())

    # ---------------- 参数编辑 ----------------
    def _set_tables_enabled(self, enabled: bool):
        state = ["!disabled"] if enabled else ["disabled"]
        self.tree.state(state)
        self.mapping_tree.state(state)

    def _sync_editor_widgets(self):
        active = self._editor_active and not self.busy
        color_on = active and self.map_use_color.get()
        width_on = active and self.map_use_width.get()
        self.map_color_check.configure(state="normal" if active else "disabled")
        self.map_width_check.configure(state="normal" if active else "disabled")
        self.map_color_entry.state(["!disabled"] if color_on else ["disabled"])
        self.map_pick_btn.state(["!disabled"] if color_on else ["disabled"])
        self.map_width_spin.state(["!disabled"] if width_on else ["disabled"])
        self.map_clear_btn.state(["!disabled"] if active else ["disabled"])
        try:
            color = _normalize_hex(self.map_color_var.get())
        except ValueError:
            color = BG_SUBTLE
        self.map_swatch.configure(background=color)

    def _on_editor_change(self):
        if self._loading_row:
            return
        self._sync_editor_widgets()
        self._store_mapping()

    def _pick_mapping_color(self):
        if not self._editor_active or self.busy:
            return
        try:
            current = _normalize_hex(self.map_color_var.get())
        except ValueError:
            current = "#808080"
        chosen = colorchooser.askcolor(color=current, title="选择修改后的颜色",
                                       parent=self.root)
        if chosen and chosen[1]:
            self.map_use_color.set(True)
            self.map_color_var.set(chosen[1].lower())
            self._sync_editor_widgets()
            self._store_mapping()

    def _apply_preset(self, color: str):
        if not self._editor_active or self.busy:
            return
        self.map_use_color.set(True)
        self.map_color_var.set(color)
        self._sync_editor_widgets()
        self._store_mapping()

    def _load_row(self, key: StyleKey):
        color, width = key
        mapping = self.mappings.get(key)
        self._current_style = key
        self._editor_active = True
        self._editor_error = False

        self._loading_row = True
        self.map_use_color.set(bool(mapping and mapping[0] is not None))
        self.map_use_width.set(bool(mapping and mapping[1] is not None))
        self.map_color_var.set(
            _colorref_to_hex(mapping[0]) if mapping and mapping[0] is not None
            else _colorref_to_hex(color))
        self.map_width_var.set(
            str(mapping[1]) if mapping and mapping[1] is not None else str(width))
        self._loading_row = False

        self.origin_label.configure(
            text=f"原 {_colorref_to_hex(color)} · {width} px")
        self.origin_swatch.configure(background=_colorref_to_hex(color))
        self.map_hint.configure(text="勾选「改色」/「改宽」后生效。",
                                foreground=TEXT_MUTED)
        self._sync_editor_widgets()
        self._refresh_action()

    def _clear_editor(self):
        self._current_style = None
        self._editor_active = False
        self._editor_error = False
        self._loading_row = True
        self.map_use_color.set(False)
        self.map_use_width.set(False)
        self.map_color_var.set("#000000")
        self.map_width_var.set("1")
        self._loading_row = False
        self.origin_label.configure(text="原 —")
        self.origin_swatch.configure(background=BG_SUBTLE)
        self.map_hint.configure(text="选择上表一行后设置修改后值。",
                                foreground=TEXT_MUTED)
        self._sync_editor_widgets()

    def _store_mapping(self):
        if (self._loading_row or not self._editor_active
                or self._current_style is None or self.busy):
            return
        color_ref = width = None
        error = None
        if self.map_use_color.get():
            try:
                color_ref = _hex_to_colorref(self.map_color_var.get())
            except ValueError:
                error = "颜色格式应为 #RRGGBB。"
        if error is None and self.map_use_width.get():
            raw = self.map_width_var.get().strip()
            try:
                value = int(raw)
            except ValueError:
                error = "宽度须为 1~10 的整数。"
            else:
                if not 1 <= value <= 10:
                    error = "宽度须为 1~10。"
                else:
                    width = value

        if error:
            self._editor_error = True
            self.map_hint.configure(text=error, foreground=DANGER)
            self._refresh_action()
            return

        self._editor_error = False
        self.map_hint.configure(text="勾选「改色」/「改宽」后生效。",
                                foreground=TEXT_MUTED)
        key = self._current_style
        if color_ref is None and width is None:
            self.mappings.pop(key, None)
        else:
            self.mappings[key] = (color_ref, width)
        self._update_style_row(key)
        self._update_mapping_scope()
        self._refresh_action()

    def _clear_row_mapping(self):
        if not self._editor_active or self._current_style is None or self.busy:
            return
        key = self._current_style
        self.mappings.pop(key, None)
        self._load_row(key)
        self._update_style_row(key)
        self._update_mapping_scope()

    # ---------------- 映射表 ----------------
    def _scope_file_keys(self) -> list[str]:
        selected = set(self.tree.selection())
        return [key for key in self.items
                if not selected or self._iid_of.get(key) in selected]

    def _scope_styles(self) -> dict[StyleKey, int]:
        counts: dict[StyleKey, int] = {}
        for key in self._scope_file_keys():
            for style, number in self.items[key].styles.items():
                counts[style] = counts.get(style, 0) + number
        return counts

    def _style_state(self, key: StyleKey) -> tuple[str, str]:
        mapping = self.mappings.get(key)
        if not mapping:
            return "不改", ""
        color, width = mapping
        if color is not None and width is not None:
            return "改色·改宽", "changed"
        if color is not None:
            return "改色", "changed"
        return "改宽", "changed"

    def _update_style_row(self, key: StyleKey):
        iid = self._style_iid.get(key)
        if iid is None:
            return
        mapping = self.mappings.get(key)
        new_color = (_colorref_to_hex(mapping[0])
                     if mapping and mapping[0] is not None else "—")
        new_width = (str(mapping[1])
                     if mapping and mapping[1] is not None else "—")
        state, tag = self._style_state(key)
        counts = self._scope_styles()
        self.mapping_tree.item(
            iid,
            values=(self._style_id.get(key, ""), counts.get(key, 0),
                    _colorref_to_hex(key[0]), key[1],
                    new_color, new_width, state),
            tags=(tag,) if tag else ())

    def _rebuild_mapping_table(self):
        if self.busy:
            return
        previous = self._current_style
        counts = self._scope_styles()

        self._style_key_of.clear()
        self._style_iid.clear()
        self._style_id.clear()
        self.mapping_tree.delete(*self.mapping_tree.get_children())

        ordered = sorted(counts.items(),
                         key=lambda item: (-item[1], item[0][0], item[0][1]))
        target_iid = None
        for index, (key, number) in enumerate(ordered, 1):
            iid = f"s{index}"
            state, tag = self._style_state(key)
            mapping = self.mappings.get(key)
            new_color = (_colorref_to_hex(mapping[0])
                         if mapping and mapping[0] is not None else "—")
            new_width = (str(mapping[1])
                         if mapping and mapping[1] is not None else "—")
            self.mapping_tree.insert(
                "", "end", iid=iid,
                values=(index, number, _colorref_to_hex(key[0]), key[1],
                        new_color, new_width, state),
                tags=(tag,) if tag else ())
            self._style_key_of[iid] = key
            self._style_iid[key] = iid
            self._style_id[key] = index
            if key == previous:
                target_iid = iid

        if target_iid is None and ordered:
            target_iid = self._style_iid[ordered[0][0]]
        if target_iid is not None:
            self.mapping_tree.selection_set(target_iid)
            self.mapping_tree.focus(target_iid)
            self._load_row(self._style_key_of[target_iid])
        else:
            self._clear_editor()

        self._update_mapping_scope(counts)
        self._refresh_action()

    def _update_mapping_scope(self, counts: dict[StyleKey, int] | None = None):
        if counts is None:
            counts = self._scope_styles()
        file_count = len(self._scope_file_keys())
        if not self.items:
            text = "尚未添加文件。"
        elif not counts:
            text = "当前范围没有可修改的线段。"
        else:
            changes = sum(1 for key in counts if key in self.mappings)
            scope_name = "选中" if self.tree.selection() else "全部"
            text = (f"范围：{scope_name} {file_count} 个文件 · "
                    f"{len(counts)} 种颜色/宽度组合 · 已设置 {changes} 项")
        self.map_scope.configure(text=text)

    def _on_style_select(self, _event=None):
        if self.busy:
            return
        selection = self.mapping_tree.selection()
        if not selection:
            self._clear_editor()
            self._refresh_action()
            return
        key = self._style_key_of.get(selection[0])
        if key is None or (key == self._current_style and self._editor_active):
            return
        self._load_row(key)

    # ---------------- 文件列表 ----------------
    def _new_row(self, path: Path) -> str:
        self._next_iid += 1
        iid = f"i{self._next_iid}"
        self.tree.insert("", "end", iid=iid,
                         values=(path.name, "…", STATE_TEXT["reading"],
                                 _dir_label(path)),
                         tags=("muted",))
        return iid

    def _update_row(self, key: str):
        item = self.items.get(key)
        iid = self._iid_of.get(key)
        if item is None or iid is None:
            return
        lines = "—" if item.lines is None else str(item.lines)
        tag = STATE_TAG.get(item.state, "")
        self.tree.item(iid, values=(item.path.name, lines,
                                    STATE_TEXT.get(item.state, item.state),
                                    _dir_label(item.path)),
                       tags=(tag,) if tag else ())

    def _add_files(self):
        chosen = filedialog.askopenfilenames(
            parent=self.root,
            title="选择 .pic / .template 文件",
            filetypes=[("SDFF 文件", "*.pic *.template"), ("所有文件", "*.*")])
        self._add_paths(Path(p) for p in chosen)

    def _add_dir(self):
        chosen = filedialog.askdirectory(
            parent=self.root, title="选择含 .pic / .template 的目录")
        if not chosen:
            return
        paths = sorted(p for ext in SUPPORTED
                       for p in Path(chosen).rglob(f"*{ext}"))
        self._add_paths(paths)

    def _add_paths(self, paths):
        added = duplicates = 0
        for path in paths:
            if not path.is_file() or path.suffix.lower() not in SUPPORTED:
                continue
            try:
                key = os.path.normcase(str(path.resolve()))
            except OSError:
                continue
            if key in self.items:
                duplicates += 1
                continue
            item = FileItem(path=path)
            iid = self._new_row(path)
            self.items[key] = item
            self._iid_of[key] = iid
            self._key_of[iid] = key
            self._scan_pending += 1
            self._scan_jobs.put((key, path))
            added += 1

        if added:
            self._append_log(f"新增 {added} 个文件"
                             + (f"，忽略重复 {duplicates} 个" if duplicates else ""))
        elif duplicates:
            self._append_log(f"没有新增文件（{duplicates} 个已在列表中）", "muted")
        if added and self._scan_pending and not self.busy:
            self._show_progress(indeterminate=True)
        self._rebuild_mapping_table()

    def _remove_selected(self):
        if self.busy:
            return
        selection = self.tree.selection()
        if not selection:
            return
        for iid in selection:
            key = self._key_of.pop(iid, None)
            if key is None:
                continue
            self._iid_of.pop(key, None)
            self.items.pop(key, None)
            self.tree.delete(iid)
        self._prune_mappings()
        self._append_log(f"移除 {len(selection)} 个文件", "muted")
        self._rebuild_mapping_table()

    def _clear(self):
        if self.busy or not self.items:
            return
        self.items.clear()
        self._iid_of.clear()
        self._key_of.clear()
        self.tree.delete(*self.tree.get_children())
        self.mappings.clear()
        self._append_log("已清空列表", "muted")
        self._rebuild_mapping_table()

    def _prune_mappings(self):
        present: set[StyleKey] = set()
        for item in self.items.values():
            present.update(item.styles)
        for key in list(self.mappings):
            if key not in present:
                del self.mappings[key]

    def _select_all(self, _event=None):
        if not self.items:
            return "break"
        self.tree.selection_set(self.tree.get_children())
        return "break"

    def _on_file_select(self, _event=None):
        if self.busy:
            return
        self._refresh_action()
        self._rebuild_mapping_table()

    def _show_file_details(self, _event=None):
        selection = self.tree.selection()
        if len(selection) != 1:
            return
        key = self._key_of.get(selection[0])
        item = self.items.get(key) if key else None
        if item is None:
            return
        parts = [f"文件：{item.path}",
                 f"线段：{'未知' if item.lines is None else item.lines}",
                 f"状态：{STATE_TEXT.get(item.state, item.state)}"]
        if item.styles:
            combos = "、".join(
                f"{_colorref_to_hex(c)}/{w}px × {n}"
                for (c, w), n in sorted(item.styles.items(),
                                        key=lambda kv: -kv[1]))
            parts.append(f"颜色/宽度：{combos}")
        if item.detail:
            parts.append(f"说明：{item.detail}")
        if item.output:
            parts.append(f"输出：{item.output}")
        messagebox.showinfo("文件详情", "\n".join(parts), parent=self.root)

    # ---------------- 进度 ----------------
    def _show_progress(self, indeterminate: bool = False):
        self.progress_row.grid()
        if indeterminate:
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)
            self.progress_label.configure(text="扫描中…")
        else:
            self.progress.stop()
            self.progress.configure(mode="determinate")

    def _hide_progress(self):
        self.progress.stop()
        self.progress.configure(mode="determinate", maximum=1, value=0)
        self.progress_label.configure(text="")
        self.progress_row.grid_remove()

    def _hide_progress_if_idle(self):
        if not self.busy and self._scan_pending == 0:
            self._hide_progress()

    # ---------------- 输出 ----------------
    def _output_path(self) -> Path:
        raw = self.output_dir.get().strip().strip('"').strip()
        return Path(raw) if raw else DEFAULT_OUTPUT

    def _choose_output(self):
        chosen = filedialog.askdirectory(
            parent=self.root, title="选择输出目录",
            initialdir=str(self._output_path()))
        if chosen:
            self.output_dir.set(chosen)

    def _open_output(self):
        target = self._output_path()
        try:
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(target)      # noqa: P104 - Windows only
        except Exception as exc:
            messagebox.showerror("打开失败", f"{target}\n\n{exc}",
                                 parent=self.root)

    # ---------------- 处理 ----------------
    def _refresh_action(self):
        total_files = len(self.items)
        selected_files = len(self.tree.selection()) if total_files else 0
        if total_files == 0:
            self.scope.configure(text="尚未添加文件")
        elif selected_files == 0:
            self.scope.configure(text=f"共 {total_files} 个文件 · 未选中时处理全部")
        else:
            self.scope.configure(
                text=f"共 {total_files} 个文件 · 已选 {selected_files} 个，仅处理选中")
        self.remove_btn.state(
            ["!disabled"] if selected_files and not self.busy else ["disabled"])

        if self.busy:
            return
        scope_count = len(self._scope_file_keys())
        counts = self._scope_styles()
        changes = sum(1 for key in counts if key in self.mappings)
        label = "选中" if selected_files else "全部"
        if scope_count:
            text = f"应用并另存（{label} {scope_count} 个"
            if changes:
                text += f" · {changes} 项"
            text += "）"
        else:
            text = "应用并另存"
        self.apply_btn.configure(text=text)
        ok = bool(scope_count and changes) and not self._editor_error
        self.apply_btn.state(["!disabled"] if ok else ["disabled"])

    def _process(self):
        if self.busy:
            return
        scope_keys = self._scope_file_keys()
        counts = self._scope_styles()
        mapping = {key: value for key, value in self.mappings.items()
                   if key in counts}
        if not scope_keys or not mapping:
            return
        if self._editor_error:
            return

        out_dir = self._output_path()
        targets = [(key, self.items[key].path, self.items[key].state)
                   for key in scope_keys]
        self._save_settings()
        self._append_log(
            f"开始处理 {len(targets)} 个文件（{len(mapping)} 项颜色/宽度映射）")

        self.busy = True
        self._set_tables_enabled(False)
        self._sync_editor_widgets()
        self.map_hint.configure(text="处理中…", foreground=TEXT_MUTED)
        self._show_progress()
        self.progress.configure(maximum=len(targets), value=0)
        self.progress_label.configure(text=f"0/{len(targets)}")
        for btn in (self.add_file_btn, self.add_dir_btn,
                    self.remove_btn, self.clear_btn):
            btn.state(["disabled"])
        self.apply_btn.configure(text=f"处理中… 0/{len(targets)}")
        self.apply_btn.state(["disabled"])

        threading.Thread(
            target=self._apply_worker,
            args=(targets, dict(mapping), out_dir),
            daemon=True).start()

    def _apply_worker(self, targets, mapping, out_dir):
        done = skipped = failed = 0
        total_lines = colors_changed = widths_changed = 0
        used: set[str] = set()
        made_dir = False
        total = len(targets)

        for index, (key, src, known_state) in enumerate(targets, 1):
            self._events.put(("progress", index, total))

            if known_state in ("ole2", "empty"):
                skipped += 1
                detail = ("OLE2 容器，不支持写回" if known_state == "ole2"
                          else "没有 Line 图元")
                self._events.put(("row", key, "skipped", detail, None))
                continue

            out_path = None
            try:
                with open(src, "rb") as fh:
                    if fh.read(4) == OLE2_MAGIC:
                        skipped += 1
                        self._events.put(("row", key, "skipped",
                                          "OLE2 容器，不支持写回", None))
                        continue

                doc = load(str(src))
                stats = apply_to_document(doc, mapping)
                if stats["lines"] == 0:
                    skipped += 1
                    self._events.put(("row", key, "skipped",
                                      "没有 Line 图元", None))
                    continue

                name = _unique_name(src.name, used)
                out_path = out_dir / name
                if (os.path.normcase(str(out_path.resolve()))
                        == os.path.normcase(str(src.resolve()))):
                    raise RuntimeError("输出目录与源文件相同，已阻止覆盖")

                if not made_dir:
                    out_dir.mkdir(parents=True, exist_ok=True)
                    made_dir = True
                try:
                    container_write(doc, str(out_path), preserve_header=True)
                except Exception:
                    out_path.unlink(missing_ok=True)
                    raise

                done += 1
                total_lines += stats["lines"]
                colors_changed += stats["color_changed"]
                widths_changed += stats["width_changed"]
                detail = (f"{stats['lines']} 条线段，颜色 {stats['color_changed']}"
                          f" / 宽度 {stats['width_changed']}")
                if name != src.name:
                    detail += f"，另存为 {name}"
                self._events.put(("row", key, "done", detail, out_path))
            except Exception as exc:
                failed += 1
                self._events.put(("row", key, "failed",
                                  f"{type(exc).__name__}: {exc}", None))

        self._events.put(("done", {
            "done": done, "skipped": skipped, "failed": failed,
            "lines": total_lines, "colors": colors_changed,
            "widths": widths_changed, "output": out_dir,
        }))

    # ---------------- 后台事件 ----------------
    def _poll_events(self):
        try:
            while True:
                self._handle_event(self._events.get_nowait())
        except queue.Empty:
            pass
        self.root.after(80, self._poll_events)

    def _handle_event(self, event):
        kind = event[0]
        if kind == "scan":
            key, lines, styles, state, detail = event[1:]
            item = self.items.get(key)
            self._scan_pending = max(0, self._scan_pending - 1)
            if item is not None and item.state not in ("done", "failed",
                                                       "skipped"):
                if styles is not None:
                    item.styles = styles
                if lines is not None:
                    item.lines = lines
                item.state = state
                item.detail = detail
                self._update_row(key)
                self._rebuild_mapping_table()
            if self._scan_pending == 0 and not self.busy:
                self._hide_progress()
            return

        if kind == "progress":
            index, total = event[1:]
            self.progress.configure(value=index, maximum=total)
            self.progress_label.configure(text=f"{index}/{total}")
            self.apply_btn.configure(text=f"处理中… {index}/{total}")
            return

        if kind == "row":
            key, state, detail, output = event[1:]
            item = self.items.get(key)
            if item is None:
                return
            item.state = state
            item.detail = detail
            item.output = output
            self._update_row(key)
            if state == "done":
                self._append_log(f"OK  {item.path.name}  {detail}", "ok")
            elif state == "skipped":
                self._append_log(f"跳过 {item.path.name}：{detail}", "warn")
            else:
                self._append_log(f"失败 {item.path.name}：{detail}", "fail")
            return

        if kind == "done":
            self._finish(event[1])

    def _finish(self, summary):
        self.busy = False
        self.progress.configure(value=self.progress["maximum"])
        self.progress_label.configure(text="完成")
        for btn in (self.add_file_btn, self.add_dir_btn, self.clear_btn):
            btn.state(["!disabled"])
        self._set_tables_enabled(True)
        self._save_settings()
        self._rebuild_mapping_table()
        self.root.after(800, self._hide_progress_if_idle)

        text = (f"成功 {summary['done']} 个 · 跳过 {summary['skipped']} 个 · "
                f"失败 {summary['failed']} 个\n"
                f"共 {summary['lines']} 条线段 · "
                f"改色 {summary['colors']} 条 · 改宽 {summary['widths']} 条\n"
                f"输出：{summary['output']}")
        self._append_log(text, "ok" if summary["done"] else "muted")
        (messagebox.showinfo if summary["done"] else messagebox.showwarning)(
            "处理结果", text, parent=self.root)

    def _scan_worker(self):
        while True:
            key, path = self._scan_jobs.get()
            try:
                with open(path, "rb") as fh:
                    if fh.read(4) == OLE2_MAGIC:
                        self._events.put(("scan", key, None, None, "ole2",
                                          "OLE2 容器，不支持写回"))
                        continue
                doc = load(str(path))
                styles = _line_styles(doc)
                lines = sum(styles.values())
                state = "ready" if lines else "empty"
                detail = "" if lines else "没有 Line 图元"
                self._events.put(("scan", key, lines, styles, state, detail))
            except Exception as exc:
                self._events.put(("scan", key, None, None, "error",
                                  f"{type(exc).__name__}: {exc}"))

    # ---------------- 杂项 ----------------
    def _append_log(self, text: str, tag: str = ""):
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n", (tag,) if tag else ())
        lines = int(self.log.index("end-1c").split(".")[0])
        if lines > 1000:
            self.log.delete("1.0", "200.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _save_settings(self):
        data = {"output": self.output_dir.get()}
        try:
            SETTINGS_FILE.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8")
        except OSError:
            pass

    def _on_close(self):
        if self.busy and not messagebox.askyesno(
                "退出", "正在处理文件，确定退出吗？", parent=self.root):
            return
        self._save_settings()
        self.root.destroy()


def _install_exception_hook(root: tk.Tk):
    """Tk 回调异常不再静默：写日志文件 + 弹窗（windowed exe 无 stderr）。"""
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
    LineToolApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
