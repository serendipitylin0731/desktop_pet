import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from portrait_pet import windows_host


class WindowsHostTest(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows launch popup")
    def test_launch_popup_is_visible_before_workbench_and_closed_on_failure(self):
        import main
        import win32api
        import win32con
        import win32gui
        import win32process
        from portrait_pet import APP_NAME

        handles = []
        def fail_loading(folder, startup, dark, popup):
            self.assertTrue(dark)
            hwnd = popup.hwnd
            handles.append(hwnd)
            self.assertEqual(win32process.GetWindowThreadProcessId(hwnd)[0], win32api.GetCurrentThreadId())
            self.assertTrue(win32gui.IsWindowVisible(hwnd))
            self.assertIn("正在启动", win32gui.GetWindowText(hwnd))
            self.assertEqual(win32gui.GetDlgItemText(hwnd, 11), APP_NAME)
            self.assertTrue(win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_NOACTIVATE)
            raise RuntimeError("test interrupted startup")

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "settings.json").write_text('{"theme":"dark"}')
            with patch.object(sys, "argv", ["main.py", "--data-dir", tmp]), \
                    patch("portrait_pet.application.main", side_effect=fail_loading):
                with self.assertRaisesRegex(RuntimeError, "interrupted startup"):
                    main.main()
        self.assertFalse(win32gui.IsWindow(handles[0]))

    @unittest.skipUnless(sys.platform == "win32", "Windows Shell shortcuts")
    def test_repairs_only_our_pinned_and_implicit_shortcuts(self):
        import pythoncom
        from win32com.propsys import propsys, pscon
        from win32com.shell import shell
        from portrait_pet import APP_NAME
        from portrait_pet.application import refresh_taskbar_shortcuts, workspace_icon

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
            root = Path(tmp)
            icon = workspace_icon()
            app_id = "YingPetStudio.Workspace"
            other_icon = str(root / "old.ico")
            for parent, name, identity in (("TaskBar", "pinned", app_id), ("ImplicitAppShortcuts/group", APP_NAME, app_id),
                                           ("TaskBar", "other", "Other.App")):
                path = root / parent / (name + ".lnk")
                path.parent.mkdir(parents=True, exist_ok=True)
                link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                                  shell.IID_IShellLink)
                link.SetPath(sys.executable)
                link.SetArguments("keep-original-arguments")
                link.SetIconLocation(other_icon, 0)
                store = link.QueryInterface(propsys.IID_IPropertyStore)
                store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(identity, pythoncom.VT_LPWSTR))
                store.Commit()
                link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(path), 0)
            refresh_taskbar_shortcuts(root, app_id, icon)
            for path in root.rglob("*.lnk"):
                link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
                self.assertEqual(link.GetIconLocation(), (other_icon if path.stem == "other" else str(icon), 0))
                self.assertEqual(link.GetArguments(), "keep-original-arguments")

    @unittest.skipUnless(sys.platform == "win32", "Windows startup registration")
    def test_startup_registry_round_trip(self):
        import winreg
        from uuid import uuid4
        from portrait_pet import startup
        name = "Software\\YingPetStudio-test-" + uuid4().hex
        with patch.object(startup, "RUN_KEY", name), tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "宠物 素材库"
            try:
                self.assertFalse(startup.enabled())
                startup.configure(folder, True)
                self.assertTrue(startup.enabled())
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, name) as key:
                    value = winreg.QueryValueEx(key, startup.VALUE)[0]
                self.assertIn("--startup", value)
                self.assertIn(str(folder), value)
                startup.configure(folder, False)
                self.assertFalse(startup.enabled())
            finally:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, name)

    def test_launch_routes_workspace_and_existing_library_to_windows(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "checkout"
            python = root / ".venv-win/Scripts/pythonw.exe"
            python.parent.mkdir(parents=True)
            python.touch()
            library = root / "桌宠 素材"
            env = {"YINGPET_DATA_DIR": str(library), "DOUBAO_API": "fixture",
                   "WSLENV": "EXAMPLE/u:YINGPET_DATA_DIR/u:DOUBAO_API/w", "QT_QPA_PLATFORM": "wayland"}
            with patch.object(windows_host, "__file__", str(root / "portrait_pet/windows_host.py")), \
                    patch.dict(os.environ, env, clear=True), patch.object(sys, "argv", ["main.py", "--startup"]), \
                    patch.object(windows_host.subprocess, "check_output", return_value="D:\\示例\\main.py\n"), \
                    patch.object(windows_host.subprocess, "run") as run:
                run.return_value.returncode = 7
                self.assertEqual(windows_host.launch_from_wsl(), 7)
            args = run.call_args.args[0]
            self.assertEqual(args, [str(python.resolve()), "D:\\示例\\main.py", "--startup"])
            forwarded = run.call_args.kwargs["env"]
            self.assertEqual(forwarded["YINGPET_DATA_DIR"], str(library.resolve()))
            self.assertEqual(forwarded["QT_QPA_PLATFORM"], "windows")
            self.assertCountEqual(forwarded["WSLENV"].split(":"),
                                  ["EXAMPLE/u", "YINGPET_DATA_DIR/pw", "DOUBAO_API/w", "QT_QPA_PLATFORM/w"])
