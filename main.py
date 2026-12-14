import os
import sys


def main():
    if sys.platform.startswith("linux") and (
        os.environ.get("WSL_DISTRO_NAME") or "microsoft" in os.uname().release.lower()
    ):
        from portrait_pet.windows_host import launch_from_wsl
        return launch_from_wsl()

    import argparse
    from pathlib import Path
    from portrait_pet.store import data_directory, read_json

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--data-dir", type=Path, default=data_directory())
    parser.add_argument("--startup", action="store_true")
    options, _ = parser.parse_known_args()
    dark = read_json(options.data_dir / "settings.json").get("theme") == "dark"
    popup = None
    # Background logins and requests to reopen the running workbench must
    # never paint the native splash, even before Qt has finished importing.
    if sys.platform == "win32" and not options.startup and not (options.data_dir / "studio.lock").exists():
        from portrait_pet.windows_splash import StartupPopup
        popup = StartupPopup(dark)
        if not popup.show():
            popup.close()
            popup = None
    try:
        from portrait_pet.application import main as run_studio
        return run_studio(options.data_dir, options.startup, dark, popup)
    finally:
        if popup:
            popup.close()


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.exit(main())
