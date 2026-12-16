# -*- coding: utf-8 -*-
"""sdfx CLI：单文件 / 批量 / 目录递归，输出 XML、JSON、SVG。

用法：
  python -m sdfx                 # 显示帮助
  python -m sdfx info  <文件>              # 打印文件概要（不写文件）
  python -m sdfx xml   <输入> <输出.exe>     # SDFF → XML（复刻原 exe）
  python -m sdfx json  <输入> <输出.json>    # SDFF → JSON（带类型标注）
  python -m sdfx svg   <输入> <输出.svg>     # SDFF → SVG 预览
  python -m sdfx both  <输入> <输出目录>      # 同时产出 xml + json
  python -m sdfx batch <输入目录> <输出目录>  # 批量（默认 xml+json，可 --svg）

`<输入>` 既可以是单个文件，也可以是目录（自动递归）。
输出是目录时按「相对路径 + .xml/.json/.svg」保持层级。
"""
from __future__ import annotations

import argparse
import os
import sys
import traceback

from . import container as C
from . import json_writer as J
from . import ole2
from . import xml_writer as X

VERSION = "1.0.0"
SUFFIXES = (".pic", ".template", ".sdff")


def iter_inputs(path: str) -> list:
    """展开输入：文件 → [文件]；目录 → 递归所有已知后缀。"""
    if os.path.isfile(path):
        return [path]
    out = []
    for root, _dirs, files in os.walk(path):
        for f in sorted(files):
            if f.lower().endswith(SUFFIXES):
                out.append(os.path.join(root, f))
    return sorted(out)


def detect_format(path: str) -> str:
    """按魔数判定格式：'sdff' / 'ole2' / ''（未知）。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError:
        return ""
    if head[:4] == C.MAGIC:
        return "sdff"
    if head == ole2.OLE2_MAGIC:
        return "ole2"
    return ""


def load_any(path: str):
    """按魔数分派解析。返回 (fmt, doc)。OLE2 的 doc 是 OleDoc（接口不同）。"""
    fmt = detect_format(path)
    if fmt == "sdff":
        return "sdff", C.load(path)
    if fmt == "ole2":
        return "ole2", ole2.load_ole2(path)
    raise C.SdffError("无法识别的文件格式：%s（魔数既不是 SDFF 也不是 OLE2）" % path)


def write_xml_any(fmt: str, doc, path: str, source: str) -> None:
    """按格式写 XML。SDFF 复刻原 exe；OLE2 输出语义化 XML（原 exe 不支持）。"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if fmt == "sdff":
        with open(path, "wb") as fh:
            fh.write(X.XmlWriter().dump_bytes(doc, source))
    else:
        ole2.write_xml(doc, path, source)


def write_json_any(fmt: str, doc, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if fmt == "sdff":
        J.write(doc, path)
    else:
        ole2.write_json(doc, path)


def _out_name(src: str, outdir: str, exts: tuple, base: str | None = None) -> str:
    rel = os.path.relpath(src, base) if base else os.path.basename(src)
    stem = os.path.splitext(rel)[0]
    return os.path.join(outdir, stem + exts[0])


def write_xml(doc: C.Document, path: str, source: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(X.XmlWriter().dump_bytes(doc, source))


def write_json(doc: C.Document, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    J.write(doc, path)


def write_svg(doc: C.Document, path: str, source: str) -> None:
    from . import render_adapter as R
    svg = R.to_svg(doc, pic_path=source, debug_datalink=False)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(svg)


def info_text(doc: C.Document) -> str:
    lines = ["文件: %s" % doc.path, "大小: %d 字节" % (os.path.getsize(doc.path)
                                                     if doc.path and os.path.isfile(doc.path) else 0),
             "GUID: %s" % C.guid_text(doc.guid),
             "创建: %s" % C.created_text(doc),
             "流: %d 个" % len(doc.order)]
    for name in doc.order:
        st = doc.streams[name]
        node = doc.tree.get(name)
        nfields = len(node) if node is not None else 0
        lines.append("  - %-9s offset=%-7d flag=%-3d %-9s usize=%-7d stored=%-7d 字段=%d"
                     % (name, st.offset, st.flag,
                        "压缩" if st.compressed else "原始",
                        st.usize, st.stored_len, nfields))
    shapes = doc.tree.get("Shape")
    if shapes is not None:
        lst = shapes.get("lstShape")
        n = len(lst) if isinstance(lst, C.Container) else 0
        lines.append("图元数: %d" % n)
    return "\n".join(lines)


def info_text_ole2(doc, path: str) -> str:
    """OLE2 模板的概要（没有流/TLV，只有图元与位图）。"""
    import struct
    bmp = getattr(doc, "bitmap", b"") or b""
    bm_pos = bmp.find(b"BM") if bmp else -1
    lines = ["文件: %s" % path,
             "大小: %d 字节" % (os.path.getsize(path) if os.path.isfile(path) else 0),
             "格式: OLE2 复合文档（SDFF2XMLD.exe 不支持此格式）",
             "图元: %d 个" % len(getattr(doc, "shapes", []) or [])]
    if bm_pos >= 0 and len(bmp) - bm_pos >= 26:
        real = bmp[bm_pos:]
        lines.append("内嵌位图: %d 字节（前缀 %d 字节）  %d×%d  %d bpp"
                     % (len(real), bm_pos,
                        struct.unpack_from("<i", real, 18)[0],
                        abs(struct.unpack_from("<i", real, 22)[0]),
                        struct.unpack_from("<H", real, 28)[0] if len(real) >= 30 else 0))
    elif bmp:
        lines.append("内嵌数据: %d 字节（未找到 BMP 头）" % len(bmp))
    names = [str(s.get("name", "")) for s in (getattr(doc, "shapes", []) or [])][:12]
    if names:
        lines.append("图元名（前 12）: %s" % ", ".join(names))
    return "\n".join(lines)


# ------------------------------ 子命令 ------------------------------

def cmd_info(args) -> int:
    for src in iter_inputs(args.input):
        try:
            fmt, doc = load_any(src)
        except Exception as exc:
            print("失败 %s: %s" % (src, exc), file=sys.stderr)
            continue
        print(info_text(doc) if fmt == "sdff" else info_text_ole2(doc, src))
        print()
    return 0


def _convert(src: str, outpath: str, kinds: set, overwrite: bool,
             quiet: bool) -> bool:
    try:
        fmt, doc = load_any(src)
    except Exception as exc:
        print("解析失败 %s: %s" % (src, exc), file=sys.stderr)
        return False
    stem = os.path.splitext(outpath)[0]
    done = []
    try:
        if "xml" in kinds:
            p = stem + ".xml"
            if overwrite or not os.path.exists(p):
                write_xml_any(fmt, doc, p, src)
            done.append(p)
        if "json" in kinds:
            p = stem + ".json"
            if overwrite or not os.path.exists(p):
                write_json_any(fmt, doc, p)
            done.append(p)
        if "svg" in kinds:
            p = stem + ".svg"
            if overwrite or not os.path.exists(p):
                if fmt == "sdff":
                    write_svg(doc, p, src)
                # OLE2 渲染需要 OleDoc 适配，暂不产出（XML/JSON 已含全部图元）
            done.append(p)
    except Exception:
        print("写出失败 %s" % src, file=sys.stderr)
        traceback.print_exc()
        return False
    if not quiet:
        for p in done:
            print("  ->", p)
    return True


def cmd_convert(args, kinds: set) -> int:
    inputs = iter_inputs(args.input)
    if not inputs:
        print("没有找到输入文件: %s" % args.input, file=sys.stderr)
        return 2
    single = os.path.isfile(args.input)
    ok = fail = 0
    if single and args.output and not args.output.lower().endswith(
            tuple("." + k for k in kinds)):
        # 单文件 + 输出目录
        outdir = args.output
        base = os.path.dirname(args.input) or "."
        for src in inputs:
            rel = os.path.relpath(src, base)
            stem = os.path.splitext(rel)[0]
            if _convert(src, os.path.join(outdir, stem), kinds, args.overwrite, args.quiet):
                ok += 1
            else:
                fail += 1
    elif single and args.output and args.output.lower().endswith(
            tuple("." + k for k in kinds)):
        src = inputs[0]
        # 单目标：只出一种（kinds 里第一个，按命令行顺序 xml/json/svg）
        kind = next(k for k in ("xml", "json", "svg") if k in kinds)
        if _convert(src, args.output, {kind}, args.overwrite, args.quiet):
            ok += 1
        else:
            fail += 1
    else:
        outdir = args.output or "."
        base = args.input if os.path.isdir(args.input) else os.path.dirname(args.input)
        base = base or "."
        for src in inputs:
            rel = os.path.relpath(src, base)
            stem = os.path.splitext(rel)[0]
            if _convert(src, os.path.join(outdir, stem), kinds, args.overwrite, args.quiet):
                ok += 1
            else:
                fail += 1
            if not args.quiet:
                print("[%d/%d]" % (ok + fail, len(inputs)), os.path.basename(src))
    print("完成：成功 %d，失败 %d" % (ok, fail))
    return 0 if fail == 0 else 1


def _workdir_tempdir():
    """优先用 workspace 内的临时目录（Windows + 沙箱/受限 ACL 下系统 TEMP 可能不可写）。"""
    import tempfile
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    local = os.path.join(here, "_tmp", "selftest")
    try:
        os.makedirs(local, exist_ok=True)
        probe = os.path.join(local, ".write_probe")
        with open(probe, "w") as fh:
            fh.write("ok")
        os.remove(probe)
        return local
    except OSError:
        return tempfile.mkdtemp(prefix="sdfx-")


def cmd_selftest(args) -> int:
    """内置自检：用一个样本跑通解析 + XML/JSON/SVG 三种输出。

    不依赖原 exe；只用标准库 + 本包。输出写到 workspace 内的 _tmp/selftest。
    """
    import shutil
    sample = args.sample
    if not sample:
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cand = os.path.join(here, "_tmp", "cli_out", "AX186101.pic")
        if os.path.isfile(cand):
            sample = cand
        else:
            print("请提供一个样本文件: sdfx selftest <文件>", file=sys.stderr)
            return 2
    if not os.path.isfile(sample):
        print("样本不存在:", sample, file=sys.stderr)
        return 2
    doc = C.load(sample)
    td = _workdir_tempdir()
    shutil.rmtree(td, ignore_errors=True)
    os.makedirs(td, exist_ok=True)
    p = os.path.join(td, "out.xml")
    write_xml(doc, p, sample)
    size = os.path.getsize(p)
    text = open(p, "rb").read().decode("gbk", "replace")
    ok_xml = "<SDFF uuid=" in text and text.endswith("\r\n")
    j = os.path.join(td, "out.json")
    write_json(doc, j)
    ok_json = os.path.getsize(j) > 0
    ok_svg = True
    try:
        s = os.path.join(td, "out.svg")
        write_svg(doc, s, sample)
        ok_svg = open(s, encoding="utf-8").read().startswith("<svg")
    except Exception as exc:
        ok_svg = False
        print("SVG 失败:", exc)
    print("解析 : %d 个流 OK" % len(doc.order))
    print("XML  : %d 字节 %s" % (size, "OK" if ok_xml else "FAIL"))
    print("JSON : %d 字节 %s" % (os.path.getsize(j), "OK" if ok_json else "FAIL"))
    print("SVG  : %s" % ("OK" if ok_svg else "FAIL"))
    print("输出目录:", td)
    print()
    print(info_text(doc))
    return 0 if (ok_xml and ok_json and ok_svg) else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="sdfx",
        description="SDFF（DCS 流程图 .pic/.template）解析工具 —— 纯 Python 复刻 SDFF2XMLD.exe",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    ap.add_argument("-v", "--version", action="version", version="sdfx " + VERSION)
    sub = ap.add_subparsers(dest="cmd")

    def add(name, help_, has_out=True):
        p = sub.add_parser(name, help=help_)
        p.add_argument("input", help="输入文件或目录")
        if has_out:
            p.add_argument("output", nargs="?", default=None, help="输出文件或目录")
            p.add_argument("-f", "--overwrite", action="store_true", help="覆盖已存在文件")
            p.add_argument("-q", "--quiet", action="store_true", help="安静模式")
        return p

    add("info", "打印文件结构概要（不写文件）", has_out=False)
    add("xml", "导出 XML（复刻原 exe 输出）")
    add("json", "导出 JSON（带类型标注，UTF-8）")
    add("svg", "导出 SVG 预览图")
    add("both", "同时导出 XML + JSON")
    add("all", "同时导出 XML + JSON + SVG")
    add("batch", "批量转换目录（默认 XML + JSON）")

    st = sub.add_parser("selftest", help="内置自检（解析 + 输出，不需要原 exe）")
    st.add_argument("sample", nargs="?", default=None, help="样本文件（可选）")
    return ap


def main(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help()
        return 0
    if args.cmd == "info":
        return cmd_info(args)
    if args.cmd == "xml":
        return cmd_convert(args, {"xml"})
    if args.cmd == "json":
        return cmd_convert(args, {"json"})
    if args.cmd == "svg":
        return cmd_convert(args, {"svg"})
    if args.cmd == "both":
        return cmd_convert(args, {"xml", "json"})
    if args.cmd == "all":
        return cmd_convert(args, {"xml", "json", "svg"})
    if args.cmd == "batch":
        kinds = {"xml", "json"}
        if getattr(args, "svg", False):
            kinds.add("svg")
        return cmd_convert(args, kinds)
    if args.cmd == "selftest":
        return cmd_selftest(args)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
