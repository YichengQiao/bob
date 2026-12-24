#!/usr/bin/env python3
"""Print the pair table of `t!` (PAIRS in src/text.rt) that suits the texts now in the sources.

The table need not follow each change of a text: every text can be written with any table. A new one
saves a little when many texts have changed. Paste what this prints over the old one.
"""
import collections, pathlib, re

SRC = pathlib.Path(__file__).resolve().parents[2] / "src"


def texts():
    found = set()
    for path in SRC.glob("*.rt"):
        for text in re.findall(r'\bt!\("((?:[^"\\]|\\.)*)"\)', path.read_text()):
            found.add(re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]), text))
    return [list(t.encode()) for t in sorted(found) if t != "..."]


def pairs(texts):
    """The most frequent pair of bytes becomes one byte, 128 times over."""
    table = []
    for code in range(128, 256):
        count = collections.Counter()
        for t in texts:
            last = None
            for p in zip(t, t[1:]):
                # In aaa there is one pair, not two.
                last = None if p == last else p
                if last:
                    count[p] += 1
        best = min(count, key=lambda p: (-count[p], p))
        table += best
        for t in texts:
            i = 0
            while i + 1 < len(t):
                if (t[i], t[i + 1]) == best:
                    t[i : i + 2] = [code]
                i += 1
    return table


if __name__ == "__main__":
    all_texts = texts()
    table = pairs(all_texts)
    print('const PAIRS: &[u8; 256] = b"%s";' % "".join(chr(b) if 32 <= b < 127 and b not in (34, 92) else "\\x%02x" % b for b in table))
    print("//", len(all_texts), "texts in", sum(map(len, all_texts)), "bytes")
