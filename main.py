import argparse
import asyncio
import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from aiohttp import web

from app.config import Storage, get_app_data_dir, get_resource_path
from app.server import AppServer, find_free_port


class WindowController:
    def __init__(self):
        self.window = None
        self.pip_active = False
        self._saved = None

    def attach(self, window):
        self.window = window

    def is_ready(self) -> bool:
        return self.window is not None and getattr(self.window, "native", None) is not None

    def set_pip(self, enabled: bool) -> bool:
        form = getattr(self.window, "native", None) if self.window else None
        if form is None:
            return False
        try:
            import System.Windows.Forms as WinForms
            from System import Func, Object
            from System.Drawing import Rectangle, Size

            def _apply():
                scale = float(getattr(form, "_scale", 1.0) or 1.0)
                hwnd = form.Handle.ToInt64()
                u32 = ctypes.windll.user32
                u32.SetWindowPos.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_uint,
                ]
                if enabled:
                    if not self.pip_active:
                        self._saved = {
                            "state": form.WindowState,
                            "bounds": (
                                form.RestoreBounds.X if form.WindowState != WinForms.FormWindowState.Normal else form.Left,
                                form.RestoreBounds.Y if form.WindowState != WinForms.FormWindowState.Normal else form.Top,
                                form.RestoreBounds.Width if form.WindowState != WinForms.FormWindowState.Normal else form.Width,
                                form.RestoreBounds.Height if form.WindowState != WinForms.FormWindowState.Normal else form.Height,
                            ),
                            "min_size": (form.MinimumSize.Width, form.MinimumSize.Height),
                        }
                    if form.WindowState != WinForms.FormWindowState.Normal:
                        form.WindowState = WinForms.FormWindowState.Normal
                    wa = WinForms.Screen.FromControl(form).WorkingArea
                    pw = int(520 * scale)
                    ph = int(322 * scale)
                    margin = int(20 * scale)
                    px = max(wa.Left, wa.Right - pw - margin)
                    py = max(wa.Top, wa.Bottom - ph - margin)
                    form.MinimumSize = Size(int(320 * scale), int(196 * scale))
                    form.TopMost = True
                    form.Bounds = Rectangle(px, py, pw, ph)
                    u32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1), px, py, pw, ph, 0x0040)
                    self.window.on_top = True
                    self.pip_active = True
                else:
                    form.TopMost = False
                    self.window.on_top = False
                    u32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-2), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
                    if self._saved:
                        mw, mh = self._saved["min_size"]
                        form.MinimumSize = Size(mw, mh)
                        bx, by, bw, bh = self._saved["bounds"]
                        form.Bounds = Rectangle(bx, by, bw, bh)
                        if self._saved["state"] == WinForms.FormWindowState.Maximized:
                            form.WindowState = WinForms.FormWindowState.Maximized
                        self._saved = None
                    self.pip_active = False
                return True

            if form.InvokeRequired:
                return bool(form.Invoke(Func[Object](_apply)))
            return bool(_apply())
        except Exception as e:
            print(f"PiP error: {e}", file=sys.stderr)
            return False


class ServerThread(threading.Thread):
    def __init__(self, port: int, window_controller: WindowController = None):
        super().__init__(daemon=True)
        self.port = port
        self.window_controller = window_controller
        self.loop = None
        self._stop_event = None
        self.error = None

    def run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self._stop_event = asyncio.Event()
        try:
            self.loop.run_until_complete(self._serve())
        except Exception as e:
            self.error = e
        finally:
            self.loop.close()

    async def _serve(self):
        server = AppServer(window_controller=self.window_controller)
        runner = web.AppRunner(server.app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", self.port)
        await site.start()
        await self._stop_event.wait()
        await runner.cleanup()

    def stop(self):
        if self.loop and self._stop_event and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._stop_event.set)


def wait_for_server(port: int, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/api/health"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.monotonic() < deadline:
        try:
            with opener.open(url, timeout=1.0) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def open_chromium_app_window(url: str) -> bool:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        shutil.which("msedge") or "",
        shutil.which("chrome") or "",
    ]
    for exe in candidates:
        if exe and os.path.isfile(exe):
            subprocess.Popen([exe, f"--app={url}", "--window-size=1360,860"])
            return True
    webbrowser.open(url)
    return False


def _patch_webview2_args():
    try:
        import webview.platforms.edgechromium as ec

        orig_ready = ec.EdgeChrome.on_webview_ready
        extra = (
            "--disable-features=ElasticOverscroll,SkiaGraphite "
            "--disable-extensions --disable-background-networking "
            "--disable-component-update --disable-sync "
            "--js-flags=--max-old-space-size=192"
        )

        class _ReadyHook:
            def __get__(self, obj, objtype=None):
                if obj is not None and not getattr(obj, "_args_patched", False):
                    obj._args_patched = True
                    try:
                        obj.webview.CreationProperties.AdditionalBrowserArguments = extra
                    except Exception:
                        pass
                return orig_ready.__get__(obj, objtype)

        ec.EdgeChrome.on_webview_ready = _ReadyHook()
    except Exception:
        pass


def _set_windows_app_id(app_id: str):
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        except Exception:
            pass


def launch_desktop(url: str, window_controller: WindowController, force_browser: bool = False):
    _set_windows_app_id("TitleDownloader.App.1")
    if not force_browser:
        try:
            import webview

            _patch_webview2_args()
            cache_dir = get_app_data_dir() / "webview_cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            icon_path = get_resource_path("app", "assets", "icon.ico")
            icon_arg = str(icon_path) if icon_path.is_file() else None
            theme_mode = Storage().get_settings().get("theme_mode", "dark")
            init_bg = "#f4f6fb" if theme_mode == "light" else "#0b0e17"
            win = webview.create_window(
                "TitleDownloader",
                url,
                width=1380,
                height=860,
                min_size=(960, 640),
                background_color=init_bg,
            )
            window_controller.attach(win)
            webview.start(
                gui="edgechromium",
                private_mode=False,
                storage_path=str(cache_dir),
                icon=icon_arg,
            )
            return
        except Exception as e:
            print(f"WebView2 fallback: {e}", file=sys.stderr)

    open_chromium_app_window(url)
    print(f"TitleDownloader running at {url}")
    print("Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


def main():
    parser = argparse.ArgumentParser(prog="TitleDownloader")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--server-only", action="store_true")
    args = parser.parse_args()

    port = args.port if args.port > 0 else find_free_port(18765)
    wc = WindowController()
    srv = ServerThread(port, window_controller=wc)
    srv.start()

    if not wait_for_server(port):
        if srv.error:
            raise srv.error
        raise RuntimeError("Failed to start local server")

    url = f"http://127.0.0.1:{port}"
    try:
        if args.server_only:
            print(f"Server ready at {url}", flush=True)
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                pass
        else:
            launch_desktop(url, window_controller=wc, force_browser=args.browser)
    finally:
        srv.stop()
        srv.join(timeout=3)


if __name__ == "__main__":
    main()
