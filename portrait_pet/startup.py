import subprocess
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "YingPetStudio"


def startup_command(folder):
    if getattr(sys, "frozen", False):
        args = [sys.executable]
    else:
        args = [str(Path(sys.executable).with_name("pythonw.exe")),
                str(Path(__file__).resolve().parents[1] / "main.py")]
    return subprocess.list2cmdline([*args, "--startup", "--data-dir", str(folder.resolve())])


def enabled():
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return bool(winreg.QueryValueEx(key, VALUE)[0])
    except FileNotFoundError:
        return False


def configure(folder, checked):
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if checked:
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, startup_command(folder))
        else:
            try:
                winreg.DeleteValue(key, VALUE)
            except FileNotFoundError:
                pass
