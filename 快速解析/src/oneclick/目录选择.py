"""自绘目录选择对话框，功能界面对齐系统自带目录框，但静默禁止右键。

- 顶部：地址栏式当前路径（可用复制按钮拷贝完整路径）
- 中部：目录树（逐级懒加载，无系统右键菜单）
- 底部："文件夹:" 路径输入框，可直接键入/粘贴路径并回车跳转
主题沿用工具现有蓝白色（华盖外的 BLUE 配色）。

用法：
    from 目录选择 import pick_directory
    path = pick_directory(root_win, title="选择目录")
"""

import os
import stat
import tkinter as tk
from pathlib import Path
from tkinter import ttk

# 与启动器 BLUE 一致的配色（重复声明以便本模块可独立复用）
BLUE = {
    "bg": "#f5f5f7",
    "bg_card": "#ffffff",
    "primary": "#0066cc",
    "primary_dark": "#004999",
    "primary_light": "#e8f0fb",
    "border": "#e0e0e0",
    "text": "#1d1d1f",
    "text_sub": "#7a7a7a",
    "active": "#e6f0fb",
}

_DRIVES = ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L",
           "M", "N", "O", "P", "Q", "R", "S", "T", "U", "V", "W", "X", "Y", "Z"]


def _known_folder(guid):
    """从注册表读某系统特殊文件夹的真实路径。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer"
                            r"\User Shell Folders") as key:
            val, _ = winreg.QueryValueEx(key, guid)
        return Path(os.path.expandvars(val))
    except Exception:
        return None


def _common_places():
    """返回常用位置 [(显示名, Path)]：桌面/文档/下载/图片/音乐/视频。"""
    home = Path.home()
    candidates = [
        ("桌面", _known_folder("Desktop") or home / "Desktop"),
        ("下载", _known_folder("{374DE290-123F-4565-9164-39C4925E467B}") or home / "Downloads"),
        ("文档", _known_folder("Personal") or home / "Documents"),
        ("图片", _known_folder("My Pictures") or home / "Pictures"),
        ("音乐", _known_folder("My Music") or home / "Music"),
        ("视频", _known_folder("My Video") or home / "Videos"),
    ]
    out = []
    for label, p in candidates:
        try:
            if p and p.exists():
                out.append((label, p))
        except OSError:
            continue
    return out


def _drive_nodes():
    """返回 [(显示名, Path)]：本机可选盘符。"""
    nodes = []
    for letter in _DRIVES:
        root_path = Path(f"{letter}:\\")
        try:
            if root_path.exists():
                nodes.append((f"{letter}:", root_path))
        except OSError:
            continue
    return nodes


def _iter_child_dirs(path: Path):
    """迭代目录下的一级子目录，过滤隐藏目录；尽力而为，不抛异常。"""
    try:
        for child in path.iterdir():
            if not child.is_dir():
                continue
            try:
                if child.name.startswith("."):
                    continue
                mode = child.stat().st_mode
                if stat.S_ISDIR(mode) and stat.S_IMODE(mode) & stat.S_IXUSR:
                    yield child
            except OSError:
                continue
    except OSError:
        return


class DirectoryPicker(tk.Toplevel):
    def __init__(self, master, title="选择目录", start=None):
        super().__init__(master)
        self.title(title)
        self.result = None
        self.configure(bg=BLUE["bg"])
        self._selected_path = None
        self._item_path = {}

        # 顶部：地址行（当前路径只读提示 + 复制按钮）
        addr = ttk.Frame(self, style="Content.TFrame")
        addr.pack(fill="x", padx=10, pady=(10, 4))
        ttk.Label(addr, text="位置:", background=BLUE["bg"],
                  foreground=BLUE["text_sub"]).pack(side="left")
        self.addr_var = tk.StringVar()
        ttk.Entry(addr, textvariable=self.addr_var, state="readonly",
                  foreground=BLUE["text_sub"]).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Button(addr, text="复制", style="Utility.TButton",
                   command=self._copy_path).pack(side="right")

        # 主体：左导航 + 右树
        body = ttk.Frame(self, style="Content.TFrame")
        body.pack(fill="both", expand=True, padx=10, pady=4)

        # 右树 host
        tree_host = tk.Frame(body, bg=BLUE["bg_card"], highlightthickness=1,
                             highlightbackground=BLUE["border"])
        tree_host.pack(side="left", fill="both", expand=True)
        self.tree = ttk.Treeview(tree_host, show="tree", selectmode="browse")
        self.tree.pack(side="left", fill="both", expand=True, padx=4, pady=4)
        vsb = ttk.Scrollbar(tree_host, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y", pady=1)

        # 底部：文件夹路径输入框（可直接键入/粘贴）
        frow = ttk.Frame(self, style="Content.TFrame")
        frow.pack(fill="x", padx=10, pady=(2, 4))
        ttk.Label(frow, text="文件夹:", background=BLUE["bg"],
                  foreground=BLUE["text"]).pack(side="left")
        self.path_var = tk.StringVar()
        e = ttk.Entry(frow, textvariable=self.path_var)
        e.pack(side="left", fill="x", expand=True, padx=4)
        e.bind("<Return>", self._jump)

        btns = ttk.Frame(self, style="Content.TFrame")
        btns.pack(fill="x", padx=10, pady=(2, 10))
        ttk.Button(btns, text="刷新", style="Sec.TButton",
                   command=self._refresh).pack(side="left")
        ttk.Frame(btns, style="Content.TFrame").pack(side="left", expand=True)
        ttk.Button(btns, text="取消", style="Sec.TButton",
                   command=self.destroy).pack(side="right", padx=4)
        ttk.Button(btns, text="选择文件夹", style="Primary.TButton",
                   command=self._confirm).pack(side="right", padx=4)

        self.tree.bind("<<TreeviewOpen>>", self._on_open)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", lambda e: self._confirm())
        # 静默禁止右键：树无右键菜单
        self._silence_right_click(self.tree)

        self._populate()
        if start:
            self._set_path(str(start))

        self.resizable(True, True)
        self.bind("<Escape>", lambda e: self.destroy())
        self.geometry("640x500")
        self.transient(master)
        self.wait_visibility()
        self.grab_set()

    # ---------- 数据填充 ----------
    def _populate(self):
        self.tree.delete(*self.tree.get_children())
        self._item_path = {}
        # 常用位置快捷入口（桌面/文档/下载等），优先于盘符
        for label, path in _common_places():
            iid = self.tree.insert("", "end", text=f"◎ {label}")
            self._item_path[iid] = path
            self._maybe_placeholder(iid, path)
        # 本机盘符
        for disp, path in _drive_nodes():
            iid = self.tree.insert("", "end", text=disp)
            self._item_path[iid] = path
            self._maybe_placeholder(iid, path)

    def _maybe_placeholder(self, iid, path):
        if self._has_children(path):
            self.tree.insert(iid, "end", text="…")

    def _has_children(self, path):
        try:
            for _ in _iter_child_dirs(path):
                return True
        except OSError:
            return False
        return False

    def _on_open(self, event=None):
        iid = self.tree.focus()
        path = self._item_path.get(iid)
        if path is None:
            return
        self.tree.delete(*self.tree.get_children(iid))
        for child in _iter_child_dirs(path):
            cid = self.tree.insert(iid, "end", text=child.name)
            self._item_path[cid] = child
            self._maybe_placeholder(cid, child)

    def _on_select(self, event=None):
        sel = self.tree.selection()
        if not sel:
            return
        p = self._item_path.get(sel[0])
        if p is not None:
            self._set_path(str(p))

    def _set_path(self, text):
        self._selected_path = Path(text)
        self.path_var.set(text)
        self.addr_var.set(text)

    def _reveal_in_tree(self, target: Path):
        """在树中定位 target 的父路径并选中（尽力而为）。"""
        try:
            target = target.resolve()
        except OSError:
            target = target
        cur = target
        while cur != cur.parent:
            for iid, p in self._item_path.items():
                if str(p).upper() == str(cur).upper():
                    self.tree.selection_set(iid)
                    self.tree.see(iid)
                    self.tree.focus(iid)
                    return
            cur = cur.parent

    def _jump(self, _e=None):
        text = self.path_var.get().strip()
        if not text:
            return
        p = Path(text)
        if p.exists() and p.is_dir():
            self._set_path(str(p))
            self._reveal_in_tree(p)
        else:
            self.addr_var.set("路径不存在：" + text)

    def _copy_path(self):
        self.clipboard_clear()
        self.clipboard_append(self.addr_var.get())

    def _refresh(self):
        keep = getattr(self, "_selected_path", None)
        self._populate()
        if keep:
            self._reveal_in_tree(keep)

    def _confirm(self):
        if self._selected_path is not None:
            self.result = self._selected_path
        self.destroy()

    # ---------- 静默禁止右键 ----------
    def _silence_right_click(self, widget):
        widget.bind("<Button-3>", lambda e: "break")
        widget.bind("<Button-2>", lambda e: "break")


def pick_directory(master, title="选择目录", start=None) -> str:
    """弹出自绘目录选择框，返回所选路径字符串；取消返回空串。"""
    dlg = DirectoryPicker(master, title=title, start=start)
    master.wait_window(dlg)
    return str(dlg.result) if dlg.result else ""


if __name__ == "__main__":
    # 无头环境下仅自检：常用位置 + 盘符枚举
    print("常用位置:", _common_places())
    print("盘符:", _drive_nodes())