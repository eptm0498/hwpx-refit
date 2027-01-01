"""Build the portable app on Windows x64 and test a fresh extraction."""
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
NAME = "HWPX-Refit"
ARCHIVE = f"{NAME}-0.1.0-Windows-x64"


def package():
    if sys.platform != "win32" or platform.machine().upper() not in ("AMD64", "X86_64") or sys.maxsize < 2**32:
        raise SystemExit("Use a Windows x64 Python interpreter.")
    with tempfile.TemporaryDirectory() as build_dir:
        build = Path(build_dir)
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--clean", "--noupx", "--onedir",
            "--windowed", "--name", NAME, "--distpath", str(build / "dist"),
            "--workpath", str(build / "work"), "--specpath", str(build),
            str(ROOT / "refit.py"),
        ], cwd=ROOT, check=True)
        app = build / "dist" / NAME
        # Only ship the public examples, even when run from a local checkout.
        for entry in ("lesson.hwpx", "reading.txt", "NOTICE.md",
                      "licenses/Apache-2.0", "licenses/python-hwpx-NOTICE"):
            target = app / "examples" / entry
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / "examples" / entry, target)
        shutil.copyfile(ROOT / "LICENSE", app / "LICENSE")
        guide = (ROOT / "START-HERE.md").read_text(encoding="utf-8")
        (app / "START-HERE.txt").write_text(guide.replace("```\n", ""), encoding="utf-8-sig")
        python = Path(sys.base_prefix)
        for entry in ("LICENSE.txt", "tcl/tcl8.6/license.terms", "tcl/tk8.6/license.terms"):
            if (python / entry).is_file():
                target = app / "licenses" / entry
                target.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(python / entry, target)
        archive = shutil.make_archive(str(build / ARCHIVE), "zip", app.parent, NAME)
        extracted = build / "국어 학습지"
        with ZipFile(archive) as bundle:
            bundle.extractall(extracted)
        exe = extracted / NAME / f"{NAME}.exe"
        subprocess.run([str(exe), "--self-test"], cwd=build, timeout=65, check=True)
        output = ROOT / "dist"
        output.mkdir(exist_ok=True)
        shutil.copyfile(archive, output / f"{ARCHIVE}.zip")
        print(f"Verified {ARCHIVE}.zip")


if __name__ == "__main__":
    package()
