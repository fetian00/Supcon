# -*- coding: utf-8 -*-
"""
HMI 组态子文件夹批量提取工具（核心逻辑）  版本 V1.0（2026-09-22）

目录树目标模式（中间层级不限、项目根不限）：
    项目根/
      ...任意层级...
      HMI/
        OA0/  (或 OA1、OA2…… 自动识别任意 OA 编号)
          BGTemplate/
          POPPIC/
          PIC/

功能：
    递归扫描项目根目录，定位所有 HMI 下的 OA* 节点，
    将其中的 BGTemplate、POPPIC、PIC 子文件夹复制到输出目录，
    按「项目名/OA编号/子文件夹」组织，同名项目自动加序号避免覆盖。

用法（命令行）：
    python extract_hmi.py <项目根目录...> <输出目录> [--folders 名称...] [--dry-run]

作为模块复用：
    from extract_hmi import find_oa_nodes, extract_oa_nodes
"""

import argparse
import os
import re
import shutil
import sys
from pathlib import Path

# 默认提取的子文件夹名单（按需增删，界面里也可修改）
DEFAULT_TARGET_FOLDERS = ["BGTemplate", "POPPIC", "PIC"]
# OA 目录名匹配规则：OA 后跟任意位数字（OA0 / OA1 / OA12 ……），大小写不敏感
DEFAULT_OA_PATTERN = r"^OA\d*$"


def find_oa_nodes(project_root, oa_pattern=DEFAULT_OA_PATTERN,
                  target_folders=DEFAULT_TARGET_FOLDERS):
    """
    在单个项目根目录下递归查找所有 HMI\\OA* 节点。

    返回列表，每项为 dict：
        {
            "project": 项目根目录名,
            "oa":      OA 目录名,
            "hmi_dir": HMI 目录绝对路径,
            "oa_dir":  OA 目录绝对路径,
            "found":   {目标子文件夹名: 绝对路径或 None},
        }
    """
    root = Path(project_root)
    if not root.is_dir():
        raise NotADirectoryError(f"项目目录不存在：{root}")

    oa_re = re.compile(oa_pattern, re.IGNORECASE)
    nodes = []

    # 递归遍历整棵项目树
    for dirpath, dirnames, _ in os.walk(root):
        # 找到当前层级下名字为 HMI 的目录（大小写不敏感）
        for hmi_name in [d for d in dirnames if d.lower() == "hmi"]:
            hmi_dir = Path(dirpath) / hmi_name
            try:
                children = [p for p in hmi_dir.iterdir() if p.is_dir()]
            except (PermissionError, OSError):
                continue
            for child in children:
                if not oa_re.match(child.name):
                    continue
                found = {}
                try:
                    subs = [p for p in child.iterdir() if p.is_dir()]
                except (PermissionError, OSError):
                    subs = []
                target_upper = {t.upper() for t in target_folders}
                for sub in subs:
                    if sub.name.upper() in target_upper:
                        found[sub.name] = str(sub)
                nodes.append({
                    "project": root.name,
                    "oa": child.name,
                    "hmi_dir": str(hmi_dir),
                    "oa_dir": str(child),
                    "found": found,
                })
        # 剪枝：不进入 HMI 内部继续递归，避免重复/嵌套误匹配
        dirnames[:] = [d for d in dirnames if d.lower() != "hmi"]
    return nodes


def extract_oa_nodes(project_roots, output_dir,
                     target_folders=DEFAULT_TARGET_FOLDERS,
                     oa_pattern=DEFAULT_OA_PATTERN, dry_run=False, log=None):
    """
    批量提取：对每个项目根目录查找 OA 节点并复制目标子文件夹。

    输出结构：<输出目录>/<项目名>/<OA编号>/<子文件夹名>/
    项目重名时自动追加 -2、-3…… 序号。
    目标目录已存在时合并覆盖同名文件，不删除既有其他文件。

    log: 可选回调 log(str)，用于界面显示进度。
    返回：(复制的目录对列表 [(源, 目标), ...], 统计 dict)
    """
    def say(msg):
        if log:
            log(msg)

    if isinstance(project_roots, (str, Path)):
        project_roots = [project_roots]
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    copied = []
    stats = {"projects": 0, "oa_nodes": 0, "folders": 0, "skipped_missing": 0,
             "errors": 0}
    used_project_names = {}  # 项目名 -> 已用次数，用于重名去重

    for proot in project_roots:
        try:
            nodes = find_oa_nodes(proot, oa_pattern, target_folders)
        except Exception as exc:
            stats["errors"] += 1
            say(f"[错误] 扫描 {proot} 失败：{exc}")
            continue

        if not nodes:
            say(f"[提示] {Path(proot).name}：未找到 HMI\\OA* 节点，已跳过")
            continue

        stats["projects"] += 1
        base_name = Path(proot).name
        used_project_names[base_name] = used_project_names.get(base_name, 0) + 1
        proj_tag = base_name
        if used_project_names[base_name] > 1:
            proj_tag = f"{base_name}-{used_project_names[base_name]}"

        for node in nodes:
            stats["oa_nodes"] += 1
            say(f"[命中] {proj_tag}/{node['oa']}  ({node['oa_dir']})")
            for target in target_folders:
                src = node["found"].get(target)
                if not src:
                    stats["skipped_missing"] += 1
                    say(f"        - {target}：目录不存在，跳过")
                    continue
                dst = output / proj_tag / node["oa"] / target
                copied.append((src, str(dst)))
                if dry_run:
                    say(f"        + {target} -> {dst}  (预演)")
                else:
                    try:
                        # 目标已存在时合并覆盖（dirs_exist_ok），不再 rmtree：
                        # 输出目录若被指到已有工程目录，旧写法会整目录删掉用户文件。
                        shutil.copytree(src, dst, dirs_exist_ok=True)
                        stats["folders"] += 1
                        say(f"        + {target} -> {dst}")
                    except Exception as exc:
                        stats["errors"] += 1
                        say(f"        ! {target} 复制失败：{exc}")
    return copied, stats


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="HMI 组态子文件夹（BGTemplate/POPPIC/PIC）批量提取工具")
    parser.add_argument("roots", nargs="+", help="一个或多个项目根目录")
    parser.add_argument("output", help="输出目录")
    parser.add_argument("--folders", nargs="*", default=DEFAULT_TARGET_FOLDERS,
                        help="要提取的子文件夹名（默认：%s）"
                             % ", ".join(DEFAULT_TARGET_FOLDERS))
    parser.add_argument("--oa-pattern", default=DEFAULT_OA_PATTERN,
                        help="OA 目录名正则（默认：%r）" % DEFAULT_OA_PATTERN)
    parser.add_argument("--dry-run", action="store_true",
                        help="只扫描预览，不实际复制")
    args = parser.parse_args(argv)

    _, stats = extract_oa_nodes(args.roots, args.output,
                                target_folders=args.folders,
                                oa_pattern=args.oa_pattern,
                                dry_run=args.dry_run, log=print)
    print("\n===== 汇总 =====")
    print(f"项目数: {stats['projects']}  OA节点: {stats['oa_nodes']}  "
          f"已复制文件夹: {stats['folders']}  "
          f"缺失跳过: {stats['skipped_missing']}  错误: {stats['errors']}")
    return 0 if stats["errors"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
