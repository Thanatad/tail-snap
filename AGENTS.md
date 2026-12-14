# AGENTS.md — tail-snap

Context for future sessions working on this project.

## What this is

`tail-snap` is a local-only screenshot bridge for a Windows gaming PC. The PC
runs a small Flask server; a phone on the same Tailscale tailnet opens the
mobile UI, taps a capture button, and can view, copy, or share the capture
(JPEG by default, PNG on request).

- Target OS: Windows (uses `mss`, which is Windows-first here)
- Server: Python 3 + Flask, bound to `0.0.0.0:5000`
- UI: embedded in `app.py` — no templates, static files, build step, CDN, or
  external fonts
- Desktop: PyInstaller-built `tail-snap.exe` (`desktop.py`) with a Tk panel
  showing the phone URL, Copy, and a QR code
- No database, no uploads, no auth, no telemetry

## Files

| File | Role |
| --- | --- |
| `app.py` | Everything: Flask routes, monitor detection, capture pipeline, embedded dark-mode HTML/CSS/JS |
| `desktop.py` | Tkinter control panel for the exe: starts Flask in a thread, configures Tailscale Serve, shows URL/Copy/QR |
| `requirements.txt` | `flask`, `mss`, `pillow`, `qrcode` |
| `requirements-build.txt` | Runtime deps + `pyinstaller` |
| `start.bat` | Source launcher: `.venv`, dependency check, Tailscale Serve, print URL, start server |
| `build_exe.bat` | Builds the exe: venv, PyInstaller, icons, copies to project root |
| `tail-snap.spec` | PyInstaller spec (windowed, icon, version info, asset data) |
| `version_info.txt` | Windows version resource for the exe |
| `tools/make_icons.py` | Generates `assets/tail-snap.ico` and `assets/tail-snap.png` |
| `assets/` | Generated icons used by the exe/window |
| `docs/` | README screenshots (`ui-empty.png`, `ui-result.png`) |
| `tail-snap.exe` | Built app (generated; safe to delete and rebuild) |
| `README.md` | User-facing setup and troubleshooting (English + Thai) |
| `AGENTS.md` | This file |
| `LICENSE` | MIT license |

## Architecture

```
Phone browser (Tailscale HTTPS)
        │
        ▼
tailscale serve --bg --set-path /tail-snap 5000
         └──►  127.0.0.1:5000 (app.py)
                     │
                     ├─ GET /                 embedded UI
                     ├─ GET /monitors         JSON display list
                     └─ GET /capture/<mode>   JPEG or PNG (mss → Pillow)
```

- `INDEX_HTML` is a raw Python string; the UI is served by `GET /` with
  `Cache-Control: no-store`.
- Serve mounts the app at `/tail-snap`; if `--set-path` is unsupported,
  `desktop.py` retries a plain root mount (`tailscale serve --bg 5000`), so the
  app must keep working under both `/` and `/tail-snap/`.
- The server uses Flask's threaded dev server (`threaded=True`, reloader off).
  In the exe, `desktop.py` runs the same app through `werkzeug.serving.make_server`
  on a background thread so the Tk panel can stay responsive.
- Each capture creates a fresh mss instance via `new_mss()` (prefers
  `mss.MSS`, falls back to `mss.mss` on older releases). A module-level
  `_CAPTURE_LOCK` serializes monitor enumeration and captures because mss/GDI
  handles should not be used concurrently.
- The default encoding is **JPEG `quality=88, optimize=False`**: it is much
  smaller to download and share on a phone (measured on the dev desktop: a
  2560×1440 full capture was ~230–280 KB as JPEG vs ~670 KB as PNG, roughly
  2.5–3× smaller) while staying fast. PNG is opt-in via `?format=png` and uses
  `compress_level=1`. Images are never resized, so captures stay at the native
  pixel resolution of the display and text stays sharp.

## Desktop app (`desktop.py`, `tail-snap.exe`)

- Entry point is `desktop.py`; PyInstaller builds it as a **windowed** one-file
  exe with the icon and version resource from `assets/` and `version_info.txt`.
- On launch it binds `0.0.0.0:5000`, then asynchronously runs
  `tailscale serve --bg --set-path /tail-snap 5000` and reads the HTTPS URL from
  `tailscale serve status --json` (text output is the fallback).
- If Serve is unavailable it falls back to the Tailscale `100.64.0.0/10`
  address, then a private LAN address, and labels the URL type in the UI.
- The panel shows Copy, **Show QR code**, Open (localhost), Logs, and Quit.
  The log is appended to `%LOCALAPPDATA%\tail-snap\tail-snap.log`.
- A port conflict is shown in the panel instead of crashing. The native title
  bar is darkened via `DwmSetWindowAttribute`.
- Keep `desktop.py` as a thin shell: capture logic and the phone UI stay in
  `app.py`.

## Critical: monitor detection

The gaming monitor is **Display 2** in Windows and is set as the **Main
Display**. Windows display numbers are not stable identifiers, so do not key
off the number "2" in code.

Instead:

- `sct.monitors[0]` is the union of all displays (virtual desktop). Never use it
  as a physical display.
- Physical displays are `sct.monitors[1:]`; their enumeration index is the API
  monitor index (1-based).
- Windows always gives the Main Display a top-left origin of `(0, 0)`.
  `detect_main_monitor()` scans `sct.monitors[1:]` for `left == 0 and top == 0`.
- If no display reports `(0, 0)` (odd RDP/driver setups), fall back to
  `sct.monitors[1]`.
- `?monitor=` uses the same 1-based mss indices. Missing/empty means "detected
  Main Display". Invalid or out-of-range values return HTTP 400. Index `0` is
  rejected so the aggregate virtual desktop can never be captured accidentally.

`GET /monitors` returns a JSON array:

```json
[
  { "index": 1, "width": 1920, "height": 1080, "left": -1920, "top": 0, "is_main": false },
  { "index": 2, "width": 2560, "height": 1440, "left": 0, "top": 0, "is_main": true }
]
```

If you change monitor semantics, keep the `index` field aligned with
`sct.monitors[index]`; the frontend and all capture endpoints depend on that.

## Capture behavior

| Route | Region | Encoding |
| --- | --- | --- |
| `GET /capture/left?monitor=N` | x: `0 .. width//2` | JPEG q88 |
| `GET /capture/right?monitor=N` | x: `width//2 .. width` | JPEG q88 |
| `GET /capture/full?monitor=N` | whole display | JPEG q88 |

- Native resolution RGB capture via `Image.frombytes("RGB", ..., shot.rgb)`;
  the format only changes encoding, never size or crop.
- Default is JPEG `quality=88, optimize=False` with `Content-Type: image/jpeg`
  and filename `tail-snap-<mode>.jpg`.
- `?format=png` returns a lossless PNG (`compress_level=1`), filename
  `tail-snap-<mode>.png`. `format=jpeg` is accepted as an alias for `jpg`;
  anything else returns HTTP 400. Missing/empty `format` means JPEG.
- Odd widths: left gets `width // 2`, right gets the remaining pixel.
- Response headers: `Cache-Control: no-store, max-age=0`, `Pragma: no-cache`,
  `X-Tail-Snap-Monitor: <index>`, `X-Tail-Snap-Format: jpg|png`, inline
  `Content-Disposition`.
- Errors are JSON `{ "error": "..." }`: 400 for a bad monitor or format, 500 for
  capture failure, 503 when no physical display exists.
- `GET /monitors` also uses the capture lock and a fresh mss instance.

## Frontend behavior (inside `INDEX_HTML`)

- On load: `GET /monitors`, populate the `<select>`, auto-select the entry with
  `is_main: true`, and show `Display N · Main · WxH` in the status line.
- API URLs are relative to the page: `BASE` is derived from
  `window.location.pathname` (with a trailing slash appended if missing), so the
  app works at `/` on the LAN and under `/tail-snap/` through Tailscale Serve.
  Never hardcode absolute `"/monitors"` or `"/capture/..."` URLs.
- Capture buttons (`Left Half`, `Right Half`, full-width `Full Screen`) call
  `capture/<mode>?monitor=…&format=…` with the current monitor/format and
  `cache: "no-store"`. `format` is always sent explicitly (`jpg` or `png`).
- A compact **JPG / PNG** segmented toggle sits in the monitor card header,
  defaults to **JPG**, and is disabled while a capture is in flight. Changing it
  does not auto-recapture; it toasts that the next capture uses the new format.
  State lives in `state.format`.
- A loading skeleton replaces the result while capturing. The previous result
  is restored if the request fails.
- The image is held as a Blob and shown through an object URL; the previous URL
  is revoked to avoid leaks. The image is wrapped in a link so tapping opens the
  full-size image. The meta line shows `WxH · JPG|PNG · size`.
- After capture, capability detection decides which actions appear:
  - **Share to Gemini**: shares the fetched Blob unchanged (exactly the bytes
    the server sent) as a `File` whose name/type match, i.e.
    `tail-snap-<mode>-<stamp>.jpg` with `image/jpeg` for JPEG output or `.png`
    with `image/png` for PNG. Only when `navigator.canShare({ files })` succeeds.
    The system share sheet is where the user picks Gemini.
  - **Copy Image**: builds `new ClipboardItem(...)` synchronously inside the tap
    (Safari keeps the user gesture) and passes a Promise for `image/png`. Because
    mobile browsers usually only accept PNG in the clipboard, a JPEG blob is
    re-encoded first: decode via `createImageBitmap` (falling back to an `<img>`
    + object URL), draw onto an offscreen `<canvas>`, then
    `canvas.toBlob(..., "image/png")`. PNG captures skip the conversion.
  - Plain HTTP: a notice plus an inline hint tells the user to long-press the
    image to save/share it.
- Changing the monitor does not auto-recapture; it updates the status and tells
  the user to capture again. This avoids surprising extra work.
- Keep UI text, colors, and layout consistent with the existing dark theme.

## Tailscale Serve

HTTPS is required for Web Share and async clipboard APIs. `tailscale serve`
provides it on the tailnet, with a trusted `*.ts.net` certificate.

tail-snap is mounted at **`/tail-snap`** (constant `SERVE_PATH` in
`desktop.py`) so the tailnet host can serve other projects at other paths.

```bat
tailscale serve --bg --set-path /tail-snap 5000
tailscale serve status
```

Resulting URL is typically:

```
https://<machine-name>.<tailnet-name>.ts.net/tail-snap/
```

- Serve strips the mount prefix before proxying, so Flask still sees `/`,
  `/monitors`, and `/capture/...`. This is why the UI must use relative URLs.
- Older Tailscale versions without `--set-path`: `desktop.py` retries a plain
  root mount so the app still works, just at `/`.
- To add another project later:
  `tailscale serve --bg --set-path /other 6000`. Do not `tailscale serve reset`
  casually; it removes every mount on the node.
- `desktop.py` reads `tailscale serve status --json` and picks the handler whose
  proxy points at `localhost:5000`, preferring `/tail-snap`. The text output is
  only a fallback.

Requirements:

- Tailscale installed and logged in on the PC and phone.
- MagicDNS and HTTPS certificates enabled for the tailnet.
- Serve is tailnet-only. **Do not enable Tailscale Funnel**; this app has no
  authentication and exposes screen contents.
- `start.bat` runs `tailscale serve --bg --set-path /tail-snap 5000` only when
  `tailscale` is in PATH, then reads the URL from `tailscale serve status`. If
  that mount is rejected, it retries a plain `tailscale serve --bg 5000` root
  mount and prints the host root URL instead.

Plain `http://<tailscale-ip>:5000` works for viewing, but secure-context APIs
are limited; the UI degrades to long-press instructions.

## Running and verification

```bat
tail-snap.exe
```

or, from source:

```bat
start.bat
```

Build the exe:

```bat
build_exe.bat
```

Manual:

```bat
py -3 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Useful checks:

```powershell
python -c "compile(open('app.py', encoding='utf-8').read(), 'app.py', 'exec'); print('syntax OK')"
curl http://localhost:5000/monitors
curl -o left.jpg "http://localhost:5000/capture/left"
curl -o full.jpg "http://localhost:5000/capture/full?monitor=2"
curl -o full.png "http://localhost:5000/capture/full?monitor=2&format=png"
```

Publishing a build (see `version_info.txt` for the version number):

```bat
build_exe.bat --no-pause
gh release create v1.0.0 dist\tail-snap.exe --title "tail-snap 1.0.0" --notes "..."
```

## Invariants

- Keep the UI embedded in `app.py` unless the user explicitly changes the
  single-file requirement.
- Do not cache screenshots; screen contents change constantly.
- Do not make index `0` a valid capture target.
- Preserve native resolution: no resizing or downscaling before encoding, in
  either format. JPEG at quality 88 is the default; `?format=png` stays available
  for pixel-exact captures.
- The default must stay JPEG q88 (`optimize=False`) unless the user asks
  otherwise; it is the mobile-size win. Keep the query parameter name `format`
  with values `jpg`/`png` (plus `jpeg` alias), and keep the response MIME type,
  `Content-Type`, and filename extension in sync with the actual bytes.
- Clipboard writes must receive `image/png`: convert JPEG blobs in the
  frontend right before `navigator.clipboard.write` rather than changing what
  the server serves.
- The app is Windows-specific and has no authentication. Do not expose it
  publicly, and do not add Funnel instructions.
- `start.bat` must stay double-click friendly: create/activate `.venv`, install
  missing deps, configure Serve if available, print the phone URL, run on
  `0.0.0.0:5000`.
- Keep the app mount-path agnostic: Tailscale Serve exposes it at `/tail-snap`,
  but the Flask routes stay at `/`. Never hardcode `/tail-snap` in `app.py`; the
  UI derives its base from the current page path.
- `SERVE_PATH` lives in `desktop.py` and is mirrored in `start.bat`; change both
  together if the mount path ever needs to move.

## Known limitations

- Exclusive fullscreen games, protected video, and some DRM surfaces can
  capture as black. Windowed Fullscreen / Borderless usually fixes it.
- Locked screens or a non-interactive Windows service have no usable desktop.
- HDR content may look washed out because mss returns SDR-ish RGB values.
- JPEG is lossy; very fine one-pixel text or UI hairlines can show ringing
  artifacts at quality 88. Switch the toggle to **PNG** for pixel-exact captures.
- JPEG can be *slightly* larger than PNG on extremely flat synthetic content
  (solid color test patterns); real desktop/game captures are smaller.
- One capture at a time by design (global lock).
- No auth, history, gallery, or persistence yet.

## Future ideas

- Optional PIN/token auth (e.g. `TAIL_SNAP_TOKEN`) and a login cookie
- PWA manifest + service worker for an installed, offline-shell app
- Capture history/gallery with disk storage and retention limits
- Live/auto-refresh preview for monitoring a game or chat
- Crop presets (quarters, custom rectangles) and coordinate picker
- Direct "Send to Gemini" via the Gemini API (requires an API key)
- Global hotkey or system-tray capture
- Wake-on-LAN button for the gaming PC
- Multi-monitor mosaic / "all displays" view (carefully, as an explicit option)
- OCR / copy text from a capture
- System tray icon and start-with-Windows option
