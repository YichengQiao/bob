"""What tools/strip leaves of the Linux program starts, and its headers describe the file.

Usage: BOB=path/to/bob [BOB_WITH_SYMBOLS=path] python3 tools/strip/test_strip.py -v
"""
import os
from pathlib import Path
import struct
import subprocess
import unittest

BIN = Path(__file__).resolve().parents[2] / "bazel-bin"
BOB = Path(os.environ.get("BOB", BIN / "bob")).resolve()
WHOLE = Path(os.environ.get("BOB_WITH_SYMBOLS", BIN / "bob_with_symbols"))
LOAD, DYNAMIC, PAGE = 1, 2, 4096
RELA, RELASZ, RELAENT = 7, 8, 9


def segments(data, kind):
    """(flags, offset, address, bytes in the file, bytes in memory) of each segment of a kind."""
    start, = struct.unpack_from("<Q", data, 32)
    size, count = struct.unpack_from("<HH", data, 54)
    found = []
    for i in range(count):
        t, flags, offset, address, _, filesz, memsz, _ = struct.unpack_from("<IIQQQQQQ", data, start + i * size)
        if t == kind:
            found.append((flags, offset, address, filesz, memsz))
    return found


def memory(data):
    """What the loader reads from the file, by address."""
    return {address: data[offset:offset + filesz] for _, offset, address, filesz, _ in segments(data, LOAD)}


def relocations(data):
    """The table of relocations, as the dynamic segment names it."""
    (_, offset, _, size, _), = segments(data, DYNAMIC)
    named = dict(struct.iter_unpack("<QQ", data[offset:offset + size]))
    for start, part in memory(data).items():
        if start <= named[RELA] < start + len(part):
            at = named[RELA] - start
            return part[at:at + named[RELASZ]], named
    raise AssertionError("no segment holds the table of relocations")


class Strip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = BOB.read_bytes()

    def test_headers_describe_the_file(self):
        self.assertEqual(self.data[:6], b"\x7fELF\x02\x01")
        self.assertEqual(struct.unpack_from("<Q", self.data, 40), (0,))
        self.assertEqual(struct.unpack_from("<HH", self.data, 60), (0, 0))
        loads = segments(self.data, LOAD)
        for flags, offset, address, filesz, memsz in loads:
            self.assertEqual(offset % PAGE, address % PAGE)
            self.assertLessEqual(filesz, memsz)
            self.assertNotEqual(flags & 3, 3, "writable and executable")
        for a, b in zip(loads, loads[1:]):
            self.assertLessEqual(a[1] + a[3], b[1], "in the file")
            self.assertLessEqual(a[2] + a[4], b[2], "in memory")
        self.assertEqual(max(offset + filesz for _, offset, _, filesz, _ in loads), len(self.data))
        entry, = struct.unpack_from("<Q", self.data, 24)
        self.assertTrue(any(flags & 1 and a <= entry < a + n for flags, _, a, n, _ in loads))

    def test_table_of_relocations_is_whole(self):
        table, named = relocations(self.data)
        self.assertEqual(len(table), named[RELASZ])
        self.assertEqual(named[RELAENT], 24)
        for _, info, _ in struct.iter_unpack("<QQQ", table):
            self.assertEqual(info, 8, "R_X86_64_RELATIVE")

    def test_nothing_that_the_program_reads_is_lost(self):
        if not WHOLE.is_file():
            self.skipTest("needs bob_with_symbols")
        whole = WHOLE.read_bytes()
        self.assertEqual(relocations(self.data)[0], relocations(whole)[0])
        before = memory(whole)
        for flags, offset, address, filesz, _ in segments(self.data, LOAD):
            if address == 0:
                continue
            start = max(a for a in before if a <= address)
            old = before[start][address - start:]
            new = self.data[offset:offset + filesz]
            changed = sum(x != y for x, y in zip(old, new))
            # The two instructions that name the table have four bytes each for its address.
            self.assertLessEqual(changed, 8 if flags & 1 else 0, hex(address))

    def test_it_starts(self):
        for args, text in ((["--version"], None), (["eval", "--json"], "box(10,20,30)\n")):
            done = subprocess.run([BOB, *args], input=text, capture_output=True, text=True, timeout=20)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(done.stdout)


if __name__ == "__main__":
    unittest.main()
