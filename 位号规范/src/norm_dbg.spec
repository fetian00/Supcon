# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_all
HERE = os.path.abspath(SPECPATH)
DATAS = [(os.path.join(HERE, "fixture.pic"), "."), (os.path.join(HERE, "..", "README.md"), ".")]
HIDDEN = ["tag_norm", "sdf_writer", "tkinter", "tkinter.filedialog", "tkinter.messagebox"]
dnd_datas, dnd_bins, dnd_hidden = collect_all("tkinterdnd2")
a = Analysis(["norm_gui.pyw"], pathex=[HERE], binaries=dnd_bins,
    datas=DATAS + dnd_datas, hiddenimports=HIDDEN + dnd_hidden,
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=["numpy","pandas","matplotlib","scipy","PIL","openpyxl","lxml","pytest","setuptools","pip"],
    win_no_prefer_redirects=False, win_private_assemblies=False, cipher=None, noarchive=False)
pyz = PYZ(a.pure, a.zipped_data, cipher=None)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="位号规范化-dbg",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=True)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=False, name="位号规范化-dbg")

