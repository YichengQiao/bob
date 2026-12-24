#!/usr/bin/env python3
"""Persistent JSON Lines editing on top of stock `bob eval` (docs/SESSION.md)."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

MAX_LINE = 4 * 1024 * 1024
HISTORY = 16
UNITS = ("m", "cm", "mm", "um", "in", "ft")
# A convenience guard, not a sandbox: a session script has no reason to read a mesh.
LOADS = re.compile(r"\b(load|import)\s*\(")
SET_UNIT = re.compile(r"\bunits\(\s*\"(\w+)\"")


def bob_string(value):
    # Bob reads strings literally. A double quote needs a single-quoted fragment.
    return ''' + '"' + '''.join(f'"{piece}"' for piece in value.split('"'))


class Session:
    def __init__(self, bob, unit, outputs):
        self.bob, self.unit, self.outputs = bob, unit, outputs
        self.revision, self.exported = 0, None
        self.reset()

    def reset(self):
        # A state is (accepted scripts, their parts, their log length).
        self.state = ((), {}, 0)
        self.undo, self.redo, self.saves = [], [], []

    def run(self, scripts, out=None, part=""):
        """Evaluate the whole history; write `out` only if that succeeds."""
        source = [f'units("{self.unit}")', *scripts]
        with tempfile.TemporaryDirectory(dir=out and out.parent, prefix=".bob-") as tmp:
            args, staged = [self.bob, "eval", "--full"], None
            if out:
                if part:
                    others = [name for name in self.state[1] if name != part]
                    source += [f"del({bob_string(name)})" for name in others]
                staged = Path(tmp, "out" + out.suffix)
                args += ["--scene", "--out", str(staged)]
            # shortcut: every request re-runs the history; cache in Bob if models get slow.
            proc = subprocess.run([*args, "-"], input="\n".join(source).encode(),
                                  capture_output=True, timeout=600)
            try:
                report = json.loads(proc.stdout)
            except ValueError:
                raise ValueError(proc.stderr.decode(errors="replace").strip() or "bob failed")
            if not report.get("ok"):
                raise ValueError(report.get("error", "bob failed"))
            if staged:
                if part and set(report["parts"]) != {part}:
                    raise ValueError("export did not isolate the requested part")
                os.replace(staged, out)
        return report

    def output(self, request):
        path = self.outputs.get(request.get("out"))
        if path is None:
            raise ValueError("session output must be declared with --out at launch")
        return path

    def request(self, request):
        op = request.get("op")
        if "revision" in request and request["revision"] != self.revision:
            raise ValueError("stale revision")
        if "out" in request and op not in ("eval", "export"):
            raise ValueError("out requires eval or export")
        if "params" in request or "view" in request:
            raise ValueError("parameter overrides and views are not supported")
        scripts, parts, seen = self.state
        log, exported = [], False
        if op in ("eval", "query"):
            script = request.get("script")
            if not isinstance(script, str):
                raise ValueError("script must be a string")
            if LOADS.search(script):
                raise ValueError("session scripts cannot load mesh assets")
            scripts += (script,)
            out = self.output(request) if "out" in request else None
            report = self.run(scripts, out)
            log = report["log"][seen:] + report["warnings"]
            if op == "query":
                return self.reply(report["parts"], log, False)
            exported = out is not None
            self.undo = (self.undo + [self.state])[-HISTORY:]
            self.redo = []
            self.state = (scripts, report["parts"], len(report["log"]))
        elif op == "lint":
            log = [f"{name}: solid is not watertight"
                   for name, p in parts.items() if not p["watertight"]]
        elif op == "export":
            out, part = self.output(request), request.get("part", "")
            if not parts or (part and part not in parts):
                raise ValueError("no matching part to export")
            self.run(scripts, out, part)
            exported = True
        elif op == "checkpoint":
            name = request.get("name")
            if not isinstance(name, str) or not 0 < len(name.encode()) <= 128:
                raise ValueError("checkpoint name must be 1 to 128 bytes")
            kept = [save for save in self.saves if save[0] != name]
            if len(kept) >= HISTORY:
                raise ValueError("checkpoint limit reached")
            self.saves = kept + [(name, self.state)]
        elif op == "rollback":
            name = request.get("name", "")
            found = [i for i, save in enumerate(self.saves) if not name or save[0] == name]
            if not found:
                raise ValueError("unknown checkpoint")
            self.state = self.saves[found[-1]][1]
            del self.saves[found[-1] + 1:]
            self.undo, self.redo = [], []
        elif op == "undo":
            if not self.undo:
                raise ValueError("no earlier edit")
            self.redo.append(self.state)
            self.state = self.undo.pop()
        elif op == "redo":
            if not self.redo:
                raise ValueError("no later edit")
            self.undo.append(self.state)
            self.state = self.redo.pop()
        elif op == "reset":
            self.reset()
        elif op != "inspect":
            raise ValueError("unknown session operation")
        if op in ("eval", "rollback", "undo", "redo", "reset"):
            self.revision += 1
        if exported:
            self.exported = self.revision
        return self.reply(self.state[1], log, self.exported == self.revision)

    def reply(self, parts, log, current):
        unit = ([self.unit] + SET_UNIT.findall("\n".join(self.state[0])))[-1]
        return {"ok": True, "revision": self.revision, "unit": unit,
                "export_current": current, "parts": parts, "log": log}


def unique_keys(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate JSON key")
    return dict(pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unit", choices=UNITS, default="m")
    parser.add_argument("--out", action="append", default=[], help="allowed GLB, OBJ, STL or 3MF")
    args = parser.parse_args()
    outputs = {}
    for name in args.out:
        path = Path(name)
        if path.suffix.lower() not in (".glb", ".obj", ".stl", ".3mf") or not path.parent.is_dir():
            parser.error(f"--out needs a mesh file in an existing directory: {name}")
        path = path.parent.resolve() / path.name
        if path in outputs.values() or len(outputs) >= HISTORY:
            parser.error("duplicate output path or output limit reached")
        outputs[name] = path
    bob = shutil.which(os.environ.get("BOB", "bob"))
    if not bob:
        parser.error("bob not found; set BOB to the program")
    session = Session(bob, args.unit, outputs)
    while line := sys.stdin.buffer.readline(MAX_LINE + 1):
        try:
            if len(line) > MAX_LINE:
                while line and not line.endswith(b"\n"):
                    line = sys.stdin.buffer.readline(MAX_LINE)
                raise ValueError("request exceeds 4 MiB")
            if not line.strip():
                continue
            request = json.loads(line.decode("utf-8"), object_pairs_hook=unique_keys)
            if not isinstance(request, dict):
                raise ValueError("request must be a JSON object")
            reply = session.request(request)
        except (ValueError, OSError, RecursionError, subprocess.TimeoutExpired) as error:
            reply = {"ok": False, "revision": session.revision, "error": str(error)}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
