"""tail-snap: a tiny local screenshot bridge for your phone.

Run this on the Windows gaming PC, expose it over Tailscale Serve, then open
the HTTPS URL on your phone.

Endpoints:
    GET /                  Mobile-first capture UI
    GET /monitors          JSON list of physical displays
    GET /capture/left      Left 50% of the selected display
    GET /capture/right     Right 50% of the selected display
    GET /capture/full      Full selected display

Captures are JPEG (quality 88) by default because they download and share much
faster to a phone. Add ``?format=png`` for a lossless PNG.
"""

from __future__ import annotations

import io
import threading
from typing import Any

import mss
from flask import Flask, Response, jsonify, request
from PIL import Image

app = Flask(__name__)

PNG_MIME = "image/png"
JPEG_MIME = "image/jpeg"

# JPEG at quality 88 is the default: it is several times smaller than a
# native-resolution PNG for typical desktop content, which matters a lot on a
# phone over the tailnet. `optimize=False` keeps encoding fast.
JPEG_QUALITY = 88
DEFAULT_FORMAT = "jpg"
CAPTURE_FORMATS = {"jpg": "jpg", "jpeg": "jpg", "png": "png"}

# mss instances are not designed for concurrent use. A fresh instance is
# created per request, and this lock keeps captures from overlapping.
_CAPTURE_LOCK = threading.Lock()


class CaptureRequestError(ValueError):
    """Raised when a capture query parameter is invalid (HTTP 400)."""


class MonitorSelectionError(CaptureRequestError):
    """Raised when ?monitor= does not point at a physical display."""


class FormatSelectionError(CaptureRequestError):
    """Raised when ?format= is not jpg or png."""


def new_mss() -> Any:
    """Create an mss instance across mss 9 (mss.mss) and 10+ (mss.MSS)."""
    return (getattr(mss, "MSS", None) or mss.mss)()


def detect_main_monitor(sct: Any) -> int:
    """Return the mss index of the Windows Main Display.

    Windows places the main display's top-left corner at (0, 0) in the
    virtual desktop. ``sct.monitors[0]`` is the combined desktop, so only
    physical displays (``[1:]``) are considered. If no display reports
    (0, 0) -- for example an unusual RDP session -- fall back to the first
    physical display.
    """
    for index, monitor in enumerate(sct.monitors[1:], start=1):
        if monitor["left"] == 0 and monitor["top"] == 0:
            return index
    return 1 if len(sct.monitors) > 1 else 0


def monitor_list(sct: Any) -> list[dict[str, Any]]:
    """Describe the physical displays, flagging the detected Main Display."""
    main_index = detect_main_monitor(sct)
    monitors: list[dict[str, Any]] = []

    for index, monitor in enumerate(sct.monitors[1:], start=1):
        monitors.append(
            {
                "index": index,
                "width": monitor["width"],
                "height": monitor["height"],
                "left": monitor["left"],
                "top": monitor["top"],
                "is_main": index == main_index,
            }
        )

    return monitors


def resolve_monitor(sct: Any) -> int:
    """Resolve the optional ?monitor= query parameter to an mss index."""
    requested = request.args.get("monitor")
    if requested is None or requested == "":
        return detect_main_monitor(sct)

    try:
        index = int(requested)
    except (TypeError, ValueError):
        raise MonitorSelectionError("monitor must be an integer") from None

    if index < 1 or index >= len(sct.monitors):
        available = len(sct.monitors) - 1
        raise MonitorSelectionError(
            f"monitor {index} is not available (choose 1-{available})"
        )

    return index


def resolve_format() -> str:
    """Resolve the optional ?format= query parameter to "jpg" or "png"."""
    requested = (request.args.get("format") or "").strip().lower()
    if not requested:
        return DEFAULT_FORMAT

    resolved = CAPTURE_FORMATS.get(requested)
    if resolved is None:
        raise FormatSelectionError("format must be jpg or png")

    return resolved


def _capture_image(mode: str) -> Response:
    """Grab the requested view and return it as a JPEG or PNG.

    The mss capture always happens at native resolution and in RGB; cropping
    only narrows the region, so text stays at native pixel sharpness.
    """
    image_format = resolve_format()

    with _CAPTURE_LOCK:
        with new_mss() as sct:
            if len(sct.monitors) < 2:
                return jsonify(error="No physical displays detected."), 503

            index = resolve_monitor(sct)
            monitor = sct.monitors[index]
            shot = sct.grab(monitor)
            image = Image.frombytes("RGB", (shot.width, shot.height), shot.rgb)

            width, height = image.size
            if mode == "left":
                image = image.crop((0, 0, width // 2, height))
            elif mode == "right":
                # The extra pixel on odd-width displays goes to the right half.
                image = image.crop((width // 2, 0, width, height))

            buffer = io.BytesIO()
            if image_format == "png":
                # Lossless, but much larger; still fast to encode at level 1.
                image.save(buffer, format="PNG", compress_level=1)
                mimetype = PNG_MIME
                extension = "png"
            else:
                image.save(
                    buffer,
                    format="JPEG",
                    quality=JPEG_QUALITY,
                    optimize=False,
                )
                mimetype = JPEG_MIME
                extension = "jpg"
            payload = buffer.getvalue()

    response = Response(payload, mimetype=mimetype)
    response.headers["Cache-Control"] = "no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Disposition"] = (
        f'inline; filename="tail-snap-{mode}.{extension}"'
    )
    response.headers["X-Tail-Snap-Monitor"] = str(index)
    response.headers["X-Tail-Snap-Format"] = image_format
    return response


def _handle_capture(mode: str):
    try:
        return _capture_image(mode)
    except CaptureRequestError as exc:
        return jsonify(error=str(exc)), 400
    except Exception as exc:  # pragma: no cover - depends on the live desktop
        app.logger.exception("capture failed")
        return jsonify(error=f"Capture failed: {exc}"), 500


@app.get("/")
def index():
    response = Response(INDEX_HTML, mimetype="text/html")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/monitors")
def get_monitors():
    try:
        with _CAPTURE_LOCK:
            with new_mss() as sct:
                return jsonify(monitor_list(sct))
    except Exception as exc:  # pragma: no cover - depends on the live desktop
        app.logger.exception("monitor enumeration failed")
        return jsonify(error=f"Monitor detection failed: {exc}"), 500


@app.get("/capture/left")
def capture_left():
    return _handle_capture("left")


@app.get("/capture/right")
def capture_right():
    return _handle_capture("right")


@app.get("/capture/full")
def capture_full():
    return _handle_capture("full")


INDEX_HTML = r"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#07090e">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="tail-snap">
<title>tail-snap</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect width='64' height='64' rx='15' fill='%2310131b'/%3E%3Crect x='13' y='21' width='38' height='27' rx='6' fill='none' stroke='%237c9cff' stroke-width='3'/%3E%3Ccircle cx='32' cy='34.5' r='6' fill='%237c9cff'/%3E%3C/svg%3E">
<style>
:root {
  color-scheme: dark;
  --bg: #07090e;
  --panel: #10131b;
  --panel-2: #161a24;
  --border: rgba(255, 255, 255, 0.08);
  --border-strong: rgba(255, 255, 255, 0.15);
  --text: #eef1f8;
  --muted: #8b94a9;
  --accent: #7c9cff;
  --accent-2: #b78cff;
  --ok: #5fe3a1;
  --danger: #ff8095;
  --radius: 20px;
}
* { box-sizing: border-box; }
[hidden] { display: none !important; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  min-height: 100dvh;
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
  background:
    radial-gradient(1000px 620px at 15% -12%, rgba(124, 156, 255, 0.18), transparent 62%),
    radial-gradient(820px 520px at 105% 8%, rgba(183, 140, 255, 0.11), transparent 58%),
    var(--bg);
}
button, select { font: inherit; }
button { cursor: pointer; -webkit-tap-highlight-color: transparent; }
button:focus-visible, select:focus-visible, a:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.app {
  width: 100%;
  max-width: 560px;
  margin: 0 auto;
  padding: max(20px, env(safe-area-inset-top)) max(16px, env(safe-area-inset-right)) calc(28px + env(safe-area-inset-bottom)) max(16px, env(safe-area-inset-left));
}
.topbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.brand { display: flex; align-items: center; gap: 12px; min-width: 0; }
.logo {
  width: 44px;
  height: 44px;
  flex: 0 0 44px;
  display: grid;
  place-items: center;
  border-radius: 14px;
  color: var(--accent);
  background: linear-gradient(135deg, rgba(124, 156, 255, 0.28), rgba(183, 140, 255, 0.10));
  border: 1px solid rgba(124, 156, 255, 0.34);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08), 0 8px 24px rgba(70, 90, 180, 0.18);
}
.logo svg { width: 23px; height: 23px; }
.brand-text { min-width: 0; }
h1 { margin: 0; font-size: 21px; font-weight: 700; letter-spacing: -0.03em; }
.status {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.status::before {
  content: "";
  display: inline-block;
  width: 6px;
  height: 6px;
  margin-right: 6px;
  border-radius: 50%;
  background: var(--muted);
  vertical-align: 1px;
}
.status[data-tone="ok"] { color: var(--ok); }
.status[data-tone="ok"]::before { background: var(--ok); box-shadow: 0 0 8px rgba(95, 227, 161, 0.8); }
.status[data-tone="error"] { color: var(--danger); }
.status[data-tone="error"]::before { background: var(--danger); }
.status[data-tone="busy"] { color: var(--accent); }
.status[data-tone="busy"]::before { background: var(--accent); box-shadow: 0 0 8px rgba(124, 156, 255, 0.8); animation: pulse 1s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.35; } }
.monitor-card {
  margin-top: 18px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.025);
}
.monitor-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 8px; }
.monitor-row label {
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  color: var(--muted);
}
.format-toggle {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--panel-2);
}
.format-opt {
  padding: 4px 10px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--muted);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.08em;
  transition: color 0.2s ease, background 0.2s ease;
}
.format-opt.is-active { color: #fff; background: rgba(124, 156, 255, 0.28); }
.format-opt:disabled { opacity: 0.5; cursor: default; }
.secure-pill {
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.08em;
  color: var(--ok);
  background: rgba(95, 227, 161, 0.1);
  border: 1px solid rgba(95, 227, 161, 0.22);
  padding: 3px 7px;
  border-radius: 999px;
}
.select-wrap { position: relative; }
.select-wrap::after {
  content: "";
  position: absolute;
  right: 16px;
  top: 50%;
  width: 8px;
  height: 8px;
  border-right: 2px solid var(--muted);
  border-bottom: 2px solid var(--muted);
  transform: translateY(-72%) rotate(45deg);
  pointer-events: none;
}
select {
  width: 100%;
  appearance: none;
  -webkit-appearance: none;
  padding: 13px 42px 13px 14px;
  font-size: 16px;
  color: var(--text);
  background: var(--panel-2);
  border: 1px solid var(--border);
  border-radius: 13px;
}
select:disabled { opacity: 0.6; }
.notice {
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid rgba(255, 200, 100, 0.22);
  border-radius: 12px;
  background: rgba(255, 200, 100, 0.08);
  color: #f4d290;
  font-size: 12px;
  line-height: 1.45;
}
.capture-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 14px; }
.capture {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  min-height: 126px;
  padding: 15px;
  text-align: left;
  color: var(--text);
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.035), rgba(255, 255, 255, 0.008)), var(--panel);
  border: 1px solid var(--border);
  border-radius: 18px;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04);
  transition: transform 0.12s ease, border-color 0.2s ease, background 0.2s ease;
}
.capture:hover { border-color: var(--border-strong); }
.capture:active { transform: scale(0.975); }
.capture:disabled { opacity: 0.5; cursor: default; transform: none; }
.screen-icon { width: 54px; height: 35px; color: var(--accent); }
.capture-copy { display: flex; flex-direction: column; }
.capture-label { display: block; font-size: 17px; font-weight: 600; letter-spacing: -0.02em; }
.capture-sub { margin-top: 2px; font-size: 12px; color: var(--muted); }
.capture-wide {
  grid-column: 1 / -1;
  flex-direction: row;
  align-items: center;
  justify-content: flex-start;
  gap: 14px;
  min-height: 86px;
  padding: 16px 18px;
  border-color: rgba(124, 156, 255, 0.32);
  background: linear-gradient(135deg, rgba(124, 156, 255, 0.16), rgba(183, 140, 255, 0.08)), var(--panel);
}
.capture-wide .capture-copy { margin-right: auto; }
.stage { margin-top: 16px; }
.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  min-height: 190px;
  padding: 30px 20px;
  text-align: center;
  color: var(--muted);
  background: rgba(255, 255, 255, 0.015);
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius);
}
.empty-state svg { width: 36px; height: 36px; margin-bottom: 10px; opacity: 0.65; }
.empty-state p { margin: 0 0 4px; font-size: 14px; font-weight: 600; color: var(--text); }
.empty-state span { font-size: 12.5px; }
.loading-state { padding: 0; }
.skeleton {
  position: relative;
  overflow: hidden;
  aspect-ratio: 16 / 9;
  border-radius: var(--radius);
  border: 1px solid var(--border);
  background: var(--panel);
}
.skeleton::after {
  content: "";
  position: absolute;
  inset: 0;
  background: linear-gradient(100deg, transparent 20%, rgba(255, 255, 255, 0.06) 45%, transparent 70%);
  transform: translateX(-100%);
  animation: shimmer 1.25s infinite;
}
@keyframes shimmer { to { transform: translateX(100%); } }
.loading-row { display: flex; align-items: center; justify-content: center; gap: 9px; padding: 16px 0 4px; font-size: 13px; color: var(--muted); }
.spinner {
  width: 15px;
  height: 15px;
  border: 2px solid rgba(255, 255, 255, 0.14);
  border-top-color: var(--accent);
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }
.result {
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--panel);
  box-shadow: 0 20px 50px rgba(0, 0, 0, 0.42);
  animation: rise 0.25s ease-out;
}
@keyframes rise { from { opacity: 0; transform: translateY(8px); } }
.result-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 2px 4px 10px; }
.result-tools { display: flex; align-items: center; gap: 8px; min-width: 0; }
.icon-btn {
  display: grid;
  place-items: center;
  flex: 0 0 30px;
  width: 30px;
  height: 30px;
  padding: 0;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: var(--panel-2);
  color: var(--muted);
  transition: color 0.2s ease, border-color 0.2s ease, transform 0.12s ease;
}
.icon-btn:hover { color: var(--text); border-color: var(--border-strong); }
.icon-btn:active { transform: scale(0.94); }
.icon-btn svg { width: 15px; height: 15px; }
.badge {
  padding: 4px 9px;
  border: 1px solid rgba(124, 156, 255, 0.22);
  border-radius: 999px;
  background: rgba(124, 156, 255, 0.13);
  color: var(--accent);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  white-space: nowrap;
}
.meta {
  min-width: 0;
  overflow: hidden;
  color: var(--muted);
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.image-wrap { display: block; overflow: hidden; border: 1px solid var(--border); border-radius: 14px; background: #000; }
#screenshot { display: block; width: 100%; height: auto; }
.actions { display: flex; flex-direction: column; gap: 8px; margin-top: 12px; }
.action {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 9px;
  width: 100%;
  height: 54px;
  padding: 0 16px;
  border: 1px solid var(--border);
  border-radius: 14px;
  background: var(--panel-2);
  color: var(--text);
  font-size: 15px;
  font-weight: 600;
  transition: transform 0.12s ease, filter 0.2s ease;
}
.action svg { width: 19px; height: 19px; flex: 0 0 19px; }
.action:hover { filter: brightness(1.1); }
.action:active { transform: scale(0.985); }
.action.primary {
  border: 0;
  color: #fff;
  background: linear-gradient(135deg, #5b8bff 0%, #8f6dff 55%, #c06cff 100%);
  box-shadow: 0 12px 30px rgba(110, 100, 255, 0.28), inset 0 1px 0 rgba(255, 255, 255, 0.2);
}
.hint { margin: 10px 4px 2px; color: var(--muted); font-size: 11.5px; line-height: 1.5; text-align: center; }
.foot {
  display: flex;
  justify-content: center;
  gap: 7px;
  margin-top: 24px;
  color: rgba(139, 148, 169, 0.6);
  font-size: 10.5px;
  letter-spacing: 0.05em;
  text-transform: uppercase;
}
.toast {
  position: fixed;
  left: 50%;
  bottom: calc(18px + env(safe-area-inset-bottom));
  z-index: 50;
  max-width: calc(100vw - 32px);
  padding: 11px 16px;
  border-radius: 12px;
  background: #eef1f8;
  color: #0a0c10;
  font-size: 13px;
  font-weight: 600;
  text-align: center;
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.5);
  opacity: 0;
  transform: translate(-50%, 16px);
  pointer-events: none;
  transition: opacity 0.18s ease, transform 0.18s ease;
}
.toast.show { opacity: 1; transform: translate(-50%, 0); }
@media (max-width: 360px) {
  .capture { min-height: 116px; padding: 13px; }
  .capture-label { font-size: 15px; }
  .screen-icon { width: 46px; }
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { animation-duration: 0.01ms !important; animation-iteration-count: 1 !important; transition-duration: 0.01ms !important; }
}
</style>
</head>

<body>
<main class="app">
  <header class="topbar">
    <div class="brand">
      <span class="logo" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M4 8.5h2.2l1.4-2h8.8l1.4 2H20a1 1 0 0 1 1 1v8.5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9.5a1 1 0 0 1 1-1Z"/>
          <circle cx="12" cy="13.5" r="3.2"/>
        </svg>
      </span>
      <div class="brand-text">
        <h1>tail-snap</h1>
        <p class="status" id="status" role="status" aria-live="polite">Finding displays…</p>
      </div>
    </div>
    <span class="secure-pill" id="securePill" hidden>Secure</span>
  </header>

  <section class="monitor-card" aria-label="Monitor selection">
    <div class="monitor-row">
      <label for="monitor">Monitor</label>
      <div class="format-toggle" id="formatToggle" role="group" aria-label="Capture format">
        <button type="button" class="format-opt is-active" data-format="jpg" aria-pressed="true" title="Smaller files, fastest to send">JPG</button>
        <button type="button" class="format-opt" data-format="png" aria-pressed="false" title="Lossless, larger files">PNG</button>
      </div>
    </div>
    <div class="select-wrap">
      <select id="monitor" aria-label="Select monitor">
        <option value="">Detecting displays…</option>
      </select>
    </div>
  </section>

  <div class="notice" id="httpNotice" hidden>
    Plain HTTP — sharing and clipboard are limited. Long-press the screenshot to save or share it.
  </div>

  <section class="capture-grid" aria-label="Capture controls">
    <button type="button" class="capture" data-mode="left" aria-label="Capture left half of the display">
      <svg class="screen-icon" viewBox="0 0 56 36" fill="none" aria-hidden="true">
        <rect x="1.5" y="1.5" width="53" height="27" rx="5" stroke="currentColor" stroke-opacity=".35" stroke-width="2"/>
        <path d="M24 4H6a2 2 0 0 0-2 2v17a2 2 0 0 0 2 2h18V4Z" fill="currentColor" fill-opacity=".9"/>
        <path d="M22 35h12M28 29v6" stroke="currentColor" stroke-opacity=".35" stroke-width="2" stroke-linecap="round"/>
      </svg>
      <span class="capture-copy">
        <span class="capture-label">Left Half</span>
        <span class="capture-sub">50% of the display</span>
      </span>
    </button>

    <button type="button" class="capture" data-mode="right" aria-label="Capture right half of the display">
      <svg class="screen-icon" viewBox="0 0 56 36" fill="none" aria-hidden="true">
        <rect x="1.5" y="1.5" width="53" height="27" rx="5" stroke="currentColor" stroke-opacity=".35" stroke-width="2"/>
        <path d="M32 4h18a2 2 0 0 1 2 2v17a2 2 0 0 1-2 2H32V4Z" fill="currentColor" fill-opacity=".9"/>
        <path d="M22 35h12M28 29v6" stroke="currentColor" stroke-opacity=".35" stroke-width="2" stroke-linecap="round"/>
      </svg>
      <span class="capture-copy">
        <span class="capture-label">Right Half</span>
        <span class="capture-sub">50% of the display</span>
      </span>
    </button>

    <button type="button" class="capture capture-wide" data-mode="full" aria-label="Capture the full display">
      <svg class="screen-icon" viewBox="0 0 56 36" fill="none" aria-hidden="true">
        <rect x="1.5" y="1.5" width="53" height="27" rx="5" stroke="currentColor" stroke-opacity=".35" stroke-width="2"/>
        <rect x="4" y="4" width="48" height="22" rx="3" fill="currentColor" fill-opacity=".9"/>
        <path d="M22 35h12M28 29v6" stroke="currentColor" stroke-opacity=".35" stroke-width="2" stroke-linecap="round"/>
      </svg>
      <span class="capture-copy">
        <span class="capture-label">Full Screen</span>
        <span class="capture-sub">The whole display</span>
      </span>
    </button>
  </section>

  <section class="stage" aria-label="Screenshot preview">
    <div class="empty-state" id="emptyState">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true">
        <path d="M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3"/>
        <rect x="8" y="8" width="8" height="8" rx="2"/>
      </svg>
      <p>No capture yet</p>
      <span>Choose a view above to grab this screen.</span>
    </div>

    <div class="loading-state" id="loadingState" hidden>
      <div class="skeleton"></div>
      <div class="loading-row"><span class="spinner" aria-hidden="true"></span><span id="loadingLabel">Capturing…</span></div>
    </div>

    <div class="result" id="result" hidden>
      <div class="result-head">
        <span class="badge" id="previewLabel">Screenshot</span>
        <div class="result-tools">
          <span class="meta" id="previewMeta"></span>
          <button type="button" class="icon-btn" id="retakeBtn" title="Capture again" aria-label="Capture again">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M21 12a9 9 0 1 1-2.64-6.36"/>
              <path d="M21 3v6h-6"/>
            </svg>
          </button>
        </div>
      </div>
      <a class="image-wrap" id="imageLink" href="#" target="_blank" rel="noopener">
        <img id="screenshot" alt="" decoding="async">
      </a>
      <div class="actions">
        <button type="button" class="action primary" id="shareBtn" hidden>
          <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <path d="M12 2.5c.4 4.3 2.7 6.6 7 7-4.3.4-6.6 2.7-7 7-.4-4.3-2.7-6.6-7-7 4.3-.4 6.6-2.7 7-7Z"/>
            <path d="M19 14.5c.2 2 1.3 3.1 3.3 3.3-2 .2-3.1 1.3-3.3 3.3-.2-2-1.3-3.1-3.3-3.3 2-.2 3.1-1.3 3.3-3.3Z" opacity=".7"/>
          </svg>
          <span>Share to Gemini</span>
        </button>
        <button type="button" class="action" id="copyBtn" hidden>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <rect x="9" y="9" width="11" height="11" rx="2"/>
            <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>
          </svg>
          <span>Copy Image</span>
        </button>
      </div>
      <p class="hint" id="hint" hidden></p>
    </div>
  </section>

  <footer class="foot">
    <span>tail-snap</span>
    <span aria-hidden="true">·</span>
    <span>Tailscale only</span>
  </footer>
</main>
<div class="toast" id="toast" role="status" aria-live="polite"></div>

<script>
(() => {
  "use strict";

  const MODE_INFO = {
    left: { label: "Left half", loading: "Capturing the left half…" },
    right: { label: "Right half", loading: "Capturing the right half…" },
    full: { label: "Full screen", loading: "Capturing the full screen…" },
  };

  const byId = (id) => document.getElementById(id);

  // The app may be proxied under a Tailscale Serve path such as /tail-snap/,
  // so resolve API calls relative to the page instead of hardcoding "/".
  const BASE = (() => {
    const path = window.location.pathname;
    return path.endsWith("/") ? path : path + "/";
  })();

  const els = {
    status: byId("status"),
    securePill: byId("securePill"),
    monitor: byId("monitor"),
    httpNotice: byId("httpNotice"),
    empty: byId("emptyState"),
    loading: byId("loadingState"),
    loadingLabel: byId("loadingLabel"),
    result: byId("result"),
    image: byId("screenshot"),
    imageLink: byId("imageLink"),
    previewLabel: byId("previewLabel"),
    previewMeta: byId("previewMeta"),
    retakeBtn: byId("retakeBtn"),
    shareBtn: byId("shareBtn"),
    copyBtn: byId("copyBtn"),
    hint: byId("hint"),
    toast: byId("toast"),
    captures: Array.from(document.querySelectorAll(".capture")),
    formats: Array.from(document.querySelectorAll(".format-opt")),
  };

  const state = {
    busy: false,
    blob: null,
    file: null,
    url: null,
    mode: null,
    format: "jpg",
    canShare: false,
  };

  let toastTimer = 0;

  function toast(message, ms = 3000) {
    window.clearTimeout(toastTimer);
    els.toast.textContent = message;
    els.toast.classList.add("show");
    toastTimer = window.setTimeout(() => els.toast.classList.remove("show"), ms);
  }

  function setStatus(message, tone = "") {
    els.status.textContent = message;
    els.status.dataset.tone = tone;
  }

  function showStage(stage) {
    els.empty.hidden = stage !== "empty";
    els.loading.hidden = stage !== "loading";
    els.result.hidden = stage !== "result";
  }

  function setBusy(busy) {
    state.busy = busy;
    els.captures.forEach((button) => {
      button.disabled = busy;
    });
    els.monitor.disabled = busy;
    els.formats.forEach((button) => {
      button.disabled = busy;
    });
  }

  function setFormat(format) {
    if (format !== "jpg" && format !== "png") return;
    if (state.format === format) return;
    state.format = format;
    els.formats.forEach((button) => {
      const active = button.dataset.format === format;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", String(active));
    });
    if (state.blob) toast(`${format.toUpperCase()} selected — capture again to refresh the image.`);
  }

  function canShareFile(file) {
    try {
      return Boolean(navigator.share && navigator.canShare && navigator.canShare({ files: [file] }));
    } catch (_) {
      return false;
    }
  }

  function pad(value) {
    return String(value).padStart(2, "0");
  }

  function timestamp() {
    const now = new Date();
    return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  }

  function humanSize(bytes) {
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function captureUrl(mode) {
    // The server defaults to JPEG; `format` is always sent explicitly so the
    // toggle stays authoritative. URLs stay relative for Serve mount paths.
    const params = new URLSearchParams();
    const monitor = els.monitor.value;
    if (monitor) params.set("monitor", monitor);
    params.set("format", state.format);
    return BASE + "capture/" + mode + "?" + params.toString();
  }

  function fileExtension(blob) {
    return blob.type === "image/jpeg" ? "jpg" : "png";
  }

  // Mobile browsers generally only accept image/png in ClipboardItem, so JPEG
  // captures are re-encoded to PNG right before being written to the clipboard.
  async function toPngBlob(blob) {
    let source;
    let objectUrl = null;

    if (typeof createImageBitmap === "function") {
      try {
        source = await createImageBitmap(blob);
      } catch (_) {
        source = null;
      }
    }

    if (!source) {
      objectUrl = URL.createObjectURL(blob);
      try {
        source = await new Promise((resolve, reject) => {
          const img = new Image();
          img.onload = () => resolve(img);
          img.onerror = () => reject(new Error("Could not decode the image"));
          img.src = objectUrl;
        });
      } finally {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
      }
    }

    const width = source.width || source.naturalWidth;
    const height = source.height || source.naturalHeight;
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;

    const context = canvas.getContext("2d");
    if (!context) throw new Error("Canvas is unavailable");
    context.drawImage(source, 0, 0);

    try {
      return await new Promise((resolve, reject) => {
        canvas.toBlob(
          (png) => (png ? resolve(png) : reject(new Error("PNG encoding failed"))),
          "image/png"
        );
      });
    } finally {
      if (source.close) source.close();
    }
  }

  function clipboardPng(blob) {
    return blob.type === "image/png" ? Promise.resolve(blob) : toPngBlob(blob);
  }

  async function loadMonitors() {
    try {
      const response = await fetch(BASE + "monitors", { cache: "no-store" });
      if (!response.ok) throw new Error(`Monitor list failed (${response.status})`);
      const monitors = await response.json();
      if (!Array.isArray(monitors) || monitors.length === 0) {
        throw new Error("No physical displays found");
      }

      els.monitor.innerHTML = "";
      const main = monitors.find((monitor) => monitor.is_main) || monitors[0];
      for (const monitor of monitors) {
        const option = document.createElement("option");
        option.value = String(monitor.index);
        option.textContent = `Display ${monitor.index} — ${monitor.width}×${monitor.height}` + (monitor.is_main ? " · Main" : "");
        els.monitor.appendChild(option);
      }
      els.monitor.value = String(main.index);
      setStatus(`Display ${main.index}${main.is_main ? " · Main" : ""} · ${main.width}×${main.height}`);
    } catch (error) {
      console.error(error);
      els.monitor.innerHTML = '<option value="">Main display (auto)</option>';
      setStatus("Monitor detection failed", "error");
      toast("Could not list monitors: " + error.message, 4500);
    }
  }
  function updateActions() {
    const canCopy = Boolean(window.isSecureContext && navigator.clipboard && "ClipboardItem" in window);
    els.shareBtn.hidden = !state.canShare;
    els.copyBtn.hidden = !canCopy;

    if (!window.isSecureContext) {
      els.hint.textContent = "You're on plain HTTP, so the share sheet and clipboard may be blocked. Long-press the image and choose Save or Share.";
    } else if (!state.canShare) {
      els.hint.textContent = "This browser can't share files directly. Long-press the image to save it, or use Copy Image.";
    } else {
      els.hint.textContent = "Choose Gemini in the share sheet. JPG sends fastest; PNG is lossless. If Gemini isn't listed, copy the image and paste it into Gemini.";
    }
    els.hint.hidden = false;
  }

  async function capture(mode) {
    if (state.busy) return;
    const info = MODE_INFO[mode];
    if (!info) return;

    setBusy(true);
    setStatus(info.loading, "busy");
    els.loadingLabel.textContent = info.loading;
    els.previewMeta.textContent = "";
    showStage("loading");

    try {
      const response = await fetch(captureUrl(mode), { cache: "no-store" });
      if (!response.ok) {
        let message = `Capture failed (${response.status})`;
        try {
          const data = await response.json();
          if (data && data.error) message = data.error;
        } catch (_) {}
        throw new Error(message);
      }

      const blob = await response.blob();
      if (!blob.type.startsWith("image/")) throw new Error("The server did not return an image");

      if (state.url) URL.revokeObjectURL(state.url);
      state.blob = blob;
      state.url = URL.createObjectURL(blob);
      state.mode = mode;
      state.file = null;
      state.canShare = false;

      try {
        // Share the fetched bytes as-is; only the name matches its real type.
        state.file = new File(
          [blob],
          `tail-snap-${mode}-${timestamp()}.${fileExtension(blob)}`,
          { type: blob.type }
        );
        state.canShare = canShareFile(state.file);
      } catch (_) {
        state.file = null;
      }

      els.image.onload = () => {
        const formatLabel = fileExtension(blob).toUpperCase();
        els.previewMeta.textContent = `${els.image.naturalWidth}×${els.image.naturalHeight} · ${formatLabel} · ${humanSize(blob.size)}`;
      };
      els.image.src = state.url;
      els.image.alt = `Captured ${info.label.toLowerCase()} of the selected display`;
      els.imageLink.href = state.url;
      els.imageLink.setAttribute("aria-label", `Open the ${info.label.toLowerCase()} screenshot full size`);
      els.previewLabel.textContent = info.label;
      updateActions();
      showStage("result");
      setStatus(`Captured ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} · ${info.label}`, "ok");
    } catch (error) {
      console.error(error);
      toast(error.message || "Capture failed", 4200);
      setStatus("Capture failed", "error");
      showStage(state.blob ? "result" : "empty");
    } finally {
      setBusy(false);
    }
  }

  els.captures.forEach((button) => {
    button.addEventListener("click", () => capture(button.dataset.mode));
  });

  els.monitor.addEventListener("change", () => {
    const option = els.monitor.selectedOptions[0];
    if (option) setStatus(option.textContent);
    if (state.blob) toast("Display changed — capture again to refresh the image.");
  });

  els.formats.forEach((button) => {
    button.addEventListener("click", () => setFormat(button.dataset.format));
  });

  els.retakeBtn.addEventListener("click", () => {
    if (state.mode) capture(state.mode);
  });

  els.shareBtn.addEventListener("click", async () => {
    if (!state.file) return;
    if (!canShareFile(state.file)) {
      toast("Sharing isn't available here — long-press the image instead.");
      return;
    }
    try {
      await navigator.share({
        files: [state.file],
        title: "tail-snap screenshot",
        text: "Screenshot from my PC",
      });
      setStatus("Shared", "ok");
    } catch (error) {
      if (error && error.name === "AbortError") return;
      console.error(error);
      toast("Share failed — long-press the image instead.");
    }
  });

  els.copyBtn.addEventListener("click", async () => {
    if (!state.blob) return;
    if (!navigator.clipboard || !("ClipboardItem" in window)) {
      toast("Image clipboard isn't supported here — long-press the image instead.");
      return;
    }
    try {
      // Build the ClipboardItem synchronously inside the tap so Safari keeps
      // the user gesture; the Promise resolves to PNG (converted if needed).
      const item = new ClipboardItem({ "image/png": clipboardPng(state.blob) });
      await navigator.clipboard.write([item]);
      toast("Image copied to clipboard");
    } catch (error) {
      console.error(error);
      toast("Copy failed — long-press the image instead.");
    }
  });

  if (window.isSecureContext) {
    els.securePill.hidden = false;
  } else {
    els.httpNotice.hidden = false;
  }

  showStage("empty");
  loadMonitors();
})();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    print("tail-snap is starting...")
    print("Local:  http://localhost:5000")
    print("Phone:  use the Tailscale Serve URL printed by start.bat")
    app.run(host="0.0.0.0", port=5000, threaded=True, debug=False, use_reloader=False)
