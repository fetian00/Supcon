# -*- coding: utf-8 -*-
"""位号规范化工具 —— 扫描 → 人工切段 → 确认生成。

拖入 / 多选 .pic 后先只读扫描，列出所有显示槽位号和切段建议；
人工确认切段、站号与分隔符后再写入 输出\\ 目录。
"""
from __future__ import annotations

import glob
import os
import queue
import re
import sys
import threading
import traceback
from collections import Counter
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from tag_norm import (NUMBER_SEP, PREFIX, apply_correction,
                      canonical_tag, digit_skeleton, format_segments,
                      normalize_pic, normalize_pic_mapped, remap_segments,
                      scan_pic, suggest_segments, tag_prefix, tag_runs,
                      tag_signature)

# 打包后：资源在 _MEIPASS，输出应写到 EXE 所在目录
APPDIR = (os.path.dirname(os.path.abspath(sys.executable))
          if getattr(sys, "frozen", False) else os.path.dirname(HERE))
OUTDIR = os.path.join(APPDIR, "输出")
RECORD_NAME = "修改记录.txt"
RECORD_PATH = os.path.join(OUTDIR, RECORD_NAME)
VERSION = "1.20"
PAPER, INK, MUTED = "#f7f6f2", "#1c1c1c", "#8a8578"
SEP_CHOICES = ("-", "_", "空")

HELP_TEXT = """一、扫描
点「扫描 .pic」可多选，或把 .pic 拖进窗口。
扫描只读，不改源文件。

二、表格
表格就是预览，生成时逐行照抄表格。
NAME = 显示槽，VALUE = 数据槽，外形 = 字母/数字分布，分组 = 数字骨架。
位号被改动过的行显示为绿色。
按位号前缀排序，同前缀相邻（如 CCSPDI、CCSPI、CCST），不插组头。
双击 NAME 可直接编辑：输入时不含分隔符（如 PI10101），
回车或点开别处后按当前切段和显示分隔符自动加回，VALUE 立即跟随。

三、切段
选中一行：字母框可直接改，数字框锁定；切段用 | 分隔；
「套用到同组」按分组列的数字骨架套切段。
组名：按前缀（开头字母）分组，改成新组名后点「整组改名」，
同前缀位号统一换前缀，数字和末尾字母不变。
多行定位：表格里 Ctrl / Shift 多选，按相同字符位置删改（如 OCR 1→I），
一次改完所选行。
恢复扫描值 / 清除所选修正：撤销手动修改。

四、修正
整批共有的错字 / 缺字：填「查找 / 替换为」、选范围，点「添加修正」。
可连续添加多条，规则按添加顺序依次执行；可限定组。
规则表显示已添加的修正，可删除所选或清空；改动预览逐行列出最终结果。

五、输出
在「输出格式」设置站号与分隔符，点「应用并生成」。
站号分隔符、数据分隔符默认是下划线，可按需改。
结果写入 输出\\，每次生成追加 输出\\修改记录.txt。

「限定组 / 套用到同组」按数字骨架：数字换成 #，如 CCST######BC。
组名按前缀分组，范围可能大于一个数字骨架组。
分组和组名都按表格实际写出的位号计算（如 PL→PI、T0→TI）。
「限定组」按扫描分组匹配；规则改前缀后该行仍归原组，不会自己失效。"""

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except Exception:
    HAS_DND = False


class App:
    def __init__(self, root):
        self.root = root
        self.busy = False
        self.queue = queue.Queue()
        self.files = []
        self.rows = []
        self.current = None
        self._loading = False
        self.row_iid = {}
        self.iid_row = {}
        self._view_order = []
        self.letter_vars = []
        self.letter_tokens = []
        self._name_edit = None
        self.rules = []
        root.title("位号规范化工具 v%s" % VERSION)
        root.geometry("1120x780")
        root.configure(bg=PAPER)
        self._build()
        if HAS_DND:
            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<Drop>>", self.on_drop)
        self.root.after(120, self._poll)

    # ---------- 界面 ----------
    def _build(self):
        head = tk.Frame(self.root, bg=PAPER)
        head.pack(fill="x", padx=20, pady=(12, 2))
        tk.Label(head, text="位号规范化", bg=PAPER, fg=INK,
                 font=("Microsoft YaHei UI", 15, "bold")).pack(side="left")
        tk.Label(head, text="v%s" % VERSION, bg=PAPER, fg=MUTED,
                 font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(8, 0))
        tk.Button(head, text="?", command=self.show_help, bg="#e8eee9",
                  fg=INK, activebackground="#d8e2da", relief="flat", bd=0,
                  highlightthickness=0, cursor="hand2", width=2,
                  font=("Microsoft YaHei UI", 11, "bold")).pack(side="right")

        bar = tk.Frame(self.root, bg=PAPER)
        bar.pack(fill="x", padx=20, pady=4)
        self.btn_scan = tk.Button(bar, text="扫描 .pic",
                                  command=self.pick, bg="#cfe3d6", fg="#1f4d36",
                                  activebackground="#c0d9c9",
                                  font=("Microsoft YaHei UI", 10), relief="flat",
                                  padx=14, pady=7)
        self.btn_scan.pack(side="left")
        tk.Button(bar, text="清空", command=self.clear,
                  bg="#e9e9e6", fg=INK, activebackground="#dededb",
                  font=("Microsoft YaHei UI", 9),
                  relief="flat", padx=10, pady=6).pack(side="left", padx=8)
        self.btn_apply = tk.Button(bar, text="应用并生成", command=self.apply,
                                   state="disabled", bg="#ead6c2", fg="#5c3b1c",
                                   activebackground="#e0c8b0",
                                   disabledforeground="#a49a8e",
                                   font=("Microsoft YaHei UI", 10), relief="flat",
                                   padx=14, pady=7)
        self.btn_apply.pack(side="right")
        tk.Button(bar, text="输出目录", command=self.open_out,
                  bg="#e9e9e6", fg=INK, activebackground="#dededb",
                  font=("Microsoft YaHei UI", 9),
                  relief="flat", padx=10, pady=6).pack(side="right", padx=8)

        bottom = tk.Frame(self.root, bg=PAPER)
        bottom.pack(side="bottom", fill="x")

        mid = tk.Frame(self.root, bg=PAPER)
        cols = ("disp", "data", "sig", "grp")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", height=12,
                                 selectmode="extended")
        for cid, txt, w in (("disp", "NAME", 300),
                            ("data", "VALUE", 350),
                            ("sig", "外形", 140),
                            ("grp", "分组", 210)):
            self.tree.heading(cid, text=txt)
            self.tree.column(cid, width=w, anchor="w")
        self.tree.tag_configure("changed", foreground="#1e7b3c")
        vsb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", self._begin_name_edit)
        self.tree.bind("<Control-a>", self._select_all)
        style = ttk.Style()
        style.configure("Treeview", font=("Consolas", 9), rowheight=20)
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 9))
        self.empty_hint = tk.Label(
            mid, text="点「扫描 .pic」或把 .pic 拖进来",
            bg=PAPER, fg=MUTED, justify="center",
            font=("Microsoft YaHei UI", 10))
        self.empty_hint.place(relx=0.5, rely=0.45, anchor="center")
        self.empty_hint.lift()

        self.hit_var = tk.StringVar(value="命中 0 行")

        self.tabs = ttk.Notebook(bottom)
        self.tabs.pack(fill="x", padx=20, pady=(4, 2))

        tab_batch = ttk.Frame(self.tabs, padding=(10, 8))
        line = ttk.Frame(tab_batch)
        line.pack(fill="x")
        self.find = tk.StringVar()
        self.replace = tk.StringVar()
        self.scope = tk.StringVar(value="仅前缀")
        ttk.Label(line, text="查找").pack(side="left")
        ttk.Entry(line, textvariable=self.find, width=14).pack(
            side="left", padx=(4, 14))
        ttk.Label(line, text="替换为").pack(side="left")
        ttk.Entry(line, textvariable=self.replace, width=14).pack(
            side="left", padx=(4, 14))
        ttk.Label(line, text="范围").pack(side="left")
        ttk.Combobox(line, textvariable=self.scope,
                     values=("仅前缀", "任意位置"), state="readonly",
                     width=8).pack(side="left", padx=(4, 8))
        ttk.Button(line, text="添加修正",
                   command=self.add_rule).pack(side="left")
        line2 = ttk.Frame(tab_batch)
        line2.pack(fill="x", pady=(6, 0))
        ttk.Label(line2, text="限定组").pack(side="left")
        self.shape_filter = tk.StringVar(value="全部")
        self.shape_combo = ttk.Combobox(line2, textvariable=self.shape_filter,
                                        values=("全部",), state="readonly",
                                        width=16)
        self.shape_combo.pack(side="left", padx=(4, 10))
        ttk.Button(line2, text="删除所选规则",
                   command=self.remove_rules).pack(side="left")
        ttk.Button(line2, text="清空规则",
                   command=self.clear_rules).pack(side="left", padx=(6, 0))
        self.shape_info_var = tk.StringVar()
        ttk.Label(tab_batch, textvariable=self.shape_info_var,
                  foreground=MUTED, wraplength=1000).pack(
            anchor="w", pady=(2, 0))
        panes = ttk.Frame(tab_batch)
        panes.pack(fill="x", pady=(4, 0))
        rule_box = ttk.Frame(panes)
        rule_box.pack(side="left", fill="y")
        ttk.Label(rule_box, text="修正规则（按顺序执行）").pack(anchor="w")
        self.rules_tree = ttk.Treeview(
            rule_box, columns=("find", "rep", "scope"), show="headings",
            height=3, selectmode="extended")
        for cid, txt, w in (("find", "查找", 90), ("rep", "替换为", 90),
                            ("scope", "范围", 85)):
            self.rules_tree.heading(cid, text=txt)
            self.rules_tree.column(cid, width=w, anchor="w")
        rsb = ttk.Scrollbar(rule_box, orient="vertical",
                            command=self.rules_tree.yview)
        self.rules_tree.configure(yscrollcommand=rsb.set)
        self.rules_tree.pack(side="left", fill="x")
        rsb.pack(side="left", fill="y")
        prev = ttk.Frame(panes)
        prev.pack(side="left", fill="x", expand=True, padx=(16, 0))
        ttk.Label(prev, text="改动预览").pack(anchor="w")
        self.batch_preview = ttk.Treeview(prev, columns=("old", "new"),
                                          show="headings", height=3)
        for cid, txt, w in (("old", "原值", 300), ("new", "修正后", 300)):
            self.batch_preview.heading(cid, text=txt)
            self.batch_preview.column(cid, width=w, anchor="w")
        pvsb = ttk.Scrollbar(prev, orient="vertical",
                             command=self.batch_preview.yview)
        self.batch_preview.configure(yscrollcommand=pvsb.set)
        self.batch_preview.pack(side="left", fill="x", expand=True)
        pvsb.pack(side="left", fill="y")
        self.batch_preview_var = tk.StringVar(value="批量改动 0 行")
        ttk.Label(prev, textvariable=self.batch_preview_var,
                  foreground=MUTED).pack(anchor="w")

        tab_single = ttk.Frame(self.tabs, padding=(10, 8))
        line1 = ttk.Frame(tab_single)
        line1.pack(fill="x")
        ttk.Label(line1, text="切段").pack(side="left")
        self.seg_var = tk.StringVar()
        ttk.Entry(line1, textvariable=self.seg_var, width=46).pack(
            side="left", padx=(4, 8))
        ttk.Button(line1, text="套用到同组",
                   command=self.apply_shape).pack(side="left")
        self.detail_var = tk.StringVar()
        line2 = ttk.Frame(tab_single)
        line2.pack(fill="x", pady=(6, 0))
        ttk.Label(line2, text="字母").pack(side="left")
        self.letters_frame = tk.Frame(line2, bg=PAPER)
        self.letters_frame.pack(side="left", padx=(4, 8))
        ttk.Button(line2, text="恢复扫描值",
                   command=self.reset_fix).pack(side="left")
        line_g = ttk.Frame(tab_single)
        line_g.pack(fill="x", pady=(6, 0))
        ttk.Label(line_g, text="组名").pack(side="left")
        self.group_var = tk.StringVar()
        self.group_entry = ttk.Entry(line_g, textvariable=self.group_var,
                                     width=14)
        self.group_entry.pack(side="left", padx=(4, 8))
        self.group_entry.bind("<Return>",
                              lambda _e: self.apply_group_name())
        ttk.Button(line_g, text="整组改名",
                   command=self.apply_group_name).pack(side="left")
        self.group_info_var = tk.StringVar()
        ttk.Label(line_g, textvariable=self.group_info_var,
                  foreground=MUTED).pack(side="left", padx=(10, 0))
        ttk.Label(tab_single, textvariable=self.detail_var,
                  foreground=INK).pack(anchor="w", pady=(6, 0))
        line3 = ttk.Frame(tab_single)
        line3.pack(fill="x", pady=(8, 0))
        ttk.Label(line3, text="多行定位").pack(side="left")
        ttk.Label(line3, text="从第").pack(side="left", padx=(6, 0))
        self.pos_var = tk.StringVar(value="1")
        ttk.Entry(line3, textvariable=self.pos_var, width=4).pack(
            side="left", padx=(2, 2))
        ttk.Label(line3, text="个字符起 删").pack(side="left")
        self.del_var = tk.StringVar(value="0")
        ttk.Entry(line3, textvariable=self.del_var, width=3).pack(
            side="left", padx=(2, 2))
        ttk.Label(line3, text="个 插入").pack(side="left")
        self.ins_var = tk.StringVar()
        ttk.Entry(line3, textvariable=self.ins_var, width=12).pack(
            side="left", padx=(2, 8))
        ttk.Button(line3, text="应用到所选行",
                   command=self.apply_positional).pack(side="left")
        ttk.Button(line3, text="清除所选修正",
                   command=self.clear_selected_fix).pack(
            side="left", padx=(6, 0))
        self.pos_info_var = tk.StringVar()
        ttk.Label(tab_single, textvariable=self.pos_info_var,
                  foreground=MUTED, wraplength=960).pack(anchor="w", pady=(4, 0))

        tab_fmt = ttk.Frame(self.tabs, padding=(10, 8))
        self.station = tk.StringVar(value=PREFIX)
        self.station_sep = tk.StringVar(value="_")
        self.display_sep = tk.StringVar(value=NUMBER_SEP)
        self.data_sep = tk.StringVar(value="_")
        fields = (("站号", self.station, None, 14),
                  ("站号分隔符", self.station_sep, SEP_CHOICES, 6),
                  ("显示分隔符", self.display_sep, SEP_CHOICES, 6),
                  ("数据分隔符", self.data_sep, SEP_CHOICES, 6))
        for col, (label, var, choices, width) in enumerate(fields):
            ttk.Label(tab_fmt, text=label).grid(
                row=0, column=col, padx=(0, 16), sticky="w")
            if choices:
                ttk.Combobox(tab_fmt, textvariable=var, values=choices,
                             state="readonly", width=width).grid(
                    row=1, column=col, padx=(0, 16), sticky="w")
            else:
                ttk.Entry(tab_fmt, textvariable=var, width=width).grid(
                    row=1, column=col, padx=(0, 16), sticky="w")
        self.sample_var = tk.StringVar()
        ttk.Label(tab_fmt, textvariable=self.sample_var).grid(
            row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))

        self.tab_fmt = tab_fmt
        self.tab_single = tab_single
        self.tab_batch = tab_batch
        self.tabs.add(tab_fmt, text="输出格式")
        self.tabs.add(tab_single, text="切段")
        self.tabs.add(tab_batch, text="修正")
        self.tabs.select(tab_fmt)
        self.tabs.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self.log = tk.Text(bottom, height=3, bg="#fbfbfb", fg=INK, bd=0,
                           font=("Consolas", 9), wrap="word", padx=10, pady=6)
        self.log.pack(fill="x", padx=20, pady=(4, 2))
        self.log.configure(state="disabled")

        mid.pack(fill="both", expand=True, padx=20, pady=(4, 2))

        for var in (self.station, self.station_sep,
                    self.display_sep, self.data_sep):
            var.trace_add("write", self._on_settings)
        self.seg_var.trace_add("write", self._on_seg_edit)
        for var in (self.pos_var, self.del_var, self.ins_var):
            var.trace_add("write", self._update_pos_preview)
        for var in (self.find, self.replace, self.scope, self.shape_filter):
            var.trace_add("write", self._on_batch)
        self._update_sample()
        self.write("点「扫描 .pic」或拖入文件；扫描只读，不改源文件。")

    # ---------- 设置 / 预览 ----------
    def _sep(self, var):
        v = var.get()
        return "" if v == "空" else v

    def _settings(self):
        return (self.station.get().strip(), self._sep(self.station_sep),
                self._sep(self.display_sep), self._sep(self.data_sep))

    def _show_hint(self, text):
        self.empty_hint.configure(text=text)
        self.empty_hint.place(relx=0.5, rely=0.45, anchor="center")
        self.empty_hint.lift()

    def _hide_hint(self):
        self.empty_hint.place_forget()

    # ---------- 修正（只会改预览行，生成时照抄预览） ----------
    @staticmethod
    def _scope_text(scope):
        return "仅前缀" if scope == "prefix" else "任意位置"

    def _draft_rule(self):
        key = canonical_tag(self.find.get())
        new = canonical_tag(self.replace.get())
        if not key or not new:
            return None
        return {"find": key, "replace": new,
                "scope": "prefix" if self.scope.get() == "仅前缀" else "any"}

    def _active_rules(self):
        rules = list(self.rules)
        draft = self._draft_rule()
        if draft and draft not in rules:
            rules.append(draft)
        return rules

    def _batch_effective(self, row):
        base = canonical_tag(row["tag"])
        rules = self._active_rules()
        if not rules:
            return base
        group = self.shape_filter.get()
        if (group and group != "全部"
                and digit_skeleton(self._base_out_tag(row)) != group):
            return base
        cur = base
        for rule in rules:
            cur = apply_correction(cur, rule["find"], rule["replace"],
                                   rule["scope"])
        return cur

    def add_rule(self):
        if self.busy:
            return
        draft = self._draft_rule()
        if not draft:
            self.write("[提示] 查找和替换为都填写后才能添加修正")
            return
        if draft in self.rules:
            self.write("[提示] 这条修正已存在")
            return
        self.rules.append(draft)
        self._refresh_rules()
        self._loading = True
        self.find.set("")
        self.replace.set("")
        self._loading = False
        self._on_batch()
        self.write("[添加修正] %s → %s（%s）" % (
            draft["find"], draft["replace"], self._scope_text(draft["scope"])))

    def _refresh_rules(self):
        tree = self.rules_tree
        tree.delete(*tree.get_children())
        for i, rule in enumerate(self.rules):
            tree.insert("", "end", iid="q%d" % i, values=(
                rule["find"], rule["replace"],
                self._scope_text(rule["scope"])))

    def remove_rules(self):
        if self.busy:
            return
        sel = [self.rules_tree.index(iid)
               for iid in self.rules_tree.selection()]
        if not sel:
            self.write("[提示] 先在规则表里选中要删除的修正")
            return
        for i in sorted(sel, reverse=True):
            if 0 <= i < len(self.rules):
                del self.rules[i]
        self._refresh_rules()
        self._on_batch()
        self.write("[删除规则] 剩 %d 条" % len(self.rules))

    def clear_rules(self):
        if self.busy or not self.rules:
            return
        n = len(self.rules)
        self.rules = []
        self._refresh_rules()
        self._on_batch()
        self.write("[清空规则] 已清除 %d 条" % n)

    def _reset_rules(self):
        self.rules = []
        self._loading = True
        self.find.set("")
        self.replace.set("")
        self._loading = False
        self._refresh_rules()

    def _refresh_shapes(self):
        cnt = Counter(digit_skeleton(self._base_out_tag(r)) for r in self.rows)
        vals = ["全部"] + sorted(cnt)
        self.shape_combo.configure(values=tuple(vals))
        if self.shape_filter.get() not in vals:
            self.shape_filter.set("全部")
        if cnt:
            self.shape_info_var.set("全部 %d 行 ｜ %s" % (
                len(self.rows),
                " ｜ ".join("%s %d 行" % (s, cnt[s]) for s in sorted(cnt))))
        else:
            self.shape_info_var.set("")

    def _out_tag(self, row):
        """表格当前会写出的位号（切段拼回），作为显示 / 排序的唯一口径。"""
        out = canonical_tag("".join(row.get("segments") or []))
        return out or canonical_tag(row.get("eff_tag") or row["tag"])

    def _base_out_tag(self, row):
        """扫描建议的位号（批量修正前），限定组按它匹配，规则改前缀也不会自锁。"""
        base = canonical_tag("".join(row.get("base_segments") or []))
        return base or canonical_tag(row["tag"])

    def _derive_row(self, row):
        eff = (canonical_tag(row["corrected"]) if row.get("corrected")
               else self._batch_effective(row))
        if row.get("eff_tag") == eff and row.get("segments"):
            return eff
        row["eff_tag"] = eff
        segs = remap_segments(row["tag"], eff, row.get("base_segments"))
        if not segs:
            segs = suggest_segments(eff) or [eff]
        row["segments"] = segs
        return eff

    def _sync_seg_entry(self, row):
        self._loading = True
        self.seg_var.set("|".join(row["segments"]))
        self._loading = False

    def _update_hits(self):
        n_batch = n_manual = 0
        for row in self.rows:
            base = canonical_tag(row["tag"])
            if row.get("corrected"):
                n_manual += 1
            elif (row.get("eff_tag") or base) != base:
                n_batch += 1
        self.hit_var.set("命中 %d 行%s" % (
            n_batch, ("，手动修正 %d 行" % n_manual) if n_manual else ""))
        self._update_batch_preview()

    def _update_batch_preview(self):
        tree = self.batch_preview
        tree.delete(*tree.get_children())
        items = []
        for row in self.rows:
            if row.get("corrected"):
                continue
            base = canonical_tag(row["tag"])
            new = self._batch_effective(row)
            if new != base:
                items.append((base, new))
        for old, new in items[:200]:
            tree.insert("", "end", values=(old, new))
        extra = "" if len(items) <= 200 else "（仅显示前 200 行）"
        self.batch_preview_var.set("将改动 %d 行%s" % (len(items), extra))

    def _on_batch(self, *_):
        if self._loading or self.busy or not self.rows:
            return
        for i, row in enumerate(self.rows):
            self._derive_row(row)
            self._refresh_row(i)
        self._resort()
        self._sync_group_entry()
        self._update_sample()
        self._update_hits()
        self._update_pos_preview()

    # ---------- 字母编辑（数字锁定） ----------
    def _rebuild_letter_editor(self):
        for w in self.letters_frame.winfo_children():
            w.destroy()
        self.letter_vars = []
        self.letter_tokens = []
        if self.current is None or self.current >= len(self.rows):
            return
        row = self.rows[self.current]
        out = self._out_tag(row)
        self.letter_tokens = re.findall(r"[A-Za-z]+|[0-9]+", out)
        for tok in self.letter_tokens:
            if tok[0].isalpha():
                var = tk.StringVar(value=tok)
                ent = tk.Entry(self.letters_frame, textvariable=var,
                               width=max(2, min(len(tok), 10)),
                               justify="center", font=("Consolas", 10))
                ent.pack(side="left")
                var.trace_add("write", self._on_letters_edit)
                ent.bind("<FocusOut>", self._on_letters_done)
                self.letter_vars.append(var)
            else:
                tk.Label(self.letters_frame, text=tok, bg="#e8eee9", fg=INK,
                         font=("Consolas", 10), padx=4).pack(side="left")

    def _on_letters_edit(self, *_):
        if (self._loading or self.busy or self.current is None
                or self.current >= len(self.rows)):
            return
        vals = [v.get() for v in self.letter_vars]
        if any(not re.fullmatch(r"[A-Za-z]*", v) for v in vals):
            return
        parts, vi = [], 0
        for tok in self.letter_tokens:
            if tok[0].isalpha():
                parts.append(vals[vi])
                vi += 1
            else:
                parts.append(tok)
        new = "".join(parts)
        if not new:
            return
        row = self.rows[self.current]
        if new == self._out_tag(row):
            return
        base = canonical_tag(row["tag"])
        row["corrected"] = "" if new == base else new
        row["eff_tag"] = None
        self._derive_row(row)
        self._sync_seg_entry(row)
        self._refresh_row(self.current)
        self._update_sample()
        self._update_hits()
        self._update_pos_preview()

    def _on_letters_done(self, _e=None):
        self._sync_group_entry()
        self._resort()

    # ---------- 主表格双击改 NAME（VALUE 自动跟随） ----------
    def _on_tab_changed(self, _e=None):
        if self.busy:
            return
        try:
            cur = self.tabs.select()
        except tk.TclError:
            return
        if (cur == str(self.tab_single) and self.current is not None
                and self.current < len(self.rows)):
            row = self.rows[self.current]
            self._loading = True
            self.seg_var.set("|".join(row["segments"]))
            self._loading = False
            self._rebuild_letter_editor()
            self._sync_group_entry()
            self._update_sample()
            self._update_pos_preview()

    def _begin_name_edit(self, e):
        if self.busy or not self.rows:
            return
        if self._name_edit is not None:
            self._commit_name_edit()
        iid = self.tree.identify_row(e.y)
        if not iid or iid not in self.iid_row:
            return
        if self.tree.identify_column(e.x) != "#1":
            return
        bbox = self.tree.bbox(iid, "disp")
        if not bbox:
            return
        x, y, w, h = bbox
        ent = tk.Entry(self.tree, font=("Consolas", 10), relief="solid",
                       bd=1, highlightthickness=0)
        ent.insert(0, self._out_tag(self.rows[self.iid_row[iid]]))
        ent.select_range(0, "end")
        ent.place(x=x, y=y, width=w, height=h)
        ent.focus_set()
        self._name_edit = (self.iid_row[iid], ent)
        ent.bind("<Return>", lambda _e: self._commit_name_edit())
        ent.bind("<Escape>", lambda _e: self._cancel_name_edit())
        ent.bind("<FocusOut>", lambda _e: self._commit_name_edit())
        ent.bind("<MouseWheel>", self._name_edit_wheel)

    def _name_edit_wheel(self, e):
        self._commit_name_edit()
        steps = int(-e.delta / 120) or (-1 if e.delta > 0 else 1)
        self.tree.yview_scroll(steps, "units")

    def _commit_name_edit(self):
        if self._name_edit is None:
            return
        i, ent = self._name_edit
        self._name_edit = None
        text = ent.get()
        ent.destroy()
        self._apply_name_text(i, text)

    def _cancel_name_edit(self):
        if self._name_edit is None:
            return
        _i, ent = self._name_edit
        self._name_edit = None
        ent.destroy()

    def _apply_name_text(self, i, text):
        if i is None or i < 0 or i >= len(self.rows):
            return
        new = canonical_tag(text)
        if not new:
            return
        row = self.rows[i]
        segs = self._split_edited(row, new)
        if not segs:
            return
        row["segments"] = segs
        base = canonical_tag(row["tag"])
        if new == base:
            row["base_segments"] = list(segs)
        row["corrected"] = "" if new == base else new
        row["eff_tag"] = new
        self._refresh_row(i)
        self._resort()
        if self.current == i:
            self._loading = True
            self.seg_var.set("|".join(segs))
            self._loading = False
            self._rebuild_letter_editor()
        self._update_sample()
        self._update_hits()
        self._update_pos_preview()

    def _split_edited(self, row, new):
        cur = [s for s in (row.get("segments") or []) if s]
        old = self._out_tag(row)
        if (cur and len(new) == len(old)
                and sum(len(s) for s in cur) == len(old)):
            segs, pos = [], 0
            for s in cur:
                segs.append(new[pos:pos + len(s)])
                pos += len(s)
            if "".join(segs) == new:
                return [s for s in segs if s]
        sug = suggest_segments(new)
        if sug and "".join(sug) == new:
            return sug
        runs = tag_runs(new)
        if runs and "".join(runs) == new:
            return runs
        return [new]

    def _current_prefix(self):
        return tag_prefix(self._out_tag(self.rows[self.current]))

    def _sync_group_entry(self):
        if self.current is None or self.current >= len(self.rows):
            self.group_var.set("")
            self.group_info_var.set("")
            return
        prefix = self._current_prefix()
        same = sum(1 for r in self.rows if tag_prefix(self._out_tag(r)) == prefix)
        self.group_var.set(prefix)
        self.group_info_var.set("当前组 %s · %d 行" % (prefix or "（无前缀）", same))

    def apply_group_name(self):
        if self.busy or self.current is None or self.current >= len(self.rows):
            return
        old = self._current_prefix()
        if not old:
            self.write("[提示] 当前行没有字母前缀，无法整组改名")
            return
        new = re.sub(r"[^A-Za-z]", "", self.group_var.get()).upper()
        if not new:
            self.write("[提示] 组名只能是字母")
            return
        if new == old:
            self.write("[提示] 组名没有变化")
            return
        changed = 0
        samples = []
        for i, row in enumerate(self.rows):
            out = self._out_tag(row)
            if tag_prefix(out) != old:
                continue
            new_out = new + out[len(old):]
            segs = (remap_segments(out, new_out, row["segments"])
                    or suggest_segments(new_out) or [new_out])
            row["corrected"] = new_out
            row["eff_tag"] = new_out
            row["segments"] = segs
            self._refresh_row(i)
            changed += 1
            if len(samples) < 3:
                samples.append("%s → %s" % (out, new_out))
        self._resort()
        self._sync_entry()
        self._update_sample()
        self._update_hits()
        self._update_pos_preview()
        msg = "[整组改名] %s → %s：%d 行，数字不变" % (old, new, changed)
        self.write(msg)
        if samples:
            self.write("   " + "；".join(samples))

    def reset_fix(self):
        if self.busy or self.current is None or self.current >= len(self.rows):
            return
        row = self.rows[self.current]
        if not row.get("corrected"):
            return
        row["corrected"] = ""
        row["eff_tag"] = None
        self._derive_row(row)
        self._refresh_row(self.current)
        self._rebuild_letter_editor()
        self._sync_seg_entry(row)
        self._sync_group_entry()
        self._resort()
        self._update_sample()
        self._update_hits()
        self._update_pos_preview()

    @staticmethod
    def _common_prefix(tags):
        vals = [canonical_tag(t) for t in tags if t]
        if len(vals) < 2:
            return ""
        p = vals[0]
        for v in vals[1:]:
            while p and not v.startswith(p):
                p = p[:-1]
            if not p:
                return ""
        return p if len(p) >= 2 else ""

    def _values(self, row):
        disp, data = format_segments(row["segments"], *self._settings())
        out = self._out_tag(row)
        sig1, sig2 = tag_signature(row["tag"]), tag_signature(out)
        sig = sig1 if sig1 == sig2 else "%s→%s" % (sig1, sig2)
        return (disp, data, sig, digit_skeleton(out))

    # ---------- 软分组视图（只排序，不插组头） ----------
    def _sort_key(self, row):
        out = self._out_tag(row)
        return (tag_prefix(out), out, row["tag"])

    def _rebuild_tree(self):
        keep = set(self.iid_row[iid] for iid in self.tree.selection()
                   if iid in self.iid_row)
        self.tree.delete(*self.tree.get_children())
        self.row_iid = {}
        self.iid_row = {}
        self._view_order = sorted(range(len(self.rows)), key=lambda i: self._sort_key(self.rows[i]))
        for i in self._view_order:
            iid = "r%d" % i
            row = self.rows[i]
            self.tree.insert("", "end", iid=iid, values=self._values(row),
                             tags=self._row_tags(row))
            self.row_iid[i] = iid
            self.iid_row[iid] = i
        ids = [self.row_iid[i] for i in self._view_order if i in keep]
        if ids:
            self.tree.selection_set(ids)
            focus_iid = (self.row_iid[self.current]
                         if self.current in self.row_iid else ids[0])
            self.tree.focus(focus_iid)
            self.tree.see(focus_iid)

    def _resort(self):
        """前缀变了才重排，避免输入时表格跳动。"""
        if not self.rows:
            return
        order = sorted(range(len(self.rows)),
                       key=lambda i: self._sort_key(self.rows[i]))
        if order == self._view_order:
            return
        self._rebuild_tree()

    def _row_tags(self, row):
        base = canonical_tag(row["tag"])
        return ("changed",) if (row.get("corrected")
                                or self._out_tag(row) != base) else ()

    def _refresh_row(self, i):
        iid = self.row_iid.get(i) or str(i)
        if 0 <= i < len(self.rows) and self.tree.exists(iid):
            row = self.rows[i]
            self.tree.item(iid, values=self._values(row),
                           tags=self._row_tags(row))

    def _refresh_all(self):
        for i in range(len(self.rows)):
            self._refresh_row(i)

    def _update_sample(self):
        has_row = self.current is not None and self.current < len(self.rows)
        if has_row:
            segs = self.rows[self.current]["segments"]
        elif self.rows:
            segs = self.rows[0]["segments"]
        else:
            segs = ["TI", "10218"]
            self.sample_var.set(
                "示例 显示 %s    数据 %s"
                % format_segments(segs, *self._settings()))
            self.detail_var.set("")
            return
        disp, data = format_segments(segs, *self._settings())
        self.sample_var.set("预览：显示 %s    数据 %s" % (disp, data))
        self.detail_var.set("→ 显示 %s ｜ 数据 %s" % (disp, data))

    def _on_settings(self, *_):
        if self.busy:
            return
        self._refresh_all()
        self._update_sample()

    def _on_seg_edit(self, *_):
        if (self._loading or self.busy or self.current is None
                or self.current >= len(self.rows)):
            return
        segs = [s.strip() for s in self.seg_var.get().split("|") if s.strip()]
        if not segs:
            return
        row = self.rows[self.current]
        row["segments"] = segs
        if (row.get("eff_tag") or canonical_tag(row["tag"])) == canonical_tag(row["tag"]):
            row["base_segments"] = list(segs)
        self._refresh_row(self.current)
        self._update_sample()

    def _on_select(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            self._update_pos_preview()
            return
        idx = self.iid_row.get(self.tree.focus())
        if idx is None:
            for iid in sel:
                if iid in self.iid_row:
                    idx = self.iid_row[iid]
                    break
        if idx is None:
            return
        same_row = idx == self.current
        self.current = idx
        row = self.rows[self.current]
        self._loading = True
        self.seg_var.set("|".join(row["segments"]))
        self._loading = False
        if not same_row:
            self._rebuild_letter_editor()
            self._sync_group_entry()
        self._update_sample()
        self._update_pos_preview()

    # ---------- 多行按位置删改 ----------
    def _selected_rows(self):
        return [self.iid_row[iid] for iid in self.tree.selection()
                if iid in self.iid_row]

    def _parse_pos(self):
        try:
            pos = int(self.pos_var.get())
            n = int(self.del_var.get())
        except ValueError:
            return None
        text = re.sub(r"[-_\s]", "", self.ins_var.get())
        if pos < 1 or n < 0 or not re.fullmatch(r"[A-Za-z0-9]*", text):
            return None
        return pos, n, text

    def _pos_edit(self, eff):
        p = self._parse_pos()
        if not p:
            return None
        pos, n, text = p
        start = pos - 1
        if start > len(eff):
            return None
        return eff[:start] + text + eff[start + n:]

    def _update_pos_preview(self, *_):
        if self._loading or not self.rows:
            self.pos_info_var.set("")
            return
        sel = self._selected_rows()
        if not sel:
            self.pos_info_var.set(
                "未选行：在表格里 Ctrl / Shift 多选，再按相同位置删改")
            return
        idx = self.current if self.current in sel else sel[0]
        eff = self._out_tag(self.rows[idx])
        new = self._pos_edit(eff)
        msg = "已选 %d 行" % len(sel)
        if new is None:
            msg += " ｜ 位置 / 字数无效，或超出该行长度"
        else:
            msg += " ｜ 示例 %s → %s" % (eff, new)
        self.pos_info_var.set(msg)

    def _sync_entry(self):
        if self.current is None or self.current >= len(self.rows):
            return
        row = self.rows[self.current]
        self._sync_seg_entry(row)
        self._rebuild_letter_editor()
        self._sync_group_entry()

    def apply_positional(self):
        if self.busy or not self.rows:
            return
        sel = self._selected_rows()
        if not sel:
            self.write("[提示] 先在表格里框选要改的行（Ctrl / Shift 多选）")
            return
        p = self._parse_pos()
        if not p:
            self.write("[提示] 位置需 ≥1 的整数，删除个数需 ≥0，插入只能是字母数字")
            return
        pos, n, text = p
        if n == 0 and not text:
            self.write("[提示] 删除 0 个且不插入，没有可改的内容")
            return
        changed = same = out = 0
        samples = []
        for i in sel:
            row = self.rows[i]
            eff = self._out_tag(row)
            new = self._pos_edit(eff)
            if new is None:
                out += 1
                continue
            if new == eff:
                same += 1
                continue
            row["corrected"] = new
            self._derive_row(row)
            self._refresh_row(i)
            changed += 1
            if len(samples) < 3:
                samples.append("%s → %s" % (eff, new))
        self._resort()
        self._sync_entry()
        self._update_pos_preview()
        self._update_sample()
        self._update_hits()
        msg = ('[多行定位] 选中 %d 行，从第 %d 字符起删 %d 个、插入 "%s"：改 %d 行'
               % (len(sel), pos, n, text, changed))
        if same:
            msg += "，%d 行结果不变" % same
        if out:
            msg += "，%d 行位置超出已跳过" % out
        self.write(msg)
        if samples:
            self.write("   " + "；".join(samples))

    def clear_selected_fix(self):
        if self.busy or not self.rows:
            return
        sel = self._selected_rows()
        if not sel:
            self.write("[提示] 先框选要恢复的行")
            return
        n = 0
        for i in sel:
            row = self.rows[i]
            if not row.get("corrected"):
                continue
            row["corrected"] = ""
            row["eff_tag"] = None
            self._derive_row(row)
            self._refresh_row(i)
            n += 1
        self._resort()
        self._sync_entry()
        self._update_pos_preview()
        self._update_sample()
        self._update_hits()
        self.write("[清除所选修正] %d 行已恢复扫描值 / 批量结果" % n)

    def _select_all(self, _e=None):
        if not self.rows:
            return "break"
        ids = [self.row_iid[i] for i in range(len(self.rows))]
        self.tree.selection_set(ids)
        self.tree.focus(ids[0])
        self._on_select()
        return "break"

    # ---------- 同组批量套用（数字骨架相同） ----------
    def apply_shape(self):
        if self.busy:
            return
        if self.current is None or self.current >= len(self.rows):
            self.write("[提示] 先选中一行")
            return
        src = self.rows[self.current]
        segs = src["segments"]
        eff = self._out_tag(src)
        key = digit_skeleton(eff)
        if (not all(re.fullmatch(r"[A-Za-z0-9]+", s) for s in segs)
                or "".join(segs) != eff):
            self.write("[提示] 切段拼回与修正后的位号不一致，无法套用")
            return
        lens = [len(s) for s in segs]
        n = 0
        other_tags = []
        for i, row in enumerate(self.rows):
            if i == self.current:
                continue
            teff = self._out_tag(row)
            if digit_skeleton(teff) != key:
                other_tags.append(row["tag"])
                continue
            new_segs, pos = [], 0
            for ln in lens:
                new_segs.append(teff[pos:pos + ln])
                pos += ln
            if new_segs != row["segments"]:
                row["segments"] = new_segs
                self._refresh_row(i)
                n += 1
        msg = "套用到同组 %s：%d 条" % (key, n)
        if other_tags:
            msg += "，%d 条组不同未套用（需单独切段，如 %s）" % (
                len(other_tags), ", ".join(other_tags[:3]))
        self.write(msg)
        self._update_sample()

    # ---------- 文件选择 ----------
    def _expand(self, paths):
        out = []
        for p in paths:
            if os.path.isdir(p):
                out += sorted(glob.glob(os.path.join(p, "*.pic")))
            elif p.lower().endswith(".pic"):
                out.append(p)
        return sorted(dict.fromkeys(out))

    def on_drop(self, e):
        self.start_scan(self.root.tk.splitlist(e.data))

    def pick(self):
        files = filedialog.askopenfilenames(
            title="选择 .pic（可按住 Ctrl 多选）", filetypes=[("SDFF 画面", "*.pic")])
        if files:
            self.start_scan(list(files))

    def show_help(self):
        win = tk.Toplevel(self.root)
        win.title("使用说明")
        win.configure(bg=PAPER)
        win.transient(self.root)
        win.resizable(False, False)
        tk.Label(win, text="位号规范化工具 v%s" % VERSION, bg=PAPER, fg=INK,
                 font=("Microsoft YaHei UI", 12, "bold")).pack(
            anchor="w", padx=18, pady=(14, 6))
        body = tk.Text(win, width=64, height=36, wrap="word", bg="#fbfbfb",
                       fg=INK, bd=0, padx=12, pady=10,
                       font=("Microsoft YaHei UI", 9))
        body.insert("1.0", HELP_TEXT)
        body.configure(state="disabled")
        body.pack(padx=14, fill="both")
        ttk.Button(win, text="关闭", command=win.destroy).pack(pady=10)
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width()
                                       - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height()
                                       - win.winfo_height()) // 2
        win.geometry("+%d+%d" % (max(x, 0), max(y, 0)))
        win.grab_set()

    def open_out(self):
        os.makedirs(OUTDIR, exist_ok=True)
        os.startfile(OUTDIR)

    def clear(self):
        if self.busy:
            return
        self._cancel_name_edit()
        self.files = []
        self.rows = []
        self.current = None
        self.tree.delete(*self.tree.get_children())
        self.row_iid = {}
        self.iid_row = {}
        self._view_order = []
        self._loading = True
        self.seg_var.set("")
        self._loading = False
        self._rebuild_letter_editor()
        self._sync_group_entry()
        self.btn_apply.configure(state="disabled")
        self.shape_filter.set("全部")
        self.shape_info_var.set("")
        self._reset_rules()
        self._show_hint("点「扫描 .pic」或把 .pic 拖进来")
        self._update_sample()
        self._update_hits()
        self._update_pos_preview()

    def write(self, s):
        self.log.configure(state="normal")
        self.log.insert("end", s + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _poll(self):
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self.write(payload)
                elif kind == "scan_done":
                    self._on_scan_done(payload)
                elif kind == "done":
                    self.busy = False
                    self.btn_scan.configure(state="normal")
                    if self.rows:
                        self.btn_apply.configure(state="normal")
        except queue.Empty:
            pass
        self.root.after(120, self._poll)

    # ---------- 扫描 ----------
    def start_scan(self, paths):
        if self.busy:
            self.write("[提示] 正在处理，请稍候…")
            return
        files = self._expand(paths)
        if not files:
            self.write("[提示] 没有找到 .pic 文件")
            return
        self._cancel_name_edit()
        self.busy = True
        self.btn_scan.configure(state="disabled")
        self.btn_apply.configure(state="disabled")
        self.tree.delete(*self.tree.get_children())
        self.rows = []
        self.current = None
        self.row_iid = {}
        self.iid_row = {}
        self._view_order = []
        self._loading = True
        self.seg_var.set("")
        self._loading = False
        self._rebuild_letter_editor()
        self._sync_group_entry()
        self._reset_rules()
        self._show_hint("正在扫描，请稍候…")
        self.write("=" * 60)
        self.write("扫描 %d 个文件（只读，不修改）" % len(files))
        names = {}
        for f in files:
            names.setdefault(os.path.basename(f), []).append(f)
        dup = [n for n, v in names.items() if len(v) > 1]
        if dup:
            self.write("[警告] 以下文件名重复，输出会互相覆盖：" + ", ".join(dup))
        threading.Thread(target=self._scan_work, args=(files,), daemon=True).start()

    def _scan_work(self, files):
        try:
            agg = {}
            skipped = {"unfilled": 0, "numeric": 0}
            skipped_tags = []
            unknown = 0
            failed = 0
            for p in files:
                try:
                    sc = scan_pic(p)
                except Exception:
                    failed += 1
                    self.queue.put(("log", "   [失败] %s: %s" % (
                        os.path.basename(p),
                        traceback.format_exc().splitlines()[-1])))
                    continue
                unknown += sc["unknown"]
                for it in sc["panels"]:
                    if it["state"] != "ok":
                        skipped[it["state"]] += 1
                        if it["tag"] not in skipped_tags:
                            skipped_tags.append(it["tag"])
                        continue
                    rec = agg.get(it["tag"])
                    if rec is None:
                        rec = agg[it["tag"]] = {
                            "tag": it["tag"], "count": 0, "files": set(),
                            "has_data": False}
                    rec["count"] += 1
                    rec["files"].add(os.path.basename(p))
                    rec["has_data"] = rec["has_data"] or it["has_data"]
            rows = []
            nosplit = []
            for tag in sorted(agg):
                segs = suggest_segments(tag)
                if not segs:
                    nosplit.append(tag)
                    continue
                rec = agg[tag]
                rows.append({"tag": tag, "segments": list(segs),
                             "base_segments": list(segs), "corrected": "",
                             "eff_tag": canonical_tag(tag),
                             "count": rec["count"], "files": len(rec["files"]),
                             "has_data": rec["has_data"]})
            self.queue.put(("scan_done",
                            (files, rows, skipped, skipped_tags, unknown,
                             nosplit, failed)))
        except Exception:
            self.queue.put(("log", "[异常] " + traceback.format_exc().splitlines()[-1]))
            self.queue.put(("done", None))

    def _on_scan_done(self, payload):
        files, rows, skipped, skipped_tags, unknown, nosplit, failed = payload
        self.files = files
        self.rows = rows
        self.current = None
        self._rebuild_tree()
        if rows:
            iid = self.row_iid[0]
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self._on_select()
            self._hide_hint()
        else:
            self._show_hint("没有可处理的位号\n查看下方日志：未填占位符 / 模板未识别 / 读取失败")
        self._update_pos_preview()
        self.btn_apply.configure(state="normal" if rows else "disabled")
        self.write("唯一位号 %d 条；未填占位符 %d，纯数字 %d，模板未识别 %d，读取失败 %d"
                   % (len(rows), skipped["unfilled"], skipped["numeric"],
                      unknown, failed))
        if skipped_tags:
            self.write("[未填 / 纯数字，保持原样] " + ", ".join(skipped_tags[:8]))
        if nosplit:
            self.write("[无法切段] " + ", ".join(nosplit[:8]))
        self.busy = False
        if rows and not self.find.get().strip() and not self.replace.get().strip():
            prefix = self._common_prefix([r["tag"] for r in rows])
            if prefix:
                self._loading = True
                self.find.set(prefix)
                self._loading = False
                self.write('[批量修正] 公共前缀 "%s"，需要替换时在“替换为”填写'
                           % prefix)
        self.btn_scan.configure(state="normal")
        self._refresh_shapes()
        self._on_batch()
        self._update_hits()
        self._update_sample()

    # ---------- 生成 ----------
    def apply(self):
        if self.busy or not self.rows or not self.files:
            return
        if not messagebox.askyesno(
                "确认生成",
                "将处理 %d 个文件、%d 条唯一位号（%s）。\n\n"
                "输出与表格预览完全一致。\n结果写入：\n%s\n修改记录：%s\n\n继续？"
                % (len(self.files), len(self.rows), self.hit_var.get(),
                   OUTDIR, RECORD_NAME)):
            return
        mapping = {r["tag"]: list(r["segments"]) for r in self.rows}
        settings = self._settings()
        meta = self._run_meta(settings)
        self.busy = True
        self.btn_scan.configure(state="disabled")
        self.btn_apply.configure(state="disabled")
        self.write("-" * 60)
        self.write("按表格预览生成：%d 条切段（%s）" % (len(mapping), self.hit_var.get()))
        threading.Thread(target=self._apply_work,
                         args=(self.files, mapping, settings, meta),
                         daemon=True).start()

    def _run_meta(self, settings):
        station, station_sep, display_sep, data_sep = settings

        def show(s):
            return ('"%s"' % s) if s else "空"

        n_batch = sum(
            1 for r in self.rows
            if not r.get("corrected")
            and (r.get("eff_tag") or canonical_tag(r["tag"])) != canonical_tag(r["tag"]))
        n_manual = sum(1 for r in self.rows if r.get("corrected"))
        rules = self._active_rules()
        if rules:
            batch = "；".join(
                '查找 "%s" → "%s"（%s）' % (
                    r["find"], r["replace"], self._scope_text(r["scope"]))
                for r in rules)
            if self.shape_filter.get() not in ("", "全部"):
                batch += "；仅组 " + self.shape_filter.get()
            batch += "，命中 %d 行" % n_batch
        else:
            batch = "无"
        return {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "format": "站号 %s ｜ 站号分隔符 %s ｜ 显示分隔符 %s ｜ 数据分隔符 %s"
                      % (station or "空", show(station_sep),
                         show(display_sep), show(data_sep)),
            "batch": batch,
            "manual": n_manual,
            "settings": settings,
            "rows": [(r["tag"], self._out_tag(r),
                      list(r["segments"])) for r in self.rows],
        }

    def _append_record(self, meta, files, outcomes, agg, changed, failed):
        lines = ["=" * 78,
                 "位号规范化工具 v%s    %s" % (VERSION, meta["time"]),
                 "源文件（%d 个）：" % len(files)]
        lines += ["  " + os.path.abspath(p) for p in files]
        lines.append("输出目录：" + OUTDIR)
        lines.append("规则：" + meta["format"])
        lines.append("批量修正：%s；手动修正 %d 行" % (meta["batch"], meta["manual"]))
        lines.append("逐行结果（%d 行）：" % len(meta["rows"]))
        for tag, eff, segs in meta["rows"]:
            disp, data = format_segments(segs, *meta["settings"])
            head = tag if eff == canonical_tag(tag) else "%s => %s" % (tag, eff)
            lines.append("  %s    切段 %s    NAME %s    VALUE %s"
                         % (head, "|".join(segs), disp, data))
        lines.append("文件结果：")
        for src, nm, ok, st, err in outcomes:
            if ok:
                lines.append(
                    "  %s -> %s    映射 %d · 显示 %d · 数据 %d · Tag+%d"
                    % (os.path.basename(src), nm, st["mapped"], st["disp"],
                       st["data"], st["tag_add"]))
                if st["_skip_list"]:
                    lines.append("      未纳入：" + "、".join(st["_skip_list"]))
            else:
                lines.append("  %s -> 失败：%s" % (os.path.basename(src), err))
        lines.append(
            "结果：%d 个文件（改动 %d）· 映射 %d · 显示 %d · 数据 %d · 失败 %d"
            % (len(files), changed, agg["mapped"], agg["disp"], agg["data"],
               failed))
        lines.append("")
        os.makedirs(OUTDIR, exist_ok=True)
        with open(RECORD_PATH, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def _apply_work(self, files, mapping, settings, meta):
        station, station_sep, display_sep, data_sep = settings
        outcomes = []
        try:
            os.makedirs(OUTDIR, exist_ok=True)
            from sdf_writer import PicFile
            agg = {"mapped": 0, "disp": 0, "data": 0,
                   "tag_add": 0, "ani_rm": 0, "skipped": 0}
            failed = 0
            changed = 0
            for p in files:
                nm = os.path.basename(p)
                try:
                    st = normalize_pic_mapped(
                        p, os.path.join(OUTDIR, nm), mapping, station,
                        station_sep=station_sep, display_sep=display_sep,
                        data_sep=data_sep)
                except Exception:
                    failed += 1
                    err = traceback.format_exc().splitlines()[-1]
                    outcomes.append((p, nm, False, None, err))
                    self.queue.put(("log", "   [失败] %s: %s" % (nm, err)))
                    continue
                PicFile(open(os.path.join(OUTDIR, nm), "rb").read())
                outcomes.append((p, nm, True, st, ""))
                for k in agg:
                    agg[k] += st.get(k, 0)
                if st["disp"] or st["data"]:
                    changed += 1
                self.queue.put(("log", "%s：映射 %d · 显示 %d · 数据 %d · Tag+%d · 移ani %d"
                                % (nm, st["mapped"], st["disp"], st["data"],
                                   st["tag_add"], st["ani_rm"])))
                if st["_skip_list"]:
                    self.queue.put(("log", "   [未纳入] " + ", ".join(st["_skip_list"][:6])))
            self.queue.put(("log", "-" * 60))
            self.queue.put(("log",
                            "合计：%d 个文件（改动 %d）· 映射 %d · 显示 %d · 数据 %d · "
                            "Tag+%d · 移ani %d · 失败 %d"
                            % (len(files), changed, agg["mapped"], agg["disp"],
                               agg["data"], agg["tag_add"], agg["ani_rm"], failed)))
            self.queue.put(("log", "输出目录：" + OUTDIR))
            try:
                self._append_record(meta, files, outcomes, agg, changed, failed)
                self.queue.put(("log", "修改记录：" + RECORD_PATH))
            except Exception:
                self.queue.put(("log", "[警告] 修改记录写入失败: %s"
                                % traceback.format_exc().splitlines()[-1]))
        except Exception:
            self.queue.put(("log", "[异常] " + traceback.format_exc().splitlines()[-1]))
        finally:
            self.queue.put(("done", None))


def _selftest():
    """无头自检：验证核心规则与映射模式（打包后验证用）。"""
    ok = True
    out = ["=== 位号规范化工具 自检 ==="]
    try:
        from sdf_writer import PicFile, find, get_str, get_int
        cand = [os.path.join(HERE, "fixture.pic")]
        if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
            cand.insert(0, os.path.join(sys._MEIPASS, "fixture.pic"))
        fixture = next(p for p in cand if os.path.exists(p))
        out.append("fixture: %s" % os.path.basename(fixture))
        from tempfile import NamedTemporaryFile
        with NamedTemporaryFile(suffix=".pic", delete=False) as f:
            dst = f.name
        try:
            st = normalize_pic(fixture, dst, "", prefix_sep="-", number_sep="-")
            with open(dst, "rb") as f:
                pf2 = PicFile(f.read())
            st_custom = normalize_pic(fixture, dst, "2116", prefix_sep="_", number_sep="")
        finally:
            os.remove(dst)
        good_custom = ("TI10218", "2116_TI10218") in [
            (display, data) for _, display, data in st_custom["_changes"]]
        out.append("定制分隔符: " + ("OK" if good_custom else "FAIL"))
        ok = ok and good_custom
        good = (st["disp"] == 7 and st["data"] == 6)
        out.append("规范化规则: %s (disp=%d data=%d)" % (
            "OK" if good else "FAIL", st["disp"], st["data"]))
        ok = ok and good
        good_chg = len(st["_changes"]) == 7
        out.append("前后对照: %s (%d 条)" % ("OK" if good_chg else "FAIL",
                                            len(st["_changes"])))
        ok = ok and good_chg
        lst2 = find(pf2.streams["Shape"], "lstShape")
        d = {}
        for it in lst2.value:
            for i in range(get_int(it.value, "nTagReplaceCount", 0)):
                d[get_str(it.value, "OldTag%d" % i)] = get_str(it.value, "NewTag%d" % i)
        checks_unique = [("PIC10101", "TIC-10705"), ("1110PIC10101", "TIC-10705"),
                         ("FIQ", "FIQ-10106"), ("MANUAL", "HE-101B"),
                         ("PID", "PIC-50101")]
        good2 = all(d.get(k) == w for k, w in checks_unique)
        names = set()
        for it in lst2.value:
            for i in range(get_int(it.value, "nTagReplaceCount", 0)):
                if get_str(it.value, "OldTag%d" % i) == "NAME":
                    names.add(get_str(it.value, "NewTag%d" % i))
        good2 = good2 and (names == {"PI-10201", "TI-10218", "TI-01307"})
        out.append("断言槽位: %s (NAME=%s)" % ("OK" if good2 else "FAIL", sorted(names)))
        ok = ok and good2
        t2 = find(pf2.streams["Tag"], "tag")
        tags = [r.value.rstrip(b"\x00").decode("gbk", "replace")
                for r in t2.value if r.tag == 0x02]
        good3 = all(w in tags for w in ("PI-10201.PV", "TIC-10705.PV",
                                        "FIQ-10106.PV", "PIC-50101.PV"))
        out.append("断言 Tag 流: %s" % ("OK" if good3 else "FAIL"))
        ok = ok and good3
    except Exception as e:
        import traceback
        out.append("FAIL: %s" % e)
        out.append(traceback.format_exc()[-300:])
        ok = False

    # ---- 扫描 / 人工切段 / 映射生成 ----
    try:
        from sdf_writer import PicFile, find, get_str, get_int, set_str
        from tempfile import NamedTemporaryFile
        cand = [os.path.join(HERE, "fixture.pic")]
        if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
            cand.insert(0, os.path.join(sys._MEIPASS, "fixture.pic"))
        fixture = next(p for p in cand if os.path.exists(p))

        seg_ok = suggest_segments("CCSTI155002BC") == ["CCSTI", "155002B", "C"]
        out.append("切段建议: " + ("OK" if seg_ok else "FAIL"))
        sep_ok = (suggest_segments("CCS-PI55206B-C") == ["CCS", "PI55206B", "C"]
                  and suggest_segments("CCST-155005BC") == ["CCST", "155005B", "C"])
        out.append("保留原文分隔: " + ("OK" if sep_ok else "FAIL"))

        with NamedTemporaryFile(suffix=".pic", delete=False) as f:
            src = f.name
        pf = PicFile(open(fixture, "rb").read())
        set_str(find(pf.streams["Shape"], "lstShape").value[0].value,
                "NewTag1", "CCSTI155002BC")
        open(src, "wb").write(pf.build())
        sc = scan_pic(src)
        scan_ok = any(p["tag"] == "CCSTI155002BC" for p in sc["panels"])
        out.append("扫描命中: " + ("OK" if scan_ok else "FAIL"))

        with NamedTemporaryFile(suffix=".pic", delete=False) as f:
            dst = f.name
        try:
            normalize_pic_mapped(
                src, dst, {"CCSTI155002BC": ["CCSTI", "155002B", "C"]}, "1102",
                station_sep="_", display_sep="-", data_sep="_")
            pf2 = PicFile(open(dst, "rb").read())
            first = find(pf2.streams["Shape"], "lstShape").value[0]
            d0 = {}
            for i in range(get_int(first.value, "nTagReplaceCount", 0)):
                d0[get_str(first.value, "OldTag%d" % i)] = get_str(
                    first.value, "NewTag%d" % i)
            map_ok = (d0.get("NAME") == "CCSTI-155002B-C"
                      and d0.get("VALUE") == "1102_CCSTI_155002B_C")
            out.append("人工映射: %s (NAME=%s VALUE=%s)" % (
                "OK" if map_ok else "FAIL", d0.get("NAME"), d0.get("VALUE")))
            t2 = find(pf2.streams["Tag"], "tag")
            tag_ok = any(
                r.value.rstrip(b"\x00").decode("gbk", "replace")
                == "1102_CCSTI_155002B_C.PV" for r in t2.value if r.tag == 0x02)
            out.append("映射 Tag 流: " + ("OK" if tag_ok else "FAIL"))
        finally:
            os.remove(dst)

        # 默认切段 + 默认分隔符应与旧规则输出一致
        sc_all = scan_pic(fixture)
        mapping = {p["tag"]: suggest_segments(p["tag"])
                   for p in sc_all["panels"] if p["state"] == "ok"}
        mapping = {k: v for k, v in mapping.items() if v}
        with NamedTemporaryFile(suffix=".pic", delete=False) as f:
            p_old = f.name
        with NamedTemporaryFile(suffix=".pic", delete=False) as f:
            p_new = f.name
        try:
            normalize_pic(fixture, p_old)
            normalize_pic_mapped(fixture, p_new, mapping)

            def slots(path):
                pf = PicFile(open(path, "rb").read())
                rows = []
                for it in find(pf.streams["Shape"], "lstShape").value:
                    n = get_int(it.value, "nTagReplaceCount", 0)
                    rows.append(tuple(
                        (get_str(it.value, "OldTag%d" % i),
                         get_str(it.value, "NewTag%d" % i)) for i in range(n)))
                return rows

            def tagnames(path):
                pf = PicFile(open(path, "rb").read())
                t = find(pf.streams["Tag"], "tag")
                return [r.value for r in t.value if r.tag == 0x02]

            reg_ok = slots(p_old) == slots(p_new) and tagnames(p_old) == tagnames(p_new)
            out.append("映射≡旧规则: " + ("OK" if reg_ok else "FAIL"))
        finally:
            os.remove(p_old)
            os.remove(p_new)
            os.remove(src)
        ok = ok and seg_ok and sep_ok and scan_ok and map_ok and tag_ok and reg_ok
    except Exception as e:
        import traceback
        out.append("映射自检 FAIL: %s" % e)
        out.append(traceback.format_exc()[-300:])
        ok = False

    # ---- 批量修正 / 切段跟随 / 预览即输出 ----
    try:
        from sdf_writer import PicFile, find, get_str, get_int, set_str
        from tempfile import NamedTemporaryFile
        cand = [os.path.join(HERE, "fixture.pic")]
        if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
            cand.insert(0, os.path.join(sys._MEIPASS, "fixture.pic"))
        fixture = next(p for p in cand if os.path.exists(p))

        corr_ok = (apply_correction("CSTI155002BC", "CS", "CCS")
                   == "CCSTI155002BC"
                   and apply_correction("CCSTI155002BC", "CS", "CCS")
                   == "CCSTI155002BC"
                   and apply_correction("CSTI155002BC", "T", "X", "any")
                   == "CSXI155002BC")
        out.append("批量修正: " + ("OK" if corr_ok else "FAIL"))

        shape_corr_ok = (
            tag_signature("CCST-155001BC") == "L4D6L2"
            and tag_signature("CCS-VI55001C-C") == "L5D5L2"
            and apply_correction("CCST-155001BC", "T155001", "TI55001", "any")
            == "CCSTI55001BC"
            and apply_correction("CCS-VI55001C-C", "T155001", "TI55001", "any")
            == "CCSVI55001CC")
        out.append("限定组修正: " + ("OK" if shape_corr_ok else "FAIL"))

        skel_ok = (digit_skeleton("CCST-155001BC") == "CCST######BC"
                   and digit_skeleton("CCSX-155001BC") == "CCSX######BC"
                   and digit_skeleton("CCST155001BC")
                   == digit_skeleton("CCST155022BC") != "CCSX######BC"
                   and digit_skeleton("TI10218") == "TI#####")
        out.append("数字骨架分组: " + ("OK" if skel_ok else "FAIL"))

        prefix_ok = (tag_prefix("CCS-VI55001C-C") == "CCSVI"
                     and tag_prefix("CCSPDI-55205-BC") == "CCSPDI"
                     and tag_prefix("CCST-155001BC") == "CCST"
                     and tag_prefix("1102CCST") == "")
        out.append("前缀排序: " + ("OK" if prefix_ok else "FAIL"))

        remap = remap_segments("CSTI155002BC", "CCSTI155002BC",
                               suggest_segments("CSTI155002BC"))
        remap_ok = remap == ["CCSTI", "155002B", "C"]
        out.append("切段跟随修正: %s (%s)" % (
            "OK" if remap_ok else "FAIL", remap))

        remap_eq = remap_segments("CCSPI55206BC", "CCSPI55206CC",
                                  ["CCS", "PI55206B", "C"]) == [
            "CCS", "PI55206C", "C"]
        out.append("等长替换切段: " + ("OK" if remap_eq else "FAIL"))

        with NamedTemporaryFile(suffix=".pic", delete=False) as f:
            src = f.name
        pf = PicFile(open(fixture, "rb").read())
        set_str(find(pf.streams["Shape"], "lstShape").value[0].value,
                "NewTag1", "CSTI155002BC")
        open(src, "wb").write(pf.build())
        scan_ok2 = any(p["tag"] == "CSTI155002BC"
                       for p in scan_pic(src)["panels"])

        segs = ["CCSTI", "155002B", "C"]
        disp, data = format_segments(segs, "1102", "_", "-", "_")
        with NamedTemporaryFile(suffix=".pic", delete=False) as f:
            dst = f.name
        try:
            normalize_pic_mapped(
                src, dst, {"CSTI155002BC": segs}, "1102",
                station_sep="_", display_sep="-", data_sep="_")
            pf2 = PicFile(open(dst, "rb").read())
            first = find(pf2.streams["Shape"], "lstShape").value[0]
            d0 = {}
            for i in range(get_int(first.value, "nTagReplaceCount", 0)):
                d0[get_str(first.value, "OldTag%d" % i)] = get_str(
                    first.value, "NewTag%d" % i)
            t2 = find(pf2.streams["Tag"], "tag")
            tag_ok2 = any(
                r.value.rstrip(b"\x00").decode("gbk", "replace")
                == data + ".PV" for r in t2.value if r.tag == 0x02)
            wy_ok = (d0.get("NAME") == disp and d0.get("VALUE") == data
                     and tag_ok2 and disp == "CCSTI-155002B-C"
                     and data == "1102_CCSTI_155002B_C")
            out.append("预览即输出: %s (NAME=%s VALUE=%s)" % (
                "OK" if wy_ok else "FAIL", d0.get("NAME"), d0.get("VALUE")))
        finally:
            os.remove(dst)
            os.remove(src)
        ok = ok and corr_ok and remap_ok and remap_eq and scan_ok2 and wy_ok and prefix_ok
    except Exception as e:
        import traceback
        out.append("批量修正自检 FAIL: %s" % e)
        out.append(traceback.format_exc()[-300:])
        ok = False

    out.append("结果: " + ("PASS" if ok else "FAIL"))
    print("\n".join(out))
    return 0 if ok else 1


def main():
    if "--selftest" in sys.argv[1:]:
        sys.exit(_selftest())
    try:
        if HAS_DND:
            root = TkinterDnD.Tk()
        else:
            root = tk.Tk()
        App(root)
        if "--smoke" in sys.argv[1:]:
            root.after(600, root.destroy)
        root.mainloop()
    except Exception:
        import traceback
        try:
            with open(os.path.join(HERE, "运行日志.txt"), "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()
