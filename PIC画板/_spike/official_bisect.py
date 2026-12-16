# -*- coding: utf-8 -*-
"""二分定位：找出哪个图元类型会让原厂解析器拒绝。

背景：原厂 exe 能读 rt.pic（290 图元）和 v2.pic，但读不了 httpcheck.pic。
httpcheck 比它们多的是：Table / RefTemplate / Group 嵌套 / 多图层。
逐个类型单独测试，定位罪魁。

注意：需要 full-access 权限（exe 在沙箱内无法启动）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.abspath(os.path.join(HERE, ".."))
ROOT = os.path.abspath(os.path.join(TOOL, "..", ".."))
EXE_DIR = os.path.join(ROOT, "02_工具", "待评估", "SDFF2XML工具new")
EXE = os.path.join(EXE_DIR, "SDFF2XMLD.exe")

sys.path.insert(0, TOOL)
sys.path.insert(0, os.path.join(TOOL, "core"))
sys.path.insert(0, os.path.join(ROOT, "02_工具", "待评估", "Web画布_编辑功能块"))
sys.path.append(os.path.join(ROOT, "02_工具", "待评估", "SDFF2XML工具"))

import web.backend.main as M       # noqa: E402


def official_ok(pic_bytes_or_path) -> tuple:
    """把内容交给原厂 exe 转 XML。返回 (成功, 转出大小或错误)。"""
    src = os.path.join(HERE, ".probe_in.pic")
    dst = os.path.join(HERE, ".probe_out.xml")
    if isinstance(pic_bytes_or_path, bytes):
        with open(src, "wb") as fh:
            fh.write(pic_bytes_or_path)
    else:
        shutil.copyfile(pic_bytes_or_path, src)
    if os.path.exists(dst):
        os.remove(dst)
    try:
        subprocess.run([EXE, src, dst], cwd=EXE_DIR,
                       stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=40)
    except subprocess.TimeoutExpired:
        return False, "超时"
    for _ in range(40):
        if os.path.exists(dst) and os.path.getsize(dst) > 0:
            sz = os.path.getsize(dst)
            os.remove(dst)
            os.remove(src)
            return True, sz
        time.sleep(0.1)
    os.remove(src)
    return False, "无产出"


def build(shapes):
    doc = {"version": 1, "name": "probe",
           "page": {"width": 1600, "height": 900, "title": "probe"},
           "shapes": shapes}
    return M._build_pic(doc)


CASES = {
    "空画面": [],
    "仅 Rect": [{"kind": "Rect", "geom": {"x1": 80, "y1": 80, "x2": 300, "y2": 200},
                 "style": {"fill": "#d0e8ff", "edge": "#004080"}}],
    "仅 Text": [{"kind": "Text", "geom": {"x": 80, "y": 80}, "text": "测试",
                 "size": 20, "style": {"fore": "#000000"}}],
    "仅 Table": [{"kind": "Table", "geom": {"x1": 80, "y1": 80, "x2": 400, "y2": 260},
                  "rows": 3, "cols": 3, "style": {"edge": "#000000"}}],
    "仅 Group": [{"kind": "Group", "geom": {"x1": 80, "y1": 80, "x2": 400, "y2": 260},
                  "children": [
                      {"kind": "Rect", "geom": {"x1": 80, "y1": 80, "x2": 200, "y2": 180},
                       "style": {"fill": "#d0e8ff", "edge": "#004080"}}]}],
    "仅 Group 嵌套": [{"kind": "Group",
                       "geom": {"x1": 80, "y1": 80, "x2": 500, "y2": 300},
                       "children": [
                           {"kind": "Rect",
                            "geom": {"x1": 80, "y1": 80, "x2": 200, "y2": 180}},
                           {"kind": "Group",
                            "geom": {"x1": 240, "y1": 80, "x2": 500, "y2": 300},
                            "children": [
                                {"kind": "Ellipse",
                                 "geom": {"x1": 240, "y1": 80, "x2": 380, "y2": 200}}]}]}],
    "仅 RefTemplate": [{"kind": "RefTemplate", "geom": {"x": 100, "y": 100},
                        "template": "位号面板\\模拟量1小数位.template",
                        "bind": {"AI3_1": "PI3050A"}}],
    "仅 DataLink": [{"kind": "DataLink",
                     "geom": {"x1": 80, "y1": 80, "x2": 300, "y2": 116},
                     "tag": "PI1101.PV", "text": "PI1101"}],
    "仅 Pipe": [{"kind": "Pipe", "points": [[80, 80], [300, 80], [300, 240]],
                 "style": {"back": "#b0b0b0", "width": 12}}],
    "仅 Bar": [{"kind": "Bar", "geom": {"x1": 80, "y1": 80, "x2": 120, "y2": 300},
                "tag": "LI1201.PV", "style": {"fill": "#00c000", "edge": "#004000"}}],
    "仅 AlmIcon": [{"kind": "AlmIcon", "geom": {"x1": 80, "y1": 80, "x2": 128, "y2": 116},
                    "tag": "TI1301.HH"}],
    "仅 Panel": [{"kind": "Panel", "geom": {"x1": 80, "y1": 80, "x2": 400, "y2": 260},
                  "caption": "面板"}],
    "多图层": [
        {"kind": "Rect", "geom": {"x1": 80, "y1": 80, "x2": 300, "y2": 200},
         "layer": 0},
        {"kind": "Ellipse", "geom": {"x1": 340, "y1": 80, "x2": 500, "y2": 200},
         "layer": 1},
        {"kind": "Text", "geom": {"x": 80, "y": 240}, "text": "层2", "layer": 2}],
}


def main():
    if not os.path.exists(EXE):
        print("找不到原厂 exe")
        return 2
    print("原厂 exe 二分定位（每类图元单独成页）")
    print("=" * 66)
    print("%-18s %8s  %s" % ("用例", "pic大小", "原厂结果"))
    print("-" * 66)

    bad = []
    for name, shapes in CASES.items():
        try:
            data = build(shapes)
        except Exception as e:
            print("%-18s %8s  BUILD-FAIL %s" % (name, "-", e))
            bad.append(name)
            continue
        ok, info = official_ok(data)
        print("%-18s %8d  %s" % (name, len(data),
                                 "OK (%d B xml)" % info if ok else "FAIL " + str(info)))
        if not ok:
            bad.append(name)

    print("-" * 66)
    if bad:
        print("原厂拒绝的类型: %s" % ", ".join(bad))
    else:
        print("全部类型原厂均可读")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
