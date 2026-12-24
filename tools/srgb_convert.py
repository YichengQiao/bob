#!/usr/bin/env python3
"""Rewrite the colours of .pipe scripts written for Bob before 1.0, which read colours as
linear light, as sRGB numbers (as Bob 1.0 and CSS read them), so they look the same.

    python3 tools/srgb_convert.py a.pipe b.pipe ...    rewrite in place
    python3 tools/srgb_convert.py --check a.pipe ...   list the files still to convert

Converts number tuples (and single numbers) given to color=, color2=, emissive=, edge=,
sss_color=, fog_color=, sun_color=, to top=, horizon=, bottom= and glow= inside world() or
sky(), and the numbers of color(r, g, b); a fourth number (alpha) stays. Each converted file
gets a marker line and is skipped next time. A colour built from an expression is left as it
is, with a warning.
"""
import re
import sys

MARK = "# colours: sRGB"
ANY = {"color", "color2", "emissive", "edge", "sss_color", "fog_color", "sun_color"}
SKY = {"top", "horizon", "bottom", "glow"}
NUM = re.compile(r"\s*-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?\s*$")


def srgb(c):
    """Linear to sRGB, rounded to 3 decimals (4 if that is far closer for a dark value)."""
    s = 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
    lin = lambda x: x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
    r = round(s, 3)
    if c > 0 and abs(lin(r) - c) > 0.01 * c:
        r = round(s, 4)
    return f"{r:.4f}".rstrip("0").rstrip(".") if r else "0"


def split_args(s):
    """Top-level comma split of the text inside one pair of brackets."""
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


def conv_items(items, where, warn):
    done = []
    for i, it in enumerate(items):
        if i < 3 and NUM.match(it):
            lead = it[: len(it) - len(it.lstrip())]
            trail = it[len(it.rstrip()):]
            done.append(lead + srgb(float(it)) + trail)
        else:
            if i < 3 and it.strip():
                warn(f"{where}: colour part {it.strip()!r} is an expression, left linear")
            done.append(it)
    return done


def convert(text, name):
    warns = []
    warn = lambda m: warns.append(f"{name}: {m}")
    out, i, stack, n = [], 0, [], len(text)
    line = 1
    while i < n:
        ch = text[i]
        if ch == "#":
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(text[i:j])
            i = j
            continue
        if ch == '"':
            j = text.find('"', i + 1)
            j = n - 1 if j < 0 else j
            out.append(text[i:j + 1])
            i = j + 1
            continue
        m = re.match(r"([A-Za-z_]\w*)(\s*)", text[i:])
        if m and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] in "_.")):
            word, rest = m.group(1), i + m.end()
            call = stack[-1] if stack else ""
            kw = re.match(r"=(?!=)\s*", text[rest:])
            is_col = word in ANY or (word in SKY and call in ("world", "sky"))
            if kw and is_col and stack:
                v = rest + kw.end()
                if v < n and text[v] == "(":
                    depth, j = 0, v
                    while j < n:
                        depth += text[j] == "("
                        depth -= text[j] == ")"
                        if depth == 0:
                            break
                        j += 1
                    items = conv_items(split_args(text[v + 1:j]), f"line {line}", warn)
                    out.append(text[i:v + 1] + ",".join(items) + ")")
                    line += text[i:j + 1].count("\n")
                    i = j + 1
                    continue
                nm = re.match(r"-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?", text[v:])
                if nm:
                    out.append(text[i:v] + srgb(float(nm.group(0))))
                    i = v + nm.end()
                    continue
            if word == "color" and rest < n and text[rest] == "(" and not kw:
                depth, j = 0, rest
                while j < n:
                    depth += text[j] == "("
                    depth -= text[j] == ")"
                    if depth == 0:
                        break
                    j += 1
                items = split_args(text[rest + 1:j])
                # color(r, g, b[, a]) or color(part, r, g, b[, a]) or color((r, g, b))
                k = 1 if items and not NUM.match(items[0]) and len(items) >= 4 else 0
                if len(items) - k >= 3:
                    items[k:k + 3] = conv_items(items[k:k + 3], f"line {line}", warn)
                    out.append(text[i:rest + 1] + ",".join(items) + ")")
                    line += text[i:j + 1].count("\n")
                    i = j + 1
                    continue
            out.append(text[i:rest])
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
        if MARK in text:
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
