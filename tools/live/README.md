# Live preview

`bob-live` shows a Bob script in 3D in a window of its own and rebuilds it on every save. It works
on Windows, Linux and macOS. The window needs Edge, Chrome, Chromium or Brave (Windows comes with
Edge); with any other browser it opens a tab. Phones and tablets can watch too.

```sh
bob-live scene.pipe          # opens a window (http://127.0.0.1:8420/)
bob-live scene.pipe --tab    # opens a browser tab instead
bob-live scene.pipe --lan    # also prints a link and a QR code for a phone or tablet
```

The installers set up the command. From a checkout: `python3 tools/live/bob-live.py scene.pipe`
(Python 3.8 or newer, nothing to install; it runs the `bob` on your `PATH`, or `$BOB`).

- **View:** drag to turn, scroll or pinch to zoom, right drag or two fingers to move. Tap a part
  for its size, double tap to focus on it. Keys: F frame, C script camera, W wire, P parts,
  R render, arrows turn, space plays.
- **Fly** (V) starts at the current eye. Drag or use the arrows to look around, scroll or pinch
  to go forward and back. Hold W/A/S/D to move, Q/E to go down/up and Shift to go faster.
  You can fly through walls. Use the Wire button for edges while W moves you forward.
  Esc or Fly returns to orbit where you are. Frame, Camera and focusing a part also leave Fly.
- **On a save** the model changes in place, new and changed parts light up for a second and your
  view stays. If the script has an error, its line and Bob's fix show over the last good model.
  Meshes and pictures the script names are watched too.
- **Render** path traces the current view with Bob and shows the picture beside the model. Finer
  takes longer and is cleaner. Your script is not changed.
- **GPU instances:** tap a copy to see its zero-based buffer index and size. Double tap to focus
  on that copy. Select the part in the Parts list to focus on the whole batch.
- **Skeletons and animations** in the GLB play, pause and scrub.

Relative paths in the script start from the current folder, as with `bob eval`; `--cwd` changes it.

## Send it to someone

```sh
bob-live chair.pipe --page chair.html
```

This writes the view as one file, often under 1 MB, and stops. Open it in any current browser, on a computer
or a phone, without Bob, a server or a connection: mail it, attach it to an issue or put it on any
web host. It turns, plays animations, lists the parts, shows a picture Bob path traced from the
script's camera, and saves the model as a GLB. `--no-picture` skips the picture and its render time.

The file holds the model and its part names, not your script. Its content policy lets it load and
send nothing.

## Who can see it

By default only this computer. With `--lan`, anyone who has the link can watch until you stop
it: the link holds a random key, and without the key nothing is served. The page can only get the
model, the picture and Bob's messages, never a file. The link is plain http, so use it on a
network you trust. Windows may ask to let Python through its firewall. Inside WSL a phone
usually cannot reach the preview; run `bob-live` from Windows instead.

## For agents

Start it once, in the background, and keep editing the file. `--json` prints one line,
`{"url": ...}`; `--no-open` leaves the browser alone; `--stdin` stops it when its input closes.
Starting it again for the same script prints the link of the one that is open. `GET /state` gives
the last build as JSON: `status` (`building`, `ok` or `error`), `error`, `parts` and `warnings`.
Through MCP, use the `live_preview` tool. With `--page FILE.html --json` it prints
`{"page": ..., "bytes": ...}` and stops; a script error goes to stderr with exit code 1.

## Limits

The view uses the exported GLB with simple lighting: one light casts shadows, glowing parts do not
light others, metal does not mirror nearby parts, and wood, marble, photo textures on parts
without UVs, normal maps, fog and `hdri=` skies show only in a render. It reads the sky, exposure and tone curve from the script when
they are plain values. A script that moves things with `t` shows its first frame.
