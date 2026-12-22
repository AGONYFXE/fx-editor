"""Makes dist/FXEditor-Setup-<version>.exe, the one file that others need. Run it with build_installer.bat."""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402

from app.common.brand import VERSION  # noqa: E402

PLACES = (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs", Path(os.environ.get("ProgramFiles(x86)", "")), Path(os.environ.get("ProgramFiles", "")))
MISSING = """
Inno Setup 6 is missing, the free program that makes the installer. Get it with:
winget install --id JRSoftware.InnoSetup --exact --scope user"""


def main() -> str:
    """Returns what went wrong, or nothing."""
    compiler = next((place / "Inno Setup 6" / "ISCC.exe" for place in PLACES if (place / "Inno Setup 6" / "ISCC.exe").is_file()), None)
    if not compiler:
        return MISSING
    problem = build.main()
    if problem:
        return problem
    print("\nPacking it into one file. This takes a few minutes...", flush=True)
    script = build.ROOT / "scripts" / "internal" / "FXEditor.iss"
    if subprocess.run([str(compiler), "/Qp", f"/DVersion={VERSION}", str(script)]).returncode:
        return "\nThe installer could not be made. The messages above say why."
    setup = build.ROOT / "dist" / f"FXEditor-Setup-{VERSION}.exe"
    print(f"\nDone. This is the file to share ({setup.stat().st_size / 1024 ** 2:.0f} MB):\n{setup}")
    return ""


if __name__ == "__main__":
    sys.exit(main() or None)
