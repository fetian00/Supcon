# -*- coding: utf-8 -*-
"""合成测试：构造带四类面板槽位的 .pic，验证 tag_norm 全部规则。"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "待评估", "组态画面生成器"))

from sdf_writer import PicFile, Rec, find, get_str, get_int, set_str, set_int  # noqa
from pic_ir import _json_to_rec  # noqa
from tag_norm import normalize_pic  # noqa

BANK = os.path.join(HERE, "..", "..", "待评估", "组态画面生成器", "bank.json")
bank = json.load(open(BANK, encoding="utf-8"))
scaffold = PicFile(__import__("base64").b64decode(bank["scaffold_b64"]))

# 清空 Shape 流的图元，放入 4 个测试面板
lst = find(scaffold.streams["Shape"], "lstShape")
lst.value = []

CASES = [
    # (模板路径, [(OldTag, NewTag)])
    ("模拟量/datalink_AI点显示.template",
     [("X", "X"), ("NAME", "PL10201"), ("VALUE", "VALUE")]),
    ("模拟量/datalink_AI点显示.template",
     [("X", "X"), ("NAME", "TI10218"), ("VALUE", "VALUE")]),
    ("模拟量/datalink_PID控制.template",
     [("A", "A"), ("M", "M"), ("PIC10101", "TIC_10705"),
      ("1110PIC10101", "1110PIC10101"), ("X", "X"), ("C", "C"), ("S", "S")]),
    ("模拟量/datalink_累积量.template",
     [("FIQ", "FIQ10106"), ("VALUE", "VALUE")]),
    ("模拟量/datalink_分步阀.template",
     [("MANUAL", "HE101B")]),
]

nid = 9000
for tpl, pairs in CASES:
    # 用 bank 里的原型派生（无原型则构造最小 RefTemplate）
    proto = bank["rt"].get(tpl)
    if proto:
        el = _json_to_rec(proto)
    else:
        el = Rec(0x03, "RefTemplate", [])
    set_str(el.value, "name", "RefTemplate%d" % nid)
    set_int(el.value, "id", nid)
    set_str(el.value, "strRefTemplatePath", tpl.replace("/", "\\"))
    # 清掉旧替换表再写入测试槽位
    for r in list(el.value):
        if r.name.startswith(("OldTag", "NewTag")) or r.name == "nTagReplaceCount":
            el.value.remove(r)
    el.value.append(Rec(0x10, "nTagReplaceCount", len(pairs)))
    for i, (o, v) in enumerate(pairs):
        el.value.append(Rec(0x02, "OldTag%d" % i, o.encode("gbk") + b"\x00"))
        el.value.append(Rec(0x02, "NewTag%d" % i, v.encode("gbk") + b"\x00"))
    set_int(el.value, "posX", 100 + nid)
    set_int(el.value, "posY", 100)
    lst.value.append(el)
    nid += 1

# Tag 流放占位符 + 一条已有绑定
t = find(scaffold.streams["Tag"], "tag")
t.value = [Rec(0x02, "0", "VALUE.PV".encode("gbk") + b"\x00"),
           Rec(0x02, "1", "1110PIC10101.PV".encode("gbk") + b"\x00")]

out_dir = os.path.join(HERE, "自测")
os.makedirs(out_dir, exist_ok=True)
src = os.path.join(out_dir, "_case.pic")
open(src, "wb").write(scaffold.build())
print("合成测试文件:", src, os.path.getsize(src), "B")

# ---- 执行规范化（指定站号前缀 1102，验证 1102-TI-10218 式数据槽）----
dst = os.path.join(out_dir, "_case_out.pic")
st = normalize_pic(src, dst, "1102")
print("统计:", {k: v for k, v in st.items() if not k.startswith("_")})
assert st["disp"] == 5, "显示名应改 5 处"
assert st["data"] == 4, "数据应改 4 处（分步阀无数据槽）"

# ---- 断言结果 ----
pf = PicFile(open(dst, "rb").read())
lst2 = find(pf.streams["Shape"], "lstShape")
got = []
for it in lst2.value:
    tpl = get_str(it.value, "strRefTemplatePath").replace("\\", "/")
    n = get_int(it.value, "nTagReplaceCount", 0)
    d = {get_str(it.value, "OldTag%d" % i): get_str(it.value, "NewTag%d" % i)
         for i in range(n)}
    got.append((tpl.split("/")[-1], d))

expect = [
    ("NAME", "PI-10201"), ("VALUE", "1102-PI-10201"),
    ("NAME", "TI-10218"), ("VALUE", "1102-TI-10218"),
    ("PIC10101", "TIC-10705"), ("1110PIC10101", "1102-TIC-10705"),
    ("FIQ", "FIQ-10106"), ("VALUE", "1102-FIQ-10106"),
    ("MANUAL", "HE-101B"),
]
for key, want in expect:
    hit = [d for _, d in got if key in d and d[key] == want]
    assert hit, "未找到 %s=%s" % (key, want)
    print("  OK  %-14s = %s" % (key, want))

# Tag 流断言
t2 = find(pf.streams["Tag"], "tag")
tags = [r.value.rstrip(b"\x00").decode("gbk", "replace") for r in t2.value if r.tag == 0x02]
for want in ("1102-PI-10201.PV", "1102-TI-10218.PV", "1102-TIC-10705.PV",
             "1102-FIQ-10106.PV", "1110PIC10101.PV"):
    assert want in tags, "Tag 缺 %s" % want
assert not any(x.startswith("VALUE") for x in tags), "Tag 残留 VALUE 占位符"
print("  OK  Tag 流:", tags)

# ---- 空前缀（规则区默认）：数据槽应与显示槽一致 ----
out0 = os.path.join(out_dir, "_case_out0.pic")
normalize_pic(src, out0)
pf0 = PicFile(open(out0, "rb").read())
vals = set()
for it in find(pf0.streams["Shape"], "lstShape").value:
    d = {get_str(it.value, "OldTag%d" % i): get_str(it.value, "NewTag%d" % i)
         for i in range(get_int(it.value, "nTagReplaceCount", 0))}
    if "VALUE" in d:
        vals.add(d["VALUE"])
assert "PI-10201" in vals, "空前缀: VALUE 数据槽应为 PI-10201，实得 %s" % sorted(vals)
print("  OK  空前缀: 数据槽=显示槽 (VALUE ∈ %s)" % sorted(vals))

# ---- 两个分隔符可独立设置，分隔符 2 同时作用于显示槽 ----
for prefix, sep1, sep2, display, data in [
    ("2116", "_", "-", "PI-10201", "2116_PI-10201"),
    ("2116", "-", "_", "PI_10201", "2116-PI_10201"),
    ("2116", "", "_", "PI_10201", "2116PI_10201"),
    ("2116", "_", "", "PI10201", "2116_PI10201"),
    ("2116", "", "", "PI10201", "2116PI10201"),
    ("", "_", "_", "PI_10201", "PI_10201"),
]:
    custom = os.path.join(out_dir, "_case_custom.pic")
    normalize_pic(src, custom, prefix, prefix_sep=sep1, number_sep=sep2)
    custom_pic = PicFile(open(custom, "rb").read())
    first = find(custom_pic.streams["Shape"], "lstShape").value[0]
    assert get_str(first.value, "NewTag1") == display, display
    assert get_str(first.value, "NewTag2") == data, data
    custom_tags = find(custom_pic.streams["Tag"], "tag")
    assert sum(r.value == (data + ".PV").encode("gbk") + b"\x00"
               for r in custom_tags.value if r.tag == 0x02) == 1, data
    print("  OK  定制格式: %s / %s" % (display, data))
print()
print("全部断言通过 PASS")
