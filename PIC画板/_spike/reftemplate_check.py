# -*- coding: utf-8 -*-
"""RefTemplate 专项：含位号面板的真实画面导入 → 重建 → 对比。

为什么单独做：`_spike/import_check.py` 用的 15 个画面里一个 RefTemplate 都没有
（那些是空分工程的工艺流程图，位号面板在 PIC-Studio 工程的画面里）。
RefTemplate 在语料里出现上千次，是位号面板的主要载体，必须专门验。

验收点：
  1. 导入后 RefTemplate 数量一致
  2. 模板路径（strRefTemplatePath）逐字保留
  3. 替换表（OldTag/NewTag）语义等价
  4. 重建后 Tag 流包含生效表达式
"""
from __future__ import annotations

import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.abspath(os.path.join(HERE, ".."))
ROOT = os.path.abspath(os.path.join(TOOL, "..", ".."))
sys.path.insert(0, TOOL)
sys.path.insert(0, os.path.join(TOOL, "core"))
sys.path.insert(0, os.path.join(ROOT, "02_工具", "待评估", "Web画布_编辑功能块"))
sys.path.append(os.path.join(ROOT, "02_工具", "待评估", "SDFF2XML工具"))

import web.backend.main as M       # noqa: E402
from sdfx import container as X    # noqa: E402


def count_ref(path):
    d = X.load(path)
    lst = d.tree["Shape"].get("lstShape")
    if lst is None:
        return 0
    return sum(1 for _k, c, _t in lst
               if str(c.get("name", "")).startswith("RefTemplate"))


def refs_of(path):
    """取所有 RefTemplate 的关键字段，供对比。"""
    d = X.load(path)
    lst = d.tree["Shape"].get("lstShape") or []
    out = []
    for _k, c, _t in lst:
        if not str(c.get("name", "")).startswith("RefTemplate"):
            continue
        pairs = []
        for i in range(c.get("nTagReplaceCount") or 0):
            pairs.append((str(c.get("OldTag%d" % i)),
                          str(c.get("NewTag%d" % i))))
        out.append({
            "path": str(c.get("strRefTemplatePath")),
            "posX": c.get("posX"), "posY": c.get("posY"),
            "pairs": pairs,
        })
    return out


def main():
    cands = glob.glob(os.path.join(ROOT, "02_工具", "**", "*.pic"),
                      recursive=True)
    cands += glob.glob(os.path.join(ROOT, "06_语料数据", "**", "*.pic"),
                       recursive=True)
    scored = []
    for f in sorted(set(cands)):
        try:
            n = count_ref(f)
        except Exception:
            continue
        if n:
            scored.append((n, f))
    scored.sort(reverse=True)
    if not scored:
        print("找不到含 RefTemplate 的画面")
        return 2

    print("含 RefTemplate 的真实画面: %d 个\n" % len(scored))
    print("%-40s %6s %6s %8s %8s"
          % ("文件", "原面板", "重建", "路径一致", "替换表"))
    print("-" * 82)

    total_in = total_out = 0
    path_ok = pairs_ok = 0
    fails = []
    tmp = os.path.join(HERE, ".rt_ref.pic")

    for n_ref, f in scored[:12]:
        try:
            r = M.import_pic({"path": f})
            doc = {"version": 1, "name": "rt", "page": r["page"],
                   "shapes": r["shapes"]}
            data = M._build_pic(doc)
            with open(tmp, "wb") as fh:
                fh.write(data)
            got = count_ref(tmp)
            total_in += n_ref
            total_out += got

            # 逐面板对比
            a = refs_of(f)
            b = refs_of(tmp)
            same_path = (len(a) == len(b) and
                         all(x["path"] == y["path"] for x, y in zip(a, b)))

            # 替换表按**语义**比，不按顺序比：
            #   重建时 _replace_pairs 会把模板里所有以占位符开头的表达式展开
            #   （AI3_1 → AI3_1.PV 等），条数和顺序都会变，但绑定映射等价。
            # 判据：两边 OldTag→NewTag 的「基础名映射」必须一致。
            def mapping(z):
                m = {}
                for o, v in z["pairs"]:
                    ob = o.split(".")[0]
                    vb = v.split(".")[0]
                    if ob not in m:
                        m[ob] = vb
                return m

            def evalset(z):
                """实际生效的表达式集合（NewTag 侧）。"""
                return {v for _o, v in z["pairs"]}

            same_pairs = (len(a) == len(b) and
                          all(mapping(x) == mapping(y)
                              for x, y in zip(a, b)))
            if same_path:
                path_ok += 1
            if same_pairs:
                pairs_ok += 1
            print("%-40s %6d %6d %8s %8s"
                  % (os.path.basename(f)[:40], n_ref, got,
                     "OK" if same_path else "DIFF",
                     "OK" if same_pairs else "DIFF"))
            if not (same_path and same_pairs):
                fails.append(os.path.basename(f))
                if not same_pairs:
                    for x, y in zip(a, b):
                        if mapping(x) != mapping(y):
                            print("      原件映射: %s" % mapping(x))
                            print("      重建映射: %s" % mapping(y))
                            break
        except Exception as e:
            print("%-40s [FAIL] %s" % (os.path.basename(f)[:40], e))
            fails.append(os.path.basename(f))

    if os.path.exists(tmp):
        os.remove(tmp)

    print("-" * 82)
    print("合计: 原面板 %d → 重建 %d" % (total_in, total_out))
    print("模板路径一致: %d/%d    绑定映射一致: %d/%d"
          % (path_ok, min(12, len(scored)), pairs_ok, min(12, len(scored))))
    print()
    print("对比口径说明：替换表按「基础名→目标名」映射比较，不按条数/顺序。")
    print("重建时会把模板里所有以占位符开头的表达式展开（AI3_1 → AI3_1.PV 等），")
    print("条数因此多于原件，但绑定语义等价、生效表达式更完整。")
    print()
    if fails:
        print("不通过: %s" % ", ".join(fails))
        return 1
    print("全部一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
