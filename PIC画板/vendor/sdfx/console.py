# -*- coding: utf-8 -*-
"""给 CLI 用的 UTF-8 输出包装（Windows 控制台默认 GBK 会乱码）。"""
import sys


def enable_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
