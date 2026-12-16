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
import os
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

# 打包成 onefile 后，__file__ 指向 PyInstaller 的临时解压目录（sys._MEIPASS），
# 而 logs / 默认输出目录必须落在 **exe 所在位置**，否则程序退出即丢。
# 因此这里区分两个根：
#   BUNDLE_DIR ：随程序分发的资源（oneclick/ shared/ web/），解压目录或源码目录
#   APP_DIR    ：用户可见的工作目录（logs、默认输出），永远是 exe/脚本所在位置
if getattr(sys, "frozen", False):
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    APP_DIR = Path(sys.executable).resolve().parent
else:
    BUNDLE_DIR = Path(__file__).resolve().parent
    APP_DIR = BUNDLE_DIR.parent          # 源码在 src\ 下，logs/输出落在工具根

LOG_DIR = APP_DIR / "logs"
# 启动器.pyw 在 oneclick/ 子目录；sdff 在 shared/ 子目录
ONECLICK_DIR = BUNDLE_DIR / "oneclick"

# 输出目录可写性检查统一复用启动器的实现（回退目录同为 exe/脚本所在目录），
# 避免两份逻辑漂移。LAUNCHER 加载后在下方绑定 _ensure_writable_out_dir。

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
    """把主程序当库加载（其 main() 有 __main__ 保护，导入不会起 GUI）。

    启动器在 oneclick/ 子目录（它自己按 APP_DIR=oneclick父级 找 shared/sdff）。
    """
    launcher = ONECLICK_DIR / "启动器.pyw"
    spec = importlib.util.spec_from_file_location("hmi_main_launcher", launcher)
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
extract_pic_files = LAUNCHER.extract_pic_files
extract_user_templates = LAUNCHER.extract_user_templates
extract_named_folders = LAUNCHER.extract_named_folders
DEFAULT_TARGET_FOLDERS = LAUNCHER.DEFAULT_TARGET_FOLDERS
build_canvas = LAUNCHER.build_canvas
pick_directory = LAUNCHER.pick_directory
_Tab = LAUNCHER.HmiExtractorTab
_ensure_writable_out_dir = LAUNCHER._ensure_writable_out_dir


class _Shim:
    """self 替身：只为复用启动器的 ``_sdff_load_doc`` / ``_sdff_dump_full``。

    两者都是 ``(self, ...)`` 形式。经核对：
      - ``_sdff_load_doc`` 不调用任何 ``self.*``
      - ``_sdff_dump_full`` 仅调用 ``self._sdff_jstr``
    故只需委托 ``_sdff_jstr``。若日后这两个方法内部新增 ``self.xxx`` 调用，
    必须在此同步补齐，否则运行期会在深层抛 ``AttributeError``。
    """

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
        root.geometry("760x800")
        root.minsize(660, 620)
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
        self.last_out = None
        self.backend = None
        try:
            # web/ 在随程序分发的资源目录（打包后是解压目录）
            if str(BUNDLE_DIR) not in sys.path:
                sys.path.insert(0, str(BUNDLE_DIR))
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
            try:
                sock.bind(("127.0.0.1", 0))
            except OSError as e:
                sock.close()
                self._log(f"[服务] 端口绑定失败（{e}），已降级为仅导出静态画布")
                return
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
        # server_ok 延迟到 uvicorn 真正完成启动再置位（轮询 server.started），
        # 避免「线程起了但服务启动失败」时界面仍显示可用。
        self.server_ok = False
        self._log(f"[服务] 本地服务启动中 → {self.canvas_url}")

        def _poll_started(attempt=0):
            if getattr(server, "started", False):
                self.server_ok = True
                self._log(f"[服务] 本地服务已启动（常驻）→ {self.canvas_url}")
                self.canvas_lbl.config(text="画布地址：" + self.canvas_url)
                return
            if attempt >= 50:      # 约 5 秒仍未启动视为失败
                self.server_ok = False
                self._log("[服务] 本地服务启动超时/失败，已降级为仅导出静态画布")
                self.canvas_lbl.config(text="画布地址：不可用（服务未启动）")
                return
            self.root.after(100, lambda: _poll_started(attempt + 1))

        self.root.after(100, _poll_started)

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
        self.log_text = tk.Text(logf, height=5, relief="flat",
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

    # ---------- 选择阶段：枚举页面 → 内嵌勾选面板 ----------
    def _stage(self, zip_paths):
        """拖入/选完压缩包后调用：枚举其中的全部 .pic，弹勾选面板。

        **不限制压缩包内部结构** —— 任意目录层级、任意命名都可以，
        只要里面是 .pic 就列出来（含内嵌 zip 递归）。
        """
        if self.busy:
            messagebox.showinfo("提示", "正在处理中，请稍候。")
            return
        if sdff_pkg is None:
            messagebox.showerror("无法启动", "SDFF 解析库不可用。")
            return

        # 枚举放到工作线程：大包/嵌套包要整体读入内存，主线程同步做会卡界面。
        # 枚举期间同样置忙，防止重复拖入；结果回主线程再建勾选面板。
        self.busy = True
        self._set_status("枚举页面…")

        def work():
            zip_works = []
            for zp in zip_paths:
                try:
                    pages = collect_pic_pages(zp)
                except Exception as e:
                    self._log(f"[错误] {Path(zp).name}: {e}")
                    pages = []
                if pages:
                    zip_works.append((str(zp), pages))
                    self._log(f"{Path(zp).name}：{len(pages)} 个 .pic")
                else:
                    self._log(f"[跳过] {Path(zp).name}：压缩包内未找到 .pic")
            self.root.after(0, done, zip_works)

        def done(zip_works):
            self.busy = False
            if not zip_works:
                messagebox.showerror(
                    "没有可交付的页面",
                    "这些压缩包里未找到 .pic 文件。\n\n"
                    "请确认压缩包内确实包含 .pic 画面文件（嵌套的 zip 也会被递归查找）。")
                self._set_status("无可用页面")
                return
            self._set_status("勾选页面后开始交付")
            self._show_picker(zip_works)

        threading.Thread(target=work, daemon=True).start()

    def _show_picker(self, zip_works):
        """内嵌勾选：直接替换拖放区内容为两级页面树，不弹独立窗口。

        一级 = 所属 HMI 子文件夹（PIC / POPPIC / BGTemplate …）
        二级 = 该文件夹下的 .pic 页面
        """
        import collections

        # 按 HMI 子文件夹名归组（跨 ZIP 同名文件夹合并）
        groups = collections.OrderedDict()   # folder_name -> [page...]
        for zp, pages in zip_works:
            for p in pages:
                sub = p["folder"].replace("\\", "/").rsplit("/", 1)[-1] or "未分类"
                groups.setdefault(sub, []).append(p)

        total_files = sum(len(v) for v in groups.values())

        # ---- 清空拖放区，改造成选择面板 ----
        for w in self.zone.winfo_children():
            w.destroy()
        self.zone.configure(highlightthickness=1,
                            highlightbackground=BLUE["border"])

        # 顶部：统计 + 全选按钮
        bar = tk.Frame(self.zone, bg=BLUE["bg_card"])
        bar.pack(fill="x", padx=8, pady=(6, 4))
        tk.Label(bar, text=f"共 {total_files} 个 .pic 页面",
                 font=("Microsoft YaHei UI", 10, "bold"),
                 bg=BLUE["bg_card"], fg=BLUE["text"]).pack(side="left")
        # 按钮先 pack 到右侧，保证窄窗口下也不会被文字挤掉
        tk.Button(bar, text="全不选", font=("Microsoft YaHei UI", 8),
                  relief="flat", bg=BLUE["bg"], padx=8,
                  command=lambda: self._sel_all(False)).pack(side="right")
        tk.Button(bar, text="全选", font=("Microsoft YaHei UI", 8),
                  relief="flat", bg=BLUE["bg"], padx=8,
                  command=lambda: self._sel_all(True)).pack(side="right", padx=(0, 4))

        # 中部：树形列表
        #   勾选框与名称都放在树列 #0 里 —— Treeview 的层级缩进作用于整行，
        #   于是同级自然对齐、下级自然右移，正是「左右错开」的效果。
        wrap = tk.Frame(self.zone, bg=BLUE["bg_card"])
        wrap.pack(fill="both", expand=True, padx=8)
        tree = ttk.Treeview(wrap, columns=(), selectmode="none",
                            show="tree", height=8)
        tree.column("#0", width=430, anchor="w")
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        node_state = {}      # 页面 iid -> bool
        folder_iids = {}     # 文件夹名 -> iid
        folder_pages = {}    # 文件夹 iid -> [页面 iid]
        page_iids = []
        row_text = {}        # iid -> 名称部分（不含勾选符号）

        # 一级：PIC / POPPIC …（默认折叠）
        for sub, pages in groups.items():
            base = f"{sub}   ({len(pages)} 页)"
            fid = tree.insert("", "end", text=f"☑ {base}",
                              tags=("folder",), open=False)
            folder_iids[sub] = fid
            folder_pages[fid] = []
            row_text[fid] = base
            # 二级：页面文件（Treeview 自动缩进 → 与一级错开）
            for p in pages:
                base_p = Path(p["name"]).stem
                pid = tree.insert(fid, "end", text=f"☑ {base_p}",
                                  tags=("page",))
                page_iids.append((pid, p))
                folder_pages[fid].append(pid)
                row_text[pid] = base_p
                node_state[pid] = True

        # 只有一级分组时自动展开（省一次点击）
        if len(folder_iids) == 1:
            for fid in folder_iids.values():
                tree.item(fid, open=True)

        count_var = tk.StringVar(value=f"已选 {total_files} / {total_files}")

        # 树的 display text 形如 "☑ 名称"，勾选状态存在文字首字符里，
        # 更新时替换首字符即可（避免额外列导致勾选框错位）。
        # 注：row_text 已在建树时填充，这里不要再重新赋值为空 dict。
        def _set_mark(iid: str, mark: str) -> None:
            base = row_text.get(iid)
            if base is None:
                return
            tree.item(iid, text=f"{mark} {base}")

        def update_count():
            n = sum(1 for iid, _ in page_iids if node_state.get(iid, True))
            count_var.set(f"已选 {n} / {total_files}")
            # 文件夹勾选框跟随子项：全选☑ / 全不选☐ / 部分◪
            for fid, kids in folder_pages.items():
                if not kids:
                    continue
                got = sum(1 for k in kids if node_state.get(k, True))
                mark = "☑" if got == len(kids) else ("☐" if got == 0 else "◪")
                _set_mark(fid, mark)
            return n

        def on_click(event):
            """点箭头 → 展开/折叠；点文字或勾选符号 → 切换选中。"""
            iid = tree.identify_row(event.y)
            if not iid:
                return
            tags = tree.item(iid, "tags")
            col = tree.identify_column(event.x)
            elem = tree.identify_element(event.x, event.y)

            # 点在折叠箭头上：只展开/折叠，不改选中
            if "indicator" in str(elem):
                if "folder" in tags:
                    tree.item(iid, open=not tree.item(iid, "open"))
                return "break"

            # 其余位置：切换选中状态
            if "page" in tags:
                node_state[iid] = not node_state[iid]
                _set_mark(iid, "☑" if node_state[iid] else "☐")
            elif "folder" in tags:
                kids = folder_pages.get(iid, [])
                new = not all(node_state.get(k, True) for k in kids)
                for k in kids:
                    node_state[k] = new
                    _set_mark(k, "☑" if new else "☐")
            update_count()

        tree.bind("<Button-1>", on_click)

        def start_delivery():
            # 重入保护：交付进行中再点「开始交付」直接忽略，
            # 否则两个工作线程并发写同一输出目录会互相踩踏。
            if self.busy:
                return
            sel = [p for (iid, p) in page_iids if node_state.get(iid, True)]
            if not sel:
                messagebox.showwarning("提示", "请至少勾选一个页面。")
                return
            # 产物选项：至少要选一样
            opts = {
                "svg": self.opt_svg.get(),
                "html": self.opt_html.get(),
                "pic": self.opt_pic.get(),
                "json": self.opt_json.get(),
            }
            if not any(opts.values()):
                messagebox.showwarning("提示", "请至少勾选一种交付产物。")
                return
            # Tk 变量必须在**主线程**读取（工作线程访问 Tk 属未定义行为）：
            # 这里把输出目录提前取好，作为参数传给工作线程。
            out_txt = self.out_var.get().strip()
            self.zone.configure(highlightthickness=2)
            self.busy = True
            self._deliver_btn.config(state="disabled")
            self._set_prog(0)
            threading.Thread(target=self._deliver,
                             args=(sel, zip_works, opts, out_txt),
                             daemon=True).start()

        # ---- 产物选项（默认只出 SVG + HTML 总览，其余可选）----
        opt_row = tk.Frame(self.zone, bg=BLUE["bg_card"])
        opt_row.pack(fill="x", padx=8, pady=(2, 0))
        tk.Label(opt_row, text="交付产物：", font=("Microsoft YaHei UI", 9),
                 bg=BLUE["bg_card"], fg=BLUE["text_sub"]).pack(side="left")

        self.opt_svg = tk.BooleanVar(value=True)
        self.opt_html = tk.BooleanVar(value=True)
        self.opt_pic = tk.BooleanVar(value=False)
        self.opt_json = tk.BooleanVar(value=False)

        for text, var in (("SVG 矢量图", self.opt_svg),
                          ("HTML 总览", self.opt_html),
                          ("PIC 原文件", self.opt_pic),
                          ("JSON 字段树", self.opt_json)):
            tk.Checkbutton(
                opt_row, text=text, variable=var,
                font=("Microsoft YaHei UI", 8), bg=BLUE["bg_card"],
                fg=BLUE["text"], activebackground=BLUE["bg_card"],
                selectcolor=BLUE["bg_card"], bd=0, highlightthickness=0
            ).pack(side="left", padx=(8, 0))

        # 底部：已选统计 + 开始交付
        foot = tk.Frame(self.zone, bg=BLUE["bg_card"])
        foot.pack(fill="x", padx=8, pady=(4, 8))
        tk.Label(foot, textvariable=count_var, font=("Microsoft YaHei UI", 9),
                 bg=BLUE["bg_card"], fg=BLUE["text_sub"]).pack(side="left")
        self._deliver_btn = tk.Button(
            foot, text="开始交付", font=("Microsoft YaHei UI", 10, "bold"),
            bg=BLUE["primary"], fg="white", relief="flat",
            activebackground=BLUE["primary_dark"], activeforeground="white",
            padx=20, pady=5, cursor="hand2", command=start_delivery)
        self._deliver_btn.pack(side="right")

        # 记录供 _sel_all 使用
        self._picker_tree = tree
        self._picker_page_iids = page_iids
        self._picker_node_state = node_state
        self._picker_count_var = count_var
        self._picker_total = total_files
        self._picker_folder_iids = folder_iids
        self._picker_folder_pages = folder_pages
        self._picker_row_text = row_text
        self._picker_set_mark = _set_mark

    def _sel_all(self, flag):
        # 选择面板尚未构建时（未拖入 ZIP）直接忽略，避免 AttributeError
        page_iids = getattr(self, "_picker_page_iids", None)
        if page_iids is None:
            return
        mark = "☑" if flag else "☐"
        set_mark = getattr(self, "_picker_set_mark", None)
        for iid, _ in page_iids:
            self._picker_node_state[iid] = flag
            if set_mark:
                set_mark(iid, mark)
        # 文件夹行状态同步（全选/全不选时一律跟随）
        for fid in getattr(self, "_picker_folder_iids", {}).values():
            if set_mark:
                set_mark(fid, mark)
        n = sum(1 for iid, _ in page_iids
                if self._picker_node_state.get(iid, True))
        self._picker_count_var.set(f"已选 {n} / {self._picker_total}")
    # ---------- 交付阶段：只提取勾选的页面 → 按选中产物生成 ----------
    def _deliver(self, selections, zip_works, opts=None, out_txt=""):
        """selections = [page_dict, ...]（勾选交付的页面）；
        zip_works = [(zip_path, [page...]), ...]（全部来源 zip，用于取模板）；
        opts = {svg, html, pic, json} 各产物是否生成（默认 SVG + HTML）；
        out_txt = 输出目录（由主线程从 Tk 变量读取后传入，工作线程不碰 Tk）。"""
        opts = opts or {"svg": True, "html": True, "pic": False, "json": False}
        want_svg = opts.get("svg", True)
        want_html = opts.get("html", True)
        want_pic = opts.get("pic", False)
        want_json = opts.get("json", False)
        shim = _Shim(self._log)
        try:
            # 入口校验：_deliver 是公共流程，不应假设调用方已过滤空选择
            if not selections:
                raise RuntimeError("没有选中任何页面")
            if not zip_works:
                raise RuntimeError("没有可用的来源压缩包")
            folders = list(DEFAULT_TARGET_FOLDERS)
            # UserTemplate 的 .template 位号面板/阀门模板也要能被 collect_* 找到
            if "UserTemplate" not in folders:
                folders.append("UserTemplate")
            # 输出目录用第一个勾选页面的 zip 所在位置
            anchor = next((z for z, _ in zip_works
                           if any(p["path"] == selections[0]["path"] for p in _)),
                          zip_works[0][0])
            out_p = Path(out_txt) if out_txt else Path(anchor).parent / "_解析输出"
            # 输出目录可能因安全策略/沙箱不可写（WinError 5）：
            # 先确保可创建，被拒时自动回退到 exe/脚本所在目录
            out_p = _ensure_writable_out_dir(out_p, self._log)
            pic_dir = out_p / "PIC"
            json_dir = out_p / "JSON"
            svg_dir = out_p / "SVG"
            # 只建需要的目录。
            # pic_dir 始终创建：.pic 是解析的中间产物，无论最终交付哪些产物都要用
            # （旧写法 `if ... or True:` 是死代码，且掩盖了真实意图）。
            pic_dir.mkdir(parents=True, exist_ok=True)
            dirs = []
            if want_json:
                dirs.append(json_dir)
            if want_svg or want_html:
                dirs.append(svg_dir)
            for d in dirs:
                d.mkdir(parents=True, exist_ok=True)
            picked = [k for k, v in (("SVG", want_svg), ("HTML", want_html),
                                     ("PIC", want_pic), ("JSON", want_json)) if v]
            self._log(f"输出目录：{out_p}（产物：{' / '.join(picked)}）")

            # 1) 提取背景模板（BGTemplate 目录）+ 位号面板/阀门模板（UserTemplate）
            #
            # 不依赖 HMI/OA* 结构：直接在压缩包内按**目录名**匹配，
            # 任意层级出现 BGTemplate/ 都会提取，适配任意工程结构。
            self._set_status("提取模板…")
            for zp, _ in zip_works:
                try:
                    _extract_named_folders(zp, out_p, {"BGTemplate"},
                                           log=self._log)
                    # UserTemplate 按前缀单独提取（保留子目录结构）
                    extract_user_templates(zp, str(out_p), log=self._log)
                except Exception as e:
                    self._log(f"[模板] {Path(zp).name}: {e}")
            ref_template_dir = out_p / "UserTemplate" if (
                out_p / "UserTemplate").exists() else None

            # 2) 提取勾选的 .pic 到 PIC 目录
            #    按来源压缩包分组，每组**一次打开 + 建索引**批量提取。
            #    旧实现每页都重新打开 ZIP 并全量 infolist 线性查找（O(页数×条目数)）：
            #    3,857 条目 × 188 页 = 72 万次遍历，实测 13.4s；
            #    批量版实测 0.7s（19.9×）。
            self._set_status("提取选中页面…")
            pics = []
            by_src = {}          # src(路径或字节) -> [page...]
            for page in selections:
                by_src.setdefault(page["src"], []).append(page)
            # 跨来源共享已用输出名：不同压缩包的同名页面也不互相覆盖
            used_names = set()
            for src, group in by_src.items():
                paths = extract_pic_files(src, group, str(pic_dir),
                                          log=self._log,
                                          used_names=used_names)
                for pth in paths:
                    pics.append(Path(pth))
                for page in group:
                    self._log(f"  已选：{page['name']}")
            if not pics:
                raise RuntimeError("选中的页面提取失败，无法继续")
            self._log(f"提取完成：{len(pics)} 个页面")

            # 3) 解析：按选中产物生成（JSON / SVG 各自可选）
            self._set_status("解析 PIC…")
            ok = err = 0
            total = len(pics) or 1
            for i, f in enumerate(pics):
                try:
                    doc, meta = _Tab._sdff_load_doc(shim, f)
                    if want_json:
                        _Tab._sdff_dump_full(shim, doc, meta, f.stem, json_dir)
                    if want_svg or want_html:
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

            # 3.5) 不勾选 PIC 原文件时，清理中间产物（省空间）。
            #      只删**本次提取写出的文件**（pics 列表），不再 rglob 全目录——
            #      输出目录若被用户指到已有工程目录，旧写法会误删其中的源 .pic。
            if not want_pic:
                n_del = 0
                for pf in pics:
                    try:
                        pf.unlink()
                        n_del += 1
                    except OSError:
                        pass
                if n_del:
                    self._log(f"已清理 {n_del} 个中间 .pic（未勾选 PIC 原文件）")

            # 4) HTML 总览（可选）
            svgs = sorted(svg_dir.glob("*.svg")) if (want_svg or want_html) else []
            html_path = None
            if want_html:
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

            # 产物摘要（供弹窗）
            parts = []
            if want_svg:
                parts.append(f"SVG {len(svgs)} 张")
            if want_json:
                parts.append("JSON 字段树")
            if want_html:
                parts.append("HTML 总览")
            if want_pic:
                parts.append("PIC 原文件")
            summary = "，".join(parts) or "无"

            # ---- 打开结果：**默认打开本地 HTML 总览** ----
            # 本地服务仅作为「可编辑画布」的可选入口，不抢占默认打开动作。
            # 同时仍把工作区挂到服务上，用户点「打开 Web 画布」时可编辑。
            if self.server_ok and self.backend is not None:
                try:
                    self.backend.set_workspace(str(out_p))
                    self._log(f"工作区已切到本次输出：{out_p}")
                    self._log(f"可编辑画布（手动打开）→ {self.canvas_url}")
                except Exception as exc:
                    self._log(f"[服务] 切换工作区失败：{exc}")

            if html_path is not None:
                # 默认路径：打开生成的静态 HTML 总览
                self._log(f"HTML 总览已生成 → {html_path}")
                hint = (f"\n可编辑画布（点击「打开 Web 画布」）：\n{self.canvas_url}"
                        if self.server_ok and self.canvas_url else "")
                self.root.after(0, lambda: messagebox.showinfo(
                    "一键处理完成",
                    f"{ok} 个页面处理完成（{summary}）。\n"
                    f"画布已在浏览器打开：\n{html_path}{hint}"))
                webbrowser.open(html_path.as_uri())
            else:
                # 未勾选 HTML，只提示输出目录
                self._log(f"交付完成 → {out_p}")
                hint = (f"\n\n可编辑画布：\n{self.canvas_url}"
                        if self.server_ok and self.canvas_url else "")
                self.root.after(0, lambda: messagebox.showinfo(
                    "一键处理完成",
                    f"{ok} 个页面处理完成（{summary}）。\n"
                    f"输出目录：\n{out_p}{hint}"))
        except Exception as exc:
            self._set_status("失败")
            self._log(f"[失败] {exc}")
            self.root.after(0, lambda: messagebox.showerror(
                "一键处理失败", str(exc)))
        finally:
            self.busy = False

            def _reenable_btn():
                btn = getattr(self, "_deliver_btn", None)
                if btn is not None:
                    try:
                        btn.config(state="normal")
                    except tk.TclError:
                        pass    # 面板已被重建/销毁

            self.root.after(0, _reenable_btn)


def _ensure_venv_runtime():
    """双击 .pyw 时 Windows 可能用系统 Python 打开（无 fastapi/uvicorn），
    那样只能出静态只读画布、不能编辑。若检测到缺依赖且项目自带 .venv，
    就用 .venv 的解释器重启一次自己（环境变量防重复）。

    打包成 exe 后依赖已内置，此函数直接返回（不做任何重启）。
    """
    if getattr(sys, "frozen", False):
        return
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
        if not exe.exists():
            continue
        env = dict(os.environ)
        env["HMI_ONECLICK_VENV"] = "1"
        try:
            # 必须显式用 venv 解释器启动脚本：只传 .pyw 路径会走系统文件关联，
            # 且 CreateProcess 不能直接执行 .pyw（WinError 193）。
            subprocess.Popen([str(exe), str(Path(__file__).resolve())],
                             cwd=str(APP_DIR), env=env)
        except OSError:
            continue    # 该解释器起不来就试下一个；都失败则留在当前解释器降级运行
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
