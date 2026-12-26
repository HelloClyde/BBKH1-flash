"""Compile the pinned Gnash AVM1 and AGG sources for native H1."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT
sys.path.insert(0, str(WORK / "tools"))
import h1_platform as h1
from gnash_h1_sources import agg_source, gnash_source

INPUTS = ROOT / "build/downloads"
OUT = ROOT / "build/gnash-h1"
PORT = ROOT / "experiments/gnash/h1"
MAD = OUT / "libmad"
MAD_ARCHIVE = INPUTS / "libmad_0.16.5.orig.tar.xz"
MAD_SHA256 = "c262c2ffd1136313c45004cf90e3b71517cd01e23af1fd8a74b921a8a7c0fb4e"
AVM1_HOT_UNITS = frozenset((
    "libcore/vm/ActionExec.cpp", "libcore/vm/ASHandlers.cpp",
    "libcore/as_environment.cpp", "libcore/as_object.cpp",
))
PINS = {
    "gnash_0.8.11~git20160608.orig.tar.xz": "6a0bc1c900162da11d093a8f6f08419b7cb01a21c8fd75e2c3a2270816383673",
    "agg_2.5+dfsg1.orig.tar.gz": "85490909fba93bae78d384adb8e7ec742996f33d25486ea0b28a8713fb90a31f",
    "deps/libboost1.62-dev_1.62.0+dfsg-4_amd64.deb": "3e060d5098adbbdab38eb48fbec5de0c48d3f721c906b06b12fa15f56dbf89f5",
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def package_data(data):
    if data[:8] != b"!<arch>\n":
        raise ValueError("Expected a Debian package")
    offset = 8
    while offset + 60 <= len(data):
        header = data[offset:offset + 60]
        size = int(header[48:58])
        offset += 60
        if header.startswith(b"data.tar"):
            return data[offset:offset + size]
        offset += size + (size & 1)
    raise ValueError("Debian package has no data archive")


def write_if_changed(target, data):
    if target.is_file() and target.read_bytes() == data:
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".gnash-", delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def extract(archive, directory, drop, include, transform=None):
    for member in archive:
        parts = PurePosixPath(member.name).parts
        if not member.isfile() or len(parts) <= drop or not include(parts):
            continue
        if any(part in ("/", "..") or ":" in part or "\\" in part for part in parts):
            raise ValueError(f"Unsafe path in upstream archive: {member.name}")
        relative = PurePosixPath(*parts[drop:])
        target = directory.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        data = archive.extractfile(member).read()
        write_if_changed(target, transform(relative, data) if transform else data)


def prepare_sources():
    for name, expected in PINS.items():
        if digest(INPUTS / name) != expected:
            raise ValueError(f"Unexpected upstream digest for {name}")
    gnash, agg, deps = (OUT / name for name in ("gnash", "agg", "include"))
    stamp = OUT / "upstream.json"
    old = json.loads(stamp.read_text()) if stamp.is_file() else {}
    expected = dict(archives=PINS, port=digest(Path(__file__).with_name("gnash_h1_sources.py")))
    if old == expected:
        return gnash, agg, deps
    gnash_file, agg_file, boost_file = (INPUTS / filename for filename in PINS)
    with tarfile.open(gnash_file) as archive:
        extract(archive, gnash, 0, lambda parts: parts[0] in (
            "libbase", "libcore", "libdevice", "libmedia", "librender", "libsound", "gui",
            "utilities", "configure.ac", "COPYING",
        ), gnash_source)
    with tarfile.open(agg_file) as archive:
        extract(archive, agg, 1, lambda parts: parts[1] in ("include", "src", "copying"), agg_source)
    if not (deps / "boost/version.hpp").is_file():
        with tarfile.open(fileobj=io.BytesIO(package_data(boost_file.read_bytes()))) as archive:
            extract(archive, deps, 2, lambda parts: parts[:3] == ("usr", "include", "boost"))
    write_if_changed(stamp, (json.dumps(expected, indent=2) + "\n").encode("utf-8"))
    return gnash, agg, deps


def declared_sources(path, name):
    text = path.read_text(encoding="utf-8").replace("\\\n", " ")
    source = re.search(rf"(?m)^{name}_SOURCES[^\S\n]*=(.*)$", text)
    if not source:
        raise ValueError(f"No source list for {name} in {path}")
    return re.findall(r"[A-Za-z0-9_./]+\.(?:cpp|c)(?=\s|$)", source[1])


def compiler_flags(source, agg, dependencies):
    install = h1.CXX / "include/c++/15.2.0"
    flags = [flag for flag in h1.FLAGS if flag not in ("-std=c11", "-ffreestanding", "-O2")]
    flags += [
        "-Os", "-std=gnu++14", "-fexceptions", "-frtti", "-fno-threadsafe-statics",
        "-nostdinc++", "-D_GNU_SOURCE", "-DNDEBUG", "-DHAVE_CONFIG_H",
        "-I" + str(ROOT / "platform/include/SDL2"),
    ]
    flags += ["-isystem" + str(path) for path in (
        install, install / "mipsel-none-elf", install / "backward",
        h1.GEN / "include", h1.MUSL / "arch/mips", h1.MUSL / "arch/generic", h1.MUSL / "include",
        dependencies,
    )]
    flags += ["-I" + str(path) for path in (
        PORT, source, agg / "include", h1.DEPS / "jpeg-9f",
        h1.DEPS / "libpng-1.6.43", h1.DEPS / "zlib-1.3.1",
        ROOT / "platform/include", h1.SDK / "sdk/include",
    )]
    for name in ("libbase", "libcore", "libcore/abc", "libcore/asobj", "libcore/asobj/flash",
                 "libcore/parser", "libcore/swf", "libcore/vm", "libdevice", "libmedia", "librender",
                 "librender/agg", "libsound"):
        flags.append("-I" + str(source / name))
    return flags


def selected_units(source, agg):
    result = ["librender/agg/Renderer_agg.cpp"]
    for sub in ("libbase", "libcore", "libmedia", "libsound"):
        library = "libgnash" + sub.removeprefix("lib") + "_la"
        result.extend(f"{sub}/{unit}" for unit in declared_sources(source / sub / "Makefile.am", library))
    for sub in ("libcore/parser", "libcore/vm"):
        library = "libgnash" + PurePosixPath(sub).name + "_la"
        result.extend(f"{sub}/{unit}" for unit in declared_sources(source / sub / "Makefile.am", library))
    result.extend(path.relative_to(source).as_posix() for path in sorted((source / "libcore/asobj").rglob("*.cpp")))
    result.append("libbase/GnashImagePng.cpp")
    result.extend("agg/" + path.name for path in sorted((agg / "src").glob("agg_*.cpp"))
                  if path.name != "agg_line_profile_aa.cpp")
    return list(dict.fromkeys(result))


def compile_source(name, path, compiler, flags, common, optimize_avm1=False):
    obj = OUT / "objects" / (name.replace("/", "__") + ".o")
    record = obj.with_suffix(".json")
    logfile = obj.with_suffix(".log")
    local_flags = {
        "libbase/rc.cpp": ["-DDEFAULT_STREAMS_TIMEOUT=60"],
        "libbase/StreamProvider.cpp": ["-include", "stdint.h"],
        "port/diagnostic.cpp": ["-I" + str(WORK)],
        "port/glyphs.cpp": ["-I" + str(ROOT / "player")],
        "port/audio.cpp": ["-I" + str(MAD / "include")],
    }
    optimization = ["-O2"] if optimize_avm1 and name in AVM1_HOT_UNITS else []
    command = [str(compiler), *flags, *local_flags.get(name, []), *optimization,
               "-c", str(path), "-o", str(obj)]
    fingerprint = [command, common, digest(path)]
    if name == "port/audio.cpp":
        fingerprint.append(digest(MAD / "include/mad.h"))
    key = hashlib.sha256(json.dumps(fingerprint).encode()).hexdigest()
    if record.is_file() and obj.is_file():
        previous = json.loads(record.read_text())
        if previous["fingerprint"] == key and previous["sha256"] == digest(obj):
            return name, previous, "reused"
    with logfile.open("wb") as log:
        process = subprocess.run(command, stdout=log, stderr=log, env=h1.ENV)
    data = dict(fingerprint=key, exit_code=process.returncode, sha256=None,
                log=str(logfile.relative_to(OUT)), object=str(obj.relative_to(OUT)))
    if not process.returncode:
        data["sha256"] = digest(obj)
    record.write_text(json.dumps(data, indent=2) + "\n")
    return name, data, "failed" if process.returncode else "compiled"


def prepare_mad():
    if digest(MAD_ARCHIVE) != MAD_SHA256:
        raise ValueError("Unexpected libmad source archive")
    with tarfile.open(MAD_ARCHIVE) as archive:
        extract(archive, MAD, 1, lambda parts: parts[1] in ("src", "include", "COPYING"))
    template = (MAD / "include/mad.h.in").read_text(encoding="utf-8")
    config = dict(SIZEOF_INT="4", CMAKE_PROJECT_VERSION_MAJOR="0",
                  CMAKE_PROJECT_VERSION_MINOR="16", CMAKE_PROJECT_VERSION_PATCH="5",
                  MAD_VERSION_EXTRA="")
    header = re.sub(r"(?m)^#cmakedefine (FPM_\w+)$",
                    lambda m: "#define FPM_MIPS 1" if m[1] == "FPM_MIPS" else "", template)
    for name, value in config.items():
        header = header.replace(f"@{name}@", value)
    write_if_changed(MAD / "include/mad.h", header.encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unit", action="append")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--optimize-avm1", action="store_true", help="Compile the AVM1 hot units with -O2")
    parser.add_argument("--diagnose-unclipped-edges", action="store_true",
                        help="Build the direct-interior-edge runtime comparison")
    parser.add_argument("--diagnose-bitmap-spans", action="store_true",
                        help="Build the horizontal bitmap sampling comparison and counters")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "objects").mkdir(exist_ok=True)
    source, agg, dependencies = prepare_sources()
    flags = compiler_flags(source, agg, dependencies)
    if args.diagnose_unclipped_edges:
        flags.append("-DGNASH_H1_DIRECT_UNCLIPPED_EDGES")
    if args.diagnose_bitmap_spans:
        flags.append("-DGNASH_H1_DIAG_BITMAP_SPANS")
    prepare_mad()
    # The source generator can change a single translation unit. Invalidate
    # every object only when shared inputs or actual generated headers change.
    # compile_source already fingerprints the generated translation unit.
    headers = {
        f"{folder.name}/{path.relative_to(folder).as_posix()}": digest(path)
        for folder in (source, agg, PORT)
        for path in sorted(folder.rglob("*"))
        if path.is_file() and path.suffix in (".h", ".hpp", ".inc", ".inl")
    }
    headers["player/save_archive.h"] = digest(ROOT / "player/save_archive.h")
    # A submodule update can change inline firmware calls without changing
    # the translation unit that uses them.
    headers["sdk"] = h1.run(["git", "-C", h1.SDK, "rev-parse", "HEAD"]).strip()
    common = hashlib.sha256(json.dumps([PINS, headers], sort_keys=True).encode()).hexdigest()
    compiler = h1.TC / "mipsel-none-elf-g++.exe"
    units = args.unit or selected_units(source, agg) + [
        "port/diagnostic.cpp", "port/glyphs.cpp", "port/local_connection.cpp",
        "port/gnash_sidecar.cpp", "port/audio.cpp", "port/jpeg_ipu.cpp", "player/save_archive.cpp", "player/native_pcm.cpp",
    ]
    jobs = {}
    for name in units:
        location = PurePosixPath(name)
        if location.is_absolute() or ".." in location.parts:
            raise ValueError(f"Invalid source path: {name}")
        if location.parts[0] == "agg":
            file = agg / "src" / location.name
        elif location.parts[0] == "port":
            file = PORT / location.name
        elif location.parts[0] == "player":
            file = ROOT / name
        else:
            file = source / name
        jobs[name] = file
    with ThreadPoolExecutor(max_workers=max(1, min(args.jobs, 6))) as pool:
        results = list(pool.map(lambda item: compile_source(
            item[0], item[1], compiler, flags, common, args.optimize_avm1), jobs.items()))
    totals = Counter(status for _, _, status in results)
    record = {"scope": "Gnash native H1 MIPS32 soft-float objects", "pins": PINS, "flags": flags,
              "units": dict((name, data) for name, data, _ in results), "totals": dict(totals),
              "avm1_o2_units": sorted(AVM1_HOT_UNITS.intersection(jobs)) if args.optimize_avm1 else []}
    (OUT / "build.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(dict(totals)), flush=True)
    for name, data, status in (item for item in results if item[2] == "failed"):
        log = (OUT / data["log"]).read_text(encoding="utf-8", errors="replace")
        message = next((line for line in log.splitlines() if "error:" in line), log[-450:])
        print(name, message, flush=True)
    return 1 if totals["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
