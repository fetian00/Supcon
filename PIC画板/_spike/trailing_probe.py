# -*- coding: utf-8 -*-
"""查 trailing（尾部未引用数据）是什么，能否/需要复刻。

实测每个真实 .pic 尾部都有一大段不在目录里的数据（42B ~ 52KB）。
两种可能：
  A. 是别的流的延续（目录 stored_len 算错，读到的是残片）
  B. 是真正的附加数据（缩略图、预览缓存、历史版本等）

判断方法：看尾部数据能否被解析成有意义的第二个 SDFF 容器 / zlib 流 /
BMP / 已知结构；以及尾部大小是否与文件大小成固定比例。
"""
from __future__ import annotations

import collections
import glob
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
CORPUS = os.path.join(ROOT, "06_语料数据", "工程备份", "_解析输出", "PIC")
HEADER, DIRENT = 0x40, 0x80


def tail_of(path):
    d = open(path, "rb").read()
    count = struct.unpack_from("<I", d, 8)[0]
    ends = []
    for i in range(count):
        b = HEADER + i * DIRENT
        off = struct.unpack_from("<Q", d, b + 0x50)[0]
        stored = struct.unpack_from("<I", d, off)[0]
        ends.append(off + 4 + stored)
    last = max(ends)
    return d, d[last:], last


def classify(tail: bytes) -> str:
    if not tail:
        return "空"
    tags = []
    # SDFF 容器
    if tail[:4] == b"SDFF":
        tags.append("SDFF")
    # zlib 流
    for wbits in (15, -15, 31):
        try:
            out = zlib.decompressobj(wbits).decompress(tail)
            tags.append("zlib(%d)->%dB" % (wbits, len(out)))
            break
        except Exception:
            pass
    # BMP
    if tail[:2] == b"BM":
        tags.append("BMP")
    # PNG
    if tail[:8] == b"\x89PNG\r\n\x1a\n":
        tags.append("PNG")
    # 高熵判定（压缩/加密数据特征）
    import collections as _c
    hist = _c.Counter(tail[:4096])
    ent = -sum((v / len(tail[:4096])) *
               __import__("math").log2(v / len(tail[:4096]))
               for v in hist.values()) if len(tail[:4096]) > 1 else 0
    tags.append("熵=%.1f" % ent)
    return " ".join(tags)


def main():
    files = sorted(glob.glob(os.path.join(CORPUS, "*.pic")))
    print("%-22s %8s %8s %6s  %s"
          % ("文件", "文件大小", "尾部大小", "占比", "尾部特征"))
    print("-" * 92)
    sizes, ratios = [], []
    for f in files:
        d, tail, last = tail_of(f)
        if not tail:
            print("%-22s %8d %8d %6s  %s"
                  % (os.path.basename(f)[:22], len(d), 0, "-", "无尾部"))
            continue
        sizes.append(len(tail))
        ratios.append(len(tail) / len(d))
        print("%-22s %8d %8d %5.1f%%  %s"
              % (os.path.basename(f)[:22], len(d), len(tail),
                 100.0 * len(tail) / len(d), classify(tail)))

    print("\n" + "=" * 72)
    print("统计")
    print("=" * 72)
    print("  有尾部的文件      : %d / %d" % (len(sizes), len(files)))
    print("  尾部大小范围      : %d ~ %d B" % (min(sizes), max(sizes)))
    print("  尾部占文件比例    : %.1f%% ~ %.1f%%"
          % (100 * min(ratios), 100 * max(ratios)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
