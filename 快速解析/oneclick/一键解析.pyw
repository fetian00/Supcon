# -*- coding: utf-8 -*-
"""
HMI 一键解析启动器（独立小工具，与「启动器.pyw」主程序互不依赖）
版本：V2.2（2026-09-24）

把工程备份 ZIP 拖进窗口：
  先列出 HMI\\OA*\\ 目标文件夹下的全部页面 .pic（含嵌套压缩包）
  → 用户勾选需要的页面 → 点「开始交付」才提取/解析/渲染
  → 生成无限画布 HTML 并在浏览器打开

复用主程序（启动器.pyw）的解析/导出实现，本文件只做界面与流程编排。
依赖：tkinterdnd2（pip install tkinterdnd2，缺失时自动降级为手动选文件）
"""

import importlib.util
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

APP_DIR = Path(__file__).resolve().parent
LOG_DIR = APP_DIR / "logs"

BLUE = {
    "bg": "#f5f5f7",
    "bg_card": "#ffffff",
    "primary": "#0066cc",
    "primary_dark": "#004999",
    "primary_light": "#e8f0fb",
    "border": "#e0e0e0",
    "text": "#1d1d1f",
    "text_sub": "#7a7a7a",
}


def _load_main_launcher():
    """把主程序当库加载（其 main() 有 __main__ 保护，导入不会起 GUI）。"""
    spec = importlib.util.spec_from_file_location(
        "hmi_main_launcher", APP_DIR / "启动器.pyw")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hmi_main_launcher"] = mod
    spec.loader.exec_module(mod)
    return mod


LAUNCHER = _load_main_launcher()
sdff_pkg = LAUNCHER.sdff_pkg
collect_zip_targets = LAUNCHER.collect_zip_targets
extract_folder_from_source = LAUNCHER.extract_folder_from_source
collect_pic_pages = LAUNCHER.collect_pic_pages
extract_pic_file = LAUNCHER.extract_pic_file
extract_user_templates = LAUNCHER.extract_user_templates
DEFAULT_TARGET_FOLDERS = LAUNCHER.DEFAULT_TARGET_FOLDERS
build_canvas = LAUNCHER.build_canvas
pick_directory = LAUNCHER.pick_directory
_Tab = LAUNCHER.HmiExtractorTab


class _Shim:
    """self 替身：只为复用启动器的 _sdff_load_doc / _sdff_dump_full。"""

    def __init__(self, log):
        self.log = log

    def _sdff_jstr(self, v):
        # 原方法是 (self, v) 形式，委托时显式把 shim 当 self 传进去
        return _Tab._sdff_jstr(self, v)


class OneClickApp:
    def __init__(self, root):
        self.root = root
        self.busy = False
        root.title("HMI 一键解析  V2.2")
        root.geometry("600x560")
        root.minsize(520, 480)
        root.configure(bg=BLUE["bg"])
        self._build_ui()
        self._setup_dnd(root)
        self._start_server()
        self._log("就绪：拖入 ZIP 后先列出页面，勾选需要的再交付")

    # ---------- 本地服务（常驻） ----------
    def _start_server(self):
        """拉起本地服务，供浏览器打开可编辑 Web 画布。

        服务与本进程同生命周期（daemon 线程 + 同进程 uvicorn），交付后直接
        切换工作区即可，无需重启、无需换端口。缺 fastapi/uvicorn 时优雅降级
        为「仅导出静态画布」，不阻塞主流程。
        """
        self.server_ok = False
        self.port = None
        self.canvas_url = None
        self.opened_once = False
        self.last_out = None
        self.backend = None
        try:
            if str(APP_DIR) not in sys.path:
                sys.path.insert(0, str(APP_DIR))
            import socket
            import uvicorn
            import web.backend.main as backend_app
        except Exception as e:
            self._log(f"[服务] 未检测到 fastapi/uvicorn（{e}）")
            self._log("[服务] 已降级为仅导出静态画布；请用项目 .venv 运行")
            return
        # 先绑定 socket 再交给 uvicorn，避免「选好端口又被抢占」的竞态。
        # 优先 8000（方便记忆），被占用则用系统分配的空闲端口。
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", 8000))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        sock.set_inheritable(True)
        self.port = sock.getsockname()[1]
        self.canvas_url = f"http://127.0.0.1:{self.port}/"
        self.backend = backend_app
        # log_config=None：pythonw.exe 无控制台时 sys.stdout=None，uvicorn 默认
        # 日志配置会因 sys.stdout.isatty() 崩溃（Unable to configure formatter）
        server = uvicorn.Server(uvicorn.Config(backend_app.app,
                                               log_level="warning",
                                               log_config=None))
        threading.Thread(target=server.run, kwargs={"sockets": [sock]},
                         daemon=True).start()
        self.server_ok = True
        self._log(f"[服务] 本地服务已启动（常驻）→ {self.canvas_url}")
        self.root.after(0, lambda: self.canvas_lbl.config(
            text="画布地址：" + self.canvas_url))

    def _export_static(self):
        """把本次输出导出为自包含只读 HTML 画布（离线/内网双击即用）。"""
        out = self.last_out
        if not out:
            messagebox.showinfo("提示", "还没有交付过，先拖入 ZIP 生成画面。")
            return
        svg_dir = Path(out) / "SVG"
        svgs = sorted(svg_dir.glob("*.svg"))
        if not svgs:
            messagebox.showwarning("提示", f"未找到 SVG：{svg_dir}")
            return
        html = build_canvas([(p.stem, p) for p in svgs], title="HMI 画面总览")
        html_path = Path(out) / "_画布.html"
        html_path.write_text(html, encoding="utf-8")
        self._log(f"只读画布已导出 → {html_path}")
        webbrowser.open(html_path.as_uri())

    def _open_web(self):
        """打开（或在浏览器中切回）可编辑的 Web 画布。"""
        if self.server_ok and self.canvas_url:
            webbrowser.open(self.canvas_url)
            self._log(f"已在浏览器打开 Web 画布 → {self.canvas_url}")
        else:
            messagebox.showinfo(
                "未启用 Web 画布",
                "本地服务未启动（缺 fastapi/uvicorn）。\n"
                "可用「导出只读 HTML」，或用项目 .venv 运行本程序。")

    # ---------- 界面 ----------
    def _build_ui(self):
        pad = {"padx": 16, "pady": 8}

        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)
        ttk.Label(top, text="HMI 一键解析",
                  font=("Microsoft YaHei UI", 15, "bold"),
                  background=BLUE["bg"], foreground=BLUE["text"]
                  ).pack(side="left")
        ttk.Label(top, text="V2.2", font=("Microsoft YaHei UI", 9),
                  background=BLUE["bg"], foreground=BLUE["text_sub"]
                  ).pack(side="left", padx=(8, 0))
        ttk.Label(top, text="提取 → 解析 JSON/SVG → 打开画布",
                  font=("Microsoft YaHei UI", 9),
                  background=BLUE["bg"], foreground=BLUE["text_sub"]
                  ).pack(side="right")

        # 输出目录行
        row = ttk.Frame(self.root)
        row.pack(fill="x", padx=16, pady=(0, 8))
        ttk.Label(row, text="输出目录", background=BLUE["bg"],
                  foreground=BLUE["text_sub"], width=8).pack(side="left")
        self.out_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.out_var).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Button(row, text="浏览…", command=self._browse_out
                   ).pack(side="right", padx=(4, 0))
        ttk.Button(row, text="选择 ZIP 文件", command=self._pick_zip
                   ).pack(side="right")

        # 拖放区
        self.zone = tk.Frame(self.root, bg=BLUE["bg_card"],
                             highlightthickness=2,
                             highlightbackground=BLUE["border"],
                             highlightcolor=BLUE["primary"])
        self.zone.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        self.zone_label = ttk.Label(
            self.zone,
            text="\n\n拖入 ZIP 压缩包到此处\n\n支持多个 ZIP → 列出全部页面后勾选\n",
            font=("Microsoft YaHei UI", 12),
            background=BLUE["bg_card"], foreground=BLUE["text_sub"],
            justify="center")
        self.zone_label.pack(fill="both", expand=True)

        # 进度 + 日志
        self.progress = ttk.Progressbar(self.root, length=200,
                                        mode="determinate")
        self.progress.pack(fill="x", padx=16)
        self.status = ttk.Label(self.root, text="状态：等待拖入",
                                background=BLUE["bg"],
                                foreground=BLUE["text_sub"],
                                font=("Microsoft YaHei UI", 9))
        self.status.pack(anchor="w", padx=16, pady=(4, 0))
        self.canvas_lbl = ttk.Label(self.root, text="画布地址：启动中…",
                                    background=BLUE["bg"],
                                    foreground=BLUE["text_sub"],
                                    font=("Microsoft YaHei UI", 9))
        self.canvas_lbl.pack(anchor="w", padx=16)

        logf = ttk.Frame(self.root)
        logf.pack(fill="x", padx=16, pady=(4, 12))
        self.log_text = tk.Text(logf, height=7, relief="flat",
                                bg=BLUE["bg_card"], fg=BLUE["text"],
                                font=("Microsoft YaHei UI", 9),
                                highlightthickness=1,
                                highlightbackground=BLUE["border"])
        self.log_text.pack(fill="x")
        self.log_text.configure(state="disabled")

        # 底部操作区：打开 Web 画布 / 导出只读 HTML
        foot = ttk.Frame(self.root)
        foot.pack(fill="x", padx=16, pady=(0, 12))
        ttk.Button(foot, text="导出只读 HTML", command=self._export_static
                   ).pack(side="right")
        self.web_btn = ttk.Button(foot, text="打开 Web 画布",
                                  command=self._open_web)
        self.web_btn.pack(side="right", padx=(0, 6))
        ttk.Label(foot, text="交付后自动接入可编辑画布",
                  background=BLUE["bg"], foreground=BLUE["text_sub"],
                  font=("Microsoft YaHei UI", 8)).pack(side="left")

    # ---------- 日志 ----------
    def _log(self, msg):
        import datetime as _dt
        line = "[%s] %s" % (_dt.datetime.now().strftime("%H:%M:%S"), msg)
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with (LOG_DIR / ("oneclick_%s.log"
                             % _dt.datetime.now().strftime("%Y%m%d"))
                    ).open("a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (
                    _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg))
        except Exception:
            pass
        self.root.after(0, self._log_ui, line)

    def _log_ui(self, line):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _set_status(self, text):
        self.root.after(0, self.status.config, {"text": "状态：" + text})

    def _set_prog(self, v):
        self.root.after(0, self.progress.config, {"value": v})

    # ---------- 拖放 ----------
    def _setup_dnd(self, root):
        try:
            from tkinterdnd2 import DND_FILES
            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<Drop>>", self._on_drop)
            root.dnd_bind("<<DragEnter>>", self._on_drag_enter)
            root.dnd_bind("<<DragLeave>>", self._on_drag_leave)
            self.dnd_ready = True
        except Exception as e:
            self.dnd_ready = False
            self._log(f"拖放不可用（pip install tkinterdnd2）：{e}")

    def _on_drag_enter(self, event=None):
        self.zone.configure(highlightbackground=BLUE["primary"])
        self.zone_label.configure(
            text="\n\n松开鼠标，列出页面供勾选\n\n勾选后点「开始交付」才处理\n",
            foreground=BLUE["primary"])
        return "copy"

    def _on_drag_leave(self, event=None):
        self.zone.configure(highlightbackground=BLUE["border"])
        self.zone_label.configure(
            text="\n\n拖入 ZIP 压缩包到此处\n\n支持多个 ZIP，将合并到同一画布\n",
            foreground=BLUE["text_sub"])

    @staticmethod
    def _split_dnd_files(data):
        """tkinterdnd2 文件列表：空格分隔，含空格的路径用 {} 包裹。"""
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

    def _on_drop(self, event):
        self._on_drag_leave()
        paths = [p for p in self._split_dnd_files(
            getattr(event, "data", "") or "") if p.lower().endswith(".zip")]
        if not paths:
            messagebox.showwarning("提示", "请拖入 ZIP 压缩包（.zip）。")
            return
        self._stage(paths)

    def _pick_zip(self):
        from tkinter import filedialog
        p = filedialog.askopenfilename(
            title="选择工程备份 ZIP",
            filetypes=[("ZIP 压缩包", "*.zip"), ("所有文件", "*.*")])
        if p:
            self._stage([p])

    def _browse_out(self):
        p = pick_directory(self.root, title="选择输出目录",
                           start=self.out_var.get().strip() or None)
        if p:
            self.out_var.set(p)

    # ---------- 选择阶段：枚举页面 → 弹勾选窗口 ----------
    def _stage(self, zip_paths):
        """拖入/选完 ZIP 后调用：枚举全部页面，弹勾选窗口，不立即提取。"""
        if self.busy:
            messagebox.showinfo("提示", "正在处理中，请稍候。")
            return
        if sdff_pkg is None:
            messagebox.showerror("无法启动", "SDFF 解析库不可用。")
            return
        folders = list(DEFAULT_TARGET_FOLDERS)
        # UserTemplate 的 .template 位号面板/阀门模板也要能被 collect_* 找到
        if "UserTemplate" not in folders:
            folders.append("UserTemplate")
        self._set_status("枚举页面…")
        all_pages = []
        zip_works = []
        for zp in zip_paths:
            try:
                pages = collect_pic_pages(zp, folders)
            except Exception as e:
                self._log(f"[错误] {Path(zp).name}: {e}")
                pages = []
            if pages:
                zip_works.append((str(zp), pages))
                self._log(f"{Path(zp).name}：{len(pages)} 个页面")
            else:
                self._log(f"[跳过] {Path(zp).name}：未找到页面 .pic")
        if not zip_works:
            messagebox.showerror("没有可交付的页面",
                                 "这些 ZIP 里未找到 HMI\\OA*\\ 下的 .pic 页面。")
            self._set_status("无可用页面")
            return
        self._show_picker(zip_works)

    def _show_picker(self, zip_works):
        """树形勾选窗口：顶层按 HMI 子文件夹（PIC/POPPIC/…）分组，
        点文件夹全选本文件夹，展开可单独勾选 .pic 页面。
        """
        # 按 <所属 zip + HMI 子文件夹名> 分组。同一文件夹名不同 zip 用 zip 名区分。
        import collections
        groups = collections.OrderedDict()  # (zip_path, folder_name) -> [page...]
        for zp, pages in zip_works:
            zname = Path(zp).name
            for p in pages:
                sub = p["folder"].rsplit("/", 1)[-1]
                key = (zname, sub)
                groups.setdefault(key, []).append(p)

        picker = tk.Toplevel(self.root)
        picker.title("选择要交付的页面")
        picker.geometry("640x520")
        picker.transient(self.root)
        picker.grab_set()
        picker.configure(bg=BLUE["bg"])
        pad = {"padx": 14, "pady": 6}

        # 统计总数
        total_files = sum(len(pg) for pg in groups.values())
        header = ttk.Frame(picker)
        header.pack(fill="x", **pad)
        ttk.Label(header, text=f"共 {total_files} 个 .pic 页面，按 HMI 文件夹分组：",
                  font=("Microsoft YaHei UI", 10, "bold"),
                  background=BLUE["bg"], foreground=BLUE["text"]).pack(side="left")
        ttk.Label(header, text="模板（BGTemplate/位号面板）交付时自动附带，无需勾选",
                  font=("Microsoft YaHei UI", 8),
                  background=BLUE["bg"], foreground="gray").pack(side="right")

        btns = ttk.Frame(picker)
        btns.pack(fill="x", padx=14)
        ttk.Button(btns, text="全选", width=8, command=lambda: self._sel_all(True)).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="全不选", width=8, command=lambda: self._sel_all(False)).pack(side="left")

        # 树形视图：两列（勾选 / 名称），文件夹节点可折叠
        wrap = ttk.Frame(picker)
        wrap.pack(fill="both", expand=True, padx=14, pady=(6, 10))
        tree = ttk.Treeview(wrap, columns=("sel", "name"),
                            selectmode="none", show="tree headings")
        tree.heading("sel", text="")
        tree.heading("name", text="页面 / 文件夹")
        tree.column("sel", width=46, anchor="center", stretch=False)
        tree.column("name", width=480, anchor="w")
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        # 用行标签区分文件夹/页面，复选框状态用字符 ☑/☐ 表示
        node_state = {}   # iid -> bool 是否选中（仅页面节点存真值）
        folder_iids = {}  # (zip,folder) -> iid
        page_iids = []    # [(iid, page_dict)]
        # 先建文件夹节点，再挂页面
        for (zname, sub), pages in groups.items():
            fid = tree.insert("", "end", values=("☑", f"{sub}  ({zname})  [{len(pages)} 页]"),
                              tags=("folder",))
            folder_iids[(zname, sub)] = fid
            for p in pages:
                pid = tree.insert(fid, "end", values=("☑", f"{Path(p['name']).stem}"),
                                  tags=("page",))
                page_iids.append((pid, p))
                node_state[pid] = True
        for iid in folder_iids.values():
            tree.item(iid, open=True)

        # 点击切换：点页面行翻转自己的勾选，点文件夹行翻转整组
        def on_click(event):
            region = tree.identify("region", event.x, event.y)
            if region == "separator":
                return
            iid = tree.identify_row(event.y)
            if not iid:
                return
            tags = tree.item(iid, "tags")
            if "page" in tags:
                node_state[iid] = not node_state[iid]
                tree.set(iid, "sel", "☑" if node_state[iid] else "☐")
            elif "folder" in tags:
                kids = tree.get_children(iid)
                if all(node_state.get(k, True) for k in kids):
                    new = False
                else:
                    new = True
                for k in kids:
                    node_state[k] = new
                    tree.set(k, "sel", "☑" if new else "☐")
            update_count()

        def update_count():
            n = sum(1 for iid in page_iids if node_state.get(iid[0], True))
            count_var.set(f"已选 {n} / {total_files}")
            tree.see("")

        tree.bind("<Button-1>", on_click)

        count_var = tk.StringVar()

        def start_delivery():
            sel = [p for (iid, p) in page_iids if node_state.get(iid, True)]
            if not sel:
                messagebox.showwarning("提示", "请至少勾选一个页面。")
                return
            picker.destroy()
            self.busy = True
            self._set_prog(0)
            threading.Thread(target=self._deliver, args=(sel, zip_works),
                             daemon=True).start()

        foot = ttk.Frame(picker)
        foot.pack(fill="x", padx=14, pady=(0, 12))
        ttk.Label(foot, textvariable=count_var, foreground=BLUE["text_sub"],
                  background=BLUE["bg"]).pack(side="left")
        count_var.set(f"已选 {total_files} / {total_files}")
        ttk.Button(foot, text="开始交付", command=start_delivery).pack(side="right")

        # 记录供全选/全不选使用
        self._picker_tree = tree
        self._picker_page_iids = page_iids
        self._picker_node_state = node_state
        self._picker_count_var = count_var
        self._picker_total = total_files

    def _sel_all(self, flag):
        tree = self._picker_tree
        for iid, _ in self._picker_page_iids:
            self._picker_node_state[iid] = flag
            tree.set(iid, "sel", "☑" if flag else "☐")
        n = sum(1 for iid in self._picker_page_iids
                if self._picker_node_state[iid[0]])
        self._picker_count_var.set(f"已选 {n} / {self._picker_total}")

    # ---------- 交付阶段：只提取勾选的页面 → 解析 → 渲染 → 画布 ----------
    def _deliver(self, selections, zip_works):
        """selections = [page_dict, ...]（勾选交付的页面）；
        zip_works = [(zip_path, [page...]), ...]（全部来源 zip，用于取模板）。"""
        shim = _Shim(self._log)
        try:
            folders = list(DEFAULT_TARGET_FOLDERS)
            # UserTemplate 的 .template 位号面板/阀门模板也要能被 collect_* 找到
            if "UserTemplate" not in folders:
                folders.append("UserTemplate")
            out_txt = self.out_var.get().strip()
            # 输出目录用第一个勾选页面的 zip 所在位置
            anchor = next((z for z, _ in zip_works
                           if any(p["path"] == selections[0]["path"] for p in _)),
                          zip_works[0][0])
            out_p = Path(out_txt) if out_txt else Path(anchor).parent / "_解析输出"
            pic_dir = out_p / "PIC"
            json_dir = out_p / "JSON"
            svg_dir = out_p / "SVG"
            for d in (pic_dir, json_dir, svg_dir):
                d.mkdir(parents=True, exist_ok=True)
            self._log(f"输出目录：{out_p}（PIC / JSON / SVG 分类存放）")

            # 1) 总是先提取背景模板（BGTemplate）+ 位号面板/阀门模板（UserTemplate），渲染时自动引用
            self._set_status("提取模板…")
            # BGTemplate 在 HMI/OA* 结构里，用 collect_zip_targets 提取到 out_p 根
            for zp, _ in zip_works:
                try:
                    for tg in collect_zip_targets(zp, folders):
                        fname = tg["folder"].rsplit("/", 1)[-1].upper()
                        if fname == "BGTEMPLATE":
                            extract_folder_from_source(
                                tg["src"], tg["folder"], str(out_p),
                                log=self._log)
                    # UserTemplate 不在 OA 结构，单独按前缀提取位号/阀门模板
                    extract_user_templates(zp, str(out_p), log=self._log)
                except Exception as e:
                    self._log(f"[模板] {Path(zp).name}: {e}")
            ref_template_dir = out_p / "UserTemplate" if (
                out_p / "UserTemplate").exists() else None

            # 2) 逐个提取勾选的 .pic 到 PIC 目录
            self._set_status("提取选中页面…")
            pics = []
            for page in selections:
                path = extract_pic_file(page["src"], page["path"],
                                        str(pic_dir), log=self._log)
                if path:
                    pics.append(Path(path))
                    self._log(f"  已选：{page['name']}")
            if not pics:
                raise RuntimeError("选中的页面提取失败，无法继续")
            self._log(f"提取完成：{len(pics)} 个页面")

            # 3) 解析 JSON + 渲染 SVG
            self._set_status("解析 PIC…")
            ok = err = 0
            total = len(pics) or 1
            for i, f in enumerate(pics):
                try:
                    doc, meta = _Tab._sdff_load_doc(shim, f)
                    _Tab._sdff_dump_full(shim, doc, meta, f.stem, json_dir)
                    svg = sdff_pkg.to_svg(
                        doc, pic_path=str(f),
                        ref_template_dir=ref_template_dir)
                    (svg_dir / f"{f.stem}.svg").write_text(
                        svg, encoding="utf-8")
                    ok += 1
                except Exception as e:
                    self._log(f"[错误] {f.name}: {e}")
                    err += 1
                self._set_prog(int((i + 1) * 100 // total))

            # 4) 静态画布产物（保留，供「导出只读 HTML」）+ 接入 Web 画布
            svgs = sorted(svg_dir.glob("*.svg"))
            if not svgs:
                raise RuntimeError("没有生成 SVG，无法打开画布")
            self._set_status("生成画布…")
            html = build_canvas([(p.stem, p) for p in svgs],
                                title="HMI 画面总览")
            html_path = out_p / "_画布.html"
            html_path.write_text(html, encoding="utf-8")
            self.last_out = out_p
            # 记录本次输出目录，供「启动Web画布.pyw」下次直接打开同一批画面
            try:
                LOG_DIR.mkdir(parents=True, exist_ok=True)
                (LOG_DIR / "last_workspace.txt").write_text(
                    str(out_p), encoding="utf-8")
            except Exception:
                pass
            self._set_prog(100)
            self._set_status(f"完成：{ok} 成功 / {err} 失败")

            if self.server_ok and self.backend is not None:
                # 把本次输出目录挂到常驻服务上：Web 画布直接呈现这批画面
                self.backend.set_workspace(str(out_p))
                self._log(f"工作区已切到本次输出：{out_p}")
                first = not self.opened_once
                if first:
                    self.opened_once = True
                    webbrowser.open(self.canvas_url)
                self._log(f"画布已{'打开' if first else '更新'} → {self.canvas_url}"
                          "（切回浏览器标签即可看到）")
                self.root.after(0, lambda: messagebox.showinfo(
                    "一键处理完成",
                    f"PIC {ok} 个解析完成，SVG {len(svgs)} 张。\n"
                    f"可编辑画布：{self.canvas_url}"))
            else:
                # 降级：没有本地服务，仍打开静态只读画布
                self._log(f"静态画布已生成 → {html_path}")
                self.root.after(0, lambda: messagebox.showinfo(
                    "一键处理完成",
                    f"PIC {ok} 个解析完成，SVG {len(svgs)} 张。\n"
                    f"（未启用本地服务）画布已在浏览器打开：\n{html_path}"))
                webbrowser.open(html_path.as_uri())
        except Exception as exc:
            self._set_status("失败")
            self._log(f"[失败] {exc}")
            self.root.after(0, lambda: messagebox.showerror(
                "一键处理失败", str(exc)))
        finally:
            self.busy = False


def _ensure_venv_runtime():
    """双击 .pyw 时 Windows 可能用系统 Python 打开（无 fastapi/uvicorn），
    那样只能出静态只读画布、不能编辑。若检测到缺依赖且项目自带 .venv，
    就用 .venv 的解释器重启一次自己（环境变量防重复）。
    """
    import os
    import subprocess
    if os.environ.get("HMI_ONECLICK_VENV") == "1":
        return
    try:
        import fastapi  # noqa: F401
        import uvicorn  # noqa: F401
        return
    except Exception:
        pass
    for name in ("pythonw.exe", "python.exe"):
        exe = APP_DIR / ".venv" / "Scripts" / name
        if exe.exists():
            env = dict(os.environ)
            env["HMI_ONECLICK_VENV"] = "1"
            subprocess.Popen([str(exe), str(Path(__file__).resolve())],
                             cwd=str(APP_DIR), env=env)
            sys.exit(0)


def main():
    _ensure_venv_runtime()
    try:
        from tkinterdnd2 import TkinterDnD
        root = TkinterDnD.Tk()
    except Exception:
        root = tk.Tk()
    OneClickApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
