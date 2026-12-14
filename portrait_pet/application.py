import hashlib
import os
import sys
from tempfile import NamedTemporaryFile
from pathlib import Path
from subprocess import list2cmdline

from PySide6.QtCore import QEvent, QLockFile, QObject, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QSplashScreen

from portrait_pet import APP_NAME, VERSION
from portrait_pet.catalog import ASSETS
from portrait_pet.store import Library


class FirstPaint(QObject):
    def __init__(self, popup):
        super().__init__()
        self.popup = popup

    def eventFilter(self, widget, event):
        if event.type() == QEvent.Paint and self.popup is not None and widget.isVisible() and not widget.isMinimized():
            widget.removeEventFilter(self)
            # eventFilter runs before the actual paint. Dismiss on the following event-loop turn.
            QTimer.singleShot(0, self.popup.close)
            self.popup = None
            self.deleteLater()
        return False


def qt_startup_popup(dark):
    card = QPixmap(328, 104)
    card.fill(QColor("#302a25" if dark else "#f9f6f0"))
    with QPainter(card) as painter:
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(18, 25, 54, 54, QPixmap(str(ASSETS / "logo.png")))
        painter.setPen(QColor("#efe7dd" if dark else "#362921"))
        font = QFont(QApplication.font())
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(88, 44, APP_NAME)
        painter.setFont(QApplication.font())
        painter.drawText(88, 72, "正在启动…")
    splash = QSplashScreen(card, Qt.WindowStaysOnTopHint)
    splash.setAttribute(Qt.WA_ShowWithoutActivating)
    splash.setWindowTitle(APP_NAME + " · 正在启动")
    splash.show()
    splash.repaint()
    return splash


def workspace_icon():
    # Explorer can reopen this path when the WSL checkout is unavailable.
    contents = (ASSETS / "app.ico").read_bytes()
    root = Path(os.environ["LOCALAPPDATA"]) / "YingPetStudio" / "Shell"
    root.mkdir(parents=True, exist_ok=True)
    dest = root / ("app-" + hashlib.sha256(contents).hexdigest()[:16] + ".ico")
    if not dest.is_file():
        with NamedTemporaryFile(dir=root, delete=False) as stream:
            temp = Path(stream.name)
        try:
            temp.write_bytes(contents)
            temp.replace(dest)
        finally:
            temp.unlink(missing_ok=True)
    return dest


def refresh_taskbar_shortcuts(root, app_id, icon):
    # Explorer retains an implicit .lnk with its original icon across app upgrades.
    import pythoncom
    from win32com.propsys import propsys, pscon
    from win32com.shell import shell, shellcon

    implicit = (root / "ImplicitAppShortcuts").glob(f"*/{APP_NAME}.lnk")
    pinned = (root / "TaskBar").glob("*.lnk")
    for shortcut in (*implicit, *pinned):
        try:
            link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                              shell.IID_IShellLink)
            file = link.QueryInterface(pythoncom.IID_IPersistFile)
            file.Load(str(shortcut))
            store = link.QueryInterface(propsys.IID_IPropertyStore)
            if store.GetValue(pscon.PKEY_AppUserModel_ID).GetValue() != app_id:
                continue
            location, index = link.GetIconLocation()
            if index == 0 and Path(location) == icon:
                continue
            link.SetIconLocation(str(icon), 0)
            file.Save(str(shortcut), 1)
            shell.SHChangeNotify(shellcon.SHCNE_UPDATEITEM, shellcon.SHCNF_PATHW | shellcon.SHCNF_FLUSHNOWAIT,
                                 str(shortcut), None)
        except (OSError, pythoncom.com_error):
            continue


def taskbar_identity(folder):
    import pythoncom
    from win32com.propsys import propsys, pscon

    installed = getattr(sys, "frozen", False)
    app_id = "YingPetStudio.App" if installed else "YingPetStudio.Workspace"
    if installed:
        executable = str(Path(sys.executable).resolve())
        icon = Path(executable)
        args = [executable]
    else:
        icon = workspace_icon()
        args = [str(Path(sys.executable).with_name("pythonw.exe")), str(ASSETS.parent / "main.py")]
    pinned = Path(os.environ["APPDATA"]) / "Microsoft/Internet Explorer/Quick Launch/User Pinned"
    refresh_taskbar_shortcuts(pinned, app_id, icon)
    command = list2cmdline([*args, "--data-dir", str(folder.resolve())])
    properties = ((pscon.PKEY_AppUserModel_RelaunchCommand, command),
                  (pscon.PKEY_AppUserModel_RelaunchDisplayNameResource, APP_NAME),
                  (pscon.PKEY_AppUserModel_RelaunchIconResource, f"{icon},0"),
                  (pscon.PKEY_AppUserModel_ID, app_id))

    def apply(window):
        store = propsys.SHGetPropertyStoreForWindow(int(window.winId()), propsys.IID_IPropertyStore)
        for key, value in properties:
            store.SetValue(key, propsys.PROPVARIANTType(value, pythoncom.VT_LPWSTR))
        store.Commit()

    return apply


def main(folder, startup, dark, popup=None):
    workspace_window = sys.platform == "win32" and not getattr(sys, "frozen", False)
    if sys.platform == "win32":
        import ctypes
        app_id = "YingPetStudio.Workspace" if workspace_window else "YingPetStudio.App"
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("yingpet-studio")
    app.setOverrideCursor(Qt.ArrowCursor)
    app.setApplicationVersion(VERSION)
    app.setQuitOnLastWindowClosed(False)
    font = QFont("Microsoft YaHei UI" if sys.platform == "win32" else "Noto Sans CJK SC")
    font.setPointSizeF(10.5)
    app.setFont(font)
    app.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
    folder.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(str(folder.resolve()).casefold().encode()).hexdigest()[:16]
    server_name = f"YingPetStudio-{key}"
    lock = QLockFile(str(folder / "studio.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        if not startup:
            socket = QLocalSocket()
            socket.connectToServer(server_name)
            if socket.waitForConnected(1500):
                socket.write(b"show")
                socket.flush()
                socket.waitForBytesWritten(800)
        if popup is not None:
            popup.close()
        return 0
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    QLocalServer.removeServer(server_name)
    server.listen(server_name)

    if not startup and popup is None:
        popup = qt_startup_popup(dark)

    from portrait_pet.pet import DesktopPet

    library = Library(folder)
    active = library.lookup(library.settings.get("active_project"))
    studio = None
    ready = FirstPaint(popup) if popup is not None else None

    def open_studio():
        nonlocal studio
        if studio is None:
            # Defer the editor and its taskbar window until explicitly opened.
            from portrait_pet.studio import Studio
            studio = Studio(library, pet)
            pet.exit_app = studio.safe_quit
            if app.platformName() == "windows":
                studio.apply_taskbar_identity = taskbar_identity(folder)
                studio.apply_taskbar_identity(studio)
            if ready is not None:
                studio.installEventFilter(ready)
        studio.open()

    pet = DesktopPet(library, open_studio)

    def bring_forward():
        while server.hasPendingConnections():
            connection = server.nextPendingConnection()
            connection.disconnectFromServer()
            connection.deleteLater()
        open_studio()

    server.newConnection.connect(bring_forward)
    if startup:
        from portrait_pet.theme import apply_theme
        apply_theme(dark)
    if active:
        pet.start(active)
    if not startup:
        open_studio()
    elif pet.project is None:
        # An empty or unavailable library still needs an entry point and an
        # exit action, without opening a window on every Windows login.
        pet.tray.show()
    return app.exec()
