# PyInstaller recipe, used by build.py. One folder, so that the app starts fast.
import sys
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo)

root = Path(SPECPATH).parents[1]
sys.path.insert(0, str(root))
from app.common.brand import VERSION

numbers = (*map(int, VERSION.split(".")), 0, 0, 0)[:4]
# The name that Windows shows, for example in Task Manager and on the taskbar.
about = VSVersionInfo(ffi=FixedFileInfo(filevers=numbers, prodvers=numbers), kids=[
    StringFileInfo([StringTable("040904B0", [
        StringStruct("FileDescription", "FX Editor"), StringStruct("ProductName", "FX Editor"),
        StringStruct("InternalName", "FXEditor"), StringStruct("OriginalFilename", "FXEditor.exe"),
        StringStruct("FileVersion", VERSION), StringStruct("ProductVersion", VERSION)])]),
    VarFileInfo([VarStruct("Translation", [1033, 1200])])])
# The licenses of what is inside have to come along.
packages = root / ".venv" / "Lib" / "site-packages"
unused = ("pip", "setuptools", "packaging", "python_mpv", "pywin32", "pefile", "altgraph")
licenses = [(str(file), str(Path("licenses") / folder.name.split("-")[0] / file.parent.relative_to(folder)))
            for folder in packages.glob("*.dist-info") if not folder.name.startswith(unused)
            for file in folder.rglob("*") if file.is_file() and ("licen" in str(file.relative_to(folder)).lower() or file.name.startswith(("COPYING", "NOTICE")))]
licenses += [(str(packages / "onnxruntime" / "ThirdPartyNotices.txt"), "licenses/onnxruntime"),
             (str(root / "scripts" / "internal" / "licenses.txt"), "licenses")]
python = Path(sys.base_prefix) / "LICENSE.txt"
licenses += [(str(python), "licenses/python")] if python.is_file() else []
analysis = Analysis(
    [str(root / "scripts" / "internal" / "launch.py")],
    pathex=[str(root)],
    datas=[(str(root / "assets"), "assets"), *licenses],
    # The RIFE package loads these by name, which PyInstaller can't see.
    hiddenimports=["rife_ncnn_vulkan_python.rife_ncnn_vulkan_wrapper",
                   "rife_ncnn_vulkan_python._rife_ncnn_vulkan_wrapper",
                   "glcontext", "glcontext.wgl", "_cffi_backend"],
    excludes=["tkinter", "unittest", "PyInstaller", "setuptools", "pip", "mpv"],
)
# FFmpeg comes from bin. The Vulkan loader must be the one of the graphics driver.
unwanted = ("opencv_videoio_ffmpeg", "vulkan-1.dll")
analysis.binaries = [item for item in analysis.binaries if not Path(item[0]).name.lower().startswith(unwanted)]
# Copied as they are: PyInstaller would otherwise spread these DLLs around.
tools = Tree(str(root / "bin"), prefix="bin", typecode="DATA", excludes=["mpv"])
exe = EXE(
    PYZ(analysis.pure), analysis.scripts, [], exclude_binaries=True, name="FXEditor", console=False, version=about,
    icon=str(root / "assets" / "icon.ico"), upx=False)
COLLECT(exe, analysis.binaries, analysis.datas, tools, name="FXEditor", upx=False)
