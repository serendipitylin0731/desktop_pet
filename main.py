import os
import sys


def main():
    if sys.platform.startswith("linux") and (
        os.environ.get("WSL_DISTRO_NAME") or "microsoft" in os.uname().release.lower()
    ):
        from portrait_pet.windows_host import launch_from_wsl
        return launch_from_wsl()

    from portrait_pet.application import main as run_studio
    return run_studio()


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.exit(main())
