"""Validate the FLASH BDA and assemble the device installation ZIP."""
import hashlib
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sdk"))
from h1_bda.validate import validate_bda


def main():
    bda = ROOT / "build/player/FLASH.bda"
    result = validate_bda(bda)
    if (result["errors"] or result["title"] != "FLASH" or result["version"] != 0x01008102
            or result["warnings"] != ["version is 0x01008102, expected 0x01000102"]):
        raise ValueError(result)
    out = ROOT / "dist"
    out.mkdir(exist_ok=True)
    standalone = out / "FLASH.bda"
    standalone.write_bytes(bda.read_bytes())
    archive = out / "FLASH-H1.zip"
    with ZipFile(archive, "w") as zip_file:
        def add(name, data):
            info = ZipInfo(name)
            info.compress_type = ZIP_DEFLATED
            if info.is_dir():
                info.external_attr = 0x10
            zip_file.writestr(info, data)

        add("FLASH/", b"")
        add("应用/程序/FLASH.bda", standalone.read_bytes())
        add("应用/数据/FLASH/FONT.BIN", (ROOT / "assets/FONT.BIN").read_bytes())
        add("LICENSE", (ROOT / "LICENSE").read_bytes())
        add("NOTICE.md", (ROOT / "NOTICE.md").read_bytes())
        for license_file in sorted((ROOT / "licenses").iterdir()):
            if license_file.is_file():
                add(f"licenses/{license_file.name}", license_file.read_bytes())
    sums = [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}"
            for path in (standalone, archive)]
    (out / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="ascii")
    print(*sums, sep="\n")


if __name__ == "__main__":
    main()
