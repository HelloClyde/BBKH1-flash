"""Offline MIPS32 tests for the H1 FLASH ELF. Instruction counts exclude hardware timing."""

import hashlib
import json
import random
import struct
from pathlib import Path

from elftools.elf.elffile import ELFFile
from unicorn import UC_ARCH_MIPS, UC_HOOK_BLOCK, UC_HOOK_MEM_WRITE, UC_MODE_MIPS32, Uc
from unicorn.mips_const import (
    UC_MIPS_REG_A0,
    UC_MIPS_REG_PC,
    UC_MIPS_REG_RA,
    UC_MIPS_REG_SP,
    UC_MIPS_REG_V0,
)


def pack(values):
    return struct.pack("<%dI" % len(values), *values)


class Player:
    def __init__(self, folder):
        self.cpu = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32)
        self.cpu.mem_map(0xF00000, 0xA00000)
        self.cpu.mem_map(0x2000000, 0x800000)
        self.hash = hashlib.sha256((folder / "FLASH.bda").read_bytes()).hexdigest()
        with (folder / "GNASH.elf").open("rb") as f:
            elf = ELFFile(f)
            for section in elf.iter_sections():
                if section["sh_addr"] and section["sh_type"] != "SHT_NOBITS":
                    self.cpu.mem_write(section["sh_addr"] & 0x1FFFFFFF, section.data())
            workspace = elf.get_section_by_name(".flash_workspace")
            assert workspace["sh_type"] == "SHT_NOBITS"
            self.workspace = workspace["sh_addr"], workspace["sh_size"]
            self.sym = {
                s.name: s["st_value"]
                for s in elf.get_section_by_name(".symtab").iter_symbols()
            }

        self.fn = "flash_lcd_span"
        self.ops = 0
        self.cpu.hook_add(UC_HOOK_BLOCK, self.block)

    def block(self, cpu, addr, size, data):
        self.ops += size // 4

    def set_word(self, name, x):
        self.cpu.mem_write(self.sym[name] & 0x1FFFFFFF, pack([x]))

    def word(self, name):
        return int.from_bytes(
            self.cpu.mem_read(self.sym[name] & 0x1FFFFFFF, 4), "little"
        )

    def call(self, func, *args):
        sp, end = 0x027FF000, 0x027FFF00
        self.cpu.reg_write(UC_MIPS_REG_SP, sp)
        self.cpu.reg_write(UC_MIPS_REG_RA, end)
        for i, x in enumerate(args[:4]):
            self.cpu.reg_write(UC_MIPS_REG_A0 + i, x)
        if len(args) > 4:
            self.cpu.mem_write(sp + 16, pack(args[4:]))
        self.cpu.emu_start(self.sym[func], end, count=16000000)
        assert self.cpu.reg_read(UC_MIPS_REG_PC) == end, func
        return self.cpu.reg_read(UC_MIPS_REG_V0)


def lcd_test(player):
    rng = random.Random(1789)
    mask = 0xF8FCF8
    src, prev, out = 0x2000040, 0x2100040, 0x2200040
    writes = []

    def record(uc, access, addr, size, value, data):
        writes.append((addr - out, size, value))

    hook = player.cpu.hook_add(
        UC_HOOK_MEM_WRITE, record, begin=out - 8, end=out + 4 * 480 * 272 + 8
    )
    metrics = {}
    cases = pixels = 0
    for n in list(range(4, 481, 4)) + [480 * 272]:
        old = [rng.getrandbits(32) & mask for _ in range(n)]
        colors = [rng.getrandbits(32) for _ in range(n)]
        for mode in ["first", "still", "low_bits", "sparse", "dense"]:
            data = colors
            if mode == "still":
                data = old
            if mode == "low_bits":
                data = [a | (b & ~mask) for a, b in zip(old, colors)]
            if mode == "sparse":
                data = [
                    b if i % 31 == 0 else a for i, (a, b) in enumerate(zip(old, colors))
                ]
            expected = [x & mask for x in data]
            first = mode == "first"
            sentinel = b"\xcd" * 8
            for loc, words in [(src, data), (prev, old), (out, old)]:
                player.cpu.mem_write(loc - 8, sentinel + pack(words) + sentinel)
            writes.clear()
            before = player.ops
            changed = player.call(player.fn, src, prev, out, n, int(first))
            if n == 480:
                metrics[mode] = player.ops - before
            assert changed == int(first or old != expected)
            assert (
                player.cpu.mem_read(out - 8, 4 * n + 16)
                == sentinel + pack(expected) + sentinel
            )
            assert (
                player.cpu.mem_read(src - 8, 4 * n + 16)
                == sentinel + pack(data) + sentinel
            )
            shadow = struct.unpack("<%dI" % n, player.cpu.mem_read(prev, 4 * n))
            assert [x & mask for x in shadow] == expected
            assert (
                player.cpu.mem_read(prev - 8, 8) == sentinel
                and player.cpu.mem_read(prev + 4 * n, 8) == sentinel
            )
            assert writes == [
                (4 * i, 4, val)
                for i, val in enumerate(expected)
                if first or val != old[i]
            ]
            cases += 1
            pixels += n
    player.cpu.hook_del(hook)
    return dict(cases=cases, pixels=pixels, ops_480=metrics)


def heap_test(player):
    arena = 0x2300000
    assert player.call("tlsf_create_with_pool", arena, 2**20) == arena
    player.set_word("arena", arena)
    player.set_word("attempted", 1)
    player.set_word("h1ns_heap_reserved", 43 * 512 * 1024)
    rng = random.Random(1298)
    slots = {}

    def check(ptr, payload):
        assert ptr and not ptr % 8
        assert player.cpu.mem_read(ptr, len(payload)) == payload

    before = player.ops
    for i in range(9000):
        slot = rng.randrange(512)
        size = rng.choice(
            [
                4,
                8,
                12,
                16,
                20,
                24,
                28,
                36,
                40,
                48,
                52,
                60,
                68,
                96,
                120,
                124,
                127,
                128,
                256,
                1023,
            ]
        )
        if slot in slots:
            ptr, old = slots.pop(slot)
            check(ptr, old)
            if rng.randrange(3):
                player.call("h1ns_free", ptr)
                continue
            ptr = player.call("h1ns_realloc", ptr, size)
            check(ptr, old[:size])
        else:
            ptr = player.call("h1ns_malloc", size)
        assert ptr and not ptr % 8
        payload = rng.randbytes(size)
        player.cpu.mem_write(ptr, payload)
        slots[slot] = (ptr, payload)
    for ptr, payload in slots.values():
        check(ptr, payload)
        player.call("h1ns_free", ptr)
    ops = player.ops - before
    assert player.word("h1ns_heap_live") == player.word("h1ns_heap_blocks") == 0
    assert player.call("tlsf_check", arena) == 0
    assert player.call("tlsf_check_pool", player.call("tlsf_get_pool", arena)) == 0
    data = dict(ops=ops, peak=player.word("h1ns_heap_peak"), iterations=9000)
    if "bda_heap_storage" in player.sym:
        base = player.sym["bda_heap_storage"]
        assert base + 2621440 <= 0x81900000
        player.cpu.mem_write(base & 0x1FFFFFFF, b"\xa5" * 2621440)
        p = player.call("h1ns_malloc", 1536 * 1024)
        assert base <= p < base + 2621440
        player.cpu.mem_write(p & 0x1FFFFFFF, b"\x7c" * 256)
        assert player.call("h1ns_realloc", p, 4 * 1024 * 1024) == 0
        assert player.cpu.mem_read(p & 0x1FFFFFFF, 256) == b"\x7c" * 256
        player.call("h1ns_free", p)
        assert (
            player.call("tlsf_check", arena) == 0
            and player.call("tlsf_check_pool", base) == 0
        )
        player.call("h1ns_heap_release")
        assert player.word("h1ns_heap_live") == player.word("h1ns_heap_integrity") == 0
        data["reserve"] = (
            "allocation, failed growth, original data and release verified"
        )
    return data


def startup_test(player):
    """Stop at the first C call and check the clear loop against dirty RAM."""
    start, end = player.sym["__bss_start"], player.sym["__bss_end"]
    workspace, size = player.workspace
    assert start < end <= workspace and workspace + size <= 0x81900000
    assert start % 16 == end % 16 == 0 and workspace % 64 == 0
    stack = 0x027FF000
    cpu = player.cpu
    cpu.reg_write(UC_MIPS_REG_SP, stack)
    dirty = b"\xa5" * size
    cpu.mem_write(start & 0x1FFFFFFF, b"\xa5" * (end - start))
    cpu.mem_write(workspace & 0x1FFFFFFF, dirty)
    cpu.emu_start(
        player.sym["h1_bda_main"], player.sym["flash_native_begin"], count=2000000
    )
    assert cpu.reg_read(UC_MIPS_REG_PC) == player.sym["flash_native_begin"]
    assert cpu.reg_read(UC_MIPS_REG_SP) == end - 32
    assert cpu.reg_read(UC_MIPS_REG_A0) == stack
    # The assembly prologue saves its caller's stack just before entering C.
    expected = bytearray(end - start)
    struct.pack_into("<I", expected, len(expected) - 8, stack - 32)
    assert cpu.mem_read(start & 0x1FFFFFFF, len(expected)) == expected
    assert cpu.mem_read(workspace & 0x1FFFFFFF, size) == dirty
    return dict(cleared=end - start, untouched=size)


def pcm_test(player):
    "Exercise the real PCM code with a deterministic V1.41 cursor and submit stub."
    ring = player.sym["_ZL4ring"]
    descriptor = player.sym["_ZL10descriptor"]
    queue, node, submit = 0x82400000, 0x82401000, 0x82402000
    scratch = 0x02500000

    def write(addr, data):
        player.cpu.mem_write(addr & 0x1FFFFFFF, data)

    def read(addr, n):
        return bytes(player.cpu.mem_read(addr & 0x1FFFFFFF, n))

    # jr ra / li v0,1. The hook observes descriptor detach and resubmission.
    write(submit, pack([0x03E00008, 0x24020001]))
    write(queue, pack([node]))
    player.set_word("_ZL6submit", submit)
    player.set_word("_ZL5queue", queue)
    player.set_word("_ZL6active", 1)
    calls = []

    def on_submit(cpu, address, size, data):
        calls.append(cpu.reg_read(UC_MIPS_REG_A0 + 1))

    hook = player.cpu.hook_add(UC_HOOK_BLOCK, on_submit, begin=submit, end=submit + 4)
    trials = [
        (0, 6400, 512),
        (7890, 6100, 700),
        (2500, 6200, 100),
        (8100, 4200, 200),
        (0, 5000, 5000),
        (0, 8192, 0),
    ]
    for start, queued, consumed in trials:
        player.set_word("_ZL7playing", 1)
        player.set_word("_ZL13read_position", start)
        player.set_word("_ZL4used", (start + queued) % 8192)
        player.set_word("_ZL6queued", queued)
        raw = struct.pack("<8192H", *range(1, 8193))
        write(ring, raw)
        cursor = (start + consumed) % 8192
        write(node, pack([0, descriptor, ring + 2 * cursor]))
        remaining = queued - consumed
        wanted = (raw + raw)[cursor * 2 : (cursor + remaining) * 2]
        calls.clear()
        played = player.word("flash_pcm_played")
        player.call("flash_pcm_pause", scratch, 8192)
        assert calls == [0]
        assert player.word("flash_pcm_played") == played + consumed
        assert player.word("_ZL7playing") == 0
        assert player.word("_ZL6queued") == remaining
        assert player.word("_ZL4used") == remaining % 8192
        assert player.word("_ZL13read_position") == 0
        assert read(ring, 16384) == wanted.ljust(16384, b"\0")
        player.call("flash_pcm_resume")
        assert calls == ([0, descriptor] if remaining >= 4096 else [0])
        assert player.word("_ZL7playing") == int(remaining >= 4096)
        assert read(player.sym["flash_pcm_faults"], 12) == bytes(12)
        assert read(player.sym["flash_pcm_status"] + 4, 8) == bytes(8)
    player.cpu.hook_del(hook)
    return dict(pause_resume_cases=len(trials))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--build",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "build/player",
    )
    parser.add_argument(
        "tests", nargs="*", help="startup, lcd, heap or pcm. Default runs all four."
    )
    args = parser.parse_args()
    tests = {
        "startup": startup_test,
        "lcd": lcd_test,
        "heap": heap_test,
        "pcm": pcm_test,
    }
    if set(args.tests) - tests.keys():
        parser.error("Unknown test")
    if not __debug__:
        parser.error("Run without -O so assertions remain active")
    result = {}
    for name in args.tests or tests.keys():
        player = Player(args.build)
        result["bda_sha256"] = player.hash
        result[name] = tests[name](player)
    print(json.dumps(result, indent=2))
