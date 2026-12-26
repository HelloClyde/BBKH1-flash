"""Build the hosted GNU C++ runtime against the H1 musl headers."""
import os
from pathlib import Path
import shutil
import subprocess

from h1_platform import DEPS, ROOT


def main():
    configure = DEPS / "gcc-15.2.0/libstdc++-v3/configure"
    text = configure.read_text(encoding="utf-8")
    marker = "# FLASH H1 musl ctype override"
    if marker not in text:
        anchor = '    os_include_dir="os/newlib"'
        if text.count(anchor) != 1:
            raise ValueError("Unexpected GCC OS backend selection")
        configure.write_bytes(text.replace(
            anchor, anchor + f'\n    {marker}\n    if test "x$H1_LIBC" = xmusl; then os_include_dir="os/generic"; fi'
        ).encode("utf-8"))

    bash = os.environ.get("H1_MSYS_BASH") or shutil.which("bash.exe")
    if not bash:
        raise ValueError("Set H1_MSYS_BASH to the MSYS2 usr/bin/bash.exe")
    output = ROOT / "build/libstdcxx"
    output.mkdir(parents=True, exist_ok=True)
    drive = None
    path = ROOT.as_posix()
    try:
        if " " in path:
            drive = next((letter + ":" for letter in "WXYZQRSTUV" if not Path(letter + ":/").exists()), None)
            if drive is None:
                raise ValueError("No drive letter available for the GNU configure workspace")
            subprocess.run(["subst", drive, str(ROOT)], check=True)
            path = drive + "/"
        msys_path = "/" + path[0].lower() + path[2:].rstrip("/")
        subprocess.run([bash, "--noprofile", "--norc", msys_path + "/tools/build-libstdcxx.sh",
                        msys_path], cwd=path.rstrip("/") + "/build/libstdcxx", check=True)
    finally:
        if drive:
            mappings = subprocess.check_output(["subst"], text=True).splitlines()
            mapping = next((line.split("=>", 1)[1].strip() for line in mappings
                            if "=>" in line and line.lower().startswith(drive.lower() + "\\:")), None)
            if mapping and Path(mapping).resolve() == ROOT:
                subprocess.run(["subst", drive, "/D"], check=True)


if __name__ == "__main__":
    main()
