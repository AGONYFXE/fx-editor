"""Builds dist/FXEditor. Run it with build.bat.

The new version is made beside the old one and only takes its place when it is
complete, so a failed build never leaves you without a working app.
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.common.dependencies import missing_dependencies  # noqa: E402

BUILD = ROOT / "build"
TARGET = ROOT / "dist" / "FXEditor"
EARLIER = ROOT / "dist" / "VideoPlayer"  # what it was called before
IN_USE = "\nFX Editor is still open. Close it, then run build.bat again."


def in_use() -> bool:
    """Windows doesn't let a running program be opened for writing."""
    for program in (TARGET / "FXEditor.exe", EARLIER / "VideoPlayer.exe"):
        try:
            with open(program, "r+b"):
                pass
        except FileNotFoundError:
            pass
        except OSError:
            return True
    return False


def main() -> str:
    """Returns what went wrong, or nothing."""
    problems = missing_dependencies()
    if problems:
        return "\nFiles are missing from the bin folder. See README.md.\n" + "\n".join(problems)
    if in_use():
        return IN_USE
    print("Building the app. This takes a minute or two...\n", flush=True)
    new = BUILD / "new"
    result = subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
         "--distpath", str(new), "--workpath", str(BUILD / "work"), str(ROOT / "scripts" / "internal" / "FXEditor.spec")],
        cwd=ROOT)
    if result.returncode or not (new / "FXEditor" / "FXEditor.exe").is_file():
        return "\nThe build failed. The messages above say why."
    old = BUILD / "old"
    shutil.rmtree(old, ignore_errors=True)
    if TARGET.exists():
        try:
            TARGET.rename(old)
        except OSError:
            return IN_USE
    TARGET.parent.mkdir(exist_ok=True)
    (new / "FXEditor").rename(TARGET)
    shutil.rmtree(BUILD, ignore_errors=True)
    if (EARLIER / "VideoPlayer.exe").is_file():
        shutil.rmtree(EARLIER, ignore_errors=True)
    # A desktop shortcut to the earlier program would lead nowhere.
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                    str(ROOT / "scripts" / "internal" / "create_shortcut.ps1"), "-OnlyReplace"])
    print(f"\nDone. The app is here:\n{TARGET / 'FXEditor.exe'}")
    return ""


if __name__ == "__main__":
    sys.exit(main() or None)
