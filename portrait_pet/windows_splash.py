"""Show the native startup window before importing Qt on the same UI thread."""
import ctypes
from pathlib import Path

import win32api
import win32con as wc
import win32gui as gui

from . import APP_NAME


class StartupPopup:
    def __init__(self, dark):
        self.dark = dark
        self.hwnd = None
        self.brush = self.icon = self.title_font = None

    def show(self):
        dpi_context = ctypes.windll.user32.SetThreadDpiAwarenessContext
        dpi_context.argtypes = [ctypes.c_void_p]
        dpi_context.restype = ctypes.c_void_p
        previous = dpi_context(-4)
        try:
            self._display()
        except (OSError, gui.error):
            self.close()
            return False
        finally:
            if previous:
                dpi_context(previous)
        return True

    def close(self):
        if self.hwnd and gui.IsWindow(self.hwnd):
            gui.DestroyWindow(self.hwnd)
        self.hwnd = None
        if self.title_font:
            gui.DeleteObject(self.title_font)
            self.title_font = None
        if self.icon:
            gui.DestroyIcon(self.icon)
            self.icon = None
        if self.brush:
            gui.DeleteObject(self.brush)
            self.brush = None

    def _display(self):
        bg = win32api.RGB(48, 42, 37) if self.dark else win32api.RGB(249, 246, 240)
        ink = win32api.RGB(245, 233, 219) if self.dark else win32api.RGB(54, 41, 33)
        accent = win32api.RGB(224, 161, 125) if self.dark else win32api.RGB(150, 68, 43)
        style = wc.WS_CHILD | wc.WS_VISIBLE
        self.brush = gui.CreateSolidBrush(bg)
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
            return self.brush

        def destroyed(hwnd, msg, wp, lp):
            self.hwnd = None
            return True

        def dismiss(hwnd, *_):
            gui.DestroyWindow(hwnd)
            return True

        gui.InitCommonControls()
        handlers = {wc.WM_CTLCOLORDLG: lambda *_: self.brush, wc.WM_CTLCOLORSTATIC: colors,
                    wc.WM_DESTROY: destroyed, wc.WM_CLOSE: dismiss}
        hwnd = self.hwnd = gui.CreateDialogIndirect(win32api.GetModuleHandle(None), layout, 0, handlers)
        left, top, right, bottom = gui.GetClientRect(gui.GetDlgItem(hwnd, 10))
        icon_path = Path(__file__).resolve().parents[1] / "assets" / "app.ico"
        side = min(right - left, bottom - top)
        self.icon = gui.LoadImage(0, str(icon_path), wc.IMAGE_ICON, side, side, wc.LR_LOADFROMFILE)
        gui.SendMessage(gui.GetDlgItem(hwnd, 10), wc.STM_SETICON, self.icon, 0)
        font = gui.LOGFONT()
        font.lfFaceName = "Microsoft YaHei UI"
        font.lfHeight = -round(side * .32)
        font.lfWeight = 600
        self.title_font = gui.CreateFontIndirect(font)
        gui.SendMessage(gui.GetDlgItem(hwnd, 11), wc.WM_SETFONT, self.title_font, 0)
        bar = gui.GetDlgItem(hwnd, 13)
        ctypes.windll.uxtheme.SetWindowTheme(ctypes.c_void_p(bar), "", "")
        gui.SendMessage(bar, 0x2001, 0, bg)                   # PBM_SETBKCOLOR
        gui.SendMessage(bar, wc.WM_USER + 9, 0, accent)        # PBM_SETBARCOLOR
        gui.SendMessage(bar, wc.WM_USER + 10, 1, 36)          # PBM_SETMARQUEE
        gui.ShowWindow(hwnd, wc.SW_SHOWNOACTIVATE)
        gui.UpdateWindow(hwnd)
