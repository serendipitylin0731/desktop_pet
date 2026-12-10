import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from portrait_pet import windows_host


class WindowsHostTest(unittest.TestCase):
    def test_launch_routes_workspace_and_existing_library_to_windows(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "checkout"
            python = root.with_name("checkout.local") / "venv-win/Scripts/pythonw.exe"
            python.parent.mkdir(parents=True)
            python.touch()
            legacy = root / ".venv-win/Scripts/pythonw.exe"
            legacy.parent.mkdir(parents=True)
            legacy.touch()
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
