# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['模板处理工具.pyw'],
    pathex=[],
    binaries=[],
    datas=[],
    # sdfx 通过 ``from sdfx import container as sdfx_container`` 动态风格导入，
    # PyInstaller 的静态分析可能漏掉子模块，显式声明避免打包后导出 XML 报缺模块。
    hiddenimports=[
        'sdfx',
        'sdfx.container',
        'sdfx.xml_writer',
        'sdfx.json_writer',
        'sdfx.ole2',
        'sdfx.console',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name='模板处理工具',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir='.',  # 解压到启动时工作目录下的 temp\（双击 exe 即 exe 所在文件夹），不再依赖系统 %TEMP%
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
