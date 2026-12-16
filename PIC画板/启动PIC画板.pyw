# -*- coding: utf-8 -*-
"""PIC 画板启动器：起 FastAPI 服务 + 打开窗口。

默认：pywebview 真原生窗口（WebView2 内核，无浏览器标签栏/地址栏），
窗口与服务同进程，关窗即停服务。pythonnet 走 .NET Framework（netfx）宿主；
若 netfx 不可用则回退 coreclr（需 Microsoft.WindowsDesktop.App，
配置见 pywebview.runtimeconfig.json）。

回退链：原生窗口不可用 → Edge/Chrome 应用模式窗口 → 普通浏览器标签页。

用法：
    双击 启动PIC画板.pyw
    python 启动PIC画板.pyw [--port 8100] [--edge-app] [--browser] [--no-browser]
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
# 依赖只认当前解释器，不再借用其他工具目录的 venv。
# 双击 .pyw 没有控制台，缺依赖时弹窗提示安装命令。
REQUIRED_DEPS = ("fastapi", "uvicorn")


def _missing_deps():
    import importlib.util
    return [m for m in REQUIRED_DEPS if importlib.util.find_spec(m) is None]


def _show_error(msg):
    print(msg)
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("PIC 画板 · 缺少依赖", msg)
        root.destroy()
    except Exception:
        pass


def _install_hint(missing):
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):
        exe = exe[: -len("pythonw.exe")] + "python.exe"
    return '"%s" -m pip install %s' % (exe, " ".join(missing))


def _ensure_deps():
    """检查依赖；缺则提示安装并退出。"""
    missing = _missing_deps()
    if not missing:
        return
    _show_error(
        "当前 Python 缺少依赖：" + "、".join(missing) + "\n\n"
        "解释器：\n" + sys.executable + "\n\n"
        "请在命令提示符里执行：\n" + _install_hint(missing) + "\n\n"
        "装完再双击启动。"
    )
    sys.exit(1)


def free_port(start=8100, tries=40):
    for p in range(start, start + tries):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise SystemExit("找不到可用端口")


def _app_browser_exe():
    """找可用于应用模式（--app）的浏览器可执行文件。"""
    local = os.environ.get("LOCALAPPDATA", "")
    cands = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.join(local, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(local, "Microsoft", "Edge", "Application", "msedge.exe"),
    ]
    return next((p for p in cands if p and os.path.exists(p)), "")


def open_edge_app(url):
    """Edge/Chrome 应用模式窗口：无标签栏/地址栏，独立 profile。"""
    exe = _app_browser_exe()
    if not exe:
        webbrowser.open(url)
        return None
    profile = os.path.join(HERE, ".app-profile")
    os.makedirs(profile, exist_ok=True)
    return subprocess.Popen([
        exe, "--app=" + url,
        "--window-size=1500,950",
        "--user-data-dir=" + profile,
        "--no-first-run", "--no-default-browser-check",
    ])


def _server_alive(host, port):
    try:
        with urllib.request.urlopen(
                "http://%s:%d/api/health" % (host, port), timeout=1.0) as r:
            return r.status == 200
    except Exception:
        return False


def _configure_pythonnet():
    """pythonnet 选 runtime：首选 netfx（.NET Framework 4.x），
    失败再用 coreclr（配置见 pywebview.runtimeconfig.json）。"""
    import pythonnet
    import clr_loader
    try:
        pythonnet.set_runtime(clr_loader.get_netfx())
        pythonnet.load()
        return
    except Exception as e:
        print("netfx 不可用，尝试 coreclr:", e)
    cfg = os.path.join(HERE, "pywebview.runtimeconfig.json")
    if not os.path.exists(cfg):
        raise RuntimeError("netfx 与 coreclr 均不可用")
    pythonnet.set_runtime(clr_loader.get_coreclr(runtime_config=cfg))
    pythonnet.load()
    # pywebview 的 winforms 直接 `from Microsoft.Win32 import SystemEvents`，
    # 不显式 AddReference；coreclr 下先把它和 System.Drawing 预加载进 CLR。
    import clr
    for asm in ("Microsoft.Win32.SystemEvents", "System.Drawing",
                 "System.Windows.Forms"):
        try:
            clr.AddReference(asm)
        except Exception:
            pass


def _start_server_thread(host, port):
    """后台线程跑 uvicorn（pythonw 无控制台，log_config=None）。"""
    import uvicorn
    config = uvicorn.Config("web.backend.main:app", host=host, port=port,
                            log_config=None)
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.1)
    return server, t


def open_native_window(url, host, port):
    """pywebview 真原生窗口；失败返回 False 让上层回退。"""
    try:
        _configure_pythonnet()
        import webview
    except Exception as e:
        print("pywebview 不可用:", e)
        return False
    own_server = False
    if not _server_alive(host, port):
        server, srv_thread = _start_server_thread(host, port)
        own_server = True
    else:
        server = None
        srv_thread = None
    try:
        # 尺寸交给系统最大化：pywebview 在 Windows 上把 width 当逻辑像素、
        # screens 报物理像素，自己算居中会算歪，窗口跑到屏幕外（右栏看不见）。
        webview.create_window("PIC 画板", url, width=1200, height=800,
                              min_size=(1024, 640), maximized=True)
        webview.start()
    except Exception as e:
        print("原生窗口启动失败:", e)
        if server is not None:
            server.should_exit = True
            srv_thread.join(timeout=5)   # 等端口释放，回退服务才能绑定
        return False
    if own_server and server is not None:
        server.should_exit = True
        srv_thread.join(timeout=5)
    return True


def main():
    _ensure_deps()

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-browser", action="store_true",
                    help="只起服务，不开任何窗口（测试用）")
    ap.add_argument("--edge-app", action="store_true",
                    help="用 Edge/Chrome 应用模式窗口，不用原生窗口")
    ap.add_argument("--browser", action="store_true",
                    help="强制普通浏览器标签页模式")
    ap.add_argument("--editor", action="store_true",
                    help="直接开单页编辑器，不进无限画布")
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()

    url_reuse = not args.port and _server_alive(args.host, 8100)

    def _url(port):
        path = "/" if args.editor else "/board"
        q = os.environ.get("PIC_BOARD_QUERY", "")   # 调试用，如 diag=1
        if q and not args.editor:
            path += ("&" if "?" in path else "?") + q
        return "http://%s:%d%s" % (args.host, port, path)

    if args.no_browser:
        port = args.port or free_port()
        os.chdir(HERE)
        sys.path.insert(0, HERE)
        import uvicorn
        uvicorn.run("web.backend.main:app", host=args.host, port=port,
                    log_level="info")
        return 0

    if args.browser:
        port = args.port or (8100 if url_reuse else free_port())
        url = _url(port)
        if not url_reuse:
            os.chdir(HERE)
            sys.path.insert(0, HERE)
            def _open():
                time.sleep(1.2)
                webbrowser.open(url)
            threading.Thread(target=_open, daemon=True).start()
            import uvicorn
            uvicorn.run("web.backend.main:app", host=args.host, port=port,
                        log_level="info")
        else:
            webbrowser.open(url)
        return 0

    if args.edge_app:
        port = args.port or (8100 if url_reuse else free_port())
        url = _url(port)
        if not url_reuse:
            os.chdir(HERE)
            sys.path.insert(0, HERE)
            server, _ = _start_server_thread(args.host, port)
            proc = open_edge_app(url)
            if proc is not None:
                proc.wait()
                server.should_exit = True
            else:
                while not server.should_exit:
                    time.sleep(0.5)
        else:
            open_edge_app(url)
        return 0

    # 默认：pywebview 原生窗口（无限画布）；失败回退 Edge 应用模式 → 标签页
    port = args.port or (8100 if url_reuse else free_port())
    url = _url(port)
    os.chdir(HERE)
    sys.path.insert(0, HERE)
    if open_native_window(url, args.host, port):
        return 0
    print("回退 Edge/Chrome 应用模式")
    server, _ = _start_server_thread(args.host, port)
    proc = open_edge_app(url)
    if proc is not None:
        proc.wait()
        server.should_exit = True
    else:
        webbrowser.open(url)
        while not server.should_exit:
            time.sleep(0.5)
    return 0


if __name__ == "__main__":
    sys.exit(main())