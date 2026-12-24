#!/usr/bin/env python3
"""Tests tools/install.sh and tools/install.ps1 against a release in a local folder, served on 127.0.0.1.

    python3 tools/native/test_install.py

install.sh runs with a made-up uname, docker and rustc, so every system's way is tried anywhere; the programs
are small scripts. install.ps1 needs PowerShell (PWSH=path, or pwsh on PATH). Outside Windows the programs
are scripts there too, and what only cmd.exe can start is started for it. On Windows it is the real thing
with target/bob-windows-x86_64.exe; it adds a folder to the user's PATH, so it runs only where CI is set."""
import functools
import hashlib
import http.server
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[2]
WINDOWS = os.name == "nt"
PWSH = os.environ.get("PWSH") or shutil.which("pwsh") or shutil.which("powershell")
PROGRAM = '#!/bin/sh\n[ "$1" = version ] && echo "bob 9 %s"\n'
BROKEN = "#!/bin/sh\nexit 9\n"
FILES = ("bob-linux-x86_64", "bob-macos-arm64", "bob-macos-x86_64", "bob-windows-x86_64.exe")


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.bin = self.dir / "home/.local/bin"
        self.bin.mkdir(parents=True)
        (self.dir / "tools").mkdir()
        self.release("release", {name: PROGRAM % name for name in FILES})
        self.release("dist", {FILES[0]: PROGRAM % "dist"})
        for a, b in (("skills/bob", "skill"), ("tools/mcp", "mcp"), ("tools/live", "live")):
            shutil.copytree(ROOT / a, self.dir / b)
        self.server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), functools.partial(Quiet, directory=str(self.dir)))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def release(self, folder, programs, sums=None):
        """Puts programs and their SHA256SUMS in a folder; `sums` gives others than the right ones, or None for no line."""
        d = self.dir / folder
        shutil.rmtree(d, True)
        d.mkdir()
        lines = []
        for name, text in programs.items():
            data = text if isinstance(text, bytes) else text.encode()
            (d / name).write_bytes(data)
            digest = (sums or {}).get(name, hashlib.sha256(data).hexdigest())
            if digest:
                lines.append("%s  %s\n" % (digest, name))
        (d / "SHA256SUMS").write_text("".join(lines), newline="\n")

    def tool(self, name, text):
        p = self.dir / "tools" / name
        p.write_text(text)
        p.chmod(0o755)

    def env(self, **more):
        url = "http://127.0.0.1:%d/" % self.server.server_port
        home = str(self.dir / "home")
        env = {k: v for k, v in os.environ.items() if not k.startswith("BOB")}
        env.update(HOME=home, USERPROFILE=home, NO_PROXY="127.0.0.1", no_proxy="127.0.0.1",
                   DOTNET_SYSTEM_GLOBALIZATION_INVARIANT="1", BOB_RELEASE_URL=url + "release", BOB_DIST_URL=url + "dist",
                   BOB_SKILL_URL=url + "skill/SKILL.md", BOB_MCP_URL=url + "mcp/bob-mcp.py", BOB_LIVE_URL=url + "live",
                   BOB_SRC_URL=url + "nothing.tar.gz")
        env.setdefault("TEMP", str(self.dir))
        env.update(more)
        return env

    def left_over(self):
        return [p.name for p in self.bin.iterdir() if ".new" in p.name or "-new" in p.name or p.suffix in (".old", ".sums")]


@unittest.skipIf(WINDOWS, "install.sh is not for Windows")
class Shell(Case):
    def install(self, system, machine, docker=False, ok=True, **more):
        self.tool("uname", '#!/bin/sh\ncase "$1" in -s) echo %s ;; -m) echo %s ;; esac\n' % (system, machine))
        self.tool("rustc", "#!/bin/sh\nexit 1\n")
        # `docker run` prints a version, as bob in it would.
        self.tool("docker", '#!/bin/sh\ncat >/dev/null\n[ "$1" = run ] && echo "bob 9 docker"\nexit 0\n')
        path = str(self.dir / "tools") + ":" + os.environ["PATH"]
        if not docker:
            (self.dir / "tools/docker").unlink()
            # The folder that has docker, without it.
            for i, d in enumerate(path.split(":")):
                if os.path.exists(os.path.join(d, "docker")):
                    copy = self.dir / ("path%d" % i)
                    if not copy.exists():
                        copy.mkdir()
                        for name in os.listdir(d):
                            if name != "docker":
                                (copy / name).symlink_to(os.path.join(d, name))
                    path = ":".join(str(copy) if p == d else p for p in path.split(":"))
        r = subprocess.run(["bash"], input=(ROOT / "tools/install.sh").read_text(), env=self.env(PATH=path, **more),
                           text=True, capture_output=True, timeout=60)
        self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr)
        self.assertEqual(self.left_over(), [])
        return r.stdout + r.stderr

    def version(self):
        return subprocess.run([self.bin / "bob", "version"], text=True, capture_output=True).stdout.strip()

    def test_linux(self):
        self.assertIn("bob 9 bob-linux-x86_64 installed in", self.install("Linux", "x86_64"))
        for name in ("bob-mcp.py", "bob-live", "bob-live.py", "bob-live.html"):
            self.assertTrue((self.bin / name).exists(), name)
        self.assertTrue((self.dir / "home/.claude/skills/bob/SKILL.md").exists())

    def test_mac_takes_its_own_program(self):
        for machine, name in (("arm64", "bob-macos-arm64"), ("x86_64", "bob-macos-x86_64")):
            self.install("Darwin", machine, docker=True)
            self.assertEqual(self.version(), "bob 9 " + name)

    def test_mac_docker_before(self):
        self.install("Darwin", "arm64", docker=True, BOB_NATIVE="0")
        self.assertIn("exec docker run", (self.bin / "bob").read_text())
        self.assertTrue((self.bin / "bob-linux-x86_64").exists())
        self.install("Darwin", "arm64", docker=True)
        self.assertEqual(self.version(), "bob 9 bob-macos-arm64")
        self.assertFalse((self.bin / "bob-linux-x86_64").exists())

    def test_mac_falls_back_to_docker(self):
        for programs, sums in (({FILES[0]: PROGRAM % "x"}, None),  # a release without programs for Macs
                               ({FILES[0]: PROGRAM % "x", "bob-macos-arm64": PROGRAM % "y"}, {"bob-macos-arm64": None}),
                               ({FILES[0]: PROGRAM % "x", "bob-macos-arm64": BROKEN}, None),
                               ({FILES[0]: PROGRAM % "x", "bob-macos-arm64": PROGRAM % "bad"}, {"bob-macos-arm64": "0" * 64})):
            self.release("release", programs, sums)
            out = self.install("Darwin", "arm64", docker=True)
            self.assertIn("using Docker instead", out)
            self.assertIn("exec docker run", (self.bin / "bob").read_text())

    def test_nothing_that_works_is_broken(self):
        old = self.bin / "bob"
        old.write_text(PROGRAM % "old")
        old.chmod(0o755)
        self.release("release", {FILES[1]: BROKEN})
        self.assertIn("install Rust", self.install("Darwin", "arm64", ok=False))
        self.assertEqual(self.version(), "bob 9 old")
        self.install("Darwin", "arm64", docker=True, ok=False, BOB_NATIVE="1")
        self.assertEqual(self.version(), "bob 9 old")
        bad = {FILES[0]: "0" * 64}
        self.release("release", {FILES[0]: PROGRAM % "bad"}, bad)
        self.release("dist", {FILES[0]: PROGRAM % "bad"}, bad)
        self.assertIn("could not be downloaded", self.install("Linux", "x86_64", ok=False))
        self.assertEqual(self.version(), "bob 9 old")

    def test_wrong_checksum_takes_the_other_place(self):
        self.release("release", {FILES[0]: PROGRAM % "bad"}, {FILES[0]: "0" * 64})
        self.assertIn("has not the checksum it should have", self.install("Linux", "x86_64"))
        self.assertEqual(self.version(), "bob 9 dist")

    def test_own_address(self):
        url = "http://127.0.0.1:%d/dist/%s" % (self.server.server_port, FILES[0])
        self.install("Linux", "x86_64", BOB_URL=url)
        self.assertEqual(self.version(), "bob 9 dist")


# Outside Windows: downloads get the mark of a program, and bob.cmd is a script that starts what it names.
STANDINS = r'''
function Invoke-WebRequest { param([switch]$UseBasicParsing, $Uri, $OutFile)
    Microsoft.PowerShell.Utility\Invoke-WebRequest -NoProxy -Uri $Uri -OutFile $OutFile; chmod +x $OutFile }
function Set-Content { param($Encoding, $Path, $Value, [switch]$NoNewline)
    if ($Path -like '*.cmd') {
        [IO.File]::WriteAllText("$Path.text", $Value)
        $to = if ($Value -like '*bob.exe*') { '$(dirname "$0")/bob.exe' } else { 'wsl.exe' }
        $Value = "#!/bin/sh`nexec `"$to`" `"`$@`"`n"
    }
    [IO.File]::WriteAllText($Path, $Value); chmod +x $Path }
'''


@unittest.skipUnless(PWSH, "needs PowerShell")
@unittest.skipIf(WINDOWS and not os.environ.get("CI"), "would change the user's PATH")
class PowerShell(Case):
    def setUp(self):
        super().setUp()
        if WINDOWS:
            self.release("release", {FILES[3]: (ROOT / "target" / FILES[3]).read_bytes()})

    def install(self, ok=True, wsl=False, **more):
        script = self.dir / "install.ps1"
        script.write_text(("" if WINDOWS else STANDINS) + (ROOT / "tools/install.ps1").read_text(), encoding="utf-8")
        if wsl:  # answers what the installer asks WSL
            self.tool("wsl.exe", '#!/bin/sh\nif [ "$1" = -e ]; then shift; fi\ncase "$*" in\nversion) echo "bob 9 wsl" ;;\n'
                                 '*"cd && pwd"*) echo /home/x ;;\nwslpath*) echo /mnt/c/x ;;\nesac\nexit 0\n')
            more["PATH"] = str(self.dir / "tools") + os.pathsep + os.environ["PATH"]
        r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                           env=self.env(**more), text=True, capture_output=True, timeout=180)
        self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr)
        self.assertEqual(self.left_over(), [])
        return r.stdout + r.stderr

    def names(self):
        return {p.name for p in self.bin.iterdir()}

    def test_program(self):
        (self.bin / "bob.cmd").write_text("the one that calls WSL")
        for _ in range(2):  # again over itself
            out = self.install()
            self.assertIn(" installed in ", out)
            self.assertLessEqual({"bob.exe", "bob.cmd", "bob", "bob-mcp.py", "bob-live.py", "bob-live.html", "bob-live.cmd"},
                                 self.names())
            cmd = self.bin / ("bob.cmd" if WINDOWS else "bob.cmd.text")
            self.assertEqual(cmd.read_text().strip(), '@"%~dp0bob.exe" %*')
        sh = shutil.which("sh")
        if sh:
            r = subprocess.run([sh, (self.bin / "bob").as_posix(), "version"], text=True, capture_output=True)
            self.assertRegex(r.stdout, r"^bob \d", r.stderr)
        # This one is running while it is replaced.
        if WINDOWS:
            with subprocess.Popen([self.bin / "bob.exe", "eval", "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
                script = (ROOT / "tools/install.ps1").read_text()
                self.assertIn('Move-Item -Force $exe "$exe.old"', script)
                r = subprocess.run([PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.dir / "install.ps1")],
                                   env=self.env(), text=True, capture_output=True, timeout=180)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                p.communicate(b"b = box(1)\n")
                self.assertEqual(p.returncode, 0)

    @unittest.skipIf(WINDOWS, "WSL is made up here")
    def test_wsl_is_the_way_back(self):
        for programs, sums in (({FILES[0]: PROGRAM % "x"}, None), ({FILES[0]: PROGRAM % "x", FILES[3]: BROKEN}, None),
                               ({FILES[0]: PROGRAM % "x", FILES[3]: PROGRAM % "y"}, {FILES[3]: None}),
                               ({FILES[0]: PROGRAM % "x", FILES[3]: PROGRAM % "bad"}, {FILES[3]: "0" * 64})):
            self.release("release", programs, sums)
            self.assertIn("bob 9 wsl installed in", self.install(wsl=True))
            self.assertIn("wsl.exe -e sh -c", (self.bin / "bob.cmd.text").read_text())
            self.assertNotIn("bob.exe", self.names())
        self.release("release", {name: PROGRAM % name for name in FILES})
        self.assertIn("bob 9 wsl installed in", self.install(wsl=True, BOB_WSL="1"))
        self.assertIn("bob 9 bob-windows-x86_64.exe installed in", self.install(wsl=True))
        self.assertIn("bob.exe", self.names())

    @unittest.skipIf(WINDOWS, "needs a system without WSL")
    def test_nothing_that_works_is_broken(self):
        old = self.bin / "bob.exe"
        old.write_text(PROGRAM % "old")
        old.chmod(0o755)
        self.release("release", {FILES[3]: PROGRAM % "bad"}, {FILES[3]: "0" * 64})
        self.assertIn("needs WSL then", self.install(ok=False))
        r = subprocess.run([old, "version"], text=True, capture_output=True)
        self.assertEqual(r.stdout.strip(), "bob 9 old")


if __name__ == "__main__":
    unittest.main()
