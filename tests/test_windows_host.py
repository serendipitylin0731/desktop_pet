import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from portrait_pet import windows_host


class WindowsHostTest(unittest.TestCase):
    def test_native_splash_is_skipped_on_login_and_when_reopening(self):
        import main

        with tempfile.TemporaryDirectory() as tmp:
            splash = Mock()
            with patch.object(main, "sys", platform="win32"), \
                    patch.object(sys, "argv", ["main.py", "--startup", "--data-dir", tmp]), \
                    patch.dict(sys.modules, {"portrait_pet.windows_splash": splash}), \
                    patch("portrait_pet.application.main", return_value=0) as run:
                self.assertEqual(main.main(), 0)
                run.assert_called_once_with(Path(tmp), True, False, None)
                (Path(tmp) / "studio.lock").touch()
                sys.argv.remove("--startup")
                self.assertEqual(main.main(), 0)
                run.assert_called_with(Path(tmp), False, False, None)
                splash.StartupPopup.assert_not_called()

    def test_login_waits_for_an_explicit_request_before_creating_editor(self):
        from portrait_pet import application
        from portrait_pet.store import Library

        # Keep a real GUI context for Qt's icon loader and local server,
        # while replacing the blocking application event loop below.
        app = application.QApplication.instance() or application.QApplication([])
        for state in ("active", "no portrait", "empty"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                library = Library(folder)
                if state != "empty":
                    library.set("active_project", library.create("测试桌宠").id)
                with patch.object(application, "QApplication") as qt, \
                        patch.object(application, "taskbar_identity") as identity, \
                        patch.object(application, "qt_startup_popup") as splash, \
                        patch("portrait_pet.theme.apply_theme"), \
                        patch("portrait_pet.pet.DesktopPet") as desktop, \
                        patch("portrait_pet.studio.Studio") as editor:
                    pet = desktop.return_value
                    pet.project = None

                    def restore(project):
                        if state == "active":
                            pet.project = project
                        return pet.project is not None

                    pet.start.side_effect = restore
                    qt.return_value.platformName.return_value = app.platformName()
                    application.main(folder, True, False)
                    splash.assert_not_called()
                    identity.assert_not_called()
                    editor.assert_not_called()
                    if state == "empty":
                        pet.start.assert_not_called()
                    else:
                        pet.start.assert_called_once()
                    if state != "active":
                        pet.tray.show.assert_called_once()
                    open_studio = desktop.call_args.args[1]
                    open_studio()
                    open_studio()
                    editor.assert_called_once()
                    self.assertEqual(editor.return_value.open.call_count, 2)
                    self.assertEqual(pet.exit_app, editor.return_value.safe_quit)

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
