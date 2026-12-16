# -*- coding: utf-8 -*-
"""查真实 .pic 的 head_pad / trailing / zlib 头是否有规律。

这三个差异是生成文件与真实文件仅剩的结构不同点：
  head_pad  目录结束到第一个流之间的填充
  trailing  最后一个流之后的未引用数据
  zlib 头    0x78da(最高压缩) vs 0x789c(默认)

如果 head_pad 恒为「对齐到 4096」，那就是 VF 的隐含要求，必须照做；
如果只是来源工程的偶然现象，则不必复刻。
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


def probe(path):
    d = open(path, "rb").read()
    count = struct.unpack_from("<I", d, 8)[0]
    dir_end = HEADER + count * DIRENT
    offs, storeds, flags, zheads = [], [], [], []
    for i in range(count):
        b = HEADER + i * DIRENT
        off = struct.unpack_from("<Q", d, b + 0x50)[0]
        flag = struct.unpack_from("<Q", d, b + 0x58)[0]
        stored = struct.unpack_from("<I", d, off)[0]
        offs.append(off)
        storeds.append(stored)
        flags.append(flag)
        if flag & 1:
            zheads.append(d[off + 4: off + 6].hex())
    first = min(offs) if offs else len(d)
    last_end = max(o + 4 + s for o, s in zip(offs, storeds)) if offs else dir_end
    pad = d[dir_end:first]
    return {
        "count": count,
        "dir_end": dir_end,
        "first": first,
        "head_pad": len(pad),
        "head_pad_zero": all(b == 0 for b in pad),
        "trailing": len(d) - last_end,
        "zheads": zheads,
        "flags": flags,
        "size": len(d),
    }


def main():
    files = sorted(glob.glob(os.path.join(CORPUS, "*.pic")))
    if not files:
        print("无语料")
        return 2

    pads, aligns, trails, zc, zeros = [], collections.Counter(), [], collections.Counter(), []
    print("%-22s %6s %8s %6s %10s %8s %s"
          % ("文件", "流数", "目录结束", "填充", "首流偏移", "尾部", "zlib"))
    print("-" * 86)
    for f in files:
        p = probe(f)
        pads.append(p["head_pad"])
        trails.append(p["trailing"])
        zeros.append(p["head_pad_zero"])
        for z in p["zheads"]:
            zc[z] += 1
        # 首流偏移是否 4096 对齐
        aligns[p["first"] % 4096 == 0] += 1
        print("%-22s %6d %8d %6d %10d %8d %s"
              % (os.path.basename(f)[:22], p["count"], p["dir_end"],
                 p["head_pad"], p["first"], p["trailing"],
                 ",".join(sorted(set(p["zheads"])))))

    print("\n" + "=" * 72)
    print("规律")
    print("=" * 72)
    print("  head_pad 取值分布 : %s" % dict(collections.Counter(pads)))
    print("  head_pad 全为零   : %s" % all(zeros))
    print("  首流偏移 4096 对齐: %s" % dict(aligns))
    print("  trailing 取值分布 : %s" % dict(collections.Counter(trails)))
    print("  zlib 头分布       : %s" % dict(zc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
