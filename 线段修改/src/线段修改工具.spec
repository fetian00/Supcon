# -*- mode: python ; coding: utf-8 -*-
"""线段修改工具 · PyInstaller 打包配置（onefile）

设计要点：
  · 入口 ``线段修改工具.pyw``；
  · ``sdff/`` 是纯 Python 包，正常参与静态分析即可（不用 datas）；
  · GUI 程序，`console=False`；
  · `runtime_tmpdir='.'`：解压到 exe 同目录，避免杀软拦截 %TEMP% 自解压；
  · `upx=False`：避免杀软误报。

构建：
    python -m PyInstaller --noconfirm --clean 线段修改工具.spec
产物：
    dist\\线段修改工具.exe
"""
from pathlib import Path

ROOT = Path(SPECPATH).resolve()          # noqa: F821 - SPECPATH 由 PyInstaller 注入

a = Analysis(
    [str(ROOT / "线段修改工具.pyw")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=["sdff", "sdff.container", "sdff.shapes"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 本工具只解析+改字段，用不到渲染/预览相关的大依赖
        "matplotlib", "numpy", "pandas", "scipy",
        "PIL", "PIL.Image", "PIL.ImageDraw", "PIL.ImageFont",
        "PyQt5", "PySide2", "PySide6", "wx",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="线段修改工具",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=".",
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
