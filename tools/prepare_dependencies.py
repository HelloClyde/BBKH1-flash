"""Fetch and unpack checksum-pinned FLASH build inputs."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from urllib.error import URLError

from h1_platform import DEPS, ROOT, headers


def fetch(item):
    path = ROOT / "build/downloads" / item["file"]
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        temporary = path.with_name(path.name + ".part")
        failures = []
        for url in (item["url"], *item.get("mirrors", ())):
            print(f"Downloading {item['file']} from {url}", flush=True)
            request = Request(url, headers={"User-Agent": "BBKH1-flash build"})
            try:
                with urlopen(request, timeout=60) as response, temporary.open("wb") as output:
                    shutil.copyfileobj(response, output)
                actual = digest(temporary)
                if actual != item["sha256"]:
                    failures.append(f"{url}: expected {item['sha256']}, received {actual}")
                    continue
                temporary.replace(path)
                break
            except (URLError, TimeoutError) as error:
                failures.append(f"{url}: {error}")
            finally:
                temporary.unlink(missing_ok=True)
        else:
            raise RuntimeError("\n".join(failures))
    if digest(path) != item["sha256"]:
        raise ValueError(f"SHA-256 mismatch for {path}")
    return path


def digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def unpack(archive, destination, checksum):
    marker = destination / ".archive-sha256"
    if marker.is_file() and marker.read_text().strip() == checksum:
        return
    if destination.exists():
        raise ValueError(f"Remove the unverified generated dependency {destination} before unpacking")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temporary:
        root = Path(temporary)
        with tarfile.open(archive) as source:
            if destination.name == "gcc-15.2.0":
                source.extractall(root, members=(member for member in source if runtime_file(member)), filter="data")
            else:
                source.extractall(root, filter="data")
        folders = list(root.iterdir())
        if len(folders) != 1 or not folders[0].is_dir():
            raise ValueError(f"Expected one source root in {archive}")
        src = folders[0]
        if destination.name == "musl-1.2.5":
            port_musl(src)
        (src / marker.name).write_text(checksum + "\n")
        src.replace(destination)


def runtime_file(member):
    relative = PurePosixPath(member.name).parts[1:]
    if not relative or not member.isfile():
        return False
    return (len(relative) == 1 or relative[0] in
            ("libstdc++-v3", "config", "include", "libgcc", "libbacktrace", "libiberty") or
            "/".join(relative) in ("gcc/BASE-VER", "gcc/DATESTAMP", "gcc/DEV-PHASE", "gcc/REVISION",
                                   "contrib/relpath.sh"))


def port_musl(source):
    path = source / "src/internal/locale_impl.h"
    text = path.read_text(encoding="utf-8")
    original = "#define CURRENT_LOCALE (__pthread_self()->locale)\n\n#define CURRENT_UTF8 (!!__pthread_self()->locale->cat[LC_CTYPE])"
    if text.count(original) != 1:
        raise ValueError("Unexpected musl locale definitions")
    replacement = """#ifdef H1_GLOBAL_LOCALE
/* H1 BDA is a single GUI-task program without Linux TLS. */
extern locale_t h1_global_locale;
#define CURRENT_LOCALE h1_global_locale
#define CURRENT_UTF8 (!!h1_global_locale->cat[LC_CTYPE])
#else
""" + original.replace("\n\n", "\n") + "\n#endif"
    path.write_text(text.replace(original, replacement), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gcc-source", action="store_true")
    args = parser.parse_args()
    items = json.loads((ROOT / "vendor/dependencies.json").read_text(encoding="utf-8"))
    for item in items:
        archive = fetch(item)
        if "directory" in item:
            unpack(archive, DEPS / item["directory"], item["sha256"])
    if args.gcc_source:
        pin = json.loads((ROOT / "vendor/gcc-libstdcxx-upstream.json").read_text(encoding="utf-8"))
        item = {**pin, "file": "gcc-15.2.0.tar.xz",
                "mirrors": ["https://ftp.gnu.org/gnu/gcc/gcc-15.2.0/gcc-15.2.0.tar.xz"]}
        unpack(fetch(item), DEPS / "gcc-15.2.0", item["sha256"])
    headers()


if __name__ == "__main__":
    main()
