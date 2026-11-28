"""The rewriter's spin wait search (patch_nso.py "Spin waits") on hand-assembled AArch64 loops, without game files."""

import ast
import re
import struct
import sys
import unittest
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG

TOOLS = Path(__file__).resolve().parents[1]
# patch_nso.py is a command-line program whose top level loads and rewrites an image: compile only the spin wait search and its constants
tree = ast.parse((TOOLS / "patch_nso.py").read_text())
FUNCS = {
    "spin_ins",
    "spin_norm",
    "spin_rw",
    "spin_kind",
    "spin_rmw",
    "spin_lock",
    "spin_store",
    "spin_quick",
    "spin_region",
    "spin_region1",
}
CONSTS = {
    "SPIN_PATHS",
    "SPIN_STEPS",
    "SPIN_STORES",
    "SPIN_LSE",
    "SPIN_BAD",
    "SPIN_STOP",
}
body = [
    n
    for n in tree.body
    if (isinstance(n, ast.FunctionDef) and n.name in FUNCS)
    or (isinstance(n, ast.ClassDef) and n.name == "SpinNo")
    or (
        isinstance(n, ast.Assign)
        and any(
            isinstance(t, ast.Tuple)
            and any(getattr(e, "id", None) in CONSTS for e in t.elts)
            or getattr(t, "id", None) in CONSTS
            for t in n.targets
        )
    )
]

# A job queue poll (the shape of Breath of the Wild's main+0xef6354): take the queue's spin lock, look whether the wait is over, release the lock, again.
#   0x00 T:  cbz x20, X                 0x2c     str w12, [x20, #0x100]     0x50     ldr w13, [x21, #0x90]      (the wait is over: take an item,
#   0x04     str w11, [x20, #0x100]     0x30     ldrb w14, [x21, #0x98]     0x54     sub w8, w13, w25            store the new cursor, release
#   0x08 L0: ldr w14, [x9]              0x34     cmp w0, #0                 0x58     add w15, w8, w25            and leave)
#   0x0c     cmp w14, #1                0x38     ccmp w14, #0, #4, ne       0x5c     str w15, [x21, #0x94]
#   0x10     b.eq L0                    0x3c     ldr w25, [x21, #0x94]      0x60     cset w13, hs
#   0x14 L1: ldaxr w14, [x9]            0x40     ccmp w25, #0, #0, ne       0x64     b U
#   0x18     cbz w14, L2                0x44     cset w14, gt               0x68 C:  clrex
#   0x1c     clrex                      0x48     cmp w14, #1                0x6c U:  ldxr w15, [x9] / cmp w15, #1 / b.ne C
#   0x20     b L1                       0x4c     b.ne U                     0x78     stlxr w15, wzr, [x9] / cbnz w15, U
#   0x24 L2: stxr w14, w10, [x9] / cbnz w14, L1                             0x80     cbz w14, T          0x84 X: ret
POLL = [
    0xB4000434,
    0xB901028B,
    0xB940012E,
    0x710005DF,
    0x54FFFFC0,
    0x885FFD2E,
    0x3400006E,
    0xD5033F5F,
    0x17FFFFFD,
    0x880E7D2A,
    0x35FFFF6E,
    0xB901028C,
    0x394262AE,
    0x7100001F,
    0x7A4019C4,
    0xB94096B9,
    0x7A401B20,
    0x1A9FD7EE,
    0x710005DF,
    0x54000101,
    0xB94092AD,
    0x4B1901A8,
    0x0B19010F,
    0xB90096AF,
    0x1A9F37ED,
    0x14000002,
    0xD5033F5F,
    0x885F7D2F,
    0x710005FF,
    0x54FFFFA1,
    0x880FFD3F,
    0x35FFFF8F,
    0x34FFFC0E,
    0xD65F03C0,
]


def region(words, T, bes):
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    scope = {
        "re": re,
        "struct": struct,
        "ARM64_OP_IMM": ARM64_OP_IMM,
        "ARM64_OP_MEM": ARM64_OP_MEM,
        "ARM64_OP_REG": ARM64_OP_REG,
        "IMG": struct.pack("<" + "I" * len(words), *words) + bytes(64),
        "md": md,
        "spin_dec": {},
        "DATA_BLOCKS": [],
        "spin_touched": set(),
    }
    exec(
        compile(
            ast.Module(body=body, type_ignores=[]), str(TOOLS / "patch_nso.py"), "exec"
        ),
        scope,
    )
    return scope["spin_region"](T, bes)


def patched(**at):
    w = list(POLL)
    for off, word in at.items():
        w[int(off[1:], 16) // 4] = word
    return w


class SpinWaits(unittest.TestCase):
    def test_lock_poll_without_clrex(self):
        # The same poll as Breath of the Wild 1.6.0's compiler writes it (main+0x12c0e48): the acquire's failed test and the release's failed compare go straight back to
        # the exclusive load (0x18 cbnz w14, L1; 0x74 b.ne U), no clrex; two nops keep the branches below in place
        w = patched(
            o18=0x35FFFFEE,
            o1c=0x880E7D2A,
            o20=0x35FFFFAE,
            o24=0xD503201F,
            o28=0xD503201F,
            o74=0x54FFFFC1,
        )
        g = region(w, 0, [0x80])
        self.assertIsNotNone(g)
        self.assertEqual(g["valid"], {0x80})
        self.assertNotIn(0x5C, g["R"])
        # no release on the path that skips it; a release of another address; a failed store retried somewhere else than its load
        for off, word in [(0x4C, 0x540001A1), (0x78, 0x880FFD5F), (0x20, 0x35FFFF8E)]:
            broken = list(w)
            broken[off // 4] = word
            self.assertIsNone(region(broken, 0, [0x80]))

    def test_lock_wait_without_poll(self):
        # A lock that heads no poll: its own retry loop waits for the holder, a spin wait as before the lock rules (Mario vs. Donkey Kong's locks, main+0x470fa8)
        #   0x00 L: ldaxr w8, [x0] / cbnz w8, L / stxr w9, w10, [x0] / cbnz w9, L / ret
        acq = [0x885FFC08, 0x35FFFFE8, 0x88097C0A, 0x35FFFFA9, 0xD65F03C0]
        g = region(acq, 0, [0x4, 0xC])
        self.assertEqual((g["valid"], g["R"]), ({0x4}, [0x0, 0x4]))
        #   0x00 U: ldxr w8, [x0] / cmp w8, #1 / b.ne U / stlxr w9, wzr, [x0] / cbnz w9, U / ret
        rel = [0x885F7C08, 0x7100051F, 0x54FFFFC1, 0x8809FC1F, 0x35FFFF89, 0xD65F03C0]
        g = region(rel, 0, [0x8, 0x10])
        self.assertEqual((g["valid"], g["R"]), ({0x8}, [0x0, 0x4, 0x8]))

    def test_lock_poll_headed_by_its_acquire(self):
        # The acquire is the poll's head: the poll is the region, the acquire's own branches back stay inside it
        #   0x00 T: ldaxr w8, [x0] / cbnz w8, T / stxr w9, w10, [x0] / cbnz w9, T
        #   0x10    ldr w11, [x1]
        #   0x14 U: ldxr w8, [x0] / cmp w8, #1 / b.ne U / stlxr w9, wzr, [x0] / cbnz w9, U
        #   0x28    cbz w11, T / ret
        w = [
            0x885FFC08,
            0x35FFFFE8,
            0x88097C0A,
            0x35FFFFA9,
            0xB940002B,
            0x885F7C08,
            0x7100051F,
            0x54FFFFC1,
            0x8809FC1F,
            0x35FFFF89,
            0x34FFFECB,
            0xD65F03C0,
        ]
        g = region(w, 0, [0x4, 0xC, 0x28])
        self.assertEqual(g["valid"], {0x28})
        self.assertEqual(
            region(w, 0x14, [0x1C, 0x24])["valid"], {0x1C}
        )  # the release's retry loop is still a spin wait of its own

    def test_lock_poll_is_a_wait(self):
        g = region(POLL, 0, [0x80])
        self.assertIsNotNone(g)
        self.assertEqual(g["valid"], {0x80})
        self.assertNotIn(
            0x5C, g["R"]
        )  # the path that takes an item stores a new cursor: not part of the wait
        self.assertEqual(
            {g["nodes"][a]["kind"] for a in g["R"]} >= {"acq", "rel", "tst", "stc"},
            True,
        )

    def test_store_of_a_changing_value(
        self,
    ):  # the wait path stores w14, which the pass writes
        self.assertIsNone(region(patched(o2c=0xB901028E), 0, [0x80]))

    def test_lock_not_released(
        self,
    ):  # the wait path skips the release (b.ne U → b.ne to the back-edge)
        self.assertIsNone(region(patched(o4c=0x540001A1), 0, [0x80]))

    def test_nothing_polled(
        self,
    ):  # str xzr, [x8]; b back: stores of a constant and no load
        self.assertIsNone(region([0xF900011F, 0x17FFFFFF], 0, [4]))

    def test_plain_test_loop(self):  # ldr w8, [x0]; cbz w8, back
        g = region([0xB9400008, 0x34FFFFE8], 0, [4])
        self.assertIsNotNone(g)
        self.assertEqual(g["valid"], {4})


if __name__ == "__main__":
    unittest.main()
