import argparse
import hashlib
import sys
from pathlib import Path
from subprocess import list2cmdline

from PySide6.QtCore import QLockFile, Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from portrait_pet import APP_NAME, VERSION
from portrait_pet.catalog import ASSETS
from portrait_pet.pet import DesktopPet
from portrait_pet.store import Library, data_directory
from portrait_pet.studio import Studio


def set_workspace_taskbar_identity(window, folder):
    import pythoncom
    from win32com.propsys import propsys, pscon

    python = Path(sys.executable).with_name("pythonw.exe")
    command = list2cmdline([str(python), str(ASSETS.parent / "main.py"), "--data-dir", str(folder.resolve())])
    store = propsys.SHGetPropertyStoreForWindow(int(window.winId()), propsys.IID_IPropertyStore)
    # Set the ID last so Explorer refreshes the label, icon and pin target together.
    for key, value in ((pscon.PKEY_AppUserModel_RelaunchCommand, command),
                       (pscon.PKEY_AppUserModel_RelaunchDisplayNameResource, APP_NAME),
                       (pscon.PKEY_AppUserModel_RelaunchIconResource, f"{ASSETS / 'app.ico'},0"),
                       (pscon.PKEY_AppUserModel_ID, "YingPetStudio.Workspace")):
        store.SetValue(key, propsys.PROPVARIANTType(value, pythoncom.VT_LPWSTR))
    store.Commit()


def main():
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
    stylesheet = (ASSETS.parent / "portrait_pet" / "style.qss").read_text(encoding="utf-8")
    app.setStyleSheet(stylesheet.replace("@ASSETS@", ASSETS.as_posix()))
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--data-dir", type=Path, default=data_directory())
    parser.add_argument("--startup", action="store_true")
    options, _ = parser.parse_known_args(app.arguments()[1:])
    folder = options.data_dir
    folder.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(str(folder.resolve()).casefold().encode()).hexdigest()[:16]
    server_name = f"YingPetStudio-{key}"
    startup = options.startup
    lock = QLockFile(str(folder / "studio.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(1500):
        if not startup:
            socket = QLocalSocket()
            socket.connectToServer(server_name)
            if socket.waitForConnected(1500):
                socket.write(b"show")
                socket.flush()
                socket.waitForBytesWritten(800)
        return 0
    library = Library(folder)
    active = library.lookup(library.settings.get("active_project"))
    if startup and not (active and active.approved):
        return 0
    pet = DesktopPet(library, lambda: studio.open())
    studio = Studio(library, pet)
    if workspace_window and app.platformName() == "windows":
        set_workspace_taskbar_identity(studio, folder)
    pet.exit_app = studio.safe_quit
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    QLocalServer.removeServer(server_name)
    server.listen(server_name)

    def bring_forward():
        while server.hasPendingConnections():
            connection = server.nextPendingConnection()
            connection.disconnectFromServer()
            connection.deleteLater()
        studio.open()

    server.newConnection.connect(bring_forward)
    if active:
        pet.start(active)
    if startup:
        studio.showMinimized()
    else:
        studio.open()
    return app.exec()
