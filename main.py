import hashlib
import os
import sys
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtGui import QFont, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from portrait_pet import VERSION
from portrait_pet.catalog import ASSETS
from portrait_pet.pet import DesktopPet
from portrait_pet.store import Library, data_directory
from portrait_pet.studio import Studio


DESKTOP_ID = "yingpet-studio"


def configure_wslg():
    if not (os.environ.get("WSL_DISTRO_NAME") and os.environ.get("WAYLAND_DISPLAY")):
        return
    os.environ.setdefault("QT_QPA_PLATFORM", "wayland")
    applications = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "applications"
    entry = applications / f"{DESKTOP_ID}.desktop"

    def exec_arg(path):
        value = str(path).replace("%", "%%")
        for character in ('\\', '"', '`', '$'):
            value = value.replace(character, '\\' + character)
        return '"' + value.replace('\\', '\\\\') + '"'

    launcher = (f"[Desktop Entry]\nType=Application\nName=映宠工坊\n"
                f"Exec={exec_arg(sys.executable)} {exec_arg(Path(__file__).resolve())}\n"
                f"Icon={ASSETS / 'logo.png'}\nTerminal=false\nCategories=Graphics;\n")
    try:
        applications.mkdir(parents=True, exist_ok=True)
        if not entry.exists() or entry.read_text(encoding="utf-8") != launcher:
            entry.write_text(launcher, encoding="utf-8")
    except OSError:
        pass


def main():
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("YingPetStudio.App")
    elif sys.platform.startswith("linux"):
        configure_wslg()
    app = QApplication(sys.argv)
    app.setApplicationName("映宠工坊")
    app.setDesktopFileName(DESKTOP_ID)
    app.setApplicationVersion(VERSION)
    app.setQuitOnLastWindowClosed(False)
    app.setFont(QFont("Microsoft YaHei UI" if sys.platform == "win32" else "Noto Sans CJK SC", 11))
    app.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
    stylesheet = (ASSETS.parent / "portrait_pet" / "style.qss").read_text(encoding="utf-8")
    app.setStyleSheet(stylesheet.replace("@ASSETS@", ASSETS.as_posix()))
    folder = data_directory()
    folder.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(str(folder.resolve()).casefold().encode()).hexdigest()[:16]
    server_name = f"YingPetStudio-{key}"
    startup = "--startup" in sys.argv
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


if __name__ == "__main__":
    sys.exit(main())
