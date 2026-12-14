"""Desktop control panel for tail-snap.

This is the entry point used by the Windows executable. It starts the Flask
server in a background thread, configures Tailscale Serve when the CLI is
available, and shows a small dark panel with the phone URL.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path

APP_NAME = "tail-snap"
PORT = 5000
SERVE_PATH = "/tail-snap"
LOCAL_URL = f"http://localhost:{PORT}"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TAILNET = ipaddress.ip_network("100.64.0.0/10")


def runtime_dir() -> Path:
    base = (
        os.environ.get("LOCALAPPDATA")
        or os.environ.get("XDG_STATE_HOME")
        or str(Path.home())
    )
    path = Path(base) / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def resource_path(relative: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative


LOG_PATH = runtime_dir() / "tail-snap.log"
NO_CONSOLE = sys.stdout is None or sys.stderr is None


def _prepare_streams() -> None:
    """Windowed PyInstaller apps have no stdout/stderr; send them to a log."""
    if NO_CONSOLE:
        stream = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = stream
        if sys.stderr is None:
            sys.stderr = stream


_prepare_streams()
_handlers: list[logging.Handler] = [logging.FileHandler(LOG_PATH, encoding="utf-8")]
if not NO_CONSOLE:
    _handlers.append(logging.StreamHandler(sys.stderr))
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=_handlers,
)
logging.getLogger("werkzeug").setLevel(logging.WARNING)
log = logging.getLogger("tail-snap.desktop")

from app import app  # noqa: E402  (logging must be ready first)


def _run(command: list[str], timeout: int = 20) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=NO_WINDOW,
        )
    except Exception:
        log.exception("Command failed: %s", command)
        return None


def find_tailscale() -> str | None:
    """Find the CLI in PATH or the standard Windows install location."""
    found = shutil.which("tailscale")
    if found:
        return found

    candidates = []
    for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
        root = os.environ.get(env_name)
        if root:
            candidates.append(Path(root) / "Tailscale" / "tailscale.exe")
    candidates.append(Path(r"C:\Program Files\Tailscale\tailscale.exe"))

    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _url_from_json(raw: str) -> str | None:
    """Pick the HTTPS mount that proxies to this app from status --json."""
    try:
        payload = json.loads(raw)
    except ValueError:
        return None

    targets = {
        f"http://127.0.0.1:{PORT}".rstrip("/"),
        f"http://localhost:{PORT}".rstrip("/"),
    }
    ranked: list[tuple[int, str]] = []

    for host_key, conf in (payload.get("Web") or {}).items():
        host = host_key.rsplit(":", 1)[0]
        handlers = conf.get("Handlers") or {}
        for path, handler in handlers.items():
            proxy = str(handler.get("Proxy") or "").rstrip("/")
            if proxy not in targets:
                continue
            mount = path.rstrip("/")
            rank = 0 if mount == SERVE_PATH else 1 if mount == "" else 2
            ranked.append((rank, f"https://{host}{mount}/"))

    if not ranked:
        return None
    ranked.sort()
    return ranked[0][1]


def _serve_url(exe: str) -> str | None:
    status = _run([exe, "serve", "status", "--json"], timeout=15)
    if status is not None and status.returncode == 0:
        url = _url_from_json(status.stdout)
        if url:
            return url

    text = _run([exe, "serve", "status"], timeout=15)
    if text is None or text.returncode != 0:
        return None

    lines = [
        line.strip()
        for line in text.stdout.splitlines()
        if line.strip().startswith("https://")
    ]
    for line in lines:
        if line.rstrip("/").endswith(SERVE_PATH):
            return line if line.endswith("/") else line + "/"
    if lines:
        return lines[0] if lines[0].endswith("/") else lines[0] + "/"
    return None


def configure_tailscale() -> str | None:
    """Enable Tailscale Serve under SERVE_PATH and return its HTTPS URL."""
    exe = find_tailscale()
    if not exe:
        log.info("Tailscale CLI not found; using a direct network URL")
        return None

    served = _run([exe, "serve", "--bg", "--set-path", SERVE_PATH, str(PORT)])
    if served is None or served.returncode != 0:
        detail = (served.stderr if served else "").strip()
        log.warning(
            "tailscale serve --set-path failed (%s); falling back to a root mount",
            detail or "unknown error",
        )
        served = _run([exe, "serve", "--bg", str(PORT)])

    if served is None or served.returncode != 0:
        detail = (served.stderr if served else "").strip()
        log.warning("tailscale serve failed: %s", detail or "unknown error")
        return None

    url = _serve_url(exe)
    if url:
        log.info("Tailscale Serve URL: %s", url)
        return url

    log.warning("Could not read the URL from tailscale serve status")
    return None


def ipv4_addresses() -> list[str]:
    result = _run(["ipconfig"], timeout=8)
    text = result.stdout if result else ""
    addresses: list[str] = []

    for candidate in re.findall(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", text):
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError:
            continue
        if address.is_loopback or address.is_link_local or address.is_multicast:
            continue
        if str(address) not in addresses:
            addresses.append(str(address))

    return addresses


def _pretty_url(url: str) -> str:
    """Break a URL after its host so long tailnet names wrap cleanly."""
    head, sep, rest = url.partition("://")
    if not sep:
        return url
    host, slash, path = rest.partition("/")
    if not slash:
        return url
    return f"{head}://{host}\n/{path}"


def find_fallback_url() -> tuple[str, str]:
    """Return (url, kind) using the Tailscale IP or a private LAN address."""
    addresses = ipv4_addresses()

    for candidate in addresses:
        if ipaddress.ip_address(candidate) in TAILNET:
            return f"http://{candidate}:{PORT}", "tailnet"

    for candidate in addresses:
        if ipaddress.ip_address(candidate).is_private:
            return f"http://{candidate}:{PORT}", "lan"

    return "", "none"


BG = "#07090e"
PANEL = "#10131b"
PANEL_2 = "#161a24"
BORDER = "#252c3a"
TEXT = "#eef1f8"
MUTED = "#8b94a9"
ACCENT = "#6f8cff"
ACCENT_HOVER = "#86a0ff"
OK = "#5fe3a1"
WARN = "#f4c96b"
DANGER = "#ff8095"
FONT = "Segoe UI"
MONO = "Consolas"


def _apply_dark_titlebar(window: tk.Tk) -> None:
    """Paint the native Windows title bar to match the dark panel."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        if not hwnd:
            return

        enabled = ctypes.c_int(1)
        for attribute in (20, 19):  # Win11 / Win10 1809+
            if (
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(enabled), ctypes.sizeof(enabled)
                )
                == 0
            ):
                break

        color = ctypes.c_int(0x000E0907)  # COLORREF: 0x00BBGGRR (#07090e)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 35, ctypes.byref(color), ctypes.sizeof(color)
        )
        border = ctypes.c_int(0x003A2C25)  # #252c3a
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 34, ctypes.byref(border), ctypes.sizeof(border)
        )
    except Exception:
        log.debug("Dark title bar unavailable", exc_info=True)


def _set_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _fatal(message: str) -> None:
    log.error(message)
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, APP_NAME, 0x10)
            return
        except Exception:
            pass
    print(message, file=sys.stderr)


class TailSnapApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.server = None
        self.server_thread = None
        self.phone_url = ""
        self._closing = False
        self._qr_window: tk.Toplevel | None = None
        self._images: list[tk.PhotoImage] = []
        self._ui_queue: queue.Queue[tuple[str, str, str]] = queue.Queue()

        self._build()
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.after(150, self.start_server)

    # ---------- layout ----------

    def _build(self) -> None:
        self.root.title(APP_NAME)
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        self._set_icon()

        main = tk.Frame(self.root, bg=BG, padx=22, pady=20)
        main.pack(fill="both", expand=True)

        self._build_header(main)
        self._build_phone_card(main)
        self._build_local_card(main)

        tk.Label(
            main,
            text="Tip: set games to Windowed Fullscreen / Borderless for clean captures.",
            bg=BG,
            fg=MUTED,
            font=(FONT, 8),
            wraplength=420,
            justify="left",
        ).pack(fill="x", pady=(2, 0))

        self._build_footer(main)
        self._fit_window(center=True)
        self.root.deiconify()
        _apply_dark_titlebar(self.root)

    def _set_icon(self) -> None:
        ico = resource_path("assets/tail-snap.ico")
        if ico.is_file():
            try:
                self.root.iconbitmap(default=str(ico))
            except Exception:
                log.debug("Could not set the .ico window icon", exc_info=True)

        png = resource_path("assets/tail-snap.png")
        self.header_icon = None
        if png.is_file():
            try:
                full = tk.PhotoImage(file=str(png))
                self._images.append(full)
                self.root.iconphoto(True, full)
                factor = max(1, round(full.width() / 56))
                self.header_icon = full.subsample(factor, factor) if factor > 1 else full
                self._images.append(self.header_icon)
            except Exception:
                log.debug("Could not load the PNG icon", exc_info=True)

    def _build_header(self, parent: tk.Frame) -> None:
        header = tk.Frame(parent, bg=BG)
        header.pack(fill="x")

        if self.header_icon is not None:
            tk.Label(header, image=self.header_icon, bg=BG).pack(side="left", padx=(0, 13))

        text = tk.Frame(header, bg=BG)
        text.pack(side="left", fill="x", expand=True)
        tk.Label(
            text, text=APP_NAME, bg=BG, fg=TEXT, font=(FONT, 19, "bold")
        ).pack(anchor="w")
        tk.Label(
            text,
            text="Screenshot bridge for your tailnet",
            bg=BG,
            fg=MUTED,
            font=(FONT, 9),
        ).pack(anchor="w", pady=(1, 0))

        self.status_label = tk.Label(
            parent, text="●  Starting server…", bg=BG, fg=MUTED, font=(FONT, 9)
        )
        self.status_label.pack(anchor="w", pady=(13, 14))

    def _build_phone_card(self, parent: tk.Frame) -> None:
        card = self._card(parent)
        head = tk.Frame(card, bg=PANEL)
        head.pack(fill="x")
        tk.Label(
            head, text="PHONE URL", bg=PANEL, fg=MUTED, font=(FONT, 8, "bold")
        ).pack(side="left")
        self.phone_chip = tk.Label(
            head,
            text="CHECKING",
            bg=PANEL_2,
            fg=MUTED,
            font=(FONT, 7, "bold"),
            padx=7,
            pady=2,
        )
        self.phone_chip.pack(side="right")

        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", pady=(8, 0))
        self.phone_var = tk.StringVar(value="Detecting…")
        self.phone_entry = tk.Entry(
            row,
            textvariable=self.phone_var,
            state="readonly",
            readonlybackground=PANEL_2,
            fg=TEXT,
            font=(MONO, 9),
            bd=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            insertbackground=TEXT,
            width=38,
        )
        self.phone_entry.pack(side="left", fill="x", expand=True, ipady=8)

        self.copy_btn = self._button(
            row, "Copy", self.copy_phone, kind="secondary", compact=True
        )
        self.copy_btn.configure(state="disabled")
        self.copy_btn.pack(side="left", padx=(8, 0))

        self.phone_note = tk.Label(
            card,
            text="Checking Tailscale and your network…",
            bg=PANEL,
            fg=MUTED,
            font=(FONT, 8),
            wraplength=400,
            justify="left",
        )
        self.phone_note.pack(fill="x", pady=(8, 0))

        links = tk.Frame(card, bg=PANEL)
        links.pack(fill="x", pady=(6, 0))
        self.qr_link = self._link(links, "Show QR code", self.show_qr, bg=PANEL)
        self.qr_link.configure(state="disabled")
        self.qr_link.pack(side="left")

    def _build_local_card(self, parent: tk.Frame) -> None:
        card = self._card(parent)
        tk.Label(
            card, text="THIS PC", bg=PANEL, fg=MUTED, font=(FONT, 8, "bold")
        ).pack(anchor="w")

        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", pady=(8, 0))
        self.local_var = tk.StringVar(value=LOCAL_URL)
        self.local_entry = tk.Entry(
            row,
            textvariable=self.local_var,
            state="readonly",
            readonlybackground=PANEL_2,
            fg=TEXT,
            font=(MONO, 9),
            bd=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            insertbackground=TEXT,
            width=38,
        )
        self.local_entry.pack(side="left", fill="x", expand=True, ipady=8)

        open_btn = self._button(row, "Open", self.open_local, kind="primary", compact=True)
        open_btn.pack(side="left", padx=(8, 0))

    def _build_footer(self, parent: tk.Frame) -> None:
        footer = tk.Frame(parent, bg=BG)
        footer.pack(fill="x", pady=(13, 0))

        tk.Label(
            footer,
            text="Local only · no cloud",
            bg=BG,
            fg=MUTED,
            font=(FONT, 8),
        ).pack(side="left")

        quit_btn = self._link(footer, "Quit", self.quit)
        quit_btn.pack(side="right", padx=(0, 12))
        logs_btn = self._link(footer, "Logs", self.open_logs)
        logs_btn.pack(side="right")

    def _card(self, parent: tk.Frame) -> tk.Frame:
        card = tk.Frame(
            parent,
            bg=PANEL,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=14,
            pady=11,
        )
        card.pack(fill="x", pady=(0, 10))
        return card

    def _button(
        self,
        parent: tk.Widget,
        text: str,
        command,
        kind: str = "secondary",
        compact: bool = False,
    ) -> tk.Button:
        if kind == "primary":
            bg, hover, fg = ACCENT, ACCENT_HOVER, "#ffffff"
        else:
            bg, hover, fg = PANEL_2, "#1e2431", TEXT

        button = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=hover,
            activeforeground=fg,
            disabledforeground="#5a6275",
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=(FONT, 9 if compact else 10, "bold"),
            cursor="hand2",
            padx=12 if compact else 16,
            pady=7 if compact else 10,
        )

        def enter(_event) -> None:
            if str(button["state"]) != "disabled":
                button.configure(bg=hover)

        def leave(_event) -> None:
            button.configure(bg=bg)

        button.bind("<Enter>", enter)
        button.bind("<Leave>", leave)
        return button

    def _link(
        self, parent: tk.Widget, text: str, command, bg: str = BG
    ) -> tk.Button:
        button = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=MUTED,
            activebackground=bg,
            activeforeground=TEXT,
            disabledforeground="#525a6c",
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=(FONT, 8),
            cursor="hand2",
            padx=2,
            pady=0,
        )
        button.bind("<Enter>", lambda _event: button.configure(fg=TEXT))
        button.bind("<Leave>", lambda _event: button.configure(fg=MUTED))
        return button

    def _fit_window(self, center: bool = False) -> None:
        self.root.update_idletasks()
        width = max(480, self.root.winfo_reqwidth())
        height = self.root.winfo_reqheight()
        if center:
            x = max(0, (self.root.winfo_screenwidth() - width) // 2)
            y = max(0, (self.root.winfo_screenheight() - height) // 2)
            self.root.geometry(f"{width}x{height}+{x}+{y}")
        else:
            self.root.geometry(f"{width}x{height}")

    # ---------- server ----------

    def set_status(self, text: str, color: str = MUTED) -> None:
        self.status_label.configure(text="●  " + text, fg=color)

    def start_server(self) -> None:
        try:
            from werkzeug.serving import make_server

            self.server = make_server("0.0.0.0", PORT, app, threaded=True)
        except OSError:
            log.exception("Could not bind port %s", PORT)
            self.set_status(f"Port {PORT} is already in use", DANGER)
            self.phone_chip.configure(text="OFFLINE", bg="#3a1a22", fg=DANGER)
            self.phone_var.set("Unavailable")
            self.phone_note.configure(
                text=f"Close the other tail-snap instance, or free port {PORT}, then reopen this app."
            )
            self.copy_btn.configure(state="disabled")
            self._fit_window(center=True)
            return
        except Exception:
            log.exception("Server failed to start")
            self.set_status("Server failed to start", DANGER)
            self.phone_note.configure(text=f"See the log for details:\n{LOG_PATH}")
            self._fit_window(center=True)
            return

        self.server_thread = threading.Thread(
            target=self.server.serve_forever, name="tail-snap-http", daemon=True
        )
        self.server_thread.start()
        self.set_status(f"Server running on port {PORT}", OK)
        threading.Thread(
            target=self._detect_urls, name="tail-snap-urls", daemon=True
        ).start()
        self.root.after(120, self._poll_queue)

    def _poll_queue(self) -> None:
        if self._closing:
            return
        try:
            while True:
                kind, url, detail = self._ui_queue.get_nowait()
                if kind == "phone":
                    self._apply_phone_url(url, detail)
        except queue.Empty:
            pass
        self.root.after(120, self._poll_queue)

    def _detect_urls(self) -> None:
        https_url = configure_tailscale()
        if https_url:
            self._ui_queue.put(("phone", https_url, "https"))
            return

        fallback, kind = find_fallback_url()
        self._ui_queue.put(("phone", fallback, kind))

    def _apply_phone_url(self, url: str, kind: str) -> None:
        if self._closing:
            return

        if self._qr_window is not None and self._qr_window.winfo_exists():
            self._qr_window.destroy()
        self._qr_window = None

        self.phone_url = url
        if url:
            self.phone_var.set(url)
            self.copy_btn.configure(state="normal")
            self.qr_link.configure(state="normal")
        else:
            self.phone_var.set("Not detected")
            self.copy_btn.configure(state="disabled")
            self.qr_link.configure(state="disabled")

        if kind == "https":
            self.phone_chip.configure(text="HTTPS · TAILSCALE", bg="#113326", fg=OK)
            self.phone_note.configure(
                text="Open this on your phone with Tailscale connected. Share to Gemini works over HTTPS."
            )
        elif kind == "tailnet":
            self.phone_chip.configure(text="HTTP · TAILNET", bg="#3a2f14", fg=WARN)
            self.phone_note.configure(
                text="Works over Tailscale. For Share to Gemini (HTTPS), run: tailscale serve --bg --set-path /tail-snap 5000"
            )
        elif kind == "lan":
            self.phone_chip.configure(text="HTTP · LAN", bg="#3a2f14", fg=WARN)
            self.phone_note.configure(
                text="Phone must be on the same Wi-Fi. Tailscale is recommended for HTTPS sharing."
            )
        else:
            self.phone_chip.configure(text="NOT FOUND", bg="#3a1a22", fg=DANGER)
            self.phone_note.configure(
                text="Connect Tailscale, or run tailscale serve --bg --set-path /tail-snap 5000, then reopen this app. The local URL still works."
            )

        self._fit_window(center=True)

    # ---------- actions ----------

    def copy_phone(self) -> None:
        if not self.phone_url:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.phone_url)
            self.copy_btn.configure(text="Copied")
            self.root.after(1400, self._reset_copy)
        except tk.TclError:
            log.exception("Clipboard copy failed")
            self.phone_note.configure(
                text="Could not copy automatically. Select the URL and copy it manually."
            )

    def show_qr(self) -> None:
        if not self.phone_url:
            return
        if self._qr_window is not None and self._qr_window.winfo_exists():
            self._qr_window.lift()
            self._qr_window.focus_set()
            return

        try:
            import qrcode
            from PIL import ImageTk
        except Exception:
            log.exception("QR support is unavailable")
            self.phone_note.configure(
                text="QR codes are unavailable in this build. Copy the URL instead."
            )
            return

        try:
            qr = qrcode.QRCode(border=2)
            qr.add_data(self.phone_url)
            qr.make(fit=True)
            # Integer box size keeps every module square and crisp.
            qr.box_size = max(4, 280 // (qr.modules_count + 4))
            image = qr.make_image(fill_color="#0b0e14", back_color="#ffffff").get_image()
            photo = ImageTk.PhotoImage(image)

            window = tk.Toplevel(self.root)
            window.title("Scan to open")
            window.configure(bg=BG)
            window.resizable(False, False)
            window.transient(self.root)
            window._qr_photo = photo  # keep the image alive

            body = tk.Frame(window, bg=BG, padx=20, pady=18)
            body.pack()

            tk.Label(
                body, text="SCAN ON YOUR PHONE", bg=BG, fg=MUTED, font=(FONT, 8, "bold")
            ).pack(anchor="w", pady=(0, 9))

            tk.Label(
                body, image=photo, bg="#ffffff", bd=0, highlightthickness=0
            ).pack()

            tk.Label(
                body,
                text=_pretty_url(self.phone_url),
                bg=BG,
                fg=TEXT,
                font=(MONO, 8),
                wraplength=300,
                justify="center",
            ).pack(pady=(11, 0))

            tk.Label(
                body,
                text="Point your phone camera at the code.",
                bg=BG,
                fg=MUTED,
                font=(FONT, 8),
                wraplength=260,
                justify="center",
            ).pack(pady=(3, 13))

            self._button(
                body, "Close", window.destroy, kind="secondary", compact=True
            ).pack()

            window.bind("<Escape>", lambda _event: window.destroy())

            window.update_idletasks()
            width = window.winfo_reqwidth()
            height = window.winfo_reqheight()
            x = self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2
            y = self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2
            window.geometry(f"+{max(0, x)}+{max(0, y)}")
            window.focus_set()
            _apply_dark_titlebar(window)
            self._qr_window = window
        except Exception:
            log.exception("Could not render the QR code")
            self.phone_note.configure(
                text="Could not render the QR code. Copy the URL instead."
            )

    def _reset_copy(self) -> None:
        if not self._closing:
            self.copy_btn.configure(text="Copy")

    def open_local(self) -> None:
        try:
            webbrowser.open(LOCAL_URL)
        except Exception:
            log.exception("Could not open the browser")
            self.phone_note.configure(text=f"Open this URL manually: {LOCAL_URL}")

    def open_logs(self) -> None:
        try:
            if sys.platform == "win32":
                os.startfile(str(LOG_PATH))
            else:
                webbrowser.open(LOG_PATH.as_uri())
        except Exception:
            log.exception("Could not open the log file")

    def quit(self) -> None:
        if self._closing:
            return
        self._closing = True
        self.set_status("Stopping…", MUTED)
        self.root.update_idletasks()

        if self.server is not None:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:
                log.exception("Server shutdown failed")

        try:
            self.root.destroy()
        except tk.TclError:
            pass


def main() -> int:
    _set_dpi_awareness()
    try:
        root = tk.Tk()
    except Exception as exc:
        log.exception("Could not create the window")
        _fatal(f"Could not start the desktop UI:\n{exc}")
        return 1

    root.withdraw()
    try:
        root.tk.call("tk", "scaling", root.winfo_fpixels("1i") / 72.0)
    except Exception:
        pass

    try:
        TailSnapApp(root)
        root.mainloop()
    except Exception:
        log.exception("Desktop app crashed")
        try:
            root.destroy()
        except Exception:
            pass
        _fatal("tail-snap hit an unexpected error.\n\nLog file:\n" + str(LOG_PATH))
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

