# Bob as an MCP server

For [optional FBX export](../../docs/FBX.md), set `BOB` to the full path of the FBX build and
`BOB_FBX=1` in the server environment. Restart the server to expose the `fbx` topic, `.fbx` outputs
and `shapes` argument. The standard server omits them.

`bob-mcp.py` lets any MCP client (Claude Desktop, Cursor, Claude Code, and others) use Bob as a
tool. It is one Python 3 file with no dependencies (Python 3.8 or newer, standard library only).
It speaks MCP over stdio and runs the `bob` command, so it works wherever `bob` works, also where the
installers had to put Bob in Docker or WSL.

The installers (`tools/install.sh`, `tools/install.ps1`) put `bob-mcp.py` next to `bob` (in
`~/.local/bin`, or `%USERPROFILE%\.local\bin` on Windows) and print the Claude Code line below
with your paths filled in. They do not edit any client's config for you.

## Add it to your client

**Claude Code:**

```sh
claude mcp add -s user bob -- python3 ~/.local/bin/bob-mcp.py
```

On Windows: `claude mcp add -s user bob -- py -3 %USERPROFILE%\.local\bin\bob-mcp.py`.

**Claude Desktop:** Settings > Developer > Edit Config opens `claude_desktop_config.json`. Add:

```json
{
  "mcpServers": {
    "bob": {
      "command": "python3",
      "args": ["/Users/you/.local/bin/bob-mcp.py"],
      "env": { "BOB_MCP_DIR": "/Users/you/Documents/bob" }
    }
  }
}
```

On Windows use `"command": "py", "args": ["-3", "C:\\Users\\you\\.local\\bin\\bob-mcp.py"]`.
Restart Claude Desktop after saving.

**Cursor:** the same `mcpServers` block, in `~/.cursor/mcp.json` (all projects) or
`.cursor/mcp.json` in a project.

Use full paths: desktop apps do not expand `~` and start with a short `PATH`. The server looks for
`bob` on `PATH`, then in `~/.local/bin`; set `"BOB": "/path/to/bob"` in `env` if it is elsewhere.
On macOS it also adds the usual Docker folders (`/usr/local/bin`, `/opt/homebrew/bin`,
`~/.orbstack/bin`) to the `PATH` it gives `bob`.

## Tools

| Tool | Arguments | Returns |
| --- | --- | --- |
| `spec` | optional `topic` (one or more names, such as `gear thread`, or `materials`, `scene`, `anim`, `rig`, `sculta`, `fbx`, `cli`, `all`) | the language reference (`bob spec`), or what it says of these names |
| `eval` | `script`, or `path` and `edits` ([below](#edits-a-script-is-sent-once)), optional `out` (list of `.glb`/`.stl`/`.obj`/`.3mf`/`.fbx`), optional `shapes` (FBX parameter values, e.g. `{"blink":1}`), `scene`, `merge` (a GLB of one mesh), `cwd`; for a batch `scripts`, `sets`, `out_dir`, `ext` (below) | a line of checks for every part, with any warnings (such as parts that almost touch); after `edits`, only of the parts that changed; a batch returns a JSON line per model |
| `render` | `script`, or `path` and `edits`, `out` (`.png`/`.gif`/`.y4m`), optional `preview`, `size` (`WxH`), `spp`, `frames`, `show`, `cwd` | the written paths, warnings, any leaky parts and, for PNG, the picture itself |
| `live_preview` | `path` (`.pipe`), optional `script` (written to `path` first), `lan`, `stop`, `cwd` | the link of a [live 3D view](../live/README.md) that updates on every save, and whether the script built |
| `inspect` | `path` (`.stl`/`.obj`), optional `cwd` | the checks for an existing mesh |

- Scripts go to `bob eval` on stdin, so no script files are needed; with `path` the script is kept in one.
- Errors from Bob (a syntax error, a render that is too large) come back as tool results marked
  as errors, which the agent reads and fixes.
- `render` sends PNGs back as images, shrunk to about 512 pixels wide (`show` sets the width, 0
  sends none), since a picture costs the agent many tokens; the file on disk keeps its full size.
  `preview: true` renders 400 pixels wide at 8 samples, to check a scene's composition quickly.
  For animations it shows the first frame.
- `eval` without `scene` exports only the last part, as `bob eval --out` does.

## Edits: a script is sent once

An agent also pays for what it writes, so `eval` and `render` take a `path` (`.pipe`, in `cwd`):

- `{"path": "mug.pipe", "script": "..."}` writes the script there and runs it.
- `{"path": "mug.pipe", "edits": [["r = 0.04", "r = 0.05"]]}` changes it and runs it. The edits are `[old, new]` pairs,
  done in turn. An old text that is not there just once is an error, and then the file stays as it was.
- `{"path": "mug.pipe"}` runs it as it is, for example to render what `eval` has checked.

The file is the whole state: it can also be edited by hand, and `live_preview` of the same `path` shows each change.

After `edits`, `eval` tells only of the parts that changed since the last `eval` of that file, so a part that was not
meant to change stands out, and a long scene is not reported again each time:

```
- handle: F=290 WT=ok vol=0.006 bbox=[0.38,-0.05,0.18]..[0.66,0.05,0.82]
gone: old_lid
same checks as before: 40 parts
```

Errors, warnings and parts that leak come each time. The checks are compared exactly, not by the 4 digits shown, so a hole
moved within a plate counts too. They do not cover colours and other material settings. `{"path": "mug.pipe"}` gives the
whole report, as does the first `eval` after the server starts.

## Batches: many models in one call

An agent pays tokens for every call, so `eval` also builds many models at once, in one `bob` run:

- `sets`: variants of `script`, as a list of `{"variable": value}` objects (or `"w=1;h=2"`
  strings). Each value replaces the script's top-level `variable = ...` (`bob eval --set`): a
  number, a string (a Bob string, such as a material name), a boolean or a list (a tuple).
- `scripts`: several scripts, `{"name": script}`. With `sets` too, every script gets every variant.
- `out_dir` writes `out_dir/<name>.<ext>`, or `out_dir/<name>_<k>.<ext>` for variant k (from 0);
  `ext` is a list of `glb` (the default), `stl`, `obj`, `3mf`, `fbx`, `png`. A lone `script` is named `model`.

The result is one line `N/M ok; files: ...`, then for each model its errors, warnings
and parts, a line each as in the report of one script, after the model's name: `small_0 table: F=282 WT=ok vol=...`.
A failing model does not stop the others; the call is marked as an error if any failed. Building
20 size and colour variants of a table with `sets` costs about 66 tokens a model, against 243 in 20 calls with the
whole script and 105 in 20 calls with `edits` (`bench/tokens.py`, which says how it counts). Different scripts in one
call save calls more than tokens: the 32 scripts of `bench/tasks` cost 183 a model against 192.

## Paths

Relative paths (outputs, and textures or HDRIs a script names) are resolved against `cwd`. When
`cwd` is not given, it is `BOB_MCP_DIR` if set, else the folder the client started the server in.
Desktop apps start it in `/` or in their own install folder, so the server then uses `~/bob-mcp`.
Results always give full paths. Folders for outputs are created as needed.

Paths inside `cwd` reach Bob as relative paths, which work through Docker and WSL too. Where Bob runs in WSL,
other absolute paths are converted for it (`D:\renders\a.png` becomes `/mnt/d/renders/a.png`).
Where Bob runs in Docker, files outside your home folder and `cwd` are not visible to it.

## Settings

| Variable | Default |
| --- | --- |
| `BOB` | `bob` on `PATH`, then `~/.local/bin/bob` (`bob.cmd` on Windows) |
| `BOB_MCP_DIR` | the server's starting folder, or `~/bob-mcp` |
| `BOB_MCP_TIMEOUT` | 120 s for `eval` and `inspect` (a batch: 30 s a model, at least 120), 900 s for `render` |

A run that passes the time limit, or that the client cancels, is stopped. While Bob runs, the server
sends a progress notification every 5 seconds to clients that ask for them, which keeps clients
that reset their timeout on progress from giving up on long renders.

## Protocol

MCP over stdio, newline-delimited JSON-RPC 2.0. The server speaks both the stateless 2026-07-28
revision (`server/discover`, version in each request's `_meta`) and the `initialize` handshake
of 2025-11-25, 2025-06-18, 2025-03-26 and 2024-11-05. It handles `tools/list`, `tools/call`,
`ping`, `notifications/cancelled` and progress.

## Test

```sh
python3 tools/mcp/test_mcp.py      # -v prints every message
```

It starts the server, lists the tools and calls each one with real scripts (a syntax error, the
near-miss warning, exports, renders, batches, a timeout, a cancel), and checks the Windows path
handling.
It uses `$BOB`, or `bob` on `PATH`, or `dist/bob-linux-x86_64`. `bench/tests.sh` runs it too.
