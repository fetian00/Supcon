# -*- coding: utf-8 -*-
"""原厂验收：用官方 SDFF2XMLD.exe 读生成文件，转成 XML。

为什么这是最强的本地验证：
  exe 内置的解析器就是 VisualField 同一套 SDFFD.dll。它能吃下并输出合法 XML，
  说明文件的**容器结构 + 流解码 + 容器记录**全部符合原厂读取路径 —— 这比
  任何"我们的解析器能读自己"的自证强得多。

注意（来自知识库 S12 的坑）：
  · exe 只能在它最初所在的目录运行（目录绑定）
  · 对 stdin 敏感：必须 stdin/stdout/stderr 全 DEVNULL
  · 不信任 returncode，改为轮询输出文件是否出现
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


def run_official(src: str, dst: str, wait=25.0):
    """调原厂 exe 做 sdff->xml。返回 (是否产出, 文件大小, 耗时)。"""
    if os.path.exists(dst):
        os.remove(dst)
    notes = []
    for mode in ([], ["0"]):
        t0 = time.time()
        try:
            subprocess.run(
                [EXE, src, dst] + mode,
                cwd=EXE_DIR,                       # 必须在 exe 所在目录
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=wait,
            )
        except subprocess.TimeoutExpired:
            notes.append("超时")
        dt = time.time() - t0
        # 不信任 returncode，轮询输出
        for _ in range(20):
            if os.path.exists(dst) and os.path.getsize(dst) > 0:
                return True, os.path.getsize(dst), dt
            time.sleep(0.1)
        notes.append("mode=%s 无产出" % (mode or "默认"))
    return False, 0, 0.0, notes if False else (False, 0, 0.0)


def try_convert(src, dst):
    if os.path.exists(dst):
        os.remove(dst)
    for mode in ([], ["0"]):
        t0 = time.time()
        try:
            subprocess.run([EXE, src, dst] + mode, cwd=EXE_DIR,
                           stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=25)
        except subprocess.TimeoutExpired:
            return False, 0, "超时"
        for _ in range(30):
            if os.path.exists(dst) and os.path.getsize(dst) > 0:
                return True, os.path.getsize(dst), time.time() - t0
            time.sleep(0.1)
    return False, 0, "无产出"


def main():
    if not os.path.exists(EXE):
        print("找不到原厂 exe:", EXE)
        return 2

    gen = [f for f in os.listdir(os.path.join(TOOL, "ir"))
           if f.endswith(".ai_draft")]
    if not gen:
        print("没有导出产物，先跑 http_check.py")
        return 2

    print("原厂 exe:", EXE)
    print("测试文件:", len(gen), "个\n")
    print("%-28s %10s %10s %8s  %s"
          % ("文件", "生成大小", "转出 XML", "耗时", "结果"))
    print("-" * 78)

    ok = 0
    for f in sorted(gen):
        src = os.path.join(TOOL, "ir", f)
        # 原厂 exe 可能按扩展名判断，复制成 .pic 更稳
        tmp_src = os.path.join(HERE, ".official_in.pic")
        shutil.copyfile(src, tmp_src)
        dst = os.path.join(HERE, ".official_out.xml")
        got, size, dt = try_convert(tmp_src, dst)
        note = ""
        if not got:
            note = " (%s)" % dt
            dt = 0.0
        print("%-28s %10d %10d %7.1fs  %s%s"
              % (f[:28], os.path.getsize(src), size, dt,
                 "OK 原厂可读" if got else "FAIL 原厂读不了", note))
        if got:
            ok += 1
            # 抽查 XML 内容是否合理
            txt = open(dst, encoding="gbk", errors="replace").read()
            has_root = "<" in txt
            print("      XML %d B, 含元素: %s, 前 80 字符: %r"
                  % (len(txt), has_root, txt[:80].replace("\n", " ")))
        for p in (tmp_src, dst):
            if os.path.exists(p):
                os.remove(p)

    print("-" * 78)
    print("原厂可读: %d / %d" % (ok, len(gen)))
    if ok == len(gen):
        print()
        print("*** 全部通过：原厂解析器（与 VisualField 同一套 SDFFD.dll）能读取生成文件 ***")
    return 0 if ok == len(gen) else 1


if __name__ == "__main__":
    sys.exit(main())
