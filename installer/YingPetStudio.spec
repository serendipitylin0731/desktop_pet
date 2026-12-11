from importlib.metadata import distribution
from pathlib import Path
import sys

root = Path(SPECPATH).parent
license_files = []
for name in ("PySide6-Essentials", "shiboken6", "Pillow", "numpy", "scipy", "opencv-python-headless", "pyinstaller"):
    package = distribution(name)
    for path in package.files or ():
        if ".dist-info" in str(path) and path.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
            license_files.append((str(package.locate_file(path)), f"licenses/{name}"))
        elif ".dist-info" in str(path) and "licenses" in path.parts and path.suffix in (".txt", ".md"):
            license_files.append((str(package.locate_file(path)), f"licenses/{name}"))
for path in distribution("opencv-python-headless").files or ():
    if path.parts[0] == "cv2" and path.name.startswith("LICENSE"):
        license_files.append((str(distribution("opencv-python-headless").locate_file(path)), "licenses/OpenCV"))
python_license = Path(sys.base_prefix) / "LICENSE.txt"
if python_license.is_file():
    license_files.append((str(python_license), "licenses/Python"))
windows_package = distribution("pywin32")
for path in windows_package.files or ():
    if path.name.lower() == "license.txt":
        license_files.append((str(windows_package.locate_file(path)), f"licenses/pywin32/{path.parent.as_posix()}"))

analysis = Analysis(
    [str(root / "main.py")],
    pathex=[str(root)],
    datas=[(str(root / "assets"), "assets"),
           (str(root / "portrait_pet" / "*.qss"), "portrait_pet"),
           (str(root / "THIRD_PARTY.md"), "licenses"),
           (str(root / "installer" / "licenses"), "licenses/Qt"), *license_files],
    excludes=["tkinter", "matplotlib", "pytest"],
)
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="YingPetStudio", console=False,
          upx=False, icon=str(root / "assets" / "app.ico"), version=str(root / "installer" / "version.txt"))
coll = COLLECT(exe, analysis.binaries, analysis.datas, upx=False, name="YingPetStudio")
