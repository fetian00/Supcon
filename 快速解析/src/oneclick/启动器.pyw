# -*- coding: utf-8 -*-
"""
HMI 组态文件批量提取工具 - 启动器（双击运行）
版本：V2.1（2026-09-23）

单一界面，两种数据源，功能按钮结构保持一致：
  模式一「项目文件夹提取」：添加项目根目录 → 自动定位 HMI\\OA*\\ 节点
                          → 提取 BGTemplate/POPPIC/PIC（复制，保留项目/OA 层级）
  ZIP 压缩包支持：        添加 ZIP 文件 → 自动定位 HMI\\OA*\\ 目标子文件夹
                          → 扁平提取到输出目录最底层目标文件夹
                          （如 …/HMI/OA0/POPPIC → 输出目录/POPPIC/，省略中间层级）

扫描预览直接展开到目标子文件夹层级，不显示中间 HMI/OA 目录。

核心逻辑位于同目录 data 文件夹：
  data/项目文件夹提取.py
  data/ZIP筛选提取.py
"""

import importlib.util
import json
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

SCRIPT_DIR = Path(__file__).resolve().parent   # oneclick/
# BUNDLE_DIR：随程序分发的资源根（源码目录 或 PyInstaller 解压目录）
# USER_DIR  ：用户可见的工作目录（exe 所在位置）；logs/config 写这里
BUNDLE_DIR = SCRIPT_DIR.parent
if getattr(sys, "frozen", False) or getattr(sys, "_MEIPASS", None):
    USER_DIR = Path(sys.executable).resolve().parent
else:
    USER_DIR = BUNDLE_DIR.parent         # 源码在 src\\ 下，logs/config 落在工具根
APP_DIR = BUNDLE_DIR                       # 兼容旧引用：资源根
CONFIG_PATH = USER_DIR / "config.json"
LOG_DIR = USER_DIR / "logs"


def _ensure_writable_out_dir(out_p: Path, log=None):
    """确保输出目录可创建；默认位置被系统拒绝时自动回退到 exe/脚本所在目录。

    背景：进程若运行在沙箱/受控上下文（如 AI 代理会话、Low Integrity 令牌），
    只有特定工作区可写，默认的「ZIP 同级目录」（桌面/文档/微信缓存等）会报
    [WinError 5] 拒绝访问。此时回退到工具自身目录（与 logs 同级，必定可写），
    并在日志里说明，避免整次交付直接失败。
    """
    def _can_create(p: Path) -> bool:
        try:
            (p / "PIC").mkdir(parents=True, exist_ok=True)
            return True
        except OSError:
            return False

    if _can_create(out_p):
        return out_p
    fallback = USER_DIR / "_解析输出"
    if fallback.resolve() != Path(out_p).resolve() and _can_create(fallback):
        if log:
            log(f"[输出目录] {out_p} 创建被拒（权限不足），"
                f"已自动回退到 {fallback}")
        return fallback
    raise RuntimeError(
        f"输出目录不可写：{out_p}\n"
        f"（[WinError 5] 拒绝访问：进程被安全策略/沙箱限制，或目录权限不足）\n"
        f"请在「输出目录」中改填一个可写位置，例如：{USER_DIR}")

def _load_config():
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}

def _save_config(cfg):
    try:
        CONFIG_PATH.write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass

# ============================================================
# 蓝色企业主题（参照 Apple 设计规范：Action Blue + 羊皮纸底板 + 极简无阴影）
# ============================================================
BLUE = {
    "bg": "#f5f5f7",          # canvas-parchment（Apple 招牌米白）
    "bg_card": "#ffffff",     # canvas（纯白卡片）
    "primary": "#0066cc",     # Action Blue（唯一交互色）
    "primary_dark": "#004999",
    "primary_light": "#e8f0fb",
    "border": "#e0e0e0",      # hairline（细分隔线）
    "text": "#1d1d1f",        # ink（近黑墨色）
    "text_sub": "#7a7a7a",    # ink-muted-48
}


def apply_theme(root):
    style = ttk.Style(root)
    try:
        style.theme_use("clam")  # clam 支持自定义配色（windows 原生主题无法改色）
    except Exception:
        pass

    root.configure(bg=BLUE["bg"])

    style.configure("Content.TFrame", background=BLUE["bg"])

    # 卡片式分栏容器
    style.configure("Card.TLabelframe", background=BLUE["bg_card"],
                    bordercolor=BLUE["border"],
                    relief="flat", borderwidth=1)
    style.configure("Card.TLabelframe.Label", background=BLUE["bg_card"],
                    foreground=BLUE["primary"], font=("Microsoft YaHei UI", 10, "bold"))

    # 主按钮：实心蓝
    style.configure("Primary.TButton", background=BLUE["primary"],
                    foreground="white", borderwidth=0,
                    focusthickness=0, padding=(16, 7))
    style.map("Primary.TButton",
              background=[("active", BLUE["primary_dark"]),
                          ("disabled", "#9DB8E8")],
              foreground=[("disabled", "#E4ECFB")])

    # 次按钮：蓝描边、白底
    style.configure("Sec.TButton", background=BLUE["bg_card"],
                    foreground=BLUE["primary"], borderwidth=1,
                    bordercolor=BLUE["primary"], padding=(14, 6))
    style.map("Sec.TButton",
              background=[("active", BLUE["primary_light"])])

    # 深色描边按钮（移除选中，危险弱化）
    style.configure("Danger.TButton", background=BLUE["bg_card"],
                    foreground="#DC2626", borderwidth=1,
                    bordercolor="#F0C4C4", padding=(14, 6))
    style.map("Danger.TButton", background=[("active", "#FEE2E2")])

    # 紧凑 utility 小按钮（Apple button-dark-utility 形态，浅灰底）
    style.configure("Utility.TButton", background=BLUE["primary_light"],
                    foreground=BLUE["primary_dark"], borderwidth=0,
                    padding=(12, 5), font=("Microsoft YaHei UI", 9))
    style.map("Utility.TButton",
              background=[("active", "#d4e3f7")])

    # Notebook 页签（向导步骤导航）
    style.configure("TNotebook", background=BLUE["bg"], borderwidth=0, tabmargins=(4, 4, 4, 0))
    style.configure("TNotebook.Tab",
                    background=BLUE["primary_light"], foreground=BLUE["text"],
                    padding=(14, 7), font=("Microsoft YaHei UI", 10))
    style.map("TNotebook.Tab",
              background=[("selected", BLUE["primary"])],
              foreground=[("selected", "#FFFFFF")])

    # 一层页签（HMI提取 / 格式解析）：大字，体现层次结构
    style.configure("Outer.TNotebook", background=BLUE["bg"],
                    borderwidth=0, tabmargins=(4, 4, 4, 0))
    style.configure("Outer.TNotebook.Tab",
                    background=BLUE["primary_light"], foreground=BLUE["text"],
                    padding=(22, 10), font=("Microsoft YaHei UI", 12, "bold"))
    style.map("Outer.TNotebook.Tab",
              background=[("selected", BLUE["primary"])],
              foreground=[("selected", "#FFFFFF")])

    # 二层页签（内部三步向导）：小字，弱于一层
    style.configure("Inner.TNotebook", background=BLUE["bg"],
                    borderwidth=0, tabmargins=(4, 4, 4, 0))
    style.configure("Inner.TNotebook.Tab",
                    background=BLUE["primary_light"], foreground=BLUE["text"],
                    padding=(12, 5), font=("Microsoft YaHei UI", 9))
    style.map("Inner.TNotebook.Tab",
              background=[("selected", BLUE["primary"])],
              foreground=[("selected", "#FFFFFF")])

    # Entry / 输入框
    style.configure("TEntry", fieldbackground="#FFFFFF",
                    bordercolor=BLUE["border"], lightcolor=BLUE["border"],
                    darkcolor=BLUE["border"], padding=4)

    # 树形预览
    style.configure("Treeview", background="#FFFFFF", fieldbackground="#FFFFFF",
                    foreground=BLUE["text"], rowheight=26,
                    bordercolor=BLUE["border"])
    style.configure("Treeview.Heading", background=BLUE["primary_light"],
                    foreground=BLUE["primary_dark"], font=("Microsoft YaHei UI", 10, "bold"),
                    relief="flat")
    style.map("Treeview",
              background=[("selected", BLUE["primary"])],
              foreground=[("selected", "#FFFFFF")])

    if "vista" in style.theme_names():
        # 列表框保留原生滚动，仅换色
        pass


# ---------- 动态加载 data 目录下的中文模块 ----------
DATA_DIR = SCRIPT_DIR  # 已平铺进 parser/，与启动器同目录


def _load_module(mod_name, file_name):
    path = DATA_DIR / file_name
    spec = importlib.util.spec_from_file_location(mod_name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


extract_hmi = _load_module("extract_hmi", "项目文件夹提取.py")
zip_picker = _load_module("zip_folder_picker", "ZIP筛选提取.py")

DEFAULT_TARGET_FOLDERS = extract_hmi.DEFAULT_TARGET_FOLDERS
extract_oa_nodes = extract_hmi.extract_oa_nodes
find_oa_nodes = extract_hmi.find_oa_nodes
list_zip_folders = zip_picker.list_zip_folders
find_zip_oa_nodes = zip_picker.find_zip_oa_nodes
extract_folder_flat = zip_picker.extract_folder_flat
collect_zip_targets = zip_picker.collect_zip_targets
extract_folder_from_source = zip_picker.extract_folder_from_source
collect_pic_pages = zip_picker.collect_pic_pages
extract_pic_file = zip_picker.extract_pic_file
extract_pic_files = zip_picker.extract_pic_files
extract_user_templates = zip_picker.extract_user_templates
extract_named_folders = zip_picker.extract_named_folders
dir_picker = _load_module("dir_picker", "目录选择.py")
pick_directory = dir_picker.pick_directory
canvas_builder = _load_module("svg_canvas", "SVG画布.py")
build_canvas = canvas_builder.build_canvas

# ---- SDFF 解析库（工程内 sdff/ 包，目录包需注册后 import）----
try:
    _pkg_init = (APP_DIR / "shared" / "sdff" / "__init__.py")
    _pkg_spec = importlib.util.spec_from_file_location("sdff", _pkg_init, submodule_search_locations=[str(APP_DIR / "shared" / "sdff")])
    sdff_pkg = importlib.util.module_from_spec(_pkg_spec)
    sys.modules["sdff"] = sdff_pkg
    _pkg_spec.loader.exec_module(sdff_pkg)
except Exception as _e:
    sdff_pkg = None

# ============================================================
# 主界面：项目文件夹 + ZIP 压缩包（单一标签页）
# ============================================================
class HmiExtractorTab(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.items = []                 # [{"kind": "folder"/"zip", "path": str}, ...]
        self.output_dir = tk.StringVar()
        self.folders_var = tk.StringVar(value=", ".join(DEFAULT_TARGET_FOLDERS))
        self._build_ui()
        self._load_prefs()

    def _build_ui(self):
        pad = {"padx": 12, "pady": 7}

        # ---- 顶部标题栏 ----
        frame_title = ttk.Frame(self)
        frame_title.pack(fill="x", **pad)
        ttk.Label(frame_title, text="HMI 组态文件批量提取",
                  font=("Microsoft YaHei UI", 15, "bold"),
                  background=BLUE["bg"], foreground=BLUE["text"]
                  ).pack(side="left", anchor="w")
        ttk.Label(frame_title, text="V2.1",
                  font=("Microsoft YaHei UI", 9),
                  background=BLUE["bg"],
                  foreground=BLUE["text_sub"]).pack(side="left", padx=(8, 0))
        ttk.Button(frame_title, text="日志", style="Sec.TButton",
                   command=self._open_log).pack(side="right")
        ttk.Label(frame_title, text="运行日志已保存为文件",
                  font=("Microsoft YaHei UI", 9),
                  background=BLUE["bg"],
                  foreground=BLUE["text_sub"]).pack(side="right", padx=(0, 6))

        # ---- 外层分组（类似表格合并单元格：HMI提取 | 格式解析）----
        self.gnb = ttk.Notebook(self, style="Outer.TNotebook")
        self.gnb.pack(fill="both", expand=True, **pad)

        # 分组一：HMI 提取（内含内层三步向导）
        self.ext_tab = ttk.Frame(self.gnb, style="Content.TFrame")
        self.gnb.add(self.ext_tab, text=" ① HMI 提取 ")

        # ---- 内层向导页签（三步）----
        self.nb = ttk.Notebook(self.ext_tab, style="Inner.TNotebook")
        self.nb.pack(fill="both", expand=True, padx=10, pady=10)

        # ===== 第 1 步：数据源选择 =====
        p1 = ttk.Frame(self.nb, padding=10, style="Content.TFrame")
        self.nb.add(p1, text=" 1 · 数据源 ")
        bar = ttk.Frame(p1, style="Content.TFrame")
        bar.pack(fill="x")
        ttk.Label(bar, text="文件夹", background=BLUE["bg"],
                  foreground=BLUE["text_sub"],
                  font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, 4))
        ttk.Button(bar, text="添加项目（单个）", style="Utility.TButton",
                   command=self._add_folder).pack(side="left", padx=2)
        ttk.Button(bar, text="添加父目录（多个项目）", style="Utility.TButton",
                   command=self._add_parent).pack(side="left", padx=2)
        ttk.Label(bar, text="ZIP", background=BLUE["bg"],
                  foreground=BLUE["text_sub"],
                  font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(14, 4))
        ttk.Button(bar, text="添加ZIP（单个/多个）", style="Utility.TButton",
                   command=self._add_zip).pack(side="left", padx=2)
        ttk.Button(bar, text="添加ZIP父目录", style="Utility.TButton",
                   command=self._add_zip_parent).pack(side="left", padx=2)
        ttk.Button(bar, text="移除选中", style="Danger.TButton",
                   command=self._remove_selected).pack(side="left", padx=(14, 2))
        self.lb_src = tk.Listbox(p1, height=8, selectmode=tk.EXTENDED,
                                 bg="#FFFFFF", fg=BLUE["text"],
                                 selectbackground=BLUE["primary"],
                                 selectforeground="#FFFFFF",
                                 relief="flat", highlightthickness=1,
                                 highlightbackground=BLUE["border"],
                                 highlightcolor=BLUE["border"],
                                 font=("Microsoft YaHei UI", 10))
        self.lb_src.pack(fill="both", expand=True, pady=(10, 6))
        ttk.Button(p1, text="下一步：输出设置 →", style="Primary.TButton",
                   command=lambda: self.nb.select(1)
                   ).pack(side="right", pady=(4, 0))

        # ===== 第 2 步：输出设置 =====
        p2 = ttk.Frame(self.nb, style="Content.TFrame", padding=10)
        self.nb.add(p2, text=" 2 · 输出设置 ")
        frm = ttk.Frame(p2, style="Content.TFrame")
        frm.pack(anchor="w", pady=(20, 8), padx=8)
        ttk.Label(frm, text="输出目录", background=BLUE["bg"],
                  foreground=BLUE["text_sub"], width=12).pack(side="left")
        ttk.Entry(frm, textvariable=self.output_dir, width=46).pack(
            side="left", padx=4)
        ttk.Button(frm, text="浏览…", style="Sec.TButton",
                   command=self._pick_output).pack(side="left", padx=4)
        frm2 = ttk.Frame(p2, style="Content.TFrame")
        frm2.pack(anchor="w", padx=8, pady=4)
        ttk.Label(frm2, text="提取子文件夹", background=BLUE["bg"],
                  foreground=BLUE["text_sub"], width=12).pack(side="left")
        ttk.Entry(frm2, textvariable=self.folders_var, width=46).pack(
            side="left", padx=4)
        ttk.Label(frm2, text="逗号分隔", background=BLUE["bg"],
                  foreground=BLUE["text_sub"],
                  font=("Microsoft YaHei UI", 8)).pack(side="left")
        ttk.Frame(p2, style="Content.TFrame").pack(expand=True)
        ttk.Button(p2, text="下一步：扫描与提取 →", style="Primary.TButton",
                   command=self._goto_scan
                   ).pack(side="right", padx=8)

        # ===== 第 3 步：扫描预览 + 提取 =====
        p3 = ttk.Frame(self.nb, style="Content.TFrame", padding=10)
        self.nb.add(p3, text=" 3 · 扫描与提取 ")
        self.tree = ttk.Treeview(p3, columns=("status",), show="tree headings")
        self.tree.heading("#0", text="数据源 / 目标文件夹")
        self.tree.heading("status", text="状态")
        self.tree.column("#0", width=640)
        self.tree.column("status", width=160, anchor="w")
        self.tree.pack(fill="both", expand=True, pady=(0, 8))
        ops = ttk.Frame(p3, style="Content.TFrame")
        ops.pack(fill="x")
        self.progress = ttk.Progressbar(ops, length=260, mode="determinate")
        self.progress.pack(side="left", pady=2)
        ttk.Frame(ops, style="Content.TFrame").pack(side="left", expand=True)
        self.btn_scan = ttk.Button(ops, text="扫描预览",
                                   style="Sec.TButton", command=self._scan)
        self.btn_scan.pack(side="left", padx=4)
        self.btn_extract = ttk.Button(ops, text="开始提取",
                                      style="Primary.TButton",
                                      command=self._extract)
        self.btn_extract.pack(side="left", padx=4)
        ttk.Frame(p3, style="Content.TFrame").pack(side="bottom", expand=False)
        ttk.Button(p3, text="← 上一步：输出设置", style="Sec.TButton",
                   command=lambda: self.nb.select(1)).pack(side="left", pady=(6, 0))
        ttk.Button(p3, text="完成 →", style="Primary.TButton",
                   command=lambda: self.gnb.select(1)).pack(side="right", pady=(6, 0))

        # ===== 分组二：格式解析（独立，不进入提取流程）=====
        p4 = ttk.Frame(self.gnb, style="Content.TFrame", padding=10)
        self.gnb.add(p4, text=" ② 格式解析 ")
        # 该页独立，使用自己的数据源输入，不依赖第 1 步
        rbar = ttk.Frame(p4, style="Content.TFrame")
        rbar.pack(fill="x", pady=(0, 8))
        ttk.Label(rbar, text="SDFF 工程 YAML / PIC 目录", background=BLUE["bg"],
                  foreground=BLUE["text_sub"], width=22).pack(side="left")
        self.sdff_input = tk.StringVar()
        ttk.Entry(rbar, textvariable=self.sdff_input, width=50).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Button(rbar, text="浏览…", style="Sec.TButton",
                   command=self._pick_sdff_src).pack(side="left", padx=4)
        rbar2 = ttk.Frame(p4, style="Content.TFrame")
        rbar2.pack(fill="x", pady=(0, 8))
        ttk.Label(rbar2, text="输出目录", background=BLUE["bg"],
                  foreground=BLUE["text_sub"], width=22).pack(side="left")
        self.sdff_out = tk.StringVar()
        ttk.Entry(rbar2, textvariable=self.sdff_out, width=50).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Button(rbar2, text="浏览…", style="Sec.TButton",
                   command=self._pick_sdff_out).pack(side="left", padx=4)

        # --- 功能块一：提取（扫描目录里的 .pic）---
        fb1 = ttk.LabelFrame(p4, text="提取 · 扫描 PIC 文件",
                             style="Card.TLabelframe")
        fb1.pack(fill="x", pady=(2, 8))
        b1 = ttk.Frame(fb1, style="Card.TLabelframe"); b1.pack(fill="x", padx=8, pady=8)
        ttk.Button(b1, text="扫描 PIC 文件", style="Utility.TButton",
                   command=self._sdff_scan).pack(side="left", padx=4)
        ttk.Button(b1, text="全选 / 取消全选", style="Utility.TButton",
                   command=self._sdff_toggle_all).pack(side="left", padx=4)
        ttk.Label(b1, text="Ctrl/Shift 可多选", background=BLUE["bg_card"],
                  foreground=BLUE["text_sub"],
                  font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(10, 4))
        self.lb_pic = tk.Listbox(b1, selectmode="extended", height=6,
                                 bg="#fff", fg=BLUE["text"],
                                 selectbackground=BLUE["primary"],
                                 selectforeground="#fff", relief="flat",
                                 highlightthickness=1,
                                 highlightbackground=BLUE["border"],
                                 highlightcolor=BLUE["border"],
                                 font=("Microsoft YaHei UI", 9))
        self.lb_pic.pack(fill="both", expand=True, padx=4, pady=(6, 0))

        # --- 功能块二：解析并导出图元级 JSON ---
        fb2 = ttk.LabelFrame(p4, text="解析 · 导出图元级 JSON",
                             style="Card.TLabelframe")
        fb2.pack(fill="both", expand=True, pady=(2, 8))
        b2h = ttk.Frame(fb2, style="Card.TLabelframe"); b2h.pack(fill="x", padx=8, pady=(8, 2))
        ttk.Button(b2h, text="解析选中 → 导出 JSON", style="Primary.TButton",
                   command=self._sdff_parse).pack(side="left", padx=4)
        ttk.Button(b2h, text="渲染查看 SVG", style="Sec.TButton",
                   command=self._sdff_svg).pack(side="left", padx=4)
        self.pr_parse = ttk.Progressbar(b2h, length=180, mode="determinate")
        self.pr_parse.pack(side="left", padx=(14, 4))
        ttk.Frame(b2h, style="Card.TLabelframe").pack(side="left", expand=True)
        self.tr_pic = ttk.Treeview(fb2, columns=("shapes", "tags", "size"),
                                   show="tree headings", height=7)
        for c, w, t in (("shapes", 90, "图元"), ("tags", 120, "位号"),
                        ("size", 90, "KB")):
            self.tr_pic.heading(c, text=t)
            self.tr_pic.column(c, width=w, anchor="center")
        self.tr_pic.heading("#0", text="PIC 文件"); self.tr_pic.column("#0", width=360)
        self.tr_pic.pack(fill="both", expand=True, padx=8, pady=(2, 6))
        ttk.Label(fb2, text="每个 PIC 会生成同名 _out.json：全量原始字段（raw，含 arPoint 顶点 / "
                            "Chord 贝塞尔轮廓 / 线型 / 旋转）+ Group 嵌套树，JSON 即无损中间格式",
                  background=BLUE["bg_card"], foreground=BLUE["text_sub"],
                  font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=8, pady=(0, 6))

        # --- 功能块三：打开输出 / 返回 ---
        fb3 = ttk.LabelFrame(p4, text="交付",
                             style="Card.TLabelframe")
        fb3.pack(fill="x", pady=(2, 8))
        b3 = ttk.Frame(fb3, style="Card.TLabelframe"); b3.pack(fill="x", padx=8, pady=8)
        ttk.Button(b3, text="打开输出目录", style="Sec.TButton",
                   command=self._sdff_open_out).pack(side="left", padx=4)
        ttk.Button(b3, text="← 返回 HMI 提取", style="Sec.TButton",
                   command=lambda: self.gnb.select(0)).pack(side="right", padx=4)

    def _restart(self):
        """清空本次数据源与预览，回到第一步。"""
        self.items.clear()
        self.lb_src.delete(0, tk.END)
        self.tree.delete(*self.tree.get_children())
        self.nb.select(0)
        self.log("[#] 已清空，开始新一轮提取")

    def _goto_scan(self):
        self.nb.select(2)

    # ---------- SDFF 解析页 ----------
    def _pick_sdff_src(self):
        p = pick_directory(self, "选择含 .pic 的目录（或工程 ZIP 所在目录）",
                           self.sdff_input.get().strip())
        if p:
            self.sdff_input.set(p)

    def _pick_sdff_out(self):
        p = pick_directory(self, "选择解析输出目录",
                           self.sdff_out.get().strip())
        if p:
            self.sdff_out.set(p)

    def _sdff_scan(self):
        """扫描输入目录下的所有 .pic 文件。"""
        src = self.sdff_input.get().strip()
        if not src:
            messagebox.showwarning("提示", "请先选择 SDFF PIC 目录。")
            return
        self._pic_files = []
        self.lb_pic.delete(0, tk.END)
        base = Path(src)
        for f in sorted(base.rglob("*.pic")):
            self._pic_files.append(f)
            self.lb_pic.insert(tk.END, str(f))
        self.log(f"[SDFF] 扫描到 {len(self._pic_files)} 个 .pic 文件")
        messagebox.showinfo("扫描完成", f"扫描到 {len(self._pic_files)} 个 .pic 文件")

    def _sdff_load_doc(self, path):
        """加载单个 pic 并返回 (svc_doc, meta)。meta: 图元数/位号数/尺寸。"""
        if sdff_pkg is None:
            raise RuntimeError("SDFF 解析库不可用")
        doc = sdff_pkg.load(path)
        shapes = list(sdff_pkg.iter_shapes(doc.shapes))
        tags = sdff_pkg.referenced_tags(doc)
        pi = doc.page_info or {}
        meta = {"shapes": len(shapes), "tags": len(tags),
                "w": pi.get("docWidth"), "h": pi.get("docHeight")}
        # 位号台账：就近中文标签 + 绑定字段（extract_page），放进 meta 供导出用
        try:
            ex = sdff_pkg.extract_page(doc, str(path), label_radius=200.0)
            meta["bindings"] = list(ex.bindings)
        except Exception:
            meta["bindings"] = []
        return doc, meta

    def _sdff_toggle_all(self):
        """全选 / 取消全选 PIC 列表。"""
        if not getattr(self, "_pic_files", None):
            messagebox.showwarning("提示", "请先扫描 PIC 文件。")
            return
        if self.lb_pic.curselection():
            self.lb_pic.selection_clear(0, tk.END)
        else:
            self.lb_pic.selection_set(0, tk.END)

    def _sdff_parse(self):
        """批量解析所选 .pic → 图元/位号展示 → 导出图元级 JSON。"""
        if not getattr(self, "_pic_files", None):
            messagebox.showwarning("提示", "请先扫描 PIC 文件。")
            return
        out = self.sdff_out.get().strip()
        if not out:
            messagebox.showwarning("提示", "请先选择输出目录。")
            return
        sel = self.lb_pic.curselection()
        files = [self._pic_files[i] for i in sel] if sel else self._pic_files
        self.tr_pic.delete(*self.tr_pic.get_children())
        self.pr_parse.config(value=0)
        total = len(files) or 1
        ok = err = 0
        out_p = Path(out); out_p.mkdir(parents=True, exist_ok=True)
        for i, f in enumerate(files):
            try:
                doc, meta = self._sdff_load_doc(f)
                self._sdff_dump_full(doc, meta, f.stem, out_p)
                kb = round(f.stat().st_size / 1024, 1)
                self.tr_pic.insert("", "end", text=f.name, values=(
                    meta["shapes"], meta["tags"], kb))
                ok += 1
            except Exception as e:
                self.tr_pic.insert("", "end", text=f.name, values=("-", "-", "-"))
                self.log(f"[SDFF][错误] {f.name}: {e}")
                err += 1
            self.pr_parse.config(value=int((i + 1) * 100 // total))
            self.master.update_idletasks()
        msg = f"解析完成：成功 {ok}，失败 {err} → {out_p}"
        self.log("[SDFF] " + msg)
        messagebox.showinfo("解析完成", msg)

    def _sdff_svg(self):
        """把所选 .pic 渲染成独立 SVG 矢量图，输出到输出目录。"""
        if not getattr(self, "_pic_files", None):
            messagebox.showwarning("提示", "请先扫描 PIC 文件。")
            return
        out = self.sdff_out.get().strip()
        if not out:
            messagebox.showwarning("提示", "请先选择输出目录。")
            return
        if sdff_pkg is None:
            messagebox.showwarning("提示", "SDFF 解析库不可用。")
            return
        sel = self.lb_pic.curselection()
        files = [self._pic_files[i] for i in sel] if sel else self._pic_files
        out_p = Path(out); out_p.mkdir(parents=True, exist_ok=True)
        self.pr_parse.config(value=0)
        total = len(files) or 1
        ok = err = 0
        for i, f in enumerate(files):
            try:
                doc = sdff_pkg.load(f)
                svg = sdff_pkg.to_svg(doc)
                dst = out_p / f"{f.stem}.svg"
                dst.write_text(svg, encoding="utf-8")
                ok += 1
                self.log(f"[SDFF] SVG 已生成 → {dst}")
            except Exception as e:
                self.log(f"[SDFF][错误] SVG {f.name}: {e}")
                err += 1
            self.pr_parse.config(value=int((i + 1) * 100 // total))
            self.master.update_idletasks()
        msg = f"SVG 渲染完成：成功 {ok}，失败 {err} → {out_p}"
        self.log("[SDFF] " + msg)
        messagebox.showinfo("渲染完成", msg)

    # ---------- 拖拽 ZIP 一键流水线 ----------
    @staticmethod
    def _split_dnd_files(data):
        """解析 tkinterdnd2 的文件列表：空格分隔，含空格的路径用 {} 包裹。"""
        out, buf, depth = [], [], 0
        for ch in data:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            elif ch == " " and depth == 0:
                if buf:
                    out.append("".join(buf))
                    buf = []
            else:
                buf.append(ch)
        if buf:
            out.append("".join(buf))
        return out

    def _drop_overlay(self):
        """全窗拖放提示层（惰性创建，拖入时盖住整个窗口）。"""
        if getattr(self, "_dnd_layer", None) is None:
            self._dnd_layer = tk.Label(
                self.master,
                text="松开鼠标，开始一键处理\n提取 PIC → 解析 JSON / SVG → 打开画布",
                font=("Microsoft YaHei UI", 14, "bold"),
                background=BLUE["primary"], foreground="white",
                cursor="based_arrow_down")
        return self._dnd_layer

    def _on_drag_enter(self, event=None):
        layer = self._drop_overlay()
        layer.place(relx=0, rely=0, relwidth=1, relheight=1)
        layer.lift()
        return "copy"

    def _on_drag_leave(self, event=None):
        layer = getattr(self, "_dnd_layer", None)
        if layer is not None:
            layer.place_forget()

    def _on_drop(self, event):
        self._on_drag_leave()
        data = getattr(event, "data", "") or ""
        paths = [p for p in self._split_dnd_files(data)
                 if p.lower().endswith(".zip")]
        if not paths:
            messagebox.showwarning("提示", "请拖入 ZIP 压缩包（.zip）。")
            return
        self.gnb.select(1)  # 切到解析页展示进度
        # Tk 变量在主线程读好再传给工作线程
        threading.Thread(target=self._pipeline_zip,
                         args=(paths, self.sdff_out.get().strip()),
                         daemon=True).start()

    def _pipeline_zip(self, zip_paths, out_txt=""):
        """一键流水线：提取 ZIP → 扫描 PIC → 解析 JSON + 渲染 SVG → 画布 → 浏览器。"""
        def log(m):
            self.master.after(0, self.log, m)

        def prog(v):
            self.master.after(0, self.pr_parse.config, {"value": v})

        try:
            if sdff_pkg is None:
                raise RuntimeError("SDFF 解析库不可用")
            folders = list(DEFAULT_TARGET_FOLDERS)
            # out_txt 由主线程读取后传入（工作线程不访问 Tk 变量）
            # 输出目录未指定时，落到第一个 ZIP 同级目录
            out_p = Path(out_txt) if out_txt else \
                Path(zip_paths[0]).parent / "_解析输出"
            # 输出目录可能因安全策略/沙箱不可写（WinError 5）：
            # 先确保可创建，被拒时自动回退到 exe/脚本所在目录
            out_p = _ensure_writable_out_dir(out_p, log)
            # 按文件类型分目录：PIC=提取的原始画面，JSON=图元级数据，SVG=矢量图
            pic_dir = out_p / "PIC"
            json_dir = out_p / "JSON"
            svg_dir = out_p / "SVG"
            for d in (pic_dir, json_dir, svg_dir):
                d.mkdir(parents=True, exist_ok=True)
            log(f"[流水线] 输出目录 {out_p}（PIC / JSON / SVG 分类存放）")

            # 1) 提取 ZIP 内 HMI\OA*\ 目标文件夹（含内嵌压缩包）
            prog(0)
            n_files = 0
            for zp in zip_paths:
                targets = collect_zip_targets(zp, folders)
                if not targets:
                    log(f"[流水线][跳过] {Path(zp).name}："
                        f"未找到 HMI\\OA*\\ 目标文件夹")
                    continue
                for tg in targets:
                    st = extract_folder_from_source(
                        tg["src"], tg["folder"], str(pic_dir), log=log)
                    n_files += st["files"]
            log(f"[流水线] 提取完成：{n_files} 个文件")

            # 1.5) 提取 UserTemplate（位号面板/阀门模板），渲染 RefTemplate 展开要用
            n_tpl = 0
            for zp in zip_paths:
                try:
                    st_tpl = extract_user_templates(zp, str(out_p), log=log)
                    n_tpl += st_tpl.get("files", 0)
                except Exception as _e:
                    log(f"[流水线][警告] UserTemplate 提取失败 {Path(zp).name}: {_e}")
            if n_tpl:
                log(f"[流水线] UserTemplate 提取 {n_tpl} 个 .template -> {out_p}/UserTemplate")

            # 2) 扫描提取结果中的 PIC
            pics = sorted(pic_dir.rglob("*.pic"))
            if not pics:
                raise RuntimeError("未在提取结果中找到 .pic 文件")
            log(f"[流水线] 发现 {len(pics)} 个 PIC")
            self.master.after(0, self._set_pic_files, pics)

            # 3) 解析 JSON + 渲染 SVG
            self.master.after(0, lambda: self.tr_pic.delete(
                *self.tr_pic.get_children()))
            ok = err = 0
            total = len(pics) or 1
            for i, f in enumerate(pics):
                try:
                    doc, meta = self._sdff_load_doc(f)
                    self._sdff_dump_full(doc, meta, f.stem, json_dir)
                    svg = sdff_pkg.to_svg(doc)
                    (svg_dir / f"{f.stem}.svg").write_text(svg, encoding="utf-8")
                    self.master.after(0, self.tr_pic.insert, "", "end",
                                      text=f.name,
                                      values=(meta["shapes"], meta["tags"],
                                              round(f.stat().st_size / 1024, 1)))
                    ok += 1
                except Exception as e:
                    log(f"[流水线][错误] {f.name}: {e}")
                    err += 1
                prog(int((i + 1) * 100 // total))
            log(f"[流水线] 解析完成：成功 {ok}，失败 {err}")

            # 4) 生成画布并打开浏览器
            svgs = sorted(svg_dir.glob("*.svg"))
            if not svgs:
                raise RuntimeError("没有生成 SVG，无法打开画布")
            html = build_canvas([(p.stem, p) for p in svgs],
                                title="HMI 画面总览")
            html_path = out_p / "_画布.html"
            html_path.write_text(html, encoding="utf-8")
            prog(100)
            log(f"[流水线] 画布已生成 → {html_path}")
            self.master.after(0, lambda: messagebox.showinfo(
                "一键处理完成",
                f"PIC {ok} 个解析完成，SVG {len(svgs)} 张。\n"
                f"画布已在浏览器打开：{html_path}"))
            webbrowser.open(html_path.as_uri())
        except Exception as exc:
            log(f"[流水线][失败] {exc}")
            self.master.after(0, lambda: messagebox.showerror(
                "一键处理失败", str(exc)))

    def _set_pic_files(self, pics):
        """把 PIC 列表同步到界面（列表 + 输入目录），供后续单独操作。"""
        self._pic_files = list(pics)
        self.lb_pic.delete(0, tk.END)
        for f in self._pic_files:
            self.lb_pic.insert(tk.END, f.name)
        if self._pic_files:
            self.sdff_input.set(str(self._pic_files[0].parent))

    def _sdff_dump_full(self, doc, meta, stem, out_p: Path):
        """把一个 .pic 导出成图元级完整 JSON（结构同 _out.json 样例）。"""
        doc_info = getattr(doc, "doc_info", None) or {}
        pi = getattr(doc, "page_info", None) or {}
        streams = {}
        for name in ("DocInfo", "PageInfo", "Shape", "Tag", "Text"):
            streams[name] = name in getattr(doc, "streams", {})
        # 就近中文标签 / 位号台账（页面级，供整页补充信息）
        page_records = meta.get("bindings") or []
        ref_tags = []
        try:
            ref_tags = sdff_pkg.referenced_tags(doc)
        except Exception:
            pass
        colors = []
        shapes = []
        page_bg = pi.get("backColor")
        if page_bg:
            try:
                colors.append(sdff_pkg.colorref(page_bg))
            except Exception:
                pass
        for sh in sdff_pkg.iter_shapes(doc.shapes):
            clsid = sh.get("clsid")
            box = sdff_pkg.bbox(sh)
            tag = sdff_pkg.shape_tag(sh)
            text = sh.get("content")
            if isinstance(text, bytes):
                text = text.decode("gbk", "replace")
            # 颜色：fillColor/edgeColor/fontColor/backColor（Windows COLORREF → #RRGGBB）
            garb = {}
            for ck in ("fillColor", "edgeColor", "fontColor", "backColor"):
                raw = sh.get(ck)
                if raw is not None:
                    try:
                        garb[ck] = sdff_pkg.colorref(raw)
                    except Exception:
                        pass
            # 字体
            lf = {}
            try:
                lf = sdff_pkg.logfont(sh)
            except Exception:
                lf = {}
            # 图层与动作品
            ani_labels = []
            ani = sh.get("ani")
            if isinstance(ani, (list, tuple)):
                ani_labels = [str(x) for x in ani if x is not None]
            elif isinstance(ani, dict):
                ani_labels = [str(x) for x in ani.values() if x is not None]
            # 位号就近标签（在整页提取的 bindings 里命中本图元）
            label_near = None
            binding = next((b for b in page_records
                            if getattr(b, "shape_name", None) == sh.get("name")), None)
            if binding is not None:
                label_near = getattr(binding, "nearest_label", None)
                if getattr(binding, "nearest_distance", None) is not None and \
                   not label_near:
                    label_near = getattr(binding, "nearest_label", None)
            shapes.append({
                "name": sh.get("name"),
                "clsid": self._sdff_jstr(clsid),
                "box": [int(v) for v in box] if box else None,
                "tag": tag,
                "text": text,
                "layer": sh.get("layer"),
                "colors": garb or None,
                "font": lf or None,
                "animation": ani_labels or None,
                "nearest_label": label_near,
                # 全量原始字段（Array/bytes → hex，可逆）：arPoint 顶点、
                # Chord 的 rawData 贝塞尔轮廓、edgeWidth/backStyle/arrowType 等
                # 渲染所需的全部几何与样式信息都在这里，JSON 即无损中间格式
                "raw": sdff_pkg.dump_value(sh),
            })
        out = {
            "file": Path(doc.path).name if getattr(doc, "path", None) else f"{stem}.pic",
            "docWidth": pi.get("docWidth") or meta.get("w"),
            "docHeight": pi.get("docHeight") or meta.get("h"),
            "template": pi.get("strTemplateName") or doc_info.get("strTemplateName"),
            "background_color": colors[0] if colors else None,
            "title": pi.get("title"),
            "layerNames": pi.get("layerNames"),
            "streams_present": [k for k, v in streams.items() if v],
            "shape_count_top": len(getattr(doc, "shapes", []) or []),
            "shape_count_total": meta.get("shapes"),
            "tag_count": meta.get("tags"),
            "tags_referenced": sorted(set(ref_tags)) if ref_tags else None,
            "bindings": [{
                "tag": getattr(b, "tag", None),
                "shape": getattr(b, "shape_name", None),
                "layer": getattr(b, "layer", None),
                "x": getattr(b, "x", None),
                "y": getattr(b, "y", None),
                "field": getattr(b, "field", None),
                "nearest_label": getattr(b, "nearest_label", None),
                "nearest_distance": getattr(b, "nearest_distance", None),
            } for b in page_records] or None,
            "shapes": shapes,
            # Group 嵌套树（顶层图元含 shapes 子列表，深度可达 5）：
            # z-order 与父子关系全保留；实测 Group 无平移/旋转变换，
            # 扁平 shapes 列表与 tree 渲染等价，tree 仅供结构查阅
            "tree": [sdff_pkg.dump_value(s) for s in (getattr(doc, "shapes", []) or [])],
        }
        # 兜底建目录：调用方可能尚未创建（_sdff_dump_full 是公共导出接口，
        # 独立调用时不该因目录缺失而抛 FileNotFoundError）
        try:
            out_p.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        p = out_p / f"{stem}_out.json"
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        self.log(f"[SDFF] 完整图元 JSON → {p}")

    def _sdff_jstr(self, v):
        """把 clsid(Array/bytes) 归一成可 JSON 序列化的结构，形态同 _out.json 样例。"""
        if v is None:
            return None
        flag = getattr(v, "flag", None)
        data = getattr(v, "data", None)
        if data is not None:
            try:
                return {"__array__": len(data), "flag": int(flag) if flag is not None else 0,
                        "hex": data.hex()}
            except Exception:
                return str(data)
        if isinstance(v, bytes):
            return {"__array__": len(v), "flag": 0, "hex": v.hex()}
        return repr(v)

    def _sdff_open_out(self):
        import subprocess
        out = self.sdff_out.get().strip()
        if out and Path(out).exists():
            subprocess.Popen(["explorer", out])
        else:
            messagebox.showwarning("提示", "输出目录无效或不存在。")

    def _open_log(self):
        import subprocess
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.Popen(["notepad", str(self._log_file())])
        except Exception:
            messagebox.showinfo("日志", f"日志保存于：{self._log_file()}")

    def _log_file(self):
        import datetime as _dt
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        return LOG_DIR / ("run_%s.log" % _dt.datetime.now().strftime("%Y%m%d"))

    def _log_now(self):
        import datetime as _dt
        return _dt.datetime.now().strftime("%H:%M:%S")

    def log(self, msg):
        import datetime as _dt
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with self._log_file().open("a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (_dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg))
        except Exception:
            pass

    # ---------- 配置持久化 ----------
    def _load_prefs(self):
        cfg = _load_config()
        if cfg.get("output_dir"):
            self.output_dir.set(cfg["output_dir"])
        if cfg.get("folders_var"):
            self.folders_var.set(cfg["folders_var"])
        for it in cfg.get("items", []):
            if not isinstance(it, dict):
                continue
            kind, p = it.get("kind", "folder"), it.get("path")
            if not p:
                continue
            try:
                norm = str(Path(p).resolve())
            except Exception:
                continue
            self.items.append({"kind": kind, "path": norm})
            icon = "📁" if kind == "folder" else "📦"
            self.lb_src.insert(tk.END, f"{icon} {norm}")

    def _save_prefs(self):
        _save_config({
            "output_dir": self.output_dir.get().strip(),
            "folders_var": self.folders_var.get().strip(),
            "items": [{"kind": i["kind"], "path": i["path"]} for i in self.items],
        })

    # ---------- 数据源管理 ----------
    def _add_folder(self):
        path = pick_directory(self, "选择项目根目录")
        if path:
            self._add_items([("folder", path)])

    def _add_parent(self):
        path = pick_directory(self, "选择父目录（其下每个子文件夹视为一个项目）")
        if not path:
            return
        children = [p for p in Path(path).iterdir() if p.is_dir()]
        if not children:
            messagebox.showinfo("提示", "该目录下没有子文件夹。")
            return
        self._add_items([("folder", str(p)) for p in children])

    def _add_zip(self):
        paths = filedialog.askopenfilenames(
            title="选择 ZIP 压缩包",
            filetypes=[("ZIP 压缩包", "*.zip"), ("所有文件", "*.*")])
        if paths:
            self._add_items([("zip", p) for p in paths])

    def _add_zip_parent(self):
        path = pick_directory(self, "选择父目录（导入其下所有 ZIP 文件）")
        if not path:
            return
        root = Path(path)
        zips = [p for p in root.rglob("*.zip")
                if p.is_file() and p.suffix.lower() == ".zip"]
        if not zips:
            messagebox.showinfo("提示", "该目录下没有找到 ZIP 文件。")
            return
        self._add_items([("zip", str(p)) for p in sorted(zips)])

    def _add_items(self, new_items):
        existing = {(i["kind"], i["path"]) for i in self.items}
        added = 0
        for kind, p in new_items:
            norm = str(Path(p).resolve())
            if (kind, norm) in existing:
                continue
            self.items.append({"kind": kind, "path": norm})
            self.lb_src.insert(tk.END, f"{'📁' if kind == 'folder' else '📦'} {norm}")
            existing.add((kind, norm))
            added += 1
        if added == 0:
            messagebox.showinfo("提示", "所选数据源已在列表中。")
        else:
            self._save_prefs()

    def _remove_selected(self):
        for idx in reversed(self.lb_src.curselection()):
            self.lb_src.delete(idx)
            del self.items[idx]
        self._save_prefs()

    def _pick_output(self):
        path = pick_directory(self, "选择输出目录", self.output_dir.get().strip())
        if path:
            self.output_dir.set(path)
            self._save_prefs()

    def _folders(self):
        return [p.strip() for p in self.folders_var.get().split(",") if p.strip()]

    def set_busy(self, busy):
        state = "disabled" if busy else "normal"
        self.btn_scan.config(state=state)
        self.btn_extract.config(state=state)
        if not busy:
            self.progress.config(value=0)

    # ---------- 扫描预览 ----------
    def _scan(self):
        if not self.items:
            messagebox.showwarning("提示", "请先添加至少一个项目根目录或 ZIP 文件。")
            return
        folders = self._folders()
        if not folders:
            messagebox.showwarning("提示", "请填写要提取的子文件夹名。")
            return
        self.tree.delete(*self.tree.get_children())
        self.set_busy(True)

        def work():
            # 工作线程只做扫描与文件日志，Tk 操作全部回主线程（finish）
            results = []      # [(item, nodes/targets)]
            for item in list(self.items):
                cached = item.get("_scan") if item.get("_scan_key") == tuple(folders) else None
                if item["kind"] == "folder":
                    proot = item["path"]
                    if cached is not None:
                        self.log(f"[缓存] 复用上次扫描：{proot}")
                        nodes = cached
                    else:
                        self.log(f"扫描 {proot} ...")
                        try:
                            nodes = find_oa_nodes(proot, target_folders=folders)
                        except Exception as exc:
                            self.log(f"[错误] {exc}")
                            continue
                        item["_scan"] = nodes
                        item["_scan_key"] = tuple(folders)
                    if not nodes:
                        self.log(f"[提示] {Path(proot).name}：未找到 HMI\\OA* 节点")
                    results.append((item, nodes))
                else:
                    zp = item["path"]
                    if cached is not None:
                        self.log(f"[缓存] 复用上次扫描：{Path(zp).name}")
                        targets = cached
                    else:
                        self.log(f"扫描 {Path(zp).name}（含内嵌压缩包）...")
                        try:
                            targets = collect_zip_targets(zp, folders)
                        except Exception as exc:
                            self.log(f"[错误] 读取 {Path(zp).name} 失败：{exc}")
                            continue
                        item["_scan"] = targets
                        item["_scan_key"] = tuple(folders)
                    if not targets:
                        self.log(f"[提示] {Path(zp).name}：未找到 HMI\\OA* 节点")
                    results.append((item, targets))
            self.master.after(0, finish, results)

        def finish(results):
            total = 0
            for item, data in results:
                pid = self._source_row(item, data)
                if not data:
                    continue
                for t in folders:
                    if item["kind"] == "folder":
                        any_hit = any(n["found"].get(t) for n in data)
                    else:
                        any_hit = any(tg["folder"].split("/")[-1].upper() == t.upper()
                                      for tg in data)
                    mark = "✓ 存在" if any_hit else "✗ 缺失"
                    self.tree.insert(pid, "end", text=f"    - {t}",
                                     values=(mark,))
                total += 1
            self.log(f"扫描完成，共扫描 {total} 个数据源。")
            self.set_busy(False)
            messagebox.showinfo("扫描完成", f"共扫描 {total} 个数据源，请核对预览。")
        threading.Thread(target=work, daemon=True).start()

    def _source_row(self, item, nodes):
        """插入数据源根节点并展开。"""
        icon = "📁" if item["kind"] == "folder" else "📦"
        return self.tree.insert("", "end",
                                text=f"{icon} {Path(item['path']).name}",
                                values=("",), open=bool(nodes))

    @staticmethod
    def _folder_stats(folder: Path):
        """统计文件夹内文件数与总字节数。"""
        n, size = 0, 0
        for f in folder.rglob("*"):
            if f.is_file():
                n += 1
                try:
                    size += f.stat().st_size
                except OSError:
                    pass
        return n, size

    def _write_csv(self, out: Path, target_names):
        """提取结束后在运行日志目录生成统计清单 CSV。"""
        import csv as _csv
        import datetime as _dt
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        csv_path = LOG_DIR / ("提取清单_%s.csv" % _dt.datetime.now().strftime("%Y%m%d_%H%M%S"))
        headers = ["目标文件夹", "文件数", "大小(KB)", "提取路径"]
        rows = []
        for name in target_names:
            d = out / name
            if not d.is_dir():
                continue
            n, size = self._folder_stats(d)
            rows.append([name, n, round(size / 1024, 1), str(d)])
        try:
            with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
                w = _csv.writer(f)
                w.writerow(headers)
                w.writerows(rows)
            self.log(f"[清单] 已生成统计清单：{csv_path}")
        except Exception as exc:
            self.log(f"[错误] 生成 CSV 清单失败：{exc}")

    # ---------- 提取 ----------
    def _extract(self):
        if not self.items:
            messagebox.showwarning("提示", "请先添加至少一个项目根目录或 ZIP 文件。")
            return
        if not self.output_dir.get().strip():
            messagebox.showwarning("提示", "请先选择输出目录。")
            return
        folders = self._folders()
        if not folders:
            messagebox.showwarning("提示", "请填写要提取的子文件夹名。")
            return
        self.set_busy(True)
        # Tk 变量在主线程读取后传入工作线程（工作线程不碰 Tk）
        out = self.output_dir.get().strip()
        items = list(self.items)

        def work():
            try:
                total_n = len(items) or 1
                stats = {"projects": 0, "oa_nodes": 0, "folders": 0,
                         "skipped_missing": 0, "errors": 0, "zip_files": 0}
                done = 0
                for item in items:
                    if item["kind"] == "folder":
                        _, st = extract_oa_nodes(
                            [item["path"]], out,
                            target_folders=folders, log=self.log)
                        for k in ("projects", "oa_nodes", "folders",
                                  "skipped_missing", "errors"):
                            stats[k] += st[k]
                    else:
                        stats["projects"] += 1
                        zp = item["path"]
                        targets = collect_zip_targets(zp, folders)
                        if targets:
                            for tg in targets:
                                st = extract_folder_from_source(
                                    tg["src"], tg["folder"], out, log=self.log)
                                stats["folders"] += 1
                                stats["zip_files"] += st["files"]
                                stats["errors"] += st["errors"]
                        else:
                            self.log(
                                f"[提示] {Path(zp).name}（含内嵌压缩包）：未找到 HMI\\OA* 目标文件夹，已跳过")
                    done += 1
                    val = int(done * 100 // total_n)
                    self.master.after(0, self.progress.config, {"value": val})
                self.master.after(0, self.progress.config, {"value": 100})
                self._write_csv(Path(out), folders)
                self.master.after(0, finish, stats)
            except Exception as exc:
                self.master.after(0, fail, str(exc))

        def finish(stats):
            self._save_prefs()
            self.set_busy(False)
            self.gnb.select(1)
            if stats["errors"] == 0:
                messagebox.showinfo("提取完成", "提取成功")
            else:
                messagebox.showwarning(
                    "提取完成",
                    f"提取完成，但有 {stats['errors']} 个错误，详见运行日志。")

        def fail(msg):
            self.set_busy(False)
            messagebox.showerror("提取失败", msg)
        threading.Thread(target=work, daemon=True).start()


# ============================================================
# 主窗口
# ============================================================
class HmiExtractorApp:
    def __init__(self, root):
        self.root = root
        apply_theme(root)
        root.title("HMI 组态文件批量提取工具  V2.1")
        root.geometry("1020x760")
        root.minsize(880, 640)
        self.tab = HmiExtractorTab(root)
        self.tab.pack(fill="both", expand=True, padx=8, pady=8)
        self._setup_dnd(root)

    def _setup_dnd(self, root):
        """整窗注册拖放：拖入 .zip 触发一键流水线（缺 tkinterdnd2 时静默降级）。"""
        try:
            from tkinterdnd2 import DND_FILES
            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<Drop>>", self.tab._on_drop)
            root.dnd_bind("<<DragEnter>>", self.tab._on_drag_enter)
            root.dnd_bind("<<DragLeave>>", self.tab._on_drag_leave)
            self.tab.dnd_ready = True
        except Exception as e:
            self.tab.dnd_ready = False
            print("拖放功能不可用（pip install tkinterdnd2）：", e)


def main():
    try:
        from tkinterdnd2 import TkinterDnD
        root = TkinterDnD.Tk()   # 支持整窗拖放
    except Exception:
        root = tk.Tk()
    HmiExtractorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()