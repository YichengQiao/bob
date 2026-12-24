#!/usr/bin/env python3
"""A panic prints one line, "bob stopped: " and what happened, and ends the program with the exit code 101.

No script makes Bob panic, so this compiles a small program around host.rs as build.py compiles Bob, and lets it panic.

    python3 tools/native/test_panic.py             for this system
    PANICS=out.exe python3 tools/native/test_panic.py build windows     only makes the program, for another system
    PANICS=out.exe python3 tools/native/test_panic.py                   tests one that was made; RUN names what starts it
"""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

import build

MAIN = """mod host;
use std::hint::black_box;
fn go() {
    let n: usize = black_box(7);
    match std::env::args().nth(1).as_deref() {
        Some("text") => panic!("a plain text"),
        Some("format") => panic!("{} of {n}", n - 4),
        Some("index") => println!("{}", [1, 2, 3][n]),
        Some("unwrap") => println!("{}", black_box(None::<usize>).unwrap()),
        Some("expect") => println!("{}", "x".parse::<usize>().expect("a number")),
        Some("borrow") => {
            let c = std::cell::RefCell::new(n);
            let _a = c.borrow_mut();
            println!("{}", c.borrow_mut());
        }
        Some("thread") => {
            let _ = std::thread::spawn(|| panic!("in a thread")).join();
            println!("went on");
        }
        Some("value") => std::panic::panic_any(n),
        _ => println!("no panic"),
    }
}
fn main() {
    host::start(go);
}
"""
WANT = {
    "text": "a plain text",
    "format": "3 of 7",
    "index": "index out of bounds: the len is 3 but the index is 7",
    "unwrap": "called `Option::unwrap()` on a `None` value",
    "expect": "a number: ParseIntError { kind: InvalidDigit }",
    "thread": "in a thread",
    "value": "panic",
}


def make(out, name, **more):
    with tempfile.TemporaryDirectory(prefix="panic-") as tmp:
        work = Path(tmp)
        (work / "main.rs").write_text(MAIN, encoding="utf-8")
        shutil.copy(build.HERE / "host.rs", work)
        build.compile(work, build.TARGETS[name][0], Path(out), **more)


class Panic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.program = os.environ.get("PANICS")
        if not cls.program:
            tmp = tempfile.TemporaryDirectory(prefix="panics-")
            cls.addClassCleanup(tmp.cleanup)
            cls.program = str(Path(tmp.name) / "panics.exe")
            make(cls.program, build.here())

    def run_it(self, what):
        return subprocess.run([*shlex.split(os.environ.get("RUN", "")), self.program, what], capture_output=True, text=True, timeout=60)

    def test_message_and_exit_code(self):
        for what, said in WANT.items():
            with self.subTest(what=what):
                done = self.run_it(what)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (101, "", f"bob stopped: {said}\n"))

    def test_message_of_the_library_itself(self):
        done = self.run_it("borrow")
        self.assertEqual((done.returncode, done.stdout), (101, ""))
        self.assertRegex(done.stderr, r"\Abob stopped: .*already (mutably )?borrowed.*\n\Z")

    def test_no_panic(self):
        done = self.run_it("none")
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "no panic\n", ""))


if __name__ == "__main__":
    if sys.argv[1:2] == ["build"]:
        make(os.environ["PANICS"], sys.argv[2] if len(sys.argv) > 2 else build.here())
    else:
        unittest.main()
