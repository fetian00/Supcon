# -*- mode: python ; coding: utf-8 -*-
"""快速解析 · PyInstaller 打包配置（onefile）

设计要点：
  1. 入口是 ``一键解析.pyw``（项目根目录）；
  2. 源码目录 ``oneclick/`` 与 ``shared/sdff/`` 通过动态加载
     （``importlib`` + ``spec_from_file_location``）引入，PyInstaller 静态分析
     抓不到，必须用 ``datas`` 原样带上，运行时按文件路径加载；
  3. ``web/backend/`` 与 ``web/frontend/dist/`` 是本地服务与画布，同样需要带上；
  4. ``tkinterdnd2`` 的 ``tkdnd/`` 只保留 Windows x64 版本（省 ~1.5 MB）；
  5. ``runtime_tmpdir='.'``：解压到 exe 同目录的临时文件夹，
     避免杀软拦截 %TEMP% 自解压（历史踩坑 R13）。

构建：
    .venv\\Scripts\\python.exe -m PyInstaller --noconfirm 快速解析.spec
产物：
    dist\\快速解析.exe
"""
from pathlib import Path

import tkinterdnd2
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve()          # noqa: F821 - SPECPATH 由 PyInstaller 注入

# ---------------------------------------------------------------- 数据文件

datas = []

# 1) 动态加载的源码目录（作为数据带进去，运行时按路径 exec）
for rel in ("oneclick", "shared"):
    src = ROOT / rel
    if src.is_dir():
        for f in src.rglob("*.py*"):
            if "__pycache__" in f.parts:
                continue
            datas.append((str(f), str(f.parent.relative_to(ROOT))))

# 2) Web 后端 + 前端静态资源
web_backend = ROOT / "web" / "backend"
for f in web_backend.rglob("*.py"):
    if "__pycache__" not in f.parts:
        datas.append((str(f), "web/backend"))

web_dist = ROOT / "web" / "frontend" / "dist"
if web_dist.is_dir():
    for f in web_dist.rglob("*"):
        if f.is_file():
            datas.append((str(f), str(f.parent.relative_to(ROOT))))

# 3) tkinterdnd2 的 tkdnd 运行库：只保留 Windows x64
tkdnd_root = Path(tkinterdnd2.__file__).parent / "tkdnd"
KEEP_PLATFORMS = {"win-x64", "win-x64-tcl9"}
if tkdnd_root.is_dir():
    for plat in tkdnd_root.iterdir():
        if not plat.is_dir():
            continue
        if plat.name not in KEEP_PLATFORMS:
            continue
        for f in plat.iterdir():
            if f.is_file():
                datas.append((str(f), f"tkinterdnd2/tkdnd/{plat.name}"))

# ---------------------------------------------------------------- 分析

hiddenimports = [
    "tkinterdnd2",
    "tkinterdnd2.TkinterDnD",
    # Web 服务依赖（运行时按需 import，静态分析易漏）
    "uvicorn",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
]
hiddenimports += collect_submodules("fastapi")
hiddenimports += collect_submodules("starlette")

a = Analysis(
    [str(ROOT / "一键解析.pyw")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # tkinterdnd2 里其它平台的库已在 datas 阶段过滤；这里排除常见大包
        "matplotlib", "numpy", "pandas", "scipy", "PIL.ImageQt",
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
    name="快速解析",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                 # UPX 易被杀软误报，且对启动速度有负面影响
    upx_exclude=[],
    runtime_tmpdir=".",        # 解压到 exe 同目录，规避 %TEMP% 权限问题
    console=False,             # GUI 程序，不弹控制台
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
