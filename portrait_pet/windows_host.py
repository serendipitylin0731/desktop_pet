import os
import subprocess
import sys
from pathlib import Path

from .store import data_directory


def launch_from_wsl():
    workspace = Path(__file__).resolve().parents[1]
    external_env = workspace.with_name(workspace.name + ".local") / "venv-win"
    for folder in (external_env, workspace / ".venv-win", workspace / ".venv"):
        python = folder / "Scripts" / "pythonw.exe"
        if python.is_file():
            break
    else:
        print(f"请按 README「在当前工作区启动」配置 Windows Python 环境：{external_env}", file=sys.stderr)
        return 1

    # The host process opens the same library as the original Linux workbench.
    env = os.environ.copy()
    env["YINGPET_DATA_DIR"] = str(data_directory().resolve())
    env["QT_QPA_PLATFORM"] = "windows"
    forward = {"YINGPET_DATA_DIR": "pw", "QT_QPA_PLATFORM": "w"}
    for name in ("ARK_API_KEY", "DOUBAO_API", "DOUBAO_MODEL"):
        if env.get(name):
            forward[name] = "w"
    inherited = [item for item in env.get("WSLENV", "").split(":")
                 if item and item.split("/", 1)[0] not in forward]
    env["WSLENV"] = ":".join(inherited + [f"{name}/{flags}" for name, flags in forward.items()])
    try:
        entry = subprocess.check_output(["wslpath", "-w", str(workspace / "main.py")], text=True).rstrip("\n")
        return subprocess.run([str(python.resolve()), entry, *sys.argv[1:]], env=env).returncode
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"无法从 WSL 启动 Windows 窗口。请检查 Windows 互操作是否可用。{error}", file=sys.stderr)
        return 1
