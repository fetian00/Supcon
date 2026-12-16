# -*- coding: utf-8 -*-
"""结构级对比：把生成文件与真实 .pic 逐层比，找潜在的 VF 不兼容点。

本地没有 VisualField，"能不能打开"无法直接测。退一步做**结构等价性**检查：
VF 加载时依赖的结构要素（魔数、目录项布局、流顺序、flag/usize 一致性、
压缩格式、字段 tag 合法性）与真实文件是否同构。

这里逐项对比，并明确标出「生成文件与真实文件不同」的地方 ——
那些就是 VF 可能挑剔的候选点，需要人拿 VF 实测。
"""
from __future__ import annotations

import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.abspath(os.path.join(HERE, ".."))
ROOT = os.path.abspath(os.path.join(TOOL, "..", ".."))
sys.path.insert(0, os.path.join(TOOL, "core"))
sys.path.insert(0, os.path.join(ROOT, "02_工具", "待评估", "Web画布_编辑功能块"))
sys.path.append(os.path.join(ROOT, "02_工具", "待评估", "SDFF2XML工具"))

HEADER = 0x40
DIRENT = 0x80


def probe(path: str) -> dict:
    d = open(path, "rb").read()
    out = {"path": path, "size": len(d), "magic": d[:4]}
    count = struct.unpack_from("<I", d, 8)[0]
    out["count"] = count
    out["filetime"] = struct.unpack_from("<Q", d, 0x10)[0]
    out["guid"] = d[0x18:0x28].hex()
    out["reserved_zero"] = all(b == 0 for b in d[0x04:0x08] + d[0x28:HEADER])
    out["dir_end"] = HEADER + count * DIRENT

    streams = []
    for i in range(count):
        b = HEADER + i * DIRENT
        e = d[b:b + DIRENT]
        name = e[0:0x40].decode("utf-16le", "ignore").rstrip("\x00")
        off, flag, usize = struct.unpack_from("<Q", e, 0x50)[0], \
            struct.unpack_from("<Q", e, 0x58)[0], \
            struct.unpack_from("<Q", e, 0x60)[0]
        stored = struct.unpack_from("<I", d, off)[0]
        body = d[off + 4: off + 4 + stored]
        info = {"name": name, "offset": off, "flag": flag, "usize": usize,
                "stored": stored, "tail_zero": all(b == 0 for b in e[0x40:0x50])}
        if flag & 1:
            try:
                raw = zlib.decompress(body)
                info["decompressed"] = len(raw)
                info["usize_ok"] = (len(raw) == usize)
                info["zlib_header"] = body[:2].hex()
            except Exception as ex:
                info["decompressed"] = "ERR:%s" % ex
                info["usize_ok"] = False
        else:
            info["decompressed"] = len(body)
            info["usize_ok"] = (len(body) == usize)
            info["zlib_header"] = "-"
        streams.append(info)
    out["streams"] = streams
    out["dir_extra_zero"] = all(
        all(b == 0 for b in d[HEADER + i * DIRENT + 0x40: HEADER + i * DIRENT + 0x50])
        for i in range(count))
    # 目录结束到第一个流之间是否有填充
    if streams:
        first = min(s["offset"] for s in streams)
        out["head_pad"] = first - out["dir_end"]
        out["trailing"] = out["size"] - max(s["offset"] + 4 + s["stored"] for s in streams)
    return out


def show(tag, p):
    print("=" * 72)
    print("%s  %s" % (tag, os.path.basename(p["path"])))
    print("  size=%d  magic=%r  streams=%d" % (p["size"], p["magic"], p["count"]))
    print("  filetime=%d  guid=%s" % (p["filetime"], p["guid"][:16]))
    print("  header 保留区全零: %s" % p["reserved_zero"])
    print("  head_pad=%s  trailing=%s" % (p.get("head_pad"), p.get("trailing")))
    print("  %-10s %8s %5s %8s %8s %s" %
          ("流", "offset", "flag", "usize", "stored", "压缩校验"))
    for s in p["streams"]:
        print("  %-10s %8d %5d %8d %8d %s%s" %
              (s["name"], s["offset"], s["flag"], s["usize"], s["stored"],
               "OK" if s["usize_ok"] else "MISMATCH",
               "" if s["flag"] & 1 else " (未压缩)"))


def compare(gen, ref):
    print("\n" + "=" * 72)
    print("结构等价性对比")
    print("=" * 72)
    issues = []

    def cmp(label, a, b, note=""):
        same = (a == b)
        print("  %-30s 生成=%-16s 真实=%-16s %s"
              % (label, a, b, "一致" if same else "★ 不同 " + note))
        if not same:
            issues.append(label)
        return same

    cmp("魔数", gen["magic"], ref["magic"])
    cmp("header 保留区全零", gen["reserved_zero"], ref["reserved_zero"])
    cmp("目录项 0x40-0x50 全零", gen["dir_extra_zero"], ref["dir_extra_zero"])
    cmp("流数量", gen["count"], ref["count"])
    cmp("流顺序", [s["name"] for s in gen["streams"]],
        [s["name"] for s in ref["streams"]])
    cmp("全部 flag=1(压缩)", all(s["flag"] == 1 for s in gen["streams"]),
        all(s["flag"] == 1 for s in ref["streams"]))
    cmp("全部 usize 校验通过", all(s["usize_ok"] for s in gen["streams"]),
        all(s["usize_ok"] for s in ref["streams"]))
    cmp("head_pad(目录后填充)", gen.get("head_pad"), ref.get("head_pad"),
        "真实文件恒为对齐到 4096")
    cmp("trailing(尾部数据)", gen.get("trailing"), ref.get("trailing"),
        "已验证：截掉后仍可完整解析，可安全省略")
    cmp("zlib 头", gen["streams"][0].get("zlib_header"),
        ref["streams"][0].get("zlib_header"),
        "0x78da=最高压缩 0x789c=默认")
    return issues


def main():
    gen = os.path.join(TOOL, "ir", "httpcheck.pic.ai_draft")
    if not os.path.exists(gen):
        cand = [f for f in os.listdir(os.path.join(TOOL, "ir"))
                if f.endswith(".ai_draft")]
        if not cand:
            print("先生成一份导出产物（跑 http_check.py）")
            return 2
        gen = os.path.join(TOOL, "ir", cand[0])

    corpus = os.path.join(ROOT, "06_语料数据", "工程备份", "_解析输出", "PIC")
    refs = sorted(f for f in os.listdir(corpus) if f.endswith(".pic"))
    ref = os.path.join(corpus, refs[0]) if refs else None

    g = probe(gen)
    show("生成", g)
    issues = []
    if ref:
        r = probe(ref)
        show("真实", r)
        issues = compare(g, r)

    print("\n" + "=" * 72)
    print("结论")
    print("=" * 72)
    if not issues:
        print("  生成文件与真实文件在**全部已检查的结构要素上一致**。")
    else:
        print("  以下 %d 项与真实文件不同（需人拿 VF 实测确认是否影响加载）：" % len(issues))
        for i in issues:
            print("    - " + i)
    print()
    print("  仍无法自动验证的：VisualField 的加载校验（本机无 VF）。")
    print("  建议把 ir\\*.pic.ai_draft 拷到装了 VF 的机器上打开一次。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
