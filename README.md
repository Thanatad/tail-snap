# tail-snap

**English** · [ภาษาไทย](#ภาษาไทย)

A tiny, local-only screenshot bridge for a Windows gaming PC. Capture the left
half, right half, or full screen of your main display and open, copy, or share
it from your phone over Tailscale.

<p align="center">
  <img src="docs/ui-result.png" alt="tail-snap mobile UI showing a capture with Share to Gemini and Copy Image" width="300">
</p>

- Single-file Flask server (`app.py`) — no templates, build step, CDN, or fonts
- Native-resolution captures via `mss` + Pillow: **JPEG (quality 88) by default**
  for fast phone downloads, **PNG on demand** with `?format=png`
- JPG / PNG toggle next to the monitor picker; text stays sharp at native pixels
- "Share to Gemini" through the Web Share API when served over HTTPS
- Copy Image always lands as PNG on the clipboard, even when the capture is JPEG
- No cloud service, no account, no database, no telemetry — nothing leaves your
  tailnet

**Download:** grab `tail-snap.exe` from the
[latest release](https://github.com/Thanatad/tail-snap/releases/latest) — no
Python needed.

## Quick start (Windows)

**Option A — the app (no Python needed):** double-click **`tail-snap.exe`**.
It starts the server, turns on Tailscale Serve when available, and opens a small
panel with the phone URL, a **Copy** button, and a scannable **QR code**.

**Option B — from source:** install Python 3 from
[python.org](https://www.python.org/downloads/) with "Add Python to PATH"
checked, then double-click **`start.bat`**. It creates `.venv`, installs
dependencies, enables Tailscale Serve under `/tail-snap`, prints the phone URL,
and starts the server on `0.0.0.0:5000`.

On your phone:

1. Connect to the same tailnet with the Tailscale app.
2. Scan the QR code (or open
   `https://<machine>.<tailnet>.ts.net/tail-snap/`).

tail-snap is mounted under **`/tail-snap`**, not the host root, so other
projects can use their own paths on the same machine later.

### Build the executable

```bat
build_exe.bat
```

This installs PyInstaller into `.venv`, generates the icon from
`tools/make_icons.py`, and writes `dist\tail-snap.exe` plus a copy at the project
root. The app log lives at `%LOCALAPPDATA%\tail-snap\tail-snap.log`.

### Manual start

```bat
git clone https://github.com/Thanatad/tail-snap.git
cd tail-snap
py -3 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Then, in another terminal:

```bat
tailscale serve --bg --set-path /tail-snap 5000
tailscale serve status
```

`tailscale serve` proxies HTTPS on your tailnet to `http://127.0.0.1:5000`
under the `/tail-snap` path, so the phone URL becomes
`https://<machine>.<tailnet>.ts.net/tail-snap/`. Because Serve strips the path
before forwarding, the Flask app still serves plain `/`, `/monitors`, and
`/capture/...`; the UI resolves its API calls relative to the page so it works
under any mount path. Add more mounts later (for example
`--set-path /other-project 6000`) without touching tail-snap.

It requires MagicDNS and HTTPS certificates to be enabled for your tailnet in
the Tailscale admin console. It is tailnet-only by default — do **not** enable
Funnel for this app. There is no authentication, and the app exposes your
screen, so treat the URL as sensitive and keep it inside your tailnet.

## Capture formats

| Toggle | Request | Content-Type | File |
| --- | --- | --- | --- |
| **JPG** (default) | `/capture/<mode>` or `?format=jpg` | `image/jpeg` | `tail-snap-<mode>.jpg` |
| **PNG** | `?format=png` | `image/png` | `tail-snap-<mode>.png` |

- JPEG uses `quality=88, optimize=False`: measured on a 2560×1440 desktop, a
  full-screen capture was ~230–280 KB as JPEG versus ~670 KB as PNG.
- PNG uses `compress_level=1` and is pixel-perfect — pick it for tiny text,
  UI hairlines, or anything you plan to OCR.
- Captures are never resized or downscaled, so both formats keep the native
  pixel resolution of the display.
- `?monitor=<index>` picks another display; `0` (the combined virtual desktop)
  is always rejected with HTTP 400.
- Both choices apply to the next capture; changing the toggle does not
  auto-recapture.

## How it works

- The Windows **Main Display** is identified by its top-left corner at `(0, 0)`
  in the virtual desktop. The app scans `sct.monitors[1:]` for that position and
  falls back to the first physical display.
- `GET /monitors` lists physical displays with their `index`, size, and
  `is_main` flag. The monitor dropdown is auto-selected to the Main Display.
  These indexes are the app's 1-based detection order, not necessarily the
  "Display 1 / Display 2" numbers in Windows Settings; the Main Display is
  tagged **Main** in the dropdown.
- `GET /capture/left`, `/capture/right`, and `/capture/full` return JPEGs with
  `Cache-Control: no-store`. Add `?format=png` for a lossless PNG and
  `?monitor=<index>` to capture another display.
- A capture is held as a Blob and shown through an object URL. **Share to
  Gemini** shares those exact bytes as a `File` with a matching `.jpg`/`.png`
  name and MIME type. **Copy Image** re-encodes JPEG to PNG on an offscreen
  canvas right before `navigator.clipboard.write`, because mobile browsers
  usually only accept `image/png` in `ClipboardItem`.
- The embedded UI builds its fetch URLs from `window.location.pathname`, so it
  works both at `/` (direct LAN) and under `/tail-snap/` (Tailscale Serve).

## Phone UI

| Before capturing | After a capture |
| --- | --- |
| <img src="docs/ui-empty.png" alt="tail-snap UI before a capture" width="280"> | <img src="docs/ui-result.png" alt="tail-snap UI with a capture" width="280"> |

The capture inside the second screenshot is a sample image used for this
README; tail-snap itself captures your real display at native resolution.

## Notes and troubleshooting

- **Windows SmartScreen warning?** The exe is not code-signed. Choose **More
  info → Run anyway**. The first launch unpacks to a temp folder and can take a
  few seconds.
- **Black screenshots in games?** Switch the game to **Windowed Fullscreen /
  Borderless**. Exclusive fullscreen and some protected/DRM content cannot be
  captured by desktop screenshot APIs.
- **Run the app in your normal desktop session.** A Windows service or a locked
  screen has no usable desktop to capture.
- **Share/Copy buttons unavailable?** Those APIs require a secure context.
  `tailscale serve` provides HTTPS; plain `http://<tailscale-ip>:5000` does not.
  Long-press the screenshot instead to save or share it.
- **Blurry text or JPEG artifacts?** Switch the **JPG / PNG** toggle to **PNG**
  and capture again; PNG is pixel-perfect but larger and slower to send.
- **`tailscale` not found?** The CLI is usually at
  `C:\Program Files\Tailscale\tailscale.exe`. Add that folder to PATH (or run
  the command with its full path), then restart `start.bat`.
- **Port already in use?** Something else is on port 5000. Stop it, or change
  the port in `app.py` and in `start.bat`.
- **Firewall prompt?** Allow Python on private networks the first time it runs.
- **Sharing to Gemini:** tap **Share to Gemini**, then choose Gemini in the
  system share sheet. If Gemini is not listed, use **Copy Image** and paste it
  into Gemini.

## Files

| File | Purpose |
| --- | --- |
| `tail-snap.exe` | Ready-to-run desktop app: server + phone URL panel + QR code |
| `app.py` | Flask server, capture endpoints, and embedded UI |
| `desktop.py` | Desktop control panel and Tailscale/URL detection used by the exe |
| `requirements.txt` | Python dependencies |
| `start.bat` | One-click Windows launcher + Tailscale Serve setup (source mode) |
| `build_exe.bat` | Builds `tail-snap.exe` with PyInstaller |
| `tail-snap.spec` | PyInstaller build definition |
| `tools/make_icons.py` | Generates `assets/tail-snap.ico` and `.png` |
| `docs/` | README screenshots |
| `README.md` | Setup and usage (English + ไทย) |
| `LICENSE` | MIT license |

> Architecture notes for AI agents live outside this repo, in a local
> `agent-context` folder that is symlinked into the project as `AGENTS.md`
> (git-ignored), so they never ship with the public repository.

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Thanatad.

---

## ภาษาไทย

ตัวช่วยแคปหน้าจอแบบ local-only สำหรับ PC เกมมิ่ง Windows — แคปครึ่งซ้าย ครึ่งขวา
หรือทั้งหน้าจอของจอหลัก แล้วเปิด ดู คัดลอก หรือแชร์จากมือถือผ่าน Tailscale

<p align="center">
  <img src="docs/ui-result.png" alt="หน้าจอ tail-snap บนมือถือพร้อมภาพที่แคปแล้ว" width="300">
</p>

- เซิร์ฟเวอร์ Flask ไฟล์เดียว (`app.py`) — ไม่มีเทมเพลต ไม่มีขั้นตอน build ไม่มี CDN
  ไม่โหลดฟอนต์จากภายนอก
- แคปที่ความละเอียดจริงผ่าน `mss` + Pillow: **ค่าเริ่มต้นเป็น JPEG (quality 88)**
  เพื่อให้โหลดลงมือถือเร็ว และเลือก **PNG แบบ lossless** ได้เมื่อต้องการ
- ปุ่มสลับ JPG / PNG อยู่ข้างตัวเลือกจอ ตัวอักษรยังคมเพราะไม่ได้ย่อขนาดภาพ
- ปุ่ม "Share to Gemini" ผ่าน Web Share API เมื่อเปิดผ่าน HTTPS
- ปุ่ม Copy Image จะวางเป็น PNG บนคลิปบอร์ดเสมอ แม้ภาพที่แคปจะเป็น JPEG
- ไม่มีคลาวด์ ไม่มีบัญชี ไม่มีฐานข้อมูล ไม่มี telemetry — ข้อมูลไม่ออกจาก tailnet

**ดาวน์โหลด:** รับ `tail-snap.exe` ได้ที่
[release ล่าสุด](https://github.com/Thanatad/tail-snap/releases/latest) — ไม่ต้องติดตั้ง Python

### เริ่มใช้งาน (Windows)

**แบบ A — ใช้ไฟล์ exe (ไม่ต้องมี Python):** ดับเบิลคลิก **`tail-snap.exe`**
โปรแกรมจะเปิดเซิร์ฟเวอร์ ตั้งค่า Tailscale Serve ให้ถ้าใช้ได้ และเปิดแผงเล็ก ๆ
ที่แสดง URL สำหรับมือถือ ปุ่ม **Copy** และ **QR code**

**แบบ B — รันจากซอร์ส:** ติดตั้ง Python 3 จาก
[python.org](https://www.python.org/downloads/) โดยติ๊ก "Add Python to PATH"
แล้วดับเบิลคลิก **`start.bat`** สคริปต์จะสร้าง `.venv` ติดตั้งไลบรารี
ตั้งค่า Tailscale Serve ที่ path `/tail-snap` พิมพ์ URL ของมือถือให้
และเปิดเซิร์ฟเวอร์บน `0.0.0.0:5000`

บนมือถือ:

1. เชื่อมต่อ tailnet เดียวกันด้วยแอป Tailscale
2. สแกน QR code (หรือเปิด
   `https://<machine>.<tailnet>.ts.net/tail-snap/`)

tail-snap ถูก mount ไว้ที่ **`/tail-snap`** ไม่ใช่ root ของโฮสต์
เพื่อให้โปรเจกต์อื่นใช้ path ของตัวเองบนเครื่องเดียวกันได้ในอนาคต

#### รันเองแบบ manual

```bat
git clone https://github.com/Thanatad/tail-snap.git
cd tail-snap
py -3 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

จากนั้นเปิดอีกหน้าต่างแล้วรัน:

```bat
tailscale serve --bg --set-path /tail-snap 5000
tailscale serve status
```

`tailscale serve` จะ proxy HTTPS บน tailnet ไปที่ `http://127.0.0.1:5000`
ภายใต้ path `/tail-snap` ทำให้ URL บนมือถือเป็น
`https://<machine>.<tailnet>.ts.net/tail-snap/` เนื่องจาก Serve ตัด path
ก่อนส่งต่อ Flask จึงยังเห็น `/`, `/monitors`, `/capture/...` ตามปกติ
และ UI จะสร้าง URL แบบ relative จากหน้าปัจจุบัน จึงใช้ได้ทุก mount path
ถ้าจะเพิ่มโปรเจกต์อื่นภายหลังก็ใช้ `--set-path /other-project 6000` ได้เลย

ต้องเปิด MagicDNS และ HTTPS certificate ของ tailnet ในหน้า admin ของ Tailscale
ค่าเริ่มต้นเข้าถึงได้เฉพาะใน tailnet — **อย่าเปิด Funnel** เพราะแอปนี้ไม่มีระบบล็อกอิน
และเปิดเผยหน้าจอของคุณ ให้ถือว่า URL นี้เป็นความลับ

### รูปแบบไฟล์ที่แคป

| ปุ่ม | คำขอ | Content-Type | ชื่อไฟล์ |
| --- | --- | --- | --- |
| **JPG** (ค่าเริ่มต้น) | `/capture/<mode>` หรือ `?format=jpg` | `image/jpeg` | `tail-snap-<mode>.jpg` |
| **PNG** | `?format=png` | `image/png` | `tail-snap-<mode>.png` |

- JPEG ใช้ `quality=88, optimize=False` — วัดจากจอ 2560×1440 ภาพเต็มจอ
  ได้ราว 230–280 KB เทียบกับ PNG ที่ราว 670 KB
- PNG ใช้ `compress_level=1` และคมทุกพิกเซล เหมาะกับตัวอักษรเล็ก ๆ
  เส้นบาง ๆ ใน UI หรือภาพที่ต้องเอาไปทำ OCR
- ไม่มีการย่อหรือลดขนาดภาพทั้งสองแบบ จึงได้ความละเอียดจริงของจอ
- `?monitor=<index>` ใช้เลือกจออื่น ส่วน index `0` (virtual desktop รวมทุกจอ)
  จะถูกปฏิเสธด้วย HTTP 400 เสมอ
- การเปลี่ยนปุ่ม JPG/PNG จะมีผลกับการแคปครั้งถัดไป ไม่แคปซ้ำให้อัตโนมัติ

### หลักการทำงานโดยย่อ

- หา **Main Display** ของ Windows จากมุมซ้ายบนที่ `(0, 0)` ใน virtual desktop
  โดยไล่ดู `sct.monitors[1:]` ถ้าไม่พบจะ fallback ไปที่จอแรก
- `GET /monitors` คืนรายชื่อจอจริงพร้อม `index`, ขนาด และ `is_main`
  ตัวเลือกจอจะถูกเลือกเป็น Main Display ให้อัตโนมัติ (index นี้เป็นลำดับที่แอป
  ตรวจพบ ไม่จำเป็นต้องตรงกับเลข "Display 1 / Display 2" ใน Windows Settings)
- `GET /capture/left`, `/capture/right`, `/capture/full` คืน JPEG พร้อม
  `Cache-Control: no-store` เพิ่ม `?format=png` เพื่อขอ PNG แบบ lossless
  และ `?monitor=<index>` เพื่อเลือกจอ
- ภาพถูกเก็บเป็น Blob แล้วแสดงผ่าน object URL ปุ่ม **Share to Gemini**
  แชร์ไบต์เดิมพร้อมชื่อไฟล์และ MIME type ที่ตรงกัน (`.jpg`/`.png`)
  ส่วน **Copy Image** จะแปลง JPEG เป็น PNG บน canvas ก่อนเขียนลงคลิปบอร์ด
  เพราะมือถือส่วนใหญ่รับเฉพาะ `image/png` ใน `ClipboardItem`
- UI สร้าง URL จาก `window.location.pathname` จึงใช้ได้ทั้งที่ `/` (LAN ตรง)
  และใต้ `/tail-snap/` (Tailscale Serve)

### หน้าจอตัวอย่าง

| ก่อนแคป | หลังแคป |
| --- | --- |
| <img src="docs/ui-empty.png" alt="หน้าจอ tail-snap ก่อนแคป" width="280"> | <img src="docs/ui-result.png" alt="หน้าจอ tail-snap หลังแคป" width="280"> |

ภาพที่เห็นในช่องผลลัพธ์ของภาพขวาเป็นภาพตัวอย่างสำหรับ README เท่านั้น
ตัวแอปจริงจะแคปหน้าจอของคุณที่ความละเอียดจริง

### ปัญหาที่พบบ่อย

- **Windows SmartScreen เตือน?** ไฟล์ exe ไม่ได้ code-sign เลือก **More info →
  Run anyway** การเปิดครั้งแรกจะแตกไฟล์ไปโฟลเดอร์ชั่วคราว อาจใช้เวลาสักครู่
- **แคปเกมแล้วได้ภาพดำ?** เปลี่ยนเกมเป็น **Windowed Fullscreen / Borderless**
  เพราะ fullscreen แบบ exclusive และเนื้อหา DRM บางชนิดแคปไม่ได้
- **ต้องรันใน session เดสก์ท็อปปกติ** ถ้ารันเป็น Windows service หรือล็อกหน้าจออยู่
  จะไม่มีเดสก์ท็อปให้แคป
- **ปุ่ม Share/Copy กดไม่ได้?** API เหล่านี้ต้องอยู่ใน secure context
  `tailscale serve` ให้ HTTPS แล้ว แต่ `http://<tailscale-ip>:5000` ไม่มี
  ทางเลือกคือกดค้างที่ภาพเพื่อบันทึกหรือแชร์
- **ตัวอักษรเบลอหรือเห็นรอย JPEG?** สลับปุ่มเป็น **PNG** แล้วแคปใหม่
  จะคมทุกพิกเซลแต่ไฟล์ใหญ่และส่งช้ากว่า
- **หา `tailscale` ไม่เจอ?** ปกติอยู่ที่ `C:\Program Files\Tailscale\tailscale.exe`
  ให้เพิ่มโฟลเดอร์นี้ใน PATH (หรือเรียกด้วย path เต็ม) แล้วเปิด `start.bat` ใหม่
- **พอร์ต 5000 ถูกใช้อยู่?** มีโปรแกรมอื่นจองพอร์ตนี้ ปิดมันหรือเปลี่ยนพอร์ต
  ทั้งใน `app.py` และ `start.bat`
- **Firewall เด้งถาม?** อนุญาต Python บน private network ในการรันครั้งแรก
- **แชร์ไป Gemini:** กด **Share to Gemini** แล้วเลือก Gemini ใน share sheet
  ถ้าไม่มี Gemini ให้ใช้ **Copy Image** แล้ววางใน Gemini

### ไฟล์ในโปรเจกต์

| ไฟล์ | หน้าที่ |
| --- | --- |
| `tail-snap.exe` | แอปพร้อมใช้: เซิร์ฟเวอร์ + แผง URL สำหรับมือถือ + QR code |
| `app.py` | เซิร์ฟเวอร์ Flask, endpoint สำหรับแคป และ UI ที่ฝังอยู่ในไฟล์ |
| `desktop.py` | แผงควบคุมเดสก์ท็อปและตัวตรวจหา URL/Tailscale ที่ exe ใช้ |
| `requirements.txt` | ไลบรารี Python ที่ต้องใช้ |
| `start.bat` | เปิดใช้งานบน Windows คลิกเดียว + ตั้งค่า Tailscale Serve (โหมดซอร์ส) |
| `build_exe.bat` | สร้าง `tail-snap.exe` ด้วย PyInstaller |
| `tail-snap.spec` | ไฟล์กำหนดการ build ของ PyInstaller |
| `tools/make_icons.py` | สร้าง `assets/tail-snap.ico` และ `.png` |
| `docs/` | รูปประกอบใน README |
| `README.md` | วิธีติดตั้งและใช้งาน (English + ไทย) |
| `LICENSE` | สัญญาอนุญาต MIT |

> บันทึกสถาปัตยกรรมสำหรับ AI agent ไม่ได้อยู่ใน repo นี้ แต่เก็บไว้นอก repo ในโฟลเดอร์
> `agent-context` แล้ว symlink เข้ามาเป็น `AGENTS.md` (ถูก gitignore) จึงไม่ติดไปกับ repo สาธารณะ

### สัญญาอนุญาต

โปรเจกต์นี้ใช้สัญญาอนุญาต MIT — ดูรายละเอียดใน [LICENSE](LICENSE)
สงวนลิขสิทธิ์ (c) 2026 Thanatad
