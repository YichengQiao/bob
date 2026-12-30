#!/usr/bin/env python3
"""Rewrite the colours of .pipe scripts written for Bob before 1.0, which read colours as
linear light, as sRGB numbers (as Bob 1.0 and CSS read them), so they look the same.

    python3 tools/srgb_convert.py a.pipe b.pipe ...    rewrite in place
    python3 tools/srgb_convert.py --check a.pipe ...   list the files still to convert

Converts number tuples (and single numbers) given to color=, color2=, emissive=, edge=,
sss_color=, fog_color=, sun_color=, to top=, horizon=, bottom= and glow= inside world() or
sky(), and the RGB numbers of color(), including named channels. Alpha stays. Each converted file
gets a marker line and is skipped next time. A colour built from an expression is left as it
is, with a warning.
"""
import re
import sys

MARK = "# colours: sRGB"
ANY = {"color", "color2", "emissive", "edge", "sss_color", "fog_color", "sun_color"}
SKY = {"top", "horizon", "bottom", "glow"}
GAP = r"(?:\s|#.*\n)*"
NUMBER = r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
NUM = re.compile(GAP + "(" + NUMBER + ")" + GAP + "$")
STR = re.compile(r"\"[^\"]*\"|'[^']*'")
ARG_TOKEN = re.compile(STR.pattern + r"|#.*|[][(){},]")
CALL_TOKEN = re.compile(ARG_TOKEN.pattern + r"|\b([A-Za-z_]\w*)" + GAP + r"=(?!=)")
# What follows a value that is only a part of an expression, as in (r, g, b) * k.
MORE = re.compile(GAP + r"([-+*/%<>=!|\[]|(if|and|or)\b)")
WORD = re.compile(r"([A-Za-z_]\w*)\s*")
EQUAL = re.compile(r"=(?!=)" + GAP)
VALUE = re.compile(NUMBER)


def srgb(c):
    """Linear to sRGB, rounded to 3 decimals (4 if that is far closer for a dark value)."""
    s = 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
    lin = lambda x: x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
    r = round(s, 3)
    if c > 0 and abs(lin(r) - c) > 0.01 * c:
        r = round(s, 4)
    return f"{r:.4f}".rstrip("0").rstrip(".") if r else "0"


def arguments(text, start, pos=None):
    """Spans of tuple items or color() channels, plus the closing parenthesis."""
    out, depth, first = [], 0, start + 1
    key = None
    for m in CALL_TOKEN.finditer(text, first):
        ch = m.group()
        if not depth and (ch in ",)" or (pos is not None and m[1])):
            # A keyword may follow another keyword without a comma.
            if pos is None or key in ("r", "g", "b"):
                out.append((first, m.start()))
            elif key is None and not m[1]:
                if pos == 0 and NUM.match(text[first:m.start()]):
                    pos = 1  # bare color(r, g, b)
                if 1 <= pos <= 3:
                    out.append((first, m.start()))
                pos += 1
            if ch == ")":
                return out, m.start()
            first, key = m.end(), m[1]
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
    return [], len(text)


def conv_items(text, start, end, spans, where, warn, scan=None):
    out = []
    for a, b in spans[:3]:
        out.append(scan(start, a) if scan else text[start:a])
        it = text[a:b]
        number = NUM.match(it)
        if number:
            lo, hi = number.span(1)
            out.append(it[:lo] + srgb(float(number[1])) + it[hi:])
        else:
            out.append(it)
            if it.strip():
                warn(f"{where}: colour part {it.strip()!r} is an expression, left linear")
        start = b
    return "".join(out) + (scan(start, end) if scan else text[start:end])


def convert(text, name, start_line=1):
    warns = []
    warn = lambda m: warns.append(f"{name}: {m}")
    out, i, stack, n = [], 0, [], len(text)
    line = start_line
    after_pipe = False
    while i < n:
        ch = text[i]
        if ch == "#":
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(text[i:j])
            i = j
            continue
        piped = after_pipe
        if not ch.isspace():
            after_pipe = ch == "|"
        if ch in "\"'":
            j = text.find(ch, i + 1)
            j = n - 1 if j < 0 else j
            out.append(text[i:j + 1])
            line += text.count("\n", i, j + 1)
            i = j + 1
            continue
        m = WORD.match(text, i)
        if m and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] in "_.")):
            word, rest = m.group(1), m.end()
            call = stack[-1] if stack else ""
            kw = EQUAL.match(text, rest)
            is_col = word in ANY or (word in SKY and call in ("world", "sky"))
            if kw and is_col and stack:
                v = kw.end()
                if v < n and text[v] == "(":
                    items, j = arguments(text, v)
                    if items and not MORE.match(text, j + 1):
                        out.append(conv_items(text, i, j + 1, items, f"line {line}", warn))
                        line += text[i:j + 1].count("\n")
                        i = j + 1
                        continue
                nm = VALUE.match(text, v)
                if nm and not MORE.match(text, nm.end()):
                    out.append(text[i:v] + srgb(float(nm.group(0))))
                    line += text[i:v].count("\n")
                    i = nm.end()
                    continue
                s = STR.match(text, v)  # "#rrggbb" alone is sRGB already
                if not s or MORE.match(text, s.end()):
                    warn(f"line {line}: {word}= is not plain numbers, left linear")
            if word == "color" and rest < n and text[rest] == "(" and not kw:
                # Keywords do not consume a position. A pipe supplies position 0 (the part).
                items, j = arguments(text, rest, pos=1 if piped else 0)
                if len(items) >= 3:
                    sub_line = line + text.count("\n", i, rest + 1)
                    pos_line = rest + 1
                    def scan(lo, hi):
                        nonlocal sub_line, pos_line
                        if lo == hi:
                            return ""
                        sub_line += text.count("\n", pos_line, lo)
                        pos_line = lo
                        sub, sub_warns = convert(text[lo:hi], name, sub_line)
                        warns.extend(sub_warns)
                        return sub
                    out.append(text[i:rest + 1] + conv_items(text, rest + 1, j, items, f"line {line}", warn, scan) + ")")
                    line += text[i:j + 1].count("\n")
                    i = j + 1
                    continue
                a, b = items[-1] if items else (j, j)
                last = text[a:b].strip()
                s = STR.match(last)
                if last and (not s or MORE.match(last, s.end())):
                    warn(f"line {line}: color() is not called with three plain numbers, left linear")
            out.append(text[i:rest])
            line += text[i:rest].count("\n")
            if rest < n and text[rest] == "(":
                stack.append(word)
                out.append("(")
                rest += 1
            i = rest
            continue
        if ch == "(":
            stack.append("")
        elif ch == ")" and stack:
            stack.pop()
        elif ch == "\n":
            line += 1
        out.append(ch)
        i += 1
    return "".join(out), warns


def main(argv):
    check = "--check" in argv
    files = [a for a in argv if a != "--check"]
    todo = 0
    for f in files:
        # newline="" keeps the file's own line endings: text mode would turn CRLF
        # into LF on the way in and the platform's ending on the way out.
        with open(f, encoding="utf-8", newline="") as source:
            text = source.read()
        if MARK in text and any(m.group().startswith(MARK) for m in ARG_TOKEN.finditer(text)):
            continue
        new, warns = convert(text, f)
        for w in warns:
            print("warning:", w, file=sys.stderr)
        if new == text:
            continue
        if check:
            todo += 1
            print(f)
            continue
        eol = "\r\n" if "\r\n" in text else "\n"
        if not new.endswith("\n"):
            new += eol
        with open(f, "w", encoding="utf-8", newline="") as target:
            target.write(new + MARK + " (tools/srgb_convert.py)" + eol)
    return 1 if check and todo else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
