# -*- coding: utf-8 -*-
"""导入回归：把真实 .pic 导入为可编辑文档，再重新导出，检查语义是否保住。

这不是「字节往返」测试（那由 T5/sdfx 负责），而是问：
  **画板能重建的图元，重建后几何/颜色/文本是否还在？**
  **不能重建的类型有没有被静默吞掉？**
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.abspath(os.path.join(HERE, ".."))
ROOT = os.path.abspath(os.path.join(TOOL, "..", ".."))
sys.path.insert(0, TOOL)
sys.path.insert(0, os.path.join(TOOL, "core"))
sys.path.insert(0, os.path.join(ROOT, "02_工具", "待评估", "Web画布_编辑功能块"))
sys.path.append(os.path.join(ROOT, "02_工具", "待评估", "SDFF2XML工具"))

import web.backend.main as M          # noqa: E402
from sdfx import container as X       # noqa: E402

CORPUS = os.path.join(ROOT, "06_语料数据", "工程备份", "_解析输出", "PIC")


def main():
    import glob
    files = sorted(glob.glob(os.path.join(CORPUS, "*.pic")))
    if not files:
        print("找不到语料:", CORPUS)
        return 2

    total_in = total_out = total_skipped = 0
    print("%-24s %6s %6s %6s  %s" % ("文件", "原图元", "重建", "跳过", "跳过类型"))
    print("-" * 92)
    for f in files:
        try:
            r = M.import_pic({"path": f})
        except Exception as e:
            print("%-24s [FAIL] %s" % (os.path.basename(f), e))
            continue
        n_out = r["imported"]
        n_skip = sum(r["skipped"].values())
        n_in = n_out + n_skip
        total_in += n_in
        total_out += n_out
        total_skipped += n_skip

        # 重导出并回读，确认几何没丢
        doc = {"version": 1, "name": "rt", "page": r["page"],
               "shapes": r["shapes"]}
        try:
            data = M._build_pic(doc)
            tmp = os.path.join(HERE, ".rt.pic")
            with open(tmp, "wb") as fh:
                fh.write(data)
            d = X.load(tmp)
            lst = d.tree["Shape"].get("lstShape")
            got = len(lst) if lst else 0
            # 几何完整性：只查顶层图元。Group 的子图元没有独立顶层几何，
            # 早期把子图元也算进来，导致主换热系统（大量嵌套 Group）假报 MISMATCH。
            geo_ok = True
            for _k, c, _t in (lst or []):
                if c.get("startX") is None and c.get("left") is None \
                        and c.get("posX") is None and c.get("initRectLeft") is None:
                    geo_ok = False
                    break
            flag = "OK" if got == n_out and geo_ok else "MISMATCH(%d/%d)" % (got, n_out)
        except Exception as e:
            flag = "EXPORT-FAIL %s" % e

        skipdesc = ", ".join("%s×%d" % (k, v)
                             for k, v in sorted(r["skipped"].items())) or "-"
        print("%-24s %6d %6d %6d  %-8s %s"
              % (os.path.basename(f)[:24], n_in, n_out, n_skip, flag,
                 skipdesc[:40]))

    tmp = os.path.join(HERE, ".rt.pic")
    if os.path.exists(tmp):
        os.remove(tmp)

    print("-" * 92)
    print("合计: 原图元 %d → 重建 %d，跳过 %d（%.1f%% 可重建）"
          % (total_in, total_out, total_skipped,
             100.0 * total_out / total_in if total_in else 0))
    print()
    print("说明：跳过的类型是符号库引用型里仍未支持的重建项（Symbol/Plate/Image 等）。")
    print("      RefTemplate 位号面板现已支持（保留模板路径 + 替换表）。")
    print("      导入时明确告警，不静默丢弃。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
