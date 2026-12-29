"""What the demo MSP's reports are printed on: a white logo for the coloured cover, a signed letter, company details and
its wording. Everybody and everything in it is made up."""

from __future__ import annotations

import math
from io import BytesIO
from pathlib import Path

from officesentry.reports import stationery

FONTS = Path(__file__).resolve().parents[1] / "officesentry" / "web" / "static" / "fonts"


def white_logo(name: str) -> bytes | None:
    """The demo's logo in white, for a coloured cover, if Pillow is installed."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    font = ImageFont.truetype(str(FONTS / "SourceSans3-Bold.woff2"), 78)
    img = Image.new("RGBA", (170 + round(font.getlength(name)), 140), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((2, 10, 122, 130), radius=26, fill=(255, 255, 255, 255))
    draw.polygon([(32, 100), (62, 40), (92, 100)], fill=(255, 255, 255, 0))
    draw.text((152, 22), name, font=font, fill=(255, 255, 255, 255))
    return _png(img)


def signature() -> bytes | None:
    """A made-up signature: a pen line that never spells a name."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    img = Image.new("RGBA", (900, 280), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    for i in range(1500):
        t = i / 1500
        swing = 95 * math.exp(-2.6 * t) + 14
        x = 60 + 690 * t + 34 * math.sin(26 * t)
        y = 150 - swing * math.sin(38 * t + 0.6) - 26 * math.sin(7 * t)
        r = 3.1 + 1.5 * math.sin(38 * t)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(24, 44, 92, 255))
    draw.line([(150, 236), (420, 218), (800, 206)], fill=(24, 44, 92, 255), width=5, joint="curve")
    return _png(img.resize((450, 140)))


def _png(img) -> bytes:
    out = BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def setting(msp: str) -> dict[str, str]:
    """The settings row for ``msp``'s reports."""
    parts = {
        "letter": True,
        "signer": "Morgan Hale",
        "signer_title": "Client services director",
        "legal_name": f"{msp} Services Ltd",
        "place": "England and Wales",
        "number": "01234567",
        "address": "1 Example Quay, Manchester M1 0AA",
        "tax": "GB 000 0000 00",
        "notices": {"liability": {"on": True, "text": ""}},
    }
    for key, png in (("logo_on_colour", white_logo(msp)), ("signature", signature())):
        if png and (uri := stationery.picture_uri(png)):
            parts[key] = uri
    return {stationery.KEY: stationery.dump(parts)}
