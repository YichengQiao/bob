"""What tools/strip leaves of the Linux program starts, and its headers describe the file.

Usage: BOB=path/to/bob [BOB_WITH_SYMBOLS=path] python3 tools/strip/test_strip.py -v
"""
import bisect
import os
from pathlib import Path
import re
import shutil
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


def folded(data):
    """Whether the program starts at what `fold` in tools/strip writes."""
    start, = struct.unpack_from("<Q", data, 24)
    return data[start:start + 2] == b"\x31\xc9"


def made(data):
    """What the start of a folded program writes, by address, and where it goes on, for a program that is loaded at 0."""
    start, = struct.unpack_from("<Q", data, 24)
    to = lambda i: start + i + 4 + struct.unpack_from("<i", data, start + i)[0]
    at, page, writable, go_on = to(5), to(12), to(24), to(95)
    assert (to(36), to(43), to(77)) == (writable, 0, page)
    found = {}
    for address, size in ((page, PAGE), (writable, segments(data, LOAD)[-1][4])):
        out = bytearray()
        while True:
            skip, n = data[at:at + 2]
            out += bytes(skip) + data[at + 2:at + 2 + n]
            at += 2 + n
            if not n:
                break
        found[address] = out + bytes(min(size, 4 * PAGE) - len(out))
    place = 0
    for v, in struct.iter_unpack("<I", data[at:at + 4 * struct.unpack_from("<I", data, start + 48)[0]]):
        place += 8 * (v >> 21)
        struct.pack_into("<Q", found[writable], place, v & 0x1fffff)
        place += 8
    return found, go_on


def code(data):
    """The address and the bytes of the code, which may be some segments."""
    parts = [(a, data[o:o + n]) for f, o, a, n, _ in segments(data, LOAD) if f & 1]
    out = bytearray()
    for address, part in parts:
        out += b"\xcc" * (address - parts[0][0] - len(out)) + part
    return parts[0][0], bytes(out)


def packed(data, whole):
    """Whether tools/strip moved functions."""
    size = lambda data: sum(n for f, _, a, n, _ in segments(data, LOAD) if f & 1 and a)
    return size(data) + PAGE <= size(whole)


def functions(data):
    """The bytes of each function in the program's table of symbols, by address."""
    start, = struct.unpack_from("<Q", data, 40)
    count, = struct.unpack_from("<H", data, 60)
    found = {}
    for i in range(count):
        _, kind, _, _, offset, size = struct.unpack_from("<IIQQQQ", data, start + 64 * i)
        if kind == 2:
            for _, info, _, _, value, n in struct.iter_unpack("<IBBHQQ", data[offset:offset + size]):
                if info & 15 == 2:
                    found[value] = max(n, found.get(value, 0))
    return found


def listing(path):
    """The instructions of a program as objdump reads them: by address, the length and the text."""
    found = {}
    for line in subprocess.run(["objdump", "-d", "-z", "-w", path], capture_output=True, text=True, check=True).stdout.split("\n"):
        got = re.match(r"\s*([0-9a-f]+):\t([0-9a-f ]+?)\s*(?:\t(.*))?$", line)
        if got:
            found[int(got[1], 16)] = len(got[2].split()), (got[3] or "").strip()
    return found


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
            if b[3]:
                self.assertLessEqual(a[1] + a[3], b[1], "in the file")
            self.assertLessEqual(a[2] + a[4], b[2], "in memory")
        self.assertEqual(max(offset + filesz for _, offset, _, filesz, _ in loads), len(self.data))
        entry, = struct.unpack_from("<Q", self.data, 24)
        self.assertTrue(any(flags & 1 and a <= entry < a + n for flags, _, a, n, _ in loads))

    def test_the_start_writes_what_is_not_in_the_file(self):
        if not folded(self.data) or not WHOLE.is_file():
            self.skipTest("needs a folded program and bob_with_symbols")
        whole = WHOLE.read_bytes()
        found, go_on = made(self.data)
        if not packed(self.data, whole):
            self.assertEqual(go_on, struct.unpack_from("<Q", whole, 24)[0])
        self.assertEqual(relocations(self.data)[1][RELASZ], 0)
        before = memory(whole)
        for address, out in found.items():
            start = max(a for a in before if a <= address)
            old = bytearray(before[start][address - start:][:PAGE])
            old += bytes(PAGE - len(old))
            for place, info, target in struct.iter_unpack("<QQQ", relocations(whole)[0]):
                self.assertEqual(info, 8, "R_X86_64_RELATIVE")
                if address <= place < address + PAGE:
                    if packed(self.data, whole) and target >= code(whole)[0]:
                        # `test_the_code_does_the_same` follows this one.
                        target, = struct.unpack_from("<Q", out, place - address)
                    struct.pack_into("<Q", old, place - address, target)
            # The linker fills up the last page of a segment with 0xcc.
            self.assertEqual(out[:PAGE].rstrip(b"\0"), old.rstrip(b"\xcc").rstrip(b"\0"))
            self.assertFalse(any(out[PAGE:]))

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
        if not folded(self.data):
            self.assertEqual(relocations(self.data)[0], relocations(whole)[0])
        before = memory(whole)
        for flags, offset, address, filesz, _ in segments(self.data, LOAD):
            if address == 0:
                continue
            start = max(a for a in before if a <= address)
            old = before[start][address - start:]
            new = self.data[offset:offset + filesz]
            if flags & 1 and packed(self.data, whole):
                continue
            changed = sum(x != y for x, y in zip(old, new))
            # The two instructions that name the table have four bytes each for its address.
            self.assertLessEqual(changed, 8 if flags & 1 else 0, hex(address))

    def test_the_code_does_the_same(self):
        """From every place where the program is entered, the code and what it reads in it are those
        of the whole one, but for where things are."""
        if not WHOLE.is_file() or not shutil.which("objdump"):
            self.skipTest("needs bob_with_symbols and objdump")
        whole = WHOLE.read_bytes()
        if not packed(self.data, whole) or not folded(self.data):
            self.skipTest("nothing moved")
        start, old = code(whole)
        there, new = code(self.data)
        steps, sizes = listing(WHOLE), functions(whole)
        limits = sorted(sizes)
        i32 = lambda part, at: struct.unpack_from("<i", part, at)[0]
        made_here, go_on = made(self.data)
        # What the data lead to, there and here.
        todo = [(struct.unpack_from("<Q", whole, 24)[0], go_on)]
        filled = {}
        for page, out in made_here.items():
            filled.update((page + i, out[i:i + 8]) for i in range(0, len(out), 8))
        for place, _, target in struct.iter_unpack("<QQQ", relocations(whole)[0]):
            goes, = struct.unpack("<Q", filled[place])
            if start <= target < start + len(old):
                todo.append((target, goes))
            else:
                self.assertEqual(target, goes)
        # Functions with something behind them did not move, nor did that.
        for at, after in zip(limits, limits[1:] + [start + len(old)]):
            behind = old[at + sizes[at] - start + 15 & ~15:after - start].rstrip(b"\xcc") if sizes[at] else b""
            if behind:
                here = (at + sizes[at] + 15 & ~15) - there
                self.assertEqual(behind, new[here:here + len(behind)], hex(at))
                todo.append((at, at))
        # Any word there that may be a distance to a function finds it where it was.
        for at, after in zip(limits, limits[1:] + [start + len(old)]):
            low, high = at + sizes[at] - start, after - start
            if old[low:high].strip(b"\xcc"):
                for i in range(low, high - 7):
                    to = start + i + struct.unpack_from("<q", old, i)[0]
                    if to in sizes:
                        todo.append((to, to))
        (table, named) = relocations(whole)
        tables = named[RELA], named[RELA] + len(table)
        seen, count, named = {}, 0, []
        while todo:
            a, b = todo.pop()
            if a in seen:
                self.assertEqual(seen[a], b, hex(a))
                continue
            # One function's code from here on, up to where it never goes on.
            first = limits[bisect.bisect_right(limits, a) - 1]
            end = first + sizes[first]
            while a < end:
                if a in seen:
                    self.assertEqual(seen[a], b, hex(a))
                    break
                self.assertTrue(a in steps, hex(a))
                n, text = steps[a]
                seen[a] = b
                here = old[a - start:a - start + n]
                there_too = new[b - there:b - there + n]
                op = [x for x in text.split() if x not in ("bnd", "notrack", "lock", "rep", "repz", "repnz", "data16", "cs")][0]
                count += 1
                far = re.search(r"# (?:0x)?([0-9a-f]+)", text)
                branch = (op[0] == "j" or op in ("call", "loop")) and "*" not in text
                if far:
                    self.assertEqual(here[:-4], there_too[:-4], hex(a))
                    target, goes = a + n + i32(here, n - 4), b + n + i32(there_too, n - 4)
                    self.assertEqual(target, int(far[1], 16))
                    if not first < target < end:
                        if start <= target < start + len(old) and target in sizes:
                            todo.append((target, goes))
                        elif target in tables and goes != target:
                            # The table of relocations, which is empty now: from its start to its start.
                            named.append(goes)
                        else:
                            self.assertEqual(target, goes, hex(a))
                    elif re.match(r"movslq (0x0)?\(%" + text.split("#")[0].split("%")[-1].strip() + ",", steps[a + n][1]):
                        # A table of jumps, up to the first row that leads out of the instructions.
                        row = 0
                        while target + 4 * row + 4 <= end:
                            by = i32(old, target - start + 4 * row)
                            if not first <= target + by < target or target + by not in steps:
                                break
                            self.assertEqual(by, i32(new, goes - there + 4 * row))
                            todo.append((target + by, goes + by))
                            row += 1
                        self.assertTrue(row)
                    else:
                        # Constants, from 16 bytes on after this address up to the function's end.
                        n16 = end - target - 16
                        self.assertGreater(n16, 0)
                        self.assertEqual(old[target + 16 - start:end - start], new[goes + 16 - there:goes + 16 - there + n16], hex(a))
                elif branch:
                    wide = n >= 5
                    by = i32(here, n - 4) if wide else struct.unpack("<b", here[-1:])[0]
                    target = a + n + by
                    if op == "jmp" and wide and not first <= target < end and there_too[:1] != here[:1]:
                        # The jump is gone: what it led to is right here.
                        todo.append((target, b))
                        break
                    cut = n - (4 if wide else 1)
                    self.assertEqual(here[:cut], there_too[:cut], hex(a))
                    if target == end and target not in sizes:
                        # Behind the function: a trap.
                        here_too = b + n + (i32(there_too, n - 4) if wide else struct.unpack("<b", there_too[-1:])[0])
                        self.assertEqual((old[target - start], new[here_too - there]), (0xcc, 0xcc))
                    else:
                        todo.append((target, b + n + (i32(there_too, n - 4) if wide else struct.unpack("<b", there_too[-1:])[0])))
                    if op == "jmp":
                        break
                else:
                    self.assertEqual(here, there_too, hex(a))
                    if op in ("ret", "ud2") or op == "jmp":
                        break
                a, b = a + n, b + n
        self.assertGreater(count, 100000)
        self.assertEqual(named, 2 * [relocations(self.data)[1][RELA]])

    def test_data_are_written_at_the_start(self):
        """The writable data are not in the file: a list behind the start tells what they hold."""
        load = segments(self.data, LOAD)[-1]
        if load[3] or folded(self.data):
            self.skipTest("the data are in the file, or `fold` wrote the start")
        start, = struct.unpack_from("<Q", self.data, 24)
        far, near, count = [struct.unpack_from("<I", self.data, start + at)[0] for at in (10, 3, 15)]
        self.assertEqual(start + 14 + far, load[2])
        at, made = start + 7 + near, bytearray()
        for skip, x in struct.iter_unpack("BB", self.data[at:at + 2 * count]):
            made += bytes(skip) + bytes([x])
        self.assertEqual(at + 2 * count, segments(self.data, LOAD)[0][3])
        if not WHOLE.is_file():
            self.skipTest("needs bob_with_symbols")
        whole = WHOLE.read_bytes()
        data = memory(whole)[load[2]]
        self.assertEqual(bytes(made), data[:len(made)])
        # The linker fills up the last page with 0xcc.
        self.assertFalse(any(data[len(made):].rstrip(b"\xcc")))
        # It goes on where the whole program starts.
        back, = struct.unpack_from("<I", self.data, start + 30)
        self.assertEqual(start + 34 + back, struct.unpack_from("<Q", whole, 24)[0])

    def test_it_starts(self):
        for args, text in ((["--version"], None), (["eval", "--json"], "box(10,20,30)\n")):
            done = subprocess.run([BOB, *args], input=text, capture_output=True, text=True, timeout=20)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(done.stdout)


if __name__ == "__main__":
    unittest.main()
