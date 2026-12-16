# -*- coding: utf-8 -*-
"""位号规范化（规则 v2）—— 处理 .pic 里的位号面板绑定。

规则：
    显示槽 → 功能号 + 分隔符2 + 数字（不带站号）
    数据槽 → [站号 + 分隔符1] + 显示槽（站号留空时省略分隔符1）
    Tag 流 → 保留已有绑定 + 每面板登记 数据槽.PV，去重

覆盖四类面板模板：
    datalink_AI点显示  NAME       + VALUE
    datalink_PID控制   PIC10101   + 1110PIC10101
    datalink_累积量    FIQ        + VALUE
    datalink_分步阀    MANUAL     + 数字前缀占位符

用法：
    from tag_norm import normalize_pic, normalize_dir
    normalize_pic(r"E:\\x\\2063.pic", r"E:\\out\\2063.pic")
    normalize_dir(r"E:\\1118", r"E:\\1118_out")     # 目录批量
"""
from __future__ import annotations

import difflib
import glob
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sdf_writer import PicFile, find, get_str, get_int, set_str, Rec  # noqa: E402

# ======== 规则配置区（改这里，CLI / GUI 默认值同步生效）========
PREFIX = ""       # 站号前缀：空 = 不加前缀
PREFIX_SEP = "-"  # 分隔符 1：站号和功能号之间
NUMBER_SEP = "-"  # 分隔符 2：功能号和数字之间
SEPARATORS = ("-", "_", "")
# ==============================================================
PANEL_KW = ("datalink", "面板", "数值")

# 功能代号表（最长优先匹配）
HEADS = ['TIAS', 'PIAS', 'PDIA', 'PDI', 'TIA', 'PIA', 'LIA', 'FIA', 'TDUS', 'PUS',
         'FIQ', 'FIC', 'PIC', 'TIC', 'LIC', 'HIC', 'FIS', 'ZIA', 'PIS', 'LIS',
         'LIAS', 'FICA', 'PICA', 'LICA', 'TICA', 'HE', 'UA', 'TF', 'VF', 'UF',
         'VL', 'V', 'L', 'T', 'P', 'F', 'Z', 'S', 'X', 'Y', 'G',
         'TI', 'PI', 'LI', 'FI', 'AI', 'ZI', 'VI', 'SI', 'XI', 'YI', 'GI']
HEADS.sort(key=len, reverse=True)
HEAD_RE = re.compile(r"^(%s)[- _]?(\d.*)$" % "|".join(HEADS))
# 数据型占位符：数字前缀 + 字母（1110PIC10101 / 1100FIC10101）
DATA_PH = re.compile(r"^\d{2,4}[A-Z]+\d")
# 泛化匹配黑名单：这些字母串不是功能代号
_BLACKLIST = {"PID", "NAME", "VALUE", "MANUAL", "MOTOR", "STARUN", "STASTOP",
              "STACLS", "STAOPN", "TRIP", "SWAM", "FAIL", "FLAG"}


def _walk(items):
    for it in items:
        yield it
        sub = find(it.value, "shapes")
        if sub is not None and isinstance(sub.value, list):
            yield from _walk(sub.value)


def _split_tag(v: str):
    """TIC_10705 / TIC-10705 / TIC10705 → (TIC, 10705)；识别不了 → None。

    三级匹配：
      1. 已知功能代号表（最长优先）
      2. OCR 修正：PL/TL/FL/AL/GL 的 L 实为 I（I_ 被识别成 L）
      3. 泛化：2~4 字母 + ≥3 位数字（黑名单兜底，覆盖 LICS/PDL/KIC/ZV 等变体）
    """
    s = v.strip()
    # 0) 缺功能字母（用户确认规则）：P/T/L/F 直接跟数字 → 补 I（TI-10218）
    #    必须在 HEAD_RE 之前：否则单字母 T/P/L/F 会先匹配成 T-xxx
    m = re.match(r"^([PTLF])(\d{3,}.*)$", s)
    if m:
        return m.group(1) + "I", m.group(2)
    m = HEAD_RE.match(s)
    if m:
        return m.group(1), m.group(2)
    m = re.match(r"^([PTFAG])L([- _]?)(\d.*)$", s)
    if m:
        return m.group(1) + "I", m.group(3)
    m = re.match(r"^([A-Z]{2,4})([- _]?)(\d{3,}.*)$", s)
    if m and m.group(1) not in _BLACKLIST:
        return m.group(1), m.group(3)
    return None


def format_tags(head: str, number: str, prefix: str, prefix_sep: str,
                number_sep: str) -> tuple[str, str]:
    """拼出显示槽和数据槽，供实际处理与界面预览共用。"""
    display = head + number_sep + number
    data = prefix + prefix_sep + display if prefix else display
    return display, data


# ======== 扫描 / 人工切段模式 ========
def _check_seps(*seps: str) -> None:
    for s in seps:
        if s not in SEPARATORS:
            raise ValueError("分隔符只能是 '-'、'_' 或空字符串")


def canonical_tag(v: str) -> str:
    """去掉位号里已有的分隔符，得到纯字母数字串。"""
    return re.sub(r"[-_\s]+", "", (v or "").strip())


def tag_runs(v: str) -> list[str]:
    """按字母/数字边界切开：CCSTI155002BC → CCSTI / 155002 / BC。"""
    return re.findall(r"[A-Za-z]+|[0-9]+", canonical_tag(v))


def tag_signature(v: str) -> str:
    """位号外形（字母段/数字段长度），如 CCSTI155002BC → L5D6L2。"""
    sig = []
    for r in tag_runs(v):
        sig.append(("L" if r[0].isalpha() else "D") + str(len(r)))
    return "".join(sig)


def digit_skeleton(v: str) -> str:
    """数字骨架：数字换成 #，CCST-155001BC → CCST######BC。"""
    return re.sub(r"[0-9]", "#", canonical_tag(v))


def tag_prefix(v: str) -> str:
    """开头的字母字段（忽略分隔符，遇到数字为止）：CCS-VI55001C-C → CCSVI。"""
    m = re.match(r"[A-Za-z]+", canonical_tag(v))
    return m.group(0).upper() if m else ""


_SEP_SPLIT = re.compile(r"[-_\s]+")


def separate_segments(v: str) -> list[str] | None:
    """原文里已有的分隔符视为人工切段：CCS-PI55206B-C → CCS/PI55206B/C。"""
    s = (v or "").strip()
    if not _SEP_SPLIT.search(s):
        return None
    parts = [p for p in _SEP_SPLIT.split(s) if p]
    if len(parts) < 2 or not all(re.fullmatch(r"[A-Za-z0-9]+", p) for p in parts):
        return None
    return parts


_TAIL = re.compile(r"[A-Za-z]{2,}$")


def _has_digit(s: str) -> bool:
    return any(ch.isdigit() for ch in s)


def _split_tail_letter(parts: list[str]) -> list[str]:
    """末段以两个及以上字母结尾时，最后一个字母单独成段：
    CCST+155005BC → CCST/155005B/C；HE101B、MOTOR 这类不受影响。"""
    if not parts or not _has_digit("".join(parts)):
        return parts
    last = parts[-1]
    m = _TAIL.search(last)
    if not m or not _has_digit("".join(parts[:-1]) + last[:m.start()]):
        return parts
    return parts[:-1] + [last[:-1], last[-1]]


def _suggest_plain(s: str) -> list[str] | None:
    parts = _split_tag(s)
    if parts:
        head, rest = parts
        if re.search(r"\dX$", rest):
            rest = rest[:-1]
        return [canonical_tag(head)] + ([canonical_tag(rest)] if rest else [])
    return tag_runs(s) or None


def suggest_segments(v: str) -> list[str] | None:
    """扫描后的切段建议：已有分隔符优先，其次旧规则，最后按字母/数字边界切。

    数字后面以两个及以上字母结尾时（CCST-155005BC），末尾字母单独成段。
    """
    s = (v or "").strip()
    parts = separate_segments(s)
    if parts:
        return _split_tail_letter(parts)
    canon = canonical_tag(s)
    m = _TAIL.search(canon)
    if m and _has_digit(canon[:m.start()]):
        segs = _suggest_plain(canon[:-1])
        if segs:
            if (len(segs) >= 2 and re.fullmatch(r"[A-Za-z]", segs[-1])
                    and segs[-2][-1:].isdigit()):
                segs = segs[:-2] + [segs[-2] + segs[-1]]
            return segs + [canon[-1]]
    return _suggest_plain(canon)


def format_segments(segments, station: str = "", station_sep: str = "-",
                    display_sep: str = "-", data_sep: str = "-") -> tuple[str, str]:
    """按切段拼显示槽与数据槽。

    显示槽 = 各段用 display_sep 连接（不含站号）
    数据槽 = [站号 + station_sep] + 各段用 data_sep 连接
    """
    segs = [x for x in segments if x]
    display = display_sep.join(segs)
    body = data_sep.join(segs)
    data = (station + station_sep + body) if station else body
    return display, data


def apply_correction(tag: str, find: str, replace: str,
                     scope: str = "prefix") -> str:
    """批量字面修正：scope=prefix 只改开头，any 改所有出现位置。"""
    old = canonical_tag(tag)
    key = canonical_tag(find)
    if not key:
        return old
    new = canonical_tag(replace)
    if scope == "prefix":
        return new + old[len(key):] if old.startswith(key) else old
    return old.replace(key, new)


def _plain_segments(segments) -> list[str] | None:
    segs = [s.strip() for s in (segments or []) if s and s.strip()]
    if not segs or not all(re.fullmatch(r"[A-Za-z0-9]+", s) for s in segs):
        return None
    return segs


def _map_boundary(pos: int, opcodes) -> int:
    # 插入点正好落在切段边界时，插进来的字母归前一段（CCST|… → CCSTI|…）
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "insert" and pos == i1:
            return j2
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal" and i1 <= pos <= i2:
            return j1 + (pos - i1)
        if tag == "delete" and i1 <= pos <= i2:
            return j1
        if tag == "replace" and i1 <= pos <= i2:
            if pos == i1:
                return j1
            if pos == i2:
                return j2
            return j1 + round((pos - i1) * (j2 - j1) / (i2 - i1))
    return pos


def remap_segments(orig_tag: str, corrected_tag: str,
                   segments) -> list[str] | None:
    """把原文切段映射到修正后的位号；切段与原文不匹配时返回 None。"""
    old = canonical_tag(orig_tag)
    new = canonical_tag(corrected_tag)
    segs = _plain_segments(segments)
    if not segs or "".join(segs) != old:
        return None
    if old == new:
        return segs
    # 等长替换（如 B→C）边界不变；SequenceMatcher 会误判成删+插而错位
    if len(old) == len(new):
        out, prev = [], 0
        for seg in segs:
            out.append(new[prev:prev + len(seg)])
            prev += len(seg)
        return [s for s in out if s] or None
    ops = difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
    cuts, pos = [], 0
    for seg in segs[:-1]:
        pos += len(seg)
        cuts.append(min(max(_map_boundary(pos, ops), 0), len(new)))
    out, prev = [], 0
    for cut in sorted(set(cuts)):
        if cut <= prev:
            continue
        out.append(new[prev:cut])
        prev = cut
    out.append(new[prev:])
    return [s for s in out if s] or None


def _write_bytes(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _is_panel(el) -> bool:
    tpl = get_str(el.value, "strRefTemplatePath").replace("\\", "/")
    return any(k in tpl.lower() for k in PANEL_KW)


def _panel_info(el):
    """识别面板的显示槽/数据槽；认不出 → None。"""
    n = get_int(el.value, "nTagReplaceCount", 0)
    pairs = [(get_str(el.value, "OldTag%d" % i),
              get_str(el.value, "NewTag%d" % i)) for i in range(n)]
    keys = [o for o, v in pairs]
    disp_key = None
    data_keys = []
    for o, v in pairs:
        if o in ("NAME", "PIC10101", "FIQ", "MANUAL"):
            disp_key = o
        elif o == "PID" and "VALUE" in keys:
            disp_key = o          # 1116 式：PID=显示位号
        elif o == "VALUE" or DATA_PH.match(o):
            data_keys.append(o)
    if disp_key is None:
        return None
    idx = {}
    for i, (o, v) in enumerate(pairs):
        idx.setdefault(o, i)
    return disp_key, idx, data_keys


def _rewrite_tag_stream(pf, data_names, stat) -> None:
    """Tag 流：保留非 VALUE 项 + 每面板 数据槽.PV；ani 移除含 VALUE 的条目。"""
    if not data_names:
        return
    t = find(pf.streams.get("Tag", []), "tag")
    if t is not None:
        cur = [r.value.rstrip(b"\x00").decode("gbk", "replace")
               for r in t.value if r.tag == 0x02]
        keep = [x for x in cur if not x.startswith("VALUE")]
        merged = list(dict.fromkeys(keep + ["%s.PV" % v for v in data_names]))
        stat["tag_add"] = max(0, len(merged) - len(keep))
        t.value = [Rec(0x02, str(i), s.encode("gbk") + b"\x00")
                   for i, s in enumerate(merged)]
    a = find(pf.streams.get("Tag", []), "ani")
    if a is not None:
        ka = [r.value.rstrip(b"\x00").decode("gbk", "replace")
              for r in a.value if r.tag == 0x02
              and "VALUE" not in r.value.rstrip(b"\x00").decode("gbk", "replace")]
        stat["ani_rm"] = len([r for r in a.value if r.tag == 0x02]) - len(ka)
        a.value = [Rec(0x02, str(i), s.encode("gbk") + b"\x00")
                   for i, s in enumerate(ka)]


def scan_pic(src: str) -> dict:
    """只读扫描：列出面板显示槽位号，不做任何修改。

    返回 {"panels": [{tag, state, tpl, has_data}], "unknown": 未识别面板数}
    state: ok / unfilled（未填占位符）/ numeric（纯数字）
    """
    pf = PicFile(open(src, "rb").read())
    lst = find(pf.streams.get("Shape", []), "lstShape")
    panels = []
    unknown = 0
    if lst is not None:
        for it in _walk(lst.value):
            if not get_str(it.value, "name").startswith("RefTemplate"):
                continue
            if not _is_panel(it):
                continue
            info = _panel_info(it)
            if info is None:
                unknown += 1
                continue
            disp_key, idx, data_keys = info
            tpl = get_str(it.value, "strRefTemplatePath").replace("\\", "/")
            disp = get_str(it.value, "NewTag%d" % idx[disp_key])
            if not disp or disp == disp_key:
                state = "unfilled"
            elif re.match(r"^[0-9.]+$", disp):
                state = "numeric"
            else:
                state = "ok"
            panels.append({"tag": disp or disp_key, "state": state,
                           "tpl": tpl, "has_data": bool(data_keys)})
    return {"panels": panels, "unknown": unknown}


def normalize_pic_mapped(src: str, dst: str, mapping: dict, station: str = "", *,
                         station_sep: str = "-", display_sep: str = "-",
                         data_sep: str = "-") -> dict:
    """按人工确认的切段表改写单个 .pic。

    mapping: {显示槽原值: [段1, 段2, ...]}；未在表里的位号保持原样并计入跳过。
    """
    _check_seps(station_sep, display_sep, data_sep)
    pf = PicFile(open(src, "rb").read())
    lst = find(pf.streams.get("Shape", []), "lstShape")
    stat = Counter()
    skipped = []
    data_names = []
    changes = []
    station = (station or "").strip()

    if lst is not None:
        for it in _walk(lst.value):
            if not get_str(it.value, "name").startswith("RefTemplate"):
                continue
            if not _is_panel(it):
                continue
            info = _panel_info(it)
            if info is None:
                continue
            disp_key, idx, data_keys = info
            disp = get_str(it.value, "NewTag%d" % idx[disp_key])
            segs = mapping.get(disp)
            if not segs:
                if disp and disp != disp_key and not re.match(r"^[0-9.]+$", disp):
                    skipped.append(disp)
                continue
            new_disp, new_data = format_segments(segs, station, station_sep,
                                                 display_sep, data_sep)
            if disp != new_disp:
                set_str(it.value, "NewTag%d" % idx[disp_key], new_disp)
                stat["disp"] += 1
            for key in data_keys:
                if get_str(it.value, "NewTag%d" % idx[key]) != new_data:
                    set_str(it.value, "NewTag%d" % idx[key], new_data)
                    stat["data"] += 1
            if data_keys:
                data_names.append(new_data)
            changes.append((disp, new_disp, new_data if data_keys else ""))
            stat["mapped"] += 1

    _rewrite_tag_stream(pf, data_names, stat)
    out = pf.build()
    _write_bytes(dst, out)
    stat["skipped"] = len(skipped)
    stat["size"] = len(out)
    stat["_skip_list"] = skipped
    stat["_changes"] = changes
    return stat


def normalize_pic(src: str, dst: str, prefix: str = PREFIX, *,
                  prefix_sep: str = PREFIX_SEP, number_sep: str = NUMBER_SEP) -> dict:
    """规范化单个 .pic，返回统计。"""
    if prefix_sep not in SEPARATORS or number_sep not in SEPARATORS:
        raise ValueError("分隔符只能是 '-'、'_' 或空字符串")
    pf = PicFile(open(src, "rb").read())
    lst = find(pf.streams.get("Shape", []), "lstShape")
    stat = Counter()
    skipped = []
    data_names = []
    changes = []

    if lst is not None:
        for it in _walk(lst.value):
            if not get_str(it.value, "name").startswith("RefTemplate"):
                continue
            tpl = get_str(it.value, "strRefTemplatePath").replace("\\", "/")
            if not any(k in tpl.lower() for k in PANEL_KW):
                continue
            n = get_int(it.value, "nTagReplaceCount", 0)
            pairs = [(get_str(it.value, "OldTag%d" % i),
                      get_str(it.value, "NewTag%d" % i)) for i in range(n)]
            # 槽位分类
            #   1118 式 PID控制: PIC10101(显示) + 1110PIC10101(数据)
            #   1116 式 PID控制: PID(显示)      + VALUE(数据)
            keys = [o for o, v in pairs]
            disp_key = None
            data_keys = []
            for o, v in pairs:
                if o in ("NAME", "PIC10101", "FIQ", "MANUAL"):
                    disp_key = o
                elif o == "PID" and "VALUE" in keys:
                    disp_key = o          # 1116 式：PID=显示位号
                elif o == "VALUE" or DATA_PH.match(o):
                    data_keys.append(o)
            if disp_key is None:
                continue
            idx = {}
            for i, (o, v) in enumerate(pairs):
                idx.setdefault(o, i)

            disp = get_str(it.value, "NewTag%d" % idx[disp_key])
            if not disp or disp == disp_key or re.match(r"^[0-9.]+$", disp or ""):
                if disp and disp != disp_key:
                    skipped.append(disp)
                continue
            parts = _split_tag(disp)
            if not parts:
                skipped.append(disp)
                continue
            head, rest = parts
            if re.search(r"\dX$", rest):          # 去掉错误末尾 X
                rest = rest[:-1]
            new_disp, new_data = format_tags(head, rest, prefix, prefix_sep, number_sep)

            if disp != new_disp:
                set_str(it.value, "NewTag%d" % idx[disp_key], new_disp)
                stat["disp"] += 1
            for dk in data_keys:
                if get_str(it.value, "NewTag%d" % idx[dk]) != new_data:
                    set_str(it.value, "NewTag%d" % idx[dk], new_data)
                    stat["data"] += 1
            if data_keys:
                data_names.append(new_data)
            # 前后对照（GUI 表格用）：原显示 → 规范显示 / 数据绑定
            changes.append((disp, new_disp, new_data if data_keys else ""))

    # Tag 流：保留非 VALUE 项 + 每面板 数据槽.PV
    if data_names:
        t = find(pf.streams.get("Tag", []), "tag")
        if t is not None:
            cur = [r.value.rstrip(b"\x00").decode("gbk", "replace")
                   for r in t.value if r.tag == 0x02]
            keep = [x for x in cur if not x.startswith("VALUE")]
            merged = list(dict.fromkeys(keep + ["%s.PV" % v for v in data_names]))
            stat["tag_add"] = max(0, len(merged) - len(keep))
            t.value = [Rec(0x02, str(i), s.encode("gbk") + b"\x00")
                       for i, s in enumerate(merged)]
        # ani：移除含 VALUE 占位符的（无法可靠归属，错误联动比没有联动危险）
        a = find(pf.streams.get("Tag", []), "ani")
        if a is not None:
            ka = [r.value.rstrip(b"\x00").decode("gbk", "replace")
                  for r in a.value if r.tag == 0x02
                  and "VALUE" not in r.value.rstrip(b"\x00").decode("gbk", "replace")]
            stat["ani_rm"] = len([r for r in a.value if r.tag == 0x02]) - len(ka)
            a.value = [Rec(0x02, str(i), s.encode("gbk") + b"\x00")
                       for i, s in enumerate(ka)]

    out = pf.build()
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    open(dst, "wb").write(out)
    stat["skipped"] = len(skipped)
    stat["size"] = len(out)
    stat["_skip_list"] = skipped
    stat["_changes"] = changes
    return stat


def normalize_dir(src_dir: str, dst_dir: str, prefix: str = PREFIX, *,
                  prefix_sep: str = PREFIX_SEP, number_sep: str = NUMBER_SEP) -> list:
    """批量规范化目录下全部 .pic，返回逐文件统计。"""
    os.makedirs(dst_dir, exist_ok=True)
    rows = []
    for f in sorted(glob.glob(os.path.join(src_dir, "*.pic"))):
        nm = os.path.basename(f)
        st = normalize_pic(f, os.path.join(dst_dir, nm), prefix,
                           prefix_sep=prefix_sep, number_sep=number_sep)
        rows.append((nm, st))
    return rows


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) < 2:
        print("用法: python tag_norm.py <源文件或目录> <输出目录> [前缀=规则区PREFIX]")
        sys.exit(2)
    src, dst = args[0], args[1]
    pfx = args[2] if len(args) > 2 else PREFIX
    if os.path.isdir(src):
        rows = normalize_dir(src, dst, pfx)
        print("%-14s %6s %6s %6s %7s  %s" % ("文件", "显示", "数据", "Tag+", "移ani", "跳过"))
        for nm, st in rows:
            print("%-14s %6d %6d %6d %7d  %s" % (
                nm, st["disp"], st["data"], st["tag_add"], st["ani_rm"],
                st["_skip_list"][:3] or ""))
    else:
        st = normalize_pic(src, os.path.join(dst, os.path.basename(src)), pfx)
        print(st)
