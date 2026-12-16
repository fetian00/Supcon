# -*- coding: utf-8 -*-
"""
ZIP 压缩包文件夹浏览 / 搜索 / 选择性提取（核心逻辑）  版本 V1.0（2026-09-22）

功能：
    1. 读取 ZIP 内全部「文件夹」路径（无需解压，自动补全压缩包中未显式声明的目录）
    2. 按关键字搜索文件夹（返回匹配项及其祖先路径，供树形展示）
    3. 勾选指定文件夹后，仅把这些文件夹（含其下全部文件）提取到输出目录

兼容：
    - ZIP 内中文路径（GBK/CP936 与 UTF-8 标志位均自动处理）
    - 目录条目缺失的压缩包（由文件路径反推全部父目录）

作为模块复用：
    from zip_folder_picker import list_zip_folders, filter_folders, extract_selected_folders
"""

import io
import os
import re as _re
import shutil
import zipfile
from pathlib import Path

ZIP_SEP = "/"  # zip 规范路径分隔符


def _score_decoded(text):
    """给解码候选打分：中文/正常路径字符得分，乱码符号（制表符、拉丁扩展等）扣分。"""
    score = 0
    for ch in text:
        o = ord(ch)
        if 0x4E00 <= o <= 0x9FFF:        # CJK 统一汉字
            score += 3
        elif 0x3000 <= o <= 0x303F:      # 中文标点
            score += 2
        elif 0xFF00 <= o <= 0xFFEF:      # 全角字符
            score += 2
        elif 0x20 <= o <= 0x7E:          # 可见 ASCII
            score += 1
        elif 0x2500 <= o <= 0x259F:      # 制表符/方块元素（GBK 乱码典型特征）
            score -= 3
        elif 0x80 <= o <= 0x24F:         # 拉丁扩展、音标等（乱码高发区）
            score -= 2
        elif o < 0x20 and ch not in "\t":
            score -= 5                   # 控制字符
    return score


def _decode_entry_name(info):
    """
    正确解码 ZIP 条目名，兼容两种情况：
      1. 标准 UTF-8（0x800 标志位）：Python 已按 UTF-8 正确解码，直接信任
      2. 老式中文 Windows 压缩包（GBK 字节、无标志）：Python 按 cp437 解码，
         需 encode('cp437').decode('gbk') 还原；纯 ASCII 名还原后与原值相同
    策略：无标志位时只做 GBK 还原候选，按「像不像正常路径名」评分取最优。
    """
    raw = info.filename
    if raw is None:
        return ""
    # 标准 UTF-8（0x800 标志位）：Python 已按 UTF-8 正确解码，直接信任。
    # 不能再生成「UTF-8 字节按 GBK 误解码」候选——GBK 会把 3 字节汉字拆成
    # 更多 CJK 字符，乱码候选得分反而更高，把正确结果顶掉。
    if info.flag_bits & 0x800:
        return raw
    # 无 UTF-8 标志的中文 Windows 压缩包：Python 按 cp437 解码，需还原 GBK。
    # 注意不要加 utf-8 候选：无标志位时 Python 不可能按 UTF-8 解码，
    # 该候选只会把 cp437 串再误解一次，同样靠 CJK 字符数靠刷分。
    candidates = [raw]
    try:
        cand = raw.encode("cp437").decode("gbk")
        if cand and cand != raw:
            candidates.append(cand)
    except (UnicodeEncodeError, UnicodeDecodeError, LookupError):
        pass
    # 原样候选与还原候选评分相同（如纯 ASCII）时，保持原样
    best = max(candidates, key=_score_decoded)
    return best


def list_zip_folders(zip_path):
    """
    返回 ZIP 内全部文件夹路径（使用 / 分隔，已排序、去重）。
    既包含显式目录条目，也由文件路径反推隐式父目录。
    """
    folders = set()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            name = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
            if not name:
                continue
            name = name.rstrip(ZIP_SEP)
            if info.is_dir() or info.filename.endswith(("/", "\\")):
                folders.add(name)
            else:
                parts = name.split(ZIP_SEP)
                for i in range(1, len(parts)):
                    folders.add(ZIP_SEP.join(parts[:i]))
    return sorted(folders)


def list_zip_files(zip_path):
    """返回 ZIP 内全部文件条目：[(内部路径, ZipInfo 解码后路径), ...]（仅文件，不含目录）。"""
    files = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir() or info.filename.endswith(("/", "\\")):
                continue
            name = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
            if name:
                files.append(name)
    return files


def filter_folders(folders, keyword):
    """
    按关键字过滤文件夹（大小写不敏感）。
    返回 (匹配集合, 展示集合)：
      - 匹配集合：名字中包含关键字的文件夹
      - 展示集合：匹配集合 + 它们的全部祖先目录（保证树能展开到匹配项）
    """
    kw = (keyword or "").strip().lower()
    if not kw:
        return set(folders), set(folders)
    matched = {f for f in folders if kw in f.lower()}
    visible = set(matched)
    for f in matched:
        parts = f.split(ZIP_SEP)
        for i in range(1, len(parts)):
            visible.add(ZIP_SEP.join(parts[:i]))
    return matched, visible


def _is_within(parent, path):
    """path 是否等于 parent 或位于 parent 目录之下。"""
    return path == parent or path.startswith(parent + ZIP_SEP)


def _safe_target(root: Path, rel: str):
    """把 ZIP 内相对路径拼到输出根下，防路径穿越（Zip-Slip）。

    拒绝：含 ``..`` 段、盘符/ADS（段内含 ``:``）、绝对路径；
    规范化后仍须位于输出根内，否则返回 None（调用方应跳过并记错误）。
    """
    rel = (rel or "").replace("\\", ZIP_SEP)
    parts = [p for p in rel.split(ZIP_SEP) if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    if any(":" in p for p in parts):
        return None
    target = root.joinpath(*parts)
    try:
        nr = os.path.normpath(str(target))
        nroot = os.path.normpath(str(root))
        if os.path.commonpath([nr, nroot]) != nroot:
            return None
    except ValueError:
        return None
    return target


def extract_selected_folders(zip_path, selected_folders, output_dir,
                             flatten=False, log=None):
    """
    从单个 ZIP 中提取选中的文件夹（含其下全部文件）。

    输出结构：
      flatten=False（默认，保留完整内部路径，可追溯）：
          <输出目录>/<ZIP文件名去扩展名>/<ZIP内完整路径>
      flatten=True（扁平，从选中文件夹名开始）：
          <输出目录>/<ZIP文件名去扩展名>/<选中文件夹名>/<其内部相对路径>

    返回统计 dict。
    """
    def say(msg):
        if log:
            log(msg)

    zip_path = Path(zip_path)
    selected = {s.replace("\\", ZIP_SEP).rstrip(ZIP_SEP)
                for s in selected_folders if s}
    stats = {"files": 0, "folders": len(selected), "bytes": 0, "errors": 0}
    if not selected:
        return stats

    base_out = Path(output_dir) / zip_path.stem
    base_out.mkdir(parents=True, exist_ok=True)

    # 扁平模式下，为每个选中文件夹分配输出名；同名自动加序号，防止互相覆盖
    flat_name = {}
    if flatten:
        used = {}
        for sel in sorted(selected):
            nm = sel.split(ZIP_SEP)[-1]
            used[nm] = used.get(nm, 0) + 1
            flat_name[sel] = nm if used[nm] == 1 else f"{nm}-{used[nm]}"

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir() or info.filename.endswith(("/", "\\")):
                continue
            name = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
            if not name:
                continue
            parent = ZIP_SEP.join(name.split(ZIP_SEP)[:-1])

            hit_sel = None
            for sel in selected:
                if _is_within(sel, parent):
                    hit_sel = sel
                    break
            if hit_sel is None:
                continue

            if flatten:
                rel_inside = name[len(hit_sel):].lstrip(ZIP_SEP)
                target = _safe_target(base_out / flat_name[hit_sel], rel_inside)
            else:
                target = _safe_target(base_out, name)
            if target is None:
                stats["errors"] += 1
                say(f"[错误] {name}：路径越界（含 .. 或绝对路径），已跳过")
                continue

            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 256)
                stats["files"] += 1
                stats["bytes"] += info.file_size
            except Exception as exc:
                stats["errors"] += 1
                say(f"[错误] {name}：{exc}")
    say(f"[完成] {zip_path.name}：提取 {stats['files']} 个文件，"
        f"来自 {stats['folders']} 个选中文件夹 -> {base_out}")
    return stats


def find_zip_oa_nodes(zip_path, target_folders, folders=None,
                      oa_pattern=r"^OA\d*$"):
    """
    在 ZIP 内部定位所有 HMI\\OA* 节点及其目标子文件夹（无需解压）。

    规则与「项目文件夹提取」一致：路径段中名为 HMI（大小写不敏感）的目录
    下的 OA* 目录即为节点，其直接子目录中命中 target_folders 的即为目标。

    folders: 已用 list_zip_folders 读取好的文件夹列表（可复用，免重复解压）。

    返回节点列表，每项 dict：
        {"oa": OA 目录名, "oa_dir": 内部路径(如 HMI/OA0),
         "found": {目标文件夹名: 内部路径}}
    """
    if folders is None:
        folders = list_zip_folders(zip_path)
    oa_re = _re.compile(oa_pattern, _re.IGNORECASE)
    target_upper = {t.upper() for t in target_folders}
    nodes = {}
    for f in folders:
        parts = f.split(ZIP_SEP)
        for i in range(len(parts) - 1):
            if parts[i].lower() != "hmi" or not oa_re.match(parts[i + 1]):
                continue
            oa_dir = ZIP_SEP.join(parts[:i + 2])
            node = nodes.setdefault(oa_dir, {"oa": parts[i + 1], "oa_dir": oa_dir,
                                             "found": {}})
            if len(parts) == i + 3 and parts[i + 2].upper() in target_upper:
                node["found"].setdefault(parts[i + 2], ZIP_SEP.join(parts[:i + 3]))
    return list(nodes.values())


def extract_folder_flat(zip_path, folder_path, output_dir, log=None):
    """
    将 ZIP 内单个文件夹（含其下全部文件）扁平提取到 输出目录/<文件夹名>/。

    与 extract_selected_folders 的区别：不保留 ZIP 文件名，也去掉内部中间层级，
    直接从最底层文件夹名开始输出（如 …/HMI/OA0/POPPIC → 输出目录/POPPIC/…）。
    同名文件夹来自不同来源时输出到同一目录（按用户需求直接给到最底层）。
    """
    def say(msg):
        if log:
            log(msg)

    folder_path = folder_path.replace("\\", ZIP_SEP).rstrip(ZIP_SEP)
    if not folder_path:
        return {"files": 0, "errors": 0}
    name = folder_path.split(ZIP_SEP)[-1]
    dst = Path(output_dir) / name
    dst.mkdir(parents=True, exist_ok=True)
    stats = {"files": 0, "errors": 0}
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir() or info.filename.endswith(("/", "\\")):
                continue
            fn = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
            if not fn:
                continue
            if not (fn == folder_path or fn.startswith(folder_path + ZIP_SEP)):
                continue
            rel = fn[len(folder_path):].lstrip(ZIP_SEP)
            if not rel:
                continue  # 条目即目标文件夹自身，跳过，避免把目录当文件写入
            target = _safe_target(dst, rel)
            if target is None:
                stats["errors"] += 1
                say(f"[错误] {fn}：路径越界（含 .. 或绝对路径），已跳过")
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out, length=1024 * 256)
                stats["files"] += 1
            except Exception as exc:
                stats["errors"] += 1
                say(f"[错误] {fn}：{exc}")
    say(f"[完成] {Path(zip_path).name}：{name} 提取 {stats['files']} 个文件"
        f" -> {dst}")
    return stats


# ============================================================
# 递归支持：ZIP 内再嵌套 ZIP（如外包 → 组态\内层.zip → HMI\OA*\PIC）
# ============================================================
def _open_source(zip_source):
    """zip_source 可为文件路径(str/Path) 或内存字节(bytes/bytearray)。"""
    if isinstance(zip_source, (bytes, bytearray)):
        return zipfile.ZipFile(io.BytesIO(zip_source), "r")
    return zipfile.ZipFile(zip_source, "r")


def collect_zip_targets(zip_source, target_folders, oa_pattern=r"^OA\d*$",
                        *, max_depth=8, _depth=0):
    """
    递归收集 ZIP 树中所有 HMI\\OA*\\目标文件夹 的位置（含内嵌压缩包）。

    返回 list，每项 {"src": 所在压缩包(zip_source 兼容对象), "folder": 目标文件夹内部路径}。
    其中 src 若是顶层为原路径，若是内嵌层为读取出的字节。
    max_depth：内嵌 zip 递归上限（与 extract_named_folders 等保持一致）。
    """
    if _depth > max_depth:
        return []
    target_upper = {t.upper() for t in target_folders}
    oa_re = _re.compile(oa_pattern, _re.IGNORECASE)
    results = []
    with _open_source(zip_source) as zf:
        folders = set()
        nested = []
        for info in zf.infolist():
            name = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
            if not name:
                continue
            name = name.rstrip(ZIP_SEP)
            if info.is_dir() or info.filename.endswith(("/", "\\")):
                folders.add(name)
            else:
                parts = name.split(ZIP_SEP)
                for i in range(1, len(parts)):
                    folders.add(ZIP_SEP.join(parts[:i]))
                if name.lower().endswith(".zip"):
                    nested.append(name)
        # 本层目标文件夹
        found = {}
        for f in folders:
            parts = f.split(ZIP_SEP)
            for i in range(len(parts) - 1):
                if parts[i].lower() != "hmi" or not oa_re.match(parts[i + 1]):
                    continue
                if len(parts) == i + 3 and parts[i + 2].upper() in target_upper:
                    found.setdefault(parts[i + 2], f)
        for f in found.values():
            results.append({"src": zip_source, "folder": f})
        # 递归内嵌 zip
        for n in nested:
            try:
                data = zf.read(n)
                results += collect_zip_targets(data, target_folders, oa_pattern,
                                               max_depth=max_depth, _depth=_depth + 1)
            except Exception:
                pass
    return results


def extract_named_folders(zip_source, wanted_names, output_dir, log=None,
                          *, max_depth=8):
    """在压缩包内**任意层级**查找指定目录名的文件夹，并提取其中的文件。

    与 ``collect_zip_targets`` 的区别：后者只认 ``HMI\\OA*\\<目标>`` 这种固定骨架，
    本函数**不限制父目录结构** —— 只要某一级目录名命中 ``wanted_names``
    （大小写不敏感），就把该目录下的所有文件扁平提取到
    ``<output_dir>/<该目录名>/``。用于提取 BGTemplate 等背景模板。

    参数
    ----
    zip_source : str | Path | bytes
    wanted_names : set[str] | list[str]
        目标目录名（大小写不敏感），如 {"BGTemplate"}。
    output_dir : 输出根目录
    max_depth : 内嵌 zip 递归上限

    返回 dict，形如 ``{"BGTemplate": {"files": 12, "errors": 0}, ...}``。
    """
    def say(msg):
        if log:
            log(msg)

    wanted = {w.upper() for w in wanted_names}
    stats = {w: {"files": 0, "errors": 0} for w in wanted_names}
    out_root = Path(output_dir)

    def _scan(src, depth):
        if depth > max_depth:
            return
        try:
            zf = _open_source(src)
        except Exception:
            return
        try:
            entries = zf.infolist()

            # 收集：命中目录前缀 -> 该目录名
            hits = {}
            nested = []
            for info in entries:
                if info.is_dir() or info.filename.endswith(("/", "\\")):
                    continue
                fn = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
                if not fn:
                    continue
                low = fn.lower()
                if low.endswith(".zip"):
                    nested.append(fn)
                    continue

                parts = fn.split(ZIP_SEP)
                # 找出该路径上第一个命中的目标目录
                for i, seg in enumerate(parts[:-1]):
                    if seg.upper() in wanted:
                        prefix = ZIP_SEP.join(parts[:i + 1])
                        hits.setdefault(prefix, seg)
                        break

            # 逐目录提取
            for prefix, dirname in hits.items():
                dst = out_root / dirname          # 用实际大小写建目录
                dst.mkdir(parents=True, exist_ok=True)
                key = next((w for w in stats if w.upper() == dirname.upper()), dirname)
                for info in entries:
                    if info.is_dir() or info.filename.endswith(("/", "\\")):
                        continue
                    fn = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
                    if not (fn == prefix or fn.startswith(prefix + ZIP_SEP)):
                        continue
                    rel = fn[len(prefix):].lstrip(ZIP_SEP)
                    if not rel:
                        continue
                    target = _safe_target(dst, rel)
                    if target is None:
                        stats.setdefault(key, {"files": 0, "errors": 0})
                        stats[key]["errors"] += 1
                        say(f"[错误] {fn}：路径越界（含 .. 或绝对路径），已跳过")
                        continue
                    try:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(info, "r") as fsrc, open(target, "wb") as fout:
                            shutil.copyfileobj(fsrc, fout, length=1024 * 256)
                        stats.setdefault(key, {"files": 0, "errors": 0})
                        stats[key]["files"] += 1
                    except Exception as exc:
                        stats.setdefault(key, {"files": 0, "errors": 0})
                        stats[key]["errors"] += 1
                        say(f"[错误] {fn}：{exc}")

            # 递归内嵌 zip（必须在 zf 关闭前读完）
            for n in nested:
                try:
                    data = zf.read(n)
                except Exception:
                    continue
                _scan(data, depth + 1)
        finally:
            try:
                zf.close()
            except Exception:
                pass

    _scan(zip_source, 0)

    for name, st in stats.items():
        if st["files"]:
            say(f"[模板] {name}：提取 {st['files']} 个文件")
    return stats


def extract_folder_from_source(zip_source, folder_path, output_dir, log=None):
    """把某压缩包内的单个文件夹（含其下全部文件）扁平提取到 输出目录/<文件夹名>/。"""
    def say(msg):
        if log:
            log(msg)

    folder_path = folder_path.replace("\\", ZIP_SEP).rstrip(ZIP_SEP)
    if not folder_path:
        return {"files": 0, "errors": 0}
    name = folder_path.split(ZIP_SEP)[-1]
    dst = Path(output_dir) / name
    dst.mkdir(parents=True, exist_ok=True)
    stats = {"files": 0, "errors": 0}
    with _open_source(zip_source) as zf:
        for info in zf.infolist():
            if info.is_dir() or info.filename.endswith(("/", "\\")):
                continue
            fn = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
            if not fn:
                continue
            if not (fn == folder_path or fn.startswith(folder_path + ZIP_SEP)):
                continue
            rel = fn[len(folder_path):].lstrip(ZIP_SEP)
            if not rel:
                continue  # 条目即目标文件夹自身，跳过，避免把目录当文件写入
            target = _safe_target(dst, rel)
            if target is None:
                stats["errors"] += 1
                say(f"[错误] {fn}：路径越界（含 .. 或绝对路径），已跳过")
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out, length=1024 * 256)
                stats["files"] += 1
            except Exception as exc:
                stats["errors"] += 1
                say(f"[错误] {fn}：{exc}")
    say(f"[完成] {Path(zip_source).name if not isinstance(zip_source, (bytes, bytearray)) else '内层压缩包'}："
        f"{name} 提取 {stats['files']} 个文件 -> {dst}")
    return stats


def extract_user_templates(zip_source, output_dir, log=None, *, max_depth=8):
    """把压缩包内**任意层级** ``UserTemplate/`` 目录下的 .template 提取到
    ``<output_dir>/UserTemplate/``（保留相对子目录），供展开 RefTemplate
    位号面板 / 阀门等外部模板。

    **不要求父目录是 HMI/UserTemplate** —— 只要路径中出现 ``UserTemplate``
    这一级目录就会提取，适配任意工程结构。内嵌 zip 也递归处理。
    """
    def say(msg):
        if log:
            log(msg)

    dst = Path(output_dir) / "UserTemplate"
    dst.mkdir(parents=True, exist_ok=True)
    stats = {"files": 0, "errors": 0}

    def _scan(src, depth):
        if depth > max_depth:
            return
        try:
            zf = _open_source(src)
        except Exception as exc:
            say(f"[错误] {exc}")
            return
        try:
            entries = zf.infolist()
            nested = []
            for info in entries:
                if info.is_dir() or info.filename.endswith(("/", "\\")):
                    continue
                fn = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
                if not fn:
                    continue
                low = fn.lower()

                if low.endswith(".zip"):
                    nested.append(fn)
                    continue
                if not low.endswith(".template"):
                    continue

                # 路径中必须包含 UserTemplate 这一级
                parts = fn.split(ZIP_SEP)
                try:
                    idx = [p.upper() for p in parts].index("USERTEMPLATE")
                except ValueError:
                    continue
                rel_parts = parts[idx + 1:]
                if not rel_parts:
                    continue

                target = _safe_target(dst, ZIP_SEP.join(rel_parts))
                if target is None:
                    stats["errors"] += 1
                    say(f"[错误] {rel_parts}：路径越界（含 .. 或绝对路径），已跳过")
                    continue
                if target.is_file():
                    # 同名同内容只写一次；同名不同内容保留先提取的并给出警告
                    # （模板按文件名被 RefTemplate 引用，改名会破坏引用，不能静默丢）
                    try:
                        if target.read_bytes() != zf.read(info):
                            say(f"[警告] UserTemplate 同名不同内容，"
                                f"保留先提取的：{ZIP_SEP.join(rel_parts)}")
                    except Exception:
                        pass
                    continue
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as fsrc, open(target, "wb") as fout:
                        shutil.copyfileobj(fsrc, fout, length=1024 * 256)
                    stats["files"] += 1
                except Exception as exc:
                    stats["errors"] += 1
                    say(f"[错误] {rel_parts}: {exc}")

            for n in nested:
                try:
                    data = zf.read(n)
                except Exception:
                    continue
                _scan(data, depth + 1)
        finally:
            try:
                zf.close()
            except Exception:
                pass

    try:
        _scan(zip_source, 0)
    except Exception as exc:
        say(f"[错误] {exc}")

    if stats["files"]:
        say(f"[完成] UserTemplate 提取 {stats['files']} 个 .template -> {dst}")
    return stats


def _iter_zip_file_names(zip_source):
    """遍历 zip_source（路径或字节）内全部文件名（解码后，/ 分隔），仅文件。"""
    with _open_source(zip_source) as zf:
        for info in zf.infolist():
            if info.is_dir() or info.filename.endswith(("/", "\\")):
                continue
            name = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
            if name:
                yield name


def collect_pic_pages(zip_source, target_folders=None, oa_pattern=None):
    """枚举压缩包中**所有** .pic 页面（含任意层级的内嵌压缩包）。

    **不限制路径结构** —— 只要压缩包里有 .pic 就列出来，不要求位于
    ``HMI\\OA*\\PIC`` 之类的固定目录。任意工程结构、任意备份包，
    甚至「直接把一堆 .pic 打成 zip」都能直接用。

    仅保留必要的排除规则：
      1. 跳过目录条目与非 .pic 文件；
      2. 跳过 ``BGTemplate`` 目录下的 .pic（页面背景，不是可交付画面）；
      3. 跳过文件名含「模板」或 ``template`` 的 .pic（部分工程把模板混在 PIC 目录里）。

    参数
    ----
    zip_source : str | Path | bytes
        压缩包路径，或内嵌层已读出的字节。
    target_folders, oa_pattern : 已废弃
        保留形参仅为兼容旧调用（不再参与筛选）。

    返回 list，每项：
      {"src": 所在压缩包(路径或字节), "path": 内部完整路径,
       "name": 文件名, "folder": 所在目录（顶层为 ""）}
    """
    pages = []
    seen = set()

    def _scan(src, depth):
        if depth > 8:                     # 防御异常嵌套
            return
        try:
            zf = _open_source(src)
        except Exception:
            return
        try:
            entries = zf.infolist()
            nested = []
            for info in entries:
                if info.is_dir() or info.filename.endswith(("/", "\\")):
                    continue
                name = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
                if not name:
                    continue
                low = name.lower()

                if low.endswith(".zip"):       # 内嵌包，先记录
                    nested.append(name)
                    continue
                if not low.endswith(".pic"):   # 只要 .pic
                    continue

                parts = name.split(ZIP_SEP)
                base = parts[-1]
                dirs = parts[:-1]

                if any(d.upper() == "BGTEMPLATE" for d in dirs):
                    continue                    # 背景模板不算页面
                if "模板" in base or "template" in low:
                    continue                    # 模板命名的 .pic 跳过

                # 去重键：bytes 源用 id(src) 区分不同内嵌包——不能用固定字符串，
                # 否则不同内层 zip 里相同内部路径的页面会被误判重复而漏列。
                # （bytes 对象在扫描期间被 pages/递归栈引用，id 不会复用）
                src_key = id(src) if isinstance(src, (bytes, bytearray)) else str(src)
                key = (src_key, name)
                if key in seen:
                    continue
                seen.add(key)

                pages.append({
                    "src": src,
                    "path": name,
                    "name": base,
                    "folder": ZIP_SEP.join(dirs),
                })

            # 读内嵌包再递归（必须在 zf 关闭前读完）
            for n in nested:
                try:
                    data = zf.read(n)
                except Exception:
                    continue
                _scan(data, depth + 1)
        finally:
            try:
                zf.close()
            except Exception:
                pass

    _scan(zip_source, 0)
    pages.sort(key=lambda p: (p["folder"], p["name"]))
    return pages


def extract_pic_files(zip_source, pages, output_dir, log=None, *, used_names=None):
    """**批量**提取多个 .pic —— 一次打开压缩包建索引，O(1) 定位。

    同名页面（如 OA0/PIC 与 OA1/PIC 下的同名画面）不再互相覆盖：
    首个保留原名，冲突者追加「_完整来源目录」以便追溯，仍冲突再加序号。
    used_names：跨多次调用共享的已用输出名集合（小写）。多来源压缩包
    提取到同一目录时，调用方应传入同一个 set，避免跨包同名覆盖。

    这是 ``extract_pic_file`` 的批量版本，用于「勾选 N 个页面」的场景。
    原实现每页都重新 ``ZipFile()`` + 全量 ``infolist()`` 线性查找，
    复杂度 O(页数 × 条目数)：3,857 条目 × 188 页 = 72 万次遍历，
    实测 13.4s；本函数一次遍历建索引后逐条提取，实测 0.7s（19.9×）。

    参数
    ----
    zip_source : str | Path | bytes
        压缩包路径，或内嵌层已读出的字节。
    pages : list[dict]
        每项需含 ``"path"``（内部完整路径）。同 ``collect_pic_pages`` 的返回项。
    output_dir : str | Path
        输出目录（自动创建）。
    log : callable | None
        日志回调。

    返回
    ----
    list[str]
        成功写出的文件路径，顺序与 ``pages`` 一致（失败的跳过）。
    """
    def say(msg):
        if log:
            log(msg)

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if used_names is None:
        used_names = set()

    # 目标内部路径 → 页面信息
    wanted = {}
    for page in pages:
        wanted[page["path"]] = page

    def _out_name(internal_path):
        """分配唯一输出名：同名时追加完整来源目录（可追溯 OA/工程），仍冲突加序号。"""
        base = internal_path.rsplit(ZIP_SEP, 1)[-1]
        stem, dot, ext = base.rpartition(".")
        if not dot:
            stem, ext = base, ""
        cand = base
        if cand.lower() in used_names:
            parts = internal_path.split(ZIP_SEP)[:-1]
            if parts:
                suffix = "_".join(parts)
                cand = f"{stem}_{suffix}.{ext}" if dot else f"{stem}_{suffix}"
            if cand.lower() in used_names:
                n = 2
                while True:
                    cand = f"{stem}-{n}.{ext}" if dot else f"{stem}-{n}"
                    if cand.lower() not in used_names:
                        break
                    n += 1
        used_names.add(cand.lower())
        return cand

    results = []
    try:
        with _open_source(zip_source) as zf:
            # 一次遍历建索引（含名字解码，避免后续重复解码）
            idx = {}
            for info in zf.infolist():
                if info.is_dir() or info.filename.endswith(("/", "\\")):
                    continue
                fn = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
                if fn:
                    idx[fn] = info

            # 逐条提取：O(1) 查表，不再线性扫描
            for internal_path, page in wanted.items():
                info = idx.get(internal_path)
                if info is None:
                    name = internal_path.rsplit(ZIP_SEP, 1)[-1]
                    say(f"[错误] {name}：压缩包中未找到该内部路径")
                    continue
                name = _out_name(internal_path)
                out = _safe_target(out_dir, name)
                if out is None:
                    say(f"[错误] {name}：文件名非法（含 .. 或盘符），已跳过")
                    continue
                try:
                    with zf.open(info, "r") as src, open(out, "wb") as dst:
                        shutil.copyfileobj(src, dst, length=1024 * 256)
                    say(f"[提取] {name} -> {out}")
                    results.append(str(out))
                except Exception as exc:
                    say(f"[错误] {name}：{exc}")
    except Exception as exc:
        say(f"[错误] 打开压缩包失败：{exc}")

    return results


def extract_pic_file(src_path, pic_internal_path, output_dir, log=None):
    """
    从压缩包 src_path（路径或字节，含嵌套层已解析后的字节）中，把单个 .pic
    写到 <output_dir>/<页面文件名>。返回写入的完整路径；失败返回 None。
    注意：ZIP 内置条目名可能是 GBK 字节（_decode_entry_name 才还原），所以按
    解码后的内部路径遍历匹配，而不是直接 zip.getinfo(名称)。
    """
    def say(msg):
        if log:
            log(msg)
    name = pic_internal_path.rsplit(ZIP_SEP, 1)[-1]
    out = _safe_target(Path(output_dir), name)
    if out is None:
        say(f"[错误] {name}：文件名非法（含 .. 或盘符），已跳过")
        return None
    try:
        with _open_source(src_path) as zf:
            target = None
            for info in zf.infolist():
                if info.is_dir() or info.filename.endswith(("/", "\\")):
                    continue
                fn = _decode_entry_name(info).replace("\\", ZIP_SEP).strip()
                if fn == pic_internal_path:
                    target = info
                    break
            if target is None:
                say(f"[错误] {name}：压缩包中未找到该内部路径")
                return None
            with zf.open(target, "r") as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 256)
        say(f"[提取] {name} -> {out}")
        return str(out)
    except Exception as exc:
        say(f"[错误] {name}：{exc}")
        return None


# ---------- 命令行便捷用法 ----------
# python zip_folder_picker.py list  <zip>                 列出全部文件夹
# python zip_folder_picker.py find  <zip> <关键字>         搜索文件夹
# python zip_folder_picker.py pull  <zip> <输出目录> <文件夹路径...>   提取指定文件夹
if __name__ == "__main__":
    import sys

    if len(sys.argv) >= 3 and sys.argv[1] == "list":
        for f in list_zip_folders(sys.argv[2]):
            print(f)
    elif len(sys.argv) >= 4 and sys.argv[1] == "find":
        folders = list_zip_folders(sys.argv[2])
        matched, _ = filter_folders(folders, sys.argv[3])
        for f in sorted(matched):
            print(f)
        print(f"\n共 {len(matched)} 个匹配文件夹")
    elif len(sys.argv) >= 5 and sys.argv[1] == "pull":
        zip_p, out, *sels = sys.argv[2:]
        st = extract_selected_folders(zip_p, sels, out, log=print)
        print(st)
    else:
        print(__doc__)
