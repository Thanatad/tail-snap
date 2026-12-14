"""Generate the tail-snap icon assets.

Run from the project root after installing Pillow:

    python tools/make_icons.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

SIZE = 1024
ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"


def blend(start: tuple[int, int, int], end: tuple[int, int, int], t: float) -> tuple[int, int, int, int]:
    return tuple(round(a + (b - a) * t) for a, b in zip(start, end)) + (255,)


def build_icon() -> Image.Image:
    # Diagonal-ish blue-to-purple gradient inside a rounded square.
    gradient = Image.new("RGBA", (SIZE, SIZE))
    draw = ImageDraw.Draw(gradient)
    for y in range(SIZE):
        t = y / (SIZE - 1)
        left = blend((86, 133, 255), (176, 108, 255), t)
        right = blend((104, 148, 255), (210, 117, 255), t)
        draw.line([(0, y), (SIZE, y)], fill=left)
        draw.line([(SIZE // 2, y), (SIZE, y)], fill=right)

    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (24, 24, SIZE - 24, SIZE - 24), radius=238, fill=255
    )

    icon = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    icon.paste(gradient, (0, 0), mask)

    # Soft highlight at the top-left.
    glow = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((60, -220, 880, 460), fill=(255, 255, 255, 52))
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    icon = Image.alpha_composite(icon, glow)

    # Thin inner rim.
    ImageDraw.Draw(icon).rounded_rectangle(
        (24, 24, SIZE - 24, SIZE - 24),
        radius=238,
        outline=(255, 255, 255, 60),
        width=8,
    )

    # Drop shadow under the monitor.
    shadow = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        (206, 304, 818, 690), radius=70, fill=(12, 16, 40, 120)
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(34))
    icon = Image.alpha_composite(icon, shadow)

    draw = ImageDraw.Draw(icon)
    white = (255, 255, 255, 242)

    # Monitor body and stand.
    draw.rounded_rectangle((200, 276, 824, 660), radius=64, outline=white, width=36)
    draw.line((512, 660, 512, 756), fill=white, width=36)
    draw.rounded_rectangle((398, 756, 626, 798), radius=21, fill=white)

    # Highlighted left half, echoing the left/right capture buttons.
    screen_mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(screen_mask).rounded_rectangle(
        (218, 294, 806, 642), radius=48, fill=255
    )
    left_mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(left_mask).rectangle((0, 0, 512, SIZE), fill=255)
    fill_mask = Image.new("L", (SIZE, SIZE), 0)
    fill_mask.paste(screen_mask, (0, 0), left_mask)
    tint = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    tint.paste((255, 255, 255, 58), (0, 0), fill_mask)
    icon = Image.alpha_composite(icon, tint)

    draw = ImageDraw.Draw(icon)
    draw.line((512, 300, 512, 636), fill=(255, 255, 255, 70), width=5)

    # Sparkle in the top-right corner.
    cx, cy, radius = 818, 212, 74
    points = [
        (cx, cy - radius),
        (cx + radius * 0.20, cy - radius * 0.20),
        (cx + radius, cy),
        (cx + radius * 0.20, cy + radius * 0.20),
        (cx, cy + radius),
        (cx - radius * 0.20, cy + radius * 0.20),
        (cx - radius, cy),
        (cx - radius * 0.20, cy - radius * 0.20),
    ]
    draw.polygon(points, fill=(255, 255, 255, 210))

    return icon


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    icon = build_icon()

    png_512 = icon.resize((512, 512), Image.Resampling.LANCZOS)
    png_512.save(ASSETS / "tail-snap.png", optimize=True)

    icon.save(
        ASSETS / "tail-snap.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    print(f"Wrote {ASSETS / 'tail-snap.png'}")
    print(f"Wrote {ASSETS / 'tail-snap.ico'}")


if __name__ == "__main__":
    main()
