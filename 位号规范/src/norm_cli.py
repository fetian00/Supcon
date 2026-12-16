# -*- coding: utf-8 -*-
"""位号规范化工具 —— 独立命令行。"""
import argparse
import os
import sys

import tag_norm


def main(argv):
    sep_options = {"hyphen": "-", "underscore": "_", "none": ""}
    sep_defaults = {value: key for key, value in sep_options.items()}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", metavar="源文件或目录")
    parser.add_argument("dst", metavar="输出目录", nargs="?", default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "输出"))
    parser.add_argument("prefix", metavar="站号前缀", nargs="?", default=tag_norm.PREFIX)
    parser.add_argument("--prefix-sep", choices=sep_options,
                        default=sep_defaults[tag_norm.PREFIX_SEP], help="站号和功能号之间的分隔符")
    parser.add_argument("--number-sep", choices=sep_options,
                        default=sep_defaults[tag_norm.NUMBER_SEP], help="功能号和数字之间的分隔符")
    args = parser.parse_args(argv or ["--help"])
    src, dst = args.src, args.dst
    settings = dict(prefix=args.prefix.strip(), prefix_sep=sep_options[args.prefix_sep],
                    number_sep=sep_options[args.number_sep])

    if os.path.isdir(src):
        rows = tag_norm.normalize_dir(src, dst, **settings)
        print("%-16s %6s %6s %6s %7s  %s" % (
            "文件", "显示", "数据", "Tag+", "移ani", "跳过"))
        print("-" * 64)
        td = td2 = tt = ta = 0
        for nm, st in rows:
            print("%-16s %6d %6d %6d %7d  %s" % (
                nm, st["disp"], st["data"], st["tag_add"], st["ani_rm"],
                st["_skip_list"][:3] or ""))
            td += st["disp"]; td2 += st["data"]; tt += st["tag_add"]; ta += st["ani_rm"]
        print("-" * 64)
        print("%-16s %6d %6d %6d %7d" % ("合计", td, td2, tt, ta))
    else:
        out = os.path.join(dst, os.path.basename(src))
        st = tag_norm.normalize_pic(src, out, **settings)
        print("显示 %d · 数据 %d · Tag+%d · 移ani %d · 跳过 %s"
              % (st["disp"], st["data"], st["tag_add"], st["ani_rm"],
                 st["_skip_list"] or "无"))
        print("输出:", out)

    # 自检
    from sdf_writer import PicFile
    ok = 0
    files = ([os.path.join(dst, os.path.basename(src))]
             if os.path.isfile(src)
             else [os.path.join(dst, nm) for nm, _ in
                   [(r[0], None) for r in rows]] if os.path.isdir(src) else [])
    for f in files:
        try:
            PicFile(open(f, "rb").read())
            ok += 1
        except Exception as e:
            print("[回读失败] %s: %s" % (f, e))
    if files:
        print("回读校验: %d/%d OK" % (ok, len(files)))
    print("输出目录:", dst)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
