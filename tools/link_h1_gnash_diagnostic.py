"""Link the separate Gnash diagnostic against the H1 player platform."""
from pathlib import Path
import argparse
import json
import subprocess
import sys

from build_h1_gnash import ROOT, WORK, OUT, PORT, MAD, MAD_SHA256, h1, digest

sys.path.insert(0, str(ROOT / "sdk"))
from h1_bda.header import HeaderFields, encode_header
from h1_bda.resources import PAYLOAD_OFFSET, RESOURCE_OFFSET, RESOURCE_SIZES, build_icon_resources
from h1_bda.validate import validate_bda

BASE = 0x80F00020
END = 0x81900000
VERSION = 0x01008102
DESKTOP_TITLE = "FLASH"


def add_bda_heap_reserve(source):
    def replace_checked(before, after):
        nonlocal source
        if source.count(before) != 1:
            raise ValueError(f"Flash heap reserve hook changed near {before!r}")
        source = source.replace(before, after, 1)

    replace_checked("static size_t storage_size(size_t n)", """// This belongs to the linked 10 MiB BDA window, independently of the SDK heap.
static _Alignas(64) unsigned char bda_heap_storage[5u * 512 * 1024]
    __attribute__((section(".flash_workspace.reserve")));
static pool_t bda_heap_pool;
// Capacity, activating request, live bytes at activation, and successful retry.
volatile uint32_t gnash_bda_heap_reserve[4];

static size_t bda_heap_capacity(void)
{
    return bda_heap_pool ? sizeof(bda_heap_storage) : 0;
}

static int activate_bda_heap_reserve(size_t request)
{
    if (bda_heap_pool || request > sizeof(bda_heap_storage) - tlsf_pool_overhead()) return 0;
    bda_heap_pool = tlsf_add_pool(arena, bda_heap_storage, sizeof(bda_heap_storage));
    if (!bda_heap_pool) return 0;
    gnash_bda_heap_reserve[0] = sizeof(bda_heap_storage);
    gnash_bda_heap_reserve[1] = request;
    gnash_bda_heap_reserve[2] = h1ns_heap_live;
    const size_t total = h1ns_heap_reserved + bda_heap_capacity();
    if (h1ns_heap_arena_size < total) h1ns_heap_arena_size = total;
    return 1;
}

static size_t storage_size(size_t n)""")
    replace_checked("if(h1ns_heap_reserved>h1ns_heap_arena_size)h1ns_heap_arena_size=h1ns_heap_reserved;",
        "const size_t total=h1ns_heap_reserved+bda_heap_capacity();\n"
        "                if(total>h1ns_heap_arena_size)h1ns_heap_arena_size=total;")
    replace_checked("    gnash_heap_failure[0] = caller;", """    if (bda_heap_pool) tlsf_walk_pool(bda_heap_pool, measure_free_block, totals);
    gnash_heap_failure[0] = caller;""")
    replace_checked("gnash_heap_failure[1] = h1ns_heap_reserved;",
                    "gnash_heap_failure[1] = h1ns_heap_reserved + bda_heap_capacity();")
    replace_checked("gnash_heap_failure[7] = HEAP_RESERVE_MAX;",
                    "gnash_heap_failure[7] = HEAP_RESERVE_MAX + sizeof(bda_heap_storage);")
    for old_size, operation, allocate in (("0", 0, "tlsf_memalign(arena, 8, storage_size(n))"),
                                           ("size", 1, "tlsf_realloc(arena, v, storage_size(n))")):
        anchor = f"if(!p){{record_failed_request((uintptr_t)__builtin_return_address(0), n, {old_size}, {operation});"
        replace_checked(anchor, f"""if (!p && activate_bda_heap_reserve(n)) {{
        p = {allocate};
        if (p) ++gnash_bda_heap_reserve[3];
    }}
    {anchor}""")
    replace_checked("        tlsf_destroy(arena);", """        if (bda_heap_pool) h1ns_heap_integrity |= tlsf_check_pool(bda_heap_pool);
        tlsf_destroy(arena);
        bda_heap_pool = NULL;""")
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUT / "diagnostic")
    parser.add_argument("--trace-heap-failure", action="store_true",
                        help="Record the requesting address and free-block sizes on allocation failure")
    parser.add_argument("--recycle-empty-heap-pools", action="store_true",
                        help="Try releasing empty pools after a large allocation fails")
    parser.add_argument("--reuse-aligned-heap-gaps", action="store_true",
                        help="Try already aligned blocks before rejecting a fragmented heap")
    parser.add_argument("--reserve-bda-heap", action="store_true",
                        help="Use a 2.5 MiB app-owned TLSF pool after the SDK heap cannot grow")
    args = parser.parse_args()
    if args.recycle_empty_heap_pools and not args.trace_heap_failure:
        parser.error("--recycle-empty-heap-pools requires --trace-heap-failure")
    if args.reserve_bda_heap and not args.trace_heap_failure:
        parser.error("--reserve-bda-heap requires --trace-heap-failure")
    out = args.output.resolve()
    build = json.loads((OUT / "build.json").read_text())
    units = build["units"]
    if len(units) < 200 or any(record["exit_code"] for record in units.values()):
        raise ValueError("Build the complete Gnash source set before linking")
    objects = []
    port_objects = []
    for name, record in units.items():
        obj = OUT / record["object"]
        if digest(obj) != record["sha256"]:
            raise ValueError(f"Stale Gnash object {name}")
        if name.startswith("port/"):
            port_objects.append(obj)
        else:
            objects.append(obj)
    out.mkdir(parents=True, exist_ok=True)
    archive = out / "libh1gnash.a"
    response = out / "gnash-ar.rsp"
    response.write_text("\n".join(f'"{obj.as_posix()}"' for obj in objects) + "\n")
    h1.run([h1.TC / "mipsel-none-elf-ar.exe", "rcs", archive, "@" + str(response)])

    previous = ROOT / "platform"
    installed_cxx = h1.CXX / "lib"
    crt = h1.TC.parent / "lib/gcc/mipsel-none-elf/15.2.0/soft-float"
    includes = ["-I" + str(path) for path in (
        h1.SDK / "sdk/include", h1.GEN / "include",
        h1.MUSL / "arch/mips", h1.MUSL / "arch/generic", h1.MUSL / "include",
    )]
    runtime = out / "runtime.c"
    text = (ROOT / "player/runtime.c").read_text()
    old_name = "STATUS.BIN"
    if text.count(old_name) != 1:
        raise ValueError("Unexpected shared runtime result path")
    runtime.write_text(text.replace(old_name, "GNASH.BIN"))
    direct = [crt / "crtbegin.o", *port_objects]
    cc = h1.TC / "mipsel-none-elf-gcc.exe"
    if args.reuse_aligned_heap_gaps:
        tlsf = ROOT / "vendor/tlsf/tlsf.c"
        tlsf_object = out / "tlsf-aligned-gaps.o"
        h1.run([cc, *h1.FLAGS, *includes, "-DH1_TLSF_REUSE_ALIGNED_GAPS",
                "-c", tlsf, "-o", tlsf_object])
        direct.append(tlsf_object)
    if args.trace_heap_failure:
        heap = out / "heap_failure.c"
        heap_source = (previous / "player_heap.c").read_text(encoding="utf-8")
        anchor = "static void failed(unsigned kind,size_t n)"
        failure = "if(!p){failed(3,n);return NULL;}"
        if heap_source.count(anchor) != 1 or heap_source.count(failure) != 2:
            raise ValueError("Flash heap failure hooks changed")
        if args.recycle_empty_heap_pools:
            heap_source = heap_source.replace(anchor, """// Attempts, capacity returned, successful retries.
volatile uint32_t gnash_heap_recycle[3];

static int recycle_empty_pools(size_t request)
{
    if (request < 512u * 1024) return 0;
    ++gnash_heap_recycle[0];
    size_t reserved = h1ns_heap_reserved;
    h1ns_heap_trim();
    size_t returned = reserved - h1ns_heap_reserved;
    gnash_heap_recycle[1] += returned;
    return returned && heap_grow(storage_size(request));
}

""" + anchor)
            before, malloc_body, realloc_body = heap_source.split(failure)
            heap_source = (before + """if (!p && recycle_empty_pools(n)) {
        p = tlsf_memalign(arena, 8, storage_size(n));
        if (p) ++gnash_heap_recycle[2];
    }
    """ + failure + malloc_body + """if (!p && recycle_empty_pools(n)) {
        p = tlsf_realloc(arena, v, storage_size(n));
        if (p) ++gnash_heap_recycle[2];
    }
    """ + failure + realloc_body)
        heap_source = heap_source.replace(anchor, """// Caller, reserved capacity, total free, largest free, blocks, old size, operation, reserve limit.
volatile uint32_t gnash_heap_failure[8];
// Requested bytes and live bytes, followed by the same fields as the last failure.
volatile uint32_t gnash_heap_first_failure[10];
// C++ allocation size, outer caller, and array flag for the first and last failure.
volatile uint32_t gnash_heap_first_new[3];
volatile uint32_t gnash_heap_last_new[3];
static uint32_t active_new[3];

static void measure_free_block(void *ptr, size_t size, int used, void *context)
{
    (void)ptr;
    if (used) return;
    size_t *totals = context;
    totals[0] += size;
    if (size > totals[1]) totals[1] = size;
    ++totals[2];
}

static void record_failed_request(uintptr_t caller, size_t request, size_t old_size, unsigned operation)
{
    size_t totals[3] = {0};
    tlsf_walk_pool(tlsf_get_pool(arena), measure_free_block, totals);
    for (unsigned i = 0; i < sizeof(extra) / sizeof(extra[0]); ++i) {
        if (extra[i].raw) tlsf_walk_pool(extra[i].pool, measure_free_block, totals);
    }
    gnash_heap_failure[0] = caller;
    gnash_heap_failure[1] = h1ns_heap_reserved;
    for (unsigned i = 0; i < 3; ++i) gnash_heap_failure[i + 2] = totals[i];
    gnash_heap_failure[5] = old_size;
    gnash_heap_failure[6] = operation;
    gnash_heap_failure[7] = HEAP_RESERVE_MAX;
    for (unsigned i = 0; i < 3; ++i) {
        gnash_heap_last_new[i] = active_new[0] == request ? active_new[i] : 0;
    }
    if (!gnash_heap_first_failure[0]) {
        gnash_heap_first_failure[0] = request;
        gnash_heap_first_failure[1] = h1ns_heap_live;
        for (unsigned i = 0; i < 8; ++i) gnash_heap_first_failure[i + 2] = gnash_heap_failure[i];
        if (active_new[0] == request) {
            for (unsigned i = 0; i < 3; ++i) gnash_heap_first_new[i] = active_new[i];
        }
    }
}

""" + anchor)
        before, malloc_body, realloc_body = heap_source.split(failure)
        log = "if(!p){record_failed_request((uintptr_t)__builtin_return_address(0), n, "
        result = ");failed(3,n);return NULL;}"
        heap_source = before + log + "0, 0" + result + malloc_body + log + "size, 1" + result + realloc_body
        if args.recycle_empty_heap_pools:
            heap_source += """
// Size and direct caller, separately for scalar and array operator new.
volatile uint32_t gnash_heap_large_new[4];
void *__real__Znwj(size_t n);
void *__real__Znaj(size_t n);

static void record_large_new(size_t n, uintptr_t caller, unsigned array)
{
    if (n < 512u * 1024) return;
    gnash_heap_large_new[array * 2] = n;
    gnash_heap_large_new[array * 2 + 1] = caller;
}

static void clear_active_new(unsigned *scope)
{
    (void)scope;
    active_new[0] = 0;
}

static void* record_new(size_t n, uintptr_t caller, unsigned array, void* (*allocate)(size_t))
{
    record_large_new(n, caller, array);
    // Array new can enter scalar new inside libstdc++. Keep the original caller.
    if (active_new[0]) return allocate(n);
    active_new[0] = n;
    active_new[1] = caller;
    active_new[2] = array;
    // The C wrapper is built with -fexceptions, so cleanup also runs when
    // operator new throws and a decoder or renderer recovers from the failure.
    unsigned scope __attribute__((cleanup(clear_active_new))) = 0;
    return allocate(n);
}

void *__wrap__Znwj(size_t n)
{
    return record_new(n, (uintptr_t)__builtin_return_address(0), 0, __real__Znwj);
}

void *__wrap__Znaj(size_t n)
{
    return record_new(n, (uintptr_t)__builtin_return_address(0), 1, __real__Znaj);
}
"""
        if args.reserve_bda_heap:
            heap_source = add_bda_heap_reserve(heap_source)
        heap.write_text(heap_source, encoding="utf-8")
        heap_object = out / "heap_failure.o"
        unwind_flags = ["-fexceptions", "-funwind-tables"] if args.recycle_empty_heap_pools else []
        h1.run([cc, *h1.FLAGS, *unwind_flags, *includes, "-I" + str(ROOT / "vendor/tlsf"), "-I" + str(ROOT / "platform"),
                "-c", heap, "-o", heap_object])
        direct.append(heap_object)
    jpeg = h1.DEPS / "jpeg-9f"
    jpeg_master = out / "jdmaster.c"
    jpeg_text = (jpeg / "jdmaster.c").read_text(encoding="ascii")
    scaling = "    if (! cinfo->raw_data_out)\n      while (cinfo->"
    if jpeg_text.count(scaling) != 2:
        raise ValueError("Unexpected IJG 9f component scaling code")
    jpeg_master.write_text(jpeg_text.replace(scaling,
        "    if (! cinfo->raw_data_out ||\n"
        "        (cinfo->jpeg_color_space == JCS_YCbCr && cinfo->out_color_space == JCS_RGB))\n"
        "      while (cinfo->"), encoding="ascii")
    jpeg_master_object = out / "jdmaster.o"
    h1.run([cc, *h1.FLAGS, *includes, "-I" + str(jpeg), "-c", jpeg_master, "-o", jpeg_master_object])
    direct.append(jpeg_master_object)
    mxu = ROOT / "player/raster_mxu.S"
    for source in (ROOT / "player/native_bda_entry.S", ROOT / "player/native_bda.c", runtime,
                   PORT / "platform.c", mxu, ROOT / "player/lcd_span.S"):
        obj = out / (source.stem + ".o")
        h1.run([cc, *h1.FLAGS, *includes, "-c", source, "-o", obj])
        direct.append(obj)
    for name in ("bit", "fixed", "frame", "huffman", "layer12", "layer3",
                 "stream", "synth", "timer", "version"):
        obj = out / ("mad-" + name + ".o")
        h1.run([cc, *h1.FLAGS, *includes, "-DNDEBUG", "-I" + str(MAD / "include"),
                "-c", MAD / "src" / (name + ".c"), "-o", obj])
        direct.append(obj)
    ld = out / "native.ld"
    layout = (previous / "player.ld").read_text()
    layout = layout.replace("0x81000000", hex(BASE)).replace("0x83c00000", hex(END))
    ld.write_text(layout)
    elf = out / "GNASH.elf"
    trace_operators = ["-Wl,--wrap=_Znwj,--wrap=_Znaj"] if args.recycle_empty_heap_pools else []
    command = [h1.TC / "mipsel-none-elf-g++.exe", *build["flags"], *trace_operators,
               "-fno-use-linker-plugin", "-nostdlib", "-Wl,--gc-sections",
               "-Wl,--build-id=none", "-Wl,-T," + str(ld), "-Wl,-Map," + str(out / "GNASH.map"),
               "-o", elf, *direct, "-Wl,--start-group",
               archive, h1.BUILD / "flash-player-platform.a", installed_cxx / "libstdc++.a",
               installed_cxx / "libsupc++.a", h1.BUILD / "flash-vm-libc-extra.a",
               h1.BUILD / "flash-hosted-libc-extra.a", h1.BUILD / "libc.a",
               h1.BUILD / "zlib.a", h1.BUILD / "png.a", h1.BUILD / "jpeg.a",
               "-lgcc", "-Wl,--end-group", crt / "crtend.o"]
    result = subprocess.run([str(part) for part in command], env=h1.ENV, capture_output=True, text=True)
    (out / "link.log").write_text(result.stdout + result.stderr, encoding="utf-8")
    if result.returncode:
        for line in list(dict.fromkeys(line.split("undefined reference to ")[-1] for line in result.stderr.splitlines() if "undefined reference to " in line))[:35]:
            print(line)
        print("Link failed, see", out / "link.log")
        return 1
    binary = out / "GNASH.bin"
    h1.run([h1.TC / "mipsel-none-elf-objcopy.exe", "-O", "binary", elf, binary])
    payload = binary.read_bytes()
    bda = out / "FLASH.bda"
    size = PAYLOAD_OFFSET + len(payload)
    if size > 10 * 1024 * 1024:
        raise ValueError("Native Gnash diagnostic exceeds the H1 large-program window")
    if len(DESKTOP_TITLE.encode("gbk")) > 8:
        raise ValueError("H1 desktop title must fit within 8 GBK bytes")
    bda.write_bytes(encode_header(HeaderFields(category=0x48, version=VERSION,
                    file_size_minus_4=size - 4, payload_offset=PAYLOAD_OFFSET, resource_offset=RESOURCE_OFFSET,
                    resource_sizes=RESOURCE_SIZES), title=DESKTOP_TITLE, description="Flash player for H1")
                    + build_icon_resources(ROOT / "assets/flash-icon.png") + payload)
    validation = validate_bda(bda)
    if validation["errors"] or validation["warnings"] != ["version is 0x01008102, expected 0x01000102"]:
        raise ValueError(validation)
    record = dict(scope="Native H1 Gnash diagnostic, not a release", version="gnash-h1-diagnostic",
                  title=DESKTOP_TITLE, bda_sha256=digest(bda), bda_bytes=size, elf_sha256=digest(elf),
                  mxu_source_sha256=digest(mxu),
                  jpeg_master_sha256=digest(jpeg_master),
                  libmad_source_sha256=MAD_SHA256,
                  archive_sha256=digest(archive), units_sha256=digest(OUT / "build.json"),
                  reuse_aligned_heap_gaps=args.reuse_aligned_heap_gaps,
                  reserve_bda_heap=args.reserve_bda_heap,
                  command=[str(part) for part in command], validation=validation)
    (out / "build.json").write_text(json.dumps(record, indent=2) + "\n")
    print(bda, size, "bytes", record["bda_sha256"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
