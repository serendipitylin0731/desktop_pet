"""A modeless startup window that can paint while the main thread loads Qt."""
from pathlib import Path
from threading import Event, Thread

import win32api
import win32con as wc
import win32gui as gui

from . import APP_NAME


class StartupPopup:
    def __init__(self, dark):
        self.dark = dark
        self.hwnd = None
        self.ready = Event()
        self.thread = Thread(target=self._run, name="StartupPopup", daemon=True)

    def show(self):
        self.thread.start()
        self.ready.wait()
        return self.hwnd is not None

    def close(self):
        hwnd = self.hwnd
        if hwnd is not None:
            try:
                gui.PostMessage(hwnd, wc.WM_CLOSE, 0, 0)
            except gui.error:
                pass
        self.thread.join()

    def _run(self):
        try:
            self._display()
        except (OSError, gui.error):
            # The workbench can still open with its Qt splash.
            pass
        finally:
            self.ready.set()

    def _display(self):
        import ctypes

        # Set DPI awareness on this thread only. Qt manages its own UI thread.
        ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        bg = win32api.RGB(48, 42, 37) if self.dark else win32api.RGB(249, 246, 240)
        ink = win32api.RGB(245, 233, 219) if self.dark else win32api.RGB(54, 41, 33)
        accent = win32api.RGB(224, 161, 125) if self.dark else win32api.RGB(150, 68, 43)
        style = wc.WS_CHILD | wc.WS_VISIBLE
        brush = icon = hwnd = title_font = None
        try:
            brush = gui.CreateSolidBrush(bg)
            # Dialog units scale using the user's DPI and the specified font.
            layout = [
                [APP_NAME + " · 正在启动", (0, 0, 164, 54), wc.WS_POPUP | wc.DS_CENTER | wc.DS_SETFONT,
                 wc.WS_EX_TOOLWINDOW | wc.WS_EX_NOACTIVATE | wc.WS_EX_TOPMOST, (10, "Microsoft YaHei UI")],
                ["Static", "", 10, (12, 10, 31, 31), style | wc.SS_ICON],
                ["Static", APP_NAME, 11, (50, 9, 106, 15), style],
                ["Static", "正在启动…", 12, (50, 26, 108, 15), style],
                ["msctls_progress32", "", 13, (0, 51, 164, 3), style | 0x08],  # PBS_MARQUEE
            ]

            def colors(hwnd, msg, dc, child):
                gui.SetBkColor(dc, bg)
                gui.SetTextColor(dc, accent if gui.GetDlgCtrlID(child) == 12 else ink)
                return brush

            def destroyed(hwnd, msg, wp, lp):
                self.hwnd = None
                gui.PostQuitMessage(0)
                return True

            def dismiss(hwnd, *_):
                gui.DestroyWindow(hwnd)
                return True

            gui.InitCommonControls()
            handlers = {wc.WM_CTLCOLORDLG: lambda *_: brush, wc.WM_CTLCOLORSTATIC: colors,
                        wc.WM_DESTROY: destroyed, wc.WM_CLOSE: dismiss}
            hwnd = gui.CreateDialogIndirect(win32api.GetModuleHandle(None), layout, 0, handlers)
            left, top, right, bottom = gui.GetClientRect(gui.GetDlgItem(hwnd, 10))
            icon_path = Path(__file__).resolve().parents[1] / "assets" / "app.ico"
            side = min(right - left, bottom - top)
            icon = gui.LoadImage(0, str(icon_path), wc.IMAGE_ICON, side, side, wc.LR_LOADFROMFILE)
            gui.SendMessage(gui.GetDlgItem(hwnd, 10), wc.STM_SETICON, icon, 0)
            font = gui.LOGFONT()
            font.lfFaceName = "Microsoft YaHei UI"
            font.lfHeight = -round(side * .32)
            font.lfWeight = 600
            title_font = gui.CreateFontIndirect(font)
            gui.SendMessage(gui.GetDlgItem(hwnd, 11), wc.WM_SETFONT, title_font, 0)
            bar = gui.GetDlgItem(hwnd, 13)
            ctypes.windll.uxtheme.SetWindowTheme(ctypes.c_void_p(bar), "", "")
            gui.SendMessage(bar, 0x2001, 0, bg)                   # PBM_SETBKCOLOR
            gui.SendMessage(bar, wc.WM_USER + 9, 0, accent)        # PBM_SETBARCOLOR
            gui.SendMessage(bar, wc.WM_USER + 10, 1, 36)          # PBM_SETMARQUEE
            gui.ShowWindow(hwnd, wc.SW_SHOWNOACTIVATE)
            gui.UpdateWindow(hwnd)
            self.hwnd = hwnd
            self.ready.set()
            gui.PumpMessages()
        finally:
            if hwnd and gui.IsWindow(hwnd):
                gui.DestroyWindow(hwnd)
            if title_font:
                gui.DeleteObject(title_font)
            if icon:
                gui.DestroyIcon(icon)
            if brush:
                gui.DeleteObject(brush)
