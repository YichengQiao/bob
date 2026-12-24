Bob 1.2.1

- **Native programs for Windows and macOS** (new, experimental): `bob.exe` needs no WSL, and Macs need no Docker. The installers take them when they are part of this release and go back to WSL or Docker when they are not.
- **bob-gpu on Windows too** (experimental): one program of about 8 MB for NVIDIA and AMD cards. When a card runs out of memory or fails, the processor finishes the picture. It has not run on an AMD card yet: `bob-gpu check` tests yours and writes one file to send.
- **Fixed:** a letter such as é outside strings and comments, a byte order mark at the start of a script, and material names with such letters no longer crash Bob.
- **Fixed:** an unknown command is named in the error.

The proved program for 64-bit Linux is `bob-linux-x86_64`. Install: see the [README](https://github.com/bndrwe/bob#readme).
