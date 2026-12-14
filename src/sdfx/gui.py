# -*- coding: utf-8 -*-
"""Tkinter 图形界面：打开/拖入 .pic，树形浏览字段，导出 XML/JSON/SVG，预览渲染。

纯标准库（tkinter 自带），无第三方依赖。
"""
from __future__ import annotations

import os
import sys
import threading
import traceback

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import container as C
from . import json_writer as J
from . import xml_writer as X
from .cli import load_any, write_json_any, write_xml_any

SUFFIXES = (".pic", ".template", ".sdff")
MAX_CHILDREN = 2000          # 树里单个容器最多展开这么多子项（防卡死）


def _fmt_value(tag: int, value) -> str:
    if tag == 0x10:
        return str(value)
    if tag == 0x01:
        return X.fmt_double(float(value))
    if tag == 0x08:
        return str(int(value))
    if tag == 0x02:
        return value.replace("\r", "\\r").replace("\n", "\\n")
    if tag == 0x05:
        data = value.data
        head = data[:24].hex().upper()
        return "%d 字节  %s%s" % (len(data), head, "…" if len(data) > 24 else "")
    return ""


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("SDFF 解析工具 — sdfx")
        self.geometry("1180x760")
        self.minsize(900, 560)

        self.doc: C.Document | None = None
        self.current_path: str | None = None
        self._nodes = {}          # tree item id -> (name, value, tag)
        self._batch_job = None

        self._build_menu()
        self._build_body()
        self._build_status()
        self._setup_bindings()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------------------- UI ----------------------------
    def _build_menu(self) -> None:
        m = tk.Menu(self)

        f = tk.Menu(m, tearoff=0)
        f.add_command(label="打开文件…", accelerator="Ctrl+O", command=self.open_file)
        f.add_command(label="打开目录（批量列表）…", command=self.open_dir)
        f.add_separator()
        f.add_command(label="退出", command=self._on_close)
        m.add_cascade(label="文件", menu=f)

        e = tk.Menu(m, tearoff=0)
        e.add_command(label="导出 XML（复刻原 exe）", command=lambda: self.export("xml"))
        e.add_command(label="导出 JSON（类型标注）", command=lambda: self.export("json"))
        e.add_command(label="导出 SVG 预览", command=lambda: self.export("svg"))
        e.add_separator()
        e.add_command(label="批量导出（当前目录 → 选择输出目录）",
                      command=self.batch_export)
        m.add_cascade(label="导出", menu=e)

        h = tk.Menu(m, tearoff=0)
        h.add_command(label="关于", command=self._about)
        h.add_command(label="字段顺序说明", command=self._order_help)
        m.add_cascade(label="帮助", menu=h)
        self.config(menu=m)

    def _build_body(self) -> None:
        top = ttk.Frame(self, padding=(8, 6))
        top.pack(fill=tk.X)

        ttk.Button(top, text="打开…", command=self.open_file).pack(side=tk.LEFT)
        ttk.Button(top, text="批量导出…", command=self.batch_export).pack(side=tk.LEFT, padx=(6, 0))
        self.path_var = tk.StringVar(value="（未打开文件）")
        ttk.Label(top, textvariable=self.path_var).pack(side=tk.LEFT, padx=12)

        paned = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 6))

        left = ttk.Frame(paned)
        self.tree = ttk.Treeview(left, columns=("type", "value"), show="tree headings")
        self.tree.heading("#0", text="字段")
        self.tree.heading("type", text="类型")
        self.tree.heading("value", text="值")
        self.tree.column("#0", width=300, stretch=False)
        self.tree.column("type", width=70, stretch=False)
        self.tree.column("value", width=420)
        vs = ttk.Scrollbar(left, orient=tk.VERTICAL, command=self.tree.yview)
        hs = ttk.Scrollbar(left, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        hs.grid(row=1, column=0, sticky="ew")
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)
        paned.add(left, weight=3)

        right = ttk.Frame(paned)
        nb = ttk.Notebook(right)
        nb.pack(fill=tk.BOTH, expand=True)

        self.info_text = tk.Text(nb, wrap="none", font=("Consolas", 10))
        nb.add(self.info_text, text="概要")
        self.detail_text = tk.Text(nb, wrap="none", font=("Consolas", 10))
        nb.add(self.detail_text, text="字段详情")
        self.svg_text = tk.Text(nb, wrap="none", font=("Consolas", 9))
        nb.add(self.svg_text, text="SVG 源码")
        self._notebook = nb
        paned.add(right, weight=2)

    def _build_status(self) -> None:
        self.status_var = tk.StringVar(value="就绪")
        bar = ttk.Frame(self, padding=(8, 4))
        bar.pack(fill=tk.X, side=tk.BOTTOM)
        ttk.Label(bar, textvariable=self.status_var).pack(side=tk.LEFT)
        self.progress = ttk.Progressbar(bar, length=160, mode="determinate")
        self.progress.pack(side=tk.RIGHT)

    def _tk_bind(self, seq, fn) -> None:
        # 注意：**不能**把自己的方法命名为 `_bind`——tkinter 的 bind() 内部会调
        # `self._bind(...)`，覆盖它会让所有 bind 失效（TypeError: 5 个参数）。
        tk.Tk.bind(self, seq, fn)

    def _setup_bindings(self) -> None:
        self._tk_bind("<Control-o>", lambda e: self.open_file())
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", self._on_double)

    # ---------------------------- 打开 ----------------------------
    def open_file(self) -> None:
        p = filedialog.askopenfilename(
            title="选择 SDFF 文件",
            filetypes=[("SDFF 流程图", "*.pic *.template *.sdff"), ("所有文件", "*.*")])
        if p:
            self.load_path(p)

    def open_dir(self) -> None:
        d = filedialog.askdirectory(title="选择目录（批量）")
        if d:
            self.batch_export(initial_dir=d)

    def load_path(self, path: str) -> None:
        self.status_var.set("解析中…")
        self.update_idletasks()
        try:
            fmt, doc = load_any(path)
        except Exception as exc:
            messagebox.showerror("解析失败", "%s\n\n%s" % (path, exc))
            self.status_var.set("解析失败")
            return
        self.doc = doc
        self.fmt = fmt
        self.current_path = path
        self.path_var.set(path)
        self._fill_tree()
        self._fill_info()
        self.detail_text.delete("1.0", tk.END)
        self.svg_text.delete("1.0", tk.END)
        if fmt == "sdff":
            self.status_var.set("已加载（SDFF）：%d 个流，%d 个图元"
                                % (len(doc.order), self._shape_count()))
        else:
            self.status_var.set("已加载（OLE2 模板）：%d 个图元（原 exe 不支持此格式）"
                                % self._shape_count())

    def _shape_count(self) -> int:
        if not self.doc:
            return 0
        if getattr(self, "fmt", "sdff") == "ole2":
            return len(getattr(self.doc, "shapes", []) or [])
        sh = self.doc.tree.get("Shape")
        if sh is None:
            return 0
        lst = sh.get("lstShape")
        return len(lst) if isinstance(lst, C.Container) else 0

    def _fill_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._nodes.clear()
        if not self.doc:
            return
        if getattr(self, "fmt", "sdff") == "ole2":
            self._fill_tree_ole2()
            return
        for name in self.doc.order:
            st = self.doc.streams[name]
            node = self.doc.tree.get(name)
            n = len(node) if node is not None else 0
            iid = self.tree.insert(
                "", "end", text=name, open=(name in ("DocInfo", "PageInfo")),
                values=("Section", "flag=%d  usize=%d  字段=%d" % (st.flag, st.usize, n)))
            if node is not None:
                self._add_children(iid, node, 0)

    def _fill_tree_ole2(self) -> None:
        """OLE2 模板：图元平铺成一层，每项展开为字段列表。"""
        shapes = list(getattr(self.doc, "shapes", []) or [])
        root = self.tree.insert("", "end", text="Shape（%d 个图元）" % len(shapes),
                                open=True, values=("OLE2", ""))
        for i, sh in enumerate(shapes):
            label = str(sh.get("name") or "#%d" % i)
            iid = self.tree.insert(root, "end", text=label,
                                   values=(str(sh.get("clsid", "")), "id=%s" % sh.get("id", "")))
            self._nodes[iid] = ("shape", sh, -1)
            for k in sorted(sh.keys()):
                kid = self.tree.insert(iid, "end", text=str(k),
                                       values=(type(sh[k]).__name__, str(sh[k])[:80]))
                self._nodes[kid] = (k, sh[k], -2)
        bmp = getattr(self.doc, "bitmap", b"") or b""
        if bmp:
            self.tree.insert("", "end", text="Bitmap",
                             values=("bytes", "%d 字节" % len(bmp)))
        contents = getattr(self.doc, "contents", "") or ""
        if contents:
            self.tree.insert("", "end", text="Contents",
                             values=("str", str(contents)[:80]))

    def _add_children(self, parent: str, node: C.Container, depth: int) -> None:
        if depth > 40:
            return
        for i, (name, value, tag) in enumerate(node):
            if i >= MAX_CHILDREN:
                self.tree.insert(parent, "end", text="…（还有 %d 项）" % (len(node) - MAX_CHILDREN),
                                 values=("", ""))
                break
            label = name if name is not None else "#%d" % i
            tname = J.TYPE_NAMES.get(tag, "?")
            if tag in (0x03, 0x04):
                iid = self.tree.insert(parent, "end", text=label,
                                       values=(tname, "%d 项" % len(value)))
                self._add_children(iid, value, depth + 1)
            else:
                iid = self.tree.insert(parent, "end", text=label,
                                       values=(tname, _fmt_value(tag, value)))
            self._nodes[iid] = (name, value, tag)

    def _fill_info(self) -> None:
        if not self.doc:
            return
        from .cli import info_text, info_text_ole2
        self.info_text.delete("1.0", tk.END)
        if getattr(self, "fmt", "sdff") == "ole2":
            self.info_text.insert(tk.END, info_text_ole2(self.doc, self.current_path or ""))
        else:
            self.info_text.insert(tk.END, info_text(self.doc))

    # ---------------------------- 事件 ----------------------------
    def _on_select(self, _evt=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        name, value, tag = self._nodes.get(sel[0], (None, None, None))
        self.detail_text.delete("1.0", tk.END)
        if tag is None:
            return
        lines = []
        if tag == -1:          # OLE2 图元
            lines.append("OLE2 图元: %r" % name)
            lines.append("")
            for k in sorted(value.keys()):
                lines.append("  %-16s = %r" % (k, value[k]))
            self.detail_text.insert(tk.END, "\n".join(lines))
            return
        if tag == -2:          # OLE2 图元字段
            lines.append("OLE2 字段: %r" % name)
            lines.append("value: %r" % (value,))
            self.detail_text.insert(tk.END, "\n".join(lines))
            return
        lines = ["name : %r" % name,
                 "type : %s (tag 0x%02x)" % (J.TYPE_NAMES.get(tag, "?"), tag)]
        if tag in (0x03, 0x04):
            lines.append("items: %d" % len(value))
            lines.append("")
            lines.append("有序字段列表：")
            for i, (n, v, t) in enumerate(value):
                lines.append("  [%3d] %-24s 0x%02x  %s"
                             % (i, n if n is not None else "<无名>", t,
                                _fmt_value(t, v)[:120]))
        elif tag == 0x05:
            data = value.data
            lines.append("bytes: %d   flag: %d" % (len(data), value.flag))
            lines.append("")
            lines.append("hex:")
            for off in range(0, len(data), 32):
                chunk = data[off:off + 32]
                lines.append("  %06X  %s" % (off, chunk.hex().upper()))
            if len(data) % 4 == 0 and data:
                import struct
                ints = struct.unpack_from("<%di" % (len(data) // 4), data)
                lines.append("")
                lines.append("as int32: %s" % (list(ints)[:64],))
        else:
            lines.append("value: %r" % (value,))
            if tag == 0x02:
                lines.append("")
                lines.append("repr: %r" % value)
                lines.append("len : %d 字符 / %d 字节(GBK)"
                             % (len(value), len(value.encode("gbk", "replace"))))
        self.detail_text.insert(tk.END, "\n".join(lines))

    def _on_double(self, _evt=None) -> None:
        sel = self.tree.selection()
        if sel:
            self.tree.item(sel[0], open=not self.tree.item(sel[0], "open"))

    # ---------------------------- 导出 ----------------------------
    def export(self, kind: str) -> None:
        if not self.doc or not self.current_path:
            messagebox.showinfo("提示", "请先打开一个文件")
            return
        base = os.path.splitext(os.path.basename(self.current_path))[0]
        if kind == "xml":
            p = filedialog.asksaveasfilename(
                defaultextension=".xml", initialfile=base + ".xml",
                filetypes=[("XML", "*.xml")])
        elif kind == "json":
            p = filedialog.asksaveasfilename(
                defaultextension=".json", initialfile=base + ".json",
                filetypes=[("JSON", "*.json")])
        else:
            p = filedialog.asksaveasfilename(
                defaultextension=".svg", initialfile=base + ".svg",
                filetypes=[("SVG", "*.svg")])
        if not p:
            return
        fmt = getattr(self, "fmt", "sdff")
        try:
            if kind == "xml":
                write_xml_any(fmt, self.doc, p, self.current_path)
            elif kind == "json":
                write_json_any(fmt, self.doc, p)
            else:
                if fmt != "sdff":
                    messagebox.showinfo("提示",
                                        "OLE2 模板暂不产出 SVG（原 exe 也不支持）。\n"
                                        "XML / JSON 里已包含全部图元字段。")
                    return
                from . import render_adapter as R
                svg = R.to_svg(self.doc, pic_path=self.current_path, debug_datalink=False)
                with open(p, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(svg)
                self.svg_text.delete("1.0", tk.END)
                self.svg_text.insert(tk.END, svg)
                self._notebook.select(2)
        except Exception:
            messagebox.showerror("导出失败", traceback.format_exc())
            return
        self.status_var.set("已导出：" + p)

    def batch_export(self, initial_dir: str | None = None) -> None:
        src = initial_dir or filedialog.askdirectory(title="选择输入目录（递归）")
        if not src:
            return
        out = filedialog.askdirectory(title="选择输出目录")
        if not out:
            return
        kinds = {"xml", "json"}
        ask = messagebox.askyesno("批量导出", "同时导出 SVG 预览吗？\n（较慢，但能直接看图）")
        if ask:
            kinds.add("svg")
        self.progress["value"] = 0
        self.status_var.set("批量导出中…")

        def work():
            from .cli import iter_inputs, _convert
            files = iter_inputs(src)
            total = len(files)
            ok = fail = 0
            for i, f in enumerate(files, 1):
                rel = os.path.relpath(f, src)
                stem = os.path.splitext(rel)[0]
                target = os.path.join(out, stem)
                if _convert(f, target, kinds, True, True):
                    ok += 1
                else:
                    fail += 1
                pct = int(i * 100 / max(1, total))
                self.after(0, lambda p=pct, t="%d/%d %s" % (i, total, os.path.basename(f)):
                           self._set_progress(p, t))
            self.after(0, lambda: self._batch_done(ok, fail, out))

        self._batch_job = threading.Thread(target=work, daemon=True)
        self._batch_job.start()

    def _set_progress(self, pct: int, text: str) -> None:
        self.progress["value"] = pct
        self.status_var.set(text)

    def _batch_done(self, ok: int, fail: int, out: str) -> None:
        self.progress["value"] = 100
        self.status_var.set("批量完成：成功 %d，失败 %d → %s" % (ok, fail, out))
        messagebox.showinfo("批量导出完成", "成功 %d，失败 %d\n输出：%s" % (ok, fail, out))

    # ---------------------------- 杂项 ----------------------------
    def _about(self) -> None:
        messagebox.showinfo(
            "关于",
            "SDFF 解析工具（sdfx）\n\n"
            "解析 SUPCON DCS 流程图 .pic/.template，\n"
            "输出 XML（复刻原厂 SDFF2XMLD.exe）、JSON、SVG。\n\n"
            "纯 Python 标准库实现，无第三方依赖。")

    def _order_help(self) -> None:
        messagebox.showinfo(
            "字段顺序说明",
            "原厂 exe 按「类 schema 顺序」输出字段（与文件内顺序无关），\n"
            "本工具的 XML 默认按**文件原始顺序**输出——两者语义等价。\n\n"
            "需要逐字节复刻原厂输出时，用 CLI：\n"
            "  python -m sdfx xml a.pic a.xml\n"
            "并在代码里传 XmlWriter(schema_order=True,\n"
            "    class_orders=json.load(open('_analysis/class_field_order.json')))")

    def _on_close(self) -> None:
        if self._batch_job and self._batch_job.is_alive():
            if not messagebox.askyesno("退出", "批量任务仍在运行，确定退出？"):
                return
        self.destroy()


def main() -> int:
    app = App()
    # 允许命令行带一个文件直接打开
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        app.after(120, lambda: app.load_path(sys.argv[1]))
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
