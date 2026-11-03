"""The app icon: the board's own mark (``board/public/icon.svg``) redrawn with Pillow, so the app
and the board look the same — a ring around an upright diamond on a dark rounded square.
The menu-bar variant is the ring and diamond alone; a filled diamond means the server is running,
a hollow one that it is stopped, so the state is never shown by colour alone."""

from __future__ import annotations

from PIL import Image, ImageDraw

# The board icon's colours and its 64-unit geometry.
BACKGROUND = (0x0E, 0x1A, 0x24, 255)
DIAMOND = (0x5C, 0xC3, 0xBE, 255)
RING = (0xE6, 0xEE, 0xF2, 255)
SUPERSAMPLE = 4  # drawn larger, then scaled down, for smooth edges


def draw(size: int = 64, *, running: bool = False, template: bool = False,
         inset: float = 0.0) -> Image.Image:  # fmt: skip
    """``template``: black on transparent, for the macOS menu bar (it tints it itself).
    ``inset``: the share of each side left empty (macOS app icons sit inside a margin)."""
    big = size * SUPERSAMPLE
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = big * inset
    s = (big - 2 * pad) / 64

    def at(x: float, y: float) -> tuple[float, float]:
        return (pad + x * s, pad + y * s)

    ink = (0, 0, 0, 255) if template else RING
    if not template:
        d.rounded_rectangle((*at(0, 0), *at(64, 64)), radius=14 * s, fill=BACKGROUND)
    stroke = 4 if template else 3  # a little heavier in the menu bar, where it is small
    d.ellipse((*at(10, 10), *at(54, 54)), outline=ink, width=round(stroke * s))
    diamond = [at(32, 8), at(40, 32), at(32, 56), at(24, 32)]
    if template and not running:
        d.polygon(diamond, outline=ink, width=round(3 * s))
    else:
        d.polygon(diamond, fill=ink if template else DIAMOND)
    return img.resize((size, size), Image.Resampling.LANCZOS)  # pyright: ignore[reportUnknownMemberType]
